"""The site's stylesheets, found and read one way (#280, #292).

The contrast audit (:mod:`common.css_contrast`) and the CSS source tests both
read ``static/css``: where the sheets are, how a comment is taken out, how a
sheet splits into rules, and how a selector splits at its top level, outside
brackets and quotes (#163). Each kept its own copy of that, so a change to how
a sheet is read had to be made twice or the two disagreed about the same sheet.
This module is the one copy; both import it.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

#: Where the site's sheets live.
CSS_DIRECTORY = Path(__file__).resolve().parent.parent / "static" / "css"

#: The context of a rule that is not inside an at-rule such as ``@media``.
TOP_LEVEL = ""

_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def stylesheet(name: str) -> str:
    """Read a sheet from ``static/css`` by file name."""
    return (CSS_DIRECTORY / name).read_text()


def stylesheet_names() -> list[str]:
    """Every sheet in ``static/css``, in name order.

    The audit's callers have been naming sheets one at a time, which is how
    sixteen component sheets went unmeasured while the guard was green
    (issue #730). A caller that asks for the list gets every sheet the day it
    is added rather than the day somebody remembers to add it.
    """
    return sorted(path.name for path in CSS_DIRECTORY.glob("*.css"))


def without_comments(css: str, *, keep_lines: bool = False) -> str:
    """The stylesheet text with every ``/* ... */`` comment removed.

    Comments cite issue numbers like ``#312``, which read as colours, and an
    ``@media`` inside one would otherwise open a block that never closes.

    Args:
        css: The stylesheet, or a template holding one.
        keep_lines: Leave each comment's line breaks in its place, so a line
            number in the result is the line in the file.

    Returns:
        The text without its comments.
    """
    if keep_lines:
        return _COMMENT.sub(lambda comment: "\n" * comment.group(0).count("\n"), css)
    return _COMMENT.sub("", css)


@dataclass(frozen=True)
class Block:
    """One outermost ``prelude { inner }`` block, and where it sits.

    ``start`` and ``end`` index the comment-free text it was read from:
    ``start`` where its prelude begins (whitespace before it included) and
    ``end`` just past its closing brace, so ``text[:start] + inner +
    text[end:]`` is that text with the block unwrapped in place.
    """

    prelude: str
    inner: str
    start: int
    end: int
    #: Where ``inner`` begins in the text.
    inner_start: int


def blocks(css: str, start: int = 0, end: int | None = None) -> Iterator[Block]:
    """The outermost blocks of comment-free CSS, between ``start`` and ``end``.

    Args:
        css: Text :func:`without_comments` has cleaned.
        start: Where to begin reading.
        end: Where to stop, or the end of the text.

    Yields:
        Each block, its positions indexing ``css`` itself.
    """
    depth = 0
    prelude_start = start
    inner_start = start
    prelude = ""
    for index in range(start, len(css) if end is None else end):
        character = css[index]
        if character == "{":
            if depth == 0:
                prelude = css[prelude_start:index].strip()
                inner_start = index + 1
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                yield Block(
                    prelude=prelude,
                    inner=css[inner_start:index],
                    start=prelude_start,
                    end=index + 1,
                    inner_start=inner_start,
                )
                prelude_start = index + 1
        elif character == ";" and depth == 0:
            # A statement at-rule (@import, @charset, @layer a, b;) has no
            # block; it must not become the prelude of the rule after it.
            if css[prelude_start:index].lstrip().startswith("@"):
                prelude_start = index + 1


def _blocks(css: str) -> Iterator[tuple[str, str]]:
    """The outermost ``prelude { inner }`` blocks of comment-free CSS."""
    for block in blocks(css):
        yield block.prelude, block.inner


def outer_blocks(css: str) -> Iterator[tuple[str, str]]:
    """Each outermost block of a sheet as ``(prelude, inner)``, comments removed.

    A rule's prelude is its selector list; an at-rule's is the at-rule
    (``@media (max-width: 600px)``) and its inner text the rules it holds.
    """
    yield from _blocks(without_comments(css))


#: The brackets a selector nests text in, opening to closing: a functional
#: pseudo-class's argument (``:where(.a .b)``) and an attribute
#: (``[title="a b"]``). Inside one, a space, a comma, a dot or a colon belongs
#: to that one simple selector rather than parting two (#163).
SELECTOR_BRACKETS = {"(": ")", "[": "]"}


def top_level_characters(selector: str) -> Iterator[tuple[int, str]]:
    """Each character of a selector outside brackets and quotes, with its index.

    An opening bracket is itself outside, so a simple selector can start at
    ``[``; everything up to its closing bracket is inside, and so is a
    backslash-escaped character (``.w-1\\:2``). Brackets nest, so
    ``:is(:not(.a))`` is one stretch.

    Args:
        selector: A selector, a compound or a comma-separated list of them.

    Yields:
        ``(index, character)`` for each character at the top level.
    """
    closers: list[str] = []
    quote = ""
    escaped = False
    for index, character in enumerate(selector):
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif quote:
            if character == quote:
                quote = ""
        elif character in "\"'":
            quote = character
        elif closers and character == closers[-1]:
            closers.pop()
        elif character in SELECTOR_BRACKETS:
            if not closers:
                yield index, character
            closers.append(SELECTOR_BRACKETS[character])
        elif not closers:
            yield index, character


def split_top_level(selector: str, is_boundary: Callable[[str], bool]) -> list[str]:
    """A selector cut at each top-level character ``is_boundary`` accepts.

    Args:
        selector: The text to cut.
        is_boundary: Whether a character outside brackets and quotes parts
            two pieces; the character itself is dropped.

    Returns:
        The pieces, stripped, the empty ones left out.
    """
    pieces = []
    start = 0
    for index, character in top_level_characters(selector):
        if is_boundary(character):
            pieces.append(selector[start:index])
            start = index + 1
    pieces.append(selector[start:])
    return [piece.strip() for piece in pieces if piece.strip()]


def compounds(selector: str) -> list[str]:
    """A selector's compounds and combinators, outermost first.

    ``selector.split()`` cut ``.p :where(.a .b).y`` into ``.p``,
    ``:where(.a`` and ``.b).y``; this keeps a bracket's inside whole, so the
    parts are ``.p`` and ``:where(.a .b).y`` (#163).
    """
    return split_top_level(selector, str.isspace)


def selector_list(selectors: str) -> list[str]:
    """The selectors of a comma-separated list, keeping the comma in
    ``:is(.a, .b)`` (#163)."""
    return split_top_level(selectors, lambda character: character == ",")


def _walk(css: str, context: str) -> Iterator[tuple[str, str, str]]:
    for prelude, inner in _blocks(css):
        if prelude.startswith("@") and "{" in inner:
            yield from _walk(inner, f"{context} {prelude}".strip())
            continue
        yield context, prelude, inner


def rule_blocks(css: str) -> Iterator[tuple[str, str, str]]:
    """Every rule as ``(context, selector list, body)``, one per block.

    ``context`` is as :func:`rules_in_context` gives it. A block whose prelude
    is an at-rule with no rules inside it (``@font-face``) is a rule here,
    with the at-rule as its selector list.
    """
    yield from _walk(without_comments(css), TOP_LEVEL)


def rules_in_context(css: str) -> Iterator[tuple[str, str, str]]:
    """Every rule as ``(context, selector, body)``, one per selector.

    ``context`` is ``TOP_LEVEL`` for a rule that applies at every width, and
    the at-rule preludes joined with spaces (``@media (max-width: 600px)``)
    for one inside a conditional block, so a caller can tell a rule that
    always applies from one that applies only on a phone or in print. A
    selector list is split at its top-level commas (:func:`selector_list`), so
    ``:is(.a, .b) .c`` is one selector.
    """
    for context, selectors, body in rule_blocks(css):
        for selector in selector_list(selectors):
            yield context, " ".join(selector.split()), body


def rules(css: str) -> Iterator[tuple[str, str]]:
    """Every rule as ``(selector, body)``, whatever block it sits in."""
    for _context, selector, body in rules_in_context(css):
        yield selector, body


def rule_bodies(css: str, selector: str) -> list[str]:
    """The body of every rule whose selector is ``selector``, in sheet order.

    A rule is found whatever block it sits in, ``@media`` included, and
    whether it stands alone or in a selector list. ``selector`` is spaced as
    :func:`rules_in_context` spaces the sheet's, so ``.a  .b`` finds ``.a .b``.
    """
    wanted = " ".join(selector.split())
    return [body for _context, found, body in rules_in_context(css) if found == wanted]
