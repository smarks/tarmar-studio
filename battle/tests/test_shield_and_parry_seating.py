"""A seated character's shield and Weapon Parry (tarmar-studio #372, #373).

Spencer's rulings of 2026-12-15: a held figure loses its shield's stops and
keeps its armour's, and Weapon Parry adds to a Defend. The engine rules on
both (tarmar-engine, ``CombatantState.shield_stops`` and
``weapon_parry_level``); it can only do so from what the studio seats. So too
for a shield beside a weapon that takes both hands, which gives nothing: the
studio seats the shield carried ready and which weapons take both hands, and
the engine decides at each moment whether the shield counts.
"""

import json
from dataclasses import asdict, replace

from tarmar_engine.snapshot_baseline import FIELDS_BEFORE_ADDITIONS
from tarmar_engine.state import FIGURE_ADDITIONS_KEY

from battle import control
from battle.classic_adaptation import classic_figure
from battle.engine.combat_math import stops_counted
from battle.engine.state import BattleState, CombatantState, WeaponState
from battle.models import Battle, BattleCombatant
from battle.persistence import (
    ADDITIONS_FIELDS_KEY,
    TARMAR_PROFILE,
    dump_state,
    load_state,
)
from battle.services import (
    advance_turn,
    claim_seat,
    create_battle,
    record_player_action,
    release_seat,
    rename_combatant,
    set_combatant_control_mode,
    set_seat_ready,
    snapshot_character,
    start_battle,
)
from battle.viewmodel import _tarmar_detail
from battle.wording import words
from battle.working_grants import engine_figures
from characters.equipment import board_can_fight_with, get_item
from characters.equipment_rules import equipment_catalog
from characters.skills import points_for_level
from characters.weapon_skill import WEAPON_PARRY_SKILL
from common.test_helpers import BaseTestCase, create_character, make_beast

#: The fields, as a saved battle names them.
SHIELD_STOPS = "shield_stops"
SHIELD_DEX_PENALTY = "shield_dex_penalty"
WEAPON_PARRY_LEVEL = "weapon_parry_level"
#: Every field of a figure the release before this one knows.
KNOWN_BEFORE = FIELDS_BEFORE_ADDITIONS[CombatantState.__name__]

CHAINMAIL = {"item_id": "chainmail", "quantity": 1, "equipped": True}
LARGE_SHIELD = {"item_id": "large_shield", "quantity": 1}
BROADSWORD = {"item_id": "broadsword", "quantity": 1}
HALBERD = {"item_id": "halberd", "quantity": 1, "equipped": True}


def own_stops(item_id: str) -> int:
    """What the catalog says the item stops."""
    return int((get_item(item_id) or {})["stops"])


class ShieldStopsSeatedTest(BaseTestCase):
    """``shield_stops`` is the shield's share of the ``stops`` beside it."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_user("shielded")

    def seat(self, **fields) -> CombatantState:
        return snapshot_character(
            create_character(self.owner, **fields),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_a_shield_in_use_is_split_out_of_the_stops(self):
        seated = self.seat(equipment=[BROADSWORD, CHAINMAIL, LARGE_SHIELD])
        self.assertEqual(seated.shield_stops, own_stops("large_shield"))
        self.assertEqual(
            seated.stops - seated.shield_stops,
            own_stops("chainmail"),
        )

    def test_a_shield_that_counts_for_no_stops_has_no_share(self):
        for case, equipment in (
            ("no shield", [BROADSWORD, CHAINMAIL]),
            (
                "packed",
                [BROADSWORD, CHAINMAIL, {**LARGE_SHIELD, "in_pack": True}],
            ),
        ):
            with self.subTest(case=case):
                seated = self.seat(equipment=equipment)
                self.assertFalse(seated.has_shield)
                self.assertEqual(seated.stops, own_stops("chainmail"))

    def test_only_the_shield_in_use_counts_and_without_its_modifier(self):
        """One shield at a time (#804), and the board reads no modifier (#752)."""
        seated = self.seat(
            equipment=[
                BROADSWORD,
                LARGE_SHIELD,
                {
                    "item_id": "small_shield",
                    "quantity": 1,
                    "equipped": True,
                    "stops_mod": 2,
                },
            ]
        )
        self.assertEqual(seated.shield_stops, own_stops("small_shield"))
        self.assertEqual(seated.stops, seated.shield_stops)

    def test_a_custom_shield_counts_its_own_number(self):
        seated = self.seat(
            equipment=[
                BROADSWORD,
                CHAINMAIL,
                {"name": "Door", "category": "shield", "quantity": 1, "stops": 4},
            ]
        )
        self.assertEqual(seated.shield_stops, 4)
        self.assertEqual(seated.stops, own_stops("chainmail") + 4)

    def test_it_stays_true_to_the_stops_when_the_board_seats_another_weapon(self):
        """A custom weapon in hand the board cannot seat gives way to a
        two-handed one: the shield is seated, and the engine counts it out
        beside the weapon the board seated, not the sheet's."""
        seated = self.seat(
            equipment=[
                {
                    "name": "Heirloom",
                    "category": "weapons",
                    "quantity": 1,
                    "equipped": True,
                },
                {"item_id": "halberd", "quantity": 1},
                CHAINMAIL,
                LARGE_SHIELD,
            ]
        )
        self.assertEqual(seated.weapon.item_id, "halberd")
        self.assertEqual(
            seated.stops - seated.shield_stops,
            own_stops("chainmail"),
        )
        self.assertFalse(seated.shield_counts)


class ShieldBesideTwoHandsTest(BaseTestCase):
    """The shield is seated whatever is in hand, and the engine says when it
    counts (#373)."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()

    def seat(self, *equipment: dict, **fields) -> CombatantState:
        return snapshot_character(
            create_character(self.game_master, equipment=list(equipment), **fields),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_every_weapon_says_whether_it_takes_both_hands(self):
        for item_id, weapon in equipment_catalog().weapons.items():
            if not board_can_fight_with(item_id):
                continue
            with self.subTest(weapon=item_id):
                seated = self.seat(
                    {"item_id": item_id, "quantity": 2, "equipped": True}
                )
                self.assertEqual(
                    [seated.weapon.two_handed]
                    + [spare.two_handed for spare in seated.spare_weapons],
                    [weapon.two_handed] * 2,
                )

    def test_the_same_shield_is_seated_beside_any_weapon(self):
        """Beside a halberd it counts for nothing: no bonus, no stops and no
        DEX penalty, and all three are there to come back."""
        shield = get_item("large_shield") or {}
        unshielded = self.seat(HALBERD, CHAINMAIL)
        for weapon, counts in ((BROADSWORD, True), (HALBERD, False)):
            with self.subTest(weapon=weapon["item_id"]):
                seated = self.seat(weapon, CHAINMAIL, LARGE_SHIELD)
                self.assertEqual(
                    (
                        seated.shield_bonus,
                        seated.shield_stops,
                        seated.shield_dex_penalty,
                    ),
                    (shield["shield_bonus"], shield["stops"], shield["dex_penalty"]),
                )
                self.assertLess(seated.shield_dex_penalty, 0)
                self.assertEqual(
                    seated.dexterity,
                    unshielded.dexterity + seated.shield_dex_penalty,
                )
                self.assertEqual(seated.shield_counts, counts)
        self.assertEqual(seated.adjusted_dexterity, unshielded.adjusted_dexterity)
        self.assertEqual(stops_counted(seated), stops_counted(unshielded))

    def test_a_penalty_dex_could_not_pay_is_not_paid_back(self):
        """DEX stops at 0: out of use, the shield gives back what it took."""
        armour = CHAINMAIL
        for dexterity in range(3, 8):
            with self.subTest(dexterity=dexterity):
                seated = self.seat(HALBERD, armour, LARGE_SHIELD, dexterity=dexterity)
                without = self.seat(HALBERD, armour, dexterity=dexterity)
                self.assertEqual(seated.adjusted_dexterity, without.dexterity)

    def test_the_sheet_still_counts_no_shield_beside_one(self):
        character = create_character(
            self.game_master, equipment=[HALBERD, CHAINMAIL, LARGE_SHIELD]
        )
        self.assertIsNone(character.shield_in_use_index)
        self.assertEqual(character.armor_stops, own_stops("chainmail"))
        self.assertEqual(
            character.combat_dexterity, character.combat_dexterity_without_modifiers
        )

    def test_a_change_of_weapon_takes_it_out_of_use_and_back(self):
        """The issue's case: a Club in hand, a Great Sword carried. The board
        can't seat a Club, whose damage varies, so it seats the Great Sword."""
        knight = create_character(
            self.game_master,
            name="Knight",
            strength=16,
            equipment=[
                {"item_id": "club", "quantity": 1, "equipped": True},
                {"item_id": "great_sword", "quantity": 1},
                BROADSWORD,
                LARGE_SHIELD,
            ],
        )
        battle = create_battle(
            self.game_master,
            name="Both hands",
            count=0,
            seed=7,
            character_ids=(knight.pk,),
            beast_slugs=(make_beast().slug,),
        )
        state = load_state(battle.state_json, TARMAR_PROFILE)
        figure = next(one for one in state.combatants if not one.is_beast)
        shield = get_item("large_shield") or {}
        with_it = {
            "Shield": f"+{shield['shield_bonus']}",
            "Stops": str(shield["stops"]),
            "DEX": str(knight.effective_dexterity + shield["dex_penalty"]),
        }
        without_it = {
            "Shield": "+0",
            "Stops": "0",
            "DEX": str(knight.effective_dexterity),
        }

        def take(item_id: str) -> None:
            """Take up the spare with this id, as CHANGE WEAPON leaves it."""
            spare = next(one for one in figure.spare_weapons if one.item_id == item_id)
            figure.spare_weapons.remove(spare)
            figure.spare_weapons.append(figure.weapon)
            figure.weapon = spare
            # As saved between turns, and by the fields the battle holds.
            dumped = dump_state(state)
            again = load_state(dumped, TARMAR_PROFILE).by_id(figure.combatant_id)
            self.assertEqual(again, figure)

        self.assertEqual(figure.weapon.item_id, "great_sword")
        self.assertEqual(self.card(state, figure), without_it)
        take("broadsword")
        self.assertEqual(self.card(state, figure), with_it)
        self.assertEqual(self.shield_row(state, figure)["note"], "")
        take("great_sword")
        self.assertEqual(self.card(state, figure), without_it)
        self.assertEqual(
            self.shield_row(state, figure)["note"],
            words().card.shield_beside_two_hands.format(weapon="Great Sword"),
        )

    def test_a_player_changing_weapon_is_told_before_and_after(self):
        """CHANGE WEAPON, played: the menu's working says what it does to the
        shield, the log says it happened, and the next card counts it out."""
        knight = create_character(
            self.game_master,
            name="Knight",
            strength=16,
            equipment=[
                {**BROADSWORD, "equipped": True},
                {"item_id": "great_sword", "quantity": 1},
                LARGE_SHIELD,
            ],
        )
        battle = create_battle(
            self.game_master,
            name="A change",
            count=0,
            seed=7,
            character_ids=(knight.pk,),
            beast_slugs=(make_beast().slug,),
        )
        state = load_state(battle.state_json, TARMAR_PROFILE)
        figure = next(one for one in state.combatants if not one.is_beast)
        foe = next(one for one in state.combatants if one.is_beast)
        figure.position, foe.position = (0, 0), (1, 0)
        battle.state_json = dump_state(state)
        battle.save(update_fields=["state_json"])
        set_combatant_control_mode(battle.pk, figure.combatant_id, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        pending = battle.pending_input_json
        change = next(row for row in pending["candidates"] if row["letter"] == "m")
        self.assertIn("Great Sword takes both hands", json.dumps(change))
        battle, events = record_player_action(
            battle.pk,
            self.game_master,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter="m",
        )
        self.assertTrue(
            any("is out of use: the Great Sword" in event.message for event in events)
        )
        state = load_state(battle.state_json, TARMAR_PROFILE)
        figure = state.by_id(figure.combatant_id)
        self.assertEqual(figure.weapon.item_id, "great_sword")
        self.assertEqual(self.card(state, figure)["Shield"], "+0")

    def test_a_shield_with_no_bonus_says_what_it_stops(self):
        """A custom shield adds no Target Number, so +0 alone would read as a
        shield out of use."""
        door = {"name": "Door", "category": "shield", "quantity": 1, "stops": 2}
        figure = self.seat(BROADSWORD, door)
        state = BattleState(arena_radius=4, combatants=[figure])
        self.assertEqual(self.card(state, figure)["Stops"], "2")
        row = self.shield_row(state, figure)
        self.assertEqual(
            (row["value"], row["note"]),
            ("+0", words().card.shield_of_stops_alone.format(stops=2)),
        )

    def test_a_held_figures_card_says_its_shield_is_no_use(self):
        figure = self.seat(BROADSWORD, CHAINMAIL, LARGE_SHIELD)
        holder = replace(figure, combatant_id=2, name="Holder")
        figure.grappled_by, holder.grappling = 2, 1
        state = BattleState(arena_radius=4, combatants=[figure, holder])
        card = self.card(state, figure)
        self.assertEqual(
            (card["Shield"], card["Stops"], card["DEX"]),
            ("+0", str(own_stops("chainmail")), str(figure.dexterity)),
        )
        self.assertEqual(
            self.shield_row(state, figure)["note"],
            words().card.shield_of_a_held_figure,
        )

    def rows(self, state, figure: CombatantState) -> dict[str, dict]:
        """The card's rows, by label."""
        groups = _tarmar_detail(state, figure)["groups"]
        return {row["label"]: row for group in groups for row in group["rows"]}

    def shield_row(self, state, figure: CombatantState) -> dict:
        return self.rows(state, figure)["Shield"]

    def card(self, state, figure: CombatantState) -> dict[str, str]:
        rows = self.rows(state, figure)
        return {label: rows[label]["value"] for label in ("Shield", "Stops", "DEX")}

    def test_classic_gives_a_two_handed_fighter_no_shield(self):
        """As before #373: no shield, none of its stops, none of its penalty."""
        for weapon in (HALBERD, BROADSWORD):
            with self.subTest(weapon=weapon["item_id"]):
                figure = classic_figure(
                    self.seat(weapon, CHAINMAIL, LARGE_SHIELD, strength=16),
                    position=(1, 1),
                    facing=0,
                )
                bare = classic_figure(
                    self.seat(weapon, CHAINMAIL, strength=16), position=(1, 1), facing=0
                )
                if weapon is HALBERD:
                    self.assertEqual(
                        (figure.shield, figure.armor, figure.dexterity),
                        (bare.shield, bare.armor, bare.dexterity),
                    )
                else:
                    self.assertNotEqual(figure.shield, bare.shield)
                    self.assertLess(figure.dexterity, bare.dexterity)


class WeaponParrySeatedTest(BaseTestCase):
    """``weapon_parry_level`` is the record's level in Weapon Parry."""

    def seat(self, skills: dict[str, int]) -> CombatantState:
        return snapshot_character(
            create_character(
                self.create_user(f"parry-{len(skills)}"),
                skills=skills,
                equipment=[BROADSWORD],
            ),
            1,
            display_name="Seated",
            archetype="",
            spells=(),
            mana=0,
        )

    def test_the_level_is_the_records(self):
        seated = self.seat({WEAPON_PARRY_SKILL: points_for_level(2), "stealth": 1})
        self.assertEqual(seated.weapon_parry_level, 2)

    def test_no_weapon_parry_is_level_0(self):
        seated = self.seat({"weapon (broadsword)": points_for_level(3)})
        self.assertEqual(seated.weapon_parry_level, 0)


class SavedBattlesTest(BaseTestCase):
    """A battle carries both fields, and one saved before them still plays."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        knight = create_character(
            self.game_master,
            name="Knight",
            skills={WEAPON_PARRY_SKILL: points_for_level(2)},
            equipment=[BROADSWORD, CHAINMAIL, LARGE_SHIELD],
        )
        self.battle = create_battle(
            self.game_master,
            name="Saved",
            count=0,
            seed=7,
            character_ids=(knight.pk,),
            beast_slugs=(make_beast().slug,),
        )

    def test_the_battle_holds_a_characters_and_a_beast_has_none(self):
        state = load_state(self.battle.state_json, TARMAR_PROFILE)
        knight = next(one for one in state.combatants if not one.is_beast)
        beast = next(one for one in state.combatants if one.is_beast)
        self.assertEqual(
            (knight.shield_stops, knight.weapon_parry_level),
            (own_stops("large_shield"), 2),
        )
        self.assertEqual((beast.shield_stops, beast.weapon_parry_level), (0, 0))

    def test_a_battle_saved_before_the_fields_loads_and_replays(self):
        saved = self.battle.state_json
        # The engine keeps them beside the figures, where the release before
        # it passes them over.
        self.assertEqual(
            [set(held) for held in saved.pop(FIGURE_ADDITIONS_KEY).values()],
            [{SHIELD_STOPS, SHIELD_DEX_PENALTY, WEAPON_PARRY_LEVEL}],
        )
        self.battle.save(update_fields=["state_json"])

        knight = next(
            one
            for one in load_state(saved, TARMAR_PROFILE).combatants
            if not one.is_beast
        )
        self.assertEqual((knight.shield_stops, knight.weapon_parry_level), (0, 0))
        self.assertEqual(
            knight.stops, own_stops("chainmail") + own_stops("large_shield")
        )

        battle, first = advance_turn(self.battle.pk)
        self.assertEqual(battle.turn_number, 1)
        Battle.objects.filter(pk=battle.pk).update(
            state_json=saved, turn_number=0, status=Battle.STATUS_SETUP
        )
        battle.events.all().delete()
        _battle, again = advance_turn(battle.pk)
        self.assertEqual(
            [event.message for event in first], [event.message for event in again]
        )


class SavedLobbiesTest(BaseTestCase):
    """A lobby keeps both fields, and the release before still opens it.

    That release refuses a figure with a field it doesn't know, so what the
    engine has added since stays out of the figure's own snapshot.
    """

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.knight = create_character(
            self.game_master,
            name="Knight",
            skills={WEAPON_PARRY_SKILL: points_for_level(2)},
            equipment=[BROADSWORD, CHAINMAIL, LARGE_SHIELD],
        )
        self.held = {SHIELD_STOPS: own_stops("large_shield"), WEAPON_PARRY_LEVEL: 2}
        self.penalty = (get_item("large_shield") or {})["dex_penalty"]

    def lobby(self, *, seated: bool) -> Battle:
        """A lobby with one open seat, the knight and a beast already in it
        when ``seated``, and generated fighters when not."""
        return create_battle(
            self.game_master,
            name="Lobby",
            count=0 if seated else 2,
            seed=7,
            character_ids=(self.knight.pk,) if seated else (),
            beast_slugs=(make_beast().slug,) if seated else (),
            player_seats=1,
        )

    def claimed(self) -> BattleCombatant:
        """The knight, claimed into a lobby's open seat."""
        battle = self.lobby(seated=False)
        seat = battle.combatants.get(is_open_seat=True)
        return claim_seat(
            battle.pk, seat.pk, self.game_master, character_id=self.knight.pk
        )

    def figure(self, battle: Battle) -> CombatantState:
        """The knight on the board of a started battle."""
        state = load_state(battle.state_json, TARMAR_PROFILE)
        return next(one for one in state.combatants if one.name == "Knight")

    def test_no_seat_names_a_field_the_release_before_does_not_know(self):
        for battle in (self.lobby(seated=True), self.claimed().battle):
            rows = battle.combatants.exclude(snapshot_json={})
            self.assertGreaterEqual(rows.count(), 2)
            for row in rows:
                with self.subTest(row=row.display_name):
                    self.assertLessEqual(set(row.snapshot_json), KNOWN_BEFORE)

    def test_what_it_does_not_know_is_kept_beside_and_reaches_the_board(self):
        seat = self.claimed()
        self.assertEqual(
            seat.snapshot_additions_json[ADDITIONS_FIELDS_KEY],
            {**self.held, SHIELD_DEX_PENALTY: self.penalty},
        )
        in_lobby = engine_figures(seat.battle)[seat.pk]
        set_seat_ready(seat.battle_id, seat.pk, self.game_master, ready=True)
        on_board = self.figure(start_battle(seat.battle_id))
        for figure in (in_lobby, on_board):
            self.assertEqual(
                (figure.shield_stops, figure.weapon_parry_level),
                tuple(self.held.values()),
            )

    def test_which_weapons_take_both_hands_is_kept_beside_too(self):
        """In hand and carried, so a change of weapon on the board takes the
        shield out of use or brings it back (#373)."""
        self.knight.equipment = [HALBERD, BROADSWORD, LARGE_SHIELD]
        self.knight.save()
        seat = self.claimed()
        stored = seat.snapshot_json
        for weapon in (stored["weapon"], *stored["spare_weapons"]):
            self.assertLessEqual(
                set(weapon), FIELDS_BEFORE_ADDITIONS[WeaponState.__name__]
            )
        set_seat_ready(seat.battle_id, seat.pk, self.game_master, ready=True)
        figure = self.figure(start_battle(seat.battle_id))
        self.assertEqual(
            [weapon.two_handed for weapon in (figure.weapon, *figure.spare_weapons)],
            [True, False],
        )
        self.assertEqual(figure.shield_dex_penalty, self.penalty)
        self.assertFalse(figure.shield_counts)

    def test_a_seat_given_up_keeps_nothing_of_its_figure(self):
        seat = self.claimed()
        released = release_seat(seat.battle_id, seat.pk, self.game_master)
        released.refresh_from_db()
        self.assertEqual(
            (released.snapshot_json, released.snapshot_additions_json), ({}, {})
        )

    def test_a_figure_renamed_in_the_lobby_keeps_both(self):
        seat = self.claimed()
        rename_combatant(seat.battle_id, seat.pk, "Sir Knight")
        figure = engine_figures(Battle.objects.get(pk=seat.battle_id))[seat.pk]
        self.assertEqual(figure.name, "Sir Knight")
        self.assertEqual(
            (figure.shield_stops, figure.weapon_parry_level),
            tuple(self.held.values()),
        )

    def test_a_seat_the_release_before_claimed_again_inherits_nothing(self):
        """That release fills a seat and leaves the column it doesn't know."""
        seat = self.claimed()
        left = seat.snapshot_additions_json
        release_seat(seat.battle_id, seat.pk, self.game_master)
        archer = create_character(self.game_master, name="Archer")
        seat = claim_seat(
            seat.battle_id, seat.pk, self.game_master, character_id=archer.pk
        )
        seat.snapshot_additions_json = left
        seat.save(update_fields=["snapshot_additions_json"])
        figure = engine_figures(Battle.objects.get(pk=seat.battle_id))[seat.pk]
        self.assertEqual(figure.name, "Archer")
        self.assertEqual((figure.shield_stops, figure.weapon_parry_level), (0, 0))

    def test_a_lobby_saved_before_the_fields_starts(self):
        """The release before stored every field it had, set or not."""
        seat = self.claimed()
        for row in seat.battle.combatants.all():
            figure = engine_figures(seat.battle)[row.pk]
            row.snapshot_json = {
                name: value
                for name, value in asdict(figure).items()
                if name in KNOWN_BEFORE
            }
            row.snapshot_additions_json = {}
            row.save()
        set_seat_ready(seat.battle_id, seat.pk, self.game_master, ready=True)
        figure = self.figure(start_battle(seat.battle_id))
        self.assertEqual((figure.shield_stops, figure.weapon_parry_level), (0, 0))
        self.assertEqual(
            figure.stops, own_stops("chainmail") + own_stops("large_shield")
        )
