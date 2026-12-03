"""Template tag: a configured sentence with its ``{names}`` filled.

The site's wording is configuration (the house rule of 2026-10-17, issue
#77), and a sentence names what it needs in braces (``common.wording``). A
template fills one the way code does::

    {% load wording %}{% filled setup_words.discard_draft name=draft.name %}

The result is escaped like any other variable the template prints.
"""

from __future__ import annotations

from django import template

register = template.Library()


@register.simple_tag
def filled(sentence: str, **fields: object) -> str:
    """``sentence`` with each ``{name}`` it uses filled from ``fields``.

    Args:
        sentence: A configured sentence.
        **fields: What fills its ``{names}``.

    Returns:
        The sentence, filled.
    """
    return sentence.format(**fields)
