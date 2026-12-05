"""Migration 0033 renames the stored origin "Consult GM" (issue #234).

The canons renamed the location table's last row "Consult DM"; the migration
moves the characters and the Games Master drafts that hold the old label, and
moves them back on reversal, leaving every other origin, and the dice log's
record of the roll, as they were.
"""

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase

#: The migrations either side of the rename.
BEFORE_RENAME = "0032_last_survival_save_pools"
WITH_RENAME = "0033_consult_dm_origin"

OLD_LABEL = "Consult GM"
NEW_LABEL = "Consult DM"
#: A roll of 100 on origin as the dice log recorded it before the rename.
ROLLED_LOG = f"Location: d100=100 -> {OLD_LABEL}"


class ConsultDmMigrationTest(TransactionTestCase):
    """Migration 0033 run forwards and back on stored origins and drafts."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        """Run the characters app to ``target`` and return its project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("characters", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        newest = executor.loader.graph.leaf_nodes("characters")
        self.migrate_to(newest[0][1])
        super().tearDown()

    def test_stored_origins_and_drafts_move_both_ways(self) -> None:
        before = self.migrate_to(BEFORE_RENAME)
        user_then = before.apps.get_model(settings.AUTH_USER_MODEL)
        character_then = before.apps.get_model("characters", "Character")
        session_then = before.apps.get_model("gm", "GMSession")
        owner = user_then.objects.create(username="origin-owner")
        character_then.objects.create(
            user=owner, name="Consulted", location=OLD_LABEL, dice_log=ROLLED_LOG
        )
        character_then.objects.create(user=owner, name="Townsman", location="City")
        session_then.objects.create(
            user=owner,
            name="drafting",
            character_draft={"name": "Drafted", "location": OLD_LABEL},
        )
        session_then.objects.create(
            user=owner, name="village", character_draft={"location": "Village"}
        )
        session_then.objects.create(user=owner, name="blank", character_draft={})

        after = self.migrate_to(WITH_RENAME)
        character_after = after.apps.get_model("characters", "Character")
        session_after = after.apps.get_model("gm", "GMSession")
        self.assertEqual(
            dict(character_after.objects.values_list("name", "location")),
            {"Consulted": NEW_LABEL, "Townsman": "City"},
        )
        # The log records the roll in the words of the day.
        self.assertEqual(
            character_after.objects.get(name="Consulted").dice_log, ROLLED_LOG
        )
        self.assertEqual(
            dict(session_after.objects.values_list("name", "character_draft")),
            {
                "drafting": {"name": "Drafted", "location": NEW_LABEL},
                "village": {"location": "Village"},
                "blank": {},
            },
        )

        reverted = self.migrate_to(BEFORE_RENAME)
        character_reverted = reverted.apps.get_model("characters", "Character")
        session_reverted = reverted.apps.get_model("gm", "GMSession")
        self.assertEqual(
            dict(character_reverted.objects.values_list("name", "location")),
            {"Consulted": OLD_LABEL, "Townsman": "City"},
        )
        self.assertEqual(
            session_reverted.objects.get(name="drafting").character_draft,
            {"name": "Drafted", "location": OLD_LABEL},
        )
