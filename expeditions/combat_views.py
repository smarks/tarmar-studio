"""The adventure dashboard's combat endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of :mod:`expeditions.combat`
and answers with the combat panel drawn again from the records, and the log
where the change wrote a line: a stance taken and a turn begun do, and
arranging the table does not.
"""

from __future__ import annotations

import re

from django.http import HttpRequest, HttpResponseBase

from common.helpers import _parse_json_body

from . import combat, falls, resolve
from . import undo as undoing
from .dice import Owed
from .views import (
    PANEL_COMBAT,
    PANEL_DAYS,
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
    PANEL_PARTY,
    RESOLVED_ALL_OUTCOME,
    game_master_endpoint,
    outcome_answer,
    panels_answer,
    said_answer,
)
from .wording import words

#: What a change to the table's arrangement draws again, and what one that
#: wrote a line does.
ARRANGED_PANELS = (PANEL_COMBAT,)
HAPPENED_PANELS = (PANEL_COMBAT, PANEL_LOG)

#: What an action resolved draws again: whoever it struck has a card in the
#: party panel or the monsters panel, and both sides have one on the table.
ACTION_PANELS = (PANEL_PARTY, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)
#: An undo may put back anything the dashboard changed: every panel a change
#: draws.
UNDO_PANELS = (
    PANEL_PARTY,
    PANEL_ENCOUNTERS,
    PANEL_MONSTERS,
    PANEL_DAYS,
    PANEL_COMBAT,
    PANEL_LOG,
)

#: What the endpoints read off a request's body.
ATTACKER = "attacker"
TARGET = "target"
ARC = "arc"
RANGE = "range"
MODIFIER = "modifier"
FIGHTER = "fighter"
STANCE = "stance"
TAKEN = "taken"
LETTER = "letter"
TOTAL = "total"
ROLLED_HERE = "rolled_here"
CAUSE = "cause"
HELD = "held"
TURN = "turn"
SEQUENCE = "sequence"

#: A whole number as a form sends one: a sign and digits, of any length.
_WHOLE = re.compile(r"[+-]?[0-9]+")


def _whole(given: object) -> object:
    """A whole number off a request's body, however large or small.

    Returns:
        The integer, for an ``int`` (no ``bool``) or text that writes one;
        anything else as it came, for the service to refuse in its words.
        Not held to any range here: the service's refusal says the range.
    """
    if isinstance(given, str) and _WHOLE.fullmatch(given.strip()):
        return int(given.strip())
    return given


#: How a stance's form says a press takes it; anything else lets it go.
TAKES = "1"
LETS_GO = "0"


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
    # The form sends one of two words; a caller may send true or false.
    # Anything else is passed on as it came, for the service to refuse: read
    # as "not taken", it would let a stance go.
    event = combat.set_stance(
        pk,
        request.user,
        data.get(FIGHTER),
        data.get(STANCE),
        _yes_or_no(data.get(TAKEN)),
    )
    if event is None:
        return said_answer(
            request, pk, words().combat_panel.stance_unchanged, ARRANGED_PANELS
        )
    return panels_answer(request, pk, event, HAPPENED_PANELS)


def _yes_or_no(given: object) -> object:
    """The form's own yes or no as true or false; a caller may send either
    plainly. Anything else as it came, for the service to refuse."""
    if isinstance(given, str):
        return {TAKES: True, LETS_GO: False}.get(given, given)
    return given


@game_master_endpoint
def rolled_here(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Say whether the site rolls a member's (``fighter``) dice when every
    attack is resolved at once (``rolled_here``), or their player does."""
    data, error = _parse_json_body(request)
    if error:
        return error
    wanted = _yes_or_no(data.get(ROLLED_HERE))
    name, changed = combat.set_rolled_here(pk, request.user, data.get(FIGHTER), wanted)
    said = words().combat_panel
    if not changed:
        sentence = said.rolled_unchanged
    elif wanted:
        sentence = said.rolled_here_said
    else:
        sentence = said.rolled_at_table_said
    return said_answer(request, pk, sentence.format(name=name), ARRANGED_PANELS)


@game_master_endpoint
def next_turn(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Begin the turn after the one the page was showing (``turn``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.next_turn(pk, request.user, _whole(data.get(TURN)))
    return panels_answer(request, pk, event, HAPPENED_PANELS)


@game_master_endpoint
def resolve_pairing(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Resolve a pairing's attack, or the option of the engine's menu its
    body names (``letter``), with the server's dice."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = resolve.act(pk, request.user, pairing_id, data.get(LETTER))
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def state_die(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Take one total thrown at the table (``total``) for a pairing's blow.

    Answers with the action resolved, when the engine asks for no more; else
    with the row drawn again, asking for the next die.
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    outcome = resolve.state_die(
        pk, request.user, pairing_id, _whole(data.get(TOTAL)), _whole(data.get(HELD))
    )
    if isinstance(outcome, Owed):
        return said_answer(
            request,
            pk,
            words().combat_panel.owed_said.format(
                dice=outcome.dice, purpose=outcome.purpose
            ),
            ARRANGED_PANELS,
        )
    return panels_answer(request, pk, outcome, ACTION_PANELS)


@game_master_endpoint
def start_over(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Let go of the dice stated for a pairing's blow."""
    said = words().combat_panel
    held = combat.start_over(pk, request.user, pairing_id)
    return said_answer(
        request, pk, said.started_over if held else said.nothing_held, ARRANGED_PANELS
    )


@game_master_endpoint
def resolve_all(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Resolve every monster's and person's paired attack, in order.

    The answer shows how many were resolved, and which were passed over and
    why, under the button as well as in the live status. A press that
    resolves nothing is refused, in words that say why.
    """
    resolved = resolve.resolve_all(pk, request.user)
    said = words().combat_panel
    count = len(resolved.events)
    line = (
        said.resolved_some.format(
            count=count, passed=said.passed_over_joiner.join(resolved.passed_over)
        )
        if resolved.passed_over
        else said.resolved_all.format(count=count)
    )
    return outcome_answer(
        request, pk, line, ACTION_PANELS, {RESOLVED_ALL_OUTCOME: line}
    )


@game_master_endpoint
def end_combat(request: HttpRequest, pk: int) -> HttpResponseBase:
    """End the fight at the table: each fight's history line, and the table
    cleared."""
    event = combat.end_combat(pk, request.user)
    if event is None:
        return said_answer(
            request, pk, words().combat_panel.no_combat_to_end, ARRANGED_PANELS
        )
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def undo(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Undo the line the page said Undo would take back (``sequence``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = undoing.undo(pk, request.user, _whole(data.get(SEQUENCE)))
    return panels_answer(request, pk, event, UNDO_PANELS)


@game_master_endpoint
def fighter_save(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Roll the survival save a fighter (``fighter``) owes."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.roll_save(pk, request.user, data.get(FIGHTER))
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def fighter_mark_dead(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Record a fighter's (``fighter``) death, with its cause (``cause``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.mark_dead(pk, request.user, data.get(FIGHTER), data.get(CAUSE))
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def fighter_revive(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Bring a dead fighter (``fighter``) back to life."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.revive(pk, request.user, data.get(FIGHTER))
    return panels_answer(request, pk, event, ACTION_PANELS)
