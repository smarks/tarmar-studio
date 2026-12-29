"""The adventure dashboard's combat endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`fight_endpoint`) that
calls one function of a service module (:mod:`expeditions.combat`,
:mod:`expeditions.action_due`, :mod:`expeditions.due` and the rest) and
answers with the combat panel drawn again from the records, and the log where
the change wrote a line: a stance taken, a fighter made ready to shoot again
and a turn begun do, and arranging the table does not.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from django.db import transaction
from django.http import HttpRequest, HttpResponseBase
from django.shortcuts import redirect

from common.helpers import _parse_json_body

from . import action_due, action_view, combat, due, falls, workbench
from . import undo as undoing
from .due import ASKED, KEY, OTHER_ROLLS, SET_OF_ROLLS, SHOWN, TOTAL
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
#: What the page was showing of the choices, or of a card, when it was pressed.
SEEN = "seen"
#: The points a blow takes, as the page's boxes have them.
FATIGUE = "fatigue"
BODY = "body"

#: What the Action Resolution panel's page showed, beside SEEN and KEY.
REVISION = "revision"
RESULT = "result"
#: What each roll's box is named, its slot after it.
TOTAL_OF = "total:"
#: Which roll is thrown again: a slot, or nothing for every die.
SLOT = "slot"

#: How a stance's form says a press takes it; anything else lets it go.
TAKES = "1"
LETS_GO = "0"


def fight_endpoint(view: Callable[..., HttpResponseBase]) -> Callable[..., Any]:
    """An endpoint a Game Master changes the fight with
    (:func:`expeditions.views.game_master_endpoint`). Dice the release before
    this one held are let go before it
    (:func:`expeditions.combat.let_go_of_old_dice`)."""

    @game_master_endpoint
    @functools.wraps(view)
    def with_no_old_dice(
        request: HttpRequest, pk: int, **kwargs: Any
    ) -> HttpResponseBase:
        combat.let_go_of_old_dice(pk, request.user)
        return view(request, pk, **kwargs)

    return with_no_old_dice


@fight_endpoint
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


@fight_endpoint
def stance(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Have a fighter (``fighter``) take a stance (``stance``) or let it go."""
    data, error = _parse_json_body(request)
    if error:
        return error
    # The form sends one of two words; a caller may send true or false.
    # Anything else is passed on as it came, for the service to refuse: read
    # as "not taken", it would let a stance go.
    with transaction.atomic():
        event = combat.set_stance(
            pk,
            request.user,
            data.get(FIGHTER),
            data.get(STANCE),
            _yes_or_no(data.get(TAKEN)),
        )
        # A stance the target takes is their response, and may be the choice
        # the action's dice were waiting for.
        action_due.throw(pk, request.user)
    if event is None:
        return said_answer(
            request, pk, words().combat_panel.stance_unchanged, ARRANGED_PANELS
        )
    return panels_answer(request, pk, event, HAPPENED_PANELS)


@fight_endpoint
def make_ready(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make a fighter (``fighter``) ready to shoot again, by the Game
    Master's word, from a card showing them as ready as ``seen`` says."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.make_ready(pk, request.user, data.get(FIGHTER), data.get(SEEN))
    return panels_answer(request, pk, event, HAPPENED_PANELS)


@fight_endpoint
def next_turn(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Begin the turn after the one the page was showing (``turn``).

    What is drawn again is :data:`expeditions.panels.TURN_PANELS`.
    """
    return _turn_answer(
        request,
        pk,
        lambda data: combat.next_turn(pk, request.user, whole_number(data.get(TURN))),
    )


@fight_endpoint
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


@fight_endpoint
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


@fight_endpoint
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


@fight_endpoint
def workbench_choose(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make one choice on the combat workbench: the form sends every control
    it holds, with the draft as the page showed it (``seen``). Nothing at
    the table changes and no line is written. The choice that completes an
    action throws its dice, and the page says them after it."""
    data, error = _parse_json_body(request)
    if error:
        return error
    with transaction.atomic():
        read = workbench.choose(pk, request.user, data.get(SEEN), data)
        thrown = action_due.throw(pk, request.user)
    said = " ".join(
        filter(None, (workbench.said_of(read), action_view.outcome_said(thrown)))
    )
    return said_answer(request, pk, said, ARRANGED_PANELS)


def _action_shown(data: dict[str, Any]) -> action_due.Shown:
    """What the page was showing of the action."""
    return action_due.Shown(
        seen=data.get(SEEN),
        key=data.get(KEY),
        revision=whole_number(data.get(REVISION)),
        result=data.get(RESULT),
    )


def _numbers_sent(
    data: dict[str, Any],
) -> tuple[dict[str, object], tuple[object, object] | None]:
    """The number in each roll's box, by slot, and the Fatigue and the Body
    lost, or ``None`` from a page that shows no boxes for them."""
    totals = {
        name.removeprefix(TOTAL_OF): whole_number(given)
        for name, given in data.items()
        if name.startswith(TOTAL_OF)
    }
    if FATIGUE not in data and BODY not in data:
        return totals, None
    return totals, (whole_number(data.get(FATIGUE)), whole_number(data.get(BODY)))


def _dice_answer(
    request: HttpRequest, pk: int, thrown: action_due.ActionReading | None
) -> HttpResponseBase:
    """The answer to a press that changed the action's dice: what they now
    come to, said and drawn. No line is written."""
    return said_answer(request, pk, action_view.outcome_said(thrown), ARRANGED_PANELS)


@fight_endpoint
def action_change(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Keep a number typed in the Action Resolution panel: a die's
    (``total:<slot>``) or the points lost (``fatigue``, ``body``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    totals, points = _numbers_sent(data)
    return _dice_answer(
        request,
        pk,
        action_due.change(pk, request.user, _action_shown(data), totals, points),
    )


@fight_endpoint
def action_roll(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Throw one of the action's rolls again (``slot``), or every die of it
    (an empty one, Reroll's)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    if not isinstance(data.get(SLOT), str):
        # From a page drawn before this one's script, whose Roll does not say
        # which: never taken for Reroll.
        raise ExpeditionRefusal(words().refusals.nothing_seen)
    return _dice_answer(
        request,
        pk,
        action_due.roll(pk, request.user, _action_shown(data), data[SLOT] or None),
    )


@fight_endpoint
def action_throw(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Throw the dice the action still owes, the others kept: those of a
    choice completed by something other than a press on the workbench."""
    return _dice_answer(request, pk, action_due.throw(pk, request.user))


@fight_endpoint
def action_accept(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Accept the action as the page showed it, with the numbers in its
    boxes, and write it."""
    data, error = _parse_json_body(request)
    if error:
        return error
    totals, points = _numbers_sent(data)
    # In no transaction of this view's: a number that changes the result is
    # kept, and then refused.
    event = action_due.accept(pk, request.user, _action_shown(data), totals, points)
    return panels_answer(request, pk, event, ACTION_PANELS)


@fight_endpoint
def workbench_next_actor(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Move the workbench to the next fighter in the turn's order who can
    act: the movement order once initiative is rolled, the Actions order
    before."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.next_actor(pk, request.user, data.get(SEEN))
    return said_answer(request, pk, workbench.said_of(read), ARRANGED_PANELS)


@fight_endpoint
def reroll(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Throw a roll the page shows (``key``, as ``shown``) again, before it
    is accepted: a fighter's for initiative, or a survival save. No line is
    written."""
    data, error = _parse_json_body(request)
    if error:
        return error
    proposal = due.reroll(pk, request.user, data.get(KEY), data.get(SHOWN))
    said = words().roll.thrown_again.format(total=due.shown_total(proposal))
    return said_answer(request, pk, said, ARRANGED_PANELS)


@game_master_endpoint
def page_from_before(request: HttpRequest, pk: int, **kwargs: Any) -> HttpResponseBase:
    """Answer a press on the dice box a page still shows from before the
    Action Resolution panel replaced it (#594): in words, that the page is to
    be reloaded. Nothing is changed.

    The words alone: that page's script could not run the new panel.
    """
    raise ExpeditionRefusal(words().refusals.page_from_before)


@fight_endpoint
def end_combat(request: HttpRequest, pk: int) -> HttpResponseBase:
    """End the fight at the table: each fight's history line, and the table
    cleared."""
    event = combat.end_combat(pk, request.user)
    if event is None:
        return said_answer(
            request, pk, words().combat_panel.no_combat_to_end, ARRANGED_PANELS
        )
    return panels_answer(request, pk, event, ACTION_PANELS)


@fight_endpoint
def undo(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Undo the line the page said Undo would take back (``sequence``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = undoing.undo(pk, request.user, whole_number(data.get(SEQUENCE)))
    return panels_answer(request, pk, event, UNDO_PANELS)


@fight_endpoint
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


@fight_endpoint
def fighter_mark_dead(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Record a fighter's (``fighter``) death, with its cause (``cause``)."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.mark_dead(pk, request.user, data.get(FIGHTER), data.get(CAUSE))
    return panels_answer(request, pk, event, ACTION_PANELS)


@fight_endpoint
def fighter_revive(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Bring a dead fighter (``fighter``) back to life."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.revive(pk, request.user, data.get(FIGHTER))
    return panels_answer(request, pk, event, ACTION_PANELS)
