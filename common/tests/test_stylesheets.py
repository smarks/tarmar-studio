"""The sheets are read one way, by :mod:`common.stylesheets` (#280, #292).

The contrast audit and the CSS source tests each kept a reader of their own,
and the comment pattern was written out five times, so the two could disagree
about the same sheet: the audit's flat rule pattern read a keyframe's stops as
selectors and lost the rule after an ``@import``, which the tests' reader did
not.
"""

from pathlib import Path

from django.test import SimpleTestCase

from common import css_contrast, stylesheets
from common.css_contrast import _rules
from common.stylesheets import rule_bodies, rules_in_context, without_comments
from common.tests.css_source import ROOT

#: The comment pattern as source writes it, put together here so this file
#: is not a copy of it.
COMMENT_PATTERN = "/" + "\\*.*?\\*" + "/"

#: A rule's body pulled out of a sheet by regex, as source writes it, plain
#: and doubled for an f-string, for any or at least one character; put
#: together here so this file is no copy of them.
RULE_BODY_PATTERNS = tuple(
    "[^" + excluded + "]" + repeat
    for excluded in ("}", "{}", "}}", "{{}}")
    for repeat in ("*", "+")
)

#: Where the pattern may be written: the one reader.
READER = ROOT / "common" / "stylesheets.py"

#: Folders that hold no source of the site's own.
NOT_SOURCE = {".venv", "node_modules", ".git", "staticfiles"}


def python_sources() -> list[Path]:
    """Every Python file of the site's own."""
    return [
        path
        for path in ROOT.rglob("*.py")
        if not NOT_SOURCE & set(path.relative_to(ROOT).parts)
    ]


class OneReaderTest(SimpleTestCase):
    def test_the_comment_pattern_is_written_only_in_the_reader(self):
        sources = python_sources()
        self.assertIn(READER, sources)
        copies = [
            str(path.relative_to(ROOT))
            for path in sources
            if COMMENT_PATTERN in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(copies, [str(READER.relative_to(ROOT))])

    def test_no_source_pulls_a_rule_out_of_a_sheet_by_regex(self):
        # A regex for a rule's body reads past a comment and a nested block;
        # rule_bodies reads the sheet as the audit does (#280).
        copies = sorted(
            str(path.relative_to(ROOT))
            for path in python_sources()
            if any(
                pattern in path.read_text(encoding="utf-8")
                for pattern in RULE_BODY_PATTERNS
            )
        )
        self.assertEqual(copies, [])

    def test_it_strips_a_comment_the_shortest_way(self):
        self.assertEqual(without_comments("a/* x */b/* y */c"), "abc")


class TheAuditReadsRulesAsTheTestsDoTest(SimpleTestCase):
    def test_a_keyframes_stops_are_no_selectors(self):
        sheet = (
            "@keyframes dots { 0%, 20% { content: '.'; } 40% { content: '..'; } }\n"
            ".a { color: #111 }\n"
        )
        self.assertEqual(list(_rules(sheet)), [(".a", {"color": "#111"})])

    def test_the_rule_after_an_import_is_read(self):
        sheet = '@import url("x.css");\n.a { color: #111 }\n'
        self.assertEqual(list(_rules(sheet)), [(".a", {"color": "#111"})])

    def test_a_conditional_rule_is_left_to_its_layer(self):
        sheet = "@media (max-width: 600px) { .a { color: #111 } }\n.b { color: #222 }"
        self.assertEqual(list(_rules(sheet)), [(".b", {"color": "#222"})])

    def test_a_comma_inside_a_bracket_keeps_its_selector_whole(self):
        sheet = ".x, :is(.a, .b) .c { color: #111 }"
        self.assertEqual(
            list(_rules(sheet)),
            [(".x", {"color": "#111"}), (":is(.a, .b) .c", {"color": "#111"})],
        )

    def test_the_audit_walks_a_selector_with_the_reader_s_own_walk(self):
        """One walk of a selector's top level, not a copy in each (#163)."""
        self.assertIs(
            css_contrast.top_level_characters, stylesheets.top_level_characters
        )
        self.assertIs(css_contrast.compounds, stylesheets.compounds)


class RuleBodiesTest(SimpleTestCase):
    def test_it_finds_a_selector_in_a_list_in_a_conditional_block_and_alone(self):
        sheet = (
            "/* .a { color: #000 } */\n"
            ".b, .a { color: #111 }\n"
            "@media (max-width: 600px) { .a { color: #222 } }\n"
            ".a:hover { color: #333 }\n"
        )
        self.assertEqual(rule_bodies(sheet, ".a"), [" color: #111 ", " color: #222 "])

    def test_the_selector_is_spaced_as_the_sheet_s_are(self):
        sheet = ".list\n  .item { color: #111 }"
        self.assertEqual(rule_bodies(sheet, ".list  .item"), [" color: #111 "])


class RulesInContextTest(SimpleTestCase):
    def test_a_comma_inside_a_bracket_parts_no_selectors(self):
        sheet = (
            ".x, :is(.a, .b) .c { color: #111 }\n"
            '@media print { [title="a, b"], .d:not(.e, .f) { color: #222 } }\n'
        )
        self.assertEqual(
            [
                (context, selector)
                for context, selector, _body in rules_in_context(sheet)
            ],
            [
                ("", ".x"),
                ("", ":is(.a, .b) .c"),
                ("@media print", '[title="a, b"]'),
                ("@media print", ".d:not(.e, .f)"),
            ],
        )
        self.assertEqual(rule_bodies(sheet, ".b) .c"), [])
