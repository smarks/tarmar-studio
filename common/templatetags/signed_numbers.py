"""Template filter: a modifier written with its sign (#342).

    {% load signed_numbers %}{{ character.dex_modifier|signed }}

The site's one rule for a signed number (:func:`common.signed_numbers.signed`),
so a template never writes the sign out itself.
"""

from __future__ import annotations

from django import template

from common.signed_numbers import signed as signed_number

register = template.Library()


@register.filter
def signed(value: int) -> str:
    """``+2``, ``+0`` or ``−3`` (:func:`common.signed_numbers.signed`)."""
    return signed_number(value)
