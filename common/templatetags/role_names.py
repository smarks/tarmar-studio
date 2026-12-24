"""Template tags: the two roles' names, from configuration (#198).

A builtin (settings.py's ``TEMPLATES`` ``builtins``), so every template has it
with no ``{% load %}``, and a tag rather than a context variable, so a partial
rendered with ``render_to_string`` and no request, or included with ``only``,
names the roles as a full page does:

    {% role_name "human" "formal" %}        the person running the table
    {% role_name "ai" "informal" %}         the AI, in a compact label
    {% role_name "human" "formal" as name %}  for a tag argument

``role_names_script`` writes the ``role-names`` block base.html hands to
api.js's ``roleName``. A configured sentence needs no block for its roles:
they were filled as its file loaded (:func:`common.wording.load_wording`).
"""

from __future__ import annotations

from django import template
from django.conf import settings
from django.utils.html import json_script
from django.utils.safestring import SafeString

register = template.Library()


@register.simple_tag
def role_name(role: str, form: str) -> str:
    """One role's name in one form.

    Args:
        role: ``"human"`` (who runs the table) or ``"ai"``.
        form: ``"formal"``, ``"formal_plural"``, ``"informal"`` or
            ``"informal_plural"``.

    Raises:
        AttributeError: The role or the form does not exist, so a typo fails
            the page instead of printing nothing.
    """
    return getattr(getattr(settings.ROLE_NAMES, role), form)


@register.simple_tag
def role_names_script() -> SafeString:
    """The page's ``role-names`` JSON block: both roles' names in every form."""
    return json_script(settings.ROLE_NAMES.as_json(), "role-names")
