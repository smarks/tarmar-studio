"""The length of every weapon the studio seats (tarmar-studio #369).

A weapon is long, medium or short, and by that the engine decides what it can
do in hand-to-hand. The engine can only decide from what the studio sends, so
each weapon from the catalog carries the catalog's ``length`` wherever it
sits: in hand, carried, in a lobby's seat, with a generated fighter or on the
ground. A weapon the catalog gives none keeps the engine's default.
"""

from dataclasses import asdict, replace
from unittest import mock

from tarmar_engine import weapons
from tarmar_engine.snapshot_baseline import FIELDS_BEFORE_ADDITIONS

from battle import control
from battle.classic_adaptation import classic_figure
from battle.engine.state import CombatantState, WeaponState
from battle.models import Battle
from battle.persistence import TARMAR_PROFILE, dump_state, load_state
from battle.services import (
    _catalog_weapon,
    advance_turn,
    claim_seat,
    create_battle,
    record_player_action,
    set_combatant_control_mode,
    set_seat_ready,
    snapshot_character,
    start_battle,
)
from characters.equipment import board_can_fight_with, get_item
from characters.equipment_rules import (
    WEAPON_LENGTHS,
    equipment_catalog,
    equipment_rules,
)
from common.test_helpers import BaseTestCase, create_character, make_beast

#: The length of a weapon the engine is told none for.
DEFAULT_LENGTH = WeaponState.length

GREAT_SWORD = {"item_id": "great_sword", "quantity": 1, "equipped": True}
BROADSWORD = {"item_id": "broadsword", "quantity": 1}
DAGGER = {"item_id": "dagger", "quantity": 1}


def lengths(figure: CombatantState) -> list[str]:
    """The length of the weapon in hand, then of each one carried."""
    return [weapon.length for weapon in (figure.weapon, *figure.spare_weapons)]


class SeatedLengthTest(BaseTestCase):
    """What one character's weapons are seated with."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_user("reaching")

    def seat(self, *equipment: dict, **fields) -> CombatantState:
        return snapshot_character(
            create_character(self.owner, equipment=list(equipment), **fields),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_every_catalog_weapon_carries_its_own_in_hand_and_spare(self):
        missiles = equipment_rules().missile_classes
        seen = set()
        for item_id, weapon in equipment_catalog().weapons.items():
            if not board_can_fight_with(item_id):
                continue
            with self.subTest(weapon=item_id):
                seated = self.seat(
                    {"item_id": item_id, "quantity": 2, "equipped": True}
                )
                self.assertEqual(lengths(seated), [weapon.length or DEFAULT_LENGTH] * 2)
                if weapon.weapon_class not in missiles and not weapon.throwable:
                    self.assertIsNotNone(weapon.length)
                seen.add(weapon.length)
        self.assertEqual(seen, {*WEAPON_LENGTHS, None})

    def test_the_three_of_the_approved_table(self):
        seated = self.seat(GREAT_SWORD, BROADSWORD, DAGGER)
        self.assertEqual(lengths(seated), ["long", "medium", "short"])

    def test_bare_hands_fight_as_short(self):
        self.assertEqual(
            weapons.length_in_hand(self.seat()), weapons.WeaponLength.SHORT
        )

    def test_a_bow_has_none(self):
        seated = self.seat({"item_id": "longbow", "quantity": 1})
        self.assertEqual(seated.weapon.length, DEFAULT_LENGTH)
        self.assertIsNone(weapons.length_in_hand(seated))

    def test_a_canon_with_no_lengths_seats_the_engines_default(self):
        """The canon and the code arrive in one release, but a canon from
        before it must still seat a fighter."""
        item = {**(get_item("great_sword") or {})}
        for length in ("absent", None):
            with self.subTest(length=length):
                item.pop("length", None)
                if length is None:
                    item["length"] = None
                with mock.patch("battle.services.get_item", return_value=item):
                    weapon = _catalog_weapon("great_sword")
                self.assertEqual(weapon.length, DEFAULT_LENGTH)

    def test_classic_reads_no_length(self):
        """Its hand-to-hand is its own: a figure is the same one whatever the
        length of what it holds."""
        seated = self.seat(GREAT_SWORD, strength=16)
        figures = [
            classic_figure(
                replace(seated, weapon=replace(seated.weapon, length=length)),
                position=(1, 1),
                facing=0,
            )
            for length in WEAPON_LENGTHS
        ]
        self.assertEqual(figures[1:], figures[:-1])


class LengthOnTheBoardTest(BaseTestCase):
    """What a battle holds, saves and loads."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.knight = create_character(
            self.game_master,
            name="Knight",
            strength=16,
            equipment=[GREAT_SWORD, BROADSWORD, DAGGER],
        )

    def battle(self, **fields) -> Battle:
        return create_battle(
            self.game_master,
            **{
                "name": "Lengths",
                "count": 0,
                "seed": 7,
                "character_ids": (self.knight.pk,),
                "beast_slugs": (make_beast().slug,),
                **fields,
            },
        )

    @staticmethod
    def figures(battle: Battle) -> list[CombatantState]:
        return load_state(battle.state_json, TARMAR_PROFILE).combatants

    def named(self, battle: Battle) -> CombatantState:
        return next(one for one in self.figures(battle) if one.name == "Knight")

    def test_a_saved_battle_keeps_each_and_a_beast_has_none(self):
        battle = self.battle()
        self.assertEqual(lengths(self.named(battle)), ["long", "medium", "short"])
        beast = next(one for one in self.figures(battle) if one.is_beast)
        self.assertIsNone(weapons.length_in_hand(beast))

    def test_a_generated_fighters_are_the_catalogs(self):
        battle = self.battle(count=6, character_ids=(), beast_slugs=())
        armed = [
            weapon
            for figure in self.figures(battle)
            for weapon in (figure.weapon, *figure.spare_weapons)
            if weapon.item_id
        ]
        self.assertTrue(armed)
        for weapon in armed:
            with self.subTest(weapon=weapon.item_id):
                self.assertEqual(
                    weapon.length,
                    (get_item(weapon.item_id) or {}).get("length") or DEFAULT_LENGTH,
                )

    def test_a_lobbys_seat_keeps_them_beside_the_snapshot(self):
        """The release before refuses a weapon with a field it doesn't know,
        so the length stays out of the figure's own snapshot."""
        lobby = self.battle(count=2, character_ids=(), beast_slugs=(), player_seats=1)
        seat = lobby.combatants.get(is_open_seat=True)
        seat = claim_seat(
            lobby.pk, seat.pk, self.game_master, character_id=self.knight.pk
        )
        stored = seat.snapshot_json
        for weapon in (stored["weapon"], *stored["spare_weapons"]):
            self.assertLessEqual(
                set(weapon), FIELDS_BEFORE_ADDITIONS[WeaponState.__name__]
            )
        set_seat_ready(lobby.pk, seat.pk, self.game_master, ready=True)
        started = start_battle(lobby.pk)
        self.assertEqual(lengths(self.named(started)), ["long", "medium", "short"])

    def test_a_weapon_on_the_ground_keeps_its_own(self):
        """Dropped for another by CHANGE WEAPON, played, and saved there."""
        battle = self.battle()
        state = load_state(battle.state_json, TARMAR_PROFILE)
        knight = next(one for one in state.combatants if not one.is_beast)
        beast = next(one for one in state.combatants if one.is_beast)
        knight.position, beast.position = (0, 0), (1, 0)
        battle.state_json = dump_state(state)
        battle.save(update_fields=["state_json"])
        set_combatant_control_mode(battle.pk, knight.combatant_id, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        pending = battle.pending_input_json
        self.assertIn("m", [row["letter"] for row in pending["candidates"]])
        battle, _events = record_player_action(
            battle.pk,
            self.game_master,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter="m",
        )
        state = load_state(battle.state_json, TARMAR_PROFILE)
        lying = {one.weapon.item_id: one.weapon.length for one in state.ground_weapons}
        self.assertEqual(lying.get("great_sword"), "long")

    def test_a_battle_saved_before_lengths_plays_every_weapon_as_medium(self):
        battle = self.battle()
        state = load_state(battle.state_json, TARMAR_PROFILE)
        knight = next(one for one in state.combatants if not one.is_beast)
        known = FIELDS_BEFORE_ADDITIONS[WeaponState.__name__]
        knight.weapon = WeaponState(
            **{
                name: value
                for name, value in asdict(knight.weapon).items()
                if name in known
            }
        )
        battle.state_json = dump_state(state)
        battle.save(update_fields=["state_json"])
        self.assertTrue(weapons.swings_in_close(self.named(battle)))
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.turn_number, 1)
