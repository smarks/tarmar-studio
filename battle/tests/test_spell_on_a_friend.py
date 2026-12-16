"""Heal and Shield go on the caster or a friend beside them (#372).

Spencer's rulings of 2026-12-15 on D3 and D5. The menu names whom each goes
on, where it once named nobody, and a Shield a friend keeps up is recorded on
the figure it protects (tarmar-engine, ``CombatantState.friend_spells``).
"""

from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import FriendSpell

from battle import viewmodel
from battle.engine.state import BattleState
from battle.magic_rules import loaded_spell
from battle.models import Battle
from battle.services import advance_turn
from battle.tests.test_combatant_detail import group_named, rows_of
from battle.tests.test_lobby import started_battle_with_player
from battle.tests.test_viewmodel import tarmar_combatant
from battle.wording import words
from common.rolling import Roller
from common.test_helpers import BaseTestCase

from .magic_fixtures import seated_rules
from .rulings_words import with_fixed_words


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
                entry.update(
                    spells=["heal", "shield", "fire_missile"],
                    spell_skill_levels={"heal": 2, "shield": 2, "fire_missile": 2},
                    mana=6,
                    max_mana=6,
                    fatigue=entry["max_fatigue"] - 2,
                )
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
        self.assertEqual(rows["Mana"], "3 / 5")

    def test_a_friend_taken_off_the_board_is_not_named(self):
        details = self.detail_of(friend_spells=[FriendSpell("shield", 9)])
        self.assertEqual(
            rows_of(details[1], "Magic"),
            {"In effect": self.kept("shield", words().common.unknown_figure)},
        )

    def test_a_figure_with_no_spell_on_it_has_no_magic(self):
        self.assertIsNone(group_named(self.detail_of()[1], "Magic"))
