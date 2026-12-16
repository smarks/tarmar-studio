"""Heal and Shield go on the caster or a friend beside them (#372).

Spencer's rulings of 2026-12-15 on D3 and D5. The menu names whom each goes
on, where it once named nobody.
"""

from battle.models import Battle
from battle.services import advance_turn
from battle.tests.test_lobby import started_battle_with_player
from common.test_helpers import BaseTestCase

from .magic_fixtures import seated_rules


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
