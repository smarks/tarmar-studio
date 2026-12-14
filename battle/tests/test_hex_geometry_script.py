"""Every page that loads battle.js loads hex-geometry.js before it (#339).

battle.js reads the arena's geometry from ``hexGeometry`` as it starts, so a
page that loads it first, or not at all, draws no arena. Neither script may
be deferred or async: either would let battle.js run before the geometry it
reads, or after the page's own scripts that call it.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]

#: The pages known to load battle.js; the sweep below must find each of them.
BATTLE_PAGES = (
    "battle/templates/battle/battle_detail.html",
    "gm/templates/gm/chat.html",
)

HEX_GEOMETRY_SCRIPT = "js/hex-geometry.js"
BATTLE_SCRIPT = "js/battle.js"

#: A ``<script>`` tag's attributes, whatever their order.
SCRIPT_TAG = re.compile(r"<script\b([^>]*)>")
#: A ``src`` naming a static file, in either kind of quotes.
STATIC_SOURCE = re.compile(
    r"""\bsrc\s*=\s*["']\{%\s*static\s+["']([^"']+)["']\s*%\}["']"""
)
#: The attributes that stop a script running in document order.
OUT_OF_ORDER = re.compile(r"\b(defer|async)\b")


@dataclass(frozen=True)
class ScriptTag:
    """One ``<script src>`` tag: the static path it loads, and how."""

    source: str
    out_of_order: bool


def _scripts_in(text: str) -> list[ScriptTag]:
    """The static scripts the ``<script>`` tags in ``text`` load, in order."""
    scripts = []
    for attributes in SCRIPT_TAG.findall(text):
        source = STATIC_SOURCE.search(attributes)
        if source:
            scripts.append(
                ScriptTag(
                    source=source.group(1),
                    out_of_order=bool(
                        OUT_OF_ORDER.search(STATIC_SOURCE.sub("", attributes))
                    ),
                )
            )
    return scripts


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
            "<script>const inline = 1;</script>"
            "<script src=\"{% static 'js/deferred-name.js' %}\"></script>"
        )
        out_of_order = ScriptTag(source=BATTLE_SCRIPT, out_of_order=True)
        self.assertEqual(
            _scripts_in(text),
            [
                out_of_order,
                out_of_order,
                ScriptTag(source=BATTLE_SCRIPT, out_of_order=False),
                ScriptTag(source="js/deferred-name.js", out_of_order=False),
            ],
        )
