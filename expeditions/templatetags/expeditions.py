"""Template tags for the adventure dashboard (issue #427)."""

from collections.abc import Sequence

from django import template

from characters.models import Character

from ..dice import dice_in_words
from ..log_entries import LogEntry, entry_of, heading_of
from ..models import ExpeditionEvent
from ..pickers import AddableRow, with_battles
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


@register.filter(name="heading_of")
def heading_of_filter(event: ExpeditionEvent) -> str:
    """How a line is named wherever it is quoted
    (:func:`expeditions.log_entries.heading_of`)."""
    return heading_of(event)


@register.filter(name="dice_in_words")
def dice_in_words_filter(specification: str) -> str:
    """Dice as the dashboard names them
    (:func:`expeditions.dice.dice_in_words`)."""
    return dice_in_words(specification)


@register.filter(name="with_battles")
def with_battles_filter(characters: Sequence[Character]) -> list[AddableRow]:
    """The Add a character rows, each with the live battle that holds the
    character (:func:`expeditions.pickers.with_battles`)."""
    return with_battles(characters)
