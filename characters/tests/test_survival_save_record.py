"""Issue #228: the survival save's pools outlive the history's cap.

``services.survival_save_refusal`` holds a player to one survival save for
each state of the pools (#839 review). It found the pools of the last save in
``Character.history``, which keeps only ``MAX_HISTORY_ENTRIES`` (50) entries,
so 50 other changes to the sheet dropped the save and a player could roll it
again on the same wounds. The pools are now ``Character.
last_survival_save_pools``, written by the save, cleared once the pools move
off them, and carried over only by a Game Master's import; migration 0032
sets it from every stored history, and going back writes the save back into
a history that lost it.
"""

import importlib
import json
import math
from datetime import timedelta

from django.apps import apps
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from character_export.export_utils import EXPORTABLE_FIELDS, generate_character_json
from characters import services
from characters.import_service import PLAYER_KEPT_FIELDS
from characters.models import MAX_HISTORY_ENTRIES, Character
from characters.services import (
    SURVIVAL_SAVE_FIELD,
    CharacterChangeError,
    roll_survival_save,
    survival_save_already_rolled,
    survival_save_refusal,
)
from common.test_helpers import BaseTestCase, FacesRoller, create_character

#: The migration that moved the save's pools out of the history.
MIGRATION = importlib.import_module(
    "characters.migrations.0032_last_survival_save_pools"
)

#: The field this issue adds.
RECORD_FIELD = "last_survival_save_pools"

#: Faces a save at CON 12 survives on.
SURVIVING_FACES = (1, 1, 1)

#: An age whose aging penalties take a point of CON (aging.md: from 40).
AGE_WITH_A_CON_PENALTY = 40


def make_dying(character: Character) -> None:
    """Body at minus half its starting value: a save is due, unpenalized."""
    body = character.body
    assert body is not None
    character.body_damage = body + math.ceil(body / 2)
    character.save()


def save_entries(character: Character) -> list[dict]:
    """The character's history entries for a survival save."""
    return [
        entry
        for entry in character.history or []
        if entry.get("field") == SURVIVAL_SAVE_FIELD
    ]


def rename_past_the_cap(character: Character, actor) -> None:
    """Make more ordinary sheet changes than the history keeps (renames)."""
    for index in range(MAX_HISTORY_ENTRIES + 1):
        services.rename(character.pk, f"Dain {index}", actor=actor)


def history_entry(field_name: str, old: str, new: str) -> dict:
    """One history entry, in ``record_field_change``'s shape."""
    return {
        "ts": "2026-12-01T00:00:00+00:00",
        "field": field_name,
        "old": old,
        "new": new,
        "by": "alice",
    }


class SaveOutlivesTheHistoryCapTest(BaseTestCase):
    """The scenario of the issue, on the sheet's service and endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user(username="alice")
        self.game_master = self.create_dm()
        self.character = create_character(self.player, name="Dain", constitution=12)
        make_dying(self.character)

    def pools(self) -> str:
        condition = Character.objects.get(pk=self.character.pk).condition
        assert condition is not None
        return condition.pools

    def test_the_save_records_the_pools_it_was_rolled_against(self) -> None:
        pools = self.pools()
        result = roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        self.assertEqual(result.character.last_survival_save_pools, pools)
        self.assertEqual(
            Character.objects.get(pk=self.character.pk).last_survival_save_pools,
            pools,
        )

    def test_a_failed_save_records_its_pools_too(self) -> None:
        pools = self.pools()
        result = roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(6, 6, 6)
        )
        self.assertFalse(result.character.is_alive)
        self.assertEqual(result.character.last_survival_save_pools, pools)

    def test_a_player_rolls_no_second_save_after_fifty_other_changes(self) -> None:
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        rename_past_the_cap(self.character, self.player)
        aged = Character.objects.get(pk=self.character.pk)
        # The history no longer holds the save: the old reader found nothing.
        self.assertEqual(save_entries(aged), [])
        self.assertEqual(len(aged.history), MAX_HISTORY_ENTRIES)

        self.assertEqual(
            survival_save_refusal(aged, is_game_master=False),
            survival_save_already_rolled(),
        )
        with self.assertRaisesMessage(
            CharacterChangeError, survival_save_already_rolled()
        ):
            roll_survival_save(self.character.pk, actor=self.player)

    def test_the_sheet_refuses_it_after_fifty_other_changes(self) -> None:
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        rename_past_the_cap(self.character, self.player)
        self.login_as(self.player)
        response = self.client.post(
            reverse("characters:roll_survival_save", args=[self.character.pk]),
            "{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], survival_save_already_rolled())
        sheet = self.client.get(reverse("characters:edit", args=[self.character.pk]))
        self.assertIn("survival-save-refused", sheet.content.decode())

    def test_the_endpoint_records_the_pools(self) -> None:
        pools = self.pools()
        self.login_as(self.player)
        response = self.client.post(
            reverse("characters:roll_survival_save", args=[self.character.pk]),
            "{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            Character.objects.get(pk=self.character.pk).last_survival_save_pools,
            pools,
        )

    def test_a_game_master_may_still_call_one_and_it_is_recorded(self) -> None:
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        rename_past_the_cap(self.character, self.player)
        roll_survival_save(
            self.character.pk,
            actor=self.player,
            roller=FacesRoller(*SURVIVING_FACES),
            is_game_master=True,
        )
        # The Game Master's save is a save on these pools, so it holds the
        # player as the player's own did.
        with self.assertRaisesMessage(
            CharacterChangeError, survival_save_already_rolled()
        ):
            roll_survival_save(self.character.pk, actor=self.player)

    def test_new_wounds_are_a_new_save_and_a_new_record(self) -> None:
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        Character.objects.filter(pk=self.character.pk).update(
            body_damage=self.character.body_damage + 1
        )
        pools = self.pools()
        result = roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        self.assertEqual(result.character.last_survival_save_pools, pools)

    def roll_the_players_save(self) -> tuple[int, int]:
        """The player's save; returns the current (Fatigue, Body) it was on."""
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        saved = Character.objects.get(pk=self.character.pk)
        assert saved.current_fatigue is not None and saved.current_body is not None
        return saved.current_fatigue, saved.current_body

    def set_pools(self, fatigue: int, body: int) -> None:
        """A Game Master sets the current pools on the sheet."""
        services.set_current_pools(
            self.character.pk,
            fatigue=fatigue,
            body=body,
            actor=self.game_master,
            is_game_master=True,
        )

    def refusal(self) -> str | None:
        return survival_save_refusal(
            Character.objects.get(pk=self.character.pk), is_game_master=False
        )

    def test_healed_and_wounded_back_to_the_same_pools_is_owed_a_save(self) -> None:
        """The pools changed twice, so the next save is owed (#228 review)."""
        fatigue, body = self.roll_the_players_save()
        self.assertEqual(self.refusal(), survival_save_already_rolled())
        self.set_pools(fatigue, body + 1)
        self.assertEqual(
            Character.objects.get(pk=self.character.pk).last_survival_save_pools, ""
        )
        self.set_pools(fatigue, body)
        self.assertIsNone(self.refusal())
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        self.assertEqual(self.refusal(), survival_save_already_rolled())

    def test_a_fight_that_moves_the_pools_and_a_restart_owe_a_save(self) -> None:
        """A fight's report goes through the same change: a wound lets the
        record go, and the restart that hands it back does not restore it."""
        self.roll_the_players_save()
        services.record_fight(
            services.FightReport(
                character_id=self.character.pk, fight="Road", turn=1, body_lost=1
            )
        )
        services.record_fight(
            services.FightReport(
                character_id=self.character.pk,
                fight="Road",
                turn=1,
                body_lost=-1,
                closes=services.FIGHT_RESTARTED,
            )
        )
        self.assertIsNone(self.refusal())

    def test_pools_set_to_what_they_were_hold_the_save(self) -> None:
        """A change that leaves the pools where the save was keeps it."""
        fatigue, body = self.roll_the_players_save()
        self.set_pools(fatigue, body)
        services.rename(self.character.pk, "Dain Again", actor=self.player)
        self.assertEqual(self.refusal(), survival_save_already_rolled())

    def test_a_change_of_age_that_moves_the_pools_lets_the_save_go(self) -> None:
        """Aging is set by the save itself, from the age, and moves CON and
        the pools' maxima; the record is compared after it (#228 review).

        The age moves only in a run of years (and an import), whose dice are
        beside the point here, so the change sets it directly, through the
        same ``changing`` every run of years goes through."""
        pools = self.pools()
        self.roll_the_players_save()
        with services.changing(self.character.pk, mark_played=False) as change:
            change.character.age = AGE_WITH_A_CON_PENALTY
        aged = Character.objects.get(pk=self.character.pk)
        self.assertGreater(aged.aging_con_penalty, 0)
        condition = aged.condition
        assert condition is not None
        self.assertNotEqual(condition.pools, pools)
        self.assertEqual(aged.last_survival_save_pools, "")
        self.assertIsNone(survival_save_refusal(aged, is_game_master=False))

    def test_a_death_keeps_the_record(self) -> None:
        """A failed save's pools stay recorded: a revive on those wounds does
        not owe the player a fresh save."""
        pools = self.pools()
        roll_survival_save(
            self.character.pk, actor=self.player, roller=FacesRoller(6, 6, 6)
        )
        services.rename(self.character.pk, "Dain Fallen", actor=self.game_master)
        self.assertEqual(
            Character.objects.get(pk=self.character.pk).last_survival_save_pools,
            pools,
        )

    def test_nobody_sets_the_record_by_hand(self) -> None:
        """Not a player, not a Game Master: the field update refuses it."""
        self.assertIs(
            services.FIELD_RULES[RECORD_FIELD].author, services.FieldAuthor.NOBODY
        )
        for is_game_master in (False, True):
            with self.subTest(is_game_master=is_game_master):
                self.assertFalse(
                    services.can_set_field(
                        Character(), RECORD_FIELD, is_game_master=is_game_master
                    )
                )
                self.assertNotIn(
                    RECORD_FIELD,
                    services.update_fields_for(is_game_master=is_game_master),
                )


class BoardSaveHoldsThePlayerTest(BaseTestCase):
    """Spencer's ruling on #248: a save the board rolls counts.

    The board's phase 6 rolls a dying figure's survival save every turn, and
    the fight's report hands the record the pools it rolled against
    (``FightReport.survival_save_pools``). Once the fight is over, a player
    is held to that save off the board as to one rolled there; a Game Master
    may still call another.
    """

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user(username="alice")
        self.game_master = self.create_dm()
        self.character = create_character(self.player, name="Dain", constitution=12)
        make_dying(self.character)

    def board_pools(self, *, body_lost: int = 0) -> tuple[int, int]:
        """``(Fatigue, Body)`` the record will stand at after ``body_lost``."""
        stored = Character.objects.get(pk=self.character.pk)
        assert stored.current_fatigue is not None and stored.current_body is not None
        return stored.current_fatigue, stored.current_body - body_lost

    def record_the_boards_save(
        self,
        *,
        survival_save_pools: tuple[int, int] | None,
        body_lost: int = 0,
    ) -> None:
        """The last turn of a fight that rolled the save, as the board reports it."""
        services.record_fight(
            services.FightReport(
                character_id=self.character.pk,
                fight="Road",
                turn=3,
                body_lost=body_lost,
                closes=services.FIGHT_ENDED,
                survival_save_pools=survival_save_pools,
            )
        )

    def stored(self) -> Character:
        return Character.objects.get(pk=self.character.pk)

    def test_the_board_save_is_recorded_against_the_pools_it_was_rolled_on(
        self,
    ) -> None:
        saved_on = self.board_pools(body_lost=1)
        self.record_the_boards_save(body_lost=1, survival_save_pools=saved_on)
        stored = self.stored()
        assert stored.condition is not None
        self.assertEqual(stored.last_survival_save_pools, stored.condition.pools)
        self.assertIsNotNone(stored.last_survival_save_at)

    def test_a_board_save_at_the_pools_of_an_earlier_one_is_the_newer(self) -> None:
        """Nothing about the character moves but when the save was made, and
        that alone is written (tarmar-studio #561)."""
        self.record_the_boards_save(survival_save_pools=self.board_pools())
        first = self.stored()
        assert first.last_survival_save_at is not None
        earlier = first.last_survival_save_at - timedelta(days=1)
        Character.objects.filter(pk=first.pk).update(last_survival_save_at=earlier)
        services.record_fight(
            services.FightReport(
                character_id=first.pk,
                fight="Ford",
                turn=1,
                survival_save_pools=self.board_pools(),
            )
        )
        second = self.stored()
        self.assertEqual(
            second.last_survival_save_pools, first.last_survival_save_pools
        )
        assert second.last_survival_save_at is not None
        self.assertGreater(second.last_survival_save_at, earlier)

    def test_a_player_is_refused_a_save_on_the_same_pools_off_the_board(
        self,
    ) -> None:
        self.record_the_boards_save(
            body_lost=1, survival_save_pools=self.board_pools(body_lost=1)
        )
        self.assertEqual(
            survival_save_refusal(self.stored(), is_game_master=False),
            survival_save_already_rolled(),
        )
        with self.assertRaisesMessage(
            CharacterChangeError, survival_save_already_rolled()
        ):
            roll_survival_save(self.character.pk, actor=self.player)
        self.login_as(self.player)
        response = self.client.post(
            reverse("characters:roll_survival_save", args=[self.character.pk]),
            "{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], survival_save_already_rolled())

    def test_a_game_master_may_call_another(self) -> None:
        self.record_the_boards_save(
            body_lost=1, survival_save_pools=self.board_pools(body_lost=1)
        )
        self.assertIsNone(survival_save_refusal(self.stored(), is_game_master=True))
        self.login_as(self.game_master)
        response = self.client.post(
            reverse("characters:roll_survival_save", args=[self.character.pk]),
            "{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_turn_that_moves_no_pool_still_records_its_save(self) -> None:
        """A figure dying from the first turn loses nothing more, and the
        board still rolls its save."""
        self.record_the_boards_save(survival_save_pools=self.board_pools())
        self.assertEqual(
            survival_save_refusal(self.stored(), is_game_master=False),
            survival_save_already_rolled(),
        )

    def test_a_save_on_pools_the_record_no_longer_holds_holds_nobody(self) -> None:
        """A Game Master healed the record while the fight sat: the board's
        save was not rolled on the record's wounds."""
        on_the_board = self.board_pools(body_lost=1)
        Character.objects.filter(pk=self.character.pk).update(
            body_damage=self.character.body_damage - 1
        )
        self.record_the_boards_save(body_lost=1, survival_save_pools=on_the_board)
        stored = self.stored()
        self.assertEqual(stored.last_survival_save_pools, "")
        self.assertIsNone(survival_save_refusal(stored, is_game_master=False))

    def test_a_report_without_a_save_lets_an_earlier_one_go_when_pools_move(
        self,
    ) -> None:
        self.record_the_boards_save(survival_save_pools=self.board_pools())
        services.record_fight(
            services.FightReport(
                character_id=self.character.pk, fight="Ford", turn=1, body_lost=1
            )
        )
        self.assertIsNone(survival_save_refusal(self.stored(), is_game_master=False))


class ImportedSaveRecordTest(BaseTestCase):
    """Who may set the record on an import (the #744 class)."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("save-player")
        self.source = create_character(self.player, name="Dain", constitution=12)
        make_dying(self.source)
        roll_survival_save(
            self.source.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        self.source.refresh_from_db()

    def exported(self) -> dict:
        return json.loads(generate_character_json(self.source))

    def import_file(self, payload: dict) -> Character:
        upload = SimpleUploadedFile(
            "character.json",
            json.dumps(payload).encode("utf-8"),
            content_type="application/json",
        )
        response = self.client.post(reverse("characters:import"), {"file": upload})
        self.assertEqual(response.status_code, 200, response.content.decode()[:400])
        return Character.objects.get(pk=response.json()["character_id"])

    def test_the_export_carries_the_record(self) -> None:
        self.assertIn(RECORD_FIELD, EXPORTABLE_FIELDS)
        self.assertEqual(
            self.exported()["data"][RECORD_FIELD], self.source.last_survival_save_pools
        )

    def test_a_players_import_starts_it_fresh_with_the_wounds(self) -> None:
        self.assertNotIn(RECORD_FIELD, PLAYER_KEPT_FIELDS)
        self.login_as(self.player)

        copy = self.import_file(self.exported())

        self.assertEqual(copy.last_survival_save_pools, "")
        self.assertEqual(copy.body_damage, 0)
        self.assertNotIn("survival", copy.import_notice)

    def test_a_game_masters_import_keeps_it_with_the_wounds(self) -> None:
        self.login_as(self.create_dm("save-gm"))
        before = timezone.now()

        copy = self.import_file(self.exported())

        self.assertEqual(
            copy.last_survival_save_pools, self.source.last_survival_save_pools
        )
        # The file says no time, so the save is taken to be made as it is
        # brought in (tarmar-studio #561).
        assert copy.last_survival_save_at is not None
        self.assertGreaterEqual(copy.last_survival_save_at, before)
        self.assertEqual(
            survival_save_refusal(copy, is_game_master=False),
            survival_save_already_rolled(),
        )

    def test_a_game_masters_import_of_other_pools_lets_the_save_go(self) -> None:
        """A file whose wounds are not those its save was rolled on brings in
        no record, as a change of the pools on the sheet keeps none."""
        payload = self.exported()
        payload["data"]["body_damage"] = self.source.body_damage + 1
        self.login_as(self.create_dm("save-gm-other"))

        copy = self.import_file(payload)

        self.assertEqual(copy.body_damage, self.source.body_damage + 1)
        self.assertEqual(copy.last_survival_save_pools, "")
        self.assertIsNone(copy.last_survival_save_at)
        self.assertIsNone(survival_save_refusal(copy, is_game_master=False))


class MigrationTest(BaseTestCase):
    """Migration 0032 reads the pools off a history, as the code used to."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("save-migration-player")

    def migrated(self, history: list) -> Character:
        """A character holding only ``history``, as 0032 leaves it."""
        character = create_character(self.player, history=history)
        self.assertEqual(character.last_survival_save_pools, "")
        MIGRATION.record_from_histories(apps, None)
        character.refresh_from_db()
        return character

    def test_the_newest_save_in_the_history_is_recorded(self) -> None:
        character = self.migrated(
            [
                history_entry(SURVIVAL_SAVE_FIELD, "Fatigue 1/10, Body -5/10", "x"),
                history_entry("name", "Dain", "Dain 2"),
                history_entry(SURVIVAL_SAVE_FIELD, "Fatigue 1/10, Body -6/10", "y"),
                history_entry("name", "Dain 2", "Dain 3"),
            ]
        )
        self.assertEqual(character.last_survival_save_pools, "Fatigue 1/10, Body -6/10")

    def test_a_history_without_a_save_records_nothing(self) -> None:
        character = self.migrated([history_entry("name", "Dain", "Dain 2")])
        self.assertEqual(character.last_survival_save_pools, "")
        self.assertEqual(self.migrated([]).last_survival_save_pools, "")

    def test_the_frozen_reader_agrees_with_what_the_save_writes(self) -> None:
        """The entry the live save writes is the one the frozen reader reads."""
        character = create_character(self.player, name="Dain", constitution=12)
        make_dying(character)
        result = roll_survival_save(
            character.pk, actor=self.player, roller=FacesRoller(*SURVIVING_FACES)
        )
        self.assertEqual(MIGRATION.SURVIVAL_SAVE_FIELD, SURVIVAL_SAVE_FIELD)
        self.assertEqual(MIGRATION.MAX_HISTORY_ENTRIES, MAX_HISTORY_ENTRIES)
        self.assertEqual(
            MIGRATION.last_save_against(result.character.history),
            result.character.last_survival_save_pools,
        )

    def test_going_back_writes_the_save_a_capped_history_lost(self) -> None:
        pools = "Fatigue 1/10, Body -6/10"
        full = [
            history_entry("name", f"Dain {index}", f"Dain {index + 1}")
            for index in range(MAX_HISTORY_ENTRIES)
        ]
        lost = create_character(
            self.player, name="Lost", history=full, last_survival_save_pools=pools
        )
        shown_history = [history_entry(SURVIVAL_SAVE_FIELD, pools, "x")]
        shown = create_character(
            self.player,
            name="Shown",
            history=shown_history,
            last_survival_save_pools=pools,
        )
        never = create_character(self.player, name="Never", history=full)

        MIGRATION.history_from_records(apps, None)

        for character in (lost, shown, never):
            character.refresh_from_db()
        self.assertEqual(len(lost.history), MAX_HISTORY_ENTRIES)
        self.assertEqual(lost.history[:-1], full[1:])
        self.assertEqual(
            {key: lost.history[-1][key] for key in ("field", "old", "new", "by")},
            {
                "field": SURVIVAL_SAVE_FIELD,
                "old": pools,
                "new": MIGRATION.RESTORED_SAVE_NOTE,
                "by": MIGRATION.RESTORED_BY,
            },
        )
        self.assertEqual(MIGRATION.last_save_against(lost.history), pools)
        self.assertEqual(shown.history, shown_history)
        self.assertEqual(never.history, full)

    def test_going_back_writes_a_save_newer_than_the_one_shown(self) -> None:
        """A history showing an older save than the record gets the newer
        one written after it, so the old reader reads the record's pools."""
        older = [history_entry(SURVIVAL_SAVE_FIELD, "Fatigue 1/10, Body -5/10", "x")]
        character = create_character(
            self.player,
            history=older,
            last_survival_save_pools="Fatigue 1/10, Body -6/10",
        )
        MIGRATION.history_from_records(apps, None)
        character.refresh_from_db()
        self.assertEqual(
            MIGRATION.last_save_against(character.history),
            "Fatigue 1/10, Body -6/10",
        )


#: The migrations either side of the save's pools leaving the history.
BEFORE_SAVE_RECORD = "0031_dice_log_cap_and_roll_records"
WITH_SAVE_RECORD = "0032_last_survival_save_pools"
#: And either side of the time of the save.
BEFORE_SAVE_TIME = "0034_mounted_only_weapons_put_down"
WITH_SAVE_TIME = "0035_last_survival_save_at"


class MigrationRunTest(TransactionTestCase):
    """Migrations 0032 and 0035 run forwards and back on stored characters."""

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
        # Every app's: going back takes other apps' migrations with it.
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_a_save_with_no_time_is_given_the_time_it_runs(self) -> None:
        """Nobody who saved just before a release is asked again after it
        (tarmar-studio #561)."""
        pools = "Fatigue 1/10, Body -6/10"
        before = self.migrate_to(BEFORE_SAVE_TIME)
        owner = before.apps.get_model(settings.AUTH_USER_MODEL).objects.create(
            username="save-time-owner"
        )
        character_then = before.apps.get_model("characters", "Character")
        character_then.objects.create(
            user=owner, name="saved", last_survival_save_pools=pools
        )
        character_then.objects.create(user=owner, name="unsaved")
        started = timezone.now()

        after = self.migrate_to(WITH_SAVE_TIME)
        times = dict(
            after.apps.get_model("characters", "Character").objects.values_list(
                "name", "last_survival_save_at"
            )
        )
        self.assertIsNone(times["unsaved"])
        self.assertGreaterEqual(times["saved"], started)
        self.assertLessEqual(times["saved"], timezone.now())

        back = self.migrate_to(BEFORE_SAVE_TIME)
        character_back = back.apps.get_model("characters", "Character")
        self.assertEqual(
            dict(
                character_back.objects.values_list("name", "last_survival_save_pools")
            ),
            {"saved": pools, "unsaved": ""},
        )

    def test_the_save_is_kept_both_ways(self) -> None:
        pools = "Fatigue 1/10, Body -6/10"
        before = self.migrate_to(BEFORE_SAVE_RECORD)
        user_then = before.apps.get_model(settings.AUTH_USER_MODEL)
        character_then = before.apps.get_model("characters", "Character")
        owner = user_then.objects.create(username="save-run-owner")
        character_then.objects.create(
            user=owner,
            name="saved",
            history=[history_entry(SURVIVAL_SAVE_FIELD, pools, "x")],
        )
        character_then.objects.create(user=owner, name="unsaved", history=[])

        after = self.migrate_to(WITH_SAVE_RECORD)
        character_after = after.apps.get_model("characters", "Character")
        self.assertEqual(
            {
                character.name: character.last_survival_save_pools
                for character in character_after.objects.all()
            },
            {"saved": pools, "unsaved": ""},
        )

        # Fifty other changes push the save out of the stored history.
        character_after.objects.filter(name="saved").update(
            history=[
                history_entry("name", f"saved {index}", f"saved {index + 1}")
                for index in range(MAX_HISTORY_ENTRIES)
            ]
        )
        rolled_back = self.migrate_to(BEFORE_SAVE_RECORD)
        character_back = rolled_back.apps.get_model("characters", "Character")
        histories = {
            character.name: character.history
            for character in character_back.objects.all()
        }
        self.assertEqual(MIGRATION.last_save_against(histories["saved"]), pools)
        self.assertEqual(len(histories["saved"]), MAX_HISTORY_ENTRIES)
        self.assertEqual(histories["unsaved"], [])
        self.assertNotIn(
            RECORD_FIELD,
            {field.name for field in character_back._meta.get_fields()},
        )
