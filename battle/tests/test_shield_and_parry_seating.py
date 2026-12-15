"""A seated character's shield stops and Weapon Parry (tarmar-studio #372).

Spencer's rulings of 2026-12-15: a held figure loses its shield's stops and
keeps its armour's, and Weapon Parry adds to a Defend. The engine rules on
both (tarmar-engine, ``CombatantState.shield_stops`` and
``weapon_parry_level``); it can only do so from what the studio seats.
"""

from dataclasses import asdict

from tarmar_engine.snapshot_baseline import FIELDS_BEFORE_ADDITIONS
from tarmar_engine.state import FIGURE_ADDITIONS_KEY

from battle.engine.state import CombatantState
from battle.models import Battle, BattleCombatant
from battle.persistence import ADDITIONS_FIELDS_KEY, TARMAR_PROFILE, load_state
from battle.services import (
    advance_turn,
    claim_seat,
    create_battle,
    release_seat,
    rename_combatant,
    set_seat_ready,
    snapshot_character,
    start_battle,
)
from battle.working_grants import engine_figures
from characters.equipment import get_item
from characters.skills import points_for_level
from characters.weapon_skill import WEAPON_PARRY_SKILL
from common.test_helpers import BaseTestCase, create_character, make_beast

#: The two fields, as a saved battle names them.
SHIELD_STOPS = "shield_stops"
WEAPON_PARRY_LEVEL = "weapon_parry_level"
#: Every field of a figure the release before this one knows.
KNOWN_BEFORE = FIELDS_BEFORE_ADDITIONS[CombatantState.__name__]

CHAINMAIL = {"item_id": "chainmail", "quantity": 1, "equipped": True}
LARGE_SHIELD = {"item_id": "large_shield", "quantity": 1}
BROADSWORD = {"item_id": "broadsword", "quantity": 1}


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
            (
                "beside a two-handed weapon",
                [
                    {"item_id": "halberd", "quantity": 1, "equipped": True},
                    CHAINMAIL,
                    LARGE_SHIELD,
                ],
            ),
        ):
            with self.subTest(case=case):
                seated = self.seat(equipment=equipment)
                self.assertEqual(seated.shield_stops, 0)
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
        two-handed one, and the shield's stops are still in ``stops`` (#373).
        Whatever is in ``stops`` is what ``shield_stops`` is a share of."""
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
        # The engine keeps both beside the figures, where the release before
        # it passes them over.
        self.assertEqual(
            [set(held) for held in saved.pop(FIGURE_ADDITIONS_KEY).values()],
            [{SHIELD_STOPS, WEAPON_PARRY_LEVEL}],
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
        self.assertEqual(seat.snapshot_additions_json[ADDITIONS_FIELDS_KEY], self.held)
        in_lobby = engine_figures(seat.battle)[seat.pk]
        set_seat_ready(seat.battle_id, seat.pk, self.game_master, ready=True)
        on_board = self.figure(start_battle(seat.battle_id))
        for figure in (in_lobby, on_board):
            self.assertEqual(
                (figure.shield_stops, figure.weapon_parry_level),
                tuple(self.held.values()),
            )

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
