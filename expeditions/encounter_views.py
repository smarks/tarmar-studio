"""The adventure dashboard's encounter and monster endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of
:mod:`expeditions.encounters` and answers with what the change touched, drawn
again from the records: one figure's card for a change to that figure, the
panels for a change to what stands on the page, and the log with each.
"""

from __future__ import annotations

from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from characters.views.characters import pool_value
from common.helpers import _parse_json_body, database_integer
from gm.character_sheet import CharacterSheet

from . import encounters, person_tables, refine
from .log_entries import heading_of
from .models import Expedition
from .panels import drawn
from .services import ExpeditionRefusal
from .views import (
    PANEL_COMBAT,
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
    card_answer,
    game_master_endpoint,
    game_master_page,
    panels_answer,
)
from .wording import words

#: What a change to the encounters draws again: the controls that made it
#: (so the name typed is cleared and the terrain rolled for is the one
#: chosen), the figures, and the log.
ENCOUNTER_CHANGE_PANELS = drawn(
    PANEL_ENCOUNTERS,
    PANEL_MONSTERS,
    PANEL_COMBAT,
    PANEL_LOG,
)
#: What a change that takes figures off the page draws again: a figure
#: removed, an encounter cleared.
FIGURES_GONE_PANELS = drawn(PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)
#: A change to one figure that stays (its pools, its name, its numbers) draws
#: that figure's card again and no other: what is being typed on another
#: figure's card stays as it is.
FIGURE_CARD_TEMPLATE = "expeditions/_figure_card.html"
#: The same for a figure that is a person: their character's own figures.
PERSON_CARD_TEMPLATE = "expeditions/_person_card.html"

#: What the endpoints read off a request's body.
TERRAIN = "terrain"
BEAST = "beast"
PERSON = "person"
CATEGORY = "category"
DIFFICULTY = "difficulty"
COUNT = "count"
NAME = "name"
FATIGUE = "fatigue"
BODY = "body"
#: What the person check answers: the refusal "add a person" would give for
#: what is written, or "" when it would take it.
REFUSAL = "refusal"


def figure_card_name(figure_id: int) -> str:
    """What the page calls a figure's card (``data-expedition-card``)."""
    return f"figure-{figure_id}"


def _figure_card_answer(
    request: HttpRequest, pk: int, said: str, figure_id: int, *, logged: bool = True
) -> HttpResponseBase:
    """The answer to a change to one figure: its card, and the log.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        said: What the page says of it: the log line the change wrote.
        figure_id: The figure.
        logged: False when nothing was written to the log, which is then
            not drawn again.
    """

    def figure_card(context: dict):
        for group in context["encounter_groups"]():
            for card in group.cards:
                if card.figure.pk == figure_id:
                    template = (
                        PERSON_CARD_TEMPLATE if card.person else FIGURE_CARD_TEMPLATE
                    )
                    return figure_card_name(figure_id), template, {"card": card}
        return None

    return card_answer(request, pk, said, figure_card, logged=logged)


def _text(data: dict, key: str) -> str:
    """A body's value as text; anything that is not text is none given."""
    value = data.get(key)
    return value if isinstance(value, str) else ""


def _count(raw: object) -> int:
    """How many to add, off a request body.

    Raises:
        ExpeditionRefusal: It is not a whole number.
    """
    try:
        return database_integer(raw)
    except ValueError:
        raise ExpeditionRefusal(
            words().refusals.count_out_of_range.format(
                maximum=encounters.MAX_ADDED_AT_ONCE
            )
        ) from None


@game_master_endpoint
def encounter_roll(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Roll an encounter for a terrain on the wilderness tables."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = encounters.roll_encounter(pk, request.user, _text(data, TERRAIN))
    return panels_answer(request, pk, event, ENCOUNTER_CHANGE_PANELS)


@game_master_endpoint
def beasts_add(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Add beasts by hand, by the beast's name (``beast``).

    A name that is missing, blank or no text is refused: this address never
    picks a beast itself. :func:`beasts_add_random` does.
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    event = encounters.add_beasts(
        pk, request.user, name=_text(data, BEAST), count=_count(data.get(COUNT))
    )
    return panels_answer(request, pk, event, ENCOUNTER_CHANGE_PANELS)


@game_master_endpoint
def beasts_add_random(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Add a beast picked at random among a kind and a difficulty."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = encounters.add_random_beasts(
        pk,
        request.user,
        count=_count(data.get(COUNT)),
        category=_text(data, CATEGORY),
        difficulty=_text(data, DIFFICULTY),
    )
    return panels_answer(request, pk, event, ENCOUNTER_CHANGE_PANELS)


@game_master_endpoint
def people_add(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Add people by hand: an archetype or a calling (``person``), and how
    many. Each is a generated character, rolled with the site's dice."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = encounters.add_people(
        pk, request.user, calling=_text(data, PERSON), count=_count(data.get(COUNT))
    )
    return panels_answer(request, pk, event, ENCOUNTER_CHANGE_PANELS)


@require_GET
@game_master_page
def person_check(request: HttpRequest, pk: int) -> JsonResponse:
    """Whether "add a person" would take who is written (``person``): the
    refusal :func:`expeditions.encounters.person_asked_for` gives, or none.

    Reads only, for the box to switch its Add as the Game Master types
    (#493): only the server knows every calling it can build a person as.
    The add itself still holds what it is sent to the same rule.
    """
    get_object_or_404(Expedition, pk=pk, is_deleted=False)
    try:
        encounters.person_asked_for(request.GET.get(PERSON, ""))
    except ExpeditionRefusal as refusal:
        return JsonResponse({REFUSAL: str(refusal)})
    return JsonResponse({REFUSAL: ""})


@game_master_endpoint
def encounter_clear(
    request: HttpRequest, pk: int, encounter_id: int
) -> HttpResponseBase:
    """Clear an encounter that is over from the dashboard."""
    event = encounters.clear_encounter(pk, request.user, encounter_id)
    return panels_answer(request, pk, event, FIGURES_GONE_PANELS)


@game_master_endpoint
def figure_rename(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Give a figure another name."""
    data, error = _parse_json_body(request)
    if error:
        return error
    name = _text(data, NAME)
    event = encounters.rename_figure(pk, request.user, figure_id, name)
    if event is None:
        # Its own name, unchanged: said plainly, with the card drawn again,
        # and no log line, since nothing changed.
        said = words().monsters_panel.name_unchanged.format(name=name.strip())
        return _figure_card_answer(request, pk, said, figure_id, logged=False)
    return _figure_card_answer(request, pk, heading_of(event), figure_id)


@game_master_endpoint
def figure_pools(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Set a monster's current Fatigue and/or Body."""
    data, error = _parse_json_body(request)
    if error:
        return error
    # Read as a member's pools are (pool_value), so the two boxes refuse a
    # figure that is no number in the same words.
    event = encounters.set_figure_pools(
        pk,
        request.user,
        figure_id,
        fatigue=pool_value(data, FATIGUE),
        body=pool_value(data, BODY),
    )
    return _figure_card_answer(request, pk, heading_of(event), figure_id)


@game_master_endpoint
def figure_vary(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Vary a figure's numbers from the catalog's, within the bestiary's bounds."""
    event = encounters.vary_figure(pk, request.user, figure_id)
    return _figure_card_answer(request, pk, heading_of(event), figure_id)


@game_master_endpoint
def figure_refine(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Change a monster's own stat block to what the Refine form holds."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = refine.refine_figure(pk, request.user, figure_id, data)
    if event is None:
        # Saved with nothing changed: said plainly, with the card drawn
        # again, and no log line.
        said = words().monsters_panel.refine_unchanged
        return _figure_card_answer(request, pk, said, figure_id, logged=False)
    return _figure_card_answer(request, pk, heading_of(event), figure_id)


@game_master_endpoint
def figure_tables_roll(
    request: HttpRequest, pk: int, figure_id: int
) -> HttpResponseBase:
    """Roll the canon's tables for a person met, for one person."""
    event = person_tables.roll_person_tables(pk, request.user, figure_id)
    return _figure_card_answer(request, pk, heading_of(event), figure_id)


@game_master_endpoint
def figure_remove(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Take a figure off the dashboard."""
    event = encounters.remove_figure(pk, request.user, figure_id)
    return panels_answer(request, pk, event, FIGURES_GONE_PANELS)


@require_GET
@game_master_page
def figure_sheet(request: HttpRequest, pk: int, figure_id: int) -> HttpResponse:
    """A person's whole sheet, for the dashboard's drawer.

    A 404 for a figure that does not stand on this expedition's dashboard,
    for a monster (which has no sheet: its card is its whole stat block),
    and for a person whose character has been deleted.
    """
    expedition = get_object_or_404(Expedition, pk=pk, is_deleted=False)
    figure = (
        expedition.figures.select_related("character")
        .filter(pk=figure_id, encounter__cleared_at__isnull=True)
        .first()
    )
    character = figure.character if figure is not None else None
    if character is None or character.is_deleted:
        raise Http404(words().refusals.not_found)
    return render(
        request,
        "expeditions/_sheet_drawer.html",
        {
            "sheet": CharacterSheet.from_character(character),
            "words": words().dashboard,
        },
    )
