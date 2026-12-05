"""The site's stylesheets and templates, read as text, for the CSS source tests.

Several tests read ``static/css`` and the templates to keep a rule defined once
or a convention kept: the stacked-card tables, the shared utilities, the page
widths, the row forms. They shared their file locations, comment stripping and
rule parsing as copies; this module is the one place those live.
"""

import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSS_DIRECTORY = ROOT / "static" / "css"
TEMPLATE_ROOTS = [ROOT / "templates", *ROOT.glob("*/templates")]

# The context of a rule that is not inside an at-rule such as @media.
TOP_LEVEL = ""


def without_comments(css: str) -> str:
    """The stylesheet text with every ``/* ... */`` comment removed."""
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _blocks(css: str) -> Iterator[tuple[str, str]]:
    """The outermost ``prelude { inner }`` blocks of comment-free CSS."""
    depth = 0
    prelude_start = 0
    inner_start = 0
    prelude = ""
    for index, character in enumerate(css):
        if character == "{":
            if depth == 0:
                prelude = css[prelude_start:index].strip()
                inner_start = index + 1
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                yield prelude, css[inner_start:index]
                prelude_start = index + 1
        elif character == ";" and depth == 0:
            # A statement at-rule (@import, @charset, @layer a, b;) has no
            # block; it must not become the prelude of the rule after it.
            if css[prelude_start:index].lstrip().startswith("@"):
                prelude_start = index + 1


def _walk(css: str, context: str) -> Iterator[tuple[str, str, str]]:
    for prelude, inner in _blocks(css):
        if prelude.startswith("@") and "{" in inner:
            yield from _walk(inner, f"{context} {prelude}".strip())
            continue
        for selector in prelude.split(","):
            yield context, " ".join(selector.split()), inner


def rules_in_context(css: str) -> Iterator[tuple[str, str, str]]:
    """Every rule as ``(context, selector, body)``, one per selector.

    ``context`` is ``TOP_LEVEL`` for a rule that applies at every width, and
    the at-rule preludes joined with spaces (``@media (max-width: 600px)``)
    for one inside a conditional block, so a caller can tell a rule that
    always applies from one that applies only on a phone or in print.
    """
    yield from _walk(without_comments(css), TOP_LEVEL)


def rules(css: str) -> Iterator[tuple[str, str]]:
    """Every rule as ``(selector, body)``, whatever block it sits in."""
    for _context, selector, body in rules_in_context(css):
        yield selector, body
