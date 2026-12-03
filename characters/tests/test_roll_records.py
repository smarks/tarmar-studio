"""Issue #157: the dice log is capped, and two rules keep their state in fields.

``services.bought_scores`` (the point-buy hold, #748) and
``services.field_rolled`` (a rolled height, weight or Origin is final for a
player, #948 and #970) read their answers out of the dice log, so the log grew
without bound: trimming it would have changed a rule. Each now reads a field
the code that writes the matching log line sets (``Character.scores_bought``,
``Character.rolled_fields``), migration 0031 derives both from every existing
log, and the log keeps its newest ``MAX_DICE_LOG_LINES`` lines, counting the
ones it drops so the sheet can say so.
"""

import importlib
import json
import re
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations import RunPython
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils.html import escape

from character_export.export_utils import (
    EXPORTABLE_FIELDS,
    generate_character_json,
    generate_character_markdown,
)
from characters import services
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS, ROLLED_ONCE_FIELDS
from characters.dice import (
    SKILL_CHECK_LOG_LABEL,
    build_point_buy_character_stats,
    dice_log_line,
    dice_log_text,
    point_buy_log_line,
    roll_all_character_stats,
)
from characters.import_service import PLAYER_KEPT_FIELDS
from characters.models import DICE_LOG_FIELDS, MAX_DICE_LOG_LINES, Character
from characters.refusal_words import refusal_words
from characters.views.characters import sheet_repaint
from common.test_helpers import BaseTestCase, create_character

from .fixed_refusals import with_fixed_refusals
from .test_point_buy import VALID_BUY

#: The migration that moved the two records out of the log.
MIGRATION = importlib.import_module(
    "characters.migrations.0031_dice_log_cap_and_roll_records"
)

#: The three fields this issue adds, none of them anybody's to set by hand.
RECORD_FIELDS: tuple[str, ...] = (
    "dice_log_lines_dropped",
    "scores_bought",
    "rolled_fields",
)

#: A line a skill check writes, which records neither a buy nor a roll.
CHECK_LINE = dice_log_line(
    SKILL_CHECK_LOG_LABEL.format(skill="stealth"), dice_log_text("2d6", [1, 1], 2)
)


def full_log() -> str:
    """A dice log already at the cap, every line a skill check's."""
    return "\n".join([CHECK_LINE] * MAX_DICE_LOG_LINES)


def unrecorded_scores() -> dict[str, None]:
    """Six attributes nobody has recorded (a Games Master character, #571)."""
    return dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS)


class DiceLogCapTest(BaseTestCase):
    """The log keeps the newest lines and counts the ones it drops."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("cap-player")

    def test_an_append_past_the_cap_drops_the_oldest_lines(self):
        character = create_character(self.player, dice_log=full_log())
        newest = "Appearance: 1d6: [4] = 4"

        services.append_dice_log(character, newest)
        services.append_dice_log(character, newest)

        lines = character.dice_log.splitlines()
        self.assertEqual(len(lines), MAX_DICE_LOG_LINES)
        self.assertEqual(lines[-2:], [newest, newest])
        self.assertEqual(character.dice_log_lines_dropped, 2)

    def test_a_log_under_the_cap_keeps_every_line(self):
        character = create_character(self.player, dice_log=CHECK_LINE)

        services.append_dice_log(character, CHECK_LINE)
        services.append_dice_log(character, "")

        self.assertEqual(character.dice_log, f"{CHECK_LINE}\n{CHECK_LINE}")
        self.assertEqual(character.dice_log_lines_dropped, 0)

    def test_the_append_that_trims_keeps_the_point_buy_hold(self):
        """The buy's line is trimmed away; the player is still held to it."""
        character = create_character(
            self.player, fatigue_roll=None, dice_log="", **unrecorded_scores()
        )
        self.login_as(self.player)
        typed = self.post_json(
            reverse("characters:update_field", args=[character.pk]),
            {"field": "strength", "value": 12},
        )
        self.assertEqual(typed.status_code, 200, typed.content)
        character.refresh_from_db()
        bought_line = character.dice_log
        self.assertTrue(character.scores_bought)
        character.dice_log = full_log()
        character.save()

        rolled = self.client.post(
            reverse("characters:roll_fatigue", args=[character.pk])
        )

        self.assertEqual(rolled.status_code, 200, rolled.content)
        character.refresh_from_db()
        self.assertNotIn(bought_line, character.dice_log)
        self.assertEqual(character.dice_log_lines_dropped, 1)
        self.assertTrue(services.bought_scores(character))
        refused = self.client.post(
            reverse("characters:roll", args=[character.pk, "attributes"])
        )
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], services.bought_not_rolled_reason())

    def test_the_append_that_trims_keeps_the_one_roll_record(self):
        """The height's roll line is trimmed away; the roll stays final."""
        character = create_character(
            self.player, height_roll="", weight_roll="", dice_log=""
        )
        self.login_as(self.player)
        with patch("characters.dice.roll_d6", return_value=3):
            first = self.client.post(
                reverse("characters:roll", args=[character.pk, "height"])
            )
        self.assertEqual(first.status_code, 200, first.content)
        character.refresh_from_db()
        height_line = character.dice_log
        character.dice_log = full_log()
        character.save()

        with patch("characters.dice.roll_d6", return_value=4):
            trimming = self.client.post(
                reverse("characters:roll", args=[character.pk, "weight"])
            )

        self.assertEqual(trimming.status_code, 200, trimming.content)
        character.refresh_from_db()
        self.assertNotIn(height_line, character.dice_log)
        self.assertEqual(character.rolled_fields, ["height_roll", "weight_roll"])
        refused = self.post_json(
            reverse("characters:update_field", args=[character.pk]),
            {"field": "height_roll", "value": "6"},
        )
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(
            refused.json()["error"], services.roll_fixed_reason("height_roll")
        )

    def test_the_attack_saves_the_count_with_the_log(self):
        """The sheet attack saves named fields (views.combat); the count is
        among them, so a trimming swing does not lose it."""
        from .test_attack_endpoint import CHARACTER_DEFAULTS, VALID_ATTACK

        character = create_character(
            self.player,
            equipment=[{"item_id": "saber", "quantity": 1}],
            dice_log=full_log(),
            **CHARACTER_DEFAULTS,
        )
        self.login_as(self.player)

        response = self.post_json(
            reverse("characters:attack", args=[character.pk]), VALID_ATTACK
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("dice_log_lines_dropped", DICE_LOG_FIELDS)
        character.refresh_from_db()
        self.assertEqual(len(character.dice_log.splitlines()), MAX_DICE_LOG_LINES)
        self.assertGreater(character.dice_log_lines_dropped, 0)
        self.assertEqual(
            response.json()["dice_log_dropped_note"],
            character.dice_log_dropped_note,
        )


class RecordWritersTest(BaseTestCase):
    """Each site that writes a buy's or a roll's line writes its record."""

    def test_the_rolled_creation_records_the_three_rolls_and_no_buy(self):
        stats = roll_all_character_stats()
        self.assertEqual(stats["rolled_fields"], list(ROLLED_ONCE_FIELDS))
        self.assertFalse(stats["scores_bought"])

    def test_the_point_buy_creation_records_the_buy_and_the_rolls(self):
        stats = build_point_buy_character_stats(VALID_BUY)
        self.assertEqual(stats["rolled_fields"], list(ROLLED_ONCE_FIELDS))
        self.assertTrue(stats["scores_bought"])

    def test_the_creation_page_saves_both_records(self):
        owner = self.create_user("record-buyer")
        self.login_as(owner)
        self.client.post(
            reverse("characters:create"),
            {"method": "point-buy", "name": "Bought", **VALID_BUY},
        )
        character = Character.objects.get(user=owner)
        self.assertTrue(character.scores_bought)
        self.assertEqual(character.rolled_fields, list(ROLLED_ONCE_FIELDS))

    def test_a_chat_character_whose_origin_is_chosen_records_only_its_rolls(self):
        from gm.models import GMSession
        from gm.roster import start_character

        owner = self.create_user("record-chat")
        session = GMSession.objects.create(user=owner, name="s")
        character = start_character(session, "Wren", name="Wren", origin="City")

        self.assertEqual(character.rolled_fields, ["height_roll", "weight_roll"])
        self.assertFalse(character.scores_bought)

    def test_the_one_roll_fields_are_the_ones_the_rules_fix(self):
        self.assertEqual(set(services.ROLL_FIXED_REASONS), set(ROLLED_ONCE_FIELDS))
        self.assertEqual(set(services.ROLL_LOG_LABELS), set(ROLLED_ONCE_FIELDS))

    def test_nobody_sets_the_records_by_hand(self):
        """Not a player, not a Game Master: the field update refuses all three."""
        for field_name in RECORD_FIELDS:
            with self.subTest(field_name):
                self.assertIs(
                    services.FIELD_RULES[field_name].author, services.FieldAuthor.NOBODY
                )
                self.assertFalse(
                    services.can_set_field(Character(), field_name, is_game_master=True)
                )

    @with_fixed_refusals
    def test_the_record_holds_only_the_one_roll_fields(self):
        """Each refusal is the configured sentence (``[models]``), which a
        Game Master importing a bad file reads."""
        character = create_character(self.create_user("record-bad"))
        words = refusal_words().models
        for bad, reason in (
            (
                ["strength"],
                words.rolled_fields_unknown.format(
                    allowed=", ".join(ROLLED_ONCE_FIELDS), given="strength"
                ),
            ),
            (["location", "location"], words.rolled_fields_repeated),
            ("location", words.rolled_fields_not_list),
        ):
            with self.subTest(bad=bad):
                character.rolled_fields = bad
                with self.assertRaises(ValidationError) as refused:
                    character.full_clean()
                self.assertEqual(
                    refused.exception.message_dict["rolled_fields"], [reason]
                )


class MigrationTest(BaseTestCase):
    """Migration 0031 reads both records off a log, as the code used to."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("migration-player")

    def migrated(self, dice_log: str) -> Character:
        """A character holding only ``dice_log``, as 0031 leaves it."""
        character = create_character(self.player, dice_log=dice_log)
        self.assertEqual(
            (character.scores_bought, character.rolled_fields), (False, [])
        )
        MIGRATION.record_from_logs(apps, None)
        character.refresh_from_db()
        return character

    def test_a_rolled_creation_log_records_the_three_rolls(self):
        character = self.migrated(roll_all_character_stats()["dice_log"])
        self.assertEqual(character.rolled_fields, list(ROLLED_ONCE_FIELDS))
        self.assertFalse(character.scores_bought)

    def test_a_bought_creation_log_records_the_buy(self):
        character = self.migrated(
            build_point_buy_character_stats(VALID_BUY)["dice_log"]
        )
        self.assertTrue(character.scores_bought)
        self.assertTrue(services.bought_scores(character))

    def test_a_score_typed_on_the_sheet_records_the_buy(self):
        typed = f"{point_buy_log_line('strength', 12)} (typed on the sheet)"
        character = self.migrated(f"{CHECK_LINE}\n{typed}")
        self.assertTrue(character.scores_bought)
        self.assertEqual(character.rolled_fields, [])

    def test_an_import_kept_roll_records_that_field(self):
        kept = (
            f"{services.ROLL_LOG_LABELS['weight_roll']}: kept from your character "
            "Bran on import = 3"
        )
        character = self.migrated(kept)
        self.assertEqual(character.rolled_fields, ["weight_roll"])

    def test_a_log_of_checks_records_nothing(self):
        character = self.migrated(CHECK_LINE)
        self.assertEqual(
            (character.scores_bought, character.rolled_fields), (False, [])
        )

    def test_the_frozen_readers_agree_with_the_live_ones(self):
        """The readers 0031 froze are the ones an older file's import uses."""
        typed = f"{point_buy_log_line('dexterity', 9)} (typed on the sheet)"
        for log in (
            roll_all_character_stats()["dice_log"],
            build_point_buy_character_stats(VALID_BUY)["dice_log"],
            f"{CHECK_LINE}\n{typed}",
            CHECK_LINE,
            "",
        ):
            with self.subTest(log=log[:40]):
                records = services.roll_records_in_log(log)
                self.assertEqual(
                    MIGRATION.records_in_log(log),
                    (records.scores_bought, records.rolled_fields),
                )

    def test_going_back_writes_only_what_the_log_no_longer_shows(self):
        """The reverse step's lines: one per record the log has lost, each
        one the frozen reader finds, and none for a log that shows them."""
        step = MIGRATION.Migration.operations[-1]
        self.assertIsInstance(step, RunPython)
        self.assertIs(step.reverse_code, MIGRATION.log_from_records)
        values = {"strength": 12, "height_roll": "5", "location": "Rural"}
        whole = roll_all_character_stats()["dice_log"]
        bought = build_point_buy_character_stats(VALID_BUY)["dice_log"]

        self.assertEqual(
            MIGRATION.missing_lines(whole, False, list(ROLLED_ONCE_FIELDS), values),
            [],
        )
        self.assertEqual(MIGRATION.missing_lines(bought, True, [], values), [])
        self.assertEqual(MIGRATION.missing_lines(CHECK_LINE, False, [], values), [])
        for scores_bought, rolled in (
            (True, []),
            (False, ["location"]),
            (True, ["height_roll", "location"]),
        ):
            with self.subTest(scores_bought=scores_bought, rolled=rolled):
                lines = MIGRATION.missing_lines(
                    CHECK_LINE, scores_bought, rolled, values
                )
                self.assertEqual(len(lines), int(scores_bought) + len(rolled))
                self.assertEqual(
                    MIGRATION.records_in_log("\n".join([CHECK_LINE, *lines])),
                    (scores_bought, rolled),
                )
                for line in lines:
                    note = (
                        MIGRATION.RESTORED_BUY_NOTE
                        if "point-buy = " in line
                        else MIGRATION.RESTORED_ROLL_NOTE
                    )
                    self.assertTrue(line.endswith(note), line)

    def test_a_restored_buy_names_only_the_attributes_holding_a_score(self):
        """No line for an attribute nobody scored, and never ``None``."""
        dexterity_only = MIGRATION.missing_lines(
            CHECK_LINE, True, [], {"strength": None, "dexterity": 9}
        )
        self.assertEqual(len(dexterity_only), 1)
        self.assertTrue(dexterity_only[0].startswith("dexterity: point-buy = 9 "))

        none_left = MIGRATION.missing_lines(CHECK_LINE, True, [], {})
        self.assertEqual(len(none_left), 1)
        self.assertNotIn("None", none_left[0])
        self.assertIn(MIGRATION.NO_SCORE_RECORDED, none_left[0])
        self.assertEqual(MIGRATION.records_in_log(none_left[0]), (True, []))


class ImportedRecordsTest(BaseTestCase):
    """Who may set the records on an import (the #744 class)."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("records-player")
        self.source = create_character(
            self.player,
            name="Bought",
            dice_log=build_point_buy_character_stats(VALID_BUY)["dice_log"],
            scores_bought=True,
            rolled_fields=list(ROLLED_ONCE_FIELDS),
            dice_log_lines_dropped=7,
        )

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

    def test_the_export_carries_the_records(self):
        data = self.exported()["data"]
        for field_name in RECORD_FIELDS:
            with self.subTest(field_name):
                self.assertIn(field_name, EXPORTABLE_FIELDS)
                self.assertEqual(data[field_name], getattr(self.source, field_name))

    def test_a_players_import_sets_none_of_them(self):
        """Another player's file, stating every record: none comes in."""
        self.assertFalse(set(RECORD_FIELDS) & PLAYER_KEPT_FIELDS)
        self.login_as(self.create_user("records-stranger"))

        copy = self.import_file(self.exported())

        self.assertEqual(
            (copy.scores_bought, copy.rolled_fields, copy.dice_log_lines_dropped),
            (False, [], 0),
        )
        self.assertEqual(copy.dice_log, "")
        for field_name in RECORD_FIELDS:
            self.assertNotIn(field_name.replace("_", " "), copy.import_notice)

    def test_a_players_own_copy_records_only_what_its_source_holds(self):
        """A file claiming no buy and no roll changes nothing either: the
        player's copy of their own character records the rolls its source
        holds (``_unchosen_faces``) and a fresh character's buy, never what
        the file says."""
        payload = self.exported()
        payload["data"].update(scores_bought=False, rolled_fields=[])
        self.login_as(self.player)

        copy = self.import_file(payload)

        self.assertFalse(copy.scores_bought)
        self.assertEqual(copy.rolled_fields, list(ROLLED_ONCE_FIELDS))

    def test_a_players_file_naming_records_it_has_not_earned_sets_none(self):
        payload = self.exported()
        payload["data"]["rolled_fields"] = ["height_roll"]
        payload["data"]["location"] = "City"
        payload["data"]["height_roll"] = "5"
        payload["data"]["weight_roll"] = "2"
        self.login_as(self.player)

        copy = self.import_file(payload)

        self.assertEqual(copy.rolled_fields, [])

    def test_a_game_masters_import_keeps_them_as_written(self):
        payload = self.exported()
        payload["data"].update(rolled_fields=["location"], dice_log_lines_dropped=4)
        self.login_as(self.create_dm("records-gm"))

        copy = self.import_file(payload)

        self.assertEqual(
            (copy.scores_bought, copy.rolled_fields, copy.dice_log_lines_dropped),
            (True, ["location"], 4),
        )

    def test_a_game_masters_import_of_an_older_file_reads_its_log(self):
        """A file exported before #157 has only the log: the records are read
        off it, as 0031 read the stored characters'."""
        payload = self.exported()
        for field_name in RECORD_FIELDS:
            del payload["data"][field_name]
        self.login_as(self.create_dm("records-older-gm"))

        copy = self.import_file(payload)

        self.assertTrue(copy.scores_bought)
        self.assertEqual(copy.rolled_fields, list(ROLLED_ONCE_FIELDS))
        self.assertEqual(copy.dice_log_lines_dropped, 0)


class DroppedLinesShownTest(BaseTestCase):
    """The sheet says when the cap has dropped earlier rolls (configured)."""

    def setUp(self):
        super().setUp()
        self.player = self.create_user("dropped-player")
        self.login_as(self.player)

    def dropped_paragraph(self, character: Character) -> re.Match:
        """The sheet's paragraph above the dice log, which it always renders."""
        page = self.client.get(
            reverse("characters:edit", args=[character.pk])
        ).content.decode()
        found = re.search(r'<p id="dice-log-dropped"[^>]*>([^<]*)</p>', page)
        assert found is not None, "the sheet renders no dropped-lines paragraph"
        return found

    @with_fixed_refusals
    def test_a_trimmed_log_says_so_in_the_configured_sentence(self):
        character = create_character(
            self.player, dice_log=CHECK_LINE, dice_log_lines_dropped=7
        )
        expected = refusal_words().sheet.dice_log_dropped.format(
            kept=MAX_DICE_LOG_LINES, dropped=7
        )
        self.assertEqual(character.dice_log_dropped_note, expected)
        self.assertIn("7", expected)

        found = self.dropped_paragraph(character)

        self.assertNotIn("hidden", found.group(0))
        self.assertEqual(found.group(1), escape(expected))
        self.assertIn(expected, generate_character_markdown(character))
        self.assertEqual(
            sheet_repaint(character, self.player)["dice_log_dropped_note"], expected
        )

    def test_a_whole_log_says_nothing(self):
        character = create_character(self.player, dice_log=CHECK_LINE)

        found = self.dropped_paragraph(character)

        self.assertIn("hidden", found.group(0))
        self.assertEqual(found.group(1), "")
        self.assertEqual(
            sheet_repaint(character, self.player)["dice_log_dropped_note"], ""
        )


#: The migrations either side of the records leaving the log (issue #157).
BEFORE_ROLL_RECORDS = "0030_schools_the_roll_no_longer_names"
WITH_ROLL_RECORDS = "0031_dice_log_cap_and_roll_records"

#: How many lines the stored long log holds: well past the cap, which the
#: migration does not apply (only an append trims).
LONG_LOG_LINES = MAX_DICE_LOG_LINES * 3


class MigrationRunTest(TransactionTestCase):
    """Migration 0031 run forwards and back on stored characters with logs
    far past the cap, whose oldest lines hold a buy and the rolls."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        """Run the characters app to ``target`` and return its project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("characters", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self):
        """Leave the database where the rest of the suite expects it."""
        self.migrate_to(WITH_ROLL_RECORDS)
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        newest = executor.loader.graph.leaf_nodes("characters")
        self.migrate_to(newest[0][1])
        super().tearDown()

    def test_long_logs_keep_their_records_both_ways(self):
        before = self.migrate_to(BEFORE_ROLL_RECORDS)
        user_then = before.apps.get_model(settings.AUTH_USER_MODEL)
        character_then = before.apps.get_model("characters", "Character")
        owner = user_then.objects.create(username="long-log-owner")
        checks = "\n".join([CHECK_LINE] * LONG_LOG_LINES)
        bought_log = "\n".join(
            [
                *build_point_buy_character_stats(VALID_BUY)["dice_log"].splitlines(),
                checks,
            ]
        )
        rolled_log = "\n".join(
            [*roll_all_character_stats()["dice_log"].splitlines(), checks]
        )
        logs = {"bought": bought_log, "rolled": rolled_log, "checks": checks}
        for name, log in logs.items():
            character_then.objects.create(user=owner, name=name, dice_log=log)

        after = self.migrate_to(WITH_ROLL_RECORDS)
        character_after = after.apps.get_model("characters", "Character")
        records = {
            character.name: (
                character.scores_bought,
                character.rolled_fields,
                character.dice_log_lines_dropped,
                character.dice_log,
            )
            for character in character_after.objects.all()
        }
        self.assertEqual(
            records,
            {
                "bought": (True, list(ROLLED_ONCE_FIELDS), 0, bought_log),
                "rolled": (False, list(ROLLED_ONCE_FIELDS), 0, rolled_log),
                "checks": (False, [], 0, checks),
            },
        )

        rolled_back = self.migrate_to(BEFORE_ROLL_RECORDS)
        character_back = rolled_back.apps.get_model("characters", "Character")
        self.assertEqual(
            {
                character.name: character.dice_log
                for character in character_back.objects.all()
            },
            logs,
        )
        self.assertNotIn(
            "scores_bought",
            {field.name for field in character_back._meta.get_fields()},
        )

    def test_going_back_writes_the_lines_a_trimmed_log_lost(self):
        """The cap has dropped the buy's and the rolls' lines; going back to
        the code that reads them out of the log writes them back, so a player
        is still held to the buy and to each roll."""
        self.migrate_to(BEFORE_ROLL_RECORDS)
        after = self.migrate_to(WITH_ROLL_RECORDS)
        user_after = after.apps.get_model(settings.AUTH_USER_MODEL)
        character_after = after.apps.get_model("characters", "Character")
        owner = user_after.objects.create(username="trimmed-log-owner")
        trimmed = full_log()
        character_after.objects.create(
            user=owner,
            name="trimmed",
            dice_log=trimmed,
            strength=12,
            height_roll="5",
            weight_roll="3",
            location="Rural",
            scores_bought=True,
            rolled_fields=list(ROLLED_ONCE_FIELDS),
        )
        whole = roll_all_character_stats()["dice_log"]
        character_after.objects.create(
            user=owner,
            name="whole",
            dice_log=whole,
            rolled_fields=list(ROLLED_ONCE_FIELDS),
        )
        character_after.objects.create(user=owner, name="unheld", dice_log=trimmed)
        # A score typed on the sheet, not strength: the buy is restored under
        # the attribute that holds it, and nothing under strength.
        character_after.objects.create(
            user=owner,
            name="typed",
            dice_log=trimmed,
            wisdom=11,
            scores_bought=True,
        )

        rolled_back = self.migrate_to(BEFORE_ROLL_RECORDS)
        logs = {
            character.name: character.dice_log
            for character in rolled_back.apps.get_model(
                "characters", "Character"
            ).objects.all()
        }

        self.assertEqual(
            MIGRATION.records_in_log(logs["trimmed"]),
            (True, list(ROLLED_ONCE_FIELDS)),
        )
        records = services.roll_records_in_log(logs["trimmed"])
        self.assertEqual(
            (records.scores_bought, records.rolled_fields),
            (True, list(ROLLED_ONCE_FIELDS)),
        )
        self.assertTrue(logs["trimmed"].startswith(trimmed))
        written_back = logs["trimmed"].splitlines()[MAX_DICE_LOG_LINES:]
        self.assertEqual(len(written_back), 4)
        self.assertTrue(written_back[0].startswith("strength: point-buy = 12 "))
        typed_back = logs["typed"].splitlines()[MAX_DICE_LOG_LINES:]
        self.assertEqual(len(typed_back), 1)
        self.assertTrue(typed_back[0].startswith("wisdom: point-buy = 11 "))
        self.assertEqual(MIGRATION.records_in_log(logs["typed"]), (True, []))
        self.assertEqual(
            {"whole": whole, "unheld": trimmed},
            {name: logs[name] for name in ("whole", "unheld")},
        )
