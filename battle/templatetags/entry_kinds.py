"""Template tag: the setup roster's entry kinds, by name (#337).

The setup page's forms post a roster entry's ``kind``, which
:func:`battle.services.add_draft_entry` reads against the same constants. The
templates take the values from there rather than typing them again:

    {% load entry_kinds %}{% entry_kinds as kinds %}
    <input type="hidden" name="kind" value="{{ kinds.fighter }}">
"""

from __future__ import annotations

from types import SimpleNamespace

from django import template

from battle.services import ENTRY_KINDS

register = template.Library()


@register.simple_tag
def entry_kinds() -> SimpleNamespace:
    """The roster entry kinds :data:`battle.services.ENTRY_KINDS` names."""
    return ENTRY_KINDS
