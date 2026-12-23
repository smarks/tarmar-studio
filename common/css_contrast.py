"""Static contrast audit of the stylesheets, so a theme cannot go unreadable.

Issue #306: ``theme-classic-arena.css`` was an override layer over a *light*
``base.css``. It repainted the page's ground and ink but only 21 selectors,
so every component base paints light kept its light background and inherited
the theme's near-white ink -- 32 pairings below WCAG AA, several at 1.0:1,
which is white on white. The battle log and every error notice were among
them, and nothing failed: the sheets were valid CSS and the app rendered.

This module is what makes that class of defect fail a build instead. It reads
the sheets, works out what colour text lands on what colour ground under each
theme, and reports every pairing beneath the threshold.

**What it models, and what it does not.** A browser resolves colour through
the full cascade -- specificity, source order, inheritance through the real
DOM. Reimplementing that would be a project. This models the one shape the
sheets are actually written in, which is also the shape the bug took:

- a rule paints a component's background;
- the text on it is that component's own ``color`` if any rule mentioning the
  component sets one, and otherwise the ink inherited from ``body``;
- a theme changes ``body``'s ink and ground, and may repaint components.

So it catches "the ground moved and this component did not come with it",
which is the failure that shipped. It does not catch a clash produced only by
a selector's position in the cascade, and it does not see colour set from
JavaScript or from a template's inline style.

A rule for a *state* -- ``:hover``, ``:focus``, ``:active`` and their kin --
is read as a layer over the resting component rather than merged into it, and
so is a rule for a pseudo-element. Merging them is how a component could hide
its resting pairing behind a hover one: ``.session-delete-btn`` painted
nothing at rest, its ``:hover`` ground was filed under the plain selector, and
:func:`audit_text_on_ground` skips a selector that paints its own ground --
so the 4.77:1 of the hover was reported and the 2.71:1 a reader actually looks
at was reported by nobody (issue #736). Both layers are measured now and named
apart, ``.x`` and ``.x:hover``, so a failure says which state to look at.

``@media`` and ``@supports`` blocks are audited as layers of their own: each
one is read as an override on top of the unconditional sheet and reported
under its own name, e.g. ``tarmar @media (prefers-color-scheme: dark)``. They
used to be neither -- the flat rule regex took ``@media (...)`` as a selector
and swallowed the block's first rule as its declarations, dropping it, while
every later rule in the block was audited as though it were unconditional
(issue #681). A dark-mode block moving ``body``'s ink is exactly the #306
shape this module exists to catch, so the blocks are now read rather than
misread. Those limits are the price of
a check that needs no browser and runs in the unit suite; the Playwright
theme spec covers what a real render proves.

``opacity`` is read as a fade (issue #49). A rule that sets ``opacity`` below 1
fades the element and everything inside it towards whatever stands behind it,
so text that passed at full strength can fail once faded: the downed combatant
card's text fell from about 5.4:1 to 2.3:1 under ``opacity: 0.55`` and nothing
failed. A colour ``c`` in a faded element is measured as ``backdrop + (c -
backdrop) * opacity``, where the backdrop is the ground behind the element:
the nearest painted ancestor's own, unfaded ground, else the page's. Nested
opacities compose from the inside out, each level blending against its own
backdrop and then being faded by every level around it, which is how a
browser composites nested groups (an inner group lands on the outer element's
ground, and the outer opacity then fades the whole result once). A rule at
``opacity: 0`` is invisible and passes. A selector that fades but sets neither a ground nor a text colour of
its own, like ``.combatant-card.is-down``, is measured too: it shows the
ink and ground of the component it modifies. The opacity of a selector is the
nearest rule that names it, its ``.a.b`` falling back to ``.a``, the same way
its ink is found.

A modifier carries its component's descendants onto whatever it paints (issue
#91). ``.equipment-row .item-equipped`` is written for the row, applies inside
``.equipment-row.in-pack.pack-dropped`` as well, and there stands on the
dropped row's grey, not on the row's white. So every descendant rule of a
component is measured again inside each modifier of it that paints a ground
or fades -- a compound with a class more (``.row.dropped``) or a state
(``.row:hover``) -- under the modifier's name and on the modifier's ground.
An ancestor named in a selector is read the same way: ``.row:hover .name``
stands on the hover ground, and ``.row.dropped .name`` on the row's ground when
the modifier paints none of its own. A rule that clears its ground
(``background: none`` or ``transparent``) paints nothing, and a modifier
that clears it does not borrow the component's ground.

The walk from a modifier to its component is as flat as the rest. It drops
trailing classes from the last compound only: ``.row.in-pack.dropped`` that
paints nothing tries ``.row.in-pack`` and then ``.row``, never ``.row.dropped``,
and source order between those rules is not read. The modifiers of a
component are found the same way, so a modifier written with its classes in
another order (``.dropped.row``) is not seen as one. A descendant's ink is its
own rule's colour or the page's: colour inherited from a modifier that sets
only ``color`` is not carried down to the text inside it. No live sheet relies
on any of these today.

Only opaque ``#rgb``/``#rrggbb`` colours participate. ``transparent``,
``currentColor``, gradients and ``rgba()`` are skipped rather than guessed at:
a wrong guess here would either mask a real failure or invent a false one.
"""

from __future__ import annotations

import functools
import itertools
import re
from dataclasses import dataclass, field

from common.stylesheets import (
    TOP_LEVEL,
    blocks,
    compounds,
    rule_blocks,
    rules_in_context,
    selector_list,
    top_level_characters,
    without_comments,
)

# WCAG 2.x AA. Body text needs 4.5:1; text at or above 18.66px bold / 24px
# regular needs 3:1. The sheets do not record which is which, so everything is
# held to the stricter number -- a component that genuinely renders large can
# be granted an exception in LARGE_TEXT_COMPONENTS with a reason.
AA_NORMAL_TEXT = 4.5
AA_LARGE_TEXT = 3.0

# Components whose text is large enough for the 3:1 threshold. Each entry needs
# a reason, so the list stays a record of decisions rather than a place to put
# whatever is currently failing.
LARGE_TEXT_COMPONENTS: dict[str, str] = {}

_HEX = r"#[0-9a-fA-F]{3,8}\b"
_VAR_DEF = re.compile(r"(--[\w-]+)\s*:\s*([^;]+)")
_VAR_USE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^)]+))?\)")
# An opacity value: a number, or a percentage, with or without !important.
_OPACITY = re.compile(r"(\d*\.?\d+)(%?)(?:\s*!\s*important)?", re.IGNORECASE)
# The property that fades an element and all it holds. ``fill-opacity`` and
# ``stroke-opacity`` fade one SVG paint and are not read.
OPACITY_PROPERTY = "opacity"
# A ground a rule clears rather than paints: the element shows what is behind
# it, so the ground a modifier inherits from its component stops here.
# ``background-color: none`` is invalid CSS a browser ignores, so only the
# shorthand may say ``none``.
_CLEARED_GROUND = {
    "background": re.compile(r"(?:none|transparent)(?:\s*!\s*important)?", re.I),
    "background-color": re.compile(r"transparent(?:\s*!\s*important)?", re.I),
}
# The prelude of an at-rule whose body holds rules audited as a layer.
_CONDITIONAL_AT_RULE = re.compile(r"@(?:media|supports)\b")
# The prelude of an at-rule whose blocks are an animation's stops (``40%``),
# which name no element and so hold nothing to audit.
_KEYFRAMES_AT_RULE = re.compile(r"@(?:-webkit-)?keyframes\b")

# The colour keywords these sheets actually use. Deliberately not the full CSS
# list: a name that appears here is one somebody wrote, and an unknown name is
# skipped rather than guessed at.
COLOUR_KEYWORDS = {"white": "#ffffff", "black": "#000000"}

# State and structural pseudo-classes. A rule for a state paints the same
# component as the rule without it, so `.button.danger:hover`'s text colour is
# whatever `.button` sets -- pairing a hover background with the page's
# inherited ink instead is how this check invents failures that do not exist.
#
# The longer spellings come first: alternation is ordered, so `focus` used to
# match inside `:focus-visible` and leave `-visible` behind, which turned
# `.choice-btn:focus-visible` into `.choice-btn-visible` -- a component no
# sheet names, whose ink therefore came from the page rather than from the
# button (issue #736).
#
# A functional one (`:not(`) matches up to its opening bracket only, and
# :func:`_pseudos` reads its argument to the matching close: `[^)]*` stopped at
# the first `)`, so `.row:not(:is(.a)).x` lost all but `).x` (#163).
_PSEUDO = re.compile(
    r"::?(?:hover|focus-visible|focus-within|focus|active|visited|checked|"
    r"first-child|last-child|only-child|first-of-type|last-of-type|"
    r"nth-child\(|nth-of-type\(|not\(|empty|"
    r"before|after|placeholder|marker|selection|read-only)"
)

# The pseudo-classes above that are *states*: something the reader is doing to
# the component, not a structural fact about it. A state rule is read as a
# layer over the resting component rather than merged into it, so a component
# can carry a resting pairing and a hover pairing and both get measured
# (issue #736).
_STATE_PSEUDO = re.compile(
    r":(?:hover|focus-visible|focus-within|focus|active|visited|checked)\b"
)

# The functional pseudo-class whose argument an element must not match: a
# state named in it is the resting layer of that state, not the state (#430).
_NEGATION = ":not("

# A state that puts an element in another too: a control showing its focus
# ring has the focus, so ``.btn:not(:focus)`` does not apply to
# ``.btn:focus-visible`` (#430 review).
_IMPLIED_STATES = {":focus-visible": ":focus"}

# Pseudo-elements. One of these is a box of its own rather than the component,
# so a ground it paints belongs to it: filing `.tab.is-live::after`'s fill
# under `.tab.is-live` says the tab's label stands on the little status dot,
# which it does not. They key apart for the same reason states do, which is
# also what lets DECORATIVE_COMPONENTS name a dot without exempting the
# control it hangs off (issue #736).
_PSEUDO_ELEMENT = re.compile(r"::(?:before|after|placeholder|marker|selection)\b")

# One reason shared by the three pool-bar fills below, which differ only in
# which pool they colour.
_POOL_BAR_FILL = (
    "the coloured fill of a combatant's 7px condition gauge: an empty <span> "
    "that battle.js sizes by setting its width, inside a .pool-bar that "
    "renders no text of its own. The numbers are the .pool-label above the "
    "bar, on the card's own ground (issue #732)"
)

# Boxes that never hold text, so a contrast ratio for them is meaningless.
# Each needs a reason: this is a record of judgements, not a drawer for
# whatever happens to be failing.
DECORATIVE_COMPONENTS: dict[str, str] = {
    ".menu-toggle span": "the hamburger icon's three bars -- shape, no text",
    ".breadcrumb li + li": (
        "a '\u203a' separator glyph, deliberately de-emphasised; WCAG 1.4.3 "
        "exempts incidental decoration"
    ),
    ".menu-divider": "a horizontal rule between menu groups",
    ".pool-bar.body span": _POOL_BAR_FILL,
    ".pool-bar.st span": _POOL_BAR_FILL,
    ".pool-bar.fatigue span": _POOL_BAR_FILL,
    ".gm-panel-tab-button.is-live::after": (
        "the 8px gold dot that marks the Battle tab while a fight is under "
        'way (issue #345): an empty ::after with content: "", hanging off '
        "the label rather than holding it. The label is the button's own "
        "text, on the tab strip's ground, and is measured there (issue #736)"
    ),
}


def relative_luminance(colour: str) -> float:
    """WCAG relative luminance of an opaque ``#rgb`` or ``#rrggbb`` colour."""
    channels = [channel / 255 for channel in _channels(colour)]
    linear = [
        channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two opaque colours, from 1.0 to 21.0."""
    first, second = relative_luminance(foreground), relative_luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def _colour(value: str) -> str | None:
    """The one opaque colour in a declaration, or None if there is no usable one.

    A value carrying several colours (a gradient, a multi-part border shorthand)
    is skipped: which one the text lands on is a rendering question this cannot
    answer, and guessing would be worse than staying quiet.
    """
    cleaned = value.strip().rstrip(";").strip()
    keyword = COLOUR_KEYWORDS.get(cleaned.lower())
    if keyword:
        return keyword
    found = re.findall(_HEX, cleaned)
    if len(found) != 1:
        return None
    digits = found[0].lstrip("#")
    if len(digits) not in (3, 6):  # #rgba / #rrggbbaa are not opaque
        return None
    return found[0]


def _opacity(value: str) -> float | None:
    """The opacity a declaration sets, 0 to 1, or None if it is not a plain one."""
    found = _OPACITY.fullmatch(value.strip())
    if found is None:
        return None
    amount = float(found.group(1))
    return min(amount / 100 if found.group(2) else amount, 1.0)


def _blend(colour: str, backdrop: str, opacity: float) -> str:
    """``colour`` shown at ``opacity`` over ``backdrop``, as an opaque ``#rrggbb``.

    ``backdrop + (colour - backdrop) * opacity`` per channel, which is what a
    browser paints for an element faded to ``opacity`` (issue #49).
    """
    top, behind = _channels(colour), _channels(backdrop)
    mixed = (
        int(under + (over - under) * opacity + 0.5)  # half up, as a browser rounds
        for over, under in zip(top, behind)
    )
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def _channels(colour: str) -> tuple[int, int, int]:
    """The red, green and blue of an opaque ``#rgb`` or ``#rrggbb`` colour."""
    digits = colour.lstrip("#")
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))


@dataclass(frozen=True)
class Pairing:
    """One text-on-background pairing the sheets produce, with its ratio.

    ``foreground`` and ``background`` are what the sheets declare. ``ratio`` is
    measured on what a reader sees, which differs from them only when
    ``opacity`` (the product of every fade on the element and its ancestors)
    is below 1.
    """

    theme: str
    selector: str
    foreground: str
    background: str
    ratio: float
    threshold: float
    opacity: float = 1.0

    @property
    def passes(self) -> bool:
        """Whether the text is readable; fully transparent text has nothing to read."""
        return self.opacity == 0 or self.ratio >= self.threshold

    def __str__(self) -> str:
        faded = f" faded to opacity {self.opacity:g}" if self.opacity < 1 else ""
        return (
            f"{self.theme}: {self.selector} -- {self.foreground} on "
            f"{self.background}{faded} is {self.ratio:.2f}:1, "
            f"needs {self.threshold}:1"
        )


# Selector tokens that join two compounds rather than being one.
_COMBINATORS = frozenset({">", "+", "~"})

#: The characters that start a simple selector within a compound, after its
#: first: a class, an id, an attribute, and a pseudo-class or pseudo-element
#: (whose second colon, in ``::after``, continues the first).
_SIMPLE_SELECTOR_START = frozenset(".#[:")


_THEME_PREFIX = re.compile(r"^(?::root|\[data-theme=[^\]]*\])\s*")

# WCAG 1.4.3 exempts "inactive user interface components" from the contrast
# minimum: a greyed-out control is signalling that it cannot be used, and
# forcing it to 4.5:1 would defeat the signal. Both spellings count: the
# `:disabled` pseudo-class, and the `.disabled` class base.css puts on a menu
# entry it has also given `pointer-events: none` -- that entry is as inactive
# as a disabled control, and only the pseudo-class was recognised before
# (issue #709).
_INACTIVE = re.compile(r"(?::disabled|\.disabled)\b")

# The scrollbar's parts (`::-webkit-scrollbar`, `-track`, `-thumb` and the
# rest) are boxes a browser draws around scrolled content. No text is ever set
# on one, so the pairing this module would invent for it, the page's ink on
# the part's ground, is not one a reader meets. The ratio that applies to a
# thumb is its contrast with its track, a graphic under WCAG 1.4.11 (3:1),
# which the stylesheet's own tests state (issue #63).
_SCROLLBAR_PART = re.compile(r"::-webkit-scrollbar\b")


def _base_form(selector: str) -> str:
    """The component a selector paints, comparable across sheets.

    Strips the theme's ``[data-theme="..."]`` prefix so a theme's override of
    ``header`` keys to the same component as base.css's ``header`` -- without
    that they never meet, and the check cannot see a theme repainting the
    page's ink out from under a component it left alone, which is the whole
    failure #306 was about.
    """
    return _without_pseudos(selector, keep_layers=False)


def _is_layer(found: re.Match[str]) -> bool:
    """Whether one matched pseudo is a layer of its own rather than the component."""
    return bool(
        _STATE_PSEUDO.fullmatch(found.group())
        or _PSEUDO_ELEMENT.fullmatch(found.group())
    )


def _pseudos(selector: str) -> list[tuple[int, int, bool]]:
    """Each pseudo :data:`_PSEUDO` names at a selector's top level.

    One inside another's argument is part of that one (``:not(.a)`` in
    ``:is(:not(.a))`` is not dropped from it), and a functional one runs to
    its own closing bracket, nested brackets included (#163).

    Args:
        selector: A selector, its theme prefix already stripped.

    Returns:
        ``(start, end, is_layer)`` for each, in order.
    """
    top_level = list(top_level_characters(selector))
    found_pseudos = []
    # Each is tried at a top-level colon only: one searched for over the raw
    # text started at an escaped colon (``.a\::hover``) and swallowed the
    # real ``:hover`` after it (#163 review).
    covered = 0
    for index, character in top_level:
        if character != ":" or index < covered:
            continue
        found = _PSEUDO.match(selector, index)
        if found is None:
            continue
        end = found.end()
        if selector[end - 1] == "(":
            end = next((later for later, _ in top_level if later >= end), len(selector))
        found_pseudos.append((index, end, _is_layer(found)))
        covered = end
    return found_pseudos


def _without_pseudos(selector: str, *, keep_layers: bool) -> str:
    """A selector without its theme prefix and its pseudos, spaces normalised.

    Args:
        selector: A selector as a sheet writes it.
        keep_layers: Keep the states and pseudo-elements, which
            :func:`_stated_form` keys apart, and drop only the rest.

    Returns:
        What is left.
    """
    without_theme = _THEME_PREFIX.sub("", selector)
    kept = []
    start = 0
    for begin, end, is_layer in _pseudos(without_theme):
        if keep_layers and is_layer:
            continue
        kept.append(without_theme[start:begin])
        start = end
    kept.append(without_theme[start:])
    return " ".join("".join(kept).split()).strip()


def _stated_form(selector: str) -> str:
    """The component a selector paints, with the state or pseudo-element kept.

    :func:`_base_form` with the state pseudo-classes and pseudo-elements left
    in place, so ``[data-theme="x"] .button.danger:hover`` keys to
    ``.button.danger:hover`` and ``.tab.is-live::after`` to itself. Two rules
    for the same component in two different states key apart here and are
    measured as two pairings (issue #736).
    """
    return _without_pseudos(selector, keep_layers=True)


def _is_layer_rule(selector: str) -> bool:
    """Whether a selector paints a state or a pseudo-element rather than the box.

    A state named only in a negation is not one: ``.btn:not(:hover)`` paints
    the button at rest, so it is read with the resting rules, and the rules
    an element in that state follows leave it out (:func:`_negated_states`,
    :meth:`PaintedColours.seen_in`). Read as a hover layer, it stood the
    resting text on no ground of its own and the hovered row's on a fill the
    hovered row never shows (#430). That holds for a negation inside
    ``:is()`` or ``:where()`` too (#430 review); a state inside one of those
    and no negation (``:is(:hover)``) still makes a layer.
    """
    stated = _outside_negations(_stated_form(selector))
    return bool(_STATE_PSEUDO.search(stated) or _PSEUDO_ELEMENT.search(stated))


def _negations(text: str) -> list[tuple[int, int]]:
    """Where each outermost ``:not(...)`` sits in a selector, at any depth.

    One inside ``:is()`` or ``:where()`` counts (#430 review); one inside
    another negation is part of that one.

    Returns:
        ``(start, end)`` of each, its closing bracket included.
    """
    spans = []
    search_from = 0
    while (begin := text.find(_NEGATION, search_from)) != -1:
        if begin and text[begin - 1] == "\\":
            search_from = begin + 1
            continue
        depth = 0
        end = len(text)
        for index in range(begin + len(_NEGATION) - 1, len(text)):
            if text[index] == "(":
                depth += 1
            elif text[index] == ")":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        spans.append((begin, end))
        search_from = end
    return spans


def _outside_negations(text: str) -> str:
    """A selector with every negation taken out (:func:`_negations`)."""
    kept = []
    start = 0
    for begin, end in _negations(text):
        kept.append(text[start:begin])
        start = end
    kept.append(text[start:])
    return "".join(kept)


def _named_states(selector: str) -> frozenset[str]:
    """The states a selector's element is in, as ``:hover`` and the like.

    A state in a negation is left out: ``.row:not(:hover) .y`` names none. A
    state that implies another names both (:data:`_IMPLIED_STATES`).

    The set is the whole selector's, not one compound's: ``.row:hover .y``
    names ``:hover`` for ``.y`` as well, so a rule negating the hover on
    ``.y`` alone is left out for it too. An approximation, kept because a
    sheet that negates a state on one element and names it on another is
    not one these sheets write.
    """
    states = set(_STATE_PSEUDO.findall(_outside_negations(_stated_form(selector))))
    states.update(
        _IMPLIED_STATES[state] for state in list(states) if state in _IMPLIED_STATES
    )
    return frozenset(states)


def _negated_states(selector: str) -> frozenset[str]:
    """The states a selector's negations name: ``:hover`` in ``.btn:not(:hover)``.

    A rule that names one does not apply to an element in that state (#430),
    wherever the negation sits, ``:is()`` and ``:where()`` included. Like
    :func:`_named_states`, the set is the whole selector's.
    """
    without_theme = _THEME_PREFIX.sub("", selector)
    return frozenset(
        state
        for begin, end in _negations(without_theme)
        for state in _STATE_PSEUDO.findall(without_theme, begin, end)
    )


def _ancestors(selector: str, modified_by: tuple[int, str] | None = None) -> list[str]:
    """The ancestors a selector names, outermost first, states kept.

    ``.row:hover .cell .name`` names ``.row:hover`` and ``.row:hover .cell``;
    a combinator is not an ancestor. ``modified_by`` puts a modifier in place
    of the first ``depth`` parts, so ``.row .name`` read inside
    ``.row.dropped`` names ``.row.dropped`` (issue #91).

    Args:
        selector: The text's selector, resting or stated.
        modified_by: ``(how many parts the modifier replaces, the modifier)``.

    Returns:
        Each ancestor's prefix of the selector, as :func:`_stated_form`
        spells it.
    """
    parts = compounds(_stated_form(selector))
    ancestors = []
    for depth in range(1, len(parts)):
        if parts[depth - 1] in _COMBINATORS:
            continue
        if modified_by and modified_by[0] == depth:
            ancestors.append(modified_by[1])
        else:
            ancestors.append(" ".join(parts[:depth]))
    return ancestors


@dataclass(frozen=True)
class PaintedColours:
    """What a set of sheets paints, with the state layer kept off the resting one.

    Merging the two is the defect #736 was filed for: a ``:hover`` background
    filed under the plain selector made the component look as though it
    painted its own ground, and :func:`audit_text_on_ground` skips a selector
    that does -- so a component whose only painted ground was a hover ground
    had its resting pairing measured by nobody.

    Attributes:
        resting_backgrounds: Component to the ground it paints at rest.
        resting_foregrounds: Component to the text colour it sets at rest.
        state_backgrounds: ``".x:hover"`` to the ground that state paints.
        state_foregrounds: ``".x:hover"`` to the text colour that state sets.
        resting_opacities: Component to the opacity it sets at rest (issue #49).
        state_opacities: ``".x:hover"`` to the opacity that state sets.
        resting_cleared: Components whose ground a rule clears, with
            ``background: none`` or ``transparent``: they paint nothing, and
            a modifier of theirs does not borrow its component's ground.
        state_cleared: ``".x:hover"`` selectors that clear their ground.
        sheets: The base and theme sheets these were read from, so the rules
            an element in a state follows can be read from them too.
        negated: Every state a rule's negation names (``:hover`` in
            ``.btn:not(:hover)``), and so every state in which some resting
            rule does not apply (#430).
        left_out: The states whose negating rules these maps leave out.
    """

    resting_backgrounds: dict[str, str]
    resting_foregrounds: dict[str, str]
    state_backgrounds: dict[str, str]
    state_foregrounds: dict[str, str]
    resting_opacities: dict[str, float] = field(default_factory=dict)
    state_opacities: dict[str, float] = field(default_factory=dict)
    resting_cleared: set[str] = field(default_factory=set)
    state_cleared: set[str] = field(default_factory=set)
    sheets: tuple[str, str] = ("", "")
    negated: frozenset[str] = frozenset()
    left_out: frozenset[str] = frozenset()

    def seen_in(self, selector: str) -> PaintedColours:
        """The rules as an element in the selector's states follows them.

        The resting rules less those whose negation names one of its states:
        a hovered ``.btn`` stands on neither the ground nor the ink of
        ``.btn:not(:hover)`` (#430). Itself when no rule negates them.

        Args:
            selector: A selector, resting or stated.

        Returns:
            The colours painted for an element in those states.
        """
        states = _named_states(selector) & self.negated
        if states <= self.left_out:
            return self
        return _painted(*self.sheets, left_out=states)

    @property
    def page_ground(self) -> str:
        """The ground ``body`` paints, or white when no sheet says."""
        return self.resting_backgrounds.get("body", "#ffffff")

    @property
    def inherited_ink(self) -> str:
        """The ink ``body`` sets, which every component inherits by default."""
        return self.resting_foregrounds.get("body", "#000000")

    def ink_for(self, component: str) -> str:
        """The text colour a component at rest renders, following its base rules.

        The rules are read as :func:`_wider_forms` orders them: the component's
        own, then its last compound's base rules, then the same with an
        ancestor's modifier dropped, so ``.row.dropped .weight`` shows the
        ``.row .weight`` ink a browser applies inside the dropped row rather
        than ``body``'s (issue #135).

        Args:
            component: A resting selector, as :func:`_base_form` spells it.

        Returns:
            The nearest colour the sheets set for it, else the inherited ink.
        """
        for candidate in _wider_forms(component):
            if candidate in self.resting_foregrounds:
                return self.resting_foregrounds[candidate]
        return self.inherited_ink

    def ink_in_state(self, stated: str) -> str:
        """The text colour a component renders in one state.

        A state rule that sets no colour of its own shows the component's
        resting ink over its state ground, which is what ``.button.danger:hover``
        does and what :func:`_base_form` was written to model.

        Args:
            stated: A state selector, as :func:`_stated_form` spells it.

        Returns:
            The state's own colour if a rule for it sets one, the rule
            written for it or one under a wider ancestor (issue #135), else
            the resting ink.
        """
        for candidate in _wider_forms(stated, keep_last=True):
            if candidate in self.state_foregrounds:
                return self.state_foregrounds[candidate]
        return self.seen_in(stated).ink_for(_base_form(stated))

    def opacity_for(self, component: str) -> float:
        """The opacity a component at rest renders at, following its base rules.

        Args:
            component: A resting selector, as :func:`_base_form` spells it.

        Returns:
            The nearest opacity the sheets set for it, else 1, read through
            :func:`_wider_forms` as :meth:`ink_for` reads the ink (issue #135).
        """
        for candidate in _wider_forms(component):
            if candidate in self.resting_opacities:
                return self.resting_opacities[candidate]
        return 1.0

    def opacity_in_state(self, stated: str) -> float:
        """The opacity a component renders at in one state.

        A state that sets no opacity of its own stays as faded as the
        component is at rest.

        Args:
            stated: A state selector, as :func:`_stated_form` spells it.

        Returns:
            The state's own opacity if a rule for it sets one, read as
            :meth:`ink_in_state` reads the colour, else the resting opacity.
        """
        for candidate in _wider_forms(stated, keep_last=True):
            if candidate in self.state_opacities:
                return self.state_opacities[candidate]
        return self.seen_in(stated).opacity_for(_base_form(stated))

    def own_ground(self, selector: str) -> str | None:
        """The ground a selector's element paints itself, or None.

        A state's own ground first, then the resting ground of every rule
        that applies to the element, as :func:`_wider_forms` orders them: the
        component's base rules (``.combatant-card.is-down`` stands on the
        ground ``.combatant-card`` paints), then the component's
        descendant rule behind a modifier's (``.row .weight`` behind
        ``.row.dropped .weight``, issue #91). The first rule that says
        anything about the ground decides: a colour is the answer, and a
        cleared ground (``background: none``) is None, so a quiet button
        does not stand on the loud one's fill (issue #91). The ink and the
        opacity are read through the same rules (issue #135).

        Args:
            selector: A selector, resting or stated.

        Returns:
            An opaque colour, or None when the element paints nothing.
        """
        for backgrounds, cleared, candidate in self._ground_rules(selector):
            if candidate in backgrounds:
                return backgrounds[candidate]
            if candidate in cleared:
                return None
        return None

    def _ground_rules(self, selector: str):
        """Where a selector's ground may be set, most specific first."""
        resting = self
        if _is_layer_rule(selector):
            for candidate in _wider_forms(selector, keep_last=True):
                yield self.state_backgrounds, self.state_cleared, candidate
            resting = self.seen_in(selector)
            selector = _base_form(selector)
        for candidate in _wider_forms(selector):
            yield resting.resting_backgrounds, resting.resting_cleared, candidate

    def fade(
        self,
        selector: str,
        foreground: str,
        background: str,
        paints_ground: bool,
        modified_by: tuple[int, str] | None = None,
    ) -> tuple[str, str, str, float]:
        """The colours a reader sees once every fade on a selector is applied.

        Each element fades what it holds towards what stands behind it
        (``backdrop + (colour - backdrop) * opacity``). A colour in nested
        faded elements is blended from the inside out: first against the
        unfaded ground its own element stands on (the nearest painted
        ancestor's, else the page's), then faded again by each element around
        it against that element's backdrop. A ground is faded only by the
        element that paints it and the elements around that one, never by
        elements inside it (issue #49).

        Args:
            selector: The text's selector, resting or stated.
            foreground: The text colour the sheets give it.
            background: The ground the sheets give it.
            paints_ground: Whether that ground is the selector's own, and so
                fades with it, rather than an ancestor's, which fades with
                the ancestor.
            modified_by: A modifier standing in for one of the selector's
                ancestors, as ``(how many parts of the selector it replaces,
                the modifier)``: text inside ``.card`` seen as text inside
                ``.card.is-down``, which fades it, or inside ``.card:hover``,
                which repaints it. Its opacity and ground replace that
                ancestor's (issues #49, #91).

        Returns:
            The foreground and background as seen, the unfaded ground the text
            stands on, and the product of every opacity on the way. When
            nothing fades: the inputs unchanged, and 1.0.
        """
        leaf_opacity = (
            self.opacity_in_state(selector)
            if _is_layer_rule(selector)
            else self.opacity_for(selector)
        )
        ancestors = [
            self.ancestor_paint(ancestor)
            for ancestor in _ancestors(selector, modified_by)
        ]
        total = leaf_opacity
        for _, opacity in ancestors:
            total *= opacity
        if total == 1.0:
            return foreground, background, background, 1.0

        surface = self.page_ground
        surface_level = -1  # index of the element that paints it; -1 is the page
        backdrops: list[tuple[str, float]] = []
        for level, (ground, opacity) in enumerate(ancestors):
            backdrops.append((surface, opacity))
            if ground:
                surface, surface_level = ground, level
        backdrops.append((surface, leaf_opacity))

        def seen(colour: str, innermost_level: int) -> str:
            for backdrop, opacity in reversed(backdrops[: innermost_level + 1]):
                colour = _blend(colour, backdrop, opacity)
            return colour

        leaf_level = len(backdrops) - 1
        if paints_ground:
            stands_on, background_level = background, leaf_level
        else:
            stands_on, background_level = surface, surface_level
        return (
            seen(foreground, leaf_level),
            seen(stands_on, background_level),
            stands_on,
            total,
        )

    def ancestor_paint(self, ancestor: str) -> tuple[str | None, float]:
        """The ground an ancestor named in a selector paints, and its opacity.

        An ancestor in a state (``.row:hover`` in ``.row:hover .name``)
        paints its state ground if it has one and its resting ground
        otherwise. A modifier (``.row.dropped``) paints its own ground if it
        has one and the component's otherwise, the way :meth:`own_ground`
        reads it (issue #91).

        Args:
            ancestor: A prefix of a selector, as :func:`_stated_form` spells it.

        Returns:
            The ground, or None when nothing the ancestor is paints one, and
            the opacity it renders at.
        """
        if _is_layer_rule(ancestor):
            return self.own_ground(ancestor), self.opacity_in_state(ancestor)
        return self.own_ground(ancestor), self.opacity_for(ancestor)

    def ground_under(
        self, selector: str, modified_by: tuple[int, str] | None = None
    ) -> str:
        """The ground a text colour lands on when it paints none of its own.

        The nearest ancestor named in the selector that paints a ground, read
        by :meth:`ancestor_paint`, falling back to the page's. A state's
        ground is its own if it paints one, else the component's resting
        ground, else this.

        Args:
            selector: The text's selector, resting or stated.
            modified_by: A modifier standing in for one of its ancestors, as
                :meth:`fade` takes it.

        Returns:
            An opaque ``#rrggbb`` colour.
        """
        for ancestor in reversed(_ancestors(selector, modified_by)):
            ground, _ = self.ancestor_paint(ancestor)
            if ground:
                return ground
        return self.page_ground


@functools.lru_cache(maxsize=64)
def _painted(
    base_css: str, theme_css: str, left_out: frozenset[str] = frozenset()
) -> PaintedColours:
    """Read every colour the sheets paint, resting rules apart from state rules.

    Remembered per pair of sheets: every audit reads the same sheets, and
    :func:`audit_conditionals` reads them again under each block, so parsing
    them once a pair is most of what the whole audit costs (issue #91). The
    maps are never written to once built.

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        left_out: States whose negating rules are left out, for the rules an
            element in those states follows (:meth:`PaintedColours.seen_in`).

    Returns:
        The four maps, later rules winning over earlier ones.
    """
    variables = {**_variables(base_css), **_variables(theme_css)}
    rules = list(_rules(base_css)) + list(_rules(theme_css))
    painted = PaintedColours(
        {},
        {},
        {},
        {},
        sheets=(base_css, theme_css),
        negated=frozenset().union(
            *(_negated_states(selector) for selector, _ in rules)
        ),
        left_out=left_out,
    )
    for selector, declarations in rules:
        if _negated_states(selector) & left_out:
            continue
        stated = _is_layer_rule(selector)
        key = _stated_form(selector) if stated else _base_form(selector)
        backgrounds = (
            painted.state_backgrounds if stated else painted.resting_backgrounds
        )
        foregrounds = (
            painted.state_foregrounds if stated else painted.resting_foregrounds
        )
        cleared = painted.state_cleared if stated else painted.resting_cleared
        # In the order the rule writes them: the later of ``background`` and
        # ``background-color`` decides the ground, as it does in a browser.
        for property_name, written in declarations.items():
            clears = _CLEARED_GROUND.get(property_name)
            if clears is not None:
                value = _resolve(written, variables)
                colour = _colour(value)
                if colour:
                    backgrounds[key] = colour
                    cleared.discard(key)
                elif clears.fullmatch(value.strip()):
                    backgrounds.pop(key, None)
                    cleared.add(key)
        if "color" in declarations:
            colour = _colour(_resolve(declarations["color"], variables))
            if colour:
                foregrounds[key] = colour
        if OPACITY_PROPERTY in declarations:
            opacity = _opacity(_resolve(declarations[OPACITY_PROPERTY], variables))
            if opacity is not None:
                opacities = (
                    painted.state_opacities if stated else painted.resting_opacities
                )
                opacities[key] = opacity
    return painted


def _exempt(selector: str) -> bool:
    """Whether a selector is one WCAG or this module deliberately does not measure.

    Both spellings are looked up, so an entry may name a whole component
    (``.menu-toggle span``) or one pseudo-element of it (``.tab.is-live::after``,
    the status dot) without exempting the control that carries it.
    """
    return (
        selector in DECORATIVE_COMPONENTS
        or _base_form(selector) in DECORATIVE_COMPONENTS
        or bool(_INACTIVE.search(selector))
        or bool(_SCROLLBAR_PART.search(selector))
    )


def _threshold(selector: str) -> float:
    """The ratio a selector's text is held to: 3:1 only where it renders large."""
    return (
        AA_LARGE_TEXT
        if _base_form(selector) in LARGE_TEXT_COMPONENTS
        else AA_NORMAL_TEXT
    )


def _generalisations(selector: str):
    """The selector, then it with trailing classes dropped from its last compound.

    ``.button.danger`` yields ``.button.danger`` then ``.button``, so a
    background painted on the modifier finds the text colour set on the base
    component -- which is where these sheets put it.
    """
    yield selector
    parts = compounds(selector)
    if not parts:
        return
    pieces = _compound_pieces(parts[-1])
    while len(pieces) > 1:
        pieces = pieces[:-1]
        yield " ".join(parts[:-1] + ["".join(pieces)]).strip()


def _compound_pieces(compound: str) -> list[str]:
    """A compound's simple selectors: ``.row.dropped`` is ``.row`` and ``.dropped``.

    Each piece is a tag, a class, an id, an attribute, or a pseudo-class or
    pseudo-element with its colons and its whole argument, nested or not
    (``:is(:not(.a))``), so dropping one keeps the others as written and
    joining them gives the compound back (#135 review, #163).
    """
    # A colon after a colon continues a pseudo-element (``::after``); the
    # character before is the previous top-level one, so an escaped colon
    # (``.a\::hover``) never reads as the first of two (#163 review).
    starts = []
    previous = ""
    for index, character in top_level_characters(compound):
        if index and character in _SIMPLE_SELECTOR_START and previous != ":":
            starts.append(index)
        previous = character
    bounds = [0, *starts, len(compound)]
    return [compound[start:end] for start, end in itertools.pairwise(bounds)]


def _wider_forms(selector: str, *, keep_last: bool = False) -> list[str]:
    """The rules that apply to a selector's element, most specific first.

    :func:`_generalisations` drops trailing classes from the last compound
    only, so a descendant of a modifier (``.row.dropped .weight``) never met
    the rule written for the component's descendant (``.row .weight``), which
    a browser applies inside every modifier of ``.row`` (issue #135). This
    drops them from the ancestors' compounds as well, the generalisation
    the walk over a modifier's descendants makes (#91).

    The order is a browser's: the form keeping the most of the selector
    first, since it is the most specific rule (``.a .c.d.e`` outranks
    ``.a.b .c``), and among forms that drop as many, the one keeping more of
    the last compound. A selector with no ancestor to widen yields what
    :func:`_generalisations` yields, in its order. A combinator is kept as it
    stands.

    Args:
        selector: A selector as :func:`_base_form` or :func:`_stated_form`
            spells it.
        keep_last: Keep the last compound as written and widen only the
            ancestors: for a state rule, whose state sits on the last compound
            (``.row.dropped .x:hover`` reads ``.row .x:hover``).

    Returns:
        The selector and each wider form of it, without repeats.
    """
    parts = compounds(selector)
    if not parts:
        return [selector]
    choices: list[list[tuple[int, str]]] = []
    for index, part in enumerate(parts):
        pieces = _compound_pieces(part)
        is_last = index == len(parts) - 1
        if part in _COMBINATORS or len(pieces) < 2 or (keep_last and is_last):
            choices.append([(0, part)])
            continue
        # The compound as written, then with its trailing pieces dropped one
        # at a time, as :func:`_generalisations` reads the last one.
        choices.append(
            [(0, part)]
            + [
                (dropped, "".join(pieces[: len(pieces) - dropped]))
                for dropped in range(1, len(pieces))
            ]
        )
    forms = []
    for combination in itertools.product(*choices):
        forms.append(
            (
                sum(dropped for dropped, _ in combination),
                combination[-1][0],
                " ".join(text for _, text in combination),
            )
        )
    ordered = [text for _, _, text in sorted(forms, key=lambda form: form[:2])]
    return list(dict.fromkeys(ordered))


def _declarations(block: str) -> dict[str, str]:
    """Property to value for one rule body, last declaration winning.

    Each property sits where its last declaration is written, so a caller
    reading two properties that set the same thing (``background`` and
    ``background-color``) meets them in the order that decides between them.
    """
    result: dict[str, str] = {}
    for piece in block.split(";"):
        if ":" not in piece:
            continue
        name, _, value = piece.partition(":")
        name = name.strip().lower()
        if name.startswith("--") or not name:
            continue
        result.pop(name, None)
        result[name] = value.strip()
    return result


def _resolve(value: str, variables: dict[str, str]) -> str:
    """Expand ``var(--x)`` (and its fallback) against a variable table."""
    for _ in range(8):  # variables chain; a cycle stops here rather than hangs
        match = _VAR_USE.search(value)
        if match is None:
            return value
        replacement = variables.get(match.group(1), (match.group(2) or "").strip())
        value = value[: match.start()] + replacement + value[match.end() :]
    return value


@dataclass(frozen=True)
class ConditionalBlock:
    """One ``@media`` or ``@supports`` block: its condition and its CSS."""

    condition: str
    css: str
    #: Its at-rule preludes as :func:`common.stylesheets.rules_in_context`
    #: joins them, for the rules read in it.
    context: str = TOP_LEVEL


def _rules(css: str):
    """Selector and declarations for each rule, one entry per comma-separated part.

    Read by :func:`common.stylesheets.rules_in_context`, the reader the CSS
    tests use too (#280). Only the rules outside any at-rule: a conditional
    block is a layer :func:`audit_conditionals` reads on its own (issue #681),
    and a keyframe's stops (``40%``) are no selectors. An at-rule that holds
    declarations rather than rules (``@font-face``) paints no element.
    """
    for context, selector, body in rules_in_context(css):
        if context == TOP_LEVEL and selector and not selector.startswith("@"):
            yield selector, _declarations(body)


def _variables(css: str) -> dict[str, str]:
    """Every unconditional custom property in a sheet, later winning.

    A property redefined inside a conditional block used to override the
    unconditional one for the whole audit, because this scanned the sheet
    flat (issue #681). Those definitions belong to their own layer now.
    """
    return {
        match.group(1): match.group(2).strip()
        for context, _selectors, body in rule_blocks(css)
        if context == TOP_LEVEL
        for match in _VAR_DEF.finditer(body)
    }


@dataclass(frozen=True)
class SheetReading:
    """What the audits read of one sheet, from one walk of it.

    Attributes:
        layers: Every ``@media``/``@supports`` block, each the CSS that holds
            while its conditions do (:func:`conditional_layers`).
        read: ``(context, selector)`` of every rule the audits measure: those
            outside any at-rule and those in a layer, as
            :func:`common.stylesheets.rules_in_context` names them.
    """

    layers: tuple[ConditionalBlock, ...]
    read: frozenset[tuple[str, str]]


@functools.lru_cache(maxsize=64)
def read_sheet(css: str) -> SheetReading:
    """Walk a sheet once for the layers the audits read and the rules in them.

    :func:`conditional_layers` and :func:`unaudited_rules` both come from
    here, so a rule this walk stops reaching is one the guard lists
    (280-292 review).
    """
    text = without_comments(css)
    layers: list[ConditionalBlock] = []
    read: set[tuple[str, str]] = set()
    _walk_layer(text, 0, len(text), None, layers, read)
    return SheetReading(layers=tuple(layers), read=frozenset(read))


def _walk_layer(
    text: str,
    start: int,
    end: int,
    enclosing: ConditionalBlock | None,
    layers: list[ConditionalBlock],
    read: set[tuple[str, str]],
) -> None:
    """Read the rules of ``text[start:end]``, the body of ``enclosing``.

    ``text`` is the whole CSS of the enclosing layer (the sheet itself at
    the top), so a nested block is unwrapped in place: the rules its
    enclosing block holds after it still come after it, as the cascade
    reads them.
    """
    context = TOP_LEVEL if enclosing is None else enclosing.context
    for block in blocks(text, start, end):
        if "{" in block.inner:
            if _CONDITIONAL_AT_RULE.match(block.prelude):
                inside = f"{context} {block.prelude}".strip()
                layer_text = (
                    block.inner
                    if enclosing is None
                    else text[: block.start]
                    + "\n"
                    + block.inner
                    + "\n"
                    + text[block.end :]
                )
                inner_start = 0 if enclosing is None else block.start + 1
                layer = ConditionalBlock(
                    condition=" ".join(inside.split()), css=layer_text, context=inside
                )
                layers.append(layer)
                _walk_layer(
                    layer_text,
                    inner_start,
                    inner_start + len(block.inner),
                    layer,
                    layers,
                    read,
                )
            # Any other block holding blocks -- @layer, @container, @scope,
            # a keyframe's stops, a style rule nesting another -- is read by
            # no audit, and its rules stay out of ``read``.
            continue
        read.update(
            (context, " ".join(selector.split()))
            for selector in selector_list(block.prelude)
        )


def conditional_layers(*sheets: str) -> list[ConditionalBlock]:
    """Every ``@media``/``@supports`` block across ``sheets``, in order.

    A block nested in another is a layer of its own, named with both
    conditions: the enclosing block's CSS with the nested one unwrapped in
    place, since it applies only while both hold. battle.css's touch-screen
    block inside its pinned-layout one was read by no audit (280-292 review).
    """
    return [layer for sheet in sheets for layer in read_sheet(sheet).layers]


def unaudited_rules(css: str) -> list[tuple[str, str]]:
    """Every rule of a sheet that no audit here reads, as ``(context, selector)``.

    The audits read the rules outside any at-rule and those inside ``@media``
    and ``@supports`` blocks, however nested (:func:`read_sheet`). A rule
    anywhere else -- inside ``@layer``, ``@container`` or ``@scope``, or a
    style rule nested in another (``.card { .x { } }``) -- would paint the
    page unmeasured, so a guard over every sheet asks for this list to be
    empty. A keyframe's stops name no element, and an at-rule holding only
    declarations (``@font-face``) paints none, so neither is listed.

    Args:
        css: A stylesheet.

    Returns:
        The context :func:`common.stylesheets.rules_in_context` gives each
        such rule, and its selector, in sheet order.
    """
    read = read_sheet(css).read
    return [
        (context, selector)
        for context, selector, _body in rules_in_context(css)
        if (context, selector) not in read
        and not selector.startswith("@")
        and not _KEYFRAMES_AT_RULE.search(context)
    ]


def audit_theme(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every text-on-background pairing a theme produces, worst ratio first.

    A component at rest and the same component under ``:hover`` are two
    pairings, reported under ``.x`` and ``.x:hover`` (issue #736). A state's
    text is its own ``color`` if the state rule sets one and the component's
    resting ink otherwise, which is why ``.button.danger:hover``'s red fill is
    measured against the white ``.button`` prints rather than against the
    page's ink.

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        theme_name: Name reported in each pairing.

    Returns:
        One :class:`Pairing` per painted component that can hold text, and one
        per state that paints a ground of its own.
    """
    painted = _painted(base_css, theme_css)
    grounds = sorted(painted.resting_backgrounds.items()) + sorted(
        painted.state_backgrounds.items()
    )

    pairings = []
    for selector, background in grounds:
        if _exempt(selector):
            continue
        foreground = (
            painted.ink_in_state(selector)
            if _is_layer_rule(selector)
            else painted.ink_for(selector)
        )
        pairings.append(
            _pairing(
                painted,
                theme_name,
                selector,
                foreground,
                background,
                paints_ground=True,
            )
        )
    return sorted(pairings, key=lambda pairing: pairing.ratio)


def _pairing(
    painted: PaintedColours,
    theme_name: str,
    selector: str,
    foreground: str,
    background: str,
    *,
    paints_ground: bool,
    modified_by: tuple[int, str] | None = None,
    reported_as: str | None = None,
) -> Pairing:
    """One pairing, measured on what a reader sees after every fade (issue #49).

    ``reported_as`` names the pairing when it differs from the selector that is
    measured: a descendant seen inside a modifier (``modified_by``).
    """
    seen_foreground, seen_background, stands_on, opacity = painted.fade(
        selector, foreground, background, paints_ground, modified_by
    )
    return Pairing(
        theme=theme_name,
        selector=reported_as or selector,
        foreground=foreground,
        background=stands_on,
        ratio=contrast_ratio(seen_foreground, seen_background),
        threshold=_threshold(selector),
        opacity=opacity,
    )


def audit_text_on_ground(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every pairing made by text that paints no ground of its own (issue #709).

    :func:`audit_theme` starts from the selectors that paint a background, so a
    rule that only sets ``color`` is never measured -- and the chrome is
    written exactly that way. ``.identity-since`` set ``#999`` and inherited
    the page's white; the footer set ``#888`` and did the same. Both were
    below AA on every page in the app, and the audit that exists to stop this
    class of defect reported nothing, because neither selector paints a box.

    This reads the other direction: for each selector that sets a text colour
    and no background, the ground is the nearest painted ancestor in the same
    sheets, falling back to ``body``'s background. ``footer a`` therefore
    measures against ``footer``'s ground if footer paints one and against the
    page ground if it does not, which is what a browser does here.

    "Paints no ground of its own" is read per layer (issue #736): a component
    that paints nothing at rest is measured here even when a ``:hover`` rule
    paints one, and a state that sets a colour but no ground of its own stands
    on the component's resting ground. Before that, one hover background was
    enough to take a component's resting text out of every audit there is.

    The same limits as the rest of this module apply -- a flat model of the
    cascade, opaque hex colours only -- and one more: a selector whose real
    ground comes from an ancestor these sheets do not name is measured against
    the page ground. That is the common case in the chrome and is why the
    check is worth having.

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        theme_name: Name reported in each pairing.

    Returns:
        One :class:`Pairing` per ground-inheriting text colour, worst first.
    """
    painted = _painted(base_css, theme_css)

    pairings = []
    inks = sorted(painted.resting_foregrounds.items()) + sorted(
        painted.state_foregrounds.items()
    )
    for selector, foreground in inks:
        stated = _is_layer_rule(selector)
        own_ground = (
            painted.state_backgrounds if stated else painted.resting_backgrounds
        )
        if selector in own_ground:
            continue  # audit_theme already measures a component that paints itself
        if _exempt(selector):
            continue
        # A state that paints no ground of its own stands on the component's
        # resting ground when there is one, and on the inherited ground
        # otherwise; a modifier that sets only a colour stands on its
        # component's ground unless it clears it.
        component_ground = painted.own_ground(selector)
        pairings.append(
            _pairing(
                painted,
                theme_name,
                selector,
                foreground,
                component_ground or painted.ground_under(selector),
                paints_ground=component_ground is not None,
            )
        )
    return sorted(pairings, key=lambda pairing: pairing.ratio)


def audit_faded(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every pairing of a selector that only fades, and sets no colour (issue #49).

    :func:`audit_theme` starts from a ground and :func:`audit_text_on_ground`
    from a text colour, so ``.combatant-card.is-down { opacity: 0.55 }`` -- a
    modifier that changes neither, and fades the card it modifies -- is
    reached by neither. It is read here as the component it modifies: the ink
    and ground of the nearest rule that names it, seen through its own fade.
    A selector that does set a ground or a colour is already measured, fade
    and all, by those two.

    The text a faded modifier holds is the rest of the failure: the rename
    note on the downed card, not the card. That is measured by
    :func:`audit_modified_descendants`, with the text inside every other
    modifier.

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        theme_name: Name reported in each pairing.

    Returns:
        One :class:`Pairing` per selector that sets only an opacity below 1,
        worst first.
    """
    painted = _painted(base_css, theme_css)
    pairings = []
    faded = sorted(
        [(selector, False) for selector in painted.resting_opacities]
        + [(selector, True) for selector in painted.state_opacities]
    )
    for selector, stated in faded:
        measured_elsewhere = (
            painted.state_backgrounds | painted.state_foregrounds
            if stated
            else painted.resting_backgrounds | painted.resting_foregrounds
        )
        opacity = (
            painted.state_opacities[selector]
            if stated
            else painted.resting_opacities[selector]
        )
        if opacity >= 1 or selector in measured_elsewhere or _exempt(selector):
            continue
        foreground = (
            painted.ink_in_state(selector) if stated else painted.ink_for(selector)
        )
        component_ground = painted.own_ground(selector)
        pairings.append(
            _pairing(
                painted,
                theme_name,
                selector,
                foreground,
                component_ground or painted.ground_under(selector),
                paints_ground=component_ground is not None,
            )
        )
    return sorted(pairings, key=lambda pairing: pairing.ratio)


def audit_modified_descendants(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every descendant rule of a component, seen inside each of its modifiers.

    A rule written for the component (``.equipment-row .item-equipped``)
    applies inside every modifier of it too (``.equipment-row.in-pack.
    pack-dropped``), and there it stands on what the modifier paints. A
    modifier that fades takes the text with it (issue #49); a modifier that
    repaints the ground moves the ground out from under it, and the audit
    measured the descendant on the component's ground only, so the equipped
    label's 4.50:1 on the dropped row's grey was looked at by nobody (issue
    #91). Each descendant is measured again under the modifier's name
    (``.equipment-row.in-pack.pack-dropped .item-equipped``), on the ground
    the modifier paints and through its fade, and the ground it was measured
    on is the one reported.

    A modifier is a rule that paints a ground or fades: a compound with a
    class more than its component (``.row.dropped`` modifies ``.row``), or a
    state of the component (``.row:hover`` modifies ``.row``). A descendant
    the sheets also write under the modifier's own name is that rule's to
    measure, by the audit that reads it (:func:`audit_theme` for a ground,
    :func:`audit_text_on_ground` for a colour, :func:`audit_faded` for a
    fade), which reads the component's descendant rule for whatever the rule
    leaves out: ``.row.dropped .weight { background: #444 }`` shows
    ``.row .weight``'s ink (issue #135). Measuring it here as well reported
    one element twice.

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        theme_name: Name reported in each pairing.

    Returns:
        One :class:`Pairing` per descendant rule and modifier of its
        component, worst first.
    """
    painted = _painted(base_css, theme_css)
    named = (
        set(painted.resting_backgrounds)
        | set(painted.resting_foregrounds)
        | set(painted.resting_opacities)
        | set(painted.state_backgrounds)
        | set(painted.state_foregrounds)
        | set(painted.state_opacities)
    )
    # What the other audits read: a ground (audit_theme), a colour
    # (audit_text_on_ground) and a fade below 1 (audit_faded), the filter
    # :func:`_modifiers` applies too. A rule under the modifier's name that
    # sets only ``opacity: 1``, or only clears its ground, is read by none of
    # them, so it is measured here (#135 review).
    measured_elsewhere = (
        set(painted.resting_backgrounds)
        | set(painted.resting_foregrounds)
        | set(painted.state_backgrounds)
        | set(painted.state_foregrounds)
        | {
            selector
            for selector, opacity in painted.resting_opacities.items()
            if opacity < 1
        }
        | {
            selector
            for selector, opacity in painted.state_opacities.items()
            if opacity < 1
        }
    )
    descendants_of: dict[str, list[str]] = {}
    for descendant in sorted(named):
        parts = compounds(descendant)
        for depth in range(1, len(parts)):
            descendants_of.setdefault(" ".join(parts[:depth]), []).append(descendant)

    pairings: dict[str, Pairing] = {}
    for modifier, components in _modifiers(painted):
        for component in components:
            depth = len(compounds(component))
            for descendant in descendants_of.get(component, []):
                parts = compounds(descendant)
                reported_as = " ".join([modifier, *parts[depth:]])
                if reported_as in measured_elsewhere or _exempt(descendant):
                    continue
                pairing = _descendant_pairing(
                    painted, theme_name, descendant, (depth, modifier), reported_as
                )
                pairings.setdefault(str(pairing), pairing)
    return sorted(pairings.values(), key=lambda pairing: pairing.ratio)


def _modifiers(painted: PaintedColours) -> list[tuple[str, list[str]]]:
    """Each rule that paints a ground or fades, with the components it modifies.

    ``.row.in-pack.dropped`` modifies ``.row.in-pack`` and ``.row``;
    ``.row.dropped:hover`` modifies ``.row.dropped`` and ``.row``. A
    pseudo-element is a box of its own and holds no descendants, and an
    exempt rule (a disabled control) is not measured.
    """
    resting = set(painted.resting_backgrounds) | {
        selector
        for selector, opacity in painted.resting_opacities.items()
        if opacity < 1
    }
    stated = set(painted.state_backgrounds) | {
        selector for selector, opacity in painted.state_opacities.items() if opacity < 1
    }
    found = []
    for modifier in sorted(resting):
        components = list(_generalisations(modifier))[1:]
        if components and not _exempt(modifier):
            found.append((modifier, components))
    for modifier in sorted(stated):
        if _PSEUDO_ELEMENT.search(modifier) or _exempt(modifier):
            continue
        found.append((modifier, list(_generalisations(_base_form(modifier)))))
    return found


def _descendant_pairing(
    painted: PaintedColours,
    theme_name: str,
    descendant: str,
    modified_by: tuple[int, str],
    reported_as: str,
) -> Pairing:
    """One descendant rule measured inside a modifier standing in for an ancestor.

    The element paints the ground the descendant rule gives it, if any
    (:meth:`PaintedColours.own_ground` reads ``.row .weight`` behind
    ``.row.dropped .weight``); else it stands on what the modifier paints.
    """
    stated = _is_layer_rule(descendant)
    # Read as an element in the modifier's states is: a hovered row's text
    # takes neither the ink nor the fade of ``.row:not(:hover) .y`` (#430
    # review).
    seen = painted.seen_in(reported_as)
    own_ground = seen.own_ground(reported_as)
    return _pairing(
        seen,
        theme_name,
        descendant,
        seen.ink_in_state(descendant) if stated else seen.ink_for(descendant),
        own_ground or seen.ground_under(descendant, modified_by),
        paints_ground=own_ground is not None,
        modified_by=modified_by,
        reported_as=reported_as,
    )


def audit_conditionals(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every pairing a conditional block *changes* (issues #681, #732).

    Each ``@media``/``@supports`` block is audited as an override layer on top
    of the unconditional sheets -- which is what it is when its condition
    holds -- and reported under its own name, so a failure says which block
    to look in.

    A layer reports only what its own block moves. Auditing a layer produces
    the whole sheet seen through it, so every unconditional pairing came back
    from every block: over the component sheets, six failing pairings read as
    138 across 23 blocks, and a caller could not tell six problems from a
    hundred and thirty-eight (issue #732). A pairing whose text and ground are
    both what the unconditional sheets already give it is that sheet's
    pairing, reported once by :func:`audit_theme`; this reports the rest --
    a component the block paints, and a component the block left alone while
    moving the ink underneath it, which is the #306 shape inside a block. Text
    that paints no ground of its own and a fade are read in the layers too: a
    block that only recolours or only fades a ``color`` rule paints no ground,
    and was missed until it was read this way (issue #49).

    Args:
        base_css: The site-wide sheet.
        theme_css: The theme's override sheet, or "" for the default theme.
        theme_name: Name the layers are reported under.

    Returns:
        One :class:`Pairing` per painted component whose colours a block
        changes, worst ratio first.
    """
    unconditional = base_css + "\n" + theme_css
    outside_any_block = {
        pairing.selector: (pairing.foreground, pairing.background, pairing.opacity)
        for pairing in audit_theme(unconditional, "", theme_name)
        + audit_text_on_ground(unconditional, "", theme_name)
        + audit_faded(unconditional, "", theme_name)
        + audit_modified_descendants(unconditional, "", theme_name)
    }
    pairings: list[Pairing] = []
    for block in conditional_layers(base_css, theme_css):
        layer_name = f"{theme_name} {block.condition}"
        for pairing in (
            audit_theme(unconditional, block.css, layer_name)
            + audit_text_on_ground(unconditional, block.css, layer_name)
            + audit_faded(unconditional, block.css, layer_name)
            + audit_modified_descendants(unconditional, block.css, layer_name)
        ):
            colours = (pairing.foreground, pairing.background, pairing.opacity)
            if outside_any_block.get(pairing.selector) != colours:
                pairings.append(pairing)
    return sorted(pairings, key=lambda pairing: pairing.ratio)


def failures(
    base_css: str, theme_css: str = "", theme_name: str = "tarmar"
) -> list[Pairing]:
    """Every pairing below its threshold, conditional blocks included."""
    audited = (
        audit_theme(base_css, theme_css, theme_name)
        + audit_text_on_ground(base_css, theme_css, theme_name)
        + audit_faded(base_css, theme_css, theme_name)
        + audit_modified_descendants(base_css, theme_css, theme_name)
        + audit_conditionals(base_css, theme_css, theme_name)
    )
    return [pairing for pairing in audited if not pairing.passes]


_CUSTOM_PROPERTY_OR_HEX = re.compile(r"(--[\w-]+\s*:\s*[^;}]*)|(" + _HEX + ")")


def colour_literals(css: str, *, allow_custom_properties: bool) -> list[str]:
    """Hex colours a sheet paints with directly instead of through a token.

    Issue #338 item 11: base.css holds the palette (#312), and a component
    sheet that writes ``#666`` instead of ``var(--colour-ink-muted)`` is how a
    second, drifting palette grows. Comments are ignored -- they cite issue
    numbers like ``#312``, which read as colours.

    Args:
        css: The sheet's text.
        allow_custom_properties: True for a theme sheet, whose job is to define
            its own tokens (``--arena-accent: #443a86``); a literal anywhere
            else in it is still reported.

    Returns:
        Each offending literal, in source order.
    """
    found = []
    for _context, _selectors, block in rule_blocks(css):
        for match in _CUSTOM_PROPERTY_OR_HEX.finditer(block):
            if match.group(1):
                if not allow_custom_properties:
                    found.extend(re.findall(_HEX, match.group(1)))
                continue
            found.append(match.group(2))
    return found


_CUSTOM_PROPERTY_DEFINITION = re.compile(r"(--[\w-]+)\s*:")
_CUSTOM_PROPERTY_USE = re.compile(r"var\(\s*(--[\w-]+)\s*(,)?")


def undefined_custom_properties(sheets: dict[str, str]) -> list[str]:
    """Each ``var(--x)`` with no fallback whose ``--x`` no sheet defines.

    Issue #461: ``.battle-deleted-note`` painted ``var(--battle-panel)``, a
    token nobody had defined. A ``var()`` naming an undefined property with no
    fallback is invalid at computed-value time, so the declaration silently
    renders as if it were never written -- valid CSS, no error, and a panel
    with no ground. A use that carries a fallback is deliberate and allowed.

    Args:
        sheets: Sheet name to its text, for every sheet the site loads; a
            token defined in any of them counts as defined.

    Returns:
        ``"<sheet>: --name"`` for each undefined use, in sheet then source order.
    """
    stripped = {name: without_comments(css) for name, css in sheets.items()}
    defined = {
        match.group(1)
        for css in stripped.values()
        for match in _CUSTOM_PROPERTY_DEFINITION.finditer(css)
    }
    return [
        f"{name}: {match.group(1)}"
        for name, css in sorted(stripped.items())
        for match in _CUSTOM_PROPERTY_USE.finditer(css)
        if match.group(1) not in defined and not match.group(2)
    ]


def custom_properties(css: str) -> dict[str, str]:
    """Every unconditional custom property a sheet defines, later winning.

    The palette lives in ``base.css`` as tokens (#312), so a test that wants
    to state what a named colour must clear needs to read the token rather
    than restate its value and drift from it.

    Args:
        css: A stylesheet's text.

    Returns:
        Property name to its declared value, ``--colour-ink`` to ``#333``.
    """
    return _variables(css)
