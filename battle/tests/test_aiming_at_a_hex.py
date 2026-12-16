"""A player may aim a spell at any hex, empty or not (#365).

The engine's menu offers an aimed spell at each enemy. A choice may name a hex
in place of the figure; the studio asks the engine about it
(``policy.aim_refusal``), keeps it with the turn's inputs so a replay uses it,
and has the engine make the cast (``policy.aimed_at_hex``).
"""

import json

from django.db import transaction
from django.test import SimpleTestCase
from django.urls import reverse
from tarmar_engine import policy
from tarmar_engine.state import ContestState

from battle import turn_menu
from battle.engine.state import BattleState
from battle.log_lines import readable_log
from battle.models import Battle
from battle.persistence import TARMAR_PROFILE
from battle.services import TARGET_HEX_KEY, advance_turn, start_battle
from battle.tests.choice_bodies import pause_answered
from battle.tests.test_lobby import classic_lobby, started_battle_with_player
from battle.tests.test_viewmodel import tarmar_combatant
from battle.viewmodel import tarmar_view
from common.test_helpers import BaseTestCase

from .fixed_refusals import with_fixed_refusals
from .magic_fixtures import seated_rules
from .rulings_words import with_fixed_words, with_shipped_words
from .test_log_lines import with_option_words
from .test_spell_on_a_friend import CAST, HEALER

EMPTY_HEX = [2, -2]


class AimingAtAHexTest(BaseTestCase):
    """A seated caster's choice of a hex, through the act endpoint."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        # The caster at the centre and the enemy out of reach, both standing.
        for entry in battle.state_json["combatants"]:
            entry.update(
                dict.fromkeys(("move_walk", "move_jog", "move_run", "move_sprint"), 0)
            )
            entry.update(q=-4, r=0)
            if entry["combatant_id"] == self.seat.pk:
                entry.update(HEALER, q=0, r=0)
        battle.save(update_fields=["state_json"])
        self.battle, _events = advance_turn(battle.pk)
        self.login_as(self.player)

    def act(self, **choice):
        """The act endpoint's answer to a Fire Missile, ``choice`` changed in it."""
        return self.post_json(
            reverse("battle:act", args=[self.battle.pk]),
            {
                **pause_answered(self.battle.pending_input_json),
                "letter": CAST,
                "spell_key": "fire_missile",
                **choice,
            },
        )

    def chosen(self) -> dict:
        """What the decision the log keeps says the caster chose."""
        [decision] = self.battle.events.filter(
            event_type="decision", actor=self.seat.display_name
        )
        return decision.payload["chosen"]

    def logged(self) -> str:
        """The caster's decision as the log leads with it."""
        [line] = [
            event.play_line
            for event in readable_log(list(self.battle.events.all()))
            if event.event_type == "decision" and event.actor == self.seat.display_name
        ]
        return line

    @with_option_words
    def test_any_hex_on_the_board_may_be_aimed_at(self):
        enemy = self.battle.combatants.exclude(pk=self.seat.pk).get()
        for name, cell, at in (
            (
                "an empty hex",
                EMPTY_HEX,
                "spell_aim.hex_from 2 hexes north-east spell_aim.from_them",
            ),
            (
                "the enemy's",
                [-4, 0],
                "spell_aim.at_hex spell_aim.hex_where 4 hexes west"
                f" spell_aim.stands {enemy.display_name}",
            ),
            (
                "the caster's own",
                [0, 0],
                "spell_aim.at_hex spell_aim.their_own_hex",
            ),
        ):
            line = f"battle_log.cast_aimed {at} {self.seat.display_name} Fire Missile"
            with self.subTest(name), transaction.atomic():
                response = self.act(target_hex=cell)
                self.assertEqual(response.status_code, 200, response.content)
                self.battle.refresh_from_db()
                self.assertEqual(self.battle.turn_number, 1)
                chosen = self.chosen()
                self.assertEqual(chosen[TARGET_HEX_KEY], cell)
                self.assertIsNone(chosen["target_id"])
                self.assertEqual(self.logged(), line)
                transaction.set_rollback(True)
            self.battle.refresh_from_db()

    def test_a_pushed_cast_keeps_its_push(self):
        pushes = {
            option.get("push_mana", 0)
            for option in self.battle.pending_input_json["candidates"]
            if option["spell_key"] == "fire_missile"
        }
        self.assertIn(1, pushes)
        response = self.act(target_hex=EMPTY_HEX, push_mana=1)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            (self.chosen()["push_mana"], self.chosen()[TARGET_HEX_KEY]), (1, EMPTY_HEX)
        )

    @with_fixed_refusals
    def test_a_choice_that_cannot_aim_there_is_refused_in_words(self):
        enemy = self.battle.combatants.exclude(pk=self.seat.pk).get()
        letters = {
            option["letter"] for option in self.battle.pending_input_json["candidates"]
        }
        self.assertIn("c", letters)
        state = BattleState.from_dict(self.battle.state_json)
        caster = state.by_id(self.seat.pk)
        for name, choice, refusal in (
            ("no pair", {"target_hex": [1]}, "views.target_hex_is_hex"),
            ("no numbers", {"target_hex": [1, "q"]}, "views.target_hex_is_hex"),
            ("no hex", {"target_hex": "here"}, "views.target_hex_is_hex"),
            ("fractions", {"target_hex": [1.9, 0.2]}, "views.target_hex_is_hex"),
            ("a round float", {"target_hex": [1.0, 0]}, "views.target_hex_is_hex"),
            ("booleans", {"target_hex": [True, False]}, "views.target_hex_is_hex"),
            ("strings", {"target_hex": ["2", "-2"]}, "views.target_hex_is_hex"),
            (
                "a figure too",
                {"target_hex": EMPTY_HEX, "target_id": enemy.pk},
                "services.figure_or_hex",
            ),
            (
                "off the board",
                {"target_hex": [99, 0]},
                policy.aim_refusal(state, caster, "fire_missile", (99, 0)),
            ),
            (
                "a spell for a friend",
                {"target_hex": EMPTY_HEX, "spell_key": "heal"},
                policy.aim_refusal(state, caster, "heal", (2, -2)),
            ),
            (
                "no spell",
                {"target_hex": EMPTY_HEX, "letter": "c", "spell_key": ""},
                policy.ONLY_SPELLS_AIM,
            ),
            (
                "a spell not offered",
                {"target_hex": EMPTY_HEX, "spell_key": "fire_ball"},
                "services.option_not_on_menu",
            ),
        ):
            with self.subTest(name):
                assert refusal
                response = self.act(**choice)
                self.assertEqual(response.status_code, 400)
                self.assertIn(refusal, response.json()["error"])
        self.battle.refresh_from_db()
        self.assertEqual(self.battle.turn_inputs_json, {})
        self.assertEqual(self.battle.turn_number, 0)

    def test_handing_the_choice_to_the_ai_drops_the_hex(self):
        response = self.act(target_hex=EMPTY_HEX, ai=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.battle.refresh_from_db()
        self.assertEqual(self.battle.turn_number, 1)
        self.assertNotIn(TARGET_HEX_KEY, self.chosen())

    def replayed(self, **stored) -> Battle:
        """The turn played from a choice as the battle stores it."""
        self.battle.turn_inputs_json = {
            str(self.seat.pk): {
                "letter": CAST,
                "target_id": None,
                "spell_key": "fire_missile",
                **stored,
            }
        }
        self.battle.save(update_fields=["turn_inputs_json"])
        self.battle, _events = advance_turn(self.battle.pk)
        return self.battle

    def test_a_stored_hex_is_used_on_a_replay(self):
        self.assertEqual(self.replayed(target_hex=EMPTY_HEX).turn_number, 1)
        self.assertEqual(self.chosen()[TARGET_HEX_KEY], EMPTY_HEX)

    def test_a_choice_stored_before_hexes_replays_as_it_was(self):
        enemy = self.battle.combatants.exclude(pk=self.seat.pk).get()
        self.assertEqual(self.replayed(target_id=enemy.pk).turn_number, 1)
        self.assertEqual(self.chosen()["target_id"], enemy.pk)
        self.assertNotIn(TARGET_HEX_KEY, self.chosen())

    def test_a_stored_hex_the_board_no_longer_has_is_asked_again(self):
        battle = self.replayed(target_hex=[99, 0])
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, {})


@with_fixed_refusals
class ClassicBattleAimsAtFiguresTest(BaseTestCase):
    def test_a_hex_is_refused(self):
        self.dm = self.create_dm()
        self.player = self.create_player()
        lobby, _seat = classic_lobby(self)
        battle, _events = advance_turn(start_battle(lobby.pk).pk)
        pending = battle.pending_input_json
        option = pending["candidates"][0]
        self.login_as(self.player)
        response = self.post_json(
            reverse("battle:act", args=[battle.pk]),
            {
                **pause_answered(pending),
                "letter": option["letter"],
                "spell_key": option.get("spell_key") or "",
                "target_hex": [0, 0],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("services.classic_takes_no_hex", response.json()["error"])


@with_fixed_words
class AimedHexWordsTest(SimpleTestCase):
    """How a cast at a hex reads on the menu, and on the card once countered."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())

    def board(self, **caster) -> BattleState:
        return BattleState(
            arena_radius=5,
            combatants=[
                tarmar_combatant(
                    combatant_id=1, name="Garrick", q=0, r=0, team="Red", **caster
                ),
                tarmar_combatant(combatant_id=2, name="Bram", q=1, r=0, team="Red"),
                tarmar_combatant(combatant_id=3, name="Ebba", q=-3, r=0, team="Blue"),
            ],
        )

    def test_the_menus_line_names_the_hex_from_the_caster(self):
        state = self.board(**HEALER)
        caster = state.by_id(1)
        cast = next(
            option
            for option in turn_menu.player_menu(TARMAR_PROFILE, state, caster)
            if option.spell_key == "fire_missile" and not option.push_mana
        )
        for cell, at in (
            ((2, -2), "spell_aim.hex_from 2 hexes north-east spell_aim.from_you"),
            ((0, 0), "spell_aim.at_hex spell_aim.your_own_hex"),
            (
                (1, 0),
                "spell_aim.at_hex spell_aim.hex_where 1 hex east spell_aim.stands Bram",
            ),
        ):
            with self.subTest(cell=cell):
                aimed = turn_menu.describe(
                    state,
                    caster,
                    policy.aimed_at_hex(state, caster, cast, cell),
                    ai_choice=False,
                )
                self.assertEqual(aimed.plain, f"tarmar_menu.cast_hex {at} Fire Missile")
                self.assertEqual(aimed.target_name, "")
                json.dumps(aimed.to_payload())

    def test_a_countered_spell_aimed_at_its_hex_again_is_pressed(self):
        cell = (2, -2)
        contest = ContestState("fire_missile", None, [3], 1, target_hex=cell)
        state = self.board(**HEALER, contest=contest)
        caster = state.by_id(1)
        cast = next(
            option
            for option in turn_menu.player_menu(TARMAR_PROFILE, state, caster)
            if option.spell_key == "fire_missile" and not option.push_mana
        )
        pressed = turn_menu.describe(
            state,
            caster,
            policy.aimed_at_hex(state, caster, cast, cell),
            ai_choice=False,
        )
        self.assertEqual(
            pressed.plain,
            "tarmar_menu.press_again_hex"
            " spell_aim.hex_from 2 hexes north-east spell_aim.from_you Fire Missile",
        )

    @with_shipped_words
    def test_the_contest_card_joins_those_who_countered_it_as_the_log_does(self):
        contest = ContestState("fire_missile", 3, [3, 2], 1)
        view = tarmar_view(self.board(contest=contest), next_sequence=1)
        self.assertIn(
            "countered once by Ebba and Bram", view["combatants"][0]["contest"]["line"]
        )

    def test_the_contest_card_says_what_casts_it_again(self):
        countered = "contest_card.countered_by Ebba contest_card.countered_once"
        for spell_key, spell, target_id, target_hex, line in (
            (
                "fire_missile",
                "Fire Missile",
                None,
                (2, -2),
                "contest_card.press_hex"
                " spell_aim.hex_from 2 hexes north-east spell_aim.from_them",
            ),
            (
                "fire_missile",
                "Fire Missile",
                None,
                (0, 0),
                "contest_card.press_hex spell_aim.at_hex spell_aim.their_own_hex",
            ),
            ("fire_missile", "Fire Missile", 3, None, "contest_card.press_at Ebba"),
            ("heal", "Heal", 2, None, "contest_card.press_on"),
            ("heal", "Heal", 1, None, "contest_card.themselves"),
            ("heal", "Heal", None, None, "contest_card.themselves"),
            ("heal", "Heal", 99, None, "contest_card.press "),
            ("blur", "Blur", None, None, "contest_card.press "),
        ):
            with self.subTest(spell=spell, target_id=target_id, target_hex=target_hex):
                contest = ContestState(
                    spell_key, target_id, [3], 1, target_hex=target_hex
                )
                view = tarmar_view(self.board(contest=contest), next_sequence=1)
                card = view["combatants"][0]["contest"]
                self.assertIn(line, card["line"])
                self.assertIn(f"{countered} {spell}", card["line"])
