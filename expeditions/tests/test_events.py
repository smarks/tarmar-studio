"""The expedition's log: its numbering, its words and what it shows (#427)."""

from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from expeditions import events, services
from expeditions.events import (
    LOG_LINES_SHOWN,
    SEQUENCE_ATTEMPTS,
    newest_events,
    record_event,
)
from expeditions.models import (
    EVENT_KINDS,
    KIND_BEASTS_ADDED,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_VARIED,
    KIND_MEMBER_ADDED,
    KIND_POOLS,
    KIND_RENAMED,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    UNDOABLE_KINDS,
    ExpeditionEvent,
)
from expeditions.wording import LogWords, words

from .helpers import ExpeditionTestCase, with_fixed_wording


class SequenceTest(ExpeditionTestCase):
    def test_lines_are_numbered_from_one_in_the_order_written(self):
        record_event(
            self.expedition, KIND_MEMBER_ADDED, actor=self.game_master, name="Kael"
        )
        self.assertEqual(
            list(self.expedition.events.values_list("sequence", flat=True)), [1, 2]
        )

    def test_the_database_refuses_a_number_given_twice(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExpeditionEvent.objects.create(
                expedition=self.expedition,
                sequence=1,
                kind=KIND_STARTED,
                message="again",
            )

    def test_two_writers_that_read_the_same_last_number_both_land(self):
        """Two posts at once: each reads the last line's number before the
        other has written, so both would take the next one. The second
        writer's read is made stale here, exactly as a writer that lost that
        race reads it; the constraint refuses its number and it takes the
        one after."""
        current = events.last_sequence
        stale_reads = [0]

        def read(expedition):
            return stale_reads.pop() if stale_reads else current(expedition)

        with patch.object(events, "last_sequence", side_effect=read):
            landed = record_event(
                self.expedition, KIND_MEMBER_ADDED, actor=self.game_master, name="Kael"
            )

        self.assertEqual(landed.sequence, 2)
        self.assertEqual(
            list(self.expedition.events.values_list("sequence", flat=True)), [1, 2]
        )

    def test_a_writer_that_never_finds_a_free_number_raises(self):
        with (
            patch.object(events, "last_sequence", return_value=0) as reads,
            self.assertRaises(IntegrityError),
        ):
            record_event(
                self.expedition, KIND_MEMBER_ADDED, actor=self.game_master, name="Kael"
            )
        self.assertEqual(reads.call_count, SEQUENCE_ATTEMPTS)
        self.assertEqual(self.expedition.events.count(), 1)

    def test_one_expedition_s_numbers_are_not_another_s(self):
        other = services.create_expedition(self.game_master, "Elsewhere", None)
        self.assertEqual(list(other.events.values_list("sequence", flat=True)), [1])


class WordsAndFlagsTest(ExpeditionTestCase):
    def test_every_kind_has_its_sentence_in_the_log_table(self):
        sentences = set(LogWords.__dataclass_fields__)
        self.assertLessEqual(set(EVENT_KINDS), sentences)

    @with_fixed_wording
    def test_a_line_is_the_kind_s_configured_sentence_filled(self):
        event = record_event(
            self.expedition, KIND_MEMBER_ADDED, actor=self.game_master, name="Kael"
        )
        self.assertEqual(event.message, "log.member_added Kael")
        self.assertEqual(event.created_by, self.game_master)

    def test_only_pools_days_and_generated_figures_may_be_undone_later(self):
        self.assertEqual(
            UNDOABLE_KINDS,
            {
                KIND_POOLS,
                KIND_DAYS,
                KIND_ENCOUNTER_ROLLED,
                KIND_BEASTS_ADDED,
                KIND_FIGURE_POOLS,
                KIND_FIGURE_VARIED,
            },
        )
        # Every sentence's blanks, so one call writes a line of any kind.
        blanks = dict.fromkeys(
            (
                "name",
                "note",
                "before",
                "after",
                "party",
                "terrain",
                "entry",
                "count",
                "species",
                "fatigue",
                "fatigue_maximum",
                "body",
                "body_maximum",
            ),
            "x",
        )
        for kind in EVENT_KINDS:
            with self.subTest(kind=kind):
                event = record_event(
                    self.expedition, kind, actor=self.game_master, **blanks
                )
                self.assertEqual(event.undoable, kind in UNDOABLE_KINDS)
        # Named, so a kind added to the undoable ones by mistake is seen:
        # a roll stands, a death is reversed only by a revive, and a name is
        # put back by typing it.
        self.assertFalse(
            UNDOABLE_KINDS & {KIND_SURVIVAL_SAVE, KIND_DEATH, KIND_REVIVE, KIND_RENAMED}
        )


class KindsTest(ExpeditionTestCase):
    def test_a_kind_the_log_has_no_sentence_for_is_never_written(self):
        with self.assertRaises(ValueError):
            record_event(self.expedition, "rumour", actor=self.game_master)
        self.assertEqual(self.expedition.events.count(), 1)

    def test_the_model_refuses_an_unknown_kind_when_cleaned(self):
        line = ExpeditionEvent(
            expedition=self.expedition, sequence=9, kind="rumour", message="x"
        )
        with self.assertRaises(ValidationError) as refused:
            line.full_clean()
        self.assertIn("kind", refused.exception.message_dict)
        line.kind = KIND_STARTED
        line.full_clean()

    def test_a_new_kind_costs_no_migration(self):
        self.assertFalse(ExpeditionEvent._meta.get_field("kind").choices)


class NamesTest(ExpeditionTestCase):
    def test_an_expedition_and_a_line_say_what_they_are(self):
        self.assertEqual(str(self.expedition), "Into the Hills")
        line = self.expedition.events.get()
        self.assertEqual(
            str(line), f"[{self.expedition.pk}:1] {KIND_STARTED}: {line.message}"
        )


class NewestEventsTest(ExpeditionTestCase):
    def test_the_newest_come_first(self):
        record_event(
            self.expedition, KIND_MEMBER_ADDED, actor=self.game_master, name="Kael"
        )
        page = newest_events(self.expedition)
        self.assertEqual(
            [event.kind for event in page.events], [KIND_MEMBER_ADDED, KIND_STARTED]
        )
        self.assertEqual(page.total, 2)
        self.assertEqual(page.shown_line, "")

    def test_a_long_log_says_how_much_of_it_is_shown(self):
        ExpeditionEvent.objects.bulk_create(
            ExpeditionEvent(
                expedition=self.expedition,
                sequence=number,
                kind=KIND_MEMBER_ADDED,
                message=f"line {number}",
            )
            for number in range(2, LOG_LINES_SHOWN + 5)
        )
        page = newest_events(self.expedition)
        self.assertEqual(len(page.events), LOG_LINES_SHOWN)
        self.assertEqual(page.events[0].sequence, LOG_LINES_SHOWN + 4)
        self.assertEqual(
            page.shown_line,
            words().log.shown.format(shown=LOG_LINES_SHOWN, total=LOG_LINES_SHOWN + 4),
        )
