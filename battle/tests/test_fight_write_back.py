"""The board writes wounds and deaths to saved characters as it goes (#750, #751).

A battle used to change no character at all: the Games Master's chat wrote a
session fight's deaths on the player's next message, and every other battle
wrote nothing. Now a fight that writes to records -- a Games Master session's
fight, or a battle a Game Master runs -- writes each wound and death to the
record in the transaction of the turn that dealt it, through
``characters.services``; a character enters the next fight as hurt as the
last one left them; and a restart hands the abandoned run's losses back
without undoing a death. A player's own battle writes nothing (coordinator's
ruling under the standing rule; Spencer may overrule).
"""

import json
import math
from unittest import mock

from django.urls import reverse
from django.utils.html import escape
from tarmar_engine.engine import TurnRunner

from battle import control, profiles
from battle.access import Actor
from battle.engine.state import BattleState
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE, load_state
from battle.refusal_words import refusal_words
from battle.services import (
    StalePools,
    advance_turn,
    claim_seat,
    create_battle,
    fight_reports,
    manual_controllers,
    resnapshot_pools,
    restart_battle,
    results_recorded,
    set_combatant_control_mode,
    set_hth_agreement,
    set_seat_ready,
    stale_pools,
    start_battle,
    withdraw_from_fight,
    withheld_characters,
)
from battle.tests.choice_bodies import pause_answered
from battle.tests.fixed_refusals import with_fixed_refusals
from battle.tests.played_by_hand import create_battle_played_by_hand
from battle.wording import words
from characters import services as character_services
from characters.models import Character
from characters.services import FightReport
from common.roles import AI_GAME_MASTER, GAME_MASTER
from common.test_helpers import (
    BaseTestCase,
    FacesRoller,
    create_character,
    says,
    sentence_parts,
)
from gm.models import GMSession

#: Enough turns for a one-on-one fight to be decided.
TURN_LIMIT = 60

#: Where a fight is over.
OVER = (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE)


def first_option_choice(pending: dict) -> dict:
    """The act endpoint's body choosing the pending menu's first option."""
    option = pending["candidates"][0]
    return {
        **pause_answered(pending),
        "letter": option["letter"],
        "target_id": option.get("target_id"),
        "spell_key": option.get("spell_key") or "",
    }


def tarmar_state(battle: Battle) -> BattleState:
    """The battle's current engine state."""
    state = load_state(Battle.objects.get(pk=battle.pk).state_json, TARMAR_PROFILE)
    assert isinstance(state, BattleState)
    return state


class FightWriteBackTest(BaseTestCase):
    """A Game Master's battle: a player's saved character against a generated fighter."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("player")
        self.game_master = self.create_dm()
        self.character = create_character(self.player, name="Aldwin")

    def make_battle(self, *, seed: int = 3, maker=None) -> Battle:
        return create_battle(
            maker or self.game_master,
            name="Duel",
            count=1,
            seed=seed,
            character_ids=(self.character.pk,),
        )

    def seat(self, battle: Battle):
        return battle.combatants.get(character=self.character)

    def figure(self, battle: Battle):
        return tarmar_state(battle).by_id(self.seat(battle).pk)

    def advance_until_hurt(self, battle: Battle) -> Battle:
        """Advance until Aldwin's figure has lost something, or the fight ends."""
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            figure = self.figure(battle)
            if figure.fatigue < figure.max_fatigue or battle.status in OVER:
                return battle
        self.fail("Aldwin was never hurt")

    def play_out(self, battle: Battle) -> Battle:
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            if battle.status in OVER:
                return battle
        return battle

    def kill_on_the_board(self, battle: Battle) -> Battle:
        """Put Aldwin past any survival save; the engine's phase 6 kills him."""
        state = Battle.objects.get(pk=battle.pk).state_json
        seat_id = self.seat(battle).pk
        for combatant in state["combatants"]:
            if combatant["combatant_id"] == seat_id:
                combatant["fatigue"] = -3
                combatant["body"] = -100
                combatant["conscious"] = False
        Battle.objects.filter(pk=battle.pk).update(state_json=state)
        # Those pools stand for turns the board would have written to the
        # record (#750), so the record is put in step, without history, or
        # the fight is refused as fighting on stale pools (#842).
        fatigue, body = self.character.pools()
        Character.objects.filter(pk=self.character.pk).update(
            fatigue_damage=fatigue + 3, body_damage=body + 100
        )
        battle, _events = advance_turn(battle.pk)
        self.assertFalse(self.figure(battle).alive)
        return battle

    def test_a_character_comes_onto_the_board_as_hurt_as_the_record_says(self):
        self.character.fatigue_damage = 20
        self.character.body_damage = 3
        self.character.save()
        figure = self.figure(self.make_battle())
        self.assertEqual((figure.fatigue, figure.max_fatigue), (39, 59))
        self.assertEqual((figure.body, figure.max_body), (37, 40))
        self.assertTrue(figure.conscious)

    def test_a_caster_comes_on_with_the_mana_the_record_has_left(self):
        self.character.free_spell_points = 5
        self.character.mana_spent = 3
        self.character.save()
        battle = create_battle(
            self.game_master,
            name="Duel",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        # create_battle seats a saved character with its Mana Pool.
        figure = self.figure(battle)
        self.assertEqual((figure.mana, figure.max_mana), (2, 5))

    def test_mana_spent_on_the_board_is_reported_and_handed_back(self):
        battle = self.make_battle()
        seat_id = self.seat(battle).pk
        full = {seat_id: profiles.FigureVitals(alive=True, fatigue=59, body=40, mana=5)}
        spent = {
            seat_id: profiles.FigureVitals(alive=True, fatigue=59, body=40, mana=1)
        }
        [report] = fight_reports(battle, full, spent, turn=2)
        self.assertEqual(report.mana_spent, 4)
        [back] = fight_reports(battle, spent, full, turn=2)
        self.assertEqual(back.mana_spent, -4)

    def test_a_caster_comes_on_owing_what_the_record_owes(self):
        # Borrowing (tarmar-engine #28): the debt a fight leaves persists.
        self.character.free_spell_points = 5
        self.character.mana_owed = 2
        self.character.save()
        self.assertEqual(self.figure(self.make_battle()).debt, 2)

    def test_a_debt_run_up_on_the_board_is_reported_and_handed_back(self):
        battle = self.make_battle()
        seat_id = self.seat(battle).pk
        owing_one = {
            seat_id: profiles.FigureVitals(
                alive=True, fatigue=59, body=40, mana=2, debt=1
            )
        }
        borrowed = {
            seat_id: profiles.FigureVitals(
                alive=True, fatigue=59, body=40, mana=0, debt=4
            )
        }
        [report] = fight_reports(battle, owing_one, borrowed, turn=2, started=owing_one)
        self.assertEqual((report.mana_spent, report.debt_incurred), (2, 3))
        self.assertEqual(report.started_debt, 1)
        [back] = fight_reports(battle, borrowed, owing_one, turn=2)
        self.assertEqual(back.debt_incurred, -3)

    def test_the_tarmar_vitals_carry_the_debt(self):
        battle = self.make_battle()
        state = tarmar_state(battle)
        figure = state.by_id(self.seat(battle).pk)
        figure.debt = 3
        vitals = profiles.for_battle(battle).figure_vitals(state)
        self.assertEqual(vitals[figure.combatant_id].debt, 3)

    def test_a_character_already_down_comes_on_unconscious(self):
        self.character.fatigue_damage = 59
        self.character.save()
        figure = self.figure(self.make_battle())
        self.assertEqual(figure.fatigue, 0)
        self.assertFalse(figure.conscious)

    def test_each_committed_turn_writes_the_pools_and_the_end_writes_one_line(self):
        battle = self.make_battle()
        self.assertTrue(battle.writes_to_records)
        generated = battle.combatants.get(is_saved_character=False)
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            figure = self.figure(battle)
            self.character.refresh_from_db()
            # The record matches the board after every turn, not at the end.
            self.assertEqual(self.character.current_fatigue, figure.fatigue)
            self.assertEqual(self.character.current_body, figure.body)
            self.assertEqual(self.character.is_alive, figure.alive)
            if battle.status in OVER:
                break
            if self.character.is_alive:
                # No history line mid-fight: a long fight would push the
                # character's other history out of its fifty lines.
                self.assertEqual(self.character.history, [])
        self.assertTrue(self.character.fatigue_damage or not self.character.is_alive)
        lines = [e for e in self.character.history if e["field"] == "current pools"]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["old"], "Fatigue 59/59, Body 40/40")
        # A fighter generated for the battle has no life beyond it.
        generated_row = Character.objects.get(pk=generated.character_id)
        self.assertEqual(generated_row.fatigue_damage, 0)
        self.assertEqual(generated_row.history, [])

    def test_a_long_fight_leaves_the_characters_other_history_alone(self):
        self.character.record_field_change("strength", 10, 14, "player")
        self.character.save()
        for seed in (7, 8, 9):
            self.play_out(self.make_battle(seed=seed))
            self.character.refresh_from_db()
            if not self.character.is_alive:
                break
        fields = [entry["field"] for entry in self.character.history]
        self.assertIn("strength", fields)
        self.assertLessEqual(fields.count("current pools"), 3)

    def test_a_death_is_written_by_the_turn_that_dealt_it(self):
        battle = self.kill_on_the_board(self.make_battle())
        self.character.refresh_from_db()
        self.assertFalse(self.character.is_alive)
        self.assertEqual(
            self.character.death_cause, f"Killed in battle — {battle.name}"
        )
        self.assertEqual(
            [entry["field"] for entry in self.character.history],
            ["current pools", "is_alive"],
        )
        self.assertEqual(self.character.history[0]["old"], "Fatigue 59/59, Body 40/40")
        self.assertIn("(dead), killed in Duel", self.character.history[0]["new"])

    def test_a_survival_save_the_board_rolls_holds_the_player_off_the_sheet(self):
        """Spencer's ruling on #248: the board's save counts.

        Corin comes onto the board dying, at minus half his Body, where a
        save is due and unpenalized; at CON 18 it always holds. Unconscious,
        he leaves the wolf the only one standing, so the turn whose phase 6
        rolls his save ends the fight. Off the board, the player rolls no
        second save on those pools; a Game Master may call one.
        """
        self.character = create_character(self.player, name="Corin", constitution=18)
        _fatigue, body = self.character.pools()
        Character.objects.filter(pk=self.character.pk).update(
            body_damage=body + math.ceil(body / 2)
        )
        battle, events = advance_turn(self.make_battle().pk)
        self.assertEqual(battle.status, Battle.STATUS_FINISHED)
        self.assertTrue(
            any(
                event.payload.get("purpose") == profiles.SURVIVAL_ROLL_PURPOSE
                for event in events
            )
        )

        stored = Character.objects.get(pk=self.character.pk)
        self.assertTrue(stored.is_alive)
        assert stored.condition is not None
        self.assertEqual(stored.last_survival_save_pools, stored.condition.pools)
        self.assertEqual(
            character_services.survival_save_refusal(stored, is_game_master=False),
            character_services.survival_save_already_rolled(),
        )
        with self.assertRaisesMessage(
            character_services.CharacterChangeError,
            character_services.survival_save_already_rolled(),
        ):
            character_services.roll_survival_save(self.character.pk, actor=self.player)
        called = character_services.roll_survival_save(
            self.character.pk,
            actor=self.game_master,
            roller=FacesRoller(1, 1, 1),
            is_game_master=True,
        )
        self.assertTrue(called.character.is_alive)

    def test_a_survival_save_that_kills_on_the_board_is_recorded_too(self):
        self.kill_on_the_board(self.make_battle())
        stored = Character.objects.get(pk=self.character.pk)
        assert stored.condition is not None
        self.assertEqual(stored.last_survival_save_pools, stored.condition.pools)

    def saves_rolled(self, state: BattleState) -> list[dict]:
        """Phase 6's survival saves on ``state``, every save an 18: made at
        CON 18, failed below it; the events."""
        events: list[dict] = []
        TurnRunner(
            state,
            FacesRoller(6, 6, 6),
            events.append,
            profile=profiles.tarmar_engine_profile(),
        ).survival_saves()
        return events

    def test_the_survival_savers_are_read_from_the_saves_events(self):
        """#248: each save names its figure by pk and gives the pools it was
        rolled at, the save that kills included, so two figures of one name
        are told apart."""
        battle = self.make_battle()
        state = tarmar_state(battle)
        corin, foe = state.combatants
        foe.name = corin.name
        corin.constitution, foe.constitution = 18, 12
        for figure in (corin, foe):
            figure.body = -math.ceil(figure.max_body / 2)
            figure.conscious = False
        events = self.saves_rolled(state)
        self.assertEqual([corin.alive, foe.alive], [True, False])
        self.assertEqual(
            profiles.for_battle(battle).survival_savers(events),
            {
                corin.combatant_id: (corin.fatigue, corin.body),
                foe.combatant_id: (foe.fatigue, foe.body),
            },
        )

    def test_a_figure_no_save_was_rolled_for_is_no_survival_saver(self):
        """Not read off the turn's end: a figure of the same name killed
        earlier in the turn (a runaway's death, say) is not named by the save
        rolled beside it, and a figure down at a save's pools is a saver only
        when a save names it."""
        battle = self.make_battle()
        state = tarmar_state(battle)
        corin, foe = state.combatants
        foe.name = corin.name
        foe.alive = False
        foe.conscious = False
        foe.body = -foe.max_body
        foe.fatal_chain = [40]
        corin.constitution = 18
        corin.body = -math.ceil(corin.max_body / 2)
        corin.conscious = False
        profile = profiles.for_battle(battle)
        self.assertEqual(profile.survival_savers([]), {})
        self.assertEqual(
            profile.survival_savers(self.saves_rolled(state)),
            {corin.combatant_id: (corin.fatigue, corin.body)},
        )

    def test_losses_add_to_the_record_rather_than_overwrite_it(self):
        # Hurt in this fight, then (between its turns) hurt somewhere else:
        # the next turn here adds its own loss and keeps the other wound.
        # Since #842 the fight first refuses to go on from pools the record
        # no longer holds, and a Game Master takes them from the record; this
        # test used to advance straight on, which is what #842 stopped.
        battle = self.advance_until_hurt(self.make_battle())
        self.character.refresh_from_db()
        from_this_fight = self.character.fatigue_damage
        character_services.record_fight(
            FightReport(
                character_id=self.character.pk, fight="Elsewhere", turn=1, body_lost=7
            )
        )
        with self.assertRaises(StalePools):
            advance_turn(battle.pk)
        battle = resnapshot_pools(battle.pk, is_game_master=True)
        before = self.figure(battle)
        self.assertEqual(before.body, before.max_body - 7, "the board took the wound")
        battle, _events = advance_turn(battle.pk)
        after = self.figure(battle)
        self.character.refresh_from_db()
        self.assertEqual(
            self.character.fatigue_damage,
            from_this_fight + before.fatigue - after.fatigue,
        )
        # The board took the other wound with the pools, so the record and
        # the board agree: the 7 is kept, and this turn's loss added to it.
        self.assertEqual(self.character.body_damage, after.max_body - after.body)
        self.assertGreaterEqual(self.character.body_damage, 7)

    def test_a_battle_whose_maker_is_gone_credits_the_game_master_role(self):
        """The history names the person's role, not the AI's (review of #198).

        A fight from an AI-Game Master session is the AI's; a battle a Game
        Master ran keeps their role when the account is gone.
        """
        battle = self.make_battle()
        Battle.objects.filter(pk=battle.pk).update(created_by=None)
        battle.refresh_from_db()
        seat_id = self.seat(battle).pk
        full = {seat_id: profiles.FigureVitals(alive=True, fatigue=59, body=40)}
        hurt = {seat_id: profiles.FigureVitals(alive=True, fatigue=50, body=40)}
        [report] = fight_reports(battle, full, hurt, turn=1)
        self.assertEqual(report.author, GAME_MASTER)
        Battle.objects.filter(pk=battle.pk).update(foes_belong_to_game_master=True)
        battle.refresh_from_db()
        [report] = fight_reports(battle, full, hurt, turn=1)
        self.assertEqual(report.author, character_services.GAMES_MASTER_AUTHOR)
        self.assertEqual(report.author, AI_GAME_MASTER)

    def test_a_figure_missing_from_either_snapshot_reports_nothing(self):
        battle = self.make_battle()
        seat_id = self.seat(battle).pk
        hurt = {seat_id: profiles.FigureVitals(alive=False, fatigue=1, body=1)}
        self.assertEqual(fight_reports(battle, {}, hurt, turn=1), [])
        self.assertEqual(fight_reports(battle, hurt, {}, turn=1), [])

    def test_only_a_game_master_may_restart_a_fight_that_has_marked_the_record(self):
        battle = self.advance_until_hurt(self.make_battle())
        self.assertTrue(results_recorded(battle))
        self.character.refresh_from_db()
        damage = self.character.fatigue_damage
        with self.assertRaises(ValueError) as caught:
            restart_battle(battle.pk)
        self.assertEqual(
            str(caught.exception), refusal_words().services.results_recorded
        )
        self.character.refresh_from_db()
        self.assertEqual(self.character.fatigue_damage, damage)

    def test_a_game_masters_restart_hands_the_losses_back_and_keeps_a_death(self):
        self.character.fatigue_damage = 4
        self.character.save()
        battle = self.advance_until_hurt(self.make_battle())
        restart_battle(battle.pk, is_game_master=True)
        self.character.refresh_from_db()
        # Back where the fight found him, which is where the replay starts.
        self.assertEqual(self.character.fatigue_damage, 4)
        self.assertEqual(self.character.body_damage, 0)
        self.assertEqual(self.figure(battle).fatigue, 55)
        self.assertIn("Duel restarted", self.character.history[-1]["new"])

        battle = self.kill_on_the_board(battle)
        restart_battle(battle.pk, is_game_master=True)
        self.character.refresh_from_db()
        self.assertFalse(self.character.is_alive)
        # The replayed figure stays dead on the board, as the record says
        # (#854; this used to assert it stood up again, which was the bug),
        # and the record takes nothing more from it.
        self.assertFalse(self.figure(battle).alive)
        history = list(self.character.history)
        advance_turn(battle.pk)
        self.character.refresh_from_db()
        self.assertEqual(self.character.history, history)
        self.assertFalse(self.character.is_alive)


class PlayersOwnBattleTest(BaseTestCase):
    """A player's own battle writes nothing to any record, as before (#750)."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("player")
        self.character = create_character(self.player, name="Aldwin")

    def test_practice_neither_wounds_nor_kills_nor_heals_and_restarts_freely(self):
        self.character.fatigue_damage = 10
        self.character.save()
        battle = create_battle(
            self.player,
            name="Practice",
            count=3,
            seed=7,
            character_ids=(self.character.pk,),
        )
        self.assertFalse(battle.writes_to_records)
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            if battle.status in OVER:
                break
        self.character.refresh_from_db()
        self.assertTrue(self.character.is_alive)
        self.assertEqual(
            (self.character.fatigue_damage, self.character.body_damage), (10, 0)
        )
        self.assertEqual(self.character.history, [])
        self.assertFalse(results_recorded(battle))
        self.login_as(self.player)
        response = self.client.get(f"/tarmar/battles/{battle.pk}/")
        self.assertContains(response, 'id="restart-battle"')
        response = self.client.post(f"/tarmar/battles/{battle.pk}/restart/")
        self.assertEqual(response.status_code, 200, response.content)

    def test_another_players_public_character_fights_only_as_a_copy(self):
        stranger = self.create_user("stranger")
        self.character.is_public = True
        self.character.save()
        battle = create_battle(
            stranger, name="Ambush", count=4, seed=7, character_ids=(self.character.pk,)
        )
        seat = battle.combatants.get(character=self.character)
        self.assertFalse(seat.is_saved_character)
        # Even in a battle that did write, a copy is not the record.
        Battle.objects.filter(pk=battle.pk).update(writes_to_records=True)
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            if battle.status in OVER:
                break
        self.character.refresh_from_db()
        self.assertTrue(self.character.is_alive)
        self.assertEqual(
            (self.character.fatigue_damage, self.character.body_damage), (0, 0)
        )

    def test_a_game_masters_restart_offer_follows_the_record(self):
        # The page offers Restart only where the endpoint would take it.
        game_master = self.create_dm()
        battle = create_battle(
            game_master,
            name="Held",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        Battle.objects.filter(pk=battle.pk).update(created_by=self.player)
        # A record-writing fight a player made and controls is a Games Master
        # session's fight; a battle outside one counts only while its maker
        # is a Game Master (review of #837), so the setup says which it is.
        GMSession.objects.create(user=self.player, name="Held", battle=battle)
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            if results_recorded(battle) or battle.status in OVER:
                break
        self.assertTrue(results_recorded(battle))
        self.login_as(self.player)
        response = self.client.get(f"/tarmar/battles/{battle.pk}/")
        self.assertContains(response, 'id="advance-turn"')
        self.assertNotContains(response, 'id="restart-battle"')
        response = self.client.post(f"/tarmar/battles/{battle.pk}/restart/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"], refusal_words().services.results_recorded
        )
        self.login_as(game_master)
        response = self.client.get(f"/tarmar/battles/{battle.pk}/")
        self.assertContains(response, 'id="restart-battle"')


class LobbyStartTest(BaseTestCase):
    """A lobby seat is snapshotted at the claim; the start re-reads the record."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.player = self.create_user("player")
        self.character = create_character(
            self.player, name="Aldwin", free_spell_points=5
        )
        self.battle = create_battle(
            self.game_master, name="Lobby", count=1, seed=4, player_seats=1
        )
        self.seat = self.battle.combatants.get(is_open_seat=True)
        claim_seat(
            self.battle.pk, self.seat.pk, self.player, character_id=self.character.pk
        )
        set_seat_ready(self.battle.pk, self.seat.pk, self.player, ready=True)

    def test_wounds_taken_after_the_claim_come_onto_the_board(self):
        Character.objects.filter(pk=self.character.pk).update(
            fatigue_damage=30, mana_spent=2
        )
        battle = start_battle(self.battle.pk)
        figure = tarmar_state(battle).by_id(self.seat.pk)
        self.assertEqual((figure.fatigue, figure.max_fatigue), (29, 59))
        self.assertEqual((figure.mana, figure.max_mana), (3, 5))

    def test_a_debt_run_up_after_the_claim_comes_onto_the_board(self):
        Character.objects.filter(pk=self.character.pk).update(mana_owed=2)
        battle = start_battle(self.battle.pk)
        self.assertEqual(tarmar_state(battle).by_id(self.seat.pk).debt, 2)

    def test_a_debt_settled_after_the_claim_is_not_brought_on(self):
        # Claimed owing 2, as the snapshot then said; settled before the start.
        seat = self.battle.combatants.get(pk=self.seat.pk)
        seat.snapshot_json = {**seat.snapshot_json, "debt": 2}
        seat.save(update_fields=["snapshot_json"])
        battle = start_battle(self.battle.pk)
        self.assertEqual(tarmar_state(battle).by_id(self.seat.pk).debt, 0)

    @with_fixed_refusals
    def test_a_character_who_died_after_the_claim_cannot_start(self):
        Character.objects.filter(pk=self.character.pk).update(
            is_alive=False, death_cause="a fall"
        )
        with self.assertRaises(ValueError) as caught:
            start_battle(self.battle.pk)
        self.assertIn("services.died_since_claiming", str(caught.exception))


class ClassicFightWriteBackTest(BaseTestCase):
    """Classic battles write deaths; ST is not the record's Fatigue or Body."""

    def test_a_death_under_classic_rules_is_written_and_no_pool_is(self):
        dm = self.create_dm()
        deaths = 0
        for seed in range(1, 25):
            character = create_character(dm, name=f"Hero {seed}")
            battle = create_battle(
                dm,
                name=f"Classic {seed}",
                count=1,
                seed=seed,
                character_ids=(character.pk,),
                rules_profile=CLASSIC_PROFILE,
            )
            seat = battle.combatants.get(character=character)
            for _ in range(TURN_LIMIT):
                battle, _events = advance_turn(battle.pk)
                if battle.status in OVER:
                    break
            state = load_state(battle.state_json, CLASSIC_PROFILE)
            figure = next(one for one in state.figures if one.uid == str(seat.pk))
            character.refresh_from_db()
            self.assertEqual(character.is_alive, not figure.is_dead)
            self.assertEqual((character.fatigue_damage, character.body_damage), (0, 0))
            deaths += not character.is_alive
        self.assertGreater(deaths, 0, "no seed killed the saved character")


class StalePoolsTest(BaseTestCase):
    """An unfinished record-writing fight goes on only from the records (#842).

    Coordinator's ruling under the standing rule (Spencer may overrule): a
    fight whose seated characters' pools moved on the record since it last
    wrote them is refused, and a Game Master takes the pools from the records.
    The three ways the records moved under a fight: healing while it sat
    unfinished, a turn of another unfinished fight, and a restart's hand-back
    floored at unhurt.
    """

    def setUp(self):
        super().setUp()
        self.player = self.create_user("player")
        self.game_master = self.create_dm()
        self.character = create_character(self.player, name="Aldwin")

    def make_battle(self, name: str = "Duel", seed: int = 3) -> Battle:
        return create_battle(
            self.game_master,
            name=name,
            count=1,
            seed=seed,
            character_ids=(self.character.pk,),
        )

    def hurt(self, battle: Battle) -> Battle:
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            state = tarmar_state(battle)
            figure = state.by_id(battle.combatants.get(character=self.character).pk)
            if figure.fatigue < figure.max_fatigue or battle.status in OVER:
                return battle
        self.fail("Aldwin was never hurt")

    def assert_still_going(self, battle: Battle) -> None:
        """The fight goes on after the turn that hurt Aldwin.

        The seed and the pinned engine settle it, so a change that ends the
        fight on that turn fails here rather than skipping (#437).
        """
        self.assertNotIn(
            battle.status, OVER, "the fight ended on the turn that hurt Aldwin"
        )

    def heal(self) -> None:
        Character.objects.filter(pk=self.character.pk).update(
            fatigue_damage=0, body_damage=0
        )

    @with_fixed_refusals
    def test_a_fight_healed_while_it_sat_unfinished_is_refused(self):
        battle = self.hurt(self.make_battle())
        self.assert_still_going(battle)
        self.heal()
        turn = Battle.objects.get(pk=battle.pk).turn_number

        with self.assertRaisesMessage(StalePools, "services.stale_pools Aldwin"):
            advance_turn(battle.pk)

        self.assertEqual(Battle.objects.get(pk=battle.pk).turn_number, turn)
        self.assertEqual(stale_pools(Battle.objects.get(pk=battle.pk)), ["Aldwin"])

    def test_one_character_in_two_unfinished_fights_fights_in_one(self):
        first = self.make_battle("First")
        second = self.make_battle("Second", seed=5)
        self.assert_still_going(self.hurt(second))

        with self.assertRaises(StalePools):
            advance_turn(first.pk)

    def test_a_restart_whose_hand_back_was_floored_is_refused(self):
        self.character.fatigue_damage = 4
        self.character.save()
        battle = self.hurt(self.make_battle())
        self.heal()

        restart_battle(battle.pk, is_game_master=True)

        with self.assertRaises(StalePools):
            advance_turn(battle.pk)

    def test_the_game_master_takes_the_pools_and_the_fight_goes_on(self):
        battle = self.hurt(self.make_battle())
        self.assert_still_going(battle)
        self.heal()

        battle = resnapshot_pools(battle.pk, is_game_master=True)

        state = tarmar_state(battle)
        figure = state.by_id(battle.combatants.get(character=self.character).pk)
        self.assertEqual(
            (figure.fatigue, figure.body), (figure.max_fatigue, figure.max_body)
        )
        self.assertEqual(stale_pools(battle), [])
        note = battle.events.order_by("-sequence").first()
        assert note is not None
        self.assertTrue(says(note.message, words().services.pools_taken))
        # Nobody owes anything here, so the line says nothing of a debt.
        self.assertNotIn(sentence_parts(words().services.figure_owed)[0], note.message)
        # Nor of cleared choices: no seat had chosen (#154).
        self.assertNotIn(
            sentence_parts(words().services.choices_cleared)[0], note.message
        )
        advance_turn(battle.pk)

    @with_fixed_refusals
    def test_a_debt_the_game_master_settles_mid_fight_is_what_the_board_owes(self):
        # Borrowing (tarmar-engine #28): the board must not go on rolling
        # against, capping by or paying back a debt the record forgave.
        self.character.free_spell_points = 5
        self.character.mana_owed = 2
        self.character.save()
        battle = self.make_battle()
        seat_id = battle.combatants.get(character=self.character).pk
        self.assertEqual(tarmar_state(battle).by_id(seat_id).debt, 2)
        character_services.set_current_pools(
            self.character.pk, owed=0, is_game_master=True
        )

        with self.assertRaisesMessage(StalePools, "services.stale_pools Aldwin"):
            advance_turn(battle.pk)

        battle = resnapshot_pools(battle.pk, is_game_master=True)
        self.assertEqual(tarmar_state(battle).by_id(seat_id).debt, 0)
        note = battle.events.order_by("-sequence").first()
        assert note is not None
        self.assertIn("owed 2→0", note.message)
        self.assertEqual(stale_pools(battle), [])
        advance_turn(battle.pk)

    def test_only_a_game_master_takes_the_pools(self):
        battle = self.hurt(self.make_battle())
        self.heal()

        with self.assertRaisesMessage(
            ValueError, refusal_words().services.resnapshot_game_master_only
        ):
            resnapshot_pools(battle.pk, is_game_master=False)

    def test_nothing_to_take_is_said(self):
        battle = self.make_battle()

        with self.assertRaisesMessage(
            ValueError, refusal_words().services.pools_already_held
        ):
            resnapshot_pools(battle.pk, is_game_master=True)

    def test_a_battle_that_is_over_takes_no_pools(self):
        """Its board is how the fight came out (tarmar-studio #366), and a
        record healed since does not rewrite it."""
        battle = self.hurt(self.make_battle())
        self.heal()
        for over in OVER:
            with self.subTest(over):
                Battle.objects.filter(pk=battle.pk).update(status=over)
                board = Battle.objects.get(pk=battle.pk).state_json
                with self.assertRaisesMessage(
                    ValueError, refusal_words().services.battle_over
                ):
                    resnapshot_pools(battle.pk, is_game_master=True)
                self.assertEqual(Battle.objects.get(pk=battle.pk).state_json, board)

    def test_a_fight_nobody_touched_goes_on(self):
        """The neighbouring case: the board's own writes are never stale."""
        battle = self.make_battle()
        for _ in range(3):
            battle, _events = advance_turn(battle.pk)
            if battle.status in OVER:
                break
            self.assertEqual(stale_pools(battle), [])

    def test_a_players_own_battle_is_never_stale(self):
        battle = create_battle(
            self.player,
            name="Practice",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        self.assertFalse(battle.writes_to_records)
        advance_turn(battle.pk)
        self.heal()

        advance_turn(battle.pk)

    @with_fixed_refusals
    def test_the_page_says_so_and_offers_the_game_master_the_control(self):
        battle = self.hurt(self.make_battle())
        self.assert_still_going(battle)
        self.heal()
        self.login_as(self.game_master)

        page = self.client.get(reverse("battle:detail", args=[battle.pk]))
        refused = self.client.post(
            reverse("battle:advance", args=[battle.pk]),
            HTTP_ACCEPT="application/json",
        )
        taken = self.client.post(
            reverse("battle:resnapshot", args=[battle.pk]),
            {"next": reverse("battle:detail", args=[battle.pk])},
        )

        self.assertContains(page, 'id="battle-stale-pools"')
        self.assertContains(page, 'id="resnapshot-pools"')
        self.assertContains(page, escape(words().control.pools_changed))
        self.assertEqual(refused.status_code, 409)
        self.assertIn("services.stale_pools Aldwin", refused.json()["error"])
        # The notice and the control come with the refusal, for a page that
        # was open when the records moved (review of #842).
        self.assertIn('id="resnapshot-pools"', refused.json()["stale_html"])
        self.assertIn('id="battle-stale-pools"', refused.json()["stale_html"])
        # It overwrites the board's pools, so both copies ask first (#406).
        control_words = words().control
        for drawn in (page.content.decode(), refused.json()["stale_html"]):
            self.assertIn(
                f'data-confirm="{escape(control_words.resnapshot_confirm)}"', drawn
            )
            self.assertIn(
                f'data-confirm-label="{escape(control_words.resnapshot_confirm_button)}"',
                drawn,
            )
            self.assertIn(escape(control_words.resnapshot_button), drawn)
        self.assertFalse(refused.json()["advance"]["enabled"])
        self.assertRedirects(
            taken,
            reverse("battle:detail", args=[battle.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(stale_pools(Battle.objects.get(pk=battle.pk)), [])


@with_fixed_refusals
class StalePoolsAnsweredAlikeTest(BaseTestCase):
    """The advance and a player's choice refuse stale pools alike (#112).

    A choice resumes the paused turn, which reaches the same #842 refusal the
    advance does. The act endpoint answered it as a plain 400 with its text,
    so a Game Master choosing for a figure got no readout and no control to
    take the pools from the records; both now answer the 409 with both.
    """

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.character = create_character(self.create_user("player"), name="Aldwin")
        battle = create_battle_played_by_hand(
            self.game_master,
            name="Whose move",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        self.battle, _events = advance_turn(battle.pk)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        # The record moves under the paused fight: a wound from elsewhere.
        Character.objects.filter(pk=self.character.pk).update(fatigue_damage=1)
        self.assertEqual(stale_pools(self.battle), ["Aldwin"])
        self.login_as(self.game_master)

    def assert_refused_with_the_readout(self, response) -> None:
        self.assertEqual(response.status_code, 409, response.content)
        payload = response.json()
        self.assertIn("services.stale_pools Aldwin", payload["error"])
        self.assertFalse(payload["advance"]["enabled"])
        self.assertEqual(payload["advance"]["label"], words().control.pools_changed)
        self.assertIn('id="battle-stale-pools"', payload["stale_html"])
        self.assertIn('id="resnapshot-pools"', payload["stale_html"])

    def test_the_advance_answers_with_the_readout(self):
        response = self.client.post(
            reverse("battle:advance", args=[self.battle.pk]),
            HTTP_ACCEPT="application/json",
        )

        self.assert_refused_with_the_readout(response)

    def act(self, choice: dict):
        """Post ``choice`` to the act endpoint as the logged-in account."""
        return self.client.post(
            reverse("battle:act", args=[self.battle.pk]),
            json.dumps(choice),
            content_type="application/json",
        )

    def assert_nothing_stored_and_nothing_replays(self) -> None:
        """The refused choice is not stored, and once the Game Master takes the
        pools from the records the next advance pauses on the same figure
        again rather than playing it (#133)."""
        refused = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(refused.turn_inputs_json, {})
        events_before = refused.events.count()

        resnapshot_pools(self.battle.pk, is_game_master=True)
        advanced, events = advance_turn(self.battle.pk)

        self.assertEqual(events, [])
        self.assertEqual(advanced.status, Battle.STATUS_AWAITING)
        self.assertEqual(advanced.turn_number, self.battle.turn_number)
        self.assertEqual(
            advanced.pending_input_json["combatant_id"],
            self.battle.pending_input_json["combatant_id"],
        )
        # The take itself logs one line; no turn was played.
        self.assertEqual(advanced.events.count(), events_before + 1)

    def test_a_choice_answers_with_the_readout(self):
        response = self.act(first_option_choice(self.battle.pending_input_json))

        self.assert_refused_with_the_readout(response)
        self.assertEqual(
            Battle.objects.get(pk=self.battle.pk).turn_number, self.battle.turn_number
        )

    def test_a_refused_choice_is_not_stored_and_does_not_replay(self):
        """Issue #133: the refused choice stayed in ``turn_inputs_json``, and the
        advance after the take played it, though nobody confirmed it again."""
        response = self.act(first_option_choice(self.battle.pending_input_json))

        self.assertEqual(response.status_code, 409, response.content)
        self.assert_nothing_stored_and_nothing_replays()

    def test_a_refused_hand_off_to_the_ai_is_not_stored(self):
        """The Game Master's other way to store a choice: handing it to the AI."""
        pending = self.battle.pending_input_json

        response = self.act({**pause_answered(pending), "ai": True})

        self.assertEqual(response.status_code, 409, response.content)
        self.assert_nothing_stored_and_nothing_replays()

    def test_a_choice_refused_before_it_is_stored_never_resumes_the_turn(self):
        """The refusal comes under the lock that would store the choice, so the
        turn is never resumed and nothing is written to take back (#133)."""
        with mock.patch("battle.services.advance_turn") as resumed:
            response = self.act(first_option_choice(self.battle.pending_input_json))

        # First, so a regression says the turn was resumed, not what the
        # view made of a mock's answer.
        resumed.assert_not_called()
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(Battle.objects.get(pk=self.battle.pk).turn_inputs_json, {})

    def resumed_after_a_wound_elsewhere(self, before_the_advance=None):
        """``advance_turn`` with the record wounded first: the records moving
        between the transaction that stores a choice and the advance it
        resumes. ``before_the_advance`` runs after the wound, before it."""
        real_advance = advance_turn

        def advance(battle_id: int, **resuming):
            Character.objects.filter(pk=self.character.pk).update(fatigue_damage=2)
            if before_the_advance is not None:
                before_the_advance()
            return real_advance(battle_id, **resuming)

        return mock.patch("battle.services.advance_turn", side_effect=advance)

    def take_the_pools(self) -> None:
        """The Game Master takes the pools, so the choice passes its check.

        The take asks the awaited figure again at once, from the new pools
        (#154, #215), without another advance."""
        self.battle = resnapshot_pools(self.battle.pk, is_game_master=True)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(stale_pools(self.battle), [])

    def test_a_record_moved_after_the_choice_was_stored_takes_it_back(self):
        """The records can move between the transaction that stores the choice
        and the advance it resumes; that refusal takes the stored choice back."""
        self.take_the_pools()

        with self.resumed_after_a_wound_elsewhere():
            response = self.act(first_option_choice(self.battle.pending_input_json))

        self.assertEqual(response.status_code, 409, response.content)
        self.assert_nothing_stored_and_nothing_replays()

    def test_a_choice_stored_in_its_place_is_not_taken_back(self):
        """Only the refused submission's own choice is taken back: one another
        submission wrote under the same figure meanwhile is left alone."""
        self.take_the_pools()
        key = str(self.battle.pending_input_json["combatant_id"])
        later = {"letter": "later submission", "target_id": None}

        def a_later_submission() -> None:
            Battle.objects.filter(pk=self.battle.pk).update(
                turn_inputs_json={key: later}
            )

        with self.resumed_after_a_wound_elsewhere(a_later_submission):
            response = self.act(first_option_choice(self.battle.pending_input_json))

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            Battle.objects.get(pk=self.battle.pk).turn_inputs_json, {key: later}
        )

    def test_a_seated_player_is_refused_with_neither_readout_nor_control(self):
        """The refusal's words alone: the readout and the control that takes
        the pools from the records are a Game Master's (#842), and the take
        is refused to anyone else."""
        player = self.character.user
        battle = create_battle(
            self.game_master,
            name="Her move",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        seat = battle.combatants.get(character=self.character)
        battle.combatants.filter(pk=seat.pk).update(player=player)
        set_combatant_control_mode(battle.pk, seat.pk, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)
        Character.objects.filter(pk=self.character.pk).update(fatigue_damage=2)
        self.login_as(player)

        refused = self.client.post(
            reverse("battle:act", args=[battle.pk]),
            json.dumps(first_option_choice(battle.pending_input_json)),
            content_type="application/json",
        )
        taken = self.client.post(reverse("battle:resnapshot", args=[battle.pk]))

        self.assertEqual(refused.status_code, 409, refused.content)
        payload = refused.json()
        self.assertIn("services.stale_pools Aldwin", payload["error"])
        self.assertIsNone(payload["advance"])
        self.assertEqual(payload["stale_html"], "")
        self.assertEqual(taken.status_code, 403)
        self.assertEqual(stale_pools(Battle.objects.get(pk=battle.pk)), ["Aldwin"])
        # The player's refused choice is not stored either (#133).
        self.assertEqual(Battle.objects.get(pk=battle.pk).turn_inputs_json, {})


class SeatedChoicesClearedTest(BaseTestCase):
    """A rewrite of the board clears every seat's stored choice (issue #154).

    A choice is stored against a menu built from the board as it stood. The
    Game Master's take of the pools from the records rewrote the board and
    kept the choices seated before the refusal, so the next advance played
    them under the new pools though nobody confirmed them again; a figure
    taken off the board is the same rewrite.
    """

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        player = self.create_user("player")
        self.aldwin = create_character(player, name="Aldwin")
        self.brand = create_character(player, name="Brand")
        battle = create_battle_played_by_hand(
            self.game_master,
            name="Two seats",
            count=1,
            seed=3,
            character_ids=(self.aldwin.pk, self.brand.pk),
        )
        self.opening, _events = advance_turn(battle.pk)
        self.assertEqual(self.opening.status, Battle.STATUS_AWAITING)
        self.first_seat = self.opening.pending_input_json["combatant_id"]
        self.login_as(self.game_master)
        # The first seat chooses, and the turn goes on to the next one.
        accepted = self.act(first_option_choice(self.opening.pending_input_json))
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.battle = Battle.objects.get(pk=battle.pk)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertNotEqual(
            self.battle.pending_input_json["combatant_id"], self.first_seat
        )
        self.assertEqual(list(self.battle.turn_inputs_json), [str(self.first_seat)])

    def act(self, choice: dict):
        """Post ``choice`` to the act endpoint as the logged-in account."""
        return self.client.post(
            reverse("battle:act", args=[self.battle_pk()]),
            json.dumps(choice),
            content_type="application/json",
        )

    def battle_pk(self) -> int:
        """The battle under test, before and after ``self.battle`` is read."""
        return self.opening.pk

    def assert_every_seat_chooses_again(self, note_payload_key: str) -> None:
        """Nothing stored, the line on ``note_payload_key`` says the choices
        were cleared, and the battle already waits on the first seat again
        with a fresh menu (#215) instead of playing its old choice, with no
        turn played to get there."""
        cleared = Battle.objects.get(pk=self.battle_pk())
        self.assertEqual(cleared.turn_inputs_json, {})
        note = cleared.events.filter(payload__has_key=note_payload_key).get()
        self.assertTrue(says(note.message, words().services.choices_cleared))
        self.assertEqual(cleared.status, Battle.STATUS_AWAITING)
        self.assertEqual(cleared.turn_number, self.opening.turn_number)
        self.assertEqual(cleared.pending_input_json["combatant_id"], self.first_seat)
        self.assertTrue(cleared.pending_input_json["candidates"])

    def test_the_take_clears_the_choices_seated_before_the_refusal(self):
        # The record moves; the second seat's choice is refused as stale.
        Character.objects.filter(pk=self.aldwin.pk).update(fatigue_damage=1)
        refused = self.act(first_option_choice(self.battle.pending_input_json))
        self.assertEqual(refused.status_code, 409, refused.content)
        self.assertEqual(
            list(Battle.objects.get(pk=self.battle_pk()).turn_inputs_json),
            [str(self.first_seat)],
        )

        taken = resnapshot_pools(self.battle_pk(), is_game_master=True)

        note = taken.events.filter(payload__has_key="resnapshot").get()
        self.assertTrue(says(note.message, words().services.pools_taken))
        self.assert_every_seat_chooses_again("resnapshot")

    def test_a_player_cannot_take_the_pools_or_clear_the_choices(self):
        Character.objects.filter(pk=self.aldwin.pk).update(fatigue_damage=1)

        with self.assertRaisesMessage(
            ValueError, refusal_words().services.resnapshot_game_master_only
        ):
            resnapshot_pools(self.battle_pk(), is_game_master=False)

        self.assertEqual(
            list(Battle.objects.get(pk=self.battle_pk()).turn_inputs_json),
            [str(self.first_seat)],
        )

    def test_a_figure_taken_off_the_board_clears_the_other_seats_choices(self):
        seats = dict(
            self.battle.combatants.filter(character__isnull=False).values_list(
                "character_id", "pk"
            )
        )
        leaving = (
            self.brand if seats[self.aldwin.pk] == self.first_seat else self.aldwin
        )

        self.assertTrue(withdraw_from_fight(self.battle_pk(), leaving, by=leaving.user))

        self.assert_every_seat_chooses_again("withdrawn")

    def test_asking_again_keeps_nothing_of_the_turn_it_ran(self):
        """Review of #215: the turn run to find the next seat ran on lists it
        shared with the saved board, so what a figure did before the awaited
        seat (entering hand-to-hand, a continuing spell) was saved with the
        ruling, and played again when the turn was played for real."""
        fighter = (
            self.battle.combatants.exclude(character__in=(self.aldwin, self.brand))
            .get()
            .pk
        )
        set_combatant_control_mode(self.battle_pk(), fighter, control.AUTOMATIC)
        manual = manual_controllers(Battle.objects.get(pk=self.battle_pk()))
        self.assertNotIn(fighter, manual)
        before = Battle.objects.get(pk=self.battle_pk()).state_json
        real_run = profiles.TarmarProfile.run_turn
        runs = []

        def run_turn(profile, state, roller, decide, choose_retreat=None):
            # The AI's figure enters hand-to-hand with a seat before the
            # awaited seat acts, as the engine itself enters it.
            by_id = {figure.combatant_id: figure for figure in state.combatants}
            TurnRunner._enter_hth(by_id[fighter], by_id[next(iter(manual))])
            runs.append(state)
            return real_run(profile, state, roller, decide, choose_retreat)

        with mock.patch.object(profiles.TarmarProfile, "run_turn", run_turn):
            set_hth_agreement(
                self.battle_pk(),
                Actor(user=self.game_master, guest_key=""),
                agreed=True,
                whole_battle=True,
            )

        self.assertTrue(runs, "the ruling ran the turn to ask a seat again")
        self.assertEqual(
            Battle.objects.get(pk=self.battle_pk()).status, Battle.STATUS_AWAITING
        )
        after = Battle.objects.get(pk=self.battle_pk()).state_json
        # The ruling's own record: its line in the log, numbered on the board.
        self.assertEqual(after.pop("next_sequence"), before.pop("next_sequence") + 1)
        self.assertEqual(after, before)


class DemotedMakerStopsWritingTest(BaseTestCase):
    """A record-writing fight re-reads its maker's role on every write-back.

    Review of #837: ``writes_to_records`` is fixed when the battle is made,
    so a Game Master demoted mid-fight went on writing wounds and deaths to
    other players' characters, and a battle that counted only because he ran
    it went on counting.
    """

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.player = self.create_user("player")
        self.theirs = create_character(self.player, name="Brenna")
        self.mine = create_character(self.game_master, name="Gorm")

    def demote(self) -> None:
        self.game_master.is_dm = False
        self.game_master.save(update_fields=["is_dm"])

    def play(self, battle: Battle) -> Battle:
        for _ in range(TURN_LIMIT):
            battle, _events = advance_turn(battle.pk)
            if battle.status in OVER:
                break
        return battle

    def test_a_battle_he_ran_stops_counting(self):
        battle = create_battle(
            self.game_master,
            name="Run",
            count=1,
            seed=3,
            character_ids=(self.theirs.pk,),
        )
        self.assertTrue(battle.writes_to_records)
        self.demote()

        battle = self.play(battle)

        self.theirs.refresh_from_db()
        self.assertEqual(
            (self.theirs.fatigue_damage, self.theirs.body_damage, self.theirs.is_alive),
            (0, 0, True),
        )
        self.assertEqual(
            withheld_characters(battle),
            {self.theirs.pk: words().services.withheld_not_game_master},
        )
        notes = battle.events.filter(payload__records_withheld=self.theirs.pk)
        self.assertEqual(notes.count(), 1, "said once, however many turns")
        self.assertTrue(says(notes.get().message, words().services.records_withheld))
        self.assertEqual(stale_pools(battle), [], "a withheld record is never stale")

    def test_a_session_fight_keeps_writing_his_own_character_only(self):
        battle = create_battle(
            self.game_master,
            name="Session",
            count=1,
            seed=3,
            character_ids=(self.theirs.pk, self.mine.pk),
        )
        GMSession.objects.create(user=self.game_master, name="s", battle=battle)
        self.demote()

        self.assertEqual(
            withheld_characters(battle),
            {self.theirs.pk: words().services.withheld_other_players},
        )
        battle = self.play(battle)

        self.theirs.refresh_from_db()
        self.assertEqual((self.theirs.fatigue_damage, self.theirs.body_damage), (0, 0))

    def test_a_game_master_who_keeps_the_role_keeps_writing(self):
        """The neighbouring case: nothing withheld while the role holds."""
        battle = create_battle(
            self.game_master,
            name="Run",
            count=1,
            seed=3,
            character_ids=(self.theirs.pk,),
        )

        self.assertEqual(withheld_characters(battle), {})
        battle = self.play(battle)

        self.theirs.refresh_from_db()
        self.assertTrue(
            self.theirs.fatigue_damage
            or self.theirs.body_damage
            or not self.theirs.is_alive
        )
        self.assertFalse(
            battle.events.filter(payload__has_key="records_withheld").exists()
        )


class StaleNoticeOnEveryPayloadTest(BaseTestCase):
    """Second review of #842: the notice rides on every battle response.

    While a turn waits on a player's move the Game Master's page polls, and
    its button reads "Waiting on ...": with the notice only on a refused
    Advance, nothing on that page ever said the records had moved.
    """

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.player = self.create_user("player")
        self.character = create_character(self.player, name="Aldwin")
        self.battle = create_battle(
            self.game_master,
            name="Duel",
            count=1,
            seed=3,
            character_ids=(self.character.pk,),
        )
        self.login_as(self.game_master)

    def poll(self):
        return self.client.get(reverse("battle:state", args=[self.battle.pk])).json()

    def test_a_fight_nobody_touched_carries_an_empty_notice(self):
        self.assertEqual(self.poll()["stale_html"], "")

    def test_a_poll_after_the_records_moved_carries_the_notice_and_the_control(self):
        # The record moves under the fight: a wound from elsewhere.
        character_services.record_fight(
            FightReport(
                character_id=self.character.pk, fight="Elsewhere", turn=1, body_lost=5
            )
        )
        Battle.objects.filter(pk=self.battle.pk).update(status=Battle.STATUS_AWAITING)

        payload = self.poll()

        self.assertIn('id="battle-stale-pools"', payload["stale_html"])
        self.assertIn('id="resnapshot-pools"', payload["stale_html"])
        self.assertEqual(payload["advance"]["label"], words().control.pools_changed)

    def test_the_notice_carries_a_key_that_holds_still_between_polls(self):
        """#134: the notice's HTML changes on every render, its key does not.

        Django masks the form's CSRF token afresh each render, so battle.js
        compares the notice's ``data-record`` instead of its HTML.
        """
        character_services.record_fight(
            FightReport(
                character_id=self.character.pk, fight="Elsewhere", turn=1, body_lost=5
            )
        )
        Battle.objects.filter(pk=self.battle.pk).update(status=Battle.STATUS_AWAITING)

        first, second = self.poll(), self.poll()

        self.assertNotEqual(first["stale_html"], second["stale_html"])
        self.assertEqual(
            first["advance"]["stale_record"], second["advance"]["stale_record"]
        )
        self.assertEqual(
            json.loads(first["advance"]["stale_record"]),
            {
                "moved": ["Aldwin"],
                "resnapshot_url": reverse("battle:resnapshot", args=[self.battle.pk]),
            },
        )
        self.assertIn(
            f'data-record="{escape(first["advance"]["stale_record"])}"',
            first["stale_html"],
        )
