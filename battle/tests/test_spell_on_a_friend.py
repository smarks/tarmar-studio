"""Heal and Shield go on the caster or a friend beside them (#372).

Spencer's rulings of 2026-12-15 on D3 and D5. The menu names whom each goes
on, where it once named nobody, and a Shield a friend keeps up is recorded on
the figure it protects (tarmar-engine, ``CombatantState.friend_spells``).
"""

from django.db import transaction
from django.test import SimpleTestCase
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import FriendSpell

from battle import profiles, turn_menu, viewmodel
from battle.access import Actor
from battle.engine.state import BattleState
from battle.log_lines import decision_play_line
from battle.magic_rules import loaded_spell
from battle.models import Battle
from battle.persistence import TARMAR_PROFILE
from battle.profiles import PAUSED_BOARD_KEY
from battle.services import advance_turn, caster_magic, record_player_action
from battle.tests.test_cast_flow import assert_stage_agrees_with_menu
from battle.tests.test_combatant_detail import group_named, rows_of
from battle.tests.test_lobby import started_battle_with_player
from battle.tests.test_viewmodel import tarmar_combatant
from battle.views import pending_payload
from battle.wording import words
from common.rolling import Roller
from common.test_helpers import BaseTestCase

from .cast_rows import cast_rows
from .magic_fixtures import seated_rules
from .rulings_words import with_fixed_words
from .test_log_lines import with_option_words

#: What makes a seated fighter a caster of both spells.
HEALER = {
    "spells": ["heal", "shield", "fire_missile"],
    "spell_skill_levels": {"heal": 2, "shield": 2, "fire_missile": 2},
    "mana": 6,
    "max_mana": 6,
}
#: The engine's letter for a cast by a figure nobody engages.
CAST = "h"


class ChoiceStoredBeforeTheMenuNamedTheCasterTest(BaseTestCase):
    """A Heal or a Shield chosen before the update, and replayed after it."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())
        self.dm = self.create_dm()
        self.player = self.create_player()

    def replayed(self, offered: str, **choice) -> tuple[Battle, int, list]:
        """A seated caster's stored choice of a spell offered, ``choice`` changed
        in it, played."""
        battle, seat = started_battle_with_player(self)
        for entry in battle.state_json["combatants"]:
            if entry["combatant_id"] == seat.pk:
                entry.update(HEALER)
        battle.save(update_fields=["state_json"])
        battle, _events = advance_turn(battle.pk)
        option = next(
            option
            for option in battle.pending_input_json["candidates"]
            if option["spell_key"] == offered
        )
        self.assertEqual(option["target_id"], seat.pk)
        battle.turn_inputs_json = {
            str(seat.pk): {
                "letter": option["letter"],
                "target_id": None,
                "spell_key": offered,
                **choice,
            }
        }
        battle.save(update_fields=["turn_inputs_json"])
        battle, events = advance_turn(battle.pk)
        return battle, seat.pk, events

    def test_it_is_the_casters_own_and_plays(self):
        for spell_key in ("heal", "shield"):
            with self.subTest(spell_key=spell_key):
                battle, caster_id, events = self.replayed(spell_key)
                self.assertEqual(battle.turn_number, 1)
                [chosen] = [
                    event.payload["chosen"]
                    for event in events
                    if event.event_type == "decision"
                    and event.payload["chosen"]["spell_key"] == spell_key
                ]
                self.assertEqual(chosen["target_id"], caster_id)

    def test_a_choice_naming_someone_not_offered_is_asked_again(self):
        battle, _caster_id, _events = self.replayed("heal", target_id=0)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, {})

    def test_an_aimed_spell_stored_with_no_target_is_asked_again(self):
        """Only a spell that may go on the caster means the caster."""
        battle, _caster_id, _events = self.replayed("heal", spell_key="fire_missile")
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)


class MenuStoredBeforeItNamedTheCasterTest(BaseTestCase):
    """A battle parked on a caster's menu across the update.

    The menu stays as the release before built it, its Heal naming nobody,
    while the stage beside it names everyone it lists."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())
        self.dm = self.create_dm()
        self.player = self.create_player()
        battle, self.seat = started_battle_with_player(self)
        for entry in battle.state_json["combatants"]:
            if entry["combatant_id"] == self.seat.pk:
                entry.update(HEALER)
        battle.save(update_fields=["state_json"])
        self.battle, _events = advance_turn(battle.pk)
        for option in self.battle.pending_input_json["candidates"]:
            if option["spell_key"] == "heal":
                option.update(target_id=None, target_name="")
        self.battle.save(update_fields=["pending_input_json"])

    def test_the_page_pairs_the_stages_row_with_the_menus_heal(self):
        pending = pending_payload(self.battle, Actor.for_user_or_guest(self.player, ""))
        assert pending is not None
        [row] = [row for row in cast_rows(pending["magic"]) if row["key"] == "heal"]
        offered = {
            option["target_id"]
            for option in pending["candidates"]
            if option["spell_key"] == "heal"
        }
        self.assertEqual(offered, {row["target_id"]})

    def test_a_friend_the_stored_menu_cannot_serve_has_no_row(self):
        """The friend is beside the caster, and the old menu's Heal is the
        caster's alone; a Shield the caster has up says so as it did."""
        board = self.battle.state_json["combatants"]
        caster = next(one for one in board if one["combatant_id"] == self.seat.pk)
        friend = next(one for one in board if one["combatant_id"] != self.seat.pk)
        caster.update(team="Red", q=0, r=0, active_spells=["shield"])
        friend.update(team="Red", q=1, r=0)
        self.battle.save(update_fields=["state_json"])
        self.battle.pending_input_json.pop(PAUSED_BOARD_KEY, None)
        self.battle.save(update_fields=["pending_input_json"])
        pending = pending_payload(self.battle, Actor.for_user_or_guest(self.player, ""))
        assert pending is not None
        rows = [
            (row["key"], row["target_id"])
            for row in cast_rows(pending["magic"])
            if row["key"] in ("heal", "shield")
        ]
        self.assertEqual(rows, [("heal", self.seat.pk), ("shield", self.seat.pk)])
        # With a menu built now, the friend has both.
        state = profiles.shown_state(self.battle)
        everyone = caster_magic(state, self.seat.pk)
        assert everyone is not None
        self.assertIn(
            ("heal", friend["combatant_id"]),
            [(row["key"], row["target_id"]) for row in cast_rows(everyone)],
        )

    def test_it_may_be_chosen_from_the_page_before_or_after_the_update(self):
        for target_id in (None, self.seat.pk):
            with self.subTest(target_id=target_id), transaction.atomic():
                battle, _events = record_player_action(
                    self.battle.pk,
                    self.player,
                    combatant_id=self.seat.pk,
                    turn=1,
                    letter=CAST,
                    spell_key="heal",
                    target_id=target_id,
                )
                self.assertEqual(battle.turn_number, 1)
                transaction.set_rollback(True)


@with_fixed_words
class WhomASpellMayGoOnTest(SimpleTestCase):
    """The cast stage has a row for each person, and the menu the same."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())

    def board(self, **caster) -> BattleState:
        """A caster with a friend on each side, one friend out of reach and
        an enemy beside."""
        fields = {
            "team": "Red",
            "mana": 6,
            "max_mana": 6,
            "spells": ["heal", "shield"],
            "spell_skill_levels": {"heal": 2, "shield": 2},
        }
        others = (
            (2, "Bram", "Red", (1, 0)),
            (3, "Cara", "Red", (-1, 0)),
            (4, "Dorn", "Red", (3, 0)),
            (5, "Ebba", "Blue", (0, 1)),
        )
        return BattleState(
            arena_radius=5,
            combatants=[
                tarmar_combatant(
                    combatant_id=1, name="Garrick", q=0, r=0, **fields | caster
                ),
                *(
                    tarmar_combatant(combatant_id=pk, name=name, team=team, q=q, r=r)
                    for pk, name, team, (q, r) in others
                ),
            ],
        )

    def rows(self, state: BattleState, spell_key: str) -> list[dict]:
        magic = caster_magic(state, 1)
        assert magic is not None
        return [row for row in cast_rows(magic) if row["key"] == spell_key]

    def test_the_caster_and_each_friend_beside_them_is_named(self):
        for spell_key in ("heal", "shield"):
            with self.subTest(spell_key=spell_key):
                self.assertEqual(
                    [
                        (row["target_id"], row["target_name"], row["castable"])
                        for row in self.rows(self.board(), spell_key)
                    ],
                    [
                        (1, "tarmar_menu.yourself", True),
                        (2, "Bram", True),
                        (3, "Cara", True),
                    ],
                )

    def test_the_rows_are_the_menus_whoever_is_already_shielded(self):
        boards = {"nobody shielded": self.board(), "no mana": self.board(mana=0)}
        boards["the caster"] = self.board(active_spells=["shield"])
        boards["a friend"] = self.board()
        boards["a friend"].by_id(2).friend_spells = [FriendSpell("shield", 1)]
        boards["a friend, by another"] = self.board()
        boards["a friend, by another"].by_id(2).friend_spells = [
            FriendSpell("shield", 3)
        ]
        for label, state in boards.items():
            with self.subTest(label):
                assert_stage_agrees_with_menu(self, state)

    def test_one_the_caster_shields_already_is_withheld_and_says_why(self):
        state = self.board()
        state.by_id(2).friend_spells = [FriendSpell("shield", 1)]
        self.assertEqual(
            [(row["target_id"], row["reason"]) for row in self.rows(state, "shield")],
            [(1, ""), (2, "cast_stage.renews"), (3, "")],
        )

    def test_the_menus_lines_say_on_whom(self):
        state = self.board()
        menu = turn_menu.player_menu(TARMAR_PROFILE, state, state.by_id(1))
        self.assertEqual(
            [
                option.plain
                for option in menu
                if option.spell_key == "heal" and not option.push_mana
            ],
            [
                f"tarmar_menu.cast_on {whom} Heal"
                for whom in ("tarmar_menu.yourself", "Bram", "Cara")
            ],
        )

    @with_option_words
    def test_the_log_says_on_whom_each_went(self):
        state = self.board()
        menu = turn_menu.player_menu(TARMAR_PROFILE, state, state.by_id(1))
        names = {figure.combatant_id: figure.name for figure in state.combatants}
        caster = names[1]
        for key, spell in (("heal", "Heal"), ("shield", "Shield")):
            with self.subTest(key):
                self.assertEqual(
                    [
                        decision_play_line(caster, option.to_payload(), names)
                        for option in menu
                        if option.spell_key == key and not option.push_mana
                    ],
                    [
                        f"battle_log.cast_on_themselves {caster} {spell}",
                        f"battle_log.cast_on {caster} {spell} Bram",
                        f"battle_log.cast_on {caster} {spell} Cara",
                    ],
                )


@with_fixed_words
class SpellKeptUpByAFriendTest(BaseTestCase):
    """A figure's panel names a friend's Shield on it, and who keeps it up. The
    friend's own panel says whom it is on and what it costs, as they pay."""

    def board(self, **protected) -> BattleState:
        """A fighter, ``protected``, beside Bram, who knows Shield."""
        return BattleState(
            arena_radius=4,
            combatants=[
                tarmar_combatant(combatant_id=1, **protected),
                tarmar_combatant(
                    combatant_id=2,
                    name="Bram",
                    q=1,
                    mana=4,
                    max_mana=6,
                    spells=["shield"],
                ),
            ],
        )

    def detail_of(self, **protected) -> dict:
        return self.details(self.board(**protected))

    def details(self, state: BattleState) -> dict:
        """Every figure's panel, by its id."""
        ids = frozenset(figure.combatant_id for figure in state.combatants)
        view = viewmodel.tarmar_view(state, next_sequence=1, detail_ids=ids)
        return {
            combatant["combatant_id"]: combatant["detail"]
            for combatant in view["combatants"]
        }

    def kept(self, spell: str, caster: str) -> str:
        return words().common.spell_kept_by.format(spell=spell, caster=caster)

    def mana_each_turn(self, spell: str) -> int:
        return loaded_spell(spell).level

    def kept_on(self, spell: str, figure: str) -> str:
        return words().card.spell_kept_on.format(
            spell=spell, figure=figure, mana=self.mana_each_turn(spell)
        )

    def test_a_fighter_with_no_magic_shows_the_shield_and_no_mana(self):
        details = self.detail_of(friend_spells=[FriendSpell("shield", 2)])
        self.assertEqual(
            rows_of(details[1], "Magic"), {"In effect": self.kept("shield", "Bram")}
        )

    def test_the_one_who_keeps_it_up_sees_whom_it_is_on_and_its_cost(self):
        """Listed apart from what is in effect on the caster: it protects the
        fighter, and the caster pays for it."""
        details = self.detail_of(name="Alda", friend_spells=[FriendSpell("shield", 2)])
        rows = rows_of(details[2], "Magic")
        self.assertNotIn("In effect", rows)
        self.assertEqual(
            rows[words().card.kept_on_others_label], self.kept_on("shield", "Alda")
        )
        self.assertNotIn(
            words().card.kept_on_others_label, rows_of(details[1], "Magic")
        )

    def test_the_cost_shown_is_what_the_engine_takes(self):
        """The panel's number against a turn's renewals, played."""
        state = self.board(name="Alda", friend_spells=[FriendSpell("shield", 2)])
        for figure in state.combatants:
            figure.team = "red"
        caster = state.by_id(2)
        before = caster.mana
        shown = rows_of(self.details(state)[2], "Magic")
        TurnRunner(state, Roller(seed=1), lambda _event: None).phase_renew_spells()
        self.assertGreater(before, caster.mana)
        self.assertEqual(
            shown[words().card.kept_on_others_label],
            words().card.spell_kept_on.format(
                spell="shield", figure="Alda", mana=before - caster.mana
            ),
        )

    def test_a_shield_on_the_caster_itself_is_not_on_another(self):
        details = self.detail_of(
            mana=3, max_mana=5, spells=["shield"], active_spells=["shield"]
        )
        rows = rows_of(details[1], "Magic")
        self.assertEqual(rows["In effect"], "shield")
        self.assertNotIn(words().card.kept_on_others_label, rows)

    def test_every_figure_it_is_kept_on_is_named(self):
        state = self.board(name="Alda", friend_spells=[FriendSpell("shield", 2)])
        state.combatants.append(
            tarmar_combatant(
                combatant_id=3, name="Cole", friend_spells=[FriendSpell("shield", 2)]
            )
        )
        rows = rows_of(self.details(state)[2], "Magic")
        self.assertEqual(
            rows[words().card.kept_on_others_label],
            f"{self.kept_on('shield', 'Alda')}; {self.kept_on('shield', 'Cole')}",
        )

    def test_it_is_listed_after_the_figures_own_spells(self):
        details = self.detail_of(
            mana=3,
            max_mana=5,
            spells=["blur"],
            active_spells=["blur"],
            friend_spells=[FriendSpell("shield", 2)],
        )
        rows = rows_of(details[1], "Magic")
        self.assertEqual(rows["In effect"], f"blur, {self.kept('shield', 'Bram')}")
        self.assertEqual(rows[words().cast_stage.mana_pool], "3 / 5")

    def test_a_friend_taken_off_the_board_is_not_named(self):
        details = self.detail_of(friend_spells=[FriendSpell("shield", 9)])
        self.assertEqual(
            rows_of(details[1], "Magic"),
            {"In effect": self.kept("shield", words().common.unknown_figure)},
        )

    def test_a_figure_with_no_spell_on_it_has_no_magic(self):
        self.assertIsNone(group_named(self.detail_of()[1], "Magic"))
