"""The server reads a closing list as the chat page does (issues #341, #357).

A numbered list that closes a GM reply is a menu: the chat page offers its
items as buttons, and the server adds the line saying they are not the only
choices. ``offers_a_menu`` used to count numbered items anywhere in a reply,
so an inventory in the middle of one gained the line though the page showed
no choices. The server now has one reading of a closing list, and it and the
page's ``parseChoicePrompt`` are held to one table of cases that Jest reads
too: ``static/js/__tests__/fixtures/closing-list-cases.json``.
"""

import json
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from gm.open_choices import OpenChoices
from gm.turn_engine.narration import (
    _LINE_SPACE,
    SPACE_CHARACTERS,
    _above_closing_menu,
    closing_list_items,
    offers_a_menu,
    with_open_choices,
)

CASES_PATH = (
    Path(settings.BASE_DIR) / "static/js/__tests__/fixtures/closing-list-cases.json"
)
TABLE = json.loads(CASES_PATH.read_text(encoding="utf-8"))
#: The table's own words for an open list, as the page is sent them.
TABLE_WORDS = OpenChoices(line=TABLE["open_line"], phrases=tuple(TABLE["open_phrases"]))
CHAT_JS = Path(settings.BASE_DIR) / "static/js/chat.js"


@override_settings(GM_OPEN_CHOICES=TABLE_WORDS)
class ClosingListTableTest(SimpleTestCase):
    """Every reading of a closing list on the server agrees with the table."""

    def test_the_table_has_cases_of_each_kind(self):
        items = [case["items"] for case in TABLE["cases"]]
        self.assertTrue(any(items))
        self.assertFalse(all(items))

    def test_the_page_spells_out_the_same_whitespace(self):
        """Python's ``\\s`` and JavaScript's differ, so both spell one set out."""
        declared = re.search(
            r"^const CHOICE_LINE_SPACE = String\.raw`([^`]*)`;$",
            CHAT_JS.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        assert declared is not None
        self.assertEqual(declared[1], _LINE_SPACE)

    def test_the_trimmed_characters_are_the_class_expanded(self):
        """``str.strip`` takes characters, not a class, so the class is
        expanded once: the line feed, JavaScript's whitespace, and nothing
        Python's ``\\s`` adds."""
        self.assertEqual(
            SPACE_CHARACTERS,
            "\t\n\v\f\r \u00a0\u1680"
            + "".join(map(chr, range(0x2000, 0x200B)))
            + "\u2028\u2029\u202f\u205f\u3000\ufeff",
        )

    def test_the_items_are_the_tables(self):
        for case in TABLE["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(closing_list_items(case["reply"]), case["items"])

    def test_a_menu_is_offered_only_where_a_list_closes_the_reply(self):
        for case in TABLE["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(offers_a_menu(case["reply"]), bool(case["items"]))

    def test_the_figure_line_goes_above_the_same_list(self):
        for case in TABLE["cases"]:
            with self.subTest(case["name"]):
                _above, menu = _above_closing_menu(case["reply"])
                self.assertEqual(bool(menu), bool(case["items"]))

    def test_the_open_line_is_added_only_after_a_closing_list(self):
        for case in TABLE["cases"]:
            reply = case["reply"]
            with self.subTest(case["name"]):
                already_open = TABLE_WORDS.says_choices_are_open(reply)
                # Trimmed of the page's whitespace, not Python's: a
                # next-line character that ends an item is its text.
                trimmed = reply.rstrip(SPACE_CHARACTERS)
                expected = (
                    f"{trimmed}\n\n{TABLE_WORDS.line}"
                    if case["items"] and not already_open
                    else reply
                )
                self.assertEqual(with_open_choices(reply), expected)
