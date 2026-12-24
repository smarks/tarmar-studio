"""Migration 0014 puts every expedition with no terrain on the plains (#490).

Forwards, an expedition written with no terrain is put on the plains, one
with a terrain keeps it, and the column's default becomes the plains.
Backwards, the default goes back to blank and the terrains stay: the code
before reads the plains like any other terrain, and one the Game Master
chose cannot be told from one the migration wrote.
"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase
from django.utils import timezone

from encounters.generation import PLAINS, TERRAINS

#: The migrations either side of the change.
BEFORE = "0013_dice_held_and_the_table_they_were_thrown_against"
ON_THE_PLAINS = "0014_new_expeditions_start_on_the_plains"

#: A terrain that is not the plains, which the migration leaves as it is.
FOREST = TERRAINS[1]


class PlainsMigrationTest(TransactionTestCase):
    """Migration 0014 run forwards and back on expeditions with and without
    a terrain."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        """Run the expeditions app to ``target`` and return its project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("expeditions", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        newest = executor.loader.graph.leaf_nodes("expeditions")
        self.migrate_to(newest[0][1])
        super().tearDown()

    def insert_without_a_terrain(self, name: str) -> None:
        """Write an expedition naming no terrain, as a release that does not
        know the column does: the database's default fills it."""
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO expeditions_expedition "
                "(name, is_deleted, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s)",
                [name, False, timezone.now(), timezone.now()],
            )

    def terrains(self, state: ProjectState) -> dict[str, str]:
        expedition = state.apps.get_model("expeditions", "Expedition")
        return dict(expedition.objects.values_list("name", "terrain"))

    def test_no_terrain_becomes_the_plains_and_stays_the_plains_backwards(
        self,
    ) -> None:
        before = self.migrate_to(BEFORE)
        expedition_then = before.apps.get_model("expeditions", "Expedition")
        expedition_then.objects.create(name="no terrain", terrain="")
        expedition_then.objects.create(name="in the forest", terrain=FOREST)
        expedition_then.objects.create(name="on the plains", terrain=PLAINS)

        after = self.migrate_to(ON_THE_PLAINS)
        self.assertEqual(
            self.terrains(after),
            {"no terrain": PLAINS, "in the forest": FOREST, "on the plains": PLAINS},
        )
        # The column's default is the plains, in the model and the database.
        expedition_now = after.apps.get_model("expeditions", "Expedition")
        self.assertEqual(expedition_now._meta.get_field("terrain").default, PLAINS)
        self.insert_without_a_terrain("written after")
        self.assertEqual(self.terrains(after)["written after"], PLAINS)

        backwards = self.migrate_to(BEFORE)
        self.assertEqual(
            self.terrains(backwards),
            {
                "no terrain": PLAINS,
                "in the forest": FOREST,
                "on the plains": PLAINS,
                "written after": PLAINS,
            },
        )
        # The default is blank again, in the model and the database.
        expedition_back = backwards.apps.get_model("expeditions", "Expedition")
        self.assertEqual(expedition_back._meta.get_field("terrain").default, "")
        self.insert_without_a_terrain("written before")
        self.assertEqual(self.terrains(backwards)["written before"], "")
