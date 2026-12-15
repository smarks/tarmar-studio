"""Template tag: render a small `?` disclosure with help text for a game term."""

from django import template
from django.utils.safestring import SafeString, mark_safe

from battle.services import unarmed_line
from characters.help_text import help_text
from characters.help_text import injury_table_words as filled_injury_table_words
from characters.refusal_words import InjuryTableWords
from common.templatetags.help_disclosure import help_disclosure

register = template.Library()


@register.simple_tag
def help_for(key: str, label: str = "") -> SafeString:
    """Render the inline help disclosure for `key`.

    Returns an empty string when no entry exists, so callers can drop the tag
    next to any labelled element without conditionals. Help text is treated as
    trusted authored content (lives in characters/help_text.py, never reaches
    user input), so the body isn't HTML-escaped — future entries can include
    links or emphasis if needed. The markup is every page's one help
    disclosure (:func:`common.templatetags.help_disclosure.help_disclosure`).

    Args:
        key: The help_text entry.
        label: The words on screen the help is for, which name its button
            ("Help for STR"); the key, spaced, when none is given.

    Returns:
        The disclosure, carrying its key as ``data-help`` for a page or a
        test to find it by, whatever its button is called.
    """
    text = help_text().get(key)
    if not text:
        return SafeString("")
    return help_disclosure(key, label or key.replace("_", " "), mark_safe(text))


@register.simple_tag
def injury_table_words() -> InjuryTableWords:
    """The injury table's configured words, for the sheet's readout (#372)."""
    return filled_injury_table_words()


@register.simple_tag
def unarmed_for(name: str) -> str:
    """That ``name`` carries no weapon and would fight bare-handed.

    The sheet's gear step (issue #844), in the configured words the session's
    Battle tab uses (``[services] unarmed_one``, issue #136). Escaped by the
    template, as any string a simple tag returns is.
    """
    return unarmed_line([name])
