"""The adventure dashboard's combat endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of :mod:`expeditions.combat`
and answers with the combat panel drawn again from the records, and the log
where the change wrote a line: a stance taken, a fighter made ready to
shoot again and a turn begun do, and arranging the table does not.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import Any

from django.http import HttpRequest, HttpResponseBase
from django.shortcuts import redirect

from common.helpers import _parse_json_body

from . import combat, damage_set, due, falls, workbench
from . import undo as undoing
from .due import ASKED, HELD, KEY, OTHER_ROLLS, SEEN, SET_OF_ROLLS, SHOWN, TOTAL
from .log_entries import heading_of, said_together
from .models import Expedition, ExpeditionEvent
from .panels import (
    ACTION_PANELS,
    ARRANGED_PANELS,
    HAPPENED_PANELS,
    TURN_PANELS,
    UNDO_PANELS,
)
from .services import ExpeditionRefusal, MovedOn
from .views import (
    game_master_endpoint,
    panels_answer,
    said_answer,
    set_answer,
    whole_number,
)
from .wording import words

#: What the endpoints read off a request's body.
FIGHTER = "fighter"
STANCE = "stance"
TAKEN = "taken"
CAUSE = "cause"
TURN = "turn"
#: Whom End turn's question named, as the page sends it back.
WITHOUT = "without"
#: The box End turn's question is ticked in on a page with no scripts.
CONFIRMED = "confirmed"
SEQUENCE = "sequence"
INTO = "into"
#: The losses a blow's damage is set to by hand.
FATIGUE = "fatigue"
BODY = "body"

#: The dice Start over's page showed as held.
STATED = "stated"


#: How a stance's form says a press takes it; anything else lets it go.
TAKES = "1"
LETS_GO = "0"


@game_master_endpoint
def unpair(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Take a pairing off the table."""
    combat.unpair(pk, request.user, pairing_id)
    return said_answer(request, pk, "", ARRANGED_PANELS)


def _yes_or_no(given: object) -> object:
    """The form's own yes or no as true or false; a caller may send either
    plainly. Anything else as it came, for the service to refuse."""
    if isinstance(given, str):
        return {TAKES: True, LETS_GO: False}.get(given, given)
    return given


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


@game_master_endpoint
def make_ready(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make a fighter (``fighter``) ready to shoot again, by the Game
    Master's word, from a card showing them as ready as ``seen`` says."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.make_ready(pk, request.user, data.get(FIGHTER), data.get(SEEN))
    return panels_answer(request, pk, event, HAPPENED_PANELS)


@game_master_endpoint
def next_turn(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Begin the turn after the one the page was showing (``turn``).

    What is drawn again is :data:`expeditions.panels.TURN_PANELS`.
    """
    return _turn_answer(
        request,
        pk,
        lambda data: combat.next_turn(pk, request.user, whole_number(data.get(TURN))),
    )


@game_master_endpoint
def end_turn(request: HttpRequest, pk: int) -> HttpResponseBase:
    """End the turn the page was showing (``turn``) without those its
    question named (``without``), and begin the next. Answered as
    :func:`next_turn` is. An ordinary form, from a page with no script to ask
    the question, says it was answered (``confirmed``)."""

    def end(data: dict[str, Any]) -> ExpeditionEvent:
        answered = not _is_a_form(request) or data.get(CONFIRMED)
        return combat.end_turn(
            pk,
            request.user,
            whole_number(data.get(TURN)),
            data.get(WITHOUT) if answered else None,
        )

    return _turn_answer(request, pk, end)


def _is_a_form(request: HttpRequest) -> bool:
    """Whether a press came as an ordinary form, from a page with no scripts,
    and not as the JSON ``expedition.js`` sends."""
    return request.content_type in (
        "application/x-www-form-urlencoded",
        "multipart/form-data",
    )


def _turn_answer(
    request: HttpRequest, pk: int, begin: Callable[[dict[str, Any]], ExpeditionEvent]
) -> HttpResponseBase:
    """The answer to a press that begins a turn: the panels drawn again; or,
    for an ordinary form, the dashboard as it now stands, whether the turn
    was begun or the page had fallen behind.

    Args:
        request: The press.
        pk: The expedition's primary key.
        begin: Begins the turn, given what the press sent.
    """
    if _is_a_form(request):
        # From a page fallen behind, the dashboard as it now stands is the
        # answer, as the panels drawn again are to a page's script.
        with suppress(MovedOn):
            begin(request.POST.dict())
        return redirect(Expedition.objects.get(pk=pk))
    data, error = _parse_json_body(request)
    if error:
        return error
    return panels_answer(request, pk, begin(data), TURN_PANELS)


@game_master_endpoint
def roll_initiative(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Put rolls for the turn's initiative on the record. Draws again what
    Next turn does, since both are begun from the same page.

    Accept sends one fighter's roll as the page showed it (``key``,
    ``shown``, ``asked``) and the number in its box (``total``), and one of
    the party's sends the folded rolls beside it (``others``, a list of the
    same), which the last of the party's takes with it. Accept all sends
    every one of them together (``rolls``, likewise).

    What it leaves waiting goes on waiting: these are the presses that say
    which rolls to take, so nothing more is taken after them
    (:func:`expeditions.due.take_the_others_initiative`)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    if SET_OF_ROLLS in data:
        event = due.accept_all_initiative(
            pk, request.user, _set_shown(data[SET_OF_ROLLS])
        )
    else:
        event = due.accept_initiative(
            pk,
            request.user,
            _roll_shown(data),
            _set_shown(data[OTHER_ROLLS]) if OTHER_ROLLS in data else None,
        )
    return said_answer(request, pk, heading_of(event), TURN_PANELS)


def _roll_shown(data: dict[str, Any]) -> due.RollShown:
    """One roll as the page showed it, and the number in its box."""
    return due.RollShown(
        key=data.get(KEY),
        total=whole_number(data.get(TOTAL)),
        shown=data.get(SHOWN),
        asked=data.get(ASKED),
    )


def _set_shown(given: object) -> list[due.RollShown]:
    """The rolls of a set as the page showed them.

    Raises:
        ExpeditionRefusal: They are not a list of rolls, which no page of the
            dashboard's own sends.
    """
    if not isinstance(given, list) or not all(isinstance(one, dict) for one in given):
        raise ExpeditionRefusal(words().refusals.nothing_seen)
    return [_roll_shown(one) for one in given]


@game_master_endpoint
def set_initiative(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Set one fighter's initiative total for the turn by hand (``fighter``,
    ``total``), from a page showing the order as ``seen``."""
    data, error = _parse_json_body(request)
    if error:
        return error
    outcome = combat.set_initiative(
        pk,
        request.user,
        data.get(SEEN),
        data.get(FIGHTER),
        whole_number(data.get(TOTAL)),
    )
    return set_answer(request, pk, outcome, TURN_PANELS)


@game_master_endpoint
def workbench_choose(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make one choice on the combat workbench: the form sends every control
    it holds, with the draft as the page showed it (``seen``). Nothing at
    the table changes and no line is written."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.choose(pk, request.user, data.get(SEEN), data)
    return said_answer(request, pk, workbench.said_of(read), ARRANGED_PANELS)


@game_master_endpoint
def workbench_next_actor(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Move the workbench to the next fighter in the turn's order who can
    act: the movement order once initiative is rolled, the Actions order
    before."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.next_actor(pk, request.user, data.get(SEEN))
    return said_answer(request, pk, workbench.said_of(read), ARRANGED_PANELS)


def _bench_shown(data: dict[str, Any]) -> due.BenchShown:
    """What the page was showing of the workbench and of its roll."""
    return due.BenchShown(
        seen=data.get(SEEN),
        held=whole_number(data.get(HELD)),
        asked=data.get(ASKED),
        key=data.get(KEY),
        shown=data.get(SHOWN),
    )


@game_master_endpoint
def workbench_state(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Accept the roll the workbench shows (``key``, as ``shown``) with the
    number in its box (``total``): the site's own, or one thrown at the table.
    The first commits the choices, and the last writes the action. The page
    sends the draft, the dice held and the roll asked for as it showed them."""
    data, error = _parse_json_body(request)
    if error:
        return error
    accepted = due.accept(
        pk, request.user, _bench_shown(data), whole_number(data.get(TOTAL))
    )
    if isinstance(accepted, ExpeditionEvent):
        return panels_answer(request, pk, accepted, ACTION_PANELS)
    return said_answer(request, pk, workbench.dice_said(accepted), ARRANGED_PANELS)


@game_master_endpoint
def reroll(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Throw a roll the page shows (``key``, as ``shown``) again, before it
    is accepted: the workbench's, or a fighter's for initiative or a survival
    save. Nothing is held and no line is written."""
    data, error = _parse_json_body(request)
    if error:
        return error
    proposal = due.reroll(pk, request.user, data.get(KEY), data.get(SHOWN))
    said = words().roll.thrown_again.format(total=due.shown_total(proposal))
    return said_answer(request, pk, said, ARRANGED_PANELS)


@game_master_endpoint
def workbench_resolve(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Resolve the action chosen on the workbench: one that rolls no dice, or
    whose dice are all held. From a roll's "Accept, roll the rest", which names the roll
    (``key``), the number in its box (``total``) is accepted and the site
    rolls every die that follows, in the same press. The page sends the
    draft, the dice held and the roll asked for as it showed them."""
    data, error = _parse_json_body(request)
    if error:
        return error
    page = _bench_shown(data)
    if page.key is None:
        event = workbench.resolve_chosen(
            pk, request.user, page.seen, page.held, page.asked
        )
    else:
        event = due.accept_all(pk, request.user, page, whole_number(data.get(TOTAL)))
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def workbench_set_damage(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Set the damage of the blow the workbench shows resolved by hand: the
    action's line (``sequence``), the line its damage stood on as the page
    showed it (``seen``), and the Fatigue and Body it takes."""
    data, error = _parse_json_body(request)
    if error:
        return error
    outcome = damage_set.set_damage(
        pk,
        request.user,
        whole_number(data.get(SEQUENCE)),
        whole_number(data.get(SEEN)),
        whole_number(data.get(FATIGUE)),
        whole_number(data.get(BODY)),
    )
    return set_answer(request, pk, outcome, ACTION_PANELS)


@game_master_endpoint
def start_over(request: HttpRequest, pk: int, pairing_id: int) -> HttpResponseBase:
    """Let go of the dice stated for a pairing's blow: the ones the page
    was showing as held (``stated``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    said = words().combat_panel
    held = combat.start_over(pk, request.user, pairing_id, data.get(STATED))
    return said_answer(
        request, pk, said.started_over if held else said.nothing_held, ARRANGED_PANELS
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
    """Undo the line the page said Undo would take back (``sequence``); for a
    turn begun, once the page has asked whether to go back into the turn it
    names (``into``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = undoing.undo(
        pk,
        request.user,
        whole_number(data.get(SEQUENCE)),
        whole_number(data.get(INTO)),
    )
    return panels_answer(request, pk, event, UNDO_PANELS)


@game_master_endpoint
def fighter_save(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make survival saves.

    Accept sends one fighter's save as the page showed it (``key``,
    ``shown``, ``asked``) and the number in its box (``total``). Accept all
    sends every one of them together (``rolls``, a list of the same).
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    if SET_OF_ROLLS in data:
        lines = due.accept_all_saves(pk, request.user, _set_shown(data[SET_OF_ROLLS]))
        return said_answer(
            request, pk, said_together(*map(heading_of, lines)), ACTION_PANELS
        )
    event = due.accept_save(pk, request.user, _roll_shown(data))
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
