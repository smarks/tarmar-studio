"""The stacked-card table layout on phones is defined once (#338 item 15).

The users list and the character list each carried the same ~40-line media
block that turns a table into labelled cards. It lives in base.css as
``table.table-stack`` now; these tests keep a page sheet from growing a copy.
"""

from django.test import SimpleTestCase

from common.stylesheets import (
    rule_bodies,
    stylesheet,
    stylesheet_names,
    without_comments,
)
from common.tests.css_source import ROOT

# reference.css stacks rendered markdown tables at its own breakpoint with a
# different card (a fixed label column, zebra rows), so it is not a copy.
OWN_STACKED_LAYOUT = {"reference.css"}


class TableStackTest(SimpleTestCase):
    def test_base_defines_the_stacked_card_layout(self):
        base = without_comments(stylesheet("base.css"))

        self.assertIn("table.table-stack td[data-label]::before", base)
        self.assertIn("table.table-stack thead", base)

    def test_no_other_page_sheet_labels_cells_from_data_label(self):
        names = stylesheet_names()
        self.assertGreater(len(names), 10)
        for name in names:
            if name == "base.css" or name in OWN_STACKED_LAYOUT:
                continue
            with self.subTest(sheet=name):
                self.assertNotIn("attr(data-label)", without_comments(stylesheet(name)))

    def test_the_stacked_tables_ask_for_it(self):
        for template, table_class in (
            ("accounts/templates/accounts/users_list.html", "users-table"),
            ("characters/templates/characters/character_list.html", "character-table"),
            ("battle/templates/battle/battle_list.html", "battle-table"),
        ):
            with self.subTest(template=template):
                self.assertIn(
                    f'<table class="{table_class} table-stack">',
                    (ROOT / template).read_text(),
                )

    def test_a_table_wrapper_is_positioned(self):
        # An unpositioned scroller is not the containing block of a .sr-only
        # span (absolute) in its last column, which then hangs off the page's
        # right edge and widens the document (#62, #233).
        bodies = rule_bodies(stylesheet("base.css"), ".table-wrap")

        self.assertTrue(bodies, "base.css defines no .table-wrap rule")
        self.assertIn("position: relative", bodies[0])
