"""Migration 0023 gives each following combatant its battle's mode (#337).

A combatant row held ``automatic``, ``manual``, or empty to follow its
battle; a draft held a mode for the battle it would make. The migration
writes the battle's mode onto every row that followed it, leaves the rows
that had a mode of their own, and stops the field taking the empty value.
Run backwards it leaves the written modes, which the code before it reads as
overrides, so every figure plays as it did. A manual draft's unnamed
fighters and beasts are named for its runner, as the draft meant them; a
roster or entry of the wrong shape passes through untouched; the reverse
leaves the names, which the code before never reads.
"""

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase

#: The migrations either side of the change.
BEFORE = "0022_setup_seats_its_maker"
WITH_ONE_PLAYER_EACH = "0023_one_player_per_combatant"

AUTOMATIC = "automatic"
MANUAL = "manual"
#: What a row that followed its battle held.
FOLLOWS = ""
#: A draft roster line's key for who plays it.
PLAYS_KEY = "plays"
#: The name of the draft whose roster is not a list.
MALFORMED = "malformed"


class OnePlayerMigrationTest(TransactionTestCase):
    """Migration 0023 run forwards and back on battles and drafts of both
    modes."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        """Run the battle app to ``target`` and return its project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("battle", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        newest = executor.loader.graph.leaf_nodes("battle")
        self.migrate_to(newest[0][1])
        super().tearDown()

    def test_following_rows_take_their_battles_mode_both_ways(self) -> None:
        before = self.migrate_to(BEFORE)
        user_then = before.apps.get_model(settings.AUTH_USER_MODEL)
        battle_then = before.apps.get_model("battle", "Battle")
        combatant_then = before.apps.get_model("battle", "BattleCombatant")
        maker = user_then.objects.create(username="one-player-maker")
        rows = {}
        for battle_mode in (AUTOMATIC, MANUAL):
            battle = battle_then.objects.create(
                name=f"{battle_mode} battle",
                seed=1,
                created_by=maker,
                control_mode=battle_mode,
            )
            for row_mode in (FOLLOWS, AUTOMATIC, MANUAL):
                name = f"{battle_mode}/{row_mode or 'follows'}"
                combatant_then.objects.create(
                    battle=battle, display_name=name, control_mode=row_mode
                )
                # A following row takes the battle's mode; a row with a mode
                # of its own keeps it.
                rows[name] = row_mode or battle_mode

        after = self.migrate_to(WITH_ONE_PLAYER_EACH)
        combatant_after = after.apps.get_model("battle", "BattleCombatant")
        self.assertEqual(
            dict(combatant_after.objects.values_list("display_name", "control_mode")),
            rows,
        )
        field = combatant_after._meta.get_field("control_mode")
        self.assertEqual(field.default, AUTOMATIC)
        self.assertFalse(field.blank)

        undone = self.migrate_to(BEFORE)
        combatant_undone = undone.apps.get_model("battle", "BattleCombatant")
        # The reverse keeps the written modes: the code before reads each
        # as the figure's own, which is the mode it was playing under.
        self.assertEqual(
            dict(combatant_undone.objects.values_list("display_name", "control_mode")),
            rows,
        )
        field = combatant_undone._meta.get_field("control_mode")
        self.assertEqual(field.default, FOLLOWS)
        self.assertTrue(field.blank)

    def test_a_manual_draft_gives_its_unnamed_fighters_and_beasts_to_its_runner(
        self,
    ) -> None:
        before = self.migrate_to(BEFORE)
        user_then = before.apps.get_model(settings.AUTH_USER_MODEL)
        draft_then = before.apps.get_model("battle", "BattleDraft")
        maker = user_then.objects.create(username="manual-draft-maker")
        roster = [
            {"kind": "fighter", "archetype": "archer"},
            {"kind": "beast", "slug": "wolf"},
            {"kind": "random_beast", "category": "", "difficulty": ""},
            {"kind": "character", "character_id": 1},
            {"kind": "open_seat"},
            # A line that already names its player keeps it.
            {"kind": "fighter", "archetype": "archer", PLAYS_KEY: "ai"},
            # An entry of the wrong shape is left as it is.
            "fighter",
        ]
        for mode in (AUTOMATIC, MANUAL):
            draft_then.objects.create(
                created_by=maker, name=mode, control_mode=mode, roster_json=roster
            )
        # A roster that is not a list at all passes through untouched.
        malformed = {"kind": "fighter", "archetype": "archer"}
        draft_then.objects.create(
            created_by=maker,
            name=MALFORMED,
            control_mode=MANUAL,
            roster_json=malformed,
        )

        after = self.migrate_to(WITH_ONE_PLAYER_EACH)
        drafts = dict(
            after.apps.get_model("battle", "BattleDraft").objects.values_list(
                "name", "roster_json"
            )
        )
        runner = {PLAYS_KEY: "runner"}
        self.assertEqual(
            drafts[MANUAL],
            [
                {**roster[0], **runner},
                {**roster[1], **runner},
                {**roster[2], **runner},
                roster[3],
                roster[4],
                roster[5],
                roster[6],
            ],
        )
        self.assertEqual(drafts[AUTOMATIC], roster)
        self.assertEqual(drafts[MALFORMED], malformed)

        undone = self.migrate_to(BEFORE)
        # The reverse leaves the names: the code before reads no line's
        # player, so they change nothing it does.
        self.assertEqual(
            dict(
                undone.apps.get_model("battle", "BattleDraft").objects.values_list(
                    "name", "roster_json"
                )
            )[MANUAL],
            drafts[MANUAL],
        )
