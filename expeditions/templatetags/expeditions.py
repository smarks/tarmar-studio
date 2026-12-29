"""Template tags for the adventure dashboard (issue #427)."""

from collections.abc import Sequence

from django import template
from django.template import Context
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from battle.models import Battle
from battle.return_links import battle_address
from battle.wording import listed_markup
from characters.embedding import embedded_sheet_address
from characters.models import Character
from common.wording import fill_with_markup, link_markup

from ..action_view import ActionPanel, panel_of
from ..dice import dice_in_words
from ..log_entries import Coloured, LogEntry, coloured_entry_of, heading_of
from ..models import Expedition, ExpeditionEvent
from ..pickers import AddableRow, with_battles
from ..saves_waiting import waiting_at
from ..wording import of_turn, words
from ..workbench import WorkbenchReading

register = template.Library()


@register.simple_tag
def expeditions_menu_label() -> str:
    """What the site menu calls the dashboard: the list page's own title."""
    return words().list_page.title


@register.simple_tag
def said_of_turn(table: object, key: str, turn: int) -> str:
    """A sentence about a turn (:func:`expeditions.wording.of_turn`)."""
    return of_turn(table, key, turn)


@register.inclusion_tag("expeditions/_saves_waiting_at.html", takes_context=True)
def saves_waiting_at(context: Context, place: str) -> dict[str, object]:
    """The line that leads to the survival saves, at one place on the page
    (:func:`expeditions.saves_waiting.waiting_at`)."""
    return waiting_at(context, place)


@register.simple_tag
def action_panel(expedition: Expedition, bench: WorkbenchReading) -> ActionPanel:
    """The Action Resolution panel for a workbench read
    (:func:`expeditions.action_view.panel_of`)."""
    return panel_of(expedition, bench)


@register.filter
def editor_address(character_id: int) -> str:
    """A character's sheet as the dashboard's edit panel frames it (#427)."""
    return embedded_sheet_address(character_id)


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


@register.simple_tag
def held_by_battles(
    name: str, battles: Sequence[Battle], expedition: Expedition
) -> SafeString:
    """Which live battles on the hex board hold a fighter, each linked to its
    own page, which offers the way back to this expedition's dashboard.

    Args:
        name: The fighter's name.
        battles: The battles, at least one, in the order to name them.
        expedition: The expedition whose dashboard says so.
    """
    said = words().party_panel
    links = [
        link_markup(battle_address(battle.pk, expedition.pk), battle.name)
        for battle in battles
    ]
    if len(links) == 1:
        return fill_with_markup(said.in_battle, name=name, battle=links[0])
    return fill_with_markup(
        said.in_battles,
        name=name,
        count=str(len(links)),
        battles=listed_markup(links),
    )


@register.filter(name="with_battles")
def with_battles_filter(characters: Sequence[Character]) -> list[AddableRow]:
    """The Add a character rows, each with the live battles that hold the
    character (:func:`expeditions.pickers.with_battles`)."""
    return with_battles(characters)
