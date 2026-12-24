"""What the page and the log say of an option chosen with a hex (#382, #367).

An engaged figure may Shift one hex before it acts, and the Shift can change
which side of its enemy it strikes from: the page reads each option that
Shifts first from each hex it may Shift to, and shows the one picked, and the
log prices the choice from there. A move to a hex the player picked is priced
by the engine as the move it would make itself, and the log says so.
"""

import copy
from dataclasses import replace

from django.test import SimpleTestCase
from django.urls import reverse
from tarmar_engine import actions, hexes, movement
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import WeaponState

from battle import profiles, spell_aim, turn_menu
from battle.engine.state import BattleState
from battle.models import Battle
from battle.persistence import TARMAR_PROFILE, dump_state
from battle.services import (
    MENU_TOKEN_KEY,
    PlayerInputNeeded,
    _human_decider,
    advance_turn,
    menu_token,
    with_stored_shift_readings,
)
from battle.tests.test_viewmodel import tarmar_combatant
from battle.wording import words
from common.test_helpers import BaseTestCase

from .test_aiming_with_a_shift import NORTH_EAST, SOUTH_EAST, engaged_board
from .test_lobby import started_battle_with_player

#: ATTACK, which Shifts first when engaged.
ATTACK = "j"
#: STEP INSIDE, likewise.
STEP_INSIDE = "y"
#: MOVE at a run, which goes to a hex the player may pick.
MOVE = "a"
GARRICK, EBBA, FENN = 1, 3, 4
OWNER = "sam"


def broadsword() -> WeaponState:
    """The weapon every figure here fights with."""
    return WeaponState(
        name="Broadsword", weapon_class="Striking", damage="2d6", item_id="broadsword"
    )


def flanked_board(*, armed: bool = True) -> BattleState:
    """Garrick held by Ebba to his east, who faces him, with Fenn beside him
    to the south-west facing south-west, so Garrick stands at Fenn's back.

    Garrick may Shift only to :data:`SOUTH_EAST` or :data:`NORTH_EAST`, which
    keep him beside Ebba; only the first is beside Fenn too, and it is not at
    Fenn's back.
    """
    state = engaged_board(
        spells=[],
        spell_skill_levels={},
        mana=0,
        max_mana=0,
        **({"weapon": broadsword()} if armed else {}),
    )
    state.combatants.append(
        tarmar_combatant(
            combatant_id=FENN,
            name="Fenn",
            team="Blue",
            q=-1,
            r=1,
            facing=4,
            weapon=broadsword(),
        )
    )
    return state


def decide(state: BattleState, recorded: dict | None):
    """Garrick's turn as his player's choice is played; with none recorded,
    the pause it stops at."""
    profile = profiles.for_battle(Battle(rules_profile=TARMAR_PROFILE))
    inputs = {} if recorded is None else {str(GARRICK): recorded}
    return _human_decider(profile, {GARRICK: OWNER}, inputs)(
        state, state.by_id(GARRICK)
    )


def paused_menu(state: BattleState) -> list[dict]:
    """Garrick's menu as the pause stores it."""
    try:
        decide(state, None)
    except PlayerInputNeeded as needed:
        return [turn_menu.menu_payload(option) for option in needed.candidates]
    raise AssertionError("the turn did not stop for Garrick's player")


def the_option(menu: list, letter: str, target_id: int | None):
    """The one option of ``menu`` with this letter at this target, a stored
    entry or a candidate."""
    [option] = [
        option
        for option in menu
        if (getattr(option, "letter", None) or option["letter"]) == letter
        and (option.target_id if not isinstance(option, dict) else option["target_id"])
        == target_id
    ]
    return option


def standing_there(state: BattleState, cell, facing_id: int | None) -> BattleState:
    """The board read afresh with Garrick in ``cell``, facing the figure
    ``facing_id`` names, or as he faced for an option that names nobody:
    worked out here, not by the code under test."""
    board = copy.deepcopy(state)
    garrick = board.by_id(GARRICK)
    garrick.position = cell
    if facing_id is not None:
        garrick.facing = hexes.direction_towards(cell, board.by_id(facing_id).position)
    return board


#: What a reading holds: the menu entry's own words and scoring.
READING_KEYS = (
    turn_menu.PLAIN_KEY,
    turn_menu.COST_KEY,
    turn_menu.SCORE_TEXT_KEY,
    turn_menu.RATIONALE_KEY,
)


def menu_from(board: BattleState) -> list:
    """Garrick's menu on ``board``, as a player is offered it."""
    return turn_menu.player_menu(TARMAR_PROFILE, board, board.by_id(GARRICK))


def the_candidate(
    board: BattleState, letter: str, target_id: int | None
) -> turn_menu.DescribedCandidate:
    """Garrick's one described option on ``board`` with this letter at this
    target, as the menu builds it (not as it is stored)."""
    option = the_option(menu_from(board), letter, target_id)
    if not isinstance(option, turn_menu.DescribedCandidate):
        raise AssertionError(f"{option!r} is not a described candidate")
    return option


class ShiftReadingsTest(SimpleTestCase):
    """The page's reading of each option that Shifts first (#382)."""

    def setUp(self):
        super().setUp()
        self.state = flanked_board()
        self.menu = paused_menu(self.state)

    def test_an_attack_has_a_reading_for_each_hex_it_may_shift_to(self):
        for target_id in (EBBA, FENN):
            with self.subTest(target_id=target_id):
                attack = self.the_attack(target_id)
                self.assertEqual(
                    set(attack[turn_menu.SHIFT_READINGS_KEY]),
                    {
                        spell_aim.hex_key(cell)
                        for cell in attack[turn_menu.DESTINATIONS_KEY]
                    },
                )

    def test_each_reading_is_the_menus_own_from_that_hex(self):
        for target_id in (EBBA, FENN):
            attack = self.the_attack(target_id)
            for cell in attack[turn_menu.DESTINATIONS_KEY]:
                with self.subTest(target_id=target_id, cell=cell):
                    there = the_option(
                        menu_from(standing_there(self.state, tuple(cell), target_id)),
                        ATTACK,
                        target_id,
                    ).to_payload()
                    reading = attack[turn_menu.SHIFT_READINGS_KEY][
                        spell_aim.hex_key(cell)
                    ]
                    self.assertEqual(reading, {key: there[key] for key in READING_KEYS})

    def test_the_odds_change_where_the_side_struck_does(self):
        # Garrick strikes Fenn from behind where he stands, and from Fenn's
        # side once he has shifted: the reading says so, the menu does not.
        attack = self.the_attack(FENN)
        reading = attack[turn_menu.SHIFT_READINGS_KEY][spell_aim.hex_key(SOUTH_EAST)]
        self.assertNotEqual(reading[turn_menu.PLAIN_KEY], attack[turn_menu.PLAIN_KEY])
        self.assertNotEqual(
            reading[turn_menu.SCORE_TEXT_KEY], attack[turn_menu.SCORE_TEXT_KEY]
        )

    def test_reading_the_shifts_moves_nobody(self):
        self.assertEqual(self.state.by_id(GARRICK).position, (0, 0))
        self.assertEqual(self.state.by_id(GARRICK).facing, 2)

    def test_an_option_that_takes_no_shift_has_none(self):
        for option in self.menu:
            if option["letter"] not in {ATTACK, "k", "w"}:
                with self.subTest(letter=option["letter"]):
                    self.assertNotIn(turn_menu.SHIFT_READINGS_KEY, option)

    def test_the_decision_the_log_keeps_has_none(self):
        decision = decide(
            self.state,
            {
                "letter": ATTACK,
                "target_id": FENN,
                "destination": list(SOUTH_EAST),
            },
        )
        for option in decision.candidates:
            self.assertNotIn(turn_menu.SHIFT_READINGS_KEY, option.to_payload())

    def the_attack(self, target_id: int) -> dict:
        """The paused menu's attack at this enemy."""
        return the_option(self.menu, ATTACK, target_id)


class StepInsideReadingsTest(SimpleTestCase):
    """STEP INSIDE's free attack turns on the hex shifted to (#382)."""

    def test_each_reading_is_the_menus_own_from_that_hex(self):
        state = flanked_board(armed=False)
        menu = paused_menu(state)
        step = the_option(menu, STEP_INSIDE, EBBA)
        readings = step[turn_menu.SHIFT_READINGS_KEY]
        self.assertEqual(
            set(readings),
            {spell_aim.hex_key(SOUTH_EAST), spell_aim.hex_key(NORTH_EAST)},
        )
        for cell in (SOUTH_EAST, NORTH_EAST):
            with self.subTest(cell=cell):
                there = the_option(
                    menu_from(standing_there(state, cell, EBBA)), STEP_INSIDE, EBBA
                )
                self.assertEqual(
                    readings[spell_aim.hex_key(cell)][turn_menu.SCORE_TEXT_KEY],
                    there.to_payload()[turn_menu.SCORE_TEXT_KEY],
                )
        # The Shift to the north-east takes Garrick from in front of Fenn,
        # and so out of the free attack that zeroes the step where he stands.
        self.assertNotEqual(
            readings[spell_aim.hex_key(NORTH_EAST)][turn_menu.SCORE_TEXT_KEY],
            step[turn_menu.SCORE_TEXT_KEY],
        )


def dagger() -> WeaponState:
    """A spare weapon, so CHANGE WEAPON is offered."""
    return WeaponState(
        name="Dagger", weapon_class="Thrusting", damage="1d6", item_id="dagger"
    )


class EveryShiftOptionsReadingsTest(SimpleTestCase):
    """DEFEND (k), CHANGE WEAPON (m), SHEATHE (w) and ATTEMPT HTH (o) Shift
    first too, and each is read from each of its hexes as the menu reads it
    there (#382 review): a figure the option names nobody keeps its facing
    through the Shift, one that names an enemy turns to it."""

    def test_each_reading_is_the_menus_own_from_that_hex(self):
        state = flanked_board()
        state.by_id(GARRICK).spare_weapons = [dagger()]
        # A ruling that the two agree to close admits the grapple (o).
        state.by_id(FENN).hth_agreed_with = [GARRICK]
        menu = paused_menu(state)
        for letter, target_id in (
            ("k", None),
            ("m", None),
            ("w", None),
            (turn_menu.ATTEMPT_HTH_OPTION, FENN),
        ):
            option = the_option(menu, letter, target_id)
            readings = option[turn_menu.SHIFT_READINGS_KEY]
            self.assertTrue(readings, f"{letter} has no reading")
            for cell in option[turn_menu.DESTINATIONS_KEY]:
                with self.subTest(letter=letter, cell=cell):
                    there = the_option(
                        menu_from(standing_there(state, tuple(cell), target_id)),
                        letter,
                        target_id,
                    ).to_payload()
                    self.assertEqual(
                        readings[spell_aim.hex_key(cell)],
                        {key: there[key] for key in READING_KEYS},
                    )


class ShiftRuleDriftTest(SimpleTestCase):
    """The board a reading is taken on is the board the engine's own Shift
    leaves (``TurnRunner.shift_to``): where the figure stands and which way
    it faces. An engine change to that rule fails here."""

    def test_shifted_to_is_the_engines_shift(self):
        boards = {
            "flanked": flanked_board(),
            "flanked, unarmed": flanked_board(armed=False),
            "flanked, agreed": flanked_board(),
            "engaged": engaged_board(
                spells=[], spell_skill_levels={}, mana=0, max_mana=0
            ),
        }
        boards["flanked, agreed"].by_id(FENN).hth_agreed_with = [GARRICK]
        boards["flanked"].by_id(GARRICK).spare_weapons = [dagger()]
        compared = 0
        for name, state in boards.items():
            for option in menu_from(state):
                base = actions.base_option(option.letter)
                if base not in movement.SHIFT_OPTIONS or base in actions.CAST_OPTIONS:
                    continue
                for cell in option.destinations:
                    with self.subTest(board=name, letter=option.letter, cell=cell):
                        board = copy.deepcopy(state)
                        mover = board.by_id(GARRICK)
                        mover.chosen_letter = option.letter
                        mover.chosen_target = option.target_id
                        mover.chosen_destination = cell
                        TurnRunner(board, None, lambda event: None).shift_to(mover)
                        _board, shifted = spell_aim.shifted_to(
                            state, state.by_id(GARRICK), cell, option.target_id
                        )
                        self.assertEqual(
                            (shifted.position, shifted.facing),
                            (mover.position, mover.facing),
                        )
                        compared += 1
        self.assertGreater(compared, 10, "too few Shifts to stand for the rule")


class StoredBeforeTheReadingsTest(SimpleTestCase):
    """A pause stored before the readings has its Shifts read when the page
    reads it (#382 review), as the pause would have stored them, so the page
    and the log say the same of a picked hex."""

    def setUp(self):
        super().setUp()
        self.state = flanked_board()
        self.menu = paused_menu(self.state)

    def test_the_readings_are_the_ones_a_pause_stores(self):
        stored = [
            {
                key: value
                for key, value in entry.items()
                if key != turn_menu.SHIFT_READINGS_KEY
            }
            for entry in self.menu
        ]
        filled = with_stored_shift_readings(TARMAR_PROFILE, self.state, GARRICK, stored)
        self.assertEqual(filled, self.menu)
        self.assertNotIn(turn_menu.SHIFT_READINGS_KEY, stored[0])

    def test_a_menu_with_its_readings_is_left_as_it_is(self):
        self.assertIs(
            with_stored_shift_readings(TARMAR_PROFILE, self.state, GARRICK, self.menu),
            self.menu,
        )


class GrappleHexesTest(SimpleTestCase):
    """An ATTEMPT HTH offers no Shift its grapple would be refused after
    (#382): the engine asks "Entering Hand-to-Hand" once the Shift is made."""

    def test_a_hex_off_the_enemys_back_is_not_offered(self):
        state = flanked_board()
        grapple = the_option(menu_from(state), turn_menu.ATTEMPT_HTH_OPTION, FENN)
        # Where he stands Garrick is at Fenn's back; the one hex beside Fenn
        # he may Shift to is not.
        self.assertEqual(grapple.destinations, ())

    def test_a_hex_that_still_admits_one_is(self):
        state = flanked_board()
        # A Game Master's ruling that the two agree to close admits the
        # grapple from either hex.
        state.by_id(FENN).hth_agreed_with = [GARRICK]
        grapple = the_option(menu_from(state), turn_menu.ATTEMPT_HTH_OPTION, FENN)
        self.assertEqual(grapple.destinations, (SOUTH_EAST,))


class ChosenShiftLogTest(SimpleTestCase):
    """The log prices an option chosen with a Shift from the hex shifted to
    (#382)."""

    def test_an_attack_is_priced_from_the_hex_shifted_to(self):
        state = flanked_board()
        chosen = decide(
            state,
            {"letter": ATTACK, "target_id": FENN, "destination": list(SOUTH_EAST)},
        ).chosen
        there = the_option(
            menu_from(standing_there(state, SOUTH_EAST, FENN)), ATTACK, FENN
        )
        self.assertEqual(chosen.destination, SOUTH_EAST)
        self.assertEqual(chosen.score, there.score)
        self.assertEqual(chosen.forecast, there.forecast)
        self.assertEqual(
            chosen.rationale,
            words().services.chosen_by.format(owner=OWNER, rationale=there.rationale),
        )

    def test_with_no_shift_it_is_the_menus(self):
        state = flanked_board()
        chosen = decide(
            state, {"letter": ATTACK, "target_id": FENN, "destination": None}
        ).chosen
        here = the_option(menu_from(state), ATTACK, FENN)
        self.assertEqual(chosen.forecast, here.forecast)
        self.assertEqual(chosen.score, here.score)

    def test_a_step_inside_is_priced_from_the_hex_shifted_to(self):
        state = flanked_board(armed=False)
        chosen = decide(
            state,
            {"letter": STEP_INSIDE, "target_id": EBBA, "destination": list(NORTH_EAST)},
        ).chosen
        there = the_option(
            menu_from(standing_there(state, NORTH_EAST, EBBA)), STEP_INSIDE, EBBA
        )
        self.assertEqual(chosen.score, there.score)
        self.assertIn(there.rationale, chosen.rationale)


def open_board() -> BattleState:
    """Garrick in the centre with Ebba three hexes east, nobody engaged."""
    return BattleState(
        arena_radius=6,
        combatants=[
            tarmar_combatant(
                combatant_id=GARRICK,
                name="Garrick",
                team="Red",
                q=0,
                r=0,
                weapon=broadsword(),
            ),
            tarmar_combatant(
                combatant_id=EBBA,
                name="Ebba",
                team="Blue",
                q=3,
                r=0,
                facing=3,
                weapon=broadsword(),
            ),
        ],
    )


class ChosenMoveLogTest(SimpleTestCase):
    """A move to a hex the player picked (#367): the engine's score and
    working are for the move it would make itself, and the log says so."""

    def setUp(self):
        super().setUp()
        self.state = open_board()
        self.move = the_option(menu_from(self.state), MOVE, EBBA)

    def picked(self, distance: int) -> tuple[int, int]:
        """A hex the move offers, ``distance`` from Garrick."""
        return next(
            cell
            for cell in self.move.destinations
            if hexes.distance((0, 0), cell) == distance
        )

    def test_the_line_says_whose_score_it_is(self):
        for distance in (1, 3):
            cell = self.picked(distance)
            with self.subTest(cell=cell):
                chosen = decide(
                    self.state,
                    {"letter": MOVE, "target_id": EBBA, "destination": list(cell)},
                ).chosen
                self.assertEqual(chosen.destination, cell)
                self.assertEqual(
                    chosen.rationale,
                    words().services.chosen_hex.format(
                        owner=OWNER,
                        picked=profiles.tarmar_hex_bearing((0, 0), cell),
                    ),
                )
                self.assertNotIn(self.move.rationale, chosen.rationale)

    def test_one_hex_is_one_hex(self):
        chosen = decide(
            self.state,
            {"letter": MOVE, "target_id": EBBA, "destination": list(self.picked(1))},
        ).chosen
        self.assertIn("1 hex ", chosen.rationale)
        self.assertNotIn("1 hexes", chosen.rationale)

    def test_with_no_hex_picked_it_is_the_engines_own_move(self):
        chosen = decide(
            self.state, {"letter": MOVE, "target_id": EBBA, "destination": None}
        ).chosen
        self.assertEqual(
            chosen.rationale,
            words().services.chosen_by.format(
                owner=OWNER, rationale=self.move.rationale
            ),
        )


class StoredBeforeTheReadingsServedTest(BaseTestCase):
    """The page is served a pause stored before the readings with each Shift
    read (#382 review): the view fills them (``pending_payload``), as the
    pause would have stored them, and leaves the stored menu and its token
    as they were, as :class:`battle.tests.test_destinations.
    MenuStoredBeforeBearingsTest` does for the bearings."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        engaged_side_by_side(battle)
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.pending_input_json["combatant_id"], self.seat.pk)
        self.battle = battle
        current = battle.pending_input_json["candidates"]
        # The board this test is about: the player's figure is engaged, so
        # an option Shifts first and the pause read each hex it may go to.
        self.assertTrue(
            any(entry.get(turn_menu.SHIFT_READINGS_KEY) for entry in current)
        )
        # The menu a pause stores now, as the page is served it.
        self.current_served = self.served()
        stored = [
            {
                key: value
                for key, value in entry.items()
                if key != turn_menu.SHIFT_READINGS_KEY
            }
            for entry in current
        ]
        battle.pending_input_json = {
            **battle.pending_input_json,
            "candidates": stored,
            MENU_TOKEN_KEY: menu_token(stored),
        }
        battle.save(update_fields=["pending_input_json"])
        self.stored = battle.pending_input_json

    def served(self) -> list[dict]:
        self.login_as(self.player)
        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))
        self.assertEqual(response.status_code, 200)
        return response.json()["pending"]["candidates"]

    def test_the_menu_is_served_with_the_readings_a_pause_stores(self):
        self.assertEqual(self.served(), self.current_served)

    def test_the_stored_menu_and_its_token_are_left_as_they_were(self):
        self.served()
        self.battle.refresh_from_db()
        self.assertEqual(self.battle.pending_input_json, self.stored)


def engaged_side_by_side(battle: Battle) -> None:
    """Stand the battle's two figures in adjacent hexes, facing each other,
    neither able to walk off, so whoever's turn the pause stops at is
    engaged."""
    profile = profiles.for_battle(battle)
    state = profile.load(battle.state_json)
    first, second = state.combatants
    first.position, second.position = (0, 0), (1, 0)
    first.facing = hexes.direction_towards(first.position, second.position)
    second.facing = hexes.direction_towards(second.position, first.position)
    for figure in (first, second):
        figure.move_walk = figure.move_jog = figure.move_run = figure.move_sprint = 0
    battle.state_json = dump_state(state)
    battle.save(update_fields=["state_json"])


class EmptyReadingsAreKeptTest(SimpleTestCase):
    """An option that Shifts first carries its readings even when no hex has
    one, so the page can tell it Shifts first (#382 review); one never read
    carries none, so a stored pause can be told from it."""

    def setUp(self):
        super().setUp()
        self.attack = the_candidate(flanked_board(), ATTACK, FENN)
        self.assertTrue(self.attack.destinations)

    def test_no_reading_at_any_hex_is_stored_empty(self):
        payload = replace(self.attack, shift_readings=()).menu_payload()
        self.assertEqual(payload[turn_menu.SHIFT_READINGS_KEY], {})

    def test_an_option_never_read_stores_no_readings(self):
        payload = replace(self.attack, shift_readings=None).menu_payload()
        self.assertNotIn(turn_menu.SHIFT_READINGS_KEY, payload)


class RefusedShiftIsNotMadeTest(SimpleTestCase):
    """A recorded Shift's hex the replayed board refuses (``movement.
    move_refusal``) is not made: the option is carried out where the figure
    stands, as the engine would refuse the Shift."""

    def setUp(self):
        super().setUp()
        self.state = flanked_board()
        self.garrick = self.state.by_id(GARRICK)
        self.attack = the_candidate(self.state, ATTACK, FENN)

    def test_a_hex_the_board_refuses_leaves_the_board_as_it_was(self):
        taken = self.state.by_id(EBBA).position
        self.assertIsNotNone(
            movement.move_refusal(self.state, self.garrick, ATTACK, taken)
        )
        board, figure = spell_aim.after_the_shift(
            self.state, self.garrick, replace(self.attack, destination=taken)
        )
        self.assertIs(board, self.state)
        self.assertIs(figure, self.garrick)

    def test_a_hex_it_admits_is_shifted_to(self):
        self.assertIsNone(
            movement.move_refusal(self.state, self.garrick, ATTACK, SOUTH_EAST)
        )
        board, figure = spell_aim.after_the_shift(
            self.state, self.garrick, replace(self.attack, destination=SOUTH_EAST)
        )
        self.assertIsNot(board, self.state)
        self.assertEqual(figure.position, SOUTH_EAST)
