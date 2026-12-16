"""A weapon used mounted only on the battle board (tarmar-studio #372).

Spencer's ruling of 2026-12-15 on D18: the Cavalry Lance can't be taken in
hand on foot, and the board has no mounts. A Game Master may rule otherwise,
by readying it on the sheet or by choosing the option himself. The sheet's
half is ``characters/tests/test_mounted_only_weapon.py``.
"""

from dataclasses import asdict, replace
from typing import Any

from tarmar_engine import actions
from tarmar_engine.snapshot_baseline import FIELDS_BEFORE_ADDITIONS

from battle import control, mounted_only
from battle.engine import hexes
from battle.engine.combat_math import stops_counted
from battle.engine.state import (
    BattleState,
    CombatantState,
    GroundWeapon,
    WeaponState,
    bare_handed_damage,
)
from battle.generation import _WEAPON_CANDIDATES
from battle.models import Battle, BattleCombatant
from battle.persistence import TARMAR_PROFILE, dump_state, load_state
from battle.services import (
    _catalog_weapon,
    advance_turn,
    claim_seat,
    create_battle,
    record_player_action,
    release_seat,
    rename_combatant,
    restart_battle,
    set_combatant_control_mode,
    set_seat_ready,
    snapshot_character,
    start_battle,
)
from battle.turn_menu import MOUNTED_ONLY_KEY
from characters.equipment_service import mounted_only_refusal
from characters.skills import points_for_level
from common.rolling import Roller
from common.test_helpers import BaseTestCase, create_character

LANCE_ID = "cavalry_lance"
LANCE = {"item_id": LANCE_ID, "quantity": 1}
DAGGER = {"item_id": "dagger", "quantity": 1}
LONGBOW = {"item_id": "longbow", "quantity": 1}
SABER = {"item_id": "saber", "quantity": 1}
LARGE_SHIELD = {"item_id": "large_shield", "quantity": 1}
#: A custom shield: stops of its own, and no Target Number bonus.
DOOR = {"name": "Door", "category": "shield", "quantity": 1, "stops": 4}


def shield_of(figure: CombatantState) -> tuple[int, ...]:
    """What a figure's shield gives and costs it, and the totals it is in."""
    return (
        figure.shield_bonus,
        figure.shield_stops,
        figure.shield_dex_penalty,
        figure.stops,
        figure.dexterity,
    )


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


class MountedOnlyTurnTest(BaseTestCase):
    """The options of a turn that put a weapon in hand, on a saved battle."""

    def setUp(self):
        super().setUp()
        self.player, self.dungeon_master = self.create_player(), self.create_dm()
        self.new_battle()

    def new_battle(self) -> None:
        self.battle = create_battle(
            self.player,
            name="A lance to hand",
            count=2,
            seed=4242,
            archetypes=("unarmoured duelist",),
        )

    def arm(
        self,
        *,
        in_hand: str = "",
        spares: tuple[str, ...] = (),
        lying: tuple[str, ...] = (),
        apart: int = 1,
    ) -> CombatantState:
        """Put two figures face to face, the first armed so, and save.

        READY WEAPON is for a figure no enemy stands beside (``apart``)."""
        state = BattleState.from_dict(self.battle.state_json)
        chooser, foe = state.combatants
        chooser.position, foe.position = (0, 0), (apart, 0)
        chooser.facing = hexes.direction_towards((0, 0), (1, 0))
        foe.facing = hexes.direction_towards((1, 0), (0, 0))
        chooser.weapon = _catalog_weapon(in_hand) if in_hand else WeaponState()
        chooser.spare_weapons = [_catalog_weapon(item_id) for item_id in spares]
        state.ground_weapons = [
            GroundWeapon(q=0, r=0, weapon=_catalog_weapon(item_id)) for item_id in lying
        ]
        self.battle.state_json = dump_state(state)
        self.battle.save(update_fields=["state_json"])
        self.chooser_id = chooser.combatant_id
        return chooser

    def pause(self) -> dict[str, dict]:
        """Make the first figure a person's and run to its menu, by letter."""
        set_combatant_control_mode(self.battle.pk, self.chooser_id, control.MANUAL)
        self.battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        pending = self.battle.pending_input_json
        assert pending is not None
        return {entry["letter"]: entry for entry in pending["candidates"]}

    def choose(self, user, **choice) -> Battle:
        pending = self.battle.pending_input_json
        assert pending is not None
        battle, _events = record_player_action(
            self.battle.pk,
            user,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            **choice,
        )
        return battle

    def figure(self) -> CombatantState:
        """The first figure as the battle holds it now."""
        self.battle.refresh_from_db()
        return BattleState.from_dict(self.battle.state_json).by_id(self.chooser_id)

    def test_only_a_game_master_may_take_one_up_by_any_option(self):
        """Nothing else to take up: the option names it, and is his."""
        options: dict[str, dict[str, Any]] = {
            "e": {"spares": (LANCE_ID,), "apart": 3},
            "m": {"in_hand": "saber", "spares": (LANCE_ID,)},
            "q": {"lying": (LANCE_ID,)},
        }
        for letter, armed in options.items():
            with self.subTest(letter=letter):
                self.new_battle()
                self.arm(**armed)
                menu = self.pause()
                self.assertEqual(menu[letter][MOUNTED_ONLY_KEY], LANCE_ID)
                self.assertIn("Cavalry Lance", menu[letter]["plain"])
                self.assertFalse(menu[letter]["ai_choice"])
                with self.assertRaisesMessage(
                    ValueError, mounted_only_refusal(LANCE_ID)
                ):
                    self.choose(self.player, letter=letter)
                self.battle.refresh_from_db()
                self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
                self.assertEqual(self.battle.turn_inputs_json or {}, {})
                battle = self.choose(self.dungeon_master, letter=letter)
                self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
                self.assertEqual(self.figure().weapon.item_id, LANCE_ID)

    def test_a_player_takes_up_the_weapon_beside_it(self):
        """The engine would pick the lance, the harder blow: the player's
        option is the saber, and the lance stays where it was."""
        options: dict[str, dict[str, Any]] = {
            "e": {"in_hand": "longbow", "spares": (LANCE_ID, "saber"), "apart": 3},
            "m": {"in_hand": "dagger", "spares": (LANCE_ID, "saber")},
            "q": {"in_hand": "dagger", "lying": (LANCE_ID, "saber")},
        }
        for letter, armed in options.items():
            with self.subTest(letter=letter):
                self.new_battle()
                self.arm(**armed)
                weapons = self.every_weapon()
                option = self.pause()[letter]
                self.assertNotIn(MOUNTED_ONLY_KEY, option)
                self.assertIn("Saber", option["plain"])
                self.choose(self.player, letter=letter)
                figure = self.figure()
                self.assertEqual(figure.weapon.item_id, "saber")
                left = (
                    [each.weapon for each in self.board().ground_weapons]
                    if letter == "q"
                    else figure.spare_weapons
                )
                self.assertEqual(left[0].item_id, LANCE_ID)
                # What was in hand before is slung or on the ground, not gone.
                self.assertEqual(self.every_weapon(), weapons)

    def every_weapon(self) -> list[str]:
        """The ids of every weapon on the board, carried or lying, sorted."""
        board = self.board()
        weapons = [each.weapon for each in board.ground_weapons]
        for figure in board.combatants:
            weapons += [figure.weapon, *figure.spare_weapons]
        return sorted(weapon.item_id for weapon in weapons if weapon.item_id)

    def board(self) -> BattleState:
        return BattleState.from_dict(self.battle.state_json)

    def test_handing_the_choice_to_the_ai_takes_up_none(self):
        self.arm(spares=(LANCE_ID,), lying=(LANCE_ID,))
        self.pause()
        self.choose(self.dungeon_master, letter="", as_ai=True)
        self.assertEqual(self.figure().weapon.item_id, "")

    def test_the_ai_takes_up_none(self):
        """Bare-handed beside two of them, for as long as the fight lasts."""
        self.arm(spares=(LANCE_ID,), lying=(LANCE_ID,))
        for _turn in range(6):
            self.battle, _events = advance_turn(self.battle.pk)
            for figure in self.board().combatants:
                self.assertNotEqual(figure.weapon.item_id, LANCE_ID)

    def test_the_ai_is_offered_no_option_that_would_take_one_up(self):
        """Nor spends a turn on one that would then do nothing."""
        cases: tuple[dict[str, Any], ...] = (
            {"spares": (LANCE_ID,), "apart": 3},
            {"in_hand": "dagger", "spares": (LANCE_ID,)},
            {"lying": (LANCE_ID,)},
        )
        for armed in cases:
            with self.subTest(armed=armed):
                self.arm(**armed)
                state = self.board()
                decision = mounted_only.choose_option(
                    state, state.by_id(self.chooser_id), every_target=False
                )
                offered = {candidate.letter for candidate in decision.candidates}
                self.assertTrue(offered)
                self.assertTrue(offered.isdisjoint(actions.REARM_OPTIONS))
                self.assertIn(decision.chosen.letter, offered)

    def test_the_ai_would_take_the_same_weapon_were_it_not_mounted_only(self):
        """So the test above doesn't pass by the AI's own preference."""
        self.arm(spares=("saber",))
        for _turn in range(6):
            self.battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(self.figure().weapon.item_id, "saber")

    def test_a_choice_whose_weapon_has_gone_is_asked_again(self):
        """A player's saber, recorded, and then only the lance to take up."""
        self.arm(spares=(LANCE_ID, "saber"), apart=3)
        self.assertNotIn(MOUNTED_ONLY_KEY, self.pause()["e"])
        choice = {"letter": "e", "target_id": None, "spell_key": ""}
        self.arm(spares=(LANCE_ID,), apart=3)
        self.battle.turn_inputs_json = {str(self.chooser_id): choice}
        self.battle.save(update_fields=["turn_inputs_json"])
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, {})

    def test_an_option_whose_weapon_goes_before_it_is_played_takes_up_none(self):
        """Another figure took the saber first: the engine picks again, and
        the lance is still no pick of its own."""
        self.arm(spares=(LANCE_ID,), lying=(LANCE_ID,))
        state = self.board()
        figure = state.by_id(self.chooser_id)
        events: list = []
        runner = mounted_only.OnFootRunner(state, Roller(seed=1), events.append)
        for play in (runner.ready_weapon, runner.change_weapon, runner.pick_up_weapon):
            play(figure)
            self.assertEqual(figure.weapon.item_id, "")
        self.assertEqual([spare.item_id for spare in figure.spare_weapons], [LANCE_ID])
        self.assertEqual(
            [each.weapon.item_id for each in state.ground_weapons], [LANCE_ID]
        )


class MountedOnlyLobbyTest(BaseTestCase):
    """A lobby saved before the ruling, with a lance in a seat's snapshot."""

    def setUp(self):
        super().setUp()
        self.dungeon_master, self.player = self.create_dm(), self.create_player()

    def started(
        self,
        *equipment: dict,
        after_claim: list[dict] | None = None,
        skills: dict[str, int] | None = None,
        saved_before: bool = True,
    ) -> CombatantState:
        """Claim a seat with this gear, change the sheet, start the battle.

        Args:
            equipment: What the sheet holds at the claim, a lance in hand.
            after_claim: What it holds as the battle starts, when that differs.
            skills: The character's skills.
            saved_before: Whether the seat is as the release before #373 saved
                one (:meth:`as_saved_before`), not as this one does.
        """
        player = self.player
        battle = create_battle(
            self.dungeon_master, name="Old lobby", count=1, seed=7, player_seats=1
        )
        character = create_character(
            player, equipment=list(equipment), skills=skills or {}
        )
        seat = claim_seat(
            battle.pk,
            battle.combatants.get(is_open_seat=True).pk,
            player,
            character_id=character.pk,
        )
        self.assertEqual(seat.snapshot_json["weapon"]["item_id"], LANCE_ID)
        if saved_before:
            self.as_saved_before(seat)
        if after_claim is not None:
            character.equipment = after_claim
            character.save()
        set_seat_ready(battle.pk, seat.pk, player, ready=True)
        battle = start_battle(battle.pk)
        for snapshot in (battle.state_json, battle.initial_state_json):
            figure = load_state(snapshot, TARMAR_PROFILE).by_id(seat.pk)
            self.assertNotIn(LANCE_ID, [each.item_id for each in figure.spare_weapons])
        return figure

    def as_saved_before(self, seat: BattleCombatant) -> None:
        """Make a seat what the release before #373 saved: a lance slung too,
        and no word of which weapons take both hands or what of its stops and
        DEX penalty is its shield's."""
        self.assertLessEqual(
            set(seat.snapshot_json), FIELDS_BEFORE_ADDITIONS[CombatantState.__name__]
        )
        lance = _catalog_weapon(LANCE_ID)
        seat.snapshot_json["spare_weapons"].append(
            {
                name: value
                for name, value in asdict(lance).items()
                if name in FIELDS_BEFORE_ADDITIONS[WeaponState.__name__]
            }
        )
        seat.snapshot_additions_json = {}
        seat.save(update_fields=["snapshot_json", "snapshot_additions_json"])

    def seated_now(self, *equipment: dict) -> CombatantState:
        """A figure the sheet arms as it would on this release."""
        return snapshot_character(
            create_character(self.player, equipment=list(equipment)),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_one_the_migration_put_down_is_not_in_hand(self):
        figure = self.started(
            {**LANCE, "equipped": True},
            DAGGER,
            after_claim=[{**LANCE, "equipped": False}, DAGGER],
        )
        self.assertEqual(figure.weapon.item_id, "dagger")
        self.assertEqual(figure.spare_weapons, [])

    def test_the_weapon_taken_instead_is_used_at_its_own_skill(self):
        figure = self.started(
            {**LANCE, "equipped": True},
            DAGGER,
            after_claim=[LANCE, DAGGER],
            skills={"weapon (dagger)": points_for_level(2)},
        )
        self.assertEqual(figure.weapon_skill_level, 2)

    def test_a_seat_saved_before_is_armed_as_the_sheet_would(self):
        """Beside a shield, the first that leaves it a hand; with none such, a
        two-handed one. Nothing would take the shield out of use beside that,
        so its bonus goes."""
        for carried, in_hand, keeps_bonus in (
            ([LONGBOW, SABER, LARGE_SHIELD], "saber", True),
            ([LONGBOW, LARGE_SHIELD], "longbow", False),
            ([LONGBOW, SABER], "longbow", False),
        ):
            with self.subTest(carried=[item["item_id"] for item in carried]):
                figure = self.started(
                    {**LANCE, "equipped": True}, *carried, after_claim=[LANCE, *carried]
                )
                seated = self.seated_now(LANCE, *carried)
                self.assertEqual(figure.weapon.item_id, in_hand)
                self.assertEqual(
                    [figure.weapon, *figure.spare_weapons],
                    [
                        replace(weapon, two_handed=False)
                        for weapon in (seated.weapon, *seated.spare_weapons)
                    ],
                )
                self.assertEqual(
                    figure.shield_bonus, seated.shield_bonus if keeps_bonus else 0
                )

    def test_a_seat_saved_now_is_the_figure_the_sheet_would_seat(self):
        """The same weapons, and the shield whole: the engine leaves it out
        beside a two-handed weapon and counts it again beside another."""
        for carried, in_hand, counts in (
            ([LONGBOW, SABER, LARGE_SHIELD], "saber", True),
            ([LONGBOW, LARGE_SHIELD], "longbow", False),
            ([LONGBOW, SABER], "longbow", False),
            # A shield with stops and no bonus is a shield all the same.
            ([LONGBOW, SABER, DOOR], "saber", True),
            ([LONGBOW, DOOR], "longbow", False),
        ):
            with self.subTest(carried=[item.get("item_id") for item in carried]):
                figure = self.started(
                    {**LANCE, "equipped": True},
                    *carried,
                    after_claim=[LANCE, *carried],
                    saved_before=False,
                )
                seated = self.seated_now(LANCE, *carried)
                self.assertEqual(figure.weapon.item_id, in_hand)
                self.assertEqual(
                    (figure.weapon, figure.spare_weapons),
                    (seated.weapon, seated.spare_weapons),
                )
                self.assertEqual(shield_of(figure), shield_of(seated))
                self.assertEqual(figure.shield_counts, counts)

    def test_a_seat_saved_now_has_its_shield_back_beside_a_one_handed_weapon(self):
        carried = [LONGBOW, LARGE_SHIELD]
        figure = self.started(
            {**LANCE, "equipped": True},
            *carried,
            after_claim=[LANCE, *carried],
            saved_before=False,
        )
        beside_the_bow = (stops_counted(figure), figure.adjusted_dexterity)
        figure.weapon = _catalog_weapon("saber")
        seated = self.seated_now(SABER, LARGE_SHIELD)
        self.assertTrue(figure.shield_counts)
        self.assertGreater(figure.shield_bonus, 0)
        self.assertEqual(shield_of(figure), shield_of(seated))
        self.assertNotEqual(
            (stops_counted(figure), figure.adjusted_dexterity), beside_the_bow
        )

    def test_with_nothing_else_the_figure_is_bare_handed(self):
        figure = self.started({**LANCE, "equipped": True}, after_claim=[LANCE])
        self.assertEqual(figure.weapon.item_id, "")
        self.assertEqual(figure.weapon.damage, bare_handed_damage(figure.strength))
        self.assertEqual(figure.weapon_skill_level, 0)

    def test_one_a_game_master_readied_stays_in_hand(self):
        figure = self.started({**LANCE, "equipped": True}, DAGGER)
        self.assertEqual(figure.weapon.item_id, LANCE_ID)
        self.assertEqual([each.item_id for each in figure.spare_weapons], ["dagger"])


class MountedOnlyRestartTest(BaseTestCase):
    """A restart is a start: the battle's first board follows the same rule."""

    def setUp(self):
        super().setUp()
        self.dungeon_master = self.create_dm()
        self.lancer = create_character(
            self.dungeon_master, equipment=[{**LANCE, "equipped": True}, DAGGER]
        )
        self.battle = create_battle(
            self.dungeon_master,
            name="Begun before",
            count=1,
            seed=7,
            character_ids=(self.lancer.pk,),
        )
        self.seat = self.battle.combatants.get(character=self.lancer)
        self.assertEqual(self.in_hand(), LANCE_ID)

    def in_hand(self) -> str:
        self.battle.refresh_from_db()
        state = BattleState.from_dict(self.battle.state_json)
        return state.by_id(self.seat.pk).weapon.item_id

    def test_a_lance_no_sheet_has_in_hand_is_put_down(self):
        self.lancer.equipment = [LANCE, DAGGER]
        self.lancer.save()
        advance_turn(self.battle.pk)
        restart_battle(self.battle.pk, is_game_master=True)
        self.assertEqual(self.in_hand(), "dagger")

    def test_a_weapon_the_catalog_no_longer_has_is_taken_up_all_the_same(self):
        """A battle saved before an item was renamed or retired still starts."""
        self.lancer.equipment = [LANCE, DAGGER]
        self.lancer.save()
        for shield_bonus in (0, 2):
            with self.subTest(shield_bonus=shield_bonus):
                board = BattleState.from_dict(self.battle.initial_state_json)
                figure = board.by_id(self.seat.pk)
                figure.spare_weapons[0].item_id = "retired_blade"
                figure.shield_bonus = shield_bonus
                Battle.objects.filter(pk=self.battle.pk).update(
                    initial_state_json=board.to_dict()
                )
                restart_battle(self.battle.pk, is_game_master=True)
                self.assertEqual(self.in_hand(), "retired_blade")
                restarted = BattleState.from_dict(self.battle.state_json)
                self.assertEqual(
                    restarted.by_id(self.seat.pk).shield_bonus, shield_bonus
                )

    def test_a_shield_beside_the_weapon_taken_instead_is_kept(self):
        """Begun on this release with the lance readied: the bow leaves the
        shield out of use, and it is still there for a one-handed weapon."""
        carried = [LONGBOW, LARGE_SHIELD]
        lancer = create_character(
            self.dungeon_master, equipment=[{**LANCE, "equipped": True}, *carried]
        )
        battle = create_battle(
            self.dungeon_master,
            name="Begun now",
            count=1,
            seed=7,
            character_ids=(lancer.pk,),
        )
        seat = battle.combatants.get(character=lancer)
        begun = load_state(battle.state_json, TARMAR_PROFILE).by_id(seat.pk)
        self.assertEqual(begun.weapon.item_id, LANCE_ID)
        lancer.equipment = [LANCE, *carried]
        lancer.save()
        advance_turn(battle.pk)
        restart_battle(battle.pk, is_game_master=True)
        battle.refresh_from_db()
        figure = load_state(battle.state_json, TARMAR_PROFILE).by_id(seat.pk)
        self.assertEqual(figure.weapon.item_id, "longbow")
        self.assertFalse(figure.shield_counts)
        self.assertGreater(figure.shield_bonus, 0)
        self.assertEqual(shield_of(figure), shield_of(begun))

    def test_a_lance_a_game_master_readied_is_back_in_hand(self):
        restart_battle(self.battle.pk, is_game_master=True)
        self.assertEqual(self.in_hand(), LANCE_ID)

    def test_a_figure_whose_character_is_gone_has_no_ruling_to_keep_one(self):
        BattleCombatant.objects.filter(pk=self.seat.pk).update(character=None)
        restart_battle(self.battle.pk, is_game_master=True)
        self.assertEqual(self.in_hand(), "dagger")

    def test_a_battle_that_goes_on_keeps_the_lance_it_has(self):
        self.lancer.equipment = [LANCE, DAGGER]
        self.lancer.save()
        self.assertEqual(self.in_hand(), LANCE_ID)
        rename_combatant(self.battle.pk, self.seat.pk, "Still Armed")
        self.assertEqual(self.in_hand(), LANCE_ID)


class SeatAdditionsTest(BaseTestCase):
    """The column the next release fills holds nothing of a figure that left."""

    def test_a_seat_that_changes_hands_empties_it(self):
        owner = self.create_dm()
        battle = create_battle(owner, name="Rolled back", count=1, player_seats=1)
        seat = battle.combatants.get(is_open_seat=True)
        left = {"weapon_parry_level": 3}

        def leave() -> None:
            BattleCombatant.objects.filter(pk=seat.pk).update(
                snapshot_additions_json=left
            )

        def kept() -> dict:
            seat.refresh_from_db()
            return seat.snapshot_additions_json

        leave()
        claim_seat(battle.pk, seat.pk, owner, character_id=create_character(owner).pk)
        self.assertEqual(kept(), {})
        leave()
        rename_combatant(battle.pk, seat.pk, "The Same Figure")
        self.assertEqual(kept(), left)
        release_seat(battle.pk, seat.pk, owner)
        self.assertEqual(kept(), {})


class MountedOnlyGenerationTest(BaseTestCase):
    """No generated fighter is handed one."""

    def test_no_archetype_names_it(self):
        for archetype, candidates in _WEAPON_CANDIDATES.items():
            self.assertNotIn(LANCE_ID, candidates, archetype)
