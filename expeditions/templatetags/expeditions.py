"""Template tags for the adventure dashboard (issue #427)."""

from django import template

from ..log_entries import LogEntry, entry_of
from ..models import ExpeditionEvent
from ..wording import words

register = template.Library()


@register.simple_tag
def expeditions_menu_label() -> str:
    """What the site menu calls the dashboard: the list page's own title."""
    return words().list_page.title


@register.filter
def log_entry(event: ExpeditionEvent) -> LogEntry:
    """A log line as the log draws it: its heading and the detail under it
    (:func:`expeditions.log_entries.entry_of`)."""
    return entry_of(event)
