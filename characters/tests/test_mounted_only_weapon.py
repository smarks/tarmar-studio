"""A weapon used mounted only stays out of a player's hand on foot (#372).

Spencer's ruling of 2026-12-15 on D18: the Cavalry Lance, whose Notes on
weapons.md say "Mounted only", can't be taken in hand on foot. A Game Master
may put it in hand, by the standing rule. The board's half is
``battle/tests/test_mounted_only_weapon.py``.
"""

import threading
import time
from contextlib import redirect_stdout
from importlib import import_module
from io import StringIO
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase

from characters.equipment import barred_on_foot, is_mounted_only
from characters.equipment_rules import equipment_catalog
from characters.equipment_service import default_weapon_refusals, mounted_only_refusal
from characters.models import carries_a_weapon
from characters.tests.test_sheet_repaints import SheetTestCase
from characters.views.characters import attack_weapon_choices

LANCE_ID = "cavalry_lance"
#: The migration that puts down the lances readied before the ruling.
BEFORE_PUTTING_DOWN = "0033_consult_dm_origin"
WITH_LANCES_PUT_DOWN = "0034_mounted_only_weapons_put_down"
#: Its work, to run beside an edit; a module named by number has no import.
put_lances_down = import_module(
    f"characters.migrations.{WITH_LANCES_PUT_DOWN}"
).put_lances_down


def lance(**flags: bool) -> dict:
    return {"item_id": LANCE_ID, "quantity": 1, **flags}


class MountedOnlyWeaponTest(SheetTestCase):
    """The sheet's ways of putting a weapon in hand."""

    def carry(self, *items: dict) -> None:
        self.character.equipment = list(items)
        self.character.save()

    def ready(self, index: int):
        return self.post_json(
            self.url("equipment_update"), {"index": index, "equipped": True}
        )

    def attack(self, index: int):
        return self.post_json(
            self.url("attack"), {"weapon_index": index, "armour_tier": "None"}
        )

    def test_the_lance_is_the_catalog_s_one_mounted_only_weapon(self):
        found = [
            item_id
            for item_id in equipment_catalog().weapons
            if is_mounted_only(item_id)
        ]
        self.assertEqual(found, [LANCE_ID])

    def test_a_player_may_not_ready_it(self):
        self.as_player()
        for case, carried in (
            ("out", lance()),
            ("packed", lance(in_pack=True)),
        ):
            with self.subTest(case=case):
                self.carry({"item_id": "dagger", "quantity": 1}, carried)
                response = self.ready(1)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], mounted_only_refusal(LANCE_ID)
                )
                # The sheet disables its box with the same sentence (#525).
                self.assertEqual(
                    default_weapon_refusals(
                        self.character.equipment, pack_dropped=False
                    ),
                    {1: mounted_only_refusal(LANCE_ID)},
                )
                self.character.refresh_from_db()
                self.assertFalse(self.character.equipment[1].get("equipped"))
                self.assertEqual(self.character.weapon_in_hand_index, 0)

    def test_a_game_master_readies_it_and_the_player_then_fights_with_it(self):
        self.carry({"item_id": "dagger", "quantity": 1}, lance())
        data = self.ready(1).json()
        self.assertEqual(data["weapon_in_hand_index"], 1)
        self.assertEqual(data["attack_mounted_only_weapons"], [])
        self.assertEqual(data["default_weapon_refusals"], {})
        self.as_player()
        self.assertEqual(self.attack(1).status_code, 200)
        # The player's other edits leave the ruling as it stands.
        self.post_json(self.url("equipment_update"), {"index": 1, "notes": "Ash"})
        self.character.refresh_from_db()
        self.assertEqual(self.character.weapon_in_hand_index, 1)

    def test_a_player_who_puts_it_down_may_not_take_it_up_again(self):
        self.carry({"item_id": "dagger", "quantity": 1}, lance(equipped=True))
        self.as_player()
        self.assertEqual(self.ready(0).status_code, 200)
        self.assertEqual(self.ready(1).status_code, 400)

    def test_it_is_never_in_hand_by_default(self):
        self.carry(lance())
        self.assertIsNone(self.character.weapon_in_hand_index)
        self.assertFalse(carries_a_weapon(self.character.equipment))
        self.carry(lance(), {"item_id": "dagger", "quantity": 1})
        self.assertEqual(self.character.weapon_in_hand_index, 1)

    def test_a_readied_one_in_the_pack_is_not_in_hand(self):
        self.assertTrue(barred_on_foot(lance(equipped=True, in_pack=True)))
        self.assertFalse(barred_on_foot(lance(equipped=True)))
        self.assertFalse(barred_on_foot({"item_id": "dagger"}))

    def test_the_attack_panel_names_it_and_does_not_offer_it(self):
        self.carry(lance(), {"item_id": "dagger", "quantity": 1})
        choices = attack_weapon_choices(self.character)
        self.assertEqual([each["item_id"] for each in choices.offered], ["dagger"])
        self.assertEqual(choices.mounted_only, ["Cavalry Lance"])
        page = self.client.get(self.url("edit")).content.decode()
        self.assertIn('<span id="attack-mounted-only-names">Cavalry Lance</span>', page)
        # A request built by hand is refused too.
        self.as_player()
        response = self.attack(0)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], mounted_only_refusal(LANCE_ID))


class LancesPutDownMigrationTest(TransactionTestCase):
    """Migration 0034 puts down each lance readied before the ruling."""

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
        """Leave the database where the rest of the suite expects it: every
        app at its newest, for running this one back takes back those that
        depend on it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_only_the_lance_is_put_down(self) -> None:
        before = self.migrate_to(BEFORE_PUTTING_DOWN)
        owner = before.apps.get_model(settings.AUTH_USER_MODEL).objects.create(
            username="lancer"
        )
        saber = {"item_id": "saber", "quantity": 1, "equipped": True}
        character_then = before.apps.get_model("characters", "Character")
        lancer = character_then.objects.create(
            user=owner, name="Lancer", equipment=[lance(equipped=True), saber]
        )
        fencer = character_then.objects.create(
            user=owner, name="Fencer", equipment=[saber]
        )
        rows = character_then.objects.order_by("pk")
        stored = list(rows.values())
        output = StringIO()
        with redirect_stdout(output):
            self.migrate_to(WITH_LANCES_PUT_DOWN)
        # Every other column of both rows, when they were last saved included.
        expected = [
            {**row, "equipment": [lance(equipped=False), saber]}
            if row["id"] == lancer.pk
            else row
            for row in stored
        ]
        self.assertEqual(list(rows.values()), expected)
        self.assertEqual([row["id"] for row in stored], [lancer.pk, fencer.pk])
        self.assertEqual(
            output.getvalue(),
            f"  Put down the Cavalry Lance of character ids: {lancer.pk}.\n",
        )

    def lancer_then(self):
        """A character with a lance in hand, on the schema before 0034.

        Returns:
            The project state there, and the character.
        """
        before = self.migrate_to(BEFORE_PUTTING_DOWN)
        owner = before.apps.get_model(settings.AUTH_USER_MODEL).objects.create(
            username="lancer"
        )
        lancer = before.apps.get_model("characters", "Character").objects.create(
            user=owner, name="Lancer", equipment=[lance(equipped=True)]
        )
        return before, lancer

    def test_an_edit_made_while_it_runs_is_kept(self) -> None:
        """Players go on using the release before. An edit that lands after
        the migration has read the sheets, and before it writes this one,
        stands, with the lance put down."""
        before, lancer = self.lancer_then()
        rows = before.apps.get_model("characters", "Character").objects
        rope = {"item_id": "rope", "quantity": 1}
        edited = []

        def edit_first(execute, sql, params, many, context):
            if not edited and lancer.pk in (params or ()):
                edited.append(sql)
                rows.filter(pk=lancer.pk).update(equipment=[lance(equipped=True), rope])
            return execute(sql, params, many, context)

        with redirect_stdout(StringIO()), connection.execute_wrapper(edit_first):
            put_lances_down(before.apps, SimpleNamespace(connection=connection))
        self.assertTrue(edited)
        self.assertEqual(
            rows.get(pk=lancer.pk).equipment, [lance(equipped=False), rope]
        )

    @pytest.mark.postgres
    def test_it_waits_for_an_edit_not_yet_saved(self) -> None:
        """The sheet's edit holds the row's lock: the migration waits for it,
        then reads what it saved.

        SQLite has no row locks to wait on, so the everyday run leaves this
        out, and CI and the gate run it on Postgres (#436). By hand, against a
        throwaway server, with the ``prod`` group::

            DATABASE_URL=postgres://user@127.0.0.1:5499/postgres \\
                uv run --group prod pytest -m postgres -n0 --no-cov
        """
        self.assertEqual(connection.vendor, "postgresql", "run it on Postgres")
        before, lancer = self.lancer_then()
        rows = before.apps.get_model("characters", "Character").objects
        rope = {"item_id": "rope", "quantity": 1}

        def migrate() -> None:
            try:
                put_lances_down(before.apps, SimpleNamespace(connection=connection))
            finally:
                connection.close()

        migration = threading.Thread(target=migrate)
        with redirect_stdout(StringIO()):
            with transaction.atomic():
                sheet = rows.select_for_update().get(pk=lancer.pk)
                migration.start()
                self.wait_for_a_blocked_query()
                sheet.equipment = [*sheet.equipment, rope]
                sheet.save(update_fields=["equipment"])
            migration.join(timeout=10)
        self.assertFalse(migration.is_alive())
        self.assertEqual(
            rows.get(pk=lancer.pk).equipment, [lance(equipped=False), rope]
        )

    def wait_for_a_blocked_query(self) -> None:
        """Until another connection waits for a lock."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with connection.cursor() as cursor:
                # pg_locks and not pg_stat_activity, which a transaction reads
                # once and then repeats.
                cursor.execute("SELECT count(*) FROM pg_locks WHERE NOT granted")
                if cursor.fetchone()[0]:
                    return
            time.sleep(0.02)
        self.fail("the migration never waited for the sheet's edit")
