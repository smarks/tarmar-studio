"""The dashboard's combat table: who is set against whom, and what each
needs to roll (issue #427).

A Game Master running a fight at a real table points one figure at another:
a pairing. For each the panel says what the attacker needs on the d20 and
what a hit does, and lists everything else the figure may do. Nothing here
rolls a die, and no number is this module's own:

* the two figures are seated from their records by the hex board's own seat
  functions (:mod:`expeditions.seating`) and laid on a table of their own
  (:mod:`expeditions.table`);
* the Target Number and the bonus are ``tarmar_engine.combat_math
  .attack_numbers`` for the pair, with the Game Master's modifier where the
  engine takes a situational one, less what ``tarmar_engine.policy
  .action_roll_penalties`` says the roll owes for injury and for being
  off-balance;
* the face needed is counted by ``tarmar_rules.hit_probability``, naturals
  and all;
* the damage, the armour off it and the list of options are the engine's
  menu for the attacker (``battle.turn_menu.player_menu``), the one a seated
  player chooses from on the hex board.

The numbers are read each time the panel is drawn and never stored. What is
stored is what the table has and no record does: the pairings and the facts
stated of each (:class:`expeditions.models.Pairing`), each figure's stance
(:class:`expeditions.models.Seat`), and the turn count.

Arranging the table (pairing, parting, stating an arc, a range or a
modifier) writes no line in the log: it is where things stand, and the panel
shows it. A stance taken and a turn begun are things that happened, and each
writes its line.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

import tarmar_rules
from django.db.models import Q
from tarmar_engine import combat_math, hexes
from tarmar_engine.actions import YIELD_SUFFIX
from tarmar_engine.state import CombatantState

from battle.persistence import TARMAR_PROFILE
from battle.turn_menu import player_menu
from characters.attack import MAX_SITUATIONAL
from common.helpers import database_integer
from common.signed_numbers import signed

from .dice import DieOwed, Owed, StatedDice
from .encounters import standing_figure
from .events import record_event
from .models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    KIND_COMBAT_ENDED,
    KIND_STANCE,
    KIND_TURN,
    MAX_RANGE_HEXES,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from .panels import ARRANGED_PANELS, TURN_PANELS
from .seating import (
    DEFENDING,
    DODGING,
    FIGURE_REF,
    MEMBER_REF,
    PRONE,
    TABLE_STATE_FLAGS,
    NotSeated,
    fall_of,
    figure_ref,
    kept_after,
    member_ref,
    save_due,
    seat_name,
    seated,
    weapon_held,
)
from .services import (
    PAYLOAD_CLOSED,
    ExpeditionRefusal,
    NotAMember,
    close_fights,
    live_party,
    locked,
    member_character,
    open_fights,
    refuse_unless_seen,
    saves_seen_of,
    saves_this_turn,
)
from .table import HAND_TO_HAND, Table, lay_out, play
from .wording import words

#: How the page names a fighter: a party member by their character, anyone
#: else by their figure on the dashboard.
#: The ids the two figures of a pairing have on its table.
ATTACKER_ID = 1
TARGET_ID = 2

#: The engine's names for the options that strike the paired target
#: (``tarmar_engine.actions``), each list in the order the row prefers them.
#: A blow: the weapon in hand from where the figure stands; the same after a
#: charge, which is also what the engine calls a blow from the side or the
#: rear; then a strike in close, bare-handed or with a dagger, which is all
#: the engine offers a figure with empty hands or a bow; then that strike
#: after a charge. The row prices whichever the engine offers, under the
#: engine's own name for it.
ATTACK = "ATTACK"
MISSILE_ATTACK = "MISSILE ATTACK"
BLOWS: tuple[str, ...] = (
    ATTACK,
    "CHARGE ATTACK",
    "HTH ATTACK",
    "CHARGE ATTACK (HTH)",
)
SHOTS: tuple[str, ...] = (MISSILE_ATTACK, "ONE LAST SHOT")
#: The attacks a row names by the weapon alone: the plain blow and the plain
#: shot. Any other is named as the engine names it.
NAMED_BY_WEAPON: frozenset[str] = frozenset({ATTACK, MISSILE_ATTACK})
#: The strikes made in close, with bare hands or a dagger whatever is in the
#: hand, so the row names no weapon for them.
IN_CLOSE: frozenset[str] = frozenset({"HTH ATTACK", "CHARGE ATTACK (HTH)"})
#: The options a later slice resolves on the dashboard: the attacks above,
#: the two stances, standing up, and the weapon handling a figure needs once
#: a fumble has taken its weapon. Everything else the engine lists is played
#: at the table: moves, charges into hand to hand, grapples, casts.
ON_THE_DASHBOARD: frozenset[str] = frozenset(
    {
        ATTACK,
        *SHOTS,
        "DEFEND",
        "DODGE",
        "STAND UP",
        "READY WEAPON",
        "CHANGE WEAPON",
        "PICK UP WEAPON",
        "DRAW DAGGER",
        "SHEATHE WEAPON",
    }
)
#: The stances a seat's controls set, by the engine's field names.
STANCES: tuple[str, ...] = (DEFENDING, DODGING, PRONE)
#: A modifier as the form sends it: a sign and a few ASCII digits.
_SIGNED_NUMBER = re.compile(r"[+-]?[0-9]{1,3}")

#: What stands between the parts of a mark a form sends back to say what it
#: was showing (:func:`facts_mark`, :func:`stated_mark`).
MARK_JOINER = ","


def seat_ref(seat: Seat) -> str:
    """How the page names a seat's fighter."""
    if seat.figure_id is not None:
        return figure_ref(seat.figure_id)
    assert seat.member_id is not None
    return member_ref(seat.member_id)


def fighter_named(
    expedition: Expedition, ref: object
) -> tuple[Any, ExpeditionFigure | None]:
    """The party member or the standing figure a reference names.

    Returns:
        ``(member, None)`` or ``(None, figure)``.

    Raises:
        ExpeditionRefusal: It names nobody at this table: not a reference,
            not a current member of the party, not a figure standing here.
    """
    nobody = ExpeditionRefusal(words().refusals.unknown_fighter)
    if not isinstance(ref, str):
        raise nobody
    kind, _dash, number = ref.partition("-")
    try:
        key = database_integer(number)
    except ValueError:
        raise nobody from None
    try:
        if kind == MEMBER_REF:
            return member_character(expedition, key), None
        if kind == FIGURE_REF:
            return None, standing_figure(expedition, key)
    except (NotAMember, ExpeditionFigure.DoesNotExist):
        raise nobody from None
    raise nobody


def _seat_made_for(expedition: Expedition, ref: object) -> tuple[Seat, bool]:
    """The seat of the fighter a reference names, made if they have none,
    and whether it was made now.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table.
    """
    member, figure = fighter_named(expedition, ref)
    if figure is not None:
        return Seat.objects.get_or_create(
            figure=figure, defaults={"expedition": expedition}
        )
    return Seat.objects.get_or_create(expedition=expedition, member=member)


def _seat_for(expedition: Expedition, ref: object) -> Seat:
    """The seat of the fighter a reference names (:func:`_seat_made_for`)."""
    return _seat_made_for(expedition, ref)[0]


def _is_dead(seat: Seat) -> bool:
    """Whether a seat's fighter is dead: by their character's record, or for
    a monster by its figure."""
    if seat.figure is not None and seat.figure.character_id is None:
        return seat.figure.is_dead
    character = seat.figure.character if seat.figure is not None else seat.member
    return character is not None and not character.is_alive


def members_at_the_table(expedition: Expedition) -> list[Any]:
    """The party's members who can be paired: each living row of the roster
    whose character has not been deleted, in the roster's order."""
    party = live_party(expedition)
    if party is None:
        return []
    return [
        membership.character
        for membership in party.memberships.select_related("character")
        if not membership.character.is_deleted
    ]


def figures_at_the_table(expedition: Expedition) -> list[ExpeditionFigure]:
    """Every figure standing in an encounter that has not been cleared."""
    return list(
        expedition.figures.filter(encounter__cleared_at__isnull=True).select_related(
            "character", "beast"
        )
    )


def clear_departed(expedition: Expedition, actor: Any) -> None:
    """Take from the table the seats of whoever has left it: a member no
    longer in the party, and a figure whose encounter was cleared.

    A member may leave on another page (the party's own, or by withdrawing
    their character), and the dashboard hears nothing. So every change to
    the table calls this first, with the expedition's row locked: the fight
    of each who has left is closed, with its line in their history and in
    the log, and their seat and pairings go. Drawing the page never calls
    it, and shows only those still here.
    """
    members = [character.pk for character in members_at_the_table(expedition)]
    standing = [figure.pk for figure in figures_at_the_table(expedition)]
    gone = expedition.seats.filter(
        Q(member__isnull=False) & ~Q(member__in=members)
        | Q(figure__isnull=False) & ~Q(figure__in=standing)
    ).select_related("member", "figure__character")
    close_fights(expedition, actor, list(gone), reason=words().combat_panel.closed_left)
    gone.delete()


def pair(expedition_id: int, actor: Any, attacker: object, target: object) -> Pairing:
    """Set one fighter against another.

    Any figure may be set against any other: a monster against a monster,
    a member against a member.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        attacker: The attacker's reference (:func:`seat_ref`).
        target: The target's.

    Raises:
        ExpeditionRefusal: A reference names nobody at this table, the two
            are one figure, either is dead, or the pair is set already.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        attacking, attacked = (
            _seat_for(expedition, attacker),
            _seat_for(expedition, target),
        )
        refusals = words().refusals
        if attacking == attacked:
            raise ExpeditionRefusal(refusals.paired_with_themself)
        for seat in (attacking, attacked):
            if _is_dead(seat):
                # The dead neither strike nor are struck.
                raise ExpeditionRefusal(
                    refusals.paired_dead.format(name=seat_name(seat))
                )
        pairing, made = Pairing.objects.get_or_create(
            attacker=attacking, target=attacked, defaults={"expedition": expedition}
        )
        if not made:
            raise ExpeditionRefusal(
                refusals.paired_already.format(
                    attacker=seat_name(attacking), target=seat_name(attacked)
                )
            )
        return pairing


def unpair(expedition_id: int, actor: Any, pairing_id: int) -> None:
    """Take a pairing off the table.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        expedition.pairings.get(pk=pairing_id).delete()


def _range(given: object) -> int | None:
    """A pairing's range off the form: nothing for a blow hand to hand, or
    how many hexes a shot flies.

    Raises:
        ExpeditionRefusal: It is no whole number from 1 to the farthest a
            range may be set.
    """
    if given is None or given == "":
        return None
    try:
        hexes = database_integer(given)
    except ValueError:
        hexes = 0
    if not 1 <= hexes <= MAX_RANGE_HEXES:
        raise ExpeditionRefusal(
            words().refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES)
        )
    return hexes


def _modifier(given: object) -> int:
    """The Game Master's modifier off the form, held to the band the sheet's
    own attack panel holds a situational modifier to.

    Raises:
        ExpeditionRefusal: It is no whole number in that band.
    """
    refusal = ExpeditionRefusal(
        words().refusals.modifier_out_of_range.format(
            lowest=signed(-MAX_SITUATIONAL), highest=signed(MAX_SITUATIONAL)
        )
    )
    if given is None or given == "":
        return 0
    if isinstance(given, bool) or not isinstance(given, int | str):
        raise refusal
    written = str(given).strip()
    if _SIGNED_NUMBER.fullmatch(written) is None:
        raise refusal
    modifier = int(written)
    if not -MAX_SITUATIONAL <= modifier <= MAX_SITUATIONAL:
        raise refusal
    return modifier


def set_facts(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    *,
    arc: object,
    range_hexes: object,
    modifier: object,
    seen: object,
) -> Pairing:
    """State where a pairing's attacker stands, and the Game Master's own
    modifier to the roll.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        pairing_id: The pairing.
        arc: One of :data:`expeditions.models.ARCS`.
        range_hexes: Nothing for a blow hand to hand, or how many hexes a
            shot or a throw flies.
        modifier: A whole number added to the attacker's roll.
        seen: The three as the form that asked was showing them
            (:func:`facts_mark`). The form sends all three whichever was
            changed, so one drawn before another tab changed the range
            would otherwise put the old range back with its new modifier.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
        ExpeditionRefusal: A fact is not one a pairing may have, dice
            stated at the table are held for the pairing, or its facts are
            no longer the ones the form showed.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = expedition.pairings.get(pk=pairing_id)
        refuse_unless_seen(
            seen,
            facts_mark(pairing),
            words().refusals.facts_moved_on,
            ARRANGED_PANELS,
        )
        if pairing.stated:
            # The number a die was thrown against cannot move after the die
            # is seen.
            raise ExpeditionRefusal(words().refusals.facts_locked)
        if arc not in ARCS:
            raise ExpeditionRefusal(words().refusals.unknown_arc)
        pairing.arc = str(arc)
        pairing.range_hexes = _range(range_hexes)
        pairing.modifier = _modifier(modifier)
        pairing.save(update_fields=["arc", "range_hexes", "modifier"])
        return pairing


def facts_mark(pairing: Pairing) -> str:
    """A pairing's arc, range and modifier as one mark, which its form
    sends back to say what it was showing (:func:`set_facts`)."""
    hexes = "" if pairing.range_hexes is None else pairing.range_hexes
    return f"{pairing.arc}{MARK_JOINER}{hexes}{MARK_JOINER}{pairing.modifier}"


def asked_mark(owed: Owed) -> str:
    """The roll a row asks for as one mark, which its box sends back with
    the total typed (:func:`expeditions.resolve.state_die`): the dice and
    what they are for."""
    return f"{owed.dice}{MARK_JOINER}{owed.purpose}"


def stated_mark(stated: Sequence[int]) -> str:
    """The dice held for a pairing as one mark, which Start over sends back
    to say which dice it is letting go of (:func:`start_over`)."""
    return MARK_JOINER.join(str(total) for total in stated)


def set_rolled_here(
    expedition_id: int, actor: Any, fighter: object, rolled_here: object
) -> tuple[str, bool]:
    """Say whether the site rolls a party member's dice when every attack
    is resolved at once, or their player does.

    Either way their own row offers both: Resolve, with the site's dice,
    and the box for dice thrown at the table. This decides only whether
    "resolve every attack" takes their attacks in with the monsters'.
    Arranging the table writes no line in the log, and this is that.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        fighter: The member's reference (:func:`seat_ref`).
        rolled_here: True for the site's dice, False for the player's;
            nothing else.

    Returns:
        The member's name, and whether anything changed.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, or a
            monster or a person, whose dice are always the site's; or
            ``rolled_here`` is neither true nor false.
    """
    with locked(expedition_id, actor) as expedition:
        member, _figure = fighter_named(expedition, fighter)
        refusals = words().refusals
        if member is None:
            raise ExpeditionRefusal(refusals.rolled_here_members_only)
        if not isinstance(rolled_here, bool):
            raise ExpeditionRefusal(refusals.rolled_here_unknown)
        theirs = set(expedition.rolled_here)
        if (member.pk in theirs) == rolled_here:
            return member.name, False
        theirs = theirs | {member.pk} if rolled_here else theirs - {member.pk}
        expedition.rolled_here = sorted(theirs)
        expedition.save(update_fields=["rolled_here", "updated_at"])
        return member.name, True


def start_over(expedition_id: int, actor: Any, pairing_id: int, seen: object) -> bool:
    """Let go of the dice stated at the table for a pairing's attack.

    Nothing of a half-entered action was ever written, so there is nothing
    else to put back; the pairing's facts may be changed again.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        pairing_id: The pairing.
        seen: The dice the page that asked was showing as held
            (:func:`stated_mark`). Those are the dice it lets go of: a page
            drawn before they were started over and stated afresh in another
            tab would otherwise throw away dice its reader never saw.

    Returns:
        Whether any dice were held. With none held there is nothing to let
        go of, whatever the page showed.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
        ExpeditionRefusal: Dice are held, and not the ones the page showed.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = expedition.pairings.get(pk=pairing_id)
        if not pairing.stated:
            return False
        refuse_unless_seen(
            seen,
            stated_mark(pairing.stated),
            words().refusals.start_over_moved_on,
            ARRANGED_PANELS,
        )
        pairing.stated = []
        pairing.save(update_fields=["stated"])
        return True


def note_sheet_changed(expedition: Expedition, character_id: int) -> int:
    """Mark the pairings holding dice with a member in them, whose sheet was
    just changed in the dashboard's edit panel (#427).

    The dice were thrown against the numbers the sheet gave then, so the
    combat panel says, until they are resolved or started over, that those
    numbers may have moved (:meth:`Pairing.save` clears the mark with them).
    A pairing holding no dice is left alone: its numbers are read afresh.

    Args:
        expedition: The expedition.
        character_id: The member whose sheet changed.

    Returns:
        How many pairings were marked.
    """
    return (
        expedition.pairings.exclude(stated=[])
        .filter(Q(attacker__member_id=character_id) | Q(target__member_id=character_id))
        .update(sheet_changed_while_held=True)
    )


def _stance_words(stance: str, taken: bool) -> str:
    """What the log says a figure did, for a stance taken or let go."""
    said = words().combat_panel
    return {
        (DEFENDING, True): said.log_defending,
        (DEFENDING, False): said.log_not_defending,
        (DODGING, True): said.log_dodging,
        (DODGING, False): said.log_not_dodging,
        (PRONE, True): said.log_down,
        (PRONE, False): said.log_standing,
    }[(stance, taken)]


def set_stance(
    expedition_id: int, actor: Any, fighter: object, stance: object, taken: object
) -> ExpeditionEvent | None:
    """Have a figure take a stance or let it go: Defend, Dodge, or down.

    Defend and Dodge are each a figure's action for its turn, so taking one
    lets go of the other; the engine clears both when the next turn begins.
    Down stays until the figure stands.

    Asked for what already is (letting go of a stance not held, taking one
    held), nothing is changed and nothing is logged, as the day count and a
    rename do: the log never says a figure stood up who was never down.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        fighter: The figure's reference (:func:`seat_ref`).
        stance: One of :data:`STANCES`.
        taken: True to take it, False to let it go; nothing else.

    Returns:
        The log line, or ``None`` when nothing changed.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, the
            stance is not one, ``taken`` is neither true nor false, or the
            figure is dead or unconscious and takes none.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        seat, seat_made = _seat_made_for(expedition, fighter)
        refusals = words().refusals
        if stance not in STANCES:
            raise ExpeditionRefusal(refusals.unknown_stance)
        if not isinstance(taken, bool):
            # Read loosely, anything that is not "taken" would let a stance go.
            raise ExpeditionRefusal(refusals.stance_taken_unknown)
        name = seat_name(seat)
        try:
            figure = seated(seat, ATTACKER_ID)
        except NotSeated:
            raise ExpeditionRefusal(refusals.not_seated.format(name=name)) from None
        if not figure.active:
            raise ExpeditionRefusal(refusals.stance_while_down.format(name=name))
        setattr(figure, str(stance), taken)
        if taken and stance == DEFENDING:
            figure.dodging = False
        if taken and stance == DODGING:
            figure.defending = False
        kept = kept_after(figure, seated(seat, ATTACKER_ID, with_table_state=False))
        if kept == seat.table_state:
            if seat_made:
                # Nothing changed, so not even a seat is left behind.
                seat.delete()
            return None
        seat.table_state = kept
        seat.save(update_fields=["table_state"])
        return record_event(
            expedition,
            KIND_STANCE,
            actor=actor,
            payload={"seat": seat_ref(seat), "table_state": seat.table_state},
            name=name,
            stance=_stance_words(str(stance), taken),
        )


def next_turn(expedition_id: int, actor: Any, seen: object) -> ExpeditionEvent:
    """Begin the next turn of combat.

    The count goes up by one and every figure's turn begins the engine's
    way (``CombatantState.reset_for_turn``), which lets go of Defend and
    Dodge and leaves a figure that is down where it lies. Nothing is rolled.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn the page that asked was showing. "Next" is the turn
            after that one: a page drawn before the turn moved on would
            otherwise begin yet another, and let go of stances taken in the
            turn it never showed.

    Returns:
        The log line, naming the turn begun.

    Raises:
        ExpeditionRefusal: The page did not say which turn it showed, or
            the turn is no longer that one.
    """
    with locked(expedition_id, actor) as expedition:
        refuse_unless_seen(
            seen,
            expedition.turn,
            words().refusals.turn_moved_on.format(turn=expedition.turn),
            TURN_PANELS,
        )
        clear_departed(expedition, actor)
        for seat in expedition.seats.exclude(table_state={}):
            # Only the flags are the turn's to change; a weapon out of the
            # hand stays out of it.
            figure = CombatantState(combatant_id=ATTACKER_ID, name="")
            for flag in TABLE_STATE_FLAGS:
                setattr(figure, flag, bool(seat.table_state.get(flag)))
            figure.reset_for_turn()
            kept = {
                name: value
                for name, value in seat.table_state.items()
                if name not in TABLE_STATE_FLAGS or getattr(figure, name)
            }
            if kept != seat.table_state:
                seat.table_state = kept
                seat.save(update_fields=["table_state"])
        expedition.turn += 1
        expedition.save(update_fields=["turn", "updated_at"])
        return record_event(
            expedition,
            KIND_TURN,
            actor=actor,
            payload={"turn": expedition.turn},
            turn=expedition.turn,
        )


def end_combat(expedition_id: int, actor: Any) -> ExpeditionEvent | None:
    """End the fight at the table.

    Every character this table's blows have hurt gets the fight's one line
    in their history, as a board fight writes one when it ends. The table is
    then cleared: every pairing, every stance, every weapon out of a hand,
    and the turn count goes back to nothing. The figures, the party and
    their wounds stay as they are.

    A history line cannot be taken back, so this is not undone, and no
    action before it that touched one of those characters is.

    With nothing at the table to end (nobody seated, no turn counted),
    nothing is changed and nothing is logged.

    Returns:
        The log line, naming the turn the fight ended in, or ``None`` when
        there was no fight to end.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        turn = expedition.turn
        if not turn and not expedition.seats.exists():
            return None
        closed = close_fights(expedition, actor, open_fights(expedition))
        expedition.seats.all().delete()
        expedition.turn = 0
        expedition.save(update_fields=["turn", "updated_at"])
        return record_event(
            expedition,
            KIND_COMBAT_ENDED,
            actor=actor,
            payload={PAYLOAD_CLOSED: closed, "turn": turn},
            turn=turn,
        )


@dataclass(frozen=True)
class StanceControl:
    """One of a card's stance buttons.

    Attributes:
        stance: Which stance, by the engine's field name.
        takes: Whether a press takes it (True) or lets it go.
        label: What the button says.
    """

    stance: str
    takes: bool
    label: str


@dataclass(frozen=True)
class DiceControl:
    """Whose dice a party member's attacks are rolled with when every attack
    is resolved at once, and the button that changes it.

    Attributes:
        sets: What a press sets: True for the site's dice.
        label: What the button says.
        chip: The word on the card while the site rolls for them, else
            ``""``.
    """

    sets: bool
    label: str
    chip: str


@dataclass(frozen=True)
class FighterCard:
    """One fighter as the combat panel's card shows them.

    Every figure is the seated figure's own: what the engine would fight
    with if a blow were struck now.

    Attributes:
        ref: How the page names them (:func:`seat_ref`).
        name: What the table calls them.
        figure: The fighter seated, or ``None`` for one who cannot be: a
            member or a person whose character is unfinished or gone.
        state: The words for how they are: dead, unconscious, or ``""``.
        chips: The stances they hold, in words.
        controls: The stance buttons they are offered; none for a fighter
            who is not seated, or is dead or unconscious.
        dice: For a party member, whose dice roll when every attack is
            resolved at once, and the button that changes it; ``None`` for a
            monster or a person, whose dice are always the site's.
        is_dead: Whether they are dead, and so are set against nobody.
        save_due: Said when they owe a survival save now, by the engine's
            rule (:func:`expeditions.seating.save_due`); else ``""``.
        saves_seen: When they owe one, how many the log holds for them this
            turn, which the save's button sends back; else ``0``.
    """

    ref: str
    name: str
    figure: CombatantState | None
    state: str = ""
    chips: tuple[str, ...] = ()
    controls: tuple[StanceControl, ...] = ()
    dice: DiceControl | None = None
    is_dead: bool = False
    save_due: str = ""
    saves_seen: int = 0


def _saves_seen(expedition: Expedition, seat: Seat) -> int:
    """How many survival saves the log holds this turn for a seat's
    fighter, which the save's button sends back
    (:func:`expeditions.services.saves_this_turn`)."""
    if seat.figure is not None:
        return saves_seen_of(expedition, seat.figure)
    return saves_this_turn(expedition, character=seat.member)


def _card(
    expedition: Expedition, seat: Seat, rolled_here: Collection[int] = ()
) -> FighterCard:
    """A fighter's card, read from a seat that may not be saved.

    Args:
        expedition: The expedition, for the saves its log holds.
        seat: The fighter's seat.
        rolled_here: The party members whose dice the site rolls when every
            attack is resolved (``Expedition.rolled_here``).
    """
    name = seat_name(seat)
    ref = seat_ref(seat)
    try:
        figure = seated(seat, ATTACKER_ID)
    except NotSeated:
        return FighterCard(ref=ref, name=name, figure=None)
    said = words().combat_panel
    dice = None
    if seat.member_id is not None:
        here = seat.member_id in rolled_here
        dice = DiceControl(
            sets=not here,
            label=said.rolled_at_table_button if here else said.rolled_here_button,
            chip=said.rolled_here_chip if here else "",
        )
    fall = fall_of(figure)
    chips = tuple(
        word
        for held, word in (
            (figure.defending, said.defending),
            (figure.dodging, said.dodging),
            (figure.prone and figure.active, said.down),
            (figure.off_balance, said.off_balance),
        )
        if held
    )
    controls = tuple(
        StanceControl(stance=stance, takes=not held, label=let_go if held else take)
        for stance, held, take, let_go in (
            (
                DEFENDING,
                figure.defending,
                said.defend_button,
                said.stop_defending_button,
            ),
            (DODGING, figure.dodging, said.dodge_button, said.stop_dodging_button),
            (PRONE, figure.prone, said.down_button, said.stand_button),
        )
    )
    return FighterCard(
        ref=ref,
        name=name,
        figure=figure,
        state=fall.state,
        chips=chips,
        controls=controls if figure.active else (),
        dice=dice,
        is_dead=fall.is_dead,
        save_due=said.save_due.format(name=name) if fall.save_due else "",
        saves_seen=_saves_seen(expedition, seat) if fall.save_due else 0,
    )


@dataclass(frozen=True)
class OptionReading:
    """One option of the engine's menu for a pairing's attacker.

    Attributes:
        letter: The engine's letter for it.
        line: The engine's plain sentence, or for the paired attack the
            row's own line, which knows the Game Master's modifier.
        cost: What it costs in words, or ``""``.
        on_dashboard: Whether the dashboard resolves it; otherwise it is
            played at the table.
        can_act: Whether the row offers a button for it: one the dashboard
            resolves, other than the paired attack (which has Resolve), for
            an attacker whose dice the server rolls.
    """

    letter: str
    line: str
    cost: str
    on_dashboard: bool
    can_act: bool = False


@dataclass(frozen=True)
class SaveOwed:
    """A survival save one of a pairing's two fighters owes now.

    Attributes:
        ref: Who owes it (:func:`seat_ref`), which the button sends.
        words: The sentence that says so.
        saves_seen: How many survival saves the log holds for them this
            turn, which the button sends back.
    """

    ref: str
    words: str
    saves_seen: int


@dataclass(frozen=True)
class Exchange:
    """One pairing as the panel reads it now.

    Attributes:
        pairing: The pairing.
        attacker: The attacker's name.
        target: The target's name.
        attacker_ref: How the page names the attacker.
        target_ref: And the target.
        line: What the attacker needs and what a hit does, in words; ``""``
            when there is no attack to price.
        target_number: The Target Number, or ``None`` with no attack.
        bonus: The whole bonus to the d20, or ``None``.
        face: The lowest face of the d20 that hits, or ``None``.
        why_not: Why there is no number, in words; ``""`` when there is one.
        arc_moot: Said in place of the choice of arc when the target is
            down, which makes the choice change nothing; else ``""``.
        breakdown: The roll's bonus by where it comes from: the position,
            the Game Master's modifier, and the rest. ``""`` with no number.
        position_bonus: What the position adds, the engine's number; ``None``
            with no number.
        priced_arc: The arc the number was priced from, as the engine reads
            the table: front when the arc asked for could not be laid out.
        arc_note: Said when the arc could not be laid out for figures of
            their size; ``""`` otherwise.
        options: The engine's menu for the attacker against this target.
        can_resolve: Whether the row offers Resolve, which rolls the blow
            with the site's dice: there is a blow to price from where the
            figures stand. For a party member as for a monster.
        table_note: Why a priced attack has no Resolve, in words: a shot or
            a throw is rolled at the table for now; a charge from a range is
            moved there first. Else ``""``.
        member_note: On a party member's row that can be resolved: that
            either the site rolls it or their player's dice are typed in.
        at_the_table: Whether the attacker is a party member, whose box for
            dice thrown at the table is in plain view; a monster's is folded
            away, since its dice are the site's unless the Game Master says.
        owed: The next die of the paired blow to be thrown at the table and
            stated, with the dice already stated taken as thrown; ``None``
            when the blow cannot be stated from here.
        stated: The totals stated so far for the blow being entered.
        stated_note: Why the dice held can go no further, in words, when
            the figures have changed under them; else ``""``.
        saves: Whoever of the two owes a survival save now, each with the
            words that say so and the reference its button sends.
    """

    pairing: Pairing
    attacker: str
    target: str
    attacker_ref: str
    target_ref: str
    line: str = ""
    target_number: int | None = None
    bonus: int | None = None
    face: int | None = None
    why_not: str = ""
    arc_note: str = ""
    arc_moot: str = ""
    breakdown: str = ""
    position_bonus: int | None = None
    priced_arc: str = ""
    options: tuple[OptionReading, ...] = ()
    can_resolve: bool = False
    table_note: str = ""
    member_note: str = ""
    at_the_table: bool = False
    owed: Owed | None = None
    stated: tuple[int, ...] = ()
    stated_note: str = ""
    saves: tuple[SaveOwed, ...] = ()

    @property
    def facts_mark(self) -> str:
        """The pairing's facts as its form shows them (:func:`facts_mark`)."""
        return facts_mark(self.pairing)

    @property
    def asked_mark(self) -> str:
        """The roll the row's box asks for, as the box sends it back with
        the total typed (:func:`asked_mark`); ``""`` when it asks for none."""
        return asked_mark(self.owed) if self.owed is not None else ""

    @property
    def stated_mark(self) -> str:
        """The dice held as the row shows them (:func:`stated_mark`)."""
        return stated_mark(self.stated)


def lowest_winning_face(target_number: int, bonus: int) -> int:
    """The lowest face of the d20 that hits, the two naturals counted as the
    rules count them (``tarmar_rules.hit_probability``): from 2, when only a
    natural 1 misses, to the die's highest, when only a natural hit lands."""
    faces = tarmar_rules.DIE_FACES
    winning = round(tarmar_rules.hit_probability(target_number, bonus) * faces)
    return faces - winning + 1


def _needs(target_number: int, bonus: int) -> tuple[int, str]:
    """The face needed and the sentence that says so."""
    said = words().combat_panel
    face = lowest_winning_face(target_number, bonus)
    sentence = said.needs_natural if face == tarmar_rules.DIE_FACES else said.needs
    return face, sentence.format(
        face=face, target_number=target_number, bonus=signed(bonus)
    )


def _owed(
    pairing: Pairing, laid: Table, attacker: CombatantState, attack: Any
) -> tuple[Owed | None, str]:
    """The next die of a pairing's blow that is to be stated, found by
    playing the blow on its scratch table with the dice held so far.

    Nothing is written: the figures are the reading's own, and are spent by
    this.

    Returns:
        The die owed and ``""``; or ``None`` and why not, in words, when the
        dice held no longer fit the figures as they now stand (a weapon
        changed on the sheet, a stance taken since).
    """
    try:
        play(
            laid,
            attacker,
            attack,
            StatedDice(pairing.stated),
            modifier=pairing.modifier,
        )
    except DieOwed as asked:
        return asked.owed, ""
    except ExpeditionRefusal as refused:
        return None, words().combat_panel.stated_stale.format(reason=refused)
    # The dice held would finish the blow as things stand now, and when
    # they were stated they did not: something has changed under them.
    return None, words().combat_panel.stated_stale.format(
        reason=words().combat_panel.stated_stale_changed
    )


@dataclass(frozen=True)
class Position:
    """Where an attacker stands to its target, as the engine reads the table.

    Attributes:
        arc: The arc of the target the attacker is in, the engine's own
            reading of the two figures as they are laid out. Front when the
            arc asked for could not be laid out.
        down: Whether the target is down, which the rules count as showing
            its rear to every hex, whatever the arc.
        bonus: What the position adds to the attacker's roll, the engine's
            number (``tarmar_engine.hexes.arc_to_hit_bonus``).
        words: Where the bonus comes from, in configured words.
    """

    arc: str
    down: bool
    bonus: int
    words: str


def position_of(attacker: CombatantState, target: CombatantState) -> Position:
    """An attacker's position to its target on the table they are laid on."""
    arc = combat_math.attack_numbers(attacker, target, ranged=False).arc
    said = words().combat_panel
    return Position(
        arc=arc,
        down=target.prone,
        bonus=hexes.arc_to_hit_bonus(arc, defender_prone=target.prone),
        words=said.from_down if target.prone else _from_words()[arc],
    )


def came_from(position: Position) -> str:
    """What is added to an attack's name to say it came from the side or
    the rear, as the engine reads the table: nothing for one from the front.
    The engine calls such a blow CHARGE ATTACK, which does not say."""
    if position.arc == ARC_FRONT:
        return ""
    return words().combat_panel.attack_where.format(where=_from_words()[position.arc])


def _from_words() -> dict[str, str]:
    """ "From the side" and its like, by arc."""
    said = words().combat_panel
    return {
        ARC_FRONT: said.from_front,
        ARC_SIDE: said.from_side,
        ARC_REAR: said.from_rear,
    }


def arc_choices() -> list[tuple[str, str]]:
    """The arcs a pairing may be set to, each with its label for the row's
    choice: the arc's word and what the engine adds for it."""
    said = words().combat_panel
    arc_words = {
        ARC_FRONT: said.arc_front,
        ARC_SIDE: said.arc_side,
        ARC_REAR: said.arc_rear,
    }
    return [
        (
            arc,
            said.arc_option.format(
                arc=arc_words[arc], bonus=signed(hexes.arc_to_hit_bonus(arc))
            ),
        )
        for arc in ARCS
    ]


def _named(option: str, weapon: str, where: str) -> str:
    """How a row names the attack it prices: by the weapon alone for the
    plain blow and the plain shot, and by the engine's own name for any
    other, with where it came from when that is not the front, and the
    weapon when it is the weapon in hand that strikes."""
    if option in NAMED_BY_WEAPON:
        return weapon
    said = words().combat_panel
    if option in IN_CLOSE:
        return said.attack_named.format(option=option, where=where)
    return said.attack_named_with.format(option=option, where=where, weapon=weapon)


def _damage(expression: str, stops: int) -> str:
    """What a hit rolls and what armour takes off it, in words."""
    said = words().combat_panel
    if not stops:
        return said.damage.format(dice=expression)
    return said.damage_less_armour.format(dice=expression, stops=stops)


def lay_pairing(
    pairing: Pairing, attacker: CombatantState, target: CombatantState
) -> Table:
    """Lay a pairing's two seated figures on its table, as its facts say,
    with the weapons lying at each one's feet."""
    return lay_out(
        attacker,
        target,
        arc=pairing.arc,
        distance=pairing.range_hexes or HAND_TO_HAND,
        at_attacker_s_feet=[
            weapon_held(kept) for kept in pairing.attacker.ground_weapons
        ],
        at_target_s_feet=[weapon_held(kept) for kept in pairing.target.ground_weapons],
    )


def menu_for(laid: Table, attacker: CombatantState) -> list[Any]:
    """The engine's menu for the attacker on a pairing's table, without the
    doubles it lists for a figure yielding its move."""
    return [
        option
        for option in player_menu(TARMAR_PROFILE, laid.state, attacker)
        if not option.letter.endswith(YIELD_SUFFIX)
    ]


def paired_attack(pairing: Pairing, menu: list[Any]) -> Any | None:
    """The menu's attack at the paired target.

    With a range stated, a shot if the engine offers one, else whatever blow
    it offers from there (a charge). With none, a blow, else the last shot
    the engine gives an archer caught hand to hand. Each in the order
    :data:`SHOTS` and :data:`BLOWS` give. ``None`` only when the engine
    offers no attack at the target at all.
    """
    wanted = (*BLOWS, *SHOTS) if pairing.range_hexes is None else (*SHOTS, *BLOWS)
    at_the_target = {
        option.name: option
        for option in reversed(menu)
        if option.target_id == TARGET_ID
    }
    return next((at_the_target[name] for name in wanted if name in at_the_target), None)


def may_act(option: Any) -> bool:
    """Whether an option of the menu is one the dashboard resolves now,
    aimed at nobody or at the paired target.

    A shot or a throw is not, until the slice that keeps what a shot leaves
    behind (a bow to reload, a weapon thrown and lying where it fell).
    """
    return (
        option.name in ON_THE_DASHBOARD
        and option.name not in SHOTS
        and option.target_id in (None, TARGET_ID)
    )


def read_exchange(pairing: Pairing) -> Exchange:
    """Read one pairing from the records: the line, or why there is none,
    and the attacker's options.

    The engine's menu is never asked of a figure that cannot act: the dead
    and the unconscious are said to be so, and offered nothing.
    """
    said = words().combat_panel
    attacker_name = seat_name(pairing.attacker)
    target_name = seat_name(pairing.target)
    names = {"attacker": attacker_name, "target": target_name}
    seats = ((pairing.attacker, ATTACKER_ID), (pairing.target, TARGET_ID))
    figures: list[CombatantState | None] = []
    for seat, combatant_id in seats:
        try:
            figures.append(seated(seat, combatant_id))
        except NotSeated:
            figures.append(None)
    # Whoever of the two owes a survival save now, the target first: the
    # row says so and offers it, whatever else it can or cannot price.
    owing = tuple(
        SaveOwed(
            ref=seat_ref(seat),
            words=said.save_due.format(name=seat_name(seat)),
            saves_seen=_saves_seen(pairing.expedition, seat),
        )
        for (seat, _id), figure in reversed(list(zip(seats, figures, strict=True)))
        if figure is not None and save_due(figure)
    )

    def read(**found: Any) -> Exchange:
        return Exchange(
            pairing=pairing,
            attacker=attacker_name,
            target=target_name,
            attacker_ref=seat_ref(pairing.attacker),
            target_ref=seat_ref(pairing.target),
            saves=owing,
            # Whatever else the row can or cannot say, dice held for it are
            # shown, with the way to let them go.
            stated=tuple(pairing.stated),
            **found,
        )

    def unread(why_not: str) -> Exchange:
        return read(why_not=why_not)

    not_seated = words().refusals.not_seated
    attacker, target = figures
    if attacker is None:
        return unread(not_seated.format(name=attacker_name))
    if target is None:
        return unread(not_seated.format(name=target_name))
    if not attacker.alive:
        return unread(said.is_dead.format(name=attacker_name))
    if not attacker.active:
        return unread(said.is_down.format(name=attacker_name))
    if not target.alive:
        return unread(said.is_dead.format(name=target_name))
    if not target.active:
        # The engine offers no blow at a figure out of the fight, so there is
        # none to price; what becomes of the fallen is the Game Master's.
        return unread(said.target_is_down.format(name=target_name))

    from_range = pairing.range_hexes is not None
    laid = lay_pairing(pairing, attacker, target)
    menu = menu_for(laid, attacker)
    attack = paired_attack(pairing, menu)
    position = position_of(attacker, target)
    line = why_not = breakdown = ""
    target_number = bonus = face = None
    forecast = getattr(attack, "forecast", None)
    is_shot = getattr(attack, "name", "") in SHOTS
    if attack is None or forecast is None:
        why_not = (said.no_shot if from_range else said.no_blow).format(**names)
    else:
        # The engine's own numbers for the option it offers, whatever the
        # option is: its Target Number, and its whole bonus (wounds, a
        # fumble's penalty, a strike in close, the arc, the range) with the
        # Game Master's modifier added, as the resolving adds it.
        target_number = forecast.target_number
        bonus = forecast.bonus + pairing.modifier
        face, needs = _needs(target_number, bonus)
        line = said.line.format(
            weapon=_named(attack.name, attacker.weapon.name, came_from(position)),
            needs=needs,
            damage=_damage(forecast.damage_expression, forecast.armour_stops),
        )
        # The bonus by where it comes from: the attacker's position, the
        # Game Master's modifier, and the rest as the engine counts it.
        breakdown = said.breakdown.format(
            bonus=signed(bonus),
            position=signed(position.bonus),
            where=position.words,
            modifier=signed(pairing.modifier),
            rest=signed(forecast.bonus - position.bonus),
        )
    at_the_table = pairing.attacker.member_id is not None
    table_note = ""
    if line and is_shot:
        table_note = said.shot_note
    elif line and from_range:
        table_note = said.charge_note
    options = tuple(
        OptionReading(
            letter=option.letter,
            # The engine's sentence for the paired attack gives odds that do
            # not know the Game Master's modifier; the row's own line does.
            line=line if option is attack else option.plain,
            cost=option.cost,
            # The paired blow is resolved here whatever the engine calls it
            # (a blow from the rear is its CHARGE ATTACK), unless it starts
            # from a range, where the charge is moved at the table.
            on_dashboard=option.name in ON_THE_DASHBOARD
            or (option is attack and not from_range),
            # Anyone's option that rolls nothing is taken with a button; a
            # member's too, since a weapon a fumble took must be picked up.
            can_act=option is not attack and may_act(option),
        )
        for option in menu
    )
    # Last, because it plays the attack on these scratch figures as far as
    # the first die nobody has stated: what the row asks for next.
    can_state = bool(line) and not (is_shot or from_range)
    owed, stale = _owed(pairing, laid, attacker, attack) if can_state else (None, "")
    return read(
        owed=owed,
        stated_note=stale,
        line=line,
        target_number=target_number,
        bonus=bonus,
        face=face,
        why_not=why_not,
        arc_note="" if laid.arc_placed else said.arc_not_placed,
        arc_moot=(
            said.arc_moot.format(name=target_name, bonus=signed(position.bonus))
            if position.down
            else ""
        ),
        breakdown=breakdown,
        position_bonus=position.bonus if line else None,
        priced_arc=position.arc if line else "",
        options=options,
        can_resolve=can_state,
        member_note=(
            said.member_note.format(name=attacker_name)
            if can_state and at_the_table
            else ""
        ),
        at_the_table=at_the_table,
        table_note=table_note,
    )


@dataclass(frozen=True)
class CombatTable:
    """The combat panel as it stands.

    Attributes:
        turn: The turn the table is in.
        party: The party's cards, in the roster's order.
        others: Everyone else's, in the order they stood.
        exchanges: Each pairing between fighters still at the table.
    """

    turn: int
    party: tuple[FighterCard, ...]
    others: tuple[FighterCard, ...]
    exchanges: tuple[Exchange, ...]


def combat_table(expedition: Expedition) -> CombatTable:
    """The combat panel, read from the records.

    Reads only: nothing is locked and nothing is written, so a fighter with
    no seat yet is read through one that is never saved, and a pairing whose
    fighter has left the table is passed over until the next change clears
    it.
    """
    members = members_at_the_table(expedition)
    figures = figures_at_the_table(expedition)
    seats = {
        (seat.member_id, seat.figure_id): seat
        for seat in expedition.seats.select_related(
            "member", "figure__character", "figure__beast"
        )
    }

    def seat_of(member: Any = None, figure: ExpeditionFigure | None = None) -> Seat:
        key = (member.pk if member else None, figure.pk if figure else None)
        return seats.get(key) or Seat(
            expedition=expedition, member=member, figure=figure
        )

    present = {character.pk for character in members}
    standing = {figure.pk for figure in figures}
    here = {
        seat.pk
        for seat in seats.values()
        if seat.member_id in present or seat.figure_id in standing
    }
    pairings = expedition.pairings.select_related(
        "attacker__member",
        "attacker__figure__character",
        "attacker__figure__beast",
        "target__member",
        "target__figure__character",
        "target__figure__beast",
    )
    return CombatTable(
        turn=expedition.turn,
        party=tuple(
            _card(expedition, seat_of(member=character), expedition.rolled_here)
            for character in members
        ),
        others=tuple(_card(expedition, seat_of(figure=figure)) for figure in figures),
        exchanges=tuple(
            read_exchange(pairing)
            for pairing in pairings
            if pairing.attacker_id in here and pairing.target_id in here
        ),
    )
