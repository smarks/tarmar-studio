"""The dashboard's words are configuration, not code (issue #427).

Every sentence the expedition pages show is read from
``config/expeditions.toml`` (``settings.EXPEDITIONS_WORDING``). The shipped
file is Spencer's to edit, so these tests pin none of its sentences: they run
under fixed words in which each sentence is its own table and key.
"""

import tomllib
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase
from django.urls import reverse

from common.tests.refusal_scan import literal_refusals
from common.wording import fixed_wording
from expeditions.wording import (
    BEFORE_FIRST,
    DEFAULT_ADD_SEARCH_RESULTS,
    ExpeditionsWording,
    load_expeditions_wording,
    of_turn,
    positive_search_size,
    words,
)

from .helpers import ExpeditionTestCase, with_fixed_wording

ROOT = Path(settings.BASE_DIR)
SHIPPED = ROOT / "config" / "expeditions.toml"


class ShippedWordingTest(SimpleTestCase):
    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self):
        load_expeditions_wording(SHIPPED)
        self.assertEqual(
            load_expeditions_wording(settings.EXPEDITIONS_WORDING_FILE),
            settings.EXPEDITIONS_WORDING,
        )
        self.assertIs(words(), settings.EXPEDITIONS_WORDING)

    def write(self, tables: dict) -> Path:
        """A wording file holding ``tables``, in a folder the test removes."""
        import tempfile

        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in folder.iterdir()])
        path = folder / "expeditions.toml"
        lines = []
        for table, sentences in tables.items():
            lines.append(f"[{table}]")
            lines.extend(f"{key} = {value!r}" for key, value in sentences.items())
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def shipped_tables(self) -> dict:
        return tomllib.loads(SHIPPED.read_text(encoding="utf-8"))

    def test_a_missing_key_stops_the_server(self):
        tables = self.shipped_tables()
        del tables["log"]["pools"]
        with self.assertRaises(ImproperlyConfigured):
            load_expeditions_wording(self.write(tables))

    def test_an_unknown_key_and_a_stray_name_stop_the_server(self):
        unknown = self.shipped_tables()
        unknown["log"]["surprise"] = "A line nobody reads"
        stray = self.shipped_tables()
        stray["log"]["member_added"] = "{name} joined on {day}"
        for tables in (unknown, stray):
            with self.assertRaises(ImproperlyConfigured):
                load_expeditions_wording(self.write(tables))


class BeforeTheFirstTurnTest(SimpleTestCase):
    def test_every_sentence_about_a_turn_has_one_for_before_the_first(self):
        """But the line of a turn begun, which is never turn 0's."""
        tables = tomllib.loads(SHIPPED.read_text(encoding="utf-8"))
        without = [
            f"{table}.{key}"
            for table, sentences in tables.items()
            for key, said in sentences.items()
            if isinstance(said, str)
            and "{turn}" in said
            and key + BEFORE_FIRST not in sentences
        ]
        self.assertEqual(without, ["log.turn"])

    def test_it_is_said_of_turn_0_and_of_no_other(self):
        said = words().log
        self.assertEqual(
            of_turn(said, "combat_ended", 0), said.combat_ended_before_first
        )
        self.assertEqual(
            of_turn(said, "combat_ended", 2), said.combat_ended.format(turn=2)
        )


class SearchSizeTest(SimpleTestCase):
    def test_unset_or_empty_is_the_default(self):
        for raw in (None, "", "  "):
            self.assertEqual(positive_search_size(raw), DEFAULT_ADD_SEARCH_RESULTS)
        self.assertEqual(
            settings.EXPEDITION_ADD_SEARCH_RESULTS, DEFAULT_ADD_SEARCH_RESULTS
        )

    def test_a_whole_number_above_nothing_is_taken(self):
        self.assertEqual(positive_search_size("12"), 12)
        self.assertEqual(positive_search_size(" 3 "), 3)

    def test_anything_else_stops_the_server_as_the_settings_load(self):
        for raw in ("0", "-4", "eight", "2.5"):
            with self.subTest(raw=raw), self.assertRaises(ImproperlyConfigured):
                positive_search_size(raw)


class NothingWrittenInCodeTest(SimpleTestCase):
    def test_no_refusal_is_a_literal(self):
        for module in ("views.py", "services.py", "days.py"):
            with self.subTest(module=module):
                self.assertEqual(
                    literal_refusals(
                        ROOT / "expeditions" / module,
                        {"ExpeditionRefusal", "PermissionDenied", "_json_error"},
                    ),
                    [],
                )


@with_fixed_wording
class ThePagesFollowTheConfigurationTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_the_list_the_form_and_the_dashboard_use_the_configured_words(self):
        fixed = fixed_wording(ExpeditionsWording)
        pages = {
            reverse("expeditions:list"): (
                fixed.list_page.title,
                fixed.list_page.new_button,
                fixed.list_page.under_way,
            ),
            reverse("expeditions:create"): (
                fixed.create_page.title,
                fixed.create_page.name_note,
                fixed.create_page.new_party_option,
                fixed.create_page.submit,
            ),
            self.url("dashboard"): (
                fixed.dashboard.party_heading,
                fixed.dashboard.log_heading,
                fixed.dashboard.end_button,
                fixed.party_panel.set_pools_summary,
                fixed.party_panel.add_heading,
                fixed.log.started,
            ),
        }
        for url, sentences in pages.items():
            content = self.client.get(url).content.decode()
            for sentence in sentences:
                with self.subTest(url=url, sentence=sentence):
                    self.assertIn(sentence.split(" {")[0], content)

    def test_the_menu_is_named_by_the_list_page_s_title(self):
        content = self.client.get(reverse("home")).content.decode()
        self.assertIn("list_page.title", content)

    def test_a_player_is_refused_in_the_configured_words(self):
        self.switch_to(self.player)
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": 1}
        )
        self.assertEqual(
            response.json()["error"],
            fixed_wording(ExpeditionsWording).refusals.game_master_only,
        )
