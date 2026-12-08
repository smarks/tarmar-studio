"""Template tag: a configured sentence with its ``{names}`` filled.

The site's wording is configuration (the house rule of 2026-10-17, issue
#77), and a sentence names what it needs in braces (``common.wording``). A
template fills one the way code does::

    {% load wording %}{% filled setup_words.discard_draft name=draft.name %}

A role a sentence names (``{game_master}``, ``{dm}``, ``{ai_game_master}``)
is filled with the configured role name, as code fills it
(:func:`common.roles.with_role_names`), so a template passes only the
sentence's other names.

The result is escaped like any other variable the template prints.
"""

from __future__ import annotations

from django import template

from common.roles import with_role_names

register = template.Library()


@register.simple_tag
def filled(sentence: str, **fields: object) -> str:
    """``sentence`` with its role names and each ``{name}`` from ``fields`` filled.

    Args:
        sentence: A configured sentence.
        **fields: What fills its other ``{names}``.

    Returns:
        The sentence, filled.

    Raises:
        TypeError: A field shares a role placeholder's name
            (:func:`common.roles.with_role_names`).
    """
    return with_role_names(sentence, **fields)
