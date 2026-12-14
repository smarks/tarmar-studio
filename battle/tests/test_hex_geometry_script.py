"""Every page that loads battle.js loads hex-geometry.js before it (#339).

battle.js reads the arena's geometry from ``hexGeometry`` as it starts, so a
page that loads it first, or not at all, draws no arena. Neither script may
be deferred or async: either would let battle.js run before the geometry it
reads, or after the page's own scripts that call it.
"""

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from django.template.base import Lexer, TokenType
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]

#: The pages known to load battle.js; the sweep below must find each of them.
BATTLE_PAGES = (
    "battle/templates/battle/battle_detail.html",
    "gm/templates/gm/chat.html",
)

HEX_GEOMETRY_SCRIPT = "js/hex-geometry.js"
BATTLE_SCRIPT = "js/battle.js"

#: The Django block tags that open and close a comment block, whose text is
#: prose about the page (it may mention ``<style>`` or ``<script>``), not HTML.
COMMENT_OPEN = "comment"
COMMENT_CLOSE = "endcomment"

#: The tag and attribute names, as HTMLParser hands them over (lower case).
SCRIPT_TAG = "script"
SOURCE_ATTRIBUTE = "src"
#: The attributes that stop a script running in document order.
OUT_OF_ORDER_ATTRIBUTES = frozenset({"defer", "async"})
#: A ``src`` value naming a static file: ``{% static 'path' %}``, either quotes.
STATIC_SOURCE = re.compile(r"""\{%\s*static\s+["']([^"']+)["']\s*%\}""")


@dataclass(frozen=True)
class ScriptTag:
    """One ``<script src>`` tag: the static path it loads, and how."""

    source: str
    out_of_order: bool


class _StaticScripts(HTMLParser):
    """Collects the ``<script>`` tags whose ``src`` is a ``{% static %}`` path.

    The HTML is read by the standard library's parser rather than a pattern,
    so tag and attribute case, attribute order and quoting are the parser's
    business; only the ``src`` value is matched, for the template tag in it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[ScriptTag] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != SCRIPT_TAG:
            return
        names = {name for name, _value in attrs}
        for name, value in attrs:
            source = (
                STATIC_SOURCE.fullmatch(value.strip())
                if name == SOURCE_ATTRIBUTE and value
                else None
            )
            if source:
                self.scripts.append(
                    ScriptTag(
                        source=source.group(1),
                        out_of_order=bool(names & OUT_OF_ORDER_ATTRIBUTES),
                    )
                )


def _without_comments(text: str) -> str:
    """``text`` with its Django comments taken out, every other tag kept.

    Read by Django's own template lexer, so a ``{% comment %}`` block or a
    ``{# #}`` note that talks about markup never reaches the HTML parser.
    """
    kept = []
    in_comment = False
    for token in Lexer(text).tokenize():
        if token.token_type == TokenType.BLOCK and token.contents.split()[0] in (
            COMMENT_OPEN,
            COMMENT_CLOSE,
        ):
            in_comment = token.contents.split()[0] == COMMENT_OPEN
        elif in_comment or token.token_type == TokenType.COMMENT:
            continue
        elif token.token_type == TokenType.BLOCK:
            kept.append(f"{{% {token.contents} %}}")
        elif token.token_type == TokenType.VAR:
            kept.append(f"{{{{ {token.contents} }}}}")
        else:
            kept.append(token.contents)
    return "".join(kept)


def _scripts_in(text: str) -> list[ScriptTag]:
    """The static scripts the ``<script>`` tags in ``text`` load, in order."""
    parser = _StaticScripts()
    parser.feed(_without_comments(text))
    parser.close()
    return parser.scripts


def _battle_pages() -> dict[str, list[ScriptTag]]:
    """Each template that loads battle.js, by its path, with its scripts."""
    pages = {}
    for pattern in ("templates/**/*.html", "*/templates/**/*.html"):
        for template in ROOT.glob(pattern):
            scripts = _scripts_in(template.read_text())
            if BATTLE_SCRIPT in [script.source for script in scripts]:
                pages[str(template.relative_to(ROOT))] = scripts
    return pages


class HexGeometryLoadsBeforeBattleTest(SimpleTestCase):
    def test_every_page_loading_battle_js_loads_hex_geometry_first(self):
        pages = _battle_pages()
        self.assertEqual(set(pages), set(BATTLE_PAGES))
        for page, scripts in pages.items():
            sources = [script.source for script in scripts]
            with self.subTest(page=page):
                self.assertIn(HEX_GEOMETRY_SCRIPT, sources)
                self.assertLess(
                    sources.index(HEX_GEOMETRY_SCRIPT), sources.index(BATTLE_SCRIPT)
                )
                for script in scripts:
                    if script.source in (HEX_GEOMETRY_SCRIPT, BATTLE_SCRIPT):
                        self.assertFalse(script.out_of_order, script.source)

    def test_a_tag_is_read_whatever_its_attributes_and_quotes(self):
        text = (
            "<script defer src=\"{% static 'js/battle.js' %}\"></script>"
            "<script src='{% static \"js/battle.js\" %}' async></script>"
            '<script type="text/javascript" src="{% static \'js/battle.js\' %}">'
            "</script>"
            "{% comment %}<style> is prose here{% endcomment %}"
            "{# <script src=\"{% static 'js/noted.js' %}\"> #}"
            "<script>const inline = 1;</script >"
            "<script src=\"{% static 'js/deferred-name.js' %}\"></script>"
            "<SCRIPT SRC=\"{% static 'js/battle.js' %}\" DEFER></SCRIPT >"
        )
        out_of_order = ScriptTag(source=BATTLE_SCRIPT, out_of_order=True)
        self.assertEqual(
            _scripts_in(text),
            [
                out_of_order,
                out_of_order,
                ScriptTag(source=BATTLE_SCRIPT, out_of_order=False),
                ScriptTag(source="js/deferred-name.js", out_of_order=False),
                out_of_order,
            ],
        )
