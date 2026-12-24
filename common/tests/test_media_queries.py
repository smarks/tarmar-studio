"""Every media query on the site measures the window in em, never in px.

A media query in em reads the browser's own text size: with the text set
large, the window is narrow (or short) for it sooner, and the phone layout
takes over before the page runs past the window (issue #377). One in px
keeps the wide layout under text that no longer fits it. The sweep for #377
found them in sheets, in templates' own ``<style>`` blocks and in a script's
``matchMedia``, so this reads all three, and the scripts a template holds
inline as well as the site's script files.
"""

import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from django.test import SimpleTestCase

from common.stylesheets import CSS_DIRECTORY, without_comments
from common.tests.css_source import ROOT, TEMPLATE_ROOTS

SCRIPT_DIRECTORY = ROOT / "static" / "js"

#: A width or height feature measured in px, in either syntax:
#: ``(max-width: 480px)`` or ``(480px <= width)`` / ``(width > 480px)``.
_FEATURE_IN_PX = re.compile(
    r"\(\s*(?:(?:min|max)-)?(?:device-)?(?:width|height)\s*(?::|[<>]=?|=)"
    r"[^)]*?[0-9.]+px"
    r"|\(\s*[0-9.]+px\s*[<>]=?\s*(?:width|height)",
    re.IGNORECASE,
)

#: Where a sheet or a template's ``<style>`` holds a query: an ``@media``
#: prelude, the media list after an ``@import``, or a ``media`` attribute on
#: a ``<link>`` or ``<source>`` in either quote.
_MEDIA_QUERY = re.compile(
    r"@media\b(?P<media>[^{;]*)"
    r"|@import\b(?P<imported>[^;]*)"
    r"|\bmedia\s*=\s*(?:\"(?P<double>[^\"]*)\"|'(?P<single>[^']*)')",
    re.IGNORECASE,
)

#: A script a template holds inline, from its opening tag to its closing one.
_INLINE_SCRIPT = re.compile(
    r"<script\b[^>]*>(?P<body>.*?)</script\b[^>]*>", re.IGNORECASE | re.DOTALL
)


def _queries(text: str) -> Iterator[tuple[int, str]]:
    """Each media query in ``text``, with the line it starts on."""
    for found in _MEDIA_QUERY.finditer(text):
        query = next(part for part in found.groups() if part is not None)
        yield text.count("\n", 0, found.start()) + 1, query.strip()


def _script_lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line of the scripts a template holds inline, numbered in it."""
    for found in _INLINE_SCRIPT.finditer(text):
        first = text.count("\n", 0, found.start("body")) + 1
        for offset, line in enumerate(found["body"].splitlines()):
            yield first + offset, line


def _lines_in_px(lines: Iterable[tuple[int, str]]) -> Iterator[tuple[int, str]]:
    """The script lines that measure the window in px, as ``matchMedia`` does."""
    for number, line in lines:
        if _FEATURE_IN_PX.search(line):
            yield number, line.strip()


def _scripts() -> Iterator[Path]:
    """The site's own scripts: none of the minified libraries, no tests."""
    for path in sorted(SCRIPT_DIRECTORY.glob("*.js")):
        if not path.name.endswith(".min.js"):
            yield path


def _queries_in_px() -> list[str]:
    """Every query in px in the site's sheets, templates and scripts."""
    found: list[str] = []
    marked_up = [
        *sorted(CSS_DIRECTORY.glob("*.css")),
        *(path for root in TEMPLATE_ROOTS for path in sorted(root.rglob("*.html"))),
    ]
    for path in marked_up:
        text = path.read_text()
        for line, query in _queries(without_comments(text, keep_lines=True)):
            if _FEATURE_IN_PX.search(query):
                found.append(f"{path.relative_to(ROOT)}:{line}: {query}")
        if path.suffix == ".html":
            for number, line in _lines_in_px(_script_lines(text)):
                found.append(f"{path.relative_to(ROOT)}:{number}: {line}")
    for path in _scripts():
        numbered = enumerate(path.read_text().splitlines(), start=1)
        for number, line in _lines_in_px(numbered):
            found.append(f"{path.relative_to(ROOT)}:{number}: {line}")
    return found


class MediaQueriesInEmTest(SimpleTestCase):
    def test_no_query_measures_the_window_in_px(self):
        self.assertEqual(_queries_in_px(), [])

    def test_the_sweep_reads_every_kind_of_source(self):
        self.assertTrue(any(CSS_DIRECTORY.glob("*.css")))
        self.assertTrue(
            any(path for root in TEMPLATE_ROOTS for path in root.rglob("*.html"))
        )
        self.assertTrue(any(_scripts()))

    def test_a_query_in_px_is_found_in_either_syntax(self):
        in_px = (
            "(max-width: 480px)",
            "screen and (min-width:900px)",
            "(orientation: landscape) and (max-height: 500px)",
            "(max-width: 30em), (max-height: 640px)",
            "(width > 40.5px)",
            "(480px <= width)",
            "(MAX-WIDTH: 480PX)",
        )
        for query in in_px:
            with self.subTest(query):
                self.assertIsNotNone(_FEATURE_IN_PX.search(query))

    def test_a_query_in_em_or_on_something_else_is_not(self):
        not_in_px = (
            "(max-width: 30em)",
            "(width <= 40em)",
            "(pointer: coarse)",
            "(prefers-reduced-motion: reduce)",
            "(orientation: landscape) and (max-height: 31.25em)",
            "print",
        )
        for query in not_in_px:
            with self.subTest(query):
                self.assertIsNone(_FEATURE_IN_PX.search(query))

    def test_queries_are_found_in_sheets_and_in_attributes(self):
        text = (
            "a { color: red; }\n@media (max-width: 30em) { a { color: blue; } }\n"
            '<link rel="stylesheet" media="(min-width: 40em)" href="x.css">'
        )
        self.assertEqual(
            list(_queries(text)), [(2, "(max-width: 30em)"), (3, "(min-width: 40em)")]
        )

    def test_a_media_attribute_in_single_quotes_is_read(self):
        text = "<source media='(max-width: 480px)' srcset=\"a.png\">"
        self.assertEqual(list(_queries(text)), [(1, "(max-width: 480px)")])

    def test_the_media_list_of_an_import_is_read(self):
        text = 'a { color: red; }\n@import url("x.css") screen and (max-width: 480px);'
        ((line, query),) = _queries(text)
        self.assertEqual(line, 2)
        self.assertIsNotNone(_FEATURE_IN_PX.search(query))

    def test_a_template_s_inline_script_is_read(self):
        text = (
            "<p>(max-width: 480px) in prose is no query</p>\n"
            "<script>\nconst narrow = matchMedia('(max-width: 480px)');\n</script>\n"
            '<script type="module">\nmatchMedia("(min-width: 40em)");\n</script>'
        )
        self.assertEqual(
            list(_lines_in_px(_script_lines(text))),
            [(3, "const narrow = matchMedia('(max-width: 480px)');")],
        )
