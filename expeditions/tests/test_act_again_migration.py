"""Migration 0018 stops Undo offering lines of the leave to act again,
removed with #519.

Such a line was written undoable, and Undo has no handler for its kind any
more: offered, it would fail. Forwards, the migration marks each one not
undoable and leaves every other line as it was; the log still shows it, and
Undo offers the line before it. Backwards it changes nothing.

A line of the removed kind can still be written marked undoable after the
migration, by the release still serving during a deploy or by one rolled
back to. To Undo a line of a kind no longer in the code is no entry.
"""

from importlib import import_module

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.template.loader import render_to_string
from django.test import TransactionTestCase

from expeditions import days as day_count
from expeditions import undo
from expeditions.models import EVENT_SEQUENCE, KIND_DAYS, Expedition

from .helpers import ExpeditionTestCase

#: The migrations either side of the change.
BEFORE = "0017_held_dice_on_the_workbench"
NOT_UNDOABLE = "0018_old_act_again_lines_are_not_undoable"

#: A line of the removed kind, as the log showed it.
OLD_LINE = "The wolf may act again this turn."

#: The removed kind, as the migration alone names it.
REMOVED_KIND: str = import_module(f"expeditions.migrations.{NOT_UNDOABLE}").REMOVED_KIND


class ActAgainLinesMigrationTest(TransactionTestCase):
    """Migration 0018 run forwards and back on a line of the removed kind
    written after an ordinary one."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        """Run the expeditions app to ``target`` and return its project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("expeditions", target)])
        executor.loader.build_graph()
        return state

    def migrate_to_newest(self) -> None:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        self.migrate_to(executor.loader.graph.leaf_nodes("expeditions")[0][1])

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        self.migrate_to_newest()
        super().tearDown()

    def undoable(self, state: ProjectState) -> dict[str, bool]:
        event = state.apps.get_model("expeditions", "ExpeditionEvent")
        return dict(event.objects.values_list("kind", "undoable"))

    def test_a_line_of_the_removed_kind_is_passed_over_by_undo(self) -> None:
        before = self.migrate_to(BEFORE)
        expedition_then = before.apps.get_model("expeditions", "Expedition")
        event_then = before.apps.get_model("expeditions", "ExpeditionEvent")
        expedition = expedition_then.objects.create(name="an old table", terrain="")
        event_then.objects.create(
            expedition=expedition,
            sequence=1,
            kind=KIND_DAYS,
            message="One day passed.",
            payload={"before": 0, "after": 0},
            undoable=True,
        )
        event_then.objects.create(
            expedition=expedition,
            sequence=2,
            kind=REMOVED_KIND,
            message=OLD_LINE,
            undoable=True,
        )

        after = self.migrate_to(NOT_UNDOABLE)
        self.assertEqual(self.undoable(after), {KIND_DAYS: True, REMOVED_KIND: False})

        backwards = self.migrate_to(BEFORE)
        self.assertEqual(
            self.undoable(backwards), {KIND_DAYS: True, REMOVED_KIND: False}
        )

        self.migrate_to_newest()
        table = Expedition.objects.get(name="an old table")
        offered, why_not = undo.next_undo(table)
        assert offered is not None
        self.assertEqual((offered.sequence, why_not), (1, ""))
        # The log still shows the line, from what it stored, unmarked.
        old = table.events.get(sequence=2)
        drawn = render_to_string(
            "expeditions/_log.html",
            {"expedition": table, "log": {"events": [old]}, "can_change": False},
        )
        self.assertIn(OLD_LINE, drawn)
        self.assertIn(f'data-event-kind="{REMOVED_KIND}"', drawn)


class ALineOfTheRemovedKindMarkedUndoableTest(ExpeditionTestCase):
    """At the newest migration, a line of the removed kind written marked
    undoable after an ordinary one, as an old release could still write it:
    it is of no kind the code knows, and so no entry of Undo's, which takes back
    the ordinary line."""

    def test_undo_passes_over_it(self) -> None:
        day = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        newest = self.expedition.events.order_by(f"-{EVENT_SEQUENCE}").first()
        assert newest is not None
        old = self.expedition.events.create(
            sequence=newest.sequence + 1,
            kind=REMOVED_KIND,
            message=OLD_LINE,
            undoable=True,
        )
        self.expedition.refresh_from_db()
        offered, why_not = undo.next_undo(self.expedition)
        assert offered is not None
        self.assertEqual((offered.sequence, why_not), (day.sequence, ""))

        undone = undo.undo(self.expedition.pk, self.game_master, offered.sequence)
        self.assertIsNotNone(undone.pk)
        day.refresh_from_db()
        old.refresh_from_db()
        self.assertIsNotNone(day.undone_at)
        self.assertIsNone(old.undone_at)
        self.assertEqual(self.shown_days(), 0)
