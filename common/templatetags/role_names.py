"""Template tags: the two roles' names, from configuration (#198).

A builtin (settings.py's ``TEMPLATES`` ``builtins``), so every template has it
with no ``{% load %}``, and a tag rather than a context variable, so a partial
rendered with ``render_to_string`` and no request, or included with ``only``,
names the roles as a full page does:

    {% role_name "human" "formal" %}        the person running the table
    {% role_name "ai" "informal" %}         the AI, in a compact label
    {% role_name "human" "formal" as name %}  for a tag argument

``role_names_script`` writes the ``role-names`` block base.html hands to
api.js's ``roleName``, and the ``role-placeholders`` block its
``filledWithRoleNames`` fills a configured sentence's ``{game_master}``,
``{dm}`` and ``{ai_game_master}`` from, as
:func:`common.roles.with_role_names` does on the server.
"""

from __future__ import annotations

from django import template
from django.conf import settings
from django.utils.html import format_html, json_script
from django.utils.safestring import SafeString

from common.role_names import role_placeholders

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
    """The page's ``role-names`` and ``role-placeholders`` JSON blocks.

    ``role-names`` holds both roles' names in every form; ``role-placeholders``
    holds each role placeholder with the name it stands for
    (:func:`common.role_names.role_placeholders`), so a script fills a
    sentence's roles with the server's own mapping, written once.
    """
    return format_html(
        "{}\n    {}",
        json_script(settings.ROLE_NAMES.as_json(), "role-names"),
        json_script(role_placeholders(settings.ROLE_NAMES), "role-placeholders"),
    )
