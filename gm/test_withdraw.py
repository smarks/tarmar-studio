"""A player withdraws their character from a Game Master's session (#871).

Ruling: a player's withdrawal leaves the session's records intact. Only the
``GMSession.characters`` link goes; the history, the ``SessionCharacter``
row and any fight stay.
"""

from unittest.mock import patch

from django.urls import reverse

from battle import control, push_menu
from battle.models import Battle, BattleEvent
from battle.profiles import for_battle, shown_state
from battle.refusal_words import refusal_words
from battle.services import (
    _finish_turn_at_a_push,
    advance_turn,
    record_player_action,
    restart_battle,
    results_recorded,
    set_combatant_control_mode,
    surrender,
    take_seat,
    withdraw_from_fight,
)
from battle.wording import words
from characters.models import Character
from common.roles import AI_GAME_MASTER
from common.test_helpers import BaseTestCase, create_character, sentence_parts

from .fight import start_fight
from .models import GMSession, SessionCharacter
from .retrieval import (
    READER_ONLY_KINDS,
    SESSION_NOTICE_KIND,
    is_played_entry,
    model_messages,
)
from .roster import roster
from .summary import entries_to_fold
from .test_campaign_continue import played_session
from .test_fight import play_turn
from .turn_engine.history import model_history
from .turn_engine.state import continue_campaign, previous_campaign, recap_pending
from .views import _unplayed_continuation
from .withdraw import holding_sessions, withdraw

HOLDING_LIST = 'id="sessions-holding"'

#: More pauses than the fight takes to reach the push it is played to.
PAUSE_LIMIT = 60


def on_board(battle: Battle) -> set[int]:
    """The figures the battle's stored board holds."""
    battle = Battle.objects.get(pk=battle.pk)
    state = for_battle(battle).load(battle.state_json)
    return {figure.combatant_id for figure in state.combatants}


def at_a_push_after_a_blow(battle: Battle, seat_id: int, game_master):
    """Play the fight to a push that is asked about after the seat's figure
    was struck that turn; the figure, as the page shows it then."""
    for _pause in range(PAUSE_LIMIT):
        battle.refresh_from_db()
        pending = battle.pending_input_json
        if not pending:
            advance_turn(battle.pk)
            continue
        if push_menu.asks_about_a_push(pending["candidates"]):
            began = for_battle(battle).load(battle.state_json).by_id(seat_id)
            shown = shown_state(battle).by_id(seat_id)
            if shown.fatigue < began.fatigue:
                return shown
        record_player_action(
            battle.pk,
            game_master,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter="",
            as_ai=True,
        )
    raise AssertionError("no push was asked about after a blow to the figure")


class WithdrawTest(BaseTestCase):
    """The sheet lists the sessions holding the character; the owner withdraws."""

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="warden")
        self.player = self.create_user(username="alice")
        self.character = create_character(self.player, name="Aldwin")
        self.session = GMSession.objects.create(
            user=self.game_master, name="The Barrow"
        )
        self.session.characters.add(self.character)
        self.session.history = [{"role": "assistant", "content": "Aldwin enters."}]
        self.session.save()
        SessionCharacter.objects.create(
            session=self.session,
            character=self.character,
            label="the knight",
            game_master_skill_points=3,
        )

    def sheet(self, user) -> str:
        self.logout()
        self.login_as(user)
        response = self.client.get(reverse("characters:edit", args=[self.character.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def post_withdraw(self, user, session_id: object):
        self.logout()
        self.login_as(user)
        return self.client.post(
            reverse("gm:character_withdraw", args=[self.character.pk]),
            {"session_id": session_id},
        )

    def test_the_owner_sees_the_session_and_its_game_master(self) -> None:
        html = self.sheet(self.player)
        self.assertIn(HOLDING_LIST, html)
        self.assertIn("<strong>The Barrow</strong>, run by warden", html)
        self.assertIn("Withdraw from this session", html)

    def test_nobody_else_sees_the_list(self) -> None:
        self.assertNotIn(HOLDING_LIST, self.sheet(self.game_master))
        self.assertEqual(holding_sessions(self.character, self.game_master), [])

    def test_a_players_own_session_is_not_listed(self) -> None:
        own = GMSession.objects.create(user=self.player, name="Mine")
        own.characters.add(self.character)
        listed = holding_sessions(self.character, self.player)
        self.assertEqual([entry.session for entry in listed], [self.session])

    def test_withdrawing_removes_the_link_and_keeps_the_records(self) -> None:
        response = self.post_withdraw(self.player, self.session.pk)
        self.assertRedirects(
            response,
            reverse("characters:edit", args=[self.character.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(self.session.characters.filter(pk=self.character.pk).exists())
        self.session.refresh_from_db()
        # Nothing recorded is taken away; the withdrawal is added after it.
        self.assertEqual(
            self.session.history[0], {"role": "assistant", "content": "Aldwin enters."}
        )
        self.assertEqual(len(self.session.history), 2)
        link = SessionCharacter.objects.get(
            session=self.session, character=self.character
        )
        self.assertEqual((link.label, link.game_master_skill_points), ("the knight", 3))
        self.assertNotIn(HOLDING_LIST, self.sheet(self.player))

    def test_a_game_master_reattaching_brings_the_label_back(self) -> None:
        withdraw(self.character, self.session.pk, self.player)
        self.session.characters.add(self.character)
        (entry,) = roster(self.session)
        self.assertEqual(entry.label, "the knight")

    def test_only_the_owner_withdraws(self) -> None:
        stranger = self.create_user(username="bob")
        self.assertEqual(self.post_withdraw(stranger, self.session.pk).status_code, 404)
        self.assertEqual(
            self.post_withdraw(self.game_master, self.session.pk).status_code, 404
        )
        self.assertTrue(self.session.characters.filter(pk=self.character.pk).exists())
        with self.assertRaises(PermissionError):
            withdraw(self.character, self.session.pk, stranger)

    def test_a_session_that_does_not_hold_it_changes_nothing(self) -> None:
        other = GMSession.objects.create(user=self.game_master, name="Elsewhere")
        self.assertFalse(withdraw(self.character, other.pk, self.player))
        self.assertEqual(self.post_withdraw(self.player, "nine").status_code, 400)
        self.assertTrue(self.session.characters.filter(pk=self.character.pk).exists())

    def test_the_sheet_links_the_owner_to_the_fight_they_sit_in(self) -> None:
        battle = start_fight(self.session, foes_text="a gray wolf", seed=2).battle
        html = self.sheet(self.player)
        self.assertIn(
            f'<a class="sessions-holding-fight" href="/tarmar/battles/{battle.pk}/">',
            html,
        )
        (entry,) = holding_sessions(self.character, self.player)
        self.assertEqual(entry.battle, battle)


class WithdrawMidFightTest(BaseTestCase):
    """The withdrawal wins (#871 review; the reviewer's probed sequence).

    Coordinator's ruling under the standing rule, Spencer may overrule: the
    figure leaves the live fight, logged; the fight writes nothing more to
    the record; a Game Master's hold on the seat is released; and no Game
    Master takes the seat of a character withdrawn from the session.
    """

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="warden")
        self.player = self.create_user(username="alice")
        self.aldwin = create_character(self.player, name="Aldwin")
        self.brand = create_character(self.game_master, name="Brand")
        self.session = GMSession.objects.create(user=self.game_master, name="Road")
        self.session.characters.add(self.aldwin, self.brand)
        self.battle = start_fight(self.session, foes_text="a gray wolf", seed=3).battle
        self.seat = self.battle.combatants.get(character=self.aldwin)

    def on_board(self) -> set[int]:
        return on_board(self.battle)

    def test_withdraw_then_advance_then_take(self) -> None:
        take_seat(self.battle.pk, self.seat.pk, game_master=self.game_master)
        self.aldwin.refresh_from_db()
        record_before = (
            self.aldwin.fatigue_damage,
            self.aldwin.body_damage,
            self.aldwin.is_alive,
        )
        self.assertTrue(withdraw(self.aldwin, self.session.pk, self.player))

        # Off the board, logged, and the hold back with the owner.
        self.assertNotIn(self.seat.pk, self.on_board())
        self.seat.refresh_from_db()
        self.assertEqual(self.seat.player, self.player)
        (line,) = BattleEvent.objects.filter(
            battle=self.battle, payload__has_key="withdrawn"
        )
        self.assertEqual(
            line.message,
            words().services.leaves_fight.format(name="Aldwin", owner="alice"),
        )

        # The fight goes on without him, to its end, and writes nothing more.
        battle = Battle.objects.get(pk=self.battle.pk)
        for _turn in range(60):
            if battle.is_over:
                break
            battle = play_turn(battle, self.game_master)
        self.aldwin.refresh_from_db()
        self.assertEqual(
            (self.aldwin.fatigue_damage, self.aldwin.body_damage, self.aldwin.is_alive),
            record_before,
        )
        if not battle.is_over:
            with self.assertRaisesMessage(
                ValueError,
                refusal_words().services.withdrawn_seat.format(
                    name=self.seat.display_name
                ),
            ):
                take_seat(self.battle.pk, self.seat.pk, game_master=self.game_master)

    def test_the_game_master_cannot_take_the_withdrawn_seat(self) -> None:
        withdraw(self.aldwin, self.session.pk, self.player)
        with self.assertRaisesMessage(
            ValueError,
            refusal_words().services.withdrawn_seat.format(name=self.seat.display_name),
        ):
            take_seat(self.battle.pk, self.seat.pk, game_master=self.game_master)
        self.login_as(self.game_master)
        state = self.client.get(f"/tarmar/battles/{self.battle.pk}/state/").json()
        (offer,) = [
            seat for seat in state["seats"] if seat["combatant_id"] == self.seat.pk
        ]
        self.assertEqual(offer["take_seat_url"], "")

    def test_one_who_surrendered_first_is_let_go_as_fully(self) -> None:
        """Off the board already (#411), so the seat goes back, the log says
        so, and a restart leaves the record alone, as after any withdrawal."""
        take_seat(self.battle.pk, self.seat.pk, game_master=self.game_master)
        battle = Battle.objects.get(pk=self.battle.pk)
        (figure,) = [
            figure
            for figure in battle.state_json["combatants"]
            if figure["combatant_id"] == self.seat.pk
        ]
        figure["fatigue"] -= 5
        battle.save()
        Character.objects.filter(pk=self.aldwin.pk).update(fatigue_damage=5)
        set_combatant_control_mode(battle.pk, self.seat.pk, control.MANUAL)
        surrender(battle.pk, self.seat.pk)

        withdraw(self.aldwin, self.session.pk, self.player)

        self.seat.refresh_from_db()
        self.assertEqual(self.seat.player, self.player)
        (line,) = BattleEvent.objects.filter(
            battle=battle, payload__has_key="withdrawn"
        )
        self.assertEqual(
            line.message,
            words().services.withdrawn_after_surrender.format(
                name="Aldwin", owner="alice"
            ),
        )
        restart_battle(battle.pk, is_game_master=True)
        self.aldwin.refresh_from_db()
        self.assertEqual(self.aldwin.fatigue_damage, 5)
        self.assertNotIn(self.seat.pk, self.on_board())

    def await_the_withdrawn_figure(self) -> None:
        """The turn paused on the leaver, its own choice already stored."""
        Battle.objects.filter(pk=self.battle.pk).update(
            status=Battle.STATUS_AWAITING,
            pending_input_json={"combatant_id": self.seat.pk, "turn": 1},
            turn_inputs_json={str(self.seat.pk): {"letter": "a"}},
        )

    def test_an_awaited_choice_for_the_withdrawn_figure_is_let_go(self) -> None:
        self.await_the_withdrawn_figure()
        withdraw(self.aldwin, self.session.pk, self.player)
        battle = Battle.objects.get(pk=self.battle.pk)
        # The next seat the turn stops for is asked at once, without another
        # Advance (#215), and no turn was played to find it.
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(
            battle.pending_input_json["combatant_id"],
            self.battle.combatants.get(character=self.brand).pk,
        )
        self.assertTrue(battle.pending_input_json["candidates"])
        self.assertEqual(battle.turn_number, self.battle.turn_number)
        self.assertEqual(battle.turn_inputs_json, {})
        # Only the leaver had chosen, so no other seat's choice was cleared
        # and the line does not say so (#154).
        (line,) = BattleEvent.objects.filter(
            battle=self.battle, payload__has_key="withdrawn"
        )
        self.assertNotIn(
            sentence_parts(words().services.choices_cleared)[0], line.message
        )

    def test_with_nobody_left_to_ask_the_battle_waits_for_the_advance(self) -> None:
        # Brand's seat goes to the AI, so nobody is left whom the turn would
        # stop for: the withdrawal leaves the battle between turns and plays
        # no turn of its own (#215).
        set_combatant_control_mode(
            self.battle.pk,
            self.battle.combatants.get(character=self.brand).pk,
            control.AUTOMATIC,
        )
        self.await_the_withdrawn_figure()
        lines_before = BattleEvent.objects.filter(battle=self.battle).count()
        withdraw(self.aldwin, self.session.pk, self.player)
        battle = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_PAUSED)
        self.assertEqual(battle.pending_input_json, {})
        self.assertEqual(battle.turn_inputs_json, {})
        self.assertEqual(battle.turn_number, self.battle.turn_number)
        self.assertEqual(
            BattleEvent.objects.filter(battle=self.battle).count(), lines_before + 1
        )

    def test_a_restart_keeps_the_withdrawn_off_the_board(self) -> None:
        withdraw(self.aldwin, self.session.pk, self.player)
        restart_battle(self.battle.pk, is_game_master=True)
        self.assertNotIn(self.seat.pk, self.on_board())
        self.assertTrue(
            BattleEvent.objects.filter(
                battle=self.battle, payload__has_key="withdrawn_kept_off"
            ).exists()
        )

    def test_the_withdrawal_is_recorded_on_the_character_and_in_the_session(
        self,
    ) -> None:
        withdraw(self.aldwin, self.session.pk, self.player)
        self.aldwin.refresh_from_db()
        entry = self.aldwin.history[-1]
        self.assertEqual(
            (entry["field"], entry["old"], entry["new"], entry["by"]),
            (f"{AI_GAME_MASTER} session", "Road", "withdrawn", "alice"),
        )
        self.session.refresh_from_db()
        self.assertEqual(
            self.session.history[-1],
            {
                "role": "assistant",
                "kind": SESSION_NOTICE_KIND,
                "content": "alice withdrew Aldwin from this session; Aldwin's "
                "sheet no longer comes to the table.",
            },
        )

    def test_the_withdrawal_notice_never_reaches_the_model(self) -> None:
        # Second review of #871: filed as the assistant with no kind, the
        # line went to the model as its own words and showed as a GM reply.
        self.session.history = [
            {"role": "user", "content": "We ride on."},
            {"role": "assistant", "content": "The road bends north."},
        ]
        self.session.save()
        withdraw(self.aldwin, self.session.pk, self.player)
        self.session.refresh_from_db()
        line = "alice withdrew Aldwin from this session"
        self.assertIn(line, self.session.history[-1]["content"])
        for wire in (
            model_history(self.session.history),
            model_messages(self.session.history, num_ctx=65536),
            entries_to_fold(self.session.history, already_folded=0),
        ):
            self.assertFalse(
                any(line in str(entry.get("content", "")) for entry in wire), wire
            )
        # The Game Master reading the session sees it, as a notice.
        self.login_as(self.game_master)
        page = self.client.get(reverse("gm:chat") + f"?session={self.session.pk}")
        html = page.content.decode()
        # Each entry names its turn since #89, so the match stops at the class.
        self.assertIn('<div class="message assistant notice" data-history-turn=', html)
        self.assertIn(line, html)

    def test_a_finished_fight_is_left_as_it_ended(self) -> None:
        Battle.objects.filter(pk=self.battle.pk).update(status=Battle.STATUS_FINISHED)
        withdraw(self.aldwin, self.session.pk, self.player)
        self.assertIn(self.seat.pk, self.on_board())
        self.assertFalse(
            withdraw_from_fight(self.battle.pk, self.aldwin, by=self.player)
        )

    def hurt_on_the_board(self, battle: Battle, *characters: Character) -> None:
        """Take 5 fatigue from each one's figure; the caller saves the battle."""
        hurt = set(
            battle.combatants.filter(character__in=characters).values_list(
                "pk", flat=True
            )
        )
        for figure in battle.state_json["combatants"]:
            if figure["combatant_id"] in hurt:
                figure["fatigue"] -= 5

    def end_the_fight_with_both_hurt(self) -> Battle:
        """The fight over, 5 fatigue gone from Aldwin and from Brand, on the
        board and on their records."""
        battle = Battle.objects.get(pk=self.battle.pk)
        self.hurt_on_the_board(battle, self.aldwin, self.brand)
        battle.status = Battle.STATUS_FINISHED
        battle.save()
        Character.objects.filter(pk__in=(self.aldwin.pk, self.brand.pk)).update(
            fatigue_damage=5
        )
        return battle

    def test_a_restart_leaves_the_record_of_one_withdrawn_after_the_end(self) -> None:
        """The figure stays on the finished board, and its wounds are still the
        record's to keep (tarmar-studio #413)."""
        self.end_the_fight_with_both_hurt()
        withdraw(self.aldwin, self.session.pk, self.player)
        self.aldwin.refresh_from_db()
        history = list(self.aldwin.history)

        restart_battle(self.battle.pk, is_game_master=True)

        self.aldwin.refresh_from_db()
        self.assertEqual(self.aldwin.fatigue_damage, 5)
        self.assertEqual(self.aldwin.history, history)
        self.assertNotIn(self.seat.pk, self.on_board())
        # Brand is still in the session, and fights the replay unhurt.
        self.brand.refresh_from_db()
        self.assertEqual(self.brand.fatigue_damage, 0)

    def test_one_who_rejoins_a_finished_fight_is_restarted_with_it(self) -> None:
        self.end_the_fight_with_both_hurt()
        withdraw(self.aldwin, self.session.pk, self.player)
        self.session.characters.add(self.aldwin)
        restart_battle(self.battle.pk, is_game_master=True)
        self.aldwin.refresh_from_db()
        self.assertEqual(self.aldwin.fatigue_damage, 0)
        self.assertIn(self.seat.pk, self.on_board())

    def test_a_restart_stays_a_game_masters_once_the_hurt_have_left(self) -> None:
        """Taking the hurt characters out of the session opens no way round,
        though one of them left the board by surrender."""
        battle = Battle.objects.get(pk=self.battle.pk)
        self.hurt_on_the_board(battle, self.aldwin)
        battle.save()
        set_combatant_control_mode(battle.pk, self.seat.pk, control.MANUAL)
        battle, _events = surrender(battle.pk, self.seat.pk)
        self.session.characters.remove(self.aldwin, self.brand)
        self.assertTrue(results_recorded(battle))
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.results_recorded
        ):
            restart_battle(battle.pk)


class WithdrawAtAPushTest(BaseTestCase):
    """The turn has stopped for a push with its blows on the page (#385)."""

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="keeper")
        self.player = self.create_user(username="alice")
        self.aldwin = create_character(self.player, name="Aldwin")
        self.brand = create_character(self.game_master, name="Brand")
        self.session = GMSession.objects.create(user=self.game_master, name="Road")
        self.session.characters.add(self.aldwin, self.brand)
        # A fight whose first turn strikes Aldwin and asks about a push.
        self.battle = start_fight(
            self.session, foes_text="two gray wolves", seed=2
        ).battle
        self.seat = self.battle.combatants.get(character=self.aldwin)

    def test_the_withdrawn_take_the_wounds_the_page_has_shown(self) -> None:
        """The turn stops for a push after every blow of it, so withdrawing
        there leaves with those blows on the sheet (tarmar-studio #385)."""
        shown = at_a_push_after_a_blow(self.battle, self.seat.pk, self.game_master)
        self.aldwin.refresh_from_db()
        left = self.aldwin.current_fatigue
        assert left is not None
        self.assertLess(shown.fatigue, left)
        withdraw(self.aldwin, self.session.pk, self.player)
        self.aldwin.refresh_from_db()
        self.assertEqual(self.aldwin.current_fatigue, shown.fatigue)
        self.assertNotIn(self.seat.pk, on_board(self.battle))

    def test_a_push_that_ends_the_fight_leaves_the_withdrawn_their_wounds(
        self,
    ) -> None:
        """The withdrawal finishes the turn, and the fight with it, so the
        figure stays on the finished board; a restart takes nothing back
        (tarmar-studio #413)."""
        at_a_push_after_a_blow(self.battle, self.seat.pk, self.game_master)

        def ends_the_fight(battle: Battle):
            battle, events = _finish_turn_at_a_push(battle)
            battle.status = Battle.STATUS_FINISHED
            battle.save()
            return battle, events

        with patch("battle.services._finish_turn_at_a_push", ends_the_fight):
            withdraw(self.aldwin, self.session.pk, self.player)
        self.assertIn(self.seat.pk, on_board(self.battle))
        self.aldwin.refresh_from_db()
        wounds = self.aldwin.fatigue_damage
        self.assertGreater(wounds, 0)
        restart_battle(self.battle.pk, is_game_master=True)
        self.aldwin.refresh_from_db()
        self.assertEqual(self.aldwin.fatigue_damage, wounds)

    def test_the_withdrawal_wins_over_records_that_moved(self) -> None:
        """The turn cannot be finished then, and the figure still leaves."""
        at_a_push_after_a_blow(self.battle, self.seat.pk, self.game_master)
        Character.objects.filter(pk=self.brand.pk).update(fatigue_damage=3)
        withdraw(self.aldwin, self.session.pk, self.player)
        self.assertNotIn(self.seat.pk, on_board(self.battle))


class WithdrawalIsNotPlayTest(BaseTestCase):
    """A reader-only notice never counts as play (third review of #871).

    The reviewer's probe: a continuation, a character attached and then
    withdrawn before any turn. The notice used to count as play, so the
    recap stopped being pending (the model would start with no story) and a
    second "Continue" opened yet another continuation.
    """

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="warden")
        self.player = self.create_user(username="alice")
        self.aldwin = create_character(self.player, name="Aldwin")
        self.previous = played_session(self.game_master)
        self.continuation = continue_campaign(self.previous, None)
        self.continuation.characters.add(self.aldwin)

    def test_a_continuation_with_only_a_withdrawal_notice_is_unplayed(self) -> None:
        self.assertTrue(recap_pending(self.continuation))
        self.assertTrue(withdraw(self.aldwin, self.continuation.pk, self.player))
        self.continuation.refresh_from_db()
        self.assertEqual(
            [entry.get("kind") for entry in self.continuation.history],
            [SESSION_NOTICE_KIND],
        )
        self.assertTrue(recap_pending(self.continuation))
        self.assertEqual(_unplayed_continuation(self.previous), self.continuation)
        carry = previous_campaign(self.game_master)
        assert carry is not None
        self.assertEqual(carry.session, self.previous)

    def test_every_reader_only_kind_is_not_play(self) -> None:
        # After the rebase onto batch D2 its fight-verdict kind joins
        # READER_ONLY_KINDS, and this covers it with no change here.
        for kind in READER_ONLY_KINDS:
            self.assertFalse(
                is_played_entry({"role": "assistant", "kind": kind, "content": "x"}),
                kind,
            )
        self.assertTrue(is_played_entry({"role": "assistant", "content": "x"}))
        self.assertFalse(
            is_played_entry({"role": "user", "kind": "canon", "content": "x"})
        )
