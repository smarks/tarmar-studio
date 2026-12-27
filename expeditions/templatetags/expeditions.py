"""Template tags for the adventure dashboard (issue #427)."""

from collections.abc import Sequence

from django import template
from django.template import Context
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from characters.models import Character

from ..dice import dice_in_words
from ..log_entries import Coloured, LogEntry, coloured_entry_of, heading_of
from ..models import ExpeditionEvent
from ..pickers import AddableRow, with_battles
from ..saves_waiting import waiting_at
from ..wording import words

register = template.Library()


@register.simple_tag
def expeditions_menu_label() -> str:
    """What the site menu calls the dashboard: the list page's own title."""
    return words().list_page.title


@register.inclusion_tag("expeditions/_saves_waiting_at.html", takes_context=True)
def saves_waiting_at(context: Context, place: str) -> dict[str, object]:
    """The line that leads to the survival saves, at one place on the page
    (:func:`expeditions.saves_waiting.waiting_at`)."""
    return waiting_at(context, place)


@register.filter
def log_entry(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """A log line as the log draws it: its heading and the detail under it,
    with how it came out marked
    (:func:`expeditions.log_entries.coloured_entry_of`)."""
    return coloured_entry_of(event)


@register.filter
def outcomes_coloured(line: Coloured | str) -> SafeString:
    """A line of a log entry, each outcome marked in it in its colour's own
    element. A line that is words alone, as the combat workbench's are, is
    those words."""
    if isinstance(line, str):
        return format_html("{}", line)
    return format_html_join(
        "",
        "{}",
        (
            (
                format_html(
                    '<span class="expedition-outcome is-{}">{}</span>',
                    piece.tone,
                    piece.words,
                )
                if piece.tone is not None
                else piece.words,
            )
            for piece in line.pieces
        ),
    )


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
