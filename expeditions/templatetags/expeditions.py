"""Template tags for the adventure dashboard (issue #427)."""

from django import template

from ..wording import words

register = template.Library()


@register.simple_tag
def expeditions_menu_label() -> str:
    """What the site menu calls the dashboard: the list page's own title."""
    return words().list_page.title
