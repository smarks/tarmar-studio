"""Template tag: the (?) help disclosure beside a labelled thing.

One component for every page (tarmar-studio #201, #333): the character sheet's
game terms (``characters.templatetags.character_help``), the battle setup's
inputs and the battle page's Game Master panels all draw
``templates/_help_disclosure.html`` through :func:`help_disclosure`, and
``static/css/help-disclosure.css`` styles it. The button's name is configured
(``[help] button`` in ``config/common-refusals.toml``).
"""

from __future__ import annotations

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe

from common.refusal_words import refusal_words

register = template.Library()

#: The partial every help disclosure is drawn from.
HELP_DISCLOSURE_TEMPLATE = "_help_disclosure.html"
#: The partial every heading with a help beside it is drawn from.
HELP_HEADING_TEMPLATE = "_help_heading.html"


@register.simple_tag
def help_disclosure(key: str, label: str, text: str) -> SafeString:
    """The (?) for ``label`` and the help it opens.

    Args:
        key: The help's name, carried as ``data-help``.
        label: The words on screen the help is for, which name the button
            ("Help for Seed").
        text: The help. Escaped unless it is already safe markup.

    Returns:
        The disclosure's markup, or ``""`` when there is no help to show, so
        a caller can draw it beside anything without a conditional.
    """
    if not text:
        return SafeString("")
    rendered = render_to_string(
        HELP_DISCLOSURE_TEMPLATE,
        {
            "key": key,
            "button": refusal_words().help.button.format(label=label),
            "text": text,
        },
    )
    return mark_safe(rendered.strip())


def render_help_heading(
    level: int, label: str, help_markup: str, heading_class: str = ""
) -> SafeString:
    """A heading with ``help_markup`` beside it (``_help_heading.html``).

    Args:
        level: The heading's level, 2 to 4.
        label: The heading's words.
        help_markup: The disclosure beside it, already rendered.
        heading_class: A class for the heading, if any.

    Returns:
        The heading's markup.
    """
    rendered = render_to_string(
        HELP_HEADING_TEMPLATE,
        {
            "level": level,
            "label": label,
            "help": help_markup,
            "heading_class": heading_class,
        },
    )
    return mark_safe(rendered.strip())


@register.simple_tag
def help_heading(
    level: int, label: str, key: str, text: str, heading_class: str = ""
) -> SafeString:
    """A heading named ``label`` with the (?) for ``text`` beside it.

    Args:
        level: The heading's level, 2 to 4.
        label: The heading's words, which also name the help's button.
        key: The help's name, carried as ``data-help``.
        text: The help; the heading stands alone when it is empty.
        heading_class: A class for the heading, if any.

    Returns:
        The heading's markup.
    """
    return render_help_heading(
        level, label, help_disclosure(key, label, text), heading_class
    )
