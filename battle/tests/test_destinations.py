"""Placed destinations (#819, #866), on tarmar-engine v0.9.10.

Spencer's ruling of 2026-10-09: the engine takes a hex for the options that
place a figure (``Candidate.destination``, tarmar-engine #20), and the
studio's turn menu lets a player pick it.
"""

from django.urls import reverse
from tarmar_engine import actions, hexes, movement

from battle import profiles, turn_menu
from battle.engine.state import BattleState, GroundWeapon, WeaponState
from battle.models import Battle
from battle.persistence import dump_state
from battle.policy import Candidate
from battle.services import (
    MENU_TOKEN_KEY,
    _catalog_weapon,
    advance_turn,
    create_battle,
    menu_token,
    record_player_action,
    set_combatant_control_mode,
)
from battle.tests.choice_bodies import pause_answered
from battle.tests.fixed_refusals import with_fixed_refusals
from battle.tests.rulings_words import with_fixed_words
from common.test_helpers import BaseTestCase

from .test_lobby import started_battle_with_player
from .test_turn_menu import figure


class DestinationMenuTest(BaseTestCase):
    """The menu carries each placing option's legal hexes, from the engine."""

    def test_an_engaged_option_offers_its_shift_hexes(self):
        chooser = figure(1, "Aldwin", (0, 0))
        state = BattleState(
            arena_radius=4, combatants=[chooser, figure(2, "Foe", (1, 0))]
        )
        described = turn_menu.describe(
            state,
            chooser,
            Candidate("j", "ATTACK", 0.0, "", target_id=2),
            ai_choice=False,
        )
        self.assertEqual(
            set(described.destinations),
            set(movement.legal_destinations(state, chooser, "j")),
        )
        self.assertTrue(described.destinations)
        self.assertNotIn("destinations", described.to_payload())
        self.assertEqual(
            described.menu_payload()["destinations"],
            [list(cell) for cell in described.destinations],
        )
        # Each hex named as the engine names a far hex, in the same order, for
        # the picker's words (tarmar-engine #97); the log's payload has none.
        self.assertEqual(
            described.menu_payload()["destination_bearings"],
            [hexes.bearing((0, 0), cell).text for cell in described.destinations],
        )
        self.assertNotIn("destination_bearings", described.to_payload())

    def test_a_far_hex_is_named_by_its_bearing_from_the_figure(self):
        chooser = figure(1, "Aldwin", (0, 0))
        state = BattleState(
            arena_radius=6, combatants=[chooser, figure(2, "Foe", (5, 0))]
        )
        described = turn_menu.describe(
            state, chooser, Candidate("d", "DROP", 0.0, ""), ai_choice=False
        )
        named = dict(
            zip(described.destinations, described.destination_bearings, strict=True)
        )
        self.assertEqual(named[(-2, 0)], "2 hexes west")
        self.assertEqual(named[(1, -2)], "2 hexes north")
        self.assertEqual(named[(-1, -1)], "2 hexes (1 north-west, 1 west)")

    def test_a_plain_candidate_keeps_its_own_payload(self):
        plain = Candidate("k", "DEFEND", 0.3, "advice")
        self.assertEqual(turn_menu.menu_payload(plain), plain.to_payload())

    def test_each_entry_carries_the_letter_of_its_row(self):
        """A variant of a lettered option shows its row's letter: Sprint is
        MOVE (a), CHARGE ATTACK into hand-to-hand is CHARGE ATTACK (b), a
        yielded copy its option's; any other key is its own letter."""
        for key, letter in (
            ("a", "a"),
            ("sprint", "a"),
            ("sprint_yield", "a"),
            (actions.CHARGE_HTH_OPTION, "b"),
            (f"{actions.CHARGE_HTH_OPTION}{actions.YIELD_SUFFIX}", "b"),
            ("b_yield", "b"),
            ("w", "w"),
            ("x", "x"),
            ("y", "y"),
            ("hold_still", "hold_still"),
        ):
            with self.subTest(key=key):
                self.assertEqual(turn_menu.rules_letter(key), letter)
                stored = turn_menu.menu_payload(Candidate(key, key.upper(), 0.0, ""))
                (served,) = turn_menu.stored_menu([stored], lambda: (0, 0), 1)
                self.assertEqual(served[turn_menu.RULES_LETTER_KEY], letter)
                # Served only: the stored entry, and so the menu's token and
                # the decision the log records, hold the engine's option.
                self.assertNotIn(turn_menu.RULES_LETTER_KEY, stored)

    def test_every_variant_the_engine_names_has_one_row(self):
        """Every variant in the engine's ``MOVE_VARIANTS`` resolves to the
        one row its name begins with. Every battle page serves each menu
        entry's letter, so a variant added to the engine with no single row
        has to fail here, not on the page."""
        for variant, name in actions.MOVE_VARIANTS.items():
            with self.subTest(variant=variant):
                letter = turn_menu.rules_letter(variant)
                self.assertIn(letter, actions.ALL_OPTIONS)
                self.assertTrue(name.startswith(f"{actions.ALL_OPTIONS[letter]} ("))

    def test_every_option_the_engine_offers_has_a_letter(self):
        """Each key the engine can put on a menu, from each of its option
        sets, is served a letter: a lettered row's or a token's is its own,
        a variant's is its row's (above), a yielded copy's its option's."""
        own_letters = (
            set(actions.ALL_OPTIONS)
            | actions.SHEATHE_OPTIONS
            | actions.CAST_OPTIONS
            | actions.SHOT_OPTIONS
            | actions.NEW_WEAPON_OPTIONS
            | set(actions.GRAPPLED_ACTIONS)
            | set(actions.GRAPPLED_EXTRA_ACTIONS)
            | set(actions.GRAPPLER_ACTIONS)
            | set(actions.MAGIC_ACTIONS)
            | {actions.ANCHOR_OPTION}
        )
        for key in sorted(own_letters):
            with self.subTest(key=key):
                self.assertEqual(turn_menu.rules_letter(key), key)
        offered = (
            own_letters
            | set(actions.MOVE_VARIANTS)
            | actions.CHARGE_OPTIONS
            | actions.CLOSING_INTO_HTH_OPTIONS
            | actions.HELD_MENU
            | actions.HOLDING_MENU
        )
        for key in sorted(offered):
            with self.subTest(key=key):
                self.assertIn(
                    turn_menu.rules_letter(key),
                    actions.ALL_OPTIONS.keys() | own_letters,
                )
        for key in actions.YIELDABLE:
            yielded = f"{key}{actions.YIELD_SUFFIX}"
            with self.subTest(key=yielded):
                self.assertEqual(
                    turn_menu.rules_letter(yielded), turn_menu.rules_letter(key)
                )

    def test_a_charge_takes_no_hex(self):
        chooser = figure(1, "Aldwin", (0, 0))
        state = BattleState(
            arena_radius=6, combatants=[chooser, figure(2, "Foe", (4, 0))]
        )
        described = turn_menu.describe(
            state,
            chooser,
            Candidate("b", "CHARGE", 0.0, "", target_id=2),
            ai_choice=False,
        )
        self.assertEqual(described.destinations, ())
        self.assertNotIn("destinations", described.menu_payload())
        self.assertNotIn("destination_bearings", described.menu_payload())


class MenuStoredBeforeBearingsTest(BaseTestCase):
    """A battle parked on a player across the update to tarmar-engine
    v0.9.31 keeps the menu built at its pause, which has hexes but no
    bearings. The page reads them, so they are filled as the menu is served
    (``turn_menu.stored_menu``), and the choice made on it is checked
    against the menu as stored."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        battle, _events = advance_turn(battle.pk)
        self.current = battle.pending_input_json["candidates"]
        self.battle = battle
        # The menu a pause stores now, as the page is served it.
        self.current_served = self.served()
        # The menu as it was stored before the bearings existed, its token
        # hashed from that shape, as the pause then hashed it.
        stored = [
            {
                key: value
                for key, value in entry.items()
                if key != turn_menu.DESTINATION_BEARINGS_KEY
            }
            for entry in self.current
        ]
        battle.pending_input_json = {
            **battle.pending_input_json,
            "candidates": stored,
            MENU_TOKEN_KEY: menu_token(stored),
        }
        battle.save(update_fields=["pending_input_json"])
        self.battle = battle
        self.stored = battle.pending_input_json

    def served(self) -> list[dict]:
        self.login_as(self.player)
        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))
        self.assertEqual(response.status_code, 200)
        return response.json()["pending"]["candidates"]

    def test_the_menu_is_served_with_the_keys_the_page_reads(self):
        # Served as a menu stored now is, every entry with each hex's
        # bearing and the option's rules letter.
        self.assertTrue(
            any(entry.get(turn_menu.DESTINATIONS_KEY) for entry in self.current)
        )
        self.assertEqual(self.served(), self.current_served)

    def test_the_stored_menu_and_its_token_are_left_as_they_were(self):
        self.served()
        self.battle.refresh_from_db()
        self.assertEqual(self.battle.pending_input_json, self.stored)

    def test_a_hex_picked_on_it_is_taken(self):
        move = next(
            entry
            for entry in self.served()
            if entry.get(turn_menu.DESTINATIONS_KEY)
            and entry["letter"] in ("a", "c", "d")
        )
        hex_picked = move[turn_menu.DESTINATIONS_KEY][0]
        response = self.post_json(
            reverse("battle:act", args=[self.battle.pk]),
            {
                **pause_answered(self.stored),
                "letter": move["letter"],
                "target_id": move.get("target_id"),
                "destination": hex_picked,
            },
        )
        self.assertEqual(response.status_code, 200)
        moved = self.battle.events.filter(
            event_type="movement", actor=self.seat.display_name
        ).first()
        assert moved is not None
        self.assertEqual(moved.payload["to"], hex_picked)


class PickedDestinationTest(BaseTestCase):
    """A picked hex goes through the pause, the replay and the engine."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()

    def pending_move(self):
        battle, seat = started_battle_with_player(self)
        battle, _events = advance_turn(battle.pk)
        menu = battle.pending_input_json["candidates"]
        move = next(
            entry
            for entry in menu
            # A move to a hex: MOVE, or DODGE or DROP at the jog when the
            # figure's armour bars the Run.
            if entry.get("destinations") and entry["letter"] in ("a", "c", "d")
        )
        return battle, seat, move

    def act(self, battle, move, destination):
        return record_player_action(
            battle.pk,
            self.player,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter=move["letter"],
            target_id=move.get("target_id"),
            spell_key=move.get("spell_key") or "",
            destination=destination,
        )

    def test_the_figure_moves_to_the_hex_it_was_given(self):
        battle, seat, move = self.pending_move()
        hex_picked = tuple(move["destinations"][0])
        battle, _events = self.act(battle, move, hex_picked)
        decision = battle.events.get(event_type="decision", actor=seat.display_name)
        self.assertEqual(decision.payload["chosen"]["destination"], list(hex_picked))
        moved = battle.events.filter(
            event_type="movement", actor=seat.display_name
        ).first()
        assert moved is not None
        self.assertEqual(moved.payload["destination"], list(hex_picked))
        self.assertEqual(moved.payload["to"], list(hex_picked))

    @with_fixed_refusals
    def test_a_hex_the_option_cannot_take_is_refused(self):
        """Was: (99, 99) got ``destination_not_marked``; a hex off the arena
        now gets its own sentence, which names no hex (#326)."""
        battle, _seat, move = self.pending_move()
        with self.assertRaisesMessage(ValueError, "services.destination_off_arena"):
            self.act(battle, move, (99, 99))
        defend = next(
            entry
            for entry in battle.pending_input_json["candidates"]
            if not entry.get("destinations")
        )
        with self.assertRaisesMessage(ValueError, "services.destination_not_marked"):
            self.act(battle, defend, tuple(move["destinations"][0]))

    def test_the_endpoint_reads_the_hex(self):
        battle, seat, move = self.pending_move()
        self.login_as(self.player)
        url = reverse("battle:act", args=[battle.pk])
        body = {
            **pause_answered(battle.pending_input_json),
            "letter": move["letter"],
            "target_id": move.get("target_id"),
        }
        picked = move["destinations"][0]
        for bad in (
            "x",
            [1],
            [1, "q"],
            # Nothing is converted: each of these named a marked hex once
            # rounded or read as a number.
            [picked[0] + 0.5 if picked[0] >= 0 else picked[0] - 0.5, picked[1]],
            [str(picked[0]), str(picked[1])],
        ):
            with self.subTest(destination=bad):
                response = self.post_json(url, {**body, "destination": bad})
                self.assertEqual(response.status_code, 400)
        response = self.post_json(url, {**body, "destination": move["destinations"][0]})
        self.assertEqual(response.status_code, 200)

    def test_an_ai_hand_off_takes_no_hex_the_ai_did_not_name(self):
        battle, _seat, _move = self.pending_move()
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter="",
            as_ai=True,
        )
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)


#: Where the disarmed figure of the tests below stands, where the Broadsword
#: lies, four hexes west of it, and where its armed foe stands, east of it.
DISARMED_AT = (0, 0)
SWORD_LIES_AT = (-4, 0)
FOE_AT = (5, 0)
#: The hex the engine's own move makes for: the nearest the Broadsword can be
#: picked up from, three hexes off, inside both a run and a jog.
PICK_UP_FROM = (-3, 0)


def disarm_and_place(battle: Battle, seat_pk: int) -> Battle:
    """Rewrite a started battle's board: the figure of ``seat_pk`` stands
    bare-handed with a Broadsword lying four hexes west of it, able to jog
    and to run, and the other figure stands east of it in plate with a
    Broadsword in hand, an armed enemy it may not take into hand-to-hand.

    The plate holds the foe to a walk of one hex, so whichever of the two
    the initiative dice put first, the seated figure chooses with nobody
    beside it: a claimed seat's figure is dealt afresh each run, and a foe
    that could jog would reach it first on some deals and engage it."""
    state = profiles.for_battle(battle).load(battle.state_json)
    for combatant in state.combatants:
        combatant.spare_weapons = []
        if combatant.combatant_id == seat_pk:
            combatant.q, combatant.r = DISARMED_AT
            combatant.weapon = WeaponState()
            combatant.move_jog, combatant.move_run = 6, 10
        else:
            combatant.q, combatant.r = FOE_AT
            combatant.weapon = _catalog_weapon("broadsword")
            combatant.armour_tier, combatant.stops = "Heavy", 6
            combatant.move_walk, combatant.move_jog = 1, 1
            combatant.move_run, combatant.move_sprint = 0, 0
    state.ground_weapons.append(
        GroundWeapon(
            q=SWORD_LIES_AT[0], r=SWORD_LIES_AT[1], weapon=_catalog_weapon("broadsword")
        )
    )
    battle.state_json = dump_state(state)
    battle.save(update_fields=["state_json"])
    return battle


class DisarmedFigureKeepsItsOwnMoveTest(BaseTestCase):
    """A seated figure with no weapon in hand goes for the weapon on the
    ground when its player picks MOVE or DODGE and no hex.

    Since tarmar-engine 0.9.29 (engine #115) those two options name no enemy
    to close on: the move is the option's own hex, the one the weapon can be
    picked up from. The service put the player's hex in its place, which is
    no hex at all when none was picked, and the figure stood where it was
    while the menu went on promising a run. The AI's own turn and a hand-off
    to it always kept the hex.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        battle = disarm_and_place(battle, self.seat.pk)
        self.battle, _events = advance_turn(battle.pk)
        self.assertEqual(self.battle.pending_input_json["combatant_id"], self.seat.pk)

    def option(self, letter: str) -> dict:
        return next(
            entry
            for entry in self.battle.pending_input_json["candidates"]
            if entry["letter"] == letter
        )

    def play(self, letter: str, destination=None) -> dict:
        """Record ``letter`` for the seated figure and return its movement
        event's payload."""
        pending = self.battle.pending_input_json
        battle, _events = record_player_action(
            self.battle.pk,
            self.player,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter=letter,
            target_id=self.option(letter).get("target_id"),
            destination=destination,
        )
        moved = battle.events.filter(
            event_type="movement", actor=self.seat.display_name
        ).first()
        assert moved is not None, f"{self.seat.display_name} did not move"
        return moved.payload

    def test_the_engine_names_the_hex_and_no_enemy(self):
        for letter in ("a", "c"):
            with self.subTest(option=letter):
                entry = self.option(letter)
                self.assertIsNone(entry.get("target_id"))
                self.assertEqual(entry["destination"], list(PICK_UP_FROM))
                self.assertIn(list(PICK_UP_FROM), entry["destinations"])

    def test_move_with_no_hex_runs_for_the_weapon(self):
        moved = self.play("a")
        self.assertEqual((moved["gait"], moved["to"]), ("run", list(PICK_UP_FROM)))
        self.assertEqual(
            hexes.distance(tuple(moved["to"]), SWORD_LIES_AT), movement.CHARGE_REACH
        )

    def test_dodge_with_no_hex_jogs_for_the_weapon(self):
        moved = self.play("c")
        self.assertEqual((moved["gait"], moved["to"]), ("jog", list(PICK_UP_FROM)))

    def test_a_hex_the_player_picks_still_wins(self):
        elsewhere = next(
            cell for cell in self.option("a")["destinations"] if cell[0] > 0
        )
        moved = self.play("a", destination=tuple(elsewhere))
        self.assertEqual(moved["to"], elsewhere)

    def test_a_hand_off_to_the_ai_goes_for_the_weapon_too(self):
        pending = self.battle.pending_input_json
        marked = next(entry for entry in pending["candidates"] if entry["ai_choice"])
        self.assertEqual(marked["letter"], "c")
        battle, _events = record_player_action(
            self.battle.pk,
            self.dm,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter="",
            as_ai=True,
        )
        moved = battle.events.filter(
            event_type="movement", actor=self.seat.display_name
        ).first()
        assert moved is not None
        self.assertEqual(moved.payload["to"], list(PICK_UP_FROM))


@with_fixed_words
class DisarmedFigureMenuLineTest(BaseTestCase):
    """The MOVE and DODGE of a figure with no weapon in hand say where they
    go: toward a weapon on the ground, or nowhere (tarmar-engine #115). The
    lines read "toward the nearest enemy" and a bare "Dodge" while the
    engine made for the Broadsword. They name no weapon: the engine says
    which only in its rationale, shown beneath the line."""

    def board(self, *, sword: bool) -> tuple[BattleState, dict[str, tuple[str, str]]]:
        chooser = figure(
            1, "Aldwin", DISARMED_AT, weapon=WeaponState(), move_jog=6, move_run=10
        )
        foe = figure(2, "Foe", FOE_AT, armour_tier="Heavy", stops=6)
        state = BattleState(
            arena_radius=6,
            combatants=[chooser, foe],
            ground_weapons=[
                GroundWeapon(
                    q=SWORD_LIES_AT[0],
                    r=SWORD_LIES_AT[1],
                    weapon=_catalog_weapon("broadsword"),
                )
            ]
            if sword
            else [],
        )
        menu = turn_menu.player_menu(profiles.TARMAR_PROFILE, state, chooser)
        return state, {entry.letter: (entry.plain, entry.cost) for entry in menu}

    def test_the_lines_say_a_weapon_on_the_ground(self):
        _state, lines = self.board(sword=True)
        made_for = "tarmar_menu.weapon_on_the_ground"
        self.assertEqual(
            lines["a"], (f"tarmar_menu.run {made_for} 10", "tarmar_menu.fatigue 1")
        )
        self.assertEqual(
            lines["c"],
            (
                "tarmar_menu.dodge_toward "
                f"{made_for} tarmar_menu.dodge tarmar_menu.dodge_guards",
                "",
            ),
        )

    def test_with_nothing_to_run_to_the_move_says_it_stands(self):
        _state, lines = self.board(sword=False)
        self.assertEqual(
            lines["a"],
            (
                "turn_menu.stand tarmar_menu.nothing_to_run_to",
                "tarmar_menu.fatigue_if_moving 1",
            ),
        )
        self.assertEqual(lines["c"], ("tarmar_menu.dodge tarmar_menu.dodge_guards", ""))

    def test_an_armed_figures_line_is_not_read_as_going_for_a_weapon(self):
        """Only the move of a figure with no weapon in hand is the engine's
        own hex; a hex on any other candidate is not read as a weapon."""
        state, _lines = self.board(sword=True)
        chooser = state.by_id(1)
        chooser.weapon = _catalog_weapon("broadsword")
        described = turn_menu.describe(
            state,
            chooser,
            Candidate("a", "MOVE", 0.0, "", target_id=2, destination=PICK_UP_FROM),
            ai_choice=False,
        )
        self.assertEqual(described.plain, "tarmar_menu.run Foe 10")


class ManualRunnerFigureTest(BaseTestCase):
    """A manual figure nobody sits in is decided by the battle's runner."""

    def test_the_runner_picks_a_hex_too(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Pit", count=2, seed=9)
        first = battle.combatants.order_by("pk").first()
        assert first is not None
        set_combatant_control_mode(battle.pk, first.pk, "manual")
        battle, _events = advance_turn(battle.pk)
        menu = battle.pending_input_json["candidates"]
        placing = [entry for entry in menu if entry.get("destinations")]
        self.assertTrue(placing)
