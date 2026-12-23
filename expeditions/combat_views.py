"""The adventure dashboard's combat endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of :mod:`expeditions.combat`
and answers with the combat panel drawn again from the records, and the log
where the change wrote a line: a stance taken and a turn begun do, and
arranging the table does not.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponseBase

from common.helpers import _parse_json_body

from . import combat
from .views import (
    PANEL_COMBAT,
    PANEL_LOG,
    game_master_endpoint,
    panels_answer,
    said_answer,
)
from .wording import words

#: What a change to the table's arrangement draws again, and what one that
#: wrote a line does.
ARRANGED_PANELS = (PANEL_COMBAT,)
HAPPENED_PANELS = (PANEL_COMBAT, PANEL_LOG)

#: What the endpoints read off a request's body.
ATTACKER = "attacker"
TARGET = "target"
ARC = "arc"
RANGE = "range"
MODIFIER = "modifier"
FIGHTER = "fighter"
STANCE = "stance"
TAKEN = "taken"
#: How a stance's form says a press takes it; anything else lets it go.
TAKES = "1"


@game_master_endpoint
def pair(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Set one fighter (``attacker``) against another (``target``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    pairing = combat.pair(pk, request.user, data.get(ATTACKER), data.get(TARGET))
    said = words().combat_panel.pair_title.format(
        attacker=combat.seat_name(pairing.attacker),
        target=combat.seat_name(pairing.target),
    )
    return said_answer(request, pk, said, ARRANGED_PANELS)


@game_master_endpoint
def unpair(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Take a pairing off the table."""
    combat.unpair(pk, request.user, pairing_id)
    return said_answer(request, pk, "", ARRANGED_PANELS)


@game_master_endpoint
def pairing_facts(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """State a pairing's arc, its range and the Game Master's modifier."""
    data, error = _parse_json_body(request)
    if error:
        return error
    pairing = combat.set_facts(
        pk,
        request.user,
        pairing_id,
        arc=data.get(ARC),
        range_hexes=data.get(RANGE),
        modifier=data.get(MODIFIER),
    )
    # What the row now reads, so a screen reader hears the number move.
    exchange = combat.read_exchange(pairing)
    return said_answer(request, pk, exchange.line or exchange.why_not, ARRANGED_PANELS)


@game_master_endpoint
def stance(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Have a fighter (``fighter``) take a stance (``stance``) or let it go."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.set_stance(
        pk,
        request.user,
        data.get(FIGHTER),
        data.get(STANCE),
        data.get(TAKEN) == TAKES,
    )
    return panels_answer(request, pk, event, HAPPENED_PANELS)


@game_master_endpoint
def next_turn(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Begin the next turn of combat."""
    event = combat.next_turn(pk, request.user)
    return panels_answer(request, pk, event, HAPPENED_PANELS)
