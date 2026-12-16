"""A cast that both aims and takes a Shift (#365): the Shift comes first.

A caster with an enemy beside them may Shift one hex and then cast. Everything
the page says of the cast before it is sent, and the log's line for the
choice, is worked out with the caster in the hex they would cast from.
"""

from django.db import transaction
from django.test import SimpleTestCase
from django.urls import reverse
from tarmar_engine import movement, policy
from tarmar_engine.policy import Candidate
from tarmar_engine.state import WeaponState

from battle import profiles, spell_aim, turn_menu
from battle.engine.state import BattleState
from battle.log_lines import readable_log
from battle.models import Battle, BattleEvent
from battle.persistence import TARMAR_PROFILE
from battle.services import _human_decider, advance_turn, caster_magic
from battle.tests.choice_bodies import pause_answered
from battle.tests.test_lobby import started_battle_with_player
from battle.tests.test_viewmodel import tarmar_combatant
from common.test_helpers import BaseTestCase

from .magic_fixtures import seated_rules
from .rulings_words import with_fixed_words, with_shipped_words
from .test_log_lines import with_option_words
from .test_spell_on_a_friend import HEALER

#: The engaged cast's letter: CAST SPELL at "Shift/still".
ENGAGED_CAST = "r"
SPELLS = {"fire_missile": 3, "fire_ball": 3, "heal": 3, "shield": 3}
#: Hexes the caster at the centre may Shift to with an enemy to the east.
SOUTH_EAST = (0, 1)
NORTH_EAST = (1, -1)


def engaged_board(**caster) -> BattleState:
    """Garrick in the centre, Ebba beside him to the east and facing him,
    against him; Bram beside him to the west, on his side, out of reach of
    either Shift."""
    fields = {
        "mana": 9,
        "max_mana": 9,
        "spells": list(SPELLS),
        "spell_skill_levels": SPELLS,
    }
    return BattleState(
        arena_radius=4,
        combatants=[
            tarmar_combatant(
                combatant_id=1,
                name="Garrick",
                team="Red",
                **{"q": 0, "r": 0} | fields | caster,
            ),
            tarmar_combatant(
                combatant_id=2, name="Bram", team="Red", q=-1, r=0, facing=0
            ),
            tarmar_combatant(
                combatant_id=3,
                name="Ebba",
                team="Blue",
                q=1,
                r=0,
                facing=3,
                # Only an armed enemy holds anyone in a Shift.
                weapon=WeaponState(
                    name="Broadsword",
                    weapon_class="Striking",
                    damage="2d6",
                    item_id="broadsword",
                ),
            ),
        ],
    )


def menu_of(state: BattleState) -> list[dict]:
    """The caster's menu, as a pause stores it."""
    return [
        option.menu_payload()
        for option in turn_menu.player_menu(TARMAR_PROFILE, state, state.by_id(1))
    ]


def magic_of(state: BattleState) -> dict:
    """What the page is told of the caster's spells."""
    magic = caster_magic(state, 1, menu_of(state))
    assert magic is not None
    return magic


@with_fixed_words
class PreviewAfterAShiftTest(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())
        self.state = engaged_board()
        self.magic = magic_of(self.state)

    def ball_from(self, reading: dict) -> dict:
        """Whom the Ball strikes by ``reading``, a Shift's or the caster's."""
        [spell] = [one for one in self.magic["casts"] if one["key"] == "fire_ball"]
        return reading["aim"]["areas"][spell["area"]]

    def test_there_is_a_reading_for_each_hex_the_cast_may_shift_to(self):
        legal = movement.legal_destinations(
            self.state, self.state.by_id(1), ENGAGED_CAST
        )
        self.assertEqual(legal, {SOUTH_EAST, NORTH_EAST})
        self.assertEqual(set(self.magic["shifts"]), {"0,1", "1,-1"})

    def test_a_burst_strikes_the_caster_where_they_would_stand(self):
        # A Ball two hexes off, clear of the caster until he Shifts beside it.
        before = self.ball_from(self.magic)
        after = self.ball_from(self.magic["shifts"]["0,1"])
        self.assertNotIn("0,2", before["struck"])
        self.assertEqual(after["struck"]["0,2"]["edge"], [1])
        self.assertTrue(after["struck"]["0,2"]["own"])
        # One that reached him in the hex he leaves no longer does.
        self.assertIn(1, before["struck"]["0,-1"]["edge"])
        self.assertNotIn(1, after["struck"]["0,-1"]["edge"])

    def test_a_hex_is_named_from_where_the_caster_would_stand(self):
        named = {
            tuple(entry["hex"]): entry["at"]
            for entry in self.magic["shifts"]["0,1"]["aim"]["hexes"]
        }
        self.assertEqual(
            named[0, 2], "spell_aim.hex_from 1 hex south-east spell_aim.from_you_moved"
        )
        self.assertEqual(named[0, 1], "spell_aim.at_hex spell_aim.your_moved_hex")
        # The hex he would leave is an empty one.
        self.assertEqual(
            named[0, 0], "spell_aim.hex_from 1 hex north-west spell_aim.from_you_moved"
        )

    def test_the_hexes_are_the_engines_from_there(self):
        moved = engaged_board(q=0, r=1)
        self.assertEqual(
            {
                tuple(entry["hex"])
                for entry in self.magic["shifts"]["0,1"]["aim"]["hexes"]
            },
            set(policy.legal_aim_hexes(moved, moved.by_id(1), "fire_ball")),
        )

    def test_a_friend_the_shift_leaves_behind_is_named_with_the_reason(self):
        # Bram stands a hex west: beside neither hex.
        for hex_key in ("0,1", "1,-1"):
            with self.subTest(hex_key):
                self.assertEqual(
                    self.magic["shifts"][hex_key]["left_behind"],
                    {"2": "cast_stage.not_beside_after"},
                )

    def test_a_friend_still_beside_the_caster_is_not(self):
        state = engaged_board()
        state.by_id(2).position = (-1, 1)
        shifts = magic_of(state)["shifts"]
        self.assertEqual(shifts["0,1"]["left_behind"], {})
        self.assertIn("2", shifts["1,-1"]["left_behind"])

    def test_nothing_else_of_a_row_turns_on_where_the_caster_stands(self):
        # Were a spell given a range its chance would, and the rows would have
        # to be read again for each hex, as the aim is.
        def aimed_rows(magic: dict) -> list[dict]:
            return [one for one in magic["casts"] if one["area"] is not None]

        for cell in (SOUTH_EAST, NORTH_EAST):
            moved = engaged_board(q=cell[0], r=cell[1])
            with self.subTest(cell):
                self.assertEqual(
                    aimed_rows(magic_of(moved)),
                    aimed_rows(self.magic),
                )

    def test_reading_the_shifts_moves_nobody(self):
        self.assertEqual(self.state.to_dict(), engaged_board().to_dict())

    def test_a_caster_nobody_holds_has_none(self):
        state = engaged_board()
        state.combatants.pop()
        self.assertEqual(magic_of(state)["shifts"], {})

    def test_the_menus_line_says_the_hex_from_there(self):
        state = engaged_board()
        actor = state.by_id(1)
        [cast] = [
            option
            for option in turn_menu.player_menu(TARMAR_PROFILE, state, actor)
            if option.spell_key == "fire_ball" and not option.push_mana
        ]
        cast.destination = SOUTH_EAST
        board = spell_aim.cast_from(state, actor, cast)
        self.assertEqual(board[1].position, SOUTH_EAST)
        self.assertEqual(actor.position, (0, 0))
        # One the engine would refuse on this board is not made, so the cast
        # is from where the caster stands.
        cast.destination = (1, 0)
        self.assertEqual(spell_aim.cast_from(state, actor, cast), (state, actor))

    def test_a_chosen_cast_says_whose_hex_it_counts_from(self):
        # The caster is told in the words they chose it by, and the log tells
        # everyone else before the Shift is made.
        refused = (1, 0)
        for destination, cell, to_the_caster, to_everyone in (
            (None, (0, 2), "from_you", "from_them"),
            (SOUTH_EAST, (0, 2), "from_you_moved", "from_them_moved"),
            (refused, (0, 2), "from_you", "from_them"),
            (None, (0, 0), "your_own_hex", "their_own_hex"),
            (SOUTH_EAST, SOUTH_EAST, "your_moved_hex", "their_moved_hex"),
        ):
            with self.subTest(destination=destination, cell=cell):
                state = engaged_board()
                actor = state.by_id(1)
                [cast] = [
                    option
                    for option in turn_menu.player_menu(TARMAR_PROFILE, state, actor)
                    if option.spell_key == "fire_ball" and not option.push_mana
                ]
                cast.destination = destination
                cast.target_id, cast.target_hex = None, cell
                described = turn_menu.describe(state, actor, cast, ai_choice=False)
                self.assertIn(f"spell_aim.{to_the_caster} ", f"{described.plain} ")
                self.assertTrue(
                    described.aimed_at.endswith(f"spell_aim.{to_everyone}"),
                    described.aimed_at,
                )


@with_fixed_words
class ForecastAfterAShiftTest(SimpleTestCase):
    """What the log keeps of a Ball aimed at a figure: its worth, which falls
    when the Shift puts the caster in the burst (#365)."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())

    def board(self, position: tuple[int, int] = (0, 0)) -> BattleState:
        """Finn, a second enemy, beside :data:`SOUTH_EAST` and clear of where
        Garrick stands."""
        state = engaged_board(q=position[0], r=position[1])
        bram = state.by_id(2)
        bram.name, bram.team, bram.position = "Finn", "Blue", (-1, 2)
        return state

    def menus(self, state: BattleState, push_mana: int = 0) -> Candidate:
        """The menu's Ball at Finn."""
        [ball] = [
            option
            for option in turn_menu.player_menu(TARMAR_PROFILE, state, state.by_id(1))
            if (option.spell_key, option.target_id, option.push_mana)
            == ("fire_ball", 2, push_mana)
        ]
        return ball

    def chosen(
        self, destination: tuple[int, int] | None, push_mana: int = 0
    ) -> Candidate:
        """The Ball at Finn as a player's choice of it is played and logged."""
        state = self.board()
        recorded = {
            "letter": ENGAGED_CAST,
            "target_id": 2,
            "spell_key": "fire_ball",
            "push_mana": push_mana,
            "destination": list(destination) if destination else None,
        }
        profile = profiles.for_battle(Battle(rules_profile=TARMAR_PROFILE))
        decide = _human_decider(profile, {1: "sam"}, {"1": recorded})
        return decide(state, state.by_id(1)).chosen

    def test_it_is_the_engines_from_the_hex_shifted_to(self):
        # Only there does a share of his own count against it.
        there = self.menus(self.board(SOUTH_EAST))
        self.assertIn("less Garrick", there.rationale)
        picked = self.chosen(SOUTH_EAST)
        self.assertEqual(picked.score, there.score)
        self.assertEqual(picked.forecast, there.forecast)
        self.assertIn(there.rationale, picked.rationale)

    def test_it_is_the_same_cast_with_its_shift(self):
        for push_mana in (0, 1):
            with self.subTest(push_mana=push_mana):
                picked = self.chosen(SOUTH_EAST, push_mana)
                self.assertEqual(
                    (picked.spell_key, picked.target_id, picked.destination),
                    ("fire_ball", 2, SOUTH_EAST),
                )
                self.assertEqual(picked.push_mana, push_mana)
                priced = self.menus(self.board(SOUTH_EAST), push_mana)
                self.assertIn(priced.rationale, picked.rationale)

    def test_its_worth_falls_with_his_own_share(self):
        here = self.menus(self.board())
        self.assertLess(self.chosen(SOUTH_EAST).score, here.score)

    def test_with_no_shift_it_is_the_menus(self):
        here = self.menus(self.board())
        picked = self.chosen(None)
        self.assertEqual(picked.score, here.score)
        self.assertIn(here.rationale, picked.rationale)


class LogAfterAShiftTest(BaseTestCase):
    """The choice through the act endpoint, and what the log says of it."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        for entry in battle.state_json["combatants"]:
            entry.update(q=1, r=0, facing=3)
            if entry["combatant_id"] == self.seat.pk:
                entry.update(HEALER, q=0, r=0, facing=0, mana=9)
                # Enough to succeed and to act first, whatever the party that
                # was drawn, so the battle's seed throws him the same dice.
                entry.update(intelligence=30, dexterity=40)
                entry["spells"] = ["fire_ball"]
                entry["spell_skill_levels"] = {"fire_ball": 9}
        battle.save(update_fields=["state_json"])
        self.battle, _events = advance_turn(battle.pk)
        self.login_as(self.player)

    def cast(self, **choice) -> BattleEvent:
        """Cast a Ball two hexes off, and give the decision as the log tells
        it."""
        response = self.post_json(
            reverse("battle:act", args=[self.battle.pk]),
            {
                **pause_answered(self.battle.pending_input_json),
                "letter": ENGAGED_CAST,
                "spell_key": "fire_ball",
                "target_hex": [0, 2],
                **choice,
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        [decision] = [
            event
            for event in readable_log(list(self.battle.events.all()))
            if event.event_type == "decision" and event.actor == self.seat.display_name
        ]
        return decision

    @with_option_words
    def test_the_decision_counts_from_the_hex_shifted_to(self):
        decision = self.cast(destination=list(SOUTH_EAST))
        self.assertEqual(
            decision.play_line,
            "battle_log.cast_aimed spell_aim.hex_from 1 hex south-east"
            f" spell_aim.from_them_moved {self.seat.display_name} Fire Ball",
        )
        # The engine's own working agrees. The log prints both before the
        # Shift, and the line of the burst after it.
        self.assertIn(
            "Aimed 1 hex south-east of where they will stand", decision.message
        )
        [burst] = [
            event for event in self.battle.events.all() if event.payload.get("burst")
        ]
        self.assertEqual(burst.payload["center"], [0, 2], "the cast did not land")
        self.assertIn("bursts 1 hex south-east of where they stand", burst.message)

    @with_shipped_words
    def test_the_log_and_the_engines_working_say_it_alike(self):
        for cell, at in (
            ((0, 2), "1 hex south-east of where they will stand"),
            (SOUTH_EAST, "at the hex they will stand in"),
        ):
            with self.subTest(at), transaction.atomic():
                decision = self.cast(
                    destination=list(SOUTH_EAST), target_hex=list(cell)
                )
                self.assertIn(f"aimed {at}", decision.play_line)
                self.assertIn(f"Aimed {at}", decision.message)
                transaction.set_rollback(True)
            self.battle.refresh_from_db()

    @with_option_words
    def test_with_no_shift_it_counts_from_where_they_stand(self):
        decision = self.cast()
        self.assertIn("2 hexes south-east spell_aim.from_them ", decision.play_line)
        self.assertIn("2 hexes south-east", decision.message)

    def test_what_the_page_foretold_is_what_the_burst_does(self):
        state = BattleState.from_dict(self.battle.state_json)
        magic = caster_magic(
            state, self.seat.pk, self.battle.pending_input_json["candidates"]
        )
        assert magic is not None
        [ball] = magic["casts"]
        aim = magic["shifts"][spell_aim.hex_key(SOUTH_EAST)]["aim"]
        foretold = aim["areas"][ball["area"]]["struck"]["0,2"]
        self.cast(destination=list(SOUTH_EAST))
        [burst] = [
            event for event in self.battle.events.all() if event.payload.get("burst")
        ]
        self.assertEqual(burst.payload["center"], [0, 2], "the cast did not land")
        self.assertEqual(
            sorted(burst.payload["struck"]), foretold["full"] + foretold["edge"]
        )
        self.assertEqual(burst.payload["struck"], [self.seat.pk])
