"""The adventure dashboard's encounter and monster endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of
:mod:`expeditions.encounters` and answers with what the change touched, drawn
again from the records: one figure's card for a change to that figure, the
panels for a change to what stands on the page, and the log with each.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponseBase

from characters.views.characters import pool_value
from common.helpers import _parse_json_body, database_integer

from . import encounters
from .models import ExpeditionEvent
from .services import ExpeditionRefusal
from .views import (
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
    card_answer,
    game_master_endpoint,
    panels_answer,
)
from .wording import words

#: What a change to the encounters draws again: the controls that made it
#: (so the name typed is cleared and the terrain rolled for is the one
#: chosen), the figures, and the log.
ENCOUNTER_CHANGE_PANELS = (PANEL_ENCOUNTERS, PANEL_MONSTERS, PANEL_LOG)
#: What a change that takes figures off the page draws again: a figure
#: removed, an encounter cleared.
FIGURES_GONE_PANELS = (PANEL_MONSTERS, PANEL_LOG)
#: A change to one figure that stays (its pools, its name, its numbers) draws
#: that figure's card again and no other: what is being typed on another
#: figure's card stays as it is.
FIGURE_CARD_TEMPLATE = "expeditions/_figure_card.html"

#: What the endpoints read off a request's body.
TERRAIN = "terrain"
BEAST = "beast"
CATEGORY = "category"
DIFFICULTY = "difficulty"
COUNT = "count"
NAME = "name"
FATIGUE = "fatigue"
BODY = "body"


def figure_card_name(figure_id: int) -> str:
    """What the page calls a figure's card (``data-expedition-card``)."""
    return f"figure-{figure_id}"


def _figure_card_answer(
    request: HttpRequest, pk: int, event: ExpeditionEvent, figure_id: int
) -> HttpResponseBase:
    """The answer to a change to one figure: its card, and the log."""

    def figure_card(context: dict):
        for group in context["encounter_groups"]():
            for card in group.cards:
                if card.figure.pk == figure_id:
                    return (
                        figure_card_name(figure_id),
                        FIGURE_CARD_TEMPLATE,
                        {"card": card},
                    )
        return None

    return card_answer(request, pk, event, figure_card)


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
    """Add beasts by hand: one named (``beast``), or one picked at random
    among a kind and a difficulty when no name is given."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = encounters.add_beasts(
        pk,
        request.user,
        count=_count(data.get(COUNT)),
        name=_text(data, BEAST),
        category=_text(data, CATEGORY),
        difficulty=_text(data, DIFFICULTY),
    )
    return panels_answer(request, pk, event, ENCOUNTER_CHANGE_PANELS)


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
    event = encounters.rename_figure(pk, request.user, figure_id, _text(data, NAME))
    return _figure_card_answer(request, pk, event, figure_id)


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
    return _figure_card_answer(request, pk, event, figure_id)


@game_master_endpoint
def figure_vary(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Vary a figure's numbers from the catalog's, within the bestiary's bounds."""
    event = encounters.vary_figure(pk, request.user, figure_id)
    return _figure_card_answer(request, pk, event, figure_id)


@game_master_endpoint
def figure_remove(request: HttpRequest, pk: int, figure_id: int) -> HttpResponseBase:
    """Take a figure off the dashboard."""
    event = encounters.remove_figure(pk, request.user, figure_id)
    return panels_answer(request, pk, event, FIGURES_GONE_PANELS)
