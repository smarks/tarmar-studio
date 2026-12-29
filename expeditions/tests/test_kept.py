"""Undo of a figure removed and of an encounter cleared (tarmar-studio #592):
what each took off the dashboard comes back whole, and what the rest of the
log says of it goes on being true of it."""

import json
from collections.abc import Iterable
from typing import Any
from unittest import mock

import pytest
from django.core import serializers
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.models import Model
from django.test import TransactionTestCase
from django.utils import timezone

from characters import services as character_services
from characters.models import Character
from common.test_helpers import create_character
from expeditions import combat, encounters, kept, services, undo
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_BEASTS_ADDED,
    Encounter,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.payload_keys import KEPT
from expeditions.seating import DEFENDING, figure_ref, member_ref
from expeditions.services import PAYLOAD_CLOSED, PAYLOAD_REOPENED
from expeditions.undo import PAYLOAD_UNDONE
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import (
    begin_next_turn,
    keeping_nothing,
    pair,
    set_stance,
    stopped_by_the_dead,
)
from .test_close_and_undo import A_BLOW, FightTestCase

#: What nobody but the character's own sheet may show.
A_SECRET = "the mill at Oster"
#: What only the combat table holds of a figure, and no page shows once it
#: is gone.
AT_THEIR_FEET = "a blade nobody else carries"


def as_they_stand(rows: Iterable[Model]) -> str:
    """Rows as the database holds them now, every column."""
    fresh = [type(row)._base_manager.get(pk=row.pk) for row in rows]
    plain = serializers.serialize("python", fresh)
    return json.dumps(plain, default=str, sort_keys=True)


class KeptTestCase(FightTestCase):
    def remove(self, figure: ExpeditionFigure) -> ExpeditionEvent:
        return encounters.remove_figure(self.expedition.pk, self.game_master, figure.pk)

    def clear(self, encounter_id: int) -> ExpeditionEvent:
        return encounters.clear_encounter(
            self.expedition.pk, self.game_master, encounter_id
        )

    def standing(self) -> list[int]:
        return list(
            services.standing_figures(self.expedition).values_list("pk", flat=True)
        )

    def assert_undoes(self, line: ExpeditionEvent) -> ExpeditionEvent:
        """The next press takes back ``line`` and no other."""
        undone = self.undo()
        self.assertEqual(undone.payload[PAYLOAD_UNDONE], line.sequence)
        return undone

    def a_guard_struck(self) -> tuple[ExpeditionFigure, ExpeditionEvent]:
        """A guard the wolf has struck, their fight open; and the blow."""
        guard = self.a_person("guard")
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        return guard, self.act(A_BLOW, at_guard)


class AFigureRemovedTest(KeptTestCase):
    def test_five_removed_one_by_one_come_back_one_by_one(self):
        """The report: Undo offered to take back the whole encounter."""
        five = self.stand(5)
        added = self.expedition.events.last()
        before = as_they_stand(five)
        removed = [self.remove(figure) for figure in five]
        self.assertEqual(self.standing(), [self.wolf.pk])
        for line, figure in zip(reversed(removed), reversed(five), strict=True):
            offered = undo.offer(self.expedition)
            self.assertEqual(
                (offered.event, offered.line, offered.question),
                (line, heading_of(line), ""),
            )
            self.assert_undoes(line)
            self.assertIn(figure.pk, self.standing())
        self.assertEqual(as_they_stand(five), before)
        # Only now the line that stood them.
        offered = undo.offer(self.expedition)
        self.assertEqual((offered.event, added.kind), (added, KIND_BEASTS_ADDED))

    def test_its_place_at_the_table_comes_back_whole(self):
        """Its stance, what lies at its feet, and the attacks from it and
        against it, one with dice the release before held."""
        (mate,) = self.stand()
        ref = figure_ref(mate.pk)
        set_stance(self.expedition.pk, self.game_master, ref, DEFENDING, True)
        against = pair(self.expedition.pk, self.wolf_ref, ref)
        by_it = pair(self.expedition.pk, ref, self.kael_ref)
        by_it.stated = [7]
        by_it.held_letter = "j"
        by_it.held_faces = [[7]]
        by_it.save()
        seat = Seat.objects.get(figure=mate)
        seat.ground_weapons = [{"name": AT_THEIR_FEET}]
        seat.save()
        rows = (mate, seat, against, by_it)
        before = as_they_stand(rows)

        line = self.remove(mate)
        self.assertFalse(Seat.objects.filter(pk=seat.pk).exists())
        self.assertEqual(list(Pairing.objects.all()), [self.wolf_at_kael])

        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(rows), before)
        self.assertEqual(Pairing.objects.count(), 3)

    def test_the_blow_before_it_is_handed_back_to_it(self):
        (mate,) = self.stand()
        ref = figure_ref(mate.pk)
        blow = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, ref))
        mate.refresh_from_db()
        self.assertGreater(mate.fatigue_damage + mate.body_damage, 0)
        self.assert_undoes(self.remove(mate))
        self.assert_undoes(blow)
        mate.refresh_from_db()
        self.assertEqual((mate.fatigue_damage, mate.body_damage), (0, 0))

    def test_an_attack_on_one_who_has_left_since_does_not_come_back(self):
        (mate,) = self.stand()
        by_it = pair(self.expedition.pk, figure_ref(mate.pk), self.kael_ref)
        line = self.remove(mate)
        PartyMembership.objects.filter(character=self.kael).delete()
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True)
        stance = self.expedition.events.last()
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assert_undoes(stance)
        self.assertEqual(
            self.assert_undoes(line).lines, [words().log.undo_attacks_not_put_back]
        )
        self.assertTrue(Seat.objects.filter(figure=mate).exists())
        self.assertFalse(Pairing.objects.filter(pk=by_it.pk).exists())

    def test_a_response_chosen_against_it_is_asked_for_again(self):
        """It was let go as the figure left, as for anyone who leaves (#546);
        the rest of the workbench's choices stand."""
        (mate,) = self.stand()
        ref = figure_ref(mate.pk)
        pair(self.expedition.pk, self.wolf_ref, ref)
        draft, _made = Workbench.objects.update_or_create(
            expedition=self.expedition,
            game_master=self.game_master,
            defaults={
                "actor": self.wolf_ref,
                "target": ref,
                "response": DEFENDING,
            },
        )
        self.assert_undoes(self.remove(mate))
        draft.refresh_from_db()
        self.assertEqual(
            (draft.actor, draft.target, draft.response), (self.wolf_ref, ref, "")
        )

    def test_one_whose_beast_has_left_the_bestiary_since_comes_back_without_it(self):
        """As the bestiary's own delete leaves a figure that stands."""
        (mate,) = self.stand()
        line = self.remove(mate)
        assert mate.beast is not None
        mate.beast.delete()
        self.assert_undoes(line)
        back = ExpeditionFigure.objects.get(pk=mate.pk)
        self.assertEqual((back.beast_id, back.stats), (None, mate.stats))

    def test_the_turn_s_initiative_holds_it_as_before(self):
        """Its place in the order is by the key it comes back under, so it
        owes no second roll and nobody's undo is stopped by its leaving."""
        (mate,) = self.stand()
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.expedition.refresh_from_db()
        rolled = self.roll_initiative_as_shown()
        assert rolled is not None
        self.expedition.refresh_from_db()
        order = self.expedition.initiative
        self.assertIn(figure_ref(mate.pk), json.dumps(order))
        self.assert_undoes(self.remove(mate))
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.initiative, order)
        self.assertEqual(self.initiative_shown(), {})
        self.assert_undoes(rolled)

    def test_with_its_encounter_off_the_dashboard_it_stays_gone(self):
        (mate,) = self.stand()
        line = self.remove(mate)
        Encounter.objects.filter(pk=mate.encounter_id).update(cleared_at=timezone.now())
        self.assert_undo_stops(line, words().refusals.undo_gone)
        self.assertFalse(ExpeditionFigure.objects.filter(pk=mate.pk).exists())

    def test_after_a_turn_or_the_end_of_combat_since_its_place_comes_back(self):
        """What was begun or ended since goes back first, so the table is in
        the turn the figure was removed in."""

        def end_combat() -> ExpeditionEvent | None:
            return combat.end_combat(self.expedition.pk, self.game_master)

        def next_turn() -> ExpeditionEvent:
            self.expedition.refresh_from_db()
            return begin_next_turn(
                self.expedition.pk, self.game_master, self.expedition.turn
            )

        for since in (next_turn, end_combat):
            with self.subTest(since=since.__name__):
                (mate,) = self.stand()
                pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
                table = as_they_stand([*Seat.objects.all(), *Pairing.objects.all()])
                line = self.remove(mate)
                newest = since()
                assert newest is not None
                self.assert_undoes(newest)
                self.assertEqual(self.assert_undoes(line).lines, [])
                self.assertIn(mate.pk, self.standing())
                self.assertEqual(
                    as_they_stand([*Seat.objects.all(), *Pairing.objects.all()]), table
                )

    def test_undo_stops_at_a_line_that_kept_nothing(self):
        """One written before lines kept what they took."""
        (mate,) = self.stand()
        self.assert_undo_stops(
            keeping_nothing(self.remove(mate)), words().refusals.undo_not_held
        )


class APersonRemovedTest(KeptTestCase):
    def test_their_character_and_their_fight_come_back(self):
        guard, blow = self.a_guard_struck()
        character = guard.character
        assert character is not None
        seat = Seat.objects.get(figure=guard)
        rows = (guard, seat)
        before = as_they_stand(rows)
        hurt = self.damage(character)
        self.assertGreater(sum(hurt), 0)

        line = self.remove(guard)
        self.assertTrue(Character.objects.get(pk=character.pk).is_deleted)
        self.assertEqual(len(self.fight_lines(character)), 1)

        self.assert_undoes(line)
        character.refresh_from_db()
        self.assertFalse(character.is_deleted)
        self.assertIsNone(character.deleted_at)
        self.assertEqual(self.damage(character), hurt)
        self.assertEqual(as_they_stand(rows), before)
        line.refresh_from_db()
        self.assertEqual(line.payload[PAYLOAD_REOPENED], [character.pk])
        # The history keeps the close, and says it was taken back.
        closed, opened = self.fight_lines(character)
        self.assertIn(
            words().log.fight_open_again.format(expedition=self.expedition.name),
            opened["new"],
        )
        self.assertEqual(opened["by"], self.game_master.username)

        # The fight closes again from the pools it first found.
        self.remove(guard)
        self.assertEqual(self.fight_lines(character)[-1]["old"], closed["old"])
        self.undo()

        # And the blow, which the close had sealed, is handed back.
        self.assert_undoes(blow)
        self.assertEqual(self.damage(character), (0, 0))

    def test_a_close_that_wrote_no_line_has_none_to_take_back(self):
        """Healed to what the fight found, the record took no line."""
        guard, _blow = self.a_guard_struck()
        character = guard.character
        assert character is not None
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=0, body_damage=0
        )
        before = self.history(character)
        line = self.remove(guard)
        self.assertEqual(line.payload[PAYLOAD_CLOSED], [character.pk])
        self.undo()
        self.assertEqual(self.history(character), before)
        self.assertIsNotNone(Seat.objects.get(figure=guard).started_pools)

    def test_a_character_somebody_else_deleted_since_stays_deleted(self):
        guard, blow = self.a_guard_struck()
        character = guard.character
        assert character is not None
        line = self.remove(guard)
        # Brought back on its own sheet, and deleted there by hand.
        character.refresh_from_db()
        character_services.restore_deleted(character)
        character_services.soft_delete(character)
        by_hand = character.deleted_at
        history = self.history(character)

        self.assert_undoes(line)
        character.refresh_from_db()
        self.assertEqual((character.is_deleted, character.deleted_at), (True, by_hand))
        self.assertIn(guard.pk, self.standing())
        # Their fight stays closed, and Undo stops at the blow before it.
        self.assertEqual(self.history(character), history)
        self.assertIsNone(Seat.objects.get(figure=guard).started_pools)
        self.assert_undo_stops(blow, words().refusals.undo_changed_since)

    def test_one_who_died_on_their_sheet_since_has_their_fight_stay_closed(self):
        guard, blow = self.a_guard_struck()
        character = guard.character
        assert character is not None
        line = self.remove(guard)
        Character.objects.filter(pk=character.pk).update(is_alive=False)
        self.assert_undoes(line)
        self.assertFalse(Character.objects.get(pk=character.pk).is_deleted)
        self.assertIsNone(Seat.objects.get(figure=guard).started_pools)
        self.assert_undo_stops(blow, stopped_by_the_dead(guard.display_name))

    def test_every_record_it_writes_to_is_locked_together_first(self):
        """One removed is no longer the expedition's, so the line names them."""
        guard, _blow = self.a_guard_struck()
        self.remove(guard)
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.undo()
        self.assertIn(guard.character_id, locked.call_args_list[0].args[0])


class AnEncounterClearedTest(KeptTestCase):
    def test_it_comes_back_with_its_places_its_people_and_every_fight(self):
        guard, _blow = self.a_guard_struck()
        self.act(A_BLOW)
        character = guard.character
        assert character is not None
        # The last two at the table but Kael: whose fight closes with it.
        keeping_nothing(self.clear(guard.encounter_id))
        self.assertTrue(Character.objects.get(pk=character.pk).is_deleted)
        rows = (self.wolf, *Seat.objects.all(), *Pairing.objects.all())
        before = as_they_stand(rows)
        line = self.clear(self.wolf.encounter_id)
        self.assertEqual(line.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertFalse(Pairing.objects.exists())

        self.assert_undoes(line)
        self.assertIsNone(Encounter.objects.get(pk=self.wolf.encounter_id).cleared_at)
        self.assertEqual(as_they_stand(rows), before)
        self.assertEqual(len(self.fight_lines()), 2)

    def test_its_people_come_back_with_it(self):
        guard, _blow = self.a_guard_struck()
        rows = (guard, Seat.objects.get(figure=guard))
        before = as_they_stand(rows)
        self.assert_undoes(self.clear(guard.encounter_id))
        self.assertFalse(Character.objects.get(pk=guard.character_id).is_deleted)
        self.assertEqual(as_they_stand(rows), before)

    def test_a_fight_fought_again_since_goes_back_before_it(self):
        """Kael's fight, closed with the clearing, was fought again and ended:
        each goes back in its turn, and his history is whole again."""
        first = self.act(A_BLOW)
        line = self.clear(self.wolf.encounter_id)
        (other,) = self.stand()
        added = self.expedition.events.last()
        again = self.act(
            A_BLOW, pair(self.expedition.pk, figure_ref(other.pk), self.kael_ref)
        )
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        assert ended is not None and added is not None
        for since in (ended, again, added, line, first):
            self.assert_undoes(since)
        self.assertEqual(self.damage(), (0, 0))

    def test_an_encounter_gone_since_is_not_brought_back(self):
        line = self.clear(self.wolf.encounter_id)
        Encounter.objects.filter(pk=self.wolf.encounter_id).delete()
        self.assert_undo_stops(line, words().refusals.undo_gone)

    def test_one_whose_fight_it_closed_and_who_has_left_is_locked_too(self):
        """Nothing but the line still names him: not the party, and no seat."""
        self.act(A_BLOW)
        line = self.clear(self.wolf.encounter_id)
        self.assertEqual(line.payload[PAYLOAD_CLOSED], [self.kael.pk])
        PartyMembership.objects.filter(character=self.kael).delete()
        Seat.objects.filter(member=self.kael).delete()
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.assert_undoes(line)
        self.assertIn(self.kael.pk, locked.call_args_list[0].args[0])


#: The columns of each kind of row a line keeps whole.
COLUMNS_KEPT: dict[type[Model], set[str]] = {
    PartyMembership: {"id", "party", "character", "added_by", "added_at"},
    ExpeditionFigure: {
        "id",
        "expedition",
        "encounter",
        "beast",
        "character",
        "species",
        "display_name",
        "stats",
        "person_tables",
        "fatigue_damage",
        "body_damage",
        "is_dead",
        "last_survival_save_pools",
        "last_survival_save_at",
        "created_at",
    },
    Seat: {
        "id",
        "expedition",
        "member",
        "figure",
        "table_state",
        "ground_weapons",
        "started_pools",
        "created_at",
    },
    Pairing: {
        "id",
        "expedition",
        "attacker",
        "target",
        "arc",
        "range_hexes",
        "modifier",
        "stated",
        "sheet_changed_while_held",
        "stated_against",
        "held_letter",
        "held_response",
        "held_setup",
        "held_faces",
        "held_rolled_again",
        "created_at",
    },
    Workbench: {
        "id",
        "expedition",
        "game_master",
        "first_mover_open",
        "actor",
        "target",
        "letter",
        "response",
        "arc",
        "range_hexes",
        "modifier",
        "updated_at",
    },
}


class WhatALineKeepsTest(KeptTestCase):
    def test_a_migration_brings_the_rows_kept_along(self):
        for model, columns in COLUMNS_KEPT.items():
            with self.subTest(model=model.__name__):
                self.assertEqual(
                    {field.name for field in model._meta.concrete_fields},
                    columns,
                    f"The columns of {model.__name__} have changed. Lines of the log"
                    " keep whole rows of it under the payload key KEPT"
                    " (expeditions/kept.py), and Undo writes them back. A migration"
                    " that renames or removes a column, adds one that needs a value,"
                    " or changes what one holds must bring those kept rows along"
                    " too. Then correct COLUMNS_KEPT.",
                )

    def test_an_encounter_cleared_keeps_its_own_row(self):
        """So no line keeps a copy of it, and all it holds comes back."""
        mine = Encounter.objects.filter(pk=self.wolf.encounter_id)
        mine.update(waiting=True)
        before = mine.values().get()
        line = self.clear(self.wolf.encounter_id)
        self.assertNotIn("waiting", json.dumps(line.payload))
        self.assert_undoes(line)
        self.assertEqual(mine.values().get(), before)

    def test_the_older_release_writes_an_encounter_that_is_not_waiting(self):
        older = (
            MigrationLoader(connection)
            .project_state(("expeditions", "0023_actions_due"))
            .apps.get_model("expeditions", "Encounter")
        )
        self.assertNotIn("waiting", {field.name for field in older._meta.fields})
        written = older.objects.create(
            expedition_id=self.expedition.pk, entry_name="Wolves"
        )
        self.assertFalse(Encounter.objects.get(pk=written.pk).waiting)

    def test_a_column_gone_since_is_left_out_of_the_row_put_back(self):
        guard, _blow = self.a_guard_struck()
        rows = (guard, Seat.objects.get(figure=guard), *Pairing.objects.all())
        before = as_they_stand(rows)
        line = self.remove(guard)
        held = line.payload[KEPT]
        for row in (*held[kept.KEPT_FIGURES], *held[kept.KEPT_TABLE]):
            row[kept.ROW_FIELDS]["a_column_gone_since"] = 1
        line.save(update_fields=["payload"])
        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(rows), before)

    def a_person_with_a_secret(self) -> tuple[ExpeditionFigure, Character]:
        guard, _blow = self.a_guard_struck()
        character = guard.character
        assert character is not None
        Character.objects.filter(pk=character.pk).update(
            dice_log=A_SECRET, provenance_detail=A_SECRET, import_notice=A_SECRET
        )
        Seat.objects.filter(figure=guard).update(
            ground_weapons=[{"name": AT_THEIR_FEET}]
        )
        return guard, character

    def test_it_holds_the_expedition_s_rows_and_nothing_of_a_sheet(self):
        for take in ("remove", "clear"):
            guard, character = self.a_person_with_a_secret()
            with self.subTest(take=take):
                line = (
                    self.remove(guard)
                    if take == "remove"
                    else self.clear(guard.encounter_id)
                )
                payload = line.payload
                self.assertNotIn(A_SECRET, json.dumps(payload))
                rows = payload[KEPT][kept.KEPT_FIGURES] + payload[KEPT][kept.KEPT_TABLE]
                self.assertLessEqual(
                    {row["model"] for row in rows},
                    {model._meta.label_lower for model in COLUMNS_KEPT},
                )
                # A character is named, and said to have been deleted when.
                self.assertEqual(
                    [set(row) for row in payload[KEPT][kept.KEPT_CHARACTERS]],
                    [{services.TAKEN_CHARACTER, services.TAKEN_AT}],
                )
                self.assertEqual(
                    [set(row) for row in payload[KEPT][kept.KEPT_FIGHTS]],
                    [
                        {
                            kept.FIGHT_CHARACTER,
                            kept.FIGHT_SEAT,
                            kept.FIGHT_STARTED,
                            kept.FIGHT_IN_HISTORY,
                        }
                    ],
                )
                self.assertEqual(
                    line.payload[KEPT][kept.KEPT_FIGHTS][0][kept.FIGHT_CHARACTER],
                    character.pk,
                )

    def test_no_page_and_no_answer_shows_what_it_keeps(self):
        guard, _character = self.a_person_with_a_secret()
        self.login_as(self.game_master)
        answers: dict[str, Any] = {
            "remove": self.post_json(self.url("figure_remove", guard.pk), {}),
            "page": self.client.get(self.expedition.get_absolute_url()),
        }
        for name, answer in answers.items():
            with self.subTest(answer=name):
                self.assertEqual(answer.status_code, 200)
                shown = answer.content.decode()
                for hidden in (A_SECRET, AT_THEIR_FEET, kept.FIGHT_IN_HISTORY):
                    self.assertNotIn(hidden, shown)
        self.assertIn(AT_THEIR_FEET, json.dumps(self.expedition.events.last().payload))


@pytest.mark.postgres
class OnPostgresTest(TransactionTestCase):
    """The same against Postgres, each change committed: its foreign keys are
    held to at the commit, and its keys are dealt by sequences that a row
    written under its old key does not move."""

    def setUp(self) -> None:
        self.assertEqual(connection.vendor, "postgresql", "run it on Postgres")
        self.table = KeptTestCase()
        self.addCleanup(self.table.doCleanups)
        self.table.setUp()

    def test_rows_come_back_and_the_next_ones_get_keys_of_their_own(self) -> None:
        table = self.table
        guard, blow = table.a_guard_struck()
        held = pair(table.expedition.pk, figure_ref(guard.pk), table.kael_ref)
        held.stated, held.held_letter, held.held_faces = [7], "j", [[7]]
        held.save()
        rows = (
            guard,
            Seat.objects.get(figure=guard),
            *Pairing.objects.order_by("pk"),
        )
        before = as_they_stand(rows)
        table.assert_undoes(table.remove(guard))
        self.assertEqual(as_they_stand(rows), before)
        table.assert_undoes(table.clear(guard.encounter_id))
        self.assertEqual(as_they_stand(rows), before)

        (newcomer,) = table.stand()
        attack = pair(
            table.expedition.pk, figure_ref(newcomer.pk), member_ref(table.mira.pk)
        )
        self.assertGreater(newcomer.pk, guard.pk)
        self.assertGreater(attack.attacker_id, rows[1].pk)
        self.assertGreater(attack.pk, held.pk)
        table.undo()

        # The whole table, a workbench with it.
        Workbench.objects.create(
            expedition=table.expedition, game_master=table.game_master
        )
        rows = (*rows, *Workbench.objects.all())
        before = as_they_stand(rows)
        ended = combat.end_combat(table.expedition.pk, table.game_master)
        assert ended is not None
        self.assertFalse(Seat.objects.exists() or Workbench.objects.exists())
        table.assert_undoes(ended)
        self.assertEqual(as_they_stand(rows), before)
        table.assert_undoes(blow)

    def test_a_turn_taken_back_puts_the_table_back_over_what_stands(self) -> None:
        """The attacks and workbenches go and come under the same keys, and a
        seat made since goes, in one transaction."""
        table = self.table
        table.act(A_BLOW)
        (mate,) = table.stand()
        Workbench.objects.create(
            expedition=table.expedition, game_master=table.game_master
        )
        rows = (
            *Seat.objects.order_by("pk"),
            *Pairing.objects.order_by("pk"),
            *Workbench.objects.all(),
        )
        before = as_they_stand(rows)
        begun = begin_next_turn(table.expedition.pk, table.game_master, 0)
        Pairing.objects.update(range_hexes=9)
        pair(table.expedition.pk, figure_ref(mate.pk), table.kael_ref)
        table.assert_undoes(begun)
        self.assertEqual(as_they_stand(rows), before)
        self.assertFalse(Seat.objects.filter(figure=mate).exists())

    def test_a_member_comes_back_under_the_key_their_place_had(self) -> None:
        table = self.table
        table.act(A_BLOW)
        party = table.party
        place = party.memberships.get(character=table.kael)
        rows = (place, Seat.objects.get(member=table.kael), *Pairing.objects.all())
        before = as_they_stand(rows)
        table.assert_undoes(
            services.remove_member(
                table.expedition.pk, table.game_master, table.kael.pk
            )
        )
        self.assertEqual(as_they_stand(rows), before)
        tarn = create_character(table.player, name="Tarn")
        added = services.add_member(table.expedition.pk, table.game_master, tarn.pk)
        self.assertGreater(party.memberships.get(character=tarn).pk, place.pk)
        table.assert_undoes(added)

    def test_what_a_row_pointed_to_may_be_gone_since(self) -> None:
        """The beast with its bestiary row, the character with its owner's
        account, an attack with the seat it was set against."""
        table = self.table
        (mate,) = table.stand()
        guard, _blow = table.a_guard_struck()
        by_mate = pair(table.expedition.pk, figure_ref(mate.pk), table.kael_ref)
        lines = [table.remove(mate), table.remove(guard)]
        assert mate.beast is not None and guard.character is not None
        mate.beast.delete()
        Character.objects.get(pk=guard.character_id).delete()
        Seat.objects.filter(member=table.kael).delete()
        said = [table.assert_undoes(line).lines for line in reversed(lines)]
        self.assertEqual(said, [[], [words().log.undo_attacks_not_put_back]])
        for figure in (mate, guard):
            back = ExpeditionFigure.objects.get(pk=figure.pk)
            self.assertEqual(
                (back.beast_id, back.character_id, back.display_name),
                (None, None, figure.display_name),
            )
            self.assertIsNone(Seat.objects.get(figure=figure).started_pools)
        self.assertFalse(Pairing.objects.filter(pk=by_mate.pk).exists())
