"""The expedition's log: its numbering, its words and what it shows (#427)."""

from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from common.conflicts import CONFLICT_ATTEMPTS
from expeditions import events, services
from expeditions.events import (
    LOG_LINES_SHOWN,
    newest_events,
    record_event,
)
from expeditions.models import (
    EVENT_KINDS,
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_COMBAT_ENDED,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REFINED,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_LEFT_TABLE,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_PEOPLE_ADDED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_POOLS,
    KIND_READIED,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_REVIVE,
    KIND_SENTENCE_TABLES,
    KIND_STANCE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    KIND_TERRAIN_SET,
    KIND_TURN,
    RETIRED_KINDS,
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
        self.assertEqual(reads.call_count, CONFLICT_ATTEMPTS)
        self.assertEqual(self.expedition.events.count(), 1)

    def test_one_expedition_s_numbers_are_not_another_s(self):
        other = services.create_expedition(self.game_master, "Elsewhere", None)
        self.assertEqual(list(other.events.values_list("sequence", flat=True)), [1])


class WordsAndFlagsTest(ExpeditionTestCase):
    def test_every_kind_has_its_sentence_in_the_log_table_or_its_own(self):
        sentences = set(LogWords.__dataclass_fields__)
        self.assertLessEqual(
            set(EVENT_KINDS) - set(KIND_SENTENCE_TABLES) - RETIRED_KINDS, sentences
        )
        self.assertEqual(RETIRED_KINDS & sentences, set())
        # A kind whose sentence is kept in its own feature's table has it
        # there, under the kind's name, and not in [log] as well.
        for kind, table in KIND_SENTENCE_TABLES.items():
            with self.subTest(kind=kind):
                self.assertIn(kind, EVENT_KINDS)
                self.assertNotIn(kind, sentences)
                self.assertIsInstance(getattr(getattr(words(), table), kind), str)

    @with_fixed_wording
    def test_a_kind_with_its_own_table_is_written_in_that_table_s_sentence(self):
        event = record_event(
            self.expedition,
            KIND_CHARACTER_CREATED,
            actor=self.game_master,
            name="Kael",
            archetype="archer",
        )
        self.assertEqual(
            event.message, "create_character.character_created archer Kael"
        )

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
                # The terrain set on the days panel, holding the one before
                # (issue #427).
                KIND_TERRAIN_SET,
                KIND_ENCOUNTER_ROLLED,
                KIND_BEASTS_ADDED,
                KIND_FIGURE_POOLS,
                KIND_FIGURE_VARIED,
                # Slice 4b: people generated by hand, as beasts are; a stat
                # block refined and a person's table roll, each holding what
                # was there before.
                KIND_PEOPLE_ADDED,
                KIND_FIGURE_REFINED,
                KIND_PERSON_TABLES_ROLLED,
                # Slice 7: an action resolved at the combat table, which
                # holds what it took and what the table knew before.
                KIND_ACTION,
                # A Defend or Dodge taken by hand, which took the fighter's
                # action and holds what they were doing before (issue #583).
                KIND_STANCE,
                # Slice 9: a survival save that was made, which holds what
                # it left on the record and what was there before.
                KIND_SURVIVAL_SAVE,
                # Slice 8b: a character made at random for the party, which
                # names the character to take out and retire.
                KIND_CHARACTER_CREATED,
                # Slice 10: a fighter made ready to shoot again by the Game
                # Master's word, which holds what the table knew before.
                KIND_READIED,
                # The combat workbench: initiative rolled for a turn, which
                # holds the turn's initiative before and after.
                KIND_INITIATIVE_ROLLED,
                # A total of initiative set by hand, which holds the same.
                KIND_INITIATIVE_SET,
                # Slice 4 of the workbench: the damage of a blow set by
                # hand, which holds what each figure's seat and record held
                # before and after, as an action does.
                KIND_DAMAGE_SET,
                # What was taken off the dashboard, which each keeps whole
                # (issue #592).
                KIND_FIGURE_REMOVED,
                KIND_ENCOUNTER_CLEARED,
                # A place in the party, the party itself, and names, which
                # each line names (issue #592).
                KIND_MEMBER_ADDED,
                KIND_MEMBER_REMOVED,
                KIND_PARTY_CHOSEN,
                KIND_RENAMED,
                KIND_FIGURE_RENAMED,
                # Combat ended, and the fight closed of one who had left: each
                # keeps the places at the table it took away.
                KIND_COMBAT_ENDED,
                KIND_FIGHT_CLOSED,
                # And the place of one with no fight open.
                KIND_LEFT_TABLE,
                # A turn begun, which keeps the table as the turn before left
                # it (issue #592).
                KIND_TURN,
                # A death: Undo stops at one, and Revive takes its line back.
                KIND_DEATH,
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
                "page",
                "stance",
                "turn",
                "attacker",
                "option",
                "against",
                "where",
                "stated",
                "reason",
                "line",
                "fatigue",
                "body",
                "fatigue",
                "fatigue_maximum",
                "body",
                "body_maximum",
                "archetype",
                "order",
                "joined",
                "total",
                "target",
                "totals",
                "rules_fatigue",
                "rules_body",
                "replaces",
            ),
            "x",
        )
        for kind in set(EVENT_KINDS) - RETIRED_KINDS:
            with self.subTest(kind=kind):
                event = record_event(
                    self.expedition, kind, actor=self.game_master, **blanks
                )
                self.assertEqual(event.undoable, kind in UNDOABLE_KINDS)
                # Any line may be written as one that cannot be undone this
                # once (a death, for an older release after a rollback), and
                # nothing can be made undoable that is not.
                final = record_event(
                    self.expedition, kind, actor=self.game_master, final=True, **blanks
                )
                self.assertFalse(final.undoable)
        # Named, so a kind added to the undoable ones by mistake is seen.
        self.assertIn(KIND_SURVIVAL_SAVE, UNDOABLE_KINDS)
        self.assertFalse(
            UNDOABLE_KINDS
            & {
                KIND_REVIVE,
                # Reopen is the way back from the end.
                KIND_ENDED,
                KIND_REOPENED,
            }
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
