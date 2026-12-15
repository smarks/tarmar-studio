"""A weapon used mounted only on the battle board (tarmar-studio #372).

Spencer's ruling of 2026-12-15 on D18: the Cavalry Lance can't be taken in
hand on foot, and the board has no mounts. A Game Master may rule otherwise,
by readying it on the sheet or by choosing the pick-up himself. The sheet's
half is ``characters/tests/test_mounted_only_weapon.py``.
"""

from battle import control
from battle.engine import hexes
from battle.engine.state import BattleState, CombatantState, GroundWeapon, WeaponState
from battle.generation import _WEAPON_CANDIDATES
from battle.models import Battle, BattleEvent
from battle.persistence import dump_state
from battle.services import (
    _catalog_weapon,
    advance_turn,
    create_battle,
    record_player_action,
    set_combatant_control_mode,
    snapshot_character,
)
from battle.turn_menu import MOUNTED_ONLY_KEY
from characters.equipment_service import mounted_only_refusal
from characters.skills import points_for_level
from common.test_helpers import BaseTestCase, create_character

LANCE_ID = "cavalry_lance"
LANCE = {"item_id": LANCE_ID, "quantity": 1}
DAGGER = {"item_id": "dagger", "quantity": 1}


class MountedOnlySeatingTest(BaseTestCase):
    """What a character brings to the board."""

    def seat(self, *equipment: dict) -> CombatantState:
        return snapshot_character(
            create_character(
                self.create_user(f"lancer{len(equipment)}"),
                equipment=list(equipment),
                skills={"weapon (cavalry lance)": points_for_level(2)},
            ),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_it_is_neither_in_hand_nor_a_spare(self):
        seated = self.seat(LANCE, DAGGER)
        self.assertEqual(seated.weapon.item_id, "dagger")
        self.assertEqual(list(seated.spare_weapons), [])

    def test_a_figure_with_nothing_else_is_bare_handed(self):
        seated = self.seat(LANCE)
        self.assertEqual(seated.weapon.item_id, WeaponState().item_id)
        self.assertEqual(list(seated.spare_weapons), [])

    def test_one_a_game_master_readied_is_in_hand(self):
        seated = self.seat({**LANCE, "equipped": True}, DAGGER)
        self.assertEqual(seated.weapon.item_id, LANCE_ID)
        self.assertEqual(seated.weapon_skill_level, 2)


class MountedOnlyPickUpTest(BaseTestCase):
    """PICK UP WEAPON, for a lance lying beside a figure with empty hands."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.battle = create_battle(
            self.player,
            name="A lance on the ground",
            count=2,
            seed=4242,
            archetypes=("unarmoured duelist",),
        )
        state = BattleState.from_dict(self.battle.state_json)
        self.chooser, foe = state.combatants
        self.chooser.position, foe.position = (0, 0), (1, 0)
        self.chooser.facing = hexes.direction_towards((0, 0), (1, 0))
        foe.facing = hexes.direction_towards((1, 0), (0, 0))
        self.chooser.weapon, self.chooser.spare_weapons = WeaponState(), []
        state.ground_weapons.append(
            GroundWeapon(q=0, r=0, weapon=_catalog_weapon(LANCE_ID))
        )
        self.battle.state_json = dump_state(state)
        self.battle.save(update_fields=["state_json"])
        set_combatant_control_mode(
            self.battle.pk, self.chooser.combatant_id, control.MANUAL
        )
        self.battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)

    def choose(self, user, **choice) -> Battle:
        pending = self.battle.pending_input_json
        assert pending is not None
        battle, _events = record_player_action(
            self.battle.pk,
            user,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            **{"letter": "q", **choice},
        )
        return battle

    def mark_the_pick_up_as_the_ai_s(self) -> None:
        """Make the pick-up the option the AI would choose."""
        pending = self.battle.pending_input_json
        assert pending is not None
        for candidate in pending["candidates"]:
            candidate["ai_choice"] = candidate["letter"] == "q"
        self.battle.save(update_fields=["pending_input_json"])

    def test_the_menu_marks_the_pick_up(self):
        pending = self.battle.pending_input_json
        assert pending is not None
        self.assertEqual(
            {
                entry["letter"]: entry[MOUNTED_ONLY_KEY]
                for entry in pending["candidates"]
                if MOUNTED_ONLY_KEY in entry
            },
            {"q": LANCE_ID},
        )

    def test_a_player_may_not_pick_it_up_nor_hand_the_choice_over(self):
        self.mark_the_pick_up_as_the_ai_s()
        for as_ai in (False, True):
            with self.subTest(as_ai=as_ai):
                with self.assertRaisesMessage(
                    ValueError, mounted_only_refusal(LANCE_ID)
                ):
                    self.choose(self.player, as_ai=as_ai)
                self.battle.refresh_from_db()
                self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
                self.assertEqual(self.battle.turn_inputs_json or {}, {})
        # The figure's other choices are still the player's.
        self.assertNotEqual(
            self.choose(self.player, letter="k").status, Battle.STATUS_AWAITING
        )

    def test_a_game_master_may(self):
        battle = self.choose(self.create_dm())
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertTrue(
            BattleEvent.objects.filter(
                battle=battle,
                event_type="action",
                message__contains="picks up the Cavalry Lance",
            ).exists()
        )


class MountedOnlyGenerationTest(BaseTestCase):
    """No generated fighter is handed one."""

    def test_no_archetype_names_it(self):
        for archetype, candidates in _WEAPON_CANDIDATES.items():
            self.assertNotIn(LANCE_ID, candidates, archetype)
