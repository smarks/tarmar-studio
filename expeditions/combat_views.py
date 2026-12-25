"""The adventure dashboard's combat endpoints (issue #427).

Each is a POST for a Game Master or an admin (:func:`expeditions.views
.game_master_endpoint`) that calls one function of :mod:`expeditions.combat`
and answers with the combat panel drawn again from the records, and the log
where the change wrote a line: a stance taken, a fighter made ready to
shoot again and a turn begun do, and arranging the table does not.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponseBase

from common.helpers import _parse_json_body

from . import combat, damage_set, falls, initiative, resolve, workbench
from . import undo as undoing
from .dice import Owed
from .panels import (
    ACTION_PANELS,
    ARRANGED_PANELS,
    HAPPENED_PANELS,
    TURN_PANELS,
    UNDO_PANELS,
)
from .views import (
    RESOLVED_ALL_OUTCOME,
    game_master_endpoint,
    outcome_answer,
    panels_answer,
    said_answer,
    save_seen,
    whole_number,
)
from .wording import words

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
#: The fighters a roll for initiative names as not rolled.
FIGHTERS = "fighters"
SEQUENCE = "sequence"
#: The losses a blow's damage is set to by hand.
FATIGUE = "fatigue"
BODY = "body"

#: What a form sends back to say what it was showing when it was pressed:
#: a pairing's facts, the roll its box asked for, the dice it held.
SEEN = "seen"
ASKED = "asked"
STATED = "stated"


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
        seen=data.get(SEEN),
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


@game_master_endpoint
def make_ready(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make a fighter (``fighter``) ready to shoot again, by the Game
    Master's word, from a card showing them as ready as ``seen`` says."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.make_ready(pk, request.user, data.get(FIGHTER), data.get(SEEN))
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
    """Begin the turn after the one the page was showing (``turn``).

    Every panel that draws a survival save's button is drawn again, since
    the button says the turn (:data:`expeditions.panels.TURN_PANELS`).
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.next_turn(pk, request.user, whole_number(data.get(TURN)))
    return panels_answer(request, pk, event, TURN_PANELS)


@game_master_endpoint
def roll_initiative(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Roll initiative for the turn the page was showing (``turn``), for the
    fighters it showed as not rolled (``fighters``). Draws again what Next
    turn does, since both are begun from the same page."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.roll_initiative(
        pk,
        request.user,
        whole_number(data.get(TURN)),
        initiative.named_refs(data.get(FIGHTERS)),
    )
    return panels_answer(request, pk, event, TURN_PANELS)


@game_master_endpoint
def set_initiative(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Set one fighter's initiative total for the turn by hand (``fighter``,
    ``total``), from a page showing the order as ``seen``."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = combat.set_initiative(
        pk,
        request.user,
        data.get(SEEN),
        data.get(FIGHTER),
        whole_number(data.get(TOTAL)),
    )
    return panels_answer(request, pk, event, TURN_PANELS)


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
    """Move the workbench to the next fighter in the turn's Actions order who
    can act."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.next_actor(pk, request.user, data.get(SEEN))
    return said_answer(request, pk, workbench.said_of(read), ARRANGED_PANELS)


@game_master_endpoint
def workbench_state(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Hold one total thrown at the table (``total``) for the attack chosen
    on the workbench; the first commits the choices. The page sends the
    draft, the dice held and the roll asked for as it showed them."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.state_held_die(
        pk,
        request.user,
        data.get(SEEN),
        whole_number(data.get(TOTAL)),
        whole_number(data.get(HELD)),
        data.get(ASKED),
    )
    return said_answer(request, pk, workbench.dice_said(read), ARRANGED_PANELS)


@game_master_endpoint
def workbench_roll(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Roll every die the attack chosen on the workbench still owes, on the
    site's roller, and hold them; the first commits the choices."""
    data, error = _parse_json_body(request)
    if error:
        return error
    read = workbench.roll_dice(
        pk,
        request.user,
        data.get(SEEN),
        whole_number(data.get(HELD)),
        data.get(ASKED),
    )
    return said_answer(request, pk, workbench.dice_said(read), ARRANGED_PANELS)


@game_master_endpoint
def workbench_resolve(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Resolve the action chosen on the workbench: with the dice held, or
    with none held, every die rolled on the site's roller in the same press.
    The page sends the draft, the dice held and the roll asked for as it
    showed them."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = workbench.resolve_chosen(
        pk,
        request.user,
        data.get(SEEN),
        whole_number(data.get(HELD)),
        data.get(ASKED),
    )
    return panels_answer(request, pk, event, ACTION_PANELS)


@game_master_endpoint
def workbench_set_damage(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Set the damage of the blow the workbench shows resolved by hand: the
    action's line (``sequence``), the line its damage stood on as the page
    showed it (``seen``), and the Fatigue and Body it takes."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = damage_set.set_damage(
        pk,
        request.user,
        whole_number(data.get(SEQUENCE)),
        whole_number(data.get(SEEN)),
        whole_number(data.get(FATIGUE)),
        whole_number(data.get(BODY)),
    )
    return panels_answer(request, pk, event, ACTION_PANELS)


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
        pk,
        request.user,
        pairing_id,
        whole_number(data.get(TOTAL)),
        whole_number(data.get(HELD)),
        data.get(ASKED),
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
    event = undoing.undo(pk, request.user, whole_number(data.get(SEQUENCE)))
    return panels_answer(request, pk, event, UNDO_PANELS)


@game_master_endpoint
def fighter_save(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Roll the survival save a fighter (``fighter``) owes, asked from the
    turn and the saves the page showed (``turn``, ``saves``).

    A press from a page that has not seen the fighter's last save rolls
    nothing: it is refused with the panels drawn again from the record.
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    event = falls.roll_save(pk, request.user, data.get(FIGHTER), save_seen(data))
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
