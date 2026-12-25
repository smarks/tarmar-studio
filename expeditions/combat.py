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

import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any, TypeGuard

import tarmar_rules
from django.db.models import Q
from tarmar_engine import combat_math, hexes
from tarmar_engine.actions import YIELD_SUFFIX
from tarmar_engine.state import CombatantState

from battle.persistence import TARMAR_PROFILE
from battle.turn_menu import player_menu
from characters.attack import MAX_SITUATIONAL
from common.helpers import database_integer
from common.rolling import Roller, roll_payload
from common.signed_numbers import signed

from . import initiative
from .dice import DieOwed, HeldDice, Owed, held_dice
from .encounters import standing_figure
from .events import record_event
from .models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    INITIATIVE_KINDS,
    KIND_COMBAT_ENDED,
    KIND_DICE_LET_GO,
    KIND_DICE_SET_ASIDE,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_READIED,
    KIND_STANCE,
    KIND_TURN,
    MAX_RANGE_HEXES,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from .panels import ARRANGED_PANELS, TURN_PANELS
from .payload_keys import SEATS
from .seating import (
    DEFENDING,
    DODGING,
    FIGURE_REF,
    MEMBER_REF,
    PRONE,
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    TABLE_STATE_FLAGS,
    TURN_TABLE_STATES,
    NotSeated,
    fall_of,
    kept_after,
    save_due,
    seat_name,
    seat_ref,
    seated,
    weapon_held,
)

# How the page names a fighter, which the combat table's callers read from here.
from .seating import figure_ref as figure_ref
from .seating import member_ref as member_ref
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
from .table import (
    FIRST_BESIDE_ID,
    HAND_TO_HAND,
    Beside,
    Table,
    begin_turn,
    lay_alone,
    lay_out,
    play,
)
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
#: The options the dashboard resolves: the attacks above, shots and throws
#: among them, the two stances, standing up, and the weapon handling a figure
#: needs once a fumble has taken its weapon. Everything else the engine lists
#: is played at the table: moves, charges into hand to hand, grapples, casts.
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
    a member against a member. Two figures stand one distance apart, so a
    pairing set the other way round to one already there takes that
    pairing's range (:func:`reverse_of`).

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
        reverse = Pairing.objects.filter(attacker=attacked, target=attacking).first()
        pairing, made = Pairing.objects.get_or_create(
            attacker=attacking,
            target=attacked,
            defaults={
                "expedition": expedition,
                "range_hexes": None if reverse is None else reverse.range_hexes,
            },
        )
        if not made:
            raise ExpeditionRefusal(
                refusals.paired_already.format(
                    attacker=seat_name(attacking), target=seat_name(attacked)
                )
            )
        return pairing


def reverse_of(pairing: Pairing) -> Pairing | None:
    """The pairing of the same two figures the other way round, if the table
    has one. The two share a distance: two figures stand hand to hand or so
    many hexes apart, never both, so the range is written to both together
    (:func:`set_facts`, :func:`pair`).

    A pairing between seats never saved (the workbench's draft) has none:
    an unsaved seat is in no pairing.
    """
    if pairing.attacker_id is None or pairing.target_id is None:
        return None
    return Pairing.objects.filter(
        attacker_id=pairing.target_id, target_id=pairing.attacker_id
    ).first()


def unpair(expedition_id: int, actor: Any, pairing_id: int) -> None:
    """Take a pairing off the table.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        expedition.pairings.get(pk=pairing_id).delete()


def parse_range(given: object) -> int | None:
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


def parse_modifier(given: object) -> int:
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

    The range is the two figures' distance, so it is written to the pairing
    of the same two the other way round too, if there is one
    (:func:`reverse_of`); its arc and modifier are its own. Facts left
    contradictory by an older table (one way hand to hand, the other at a
    range) are evened by this, whichever of the two is changed: both take
    the range stated now.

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
            stated at the table are held for the pairing, or for the pairing
            the other way round when its range would move, or its facts are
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
        pairing.range_hexes = parse_range(range_hexes)
        pairing.modifier = parse_modifier(modifier)
        even_the_reverse(pairing, reverse_of(pairing))
        pairing.save(update_fields=["arc", "range_hexes", "modifier"])
        return pairing


def at_another_distance(
    reverse: Pairing | None, pairing: Pairing
) -> TypeGuard[Pairing]:
    """Whether the pairing the other way round (:func:`reverse_of`) is there
    and states another distance than a pairing does."""
    return reverse is not None and reverse.range_hexes != pairing.range_hexes


def reverse_refusal(pairing: Pairing, reverse: Pairing | None) -> str:
    """Why a pairing's range cannot be given to the pairing the other way
    round, in words: that one holds dice, thrown against the distance as it
    stands, and the range differs; ``""`` when it can, or need not move.

    Args:
        pairing: The pairing, with the range it is to have; it may be one
            never saved (the combat workbench's draft).
        reverse: The pairing the other way round (:func:`reverse_of`).
    """
    if not at_another_distance(reverse, pairing) or not reverse.stated:
        return ""
    return words().refusals.reverse_facts_locked.format(
        attacker=seat_name(reverse.attacker), target=seat_name(reverse.target)
    )


def even_the_reverse(pairing: Pairing, reverse: Pairing | None) -> bool:
    """Give the pairing the other way round a pairing's range, since the
    two share a distance (:func:`reverse_of`). Called with the expedition's
    row locked.

    Returns:
        Whether its range moved.

    Raises:
        ExpeditionRefusal: Its range would move under dice it holds
            (:func:`reverse_refusal`).
    """
    if why_not := reverse_refusal(pairing, reverse):
        raise ExpeditionRefusal(why_not)
    if not at_another_distance(reverse, pairing):
        return False
    reverse.range_hexes = pairing.range_hexes
    reverse.save(update_fields=["range_hexes"])
    return True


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


#: What ``Pairing.held_setup`` holds, by key: whether the workbench made the
#: pairing to hold the first die; the facts it found on a pairing it did not
#: make; the range it found on the pairing the other way round, when it moved
#: it; the target's table state before and after it took the response as
#: their stance; the seats it saved for the first time; and the facts it
#: left on the pairing, so that what it made is handed back only while it
#: still holds them.
SETUP_MADE = "made"
#: A pairing's two fighters, as the queries that name them select them.
PAIRING_FIGHTERS = (
    "attacker__member",
    "attacker__figure__character",
    "attacker__figure__beast",
    "target__member",
    "target__figure__character",
    "target__figure__beast",
)
SETUP_FACTS = "facts"
SETUP_REVERSE_RANGE = "reverse_range"
SETUP_STANCE = "stance"
SETUP_SEATS = SEATS
SETUP_LEFT = "left"


def left_as_is_said(
    attacker: str, target: str, *, stance_kept: bool, pairing_kept: bool
) -> list[str]:
    """What the log says, under the line that let it be, of what the combat
    workbench set up for a blow and was left as it is, not handed back: the
    target's stance, the pairing. Undo says it so, and so do Start over and
    the turn moving on.

    Args:
        attacker: Whose blow it was.
        target: At whom.
        stance_kept: The target's stance has changed since.
        pairing_kept: The pairing has changed since.
    """
    said = words().log
    return [
        *([said.undo_left_table.format(name=target)] if stance_kept else []),
        *(
            [said.undo_pairing_left.format(attacker=attacker, target=target)]
            if pairing_kept
            else []
        ),
    ]


@dataclass(frozen=True)
class LetGo:
    """Dice held for a pairing's blow, let go, and what was handed back.

    Attributes:
        attacker: Whose blow they were for.
        target: At whom.
        rolled: The totals of the dice the site rolled for it, in order.
        stance_kept: The target's stance was left as it is, not handed
            back, because it has changed since the dice were held.
        pairing_kept: The pairing was left as it is, not handed back,
            because it has changed since the dice were held.
    """

    attacker: str
    target: str
    rolled: tuple[int, ...]
    stance_kept: bool
    pairing_kept: bool

    @property
    def left_unsaid(self) -> list[str]:
        """What was left as it is (:func:`left_as_is_said`), when no line
        of the dice set aside has said it already; else nothing."""
        if self.rolled:
            return []
        return left_as_is_said(
            self.attacker,
            self.target,
            stance_kept=self.stance_kept,
            pairing_kept=self.pairing_kept,
        )


@dataclass(frozen=True)
class HandedBack:
    """What was left as it is, not handed back, of what the combat
    workbench set up to hold a blow's first die (:func:`hand_back_setup`).

    Attributes:
        stance_kept: The target's stance has changed since.
        pairing_kept: The pairing holds other facts or dice than the
            workbench left on it, so it is left at the table as it is.
    """

    stance_kept: bool
    pairing_kept: bool


def _facts(pairing: Pairing) -> list[Any]:
    """A pairing's arc, range and modifier, as ``Pairing.held_setup`` keeps
    them."""
    return [pairing.arc, pairing.range_hexes, pairing.modifier]


def hand_back_setup(
    pairing_id: int, target_seat_id: int, setup: Mapping[str, Any]
) -> HandedBack:
    """Hand back what the combat workbench set up to hold a blow's first
    die (``Pairing.held_setup``), each part only while it still holds what
    the workbench left; called with the expedition's row locked, once the
    dice are let go or the blow they were for is undone.

    The target's stance is put back only while what the workbench changed of
    their table state (Defend, Dodge) is as it left it; the rest of the
    table state is left as it stands. The pairing, while it holds no dice and the facts
    the workbench left on it, is deleted if the workbench made it, and is
    otherwise given back the facts it had; the pairing the other way round
    gets its range back while it holds no dice and still stands at the
    distance the workbench gave it. A seat the workbench saved for the
    first time is deleted only when it holds nothing else: no pairing
    either way, no table state, no fight begun through it and no weapon on
    the ground.

    Args:
        pairing_id: The pairing the blow was for; it may be gone.
        target_seat_id: The target's seat; it may be gone.
        setup: What the workbench set up.
    """
    stance_kept = False
    if SETUP_STANCE in setup:
        before, left = setup[SETUP_STANCE]
        changed = {
            field for field in {*before, *left} if before.get(field) != left.get(field)
        }
        seat = Seat.objects.filter(pk=target_seat_id).first()
        if seat is not None and all(
            seat.table_state.get(field) == left.get(field) for field in changed
        ):
            kept = dict(seat.table_state)
            for field in changed:
                if field in before:
                    kept[field] = before[field]
                else:
                    kept.pop(field, None)
            seat.table_state = kept
            seat.save(update_fields=["table_state"])
        elif seat is not None:
            stance_kept = True
    pairing = Pairing.objects.filter(pk=pairing_id).first()
    left_facts = setup.get(SETUP_LEFT)
    as_left = (
        pairing is not None
        and not pairing.stated
        and (left_facts is None or _facts(pairing) == list(left_facts))
    )
    if pairing is not None and as_left:
        reverse = reverse_of(pairing)
        if (
            SETUP_REVERSE_RANGE in setup
            and reverse is not None
            and not reverse.stated
            and reverse.range_hexes == pairing.range_hexes
        ):
            reverse.range_hexes = setup[SETUP_REVERSE_RANGE]
            reverse.save(update_fields=["range_hexes"])
        if setup.get(SETUP_MADE):
            pairing.delete()
        elif SETUP_FACTS in setup:
            pairing.arc, pairing.range_hexes, pairing.modifier = setup[SETUP_FACTS]
            pairing.save(update_fields=["arc", "range_hexes", "modifier"])
    for seat in Seat.objects.filter(pk__in=setup.get(SETUP_SEATS, [])):
        if (
            not seat.table_state
            and seat.started_pools is None
            and not seat.ground_weapons
            and not Pairing.objects.filter(Q(attacker=seat) | Q(target=seat)).exists()
        ):
            seat.delete()
    return HandedBack(
        stance_kept=stance_kept, pairing_kept=pairing is not None and not as_left
    )


def let_go_of_dice(expedition: Expedition, actor: Any, pairing: Pairing) -> LetGo:
    """Let go of the dice held for a pairing's blow, and hand back what the
    combat workbench changed to hold the first of them
    (:func:`hand_back_setup`). Dice the site rolled are said in a line of
    their own, so that no roll is thrown away unseen, with what was left as
    it is under it; dice typed in are not, and what was left as it is is
    the caller's to say (:attr:`LetGo.left_unsaid`).

    Args:
        expedition: The expedition, its row locked by the caller.
        actor: The account making the change.
        pairing: The pairing, which holds dice.
    """
    setup = pairing.held_setup
    rolled = tuple(
        die.total
        for die in held_dice(pairing.stated, pairing.held_faces)
        if die.rolled_here
    )
    attacker, target = seat_name(pairing.attacker), seat_name(pairing.target)
    # Saving no dice lets go of what they were held for, the setup with them.
    pairing.stated = []
    pairing.save(update_fields=["stated"])
    back = hand_back_setup(pairing.pk, pairing.target_id, setup)
    if rolled:
        record_event(
            expedition,
            KIND_DICE_SET_ASIDE,
            actor=actor,
            payload={
                LET_GO_ATTACKER: attacker,
                LET_GO_TARGET: target,
                LET_GO_ROLLED: list(rolled),
            },
            lines=left_as_is_said(
                attacker,
                target,
                stance_kept=back.stance_kept,
                pairing_kept=back.pairing_kept,
            ),
            attacker=attacker,
            target=target,
            totals=words().log.dice_set_aside_joiner.join(map(str, rolled)),
        )
    return LetGo(attacker, target, rolled, back.stance_kept, back.pairing_kept)


def start_over(expedition_id: int, actor: Any, pairing_id: int, seen: object) -> bool:
    """Let go of the dice held for a pairing's attack, and hand back what
    the combat workbench changed to hold them (:func:`let_go_of_dice`).

    Nothing of a half-entered action was ever written, so there is nothing
    else to put back; the pairing's facts may be changed again. What was
    left as it is, having changed since, is said as Undo says it: under the
    line of the dice set aside, or in a line of the dice let go.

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
        pairing = expedition.pairings.select_related("attacker", "target").get(
            pk=pairing_id
        )
        if not pairing.stated:
            return False
        refuse_unless_seen(
            seen,
            stated_mark(pairing.stated),
            words().refusals.start_over_moved_on,
            ARRANGED_PANELS,
        )
        let_go = let_go_of_dice(expedition, actor, pairing)
        if left := let_go.left_unsaid:
            record_event(
                expedition,
                KIND_DICE_LET_GO,
                actor=actor,
                payload={
                    LET_GO_ATTACKER: let_go.attacker,
                    LET_GO_TARGET: let_go.target,
                },
                lines=left,
                attacker=let_go.attacker,
                target=let_go.target,
            )
        return True


def kept_with_response(seat: Seat, response: str) -> dict[str, Any]:
    """A seat's table state with a target's response as their stance:
    Defend, Dodge, or neither for ``"none"``.

    Raises:
        NotSeated: The seat's fighter cannot be seated.
    """
    figure = seated(seat, ATTACKER_ID)
    figure.defending = response == DEFENDING
    figure.dodging = response == DODGING
    return kept_after(figure, seated(seat, ATTACKER_ID, with_table_state=False))


@dataclass(frozen=True)
class Played:
    """A pairing's attack played on scratch figures (:func:`play_held`).

    Attributes:
        told: The engine's events, in order.
        losses: For the attacker and then the target, their name and the
            Fatigue and the Body the attack took from them.
    """

    told: list[dict[str, Any]]
    losses: tuple[tuple[str, int, int], ...]


def play_held(pairing: Pairing, letter: str, dice: HeldDice) -> Played:
    """Play a pairing's attack on scratch figures with the dice given, as
    far as they go: the option of that letter aimed at the target, or the
    paired attack for ``""``. Nothing is written.

    Returns:
        What the engine told and what the attack took from each figure.

    Raises:
        DieOwed: The dice ran out with a die still owed.
        ExpeditionRefusal: A die held is one the roll cannot show; or the
            attacker's menu offers no such attack at the target.
    """
    attacker = seated(pairing.attacker, ATTACKER_ID)
    target = seated(pairing.target, TARGET_ID)
    laid = lay_pairing(pairing, attacker, target)
    menu = menu_for(laid, attacker)
    attack = option_meant(pairing, menu, letter)
    if attack is None:
        raise ExpeditionRefusal(
            words().refusals.not_on_the_menu.format(
                attacker=seat_name(pairing.attacker), target=seat_name(pairing.target)
            )
        )
    before = [(figure.fatigue, figure.body) for figure in (attacker, target)]
    told = play(laid, attacker, attack, dice, modifier=pairing.modifier)
    return Played(
        told=told,
        losses=tuple(
            (figure.name, fatigue - figure.fatigue, body - figure.body)
            for figure, (fatigue, body) in zip((attacker, target), before, strict=True)
        ),
    )


def note_sheet_changed(expedition: Expedition, character_id: int) -> int:
    """Mark the pairings holding dice with a member in them, whose sheet was
    just changed in the dashboard's edit panel (#427).

    The dice were thrown against the numbers the sheet gave then, so the
    combat panel says, until they are resolved or started over, that those
    numbers may have moved (:meth:`Pairing.save` clears the mark with them).
    A pairing holding no dice is left alone: its numbers are read afresh.

    Whether the dice can go on is not this mark's to say: the table they
    were thrown against does (:func:`table_mark`), and an edit that reaches
    it leaves them stale on its own. What this still says that the table
    does not: that the change was a sheet edit, and whose; that a sheet was
    edited at all when the edit left the table as it was (the dice go on,
    and the panel still tells the Game Master the sheet moved under them);
    and the same for dice held from before the table was kept beside them.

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


#: What a line of dice let go (set aside, or let go by Start over) keeps:
#: the two the blow was between, by name, and the totals of the dice the
#: site had rolled for it.
LET_GO_ATTACKER = "attacker"
LET_GO_TARGET = "target"
LET_GO_ROLLED = "rolled"


#: A stance line's payload: whose seat, and what it keeps after the change;
#: and the change itself, the stance and whether it was taken (lines written
#: before 2026-12-24 hold the first two alone).
STANCE_SEAT = "seat"
STANCE_TABLE_STATE = "table_state"
STANCE_CHANGED = "stance"
STANCE_TAKEN = "taken"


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
            payload={
                STANCE_SEAT: seat_ref(seat),
                STANCE_TABLE_STATE: seat.table_state,
                STANCE_CHANGED: stance,
                STANCE_TAKEN: taken,
            },
            name=name,
            stance=_stance_words(str(stance), taken),
        )


def ready_mark(figure: CombatantState) -> str:
    """How ready a fighter is to shoot, as one mark its card's "ready to
    shoot again" sends back to say what it was showing (:func:`make_ready`):
    the turns its weapon in hand has left to reload, and whether its last
    shot is spent."""
    return (
        f"{figure.weapon.reload_turns_left}{MARK_JOINER}{int(figure.last_shot_spent)}"
    )


def is_spent(figure: CombatantState) -> bool:
    """Whether a fighter has anything to be made ready: a weapon in hand
    still being reloaded, or its last shot spent."""
    return figure.weapon.reload_turns_left > 0 or figure.last_shot_spent


def make_ready(
    expedition_id: int, actor: Any, fighter: object, seen: object
) -> ExpeditionEvent:
    """Make a fighter ready to shoot again, by the Game Master's word: the
    weapon in hand loaded, and a spent last shot given back, as the engine
    readies a figure (``reload_turns_left`` to nothing, ``last_shot_spent``
    let go).

    The rules hold a fighter to its reload and to one last shot an
    engagement; this is the Game Master lifting them, as a Game Master may
    lift any rule the dashboard keeps. It writes its line, which Undo takes
    back until a turn begins after it (:func:`expeditions.undo`). A weapon
    thrown and lying at another figure's feet stays where it
    lies: going to it is played at the table, and End combat clears it.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        fighter: The fighter's reference (:func:`seat_ref`).
        seen: How ready the card that asked was showing them
            (:func:`ready_mark`): a card drawn before a shot or an undo
            changed that would otherwise make ready a fighter its reader
            never saw.

    Returns:
        The log line.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, the
            fighter cannot be seated or is out of the fight (dead or
            unconscious), the card showed them as they no longer are, or
            there is nothing to make ready.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        seat = _seat_for(expedition, fighter)
        refusals = words().refusals
        name = seat_name(seat)
        try:
            fresh = seated(seat, ATTACKER_ID, with_table_state=False)
            figure = seated(seat, ATTACKER_ID)
        except NotSeated:
            raise ExpeditionRefusal(refusals.not_seated.format(name=name)) from None
        if not figure.active:
            raise ExpeditionRefusal(refusals.ready_while_down.format(name=name))
        refuse_unless_seen(
            seen,
            ready_mark(figure),
            refusals.ready_moved_on.format(name=name),
            ARRANGED_PANELS,
        )
        if not is_spent(figure):
            # The seat a press made, if it made one, goes with the refusal.
            raise ExpeditionRefusal(refusals.ready_nothing.format(name=name))
        figure.weapon = replace(figure.weapon, reload_turns_left=0)
        figure.last_shot_spent = False
        before = seat.table_state
        seat.table_state = kept_after(figure, fresh)
        seat.save(update_fields=["table_state"])
        return record_event(
            expedition,
            KIND_READIED,
            actor=actor,
            payload={
                SEAT_ID: seat.pk,
                TABLE_STATE_BEFORE: before,
                TABLE_STATE_AFTER: seat.table_state,
            },
            name=name,
        )


def _turn_begun(expedition: Expedition, seat: Seat) -> dict[str, Any]:
    """What a seat keeps once the next turn has begun for its fighter.

    The turn begins the engine's way (:func:`expeditions.table.begin_turn`),
    on a table of the fighter's own with whoever it is set hand to hand
    with beside it (:func:`hand_to_hand_with`), so the engine reads whether
    it starts the turn engaged: stances are let go, a crossbow in hand comes
    a turn closer to loaded, and One Last Shot comes back to a figure that
    starts the turn disengaged. The seat then keeps what it keeps after any
    action (:func:`expeditions.seating.kept_after`).

    A fighter who cannot be seated (a character since deleted, or not
    complete) is let go of its stances alone, as the engine lets them go,
    and keeps the rest as it stood.
    """
    try:
        fresh = seated(seat, ATTACKER_ID, with_table_state=False)
        figure = seated(seat, ATTACKER_ID)
    except NotSeated:
        flags = CombatantState(combatant_id=ATTACKER_ID, name="")
        for flag in TABLE_STATE_FLAGS:
            setattr(flags, flag, bool(seat.table_state.get(flag)))
        flags.reset_for_turn()
        return {
            name: value
            for name, value in seat.table_state.items()
            if name not in TABLE_STATE_FLAGS or getattr(flags, name)
        }
    begin_turn(lay_alone(figure, hand_to_hand_with(seat)))
    return kept_after(figure, fresh)


def _roll_initiative(
    expedition: Expedition,
    actor: Any,
    roller: Roller | None,
    rolled_already: Sequence[dict[str, Any]] = (),
) -> ExpeditionEvent | None:
    """Roll initiative for the turn the table is in, keep it, and write its
    line. Called with the expedition's row locked.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        roller: What throws the dice; the site's own when not given.
        rolled_already: The turn's initiative as kept, when it has been
            rolled and some have joined the table since: only they throw
            (:func:`expeditions.initiative.roll`).

    Returns:
        The line, or ``None`` when nobody at the table has a die to throw,
        and nothing is rolled or kept.
    """
    rolled = initiative.roll(
        seats_at_the_table(expedition),
        expedition.turn,
        roller or Roller(),
        rolled_already,
    )
    if rolled is None:
        return None
    before = expedition.initiative
    expedition.initiative = rolled.kept
    expedition.save(update_fields=["initiative", "updated_at"])
    joiner = words().combat_panel.initiative_joiner
    return record_event(
        expedition,
        KIND_INITIATIVE_ROLLED,
        actor=actor,
        payload={
            initiative.PAYLOAD_BEFORE: before,
            initiative.PAYLOAD_AFTER: rolled.kept,
            initiative.PAYLOAD_ROLLS: roll_payload(rolled.rolls),
        },
        lines=rolled.lines,
        turn=expedition.turn,
        order=joiner.join(rolled.names),
        joined=(
            words().log.initiative_joined.format(names=joiner.join(rolled.joined))
            if rolled.joined
            else ""
        ),
    )


def roll_initiative(
    expedition_id: int,
    actor: Any,
    seen: object,
    named: object,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Roll initiative for the turn the table is in: for everyone when the
    turn has none yet, or for those who have joined the table since it was
    rolled, each of the rest keeping what they rolled.

    Next turn rolls it for each turn it begins; this is for a turn that has
    none (the table's first, before any turn is counted, one whose roll was
    undone, or one begun before there was a fight), and for fighters stood
    or added in the middle of a turn.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn the page that asked was showing: a page drawn before
            the turn moved on would roll for a turn it never showed.
        named: The fighters the page showed as not rolled
            (:func:`expeditions.initiative.named_refs`): the ones the press
            throws for. A page drawn before another fighter joined, or
            before another tab rolled, would throw for others than it named.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The line, the engine's own lines under it.

    Raises:
        ExpeditionRefusal: The page did not say which turn or which fighters
            it showed, or the table has moved on from either; there is no
            fight to order (nobody of the party, or nobody set against them,
            who can act); or everyone who can act has rolled already.
    """
    refusals = words().refusals
    with locked(expedition_id, actor) as expedition:
        refuse_unless_seen(
            seen,
            expedition.turn,
            refusals.initiative_turn_moved_on.format(turn=expedition.turn),
            TURN_PANELS,
        )
        clear_departed(expedition, actor)
        seats = seats_at_the_table(expedition)
        rolled_already = initiative.of_turn(expedition)
        refuse_unless_seen(
            named,
            [seat_ref(seat) for seat in initiative.joined(seats, rolled_already or ())],
            refusals.initiative_fighters_moved_on,
            TURN_PANELS,
        )
        why_not = initiative.why_not_roll(seats)
        if why_not:
            raise ExpeditionRefusal(why_not)
        event = _roll_initiative(expedition, actor, roller, rolled_already or ())
        if event is None:
            raise ExpeditionRefusal(
                refusals.initiative_already_rolled.format(turn=expedition.turn)
            )
        return event


def set_initiative(
    expedition_id: int, actor: Any, seen: object, fighter: object, total: object
) -> ExpeditionEvent:
    """Set one fighter's initiative total for the turn by hand, the Game
    Master's word over the dice, and order everyone again by the engine.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn's initiative as the page showed it
            (:func:`expeditions.initiative.mark`): a page drawn before another roll or
            another setting would set a total against an order it never
            showed.
        fighter: The fighter's reference (:func:`seat_ref`).
        total: The total, a whole number.

    Returns:
        The line, the engine's order under it.

    Raises:
        ExpeditionRefusal: The page did not say what it showed or the order
            has changed since; the turn has no initiative yet; the fighter
            did not roll for it, or cannot act now; the total is not a whole
            number in the band; or it is the total they have already.
    """
    refusals = words().refusals
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        order = initiative.of_turn(expedition)
        refuse_unless_seen(
            seen,
            initiative.mark(order),
            refusals.initiative_order_moved_on,
            TURN_PANELS,
        )
        if order is None:
            raise ExpeditionRefusal(
                refusals.initiative_set_before_roll.format(turn=expedition.turn)
            )
        entry = next((one for one in order if one[initiative.REF] == fighter), None)
        if entry is None:
            raise ExpeditionRefusal(refusals.initiative_not_in_order)
        seats = seats_at_the_table(expedition)
        shown = next(
            (
                one
                for one in initiative.reading(expedition, seats).entries
                if one.ref == fighter
            ),
            None,
        )
        if shown is not None and shown.down:
            # The engine orders only those who can act.
            raise ExpeditionRefusal(
                refusals.initiative_set_fallen.format(
                    name=entry[initiative.NAME], state=shown.down
                )
            )
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or not initiative.LOWEST_TOTAL <= total <= initiative.HIGHEST_TOTAL
        ):
            raise ExpeditionRefusal(
                refusals.initiative_total_out_of_range.format(
                    lowest=initiative.LOWEST_TOTAL, highest=initiative.HIGHEST_TOTAL
                )
            )
        if total == entry[initiative.TOTAL]:
            raise ExpeditionRefusal(
                refusals.initiative_total_unchanged.format(
                    name=entry[initiative.NAME], total=total
                )
            )
        rolled = initiative.set_total(
            seats, expedition.turn, order, str(fighter), total
        )
        before = expedition.initiative
        expedition.initiative = rolled.kept
        expedition.save(update_fields=["initiative", "updated_at"])
        return record_event(
            expedition,
            KIND_INITIATIVE_SET,
            actor=actor,
            payload={
                initiative.PAYLOAD_BEFORE: before,
                initiative.PAYLOAD_AFTER: rolled.kept,
            },
            lines=rolled.lines,
            name=entry[initiative.NAME],
            turn=expedition.turn,
            total=total,
            before=entry[initiative.TOTAL],
            order=words().combat_panel.initiative_joiner.join(rolled.names),
        )


def next_turn(
    expedition_id: int, actor: Any, seen: object, *, roller: Roller | None = None
) -> ExpeditionEvent:
    """Begin the next turn of combat.

    The count goes up by one and every figure's turn begins the engine's
    way (:func:`_turn_begun`): Defend and Dodge are let go, a figure that is
    down stays where it lies, a crossbow in hand comes a turn closer to
    loaded, and a figure that starts the turn disengaged has its One Last
    Shot again. The combat workbench's responses are let go with the
    stances, and dice still held are let go, with what the workbench
    changed to hold them (:func:`let_go_of_dice`). Then initiative is rolled
    for the turn begun, which the
    rules reroll every turn, when there is a fight to order: a line of its
    own after the turn's, which Undo can take back until the next turn
    begins.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn the page that asked was showing. "Next" is the turn
            after that one: a page drawn before the turn moved on would
            otherwise begin yet another, and let go of stances taken in the
            turn it never showed.
        roller: What throws the initiative dice; the site's own when not
            given.

    Returns:
        The turn's log line, naming the turn begun.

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
        # Dice still held were thrown in the turn that is ending: they are
        # let go, and what the workbench changed to hold them handed back,
        # before the turn's own steps.
        let_go = [
            let_go_of_dice(expedition, actor, pairing)
            for pairing in expedition.pairings.select_related(*PAIRING_FIGHTERS)
            if pairing.stated
        ]
        # A seat that keeps nothing has nothing for a turn to change: no
        # stance, no crossbow being loaded, no last shot spent. What the
        # turn changed is kept on its line, so an undo of an earlier action
        # can tell the turn's own steps from a change made since by hand.
        changed: dict[str, dict[str, dict[str, Any]]] = {}
        for seat in expedition.seats.exclude(table_state={}).select_related(
            "member", "figure__character", "figure__beast"
        ):
            kept = _turn_begun(expedition, seat)
            if kept != seat.table_state:
                changed[str(seat.pk)] = {
                    TABLE_STATE_BEFORE: seat.table_state,
                    TABLE_STATE_AFTER: kept,
                }
                seat.table_state = kept
                seat.save(update_fields=["table_state"])
        expedition.turn += 1
        expedition.save(update_fields=["turn", "updated_at"])
        # A response is a turn's choice, as Defend and Dodge are let go at
        # the turn's start: the workbench's drafts let go of theirs.
        Workbench.objects.filter(expedition=expedition).update(response="")
        # The turn ending had its initiative played on: Undo passes over its
        # lines from here, rather than offering one it would refuse.
        expedition.events.filter(
            kind__in=INITIATIVE_KINDS, undoable=True, undone_at__isnull=True
        ).update(undoable=False)
        begun = record_event(
            expedition,
            KIND_TURN,
            actor=actor,
            payload={"turn": expedition.turn, TURN_TABLE_STATES: changed},
            lines=[
                line
                for held in let_go
                for line in (
                    words().log.dice_let_go.format(
                        attacker=held.attacker, target=held.target
                    ),
                    *held.left_unsaid,
                )
            ],
            turn=expedition.turn,
        )
        if not initiative.why_not_roll(seats_at_the_table(expedition)):
            _roll_initiative(expedition, actor, roller)
        return begun


def end_combat(expedition_id: int, actor: Any) -> ExpeditionEvent | None:
    """End the fight at the table.

    Every character this table's blows have hurt gets the fight's one line
    in their history, as a board fight writes one when it ends. The table is
    then cleared: every pairing, every stance, every weapon out of a hand,
    and the turn count goes back to nothing. The figures, the party and
    their wounds stay as they are. The initiative rolled is let go, and so
    is every choice on the combat workbench.

    A history line cannot be taken back, so this is not undone, and no
    action before it that touched one of those characters is.

    With nothing at the table to end (nobody seated, no turn counted, no
    initiative rolled),
    nothing is changed and nothing is logged.

    Returns:
        The log line, naming the turn the fight ended in, or ``None`` when
        there was no fight to end.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        # Whatever was chosen on the workbench was chosen for this fight.
        Workbench.objects.filter(expedition=expedition).delete()
        turn = expedition.turn
        if not turn and not expedition.seats.exists() and not expedition.initiative:
            return None
        closed = close_fights(expedition, actor, open_fights(expedition))
        expedition.seats.all().delete()
        expedition.turn = 0
        expedition.initiative = {}
        expedition.save(update_fields=["turn", "initiative", "updated_at"])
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
class ReadyControl:
    """A card's "ready to shoot again": the Game Master's own override of a
    reload and a spent last shot (:func:`make_ready`).

    Attributes:
        label: What the button says.
        seen: How ready the card shows the fighter (:func:`ready_mark`),
            which the button sends back.
    """

    label: str
    seen: str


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
        ready: The Game Master's "ready to shoot again", for a fighter in
            the fight whose weapon in hand is being reloaded or whose last
            shot is spent; else ``None``. How many turns the reload has left
            is on its chip.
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
    ready: ReadyControl | None = None


def _saves_seen(expedition: Expedition, seat: Seat) -> int:
    """How many survival saves the log holds this turn for a seat's
    fighter, which the save's button sends back
    (:func:`expeditions.services.saves_this_turn`)."""
    if seat.figure is not None:
        return saves_seen_of(expedition, seat.figure)
    return saves_this_turn(expedition, character=seat.member)


def card_of(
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
            (
                figure.weapon.reload_turns_left > 0,
                said.reloading.format(turns=figure.weapon.reload_turns_left),
            ),
            (figure.last_shot_spent, said.last_shot_spent),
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
        ready=(
            ReadyControl(label=said.ready_button, seen=ready_mark(figure))
            if figure.active and is_spent(figure)
            else None
        ),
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
        aimed: Whether it is aimed at the target; else at nobody.
    """

    letter: str
    line: str
    cost: str
    on_dashboard: bool
    can_act: bool = False
    aimed: bool = False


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
        distance_note: Said when the pairing of the same two figures the
            other way round states another distance, which a table set
            before the two were kept in step can hold; ``""`` otherwise.
        left_off_note: Said when some of those the attacker is set hand to
            hand with in pairings of their own found no room beside it on
            this row's table, naming them; ``""`` otherwise.
        options: The engine's menu for the attacker against this target.
        can_resolve: Whether the row offers Resolve, which rolls the
            attack with the site's dice: there is a blow or a shot to price
            from where the figures stand, and it is not a charge. For a
            party member as for a monster.
        table_note: Why a priced attack has no Resolve, in words: a charge
            from a range is moved at the table first. Else ``""``.
        member_note: On a party member's row that can be resolved: that
            either the site rolls it or their player's dice are typed in.
        at_the_table: Whether the attacker is a party member, whose box for
            dice thrown at the table is in plain view; a monster's is folded
            away, since its dice are the site's unless the Game Master says.
        owed: The next die of the paired attack to be thrown at the table
            and stated, with the dice already stated taken as thrown;
            ``None`` when the attack cannot be stated from here.
        stated: The totals stated so far for the attack being entered.
        stated_note: Why the dice held can go no further, in words, when
            the table has changed under them (:func:`table_mark`), or they
            no longer fit the figures as they stand; else ``""``.
        table_mark: What dice stated now would be thrown against
            (:func:`table_mark`); ``""`` when nothing is laid out.
        saves: Whoever of the two owes a survival save now, each with the
            words that say so and the reference its button sends.
        target_offers: The engine's names for the options the target's own
            menu offers on the same table, read only when a response was
            asked about (:func:`read_exchange`); else empty.
        priced_letter: The engine's letter for the attack the line prices,
            or ``""``.
        complete: Whether the dice held are every die the attack rolls, as
            the combat workbench holds them until Resolve.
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
    left_off_note: str = ""
    distance_note: str = ""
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
    table_mark: str = ""
    saves: tuple[SaveOwed, ...] = ()
    target_offers: frozenset[str] = frozenset()
    priced_letter: str = ""
    complete: bool = False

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


def needs_words(target_number: int, bonus: int) -> str:
    """What a roll with these numbers needs on the d20, in the panel's
    words (:func:`_needs`)."""
    return _needs(target_number, bonus)[1]


def stale_words() -> str:
    """What a row says, and a die stated for it is refused in, when the dice
    held no longer fit the table they were thrown against."""
    said = words().combat_panel
    return said.stated_stale.format(reason=said.stated_stale_changed)


#: Fields of the engine's figure that only name it, which no roll reads: a
#: figure renamed while dice are held for it has not changed what they were
#: thrown against (:func:`table_mark`). Every other field is in the mark,
#: so a field the engine adds counts until it is named here.
DISPLAY_ONLY_FIELDS = frozenset({"name", "archetype"})


def table_mark(laid: Table, attack: Any) -> str:
    """A fingerprint of what dice stated for a pairing are thrown against.

    Taken from the laid table itself, so that no field the rules read is
    left out: every field of every figure on it as the engine holds them
    (the two, and whoever stands beside the attacker: where each stands,
    how it faces, whether it is up, armed, hurt) but those that only name it
    (:data:`DISPLAY_ONLY_FIELDS`), the weapons on the ground, whether the
    arc was placed, and the attack the engine's menu offers there with its
    numbers. Whatever changes any of it, by whichever path (a stance, a
    blow on another row, a sheet, a pairing made or parted, a figure gone),
    changes the mark, and dice held against the old one go no further
    (:func:`read_exchange`, :func:`expeditions.resolve.state_die`).

    The pairing's own facts (arc, range and modifier, which the runner
    applies) are not in it: :func:`set_facts` refuses to change them while
    dice are held (``facts_locked``), and the reverse pairing's range with
    them (``reverse_facts_locked``).

    Args:
        laid: The pairing's table, before anything is played on it.
        attack: The attack the row prices there, or ``None``.
    """
    forecast = getattr(attack, "forecast", None)
    table = asdict(laid.state)
    table["combatants"] = [
        {
            field: value
            for field, value in figure.items()
            if field not in DISPLAY_ONLY_FIELDS
        }
        for figure in table["combatants"]
    ]
    seen = {
        "table": table,
        "arc_placed": laid.arc_placed,
        "attack": None if attack is None else [attack.name, attack.letter],
        "numbers": None
        if forecast is None
        else [
            forecast.target_number,
            forecast.bonus,
            forecast.damage_expression,
            forecast.armour_stops,
        ],
    }
    # A field JSON cannot write raises here, so that it is seen, and not
    # written some way that changes from one reading to the next.
    written = json.dumps(seen, sort_keys=True)
    return hashlib.sha256(written.encode()).hexdigest()


def _owed(
    pairing: Pairing, laid: Table, attacker: CombatantState, attack: Any
) -> tuple[Owed | None, str, bool]:
    """The next die of a pairing's blow that is to be stated, found by
    playing the blow on its scratch table with the dice held so far.

    Nothing is written: the figures are the reading's own, and are spent by
    this.

    Returns:
        The die owed, ``""`` and False; or ``None``, ``""`` and True when
        the dice held are every die the blow rolls, as the workbench holds
        them; or ``None``, why not in words, and False when the dice held no
        longer fit the figures as they now stand (a weapon changed on the
        sheet, a stance taken since).
    """
    dice = HeldDice(held_dice(pairing.stated, pairing.held_faces))
    try:
        play(laid, attacker, attack, dice, modifier=pairing.modifier)
    except DieOwed as asked:
        return asked.owed, "", False
    except ExpeditionRefusal as refused:
        return None, words().combat_panel.stated_stale.format(reason=refused), False
    if pairing.held_letter and pairing.stated and not dice.left_over:
        # The workbench holds every die of the blow until it is resolved.
        return None, "", True
    # The dice held would finish the blow as things stand now, and a row of
    # the panel resolves the blow on its last die, so when they were stated
    # they did not; or the blow ends before every die held is used. Either
    # way something has changed under them.
    return None, stale_words(), False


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


def hand_to_hand_with(seat: Seat, *, apart_from: Seat | None = None) -> list[Beside]:
    """Everyone a seat's fighter is set hand to hand with (no range stated)
    in a pairing of its own, seated, each with how it stands to the fighter
    as that pairing says: to stand beside the fighter on a table laid for
    it, so the engine, and not the dashboard, reads whether it is engaged.

    One set against it in two pairings stands once, as the first of them
    says. Whoever cannot be seated (a character deleted) engages nobody, and
    a seat never saved is in no pairing, so engages nobody either.

    Args:
        seat: The fighter's seat.
        apart_from: A seat already on the table: the target of the pairing
            the table is laid for, which stands where that pairing says.
    """
    if seat.pk is None:
        return []
    pairings = (
        Pairing.objects.filter(
            Q(attacker=seat) | Q(target=seat),
            expedition_id=seat.expedition_id,
            range_hexes__isnull=True,
        )
        .select_related(
            "attacker__member",
            "attacker__figure__character",
            "attacker__figure__beast",
            "target__member",
            "target__figure__character",
            "target__figure__beast",
        )
        .order_by("pk")
    )
    standing = {seat.pk}
    if apart_from is not None and apart_from.pk is not None:
        standing.add(apart_from.pk)
    beside: list[Beside] = []
    for pairing in pairings:
        strikes = pairing.attacker_id == seat.pk
        other = pairing.target if strikes else pairing.attacker
        if other.pk in standing:
            continue
        standing.add(other.pk)
        try:
            figure = seated(other, FIRST_BESIDE_ID + len(beside))
        except NotSeated:
            continue
        # The pairing says which of the two stands in which arc of the
        # other; the one striking faces the one it strikes.
        beside.append(
            Beside(figure=figure, sees_it_in=pairing.arc, stands_in=ARC_FRONT)
            if strikes
            else Beside(figure=figure, sees_it_in=ARC_FRONT, stands_in=pairing.arc)
        )
    return beside


def lay_pairing(
    pairing: Pairing, attacker: CombatantState, target: CombatantState
) -> Table:
    """Lay a pairing's two seated figures on its table, as its facts say,
    with the weapons lying at each one's feet, and whoever the attacker is
    set hand to hand with in pairings of its own beside it."""
    return lay_out(
        attacker,
        target,
        arc=pairing.arc,
        distance=pairing.range_hexes or HAND_TO_HAND,
        at_attacker_s_feet=[
            weapon_held(kept) for kept in pairing.attacker.ground_weapons
        ],
        at_target_s_feet=[weapon_held(kept) for kept in pairing.target.ground_weapons],
        beside_attacker=hand_to_hand_with(pairing.attacker, apart_from=pairing.target),
    )


def menu_for(laid: Table, attacker: CombatantState) -> list[Any]:
    """The engine's menu for the attacker on a pairing's table, without the
    doubles it lists for a figure yielding its move, and without what it
    offers at anyone standing beside the attacker for another pairing: that
    is the other pairing's row."""
    return [
        option
        for option in player_menu(TARMAR_PROFILE, laid.state, attacker)
        if not option.letter.endswith(YIELD_SUFFIX)
        and option.target_id in (None, TARGET_ID)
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
    """Whether an option of the menu is one the dashboard resolves, aimed at
    nobody or at the paired target. A shot or a throw is: what it leaves
    behind (a crossbow to reload, a last shot spent, a weapon thrown and
    lying where it fell) is kept on the seats."""
    return option.name in ON_THE_DASHBOARD and option.target_id in (None, TARGET_ID)


def resolved_here(pairing: Pairing, menu: list[Any], option: Any) -> bool:
    """Whether the dashboard resolves an option of a pairing's menu: the
    paired attack, unless it is a blow from a range (a charge, whose move is
    made at the table; a shot from there is resolved here), or any option
    :func:`may_act` takes.

    Which option is chosen does not enter into it: the row's line, the
    workbench's choices, its outcome and the resolving all ask this of the
    same menu, so that none of them offers what another refuses.
    """
    if option is paired_attack(pairing, menu):
        return pairing.range_hexes is None or option.name in SHOTS
    return may_act(option)


def option_meant(pairing: Pairing, menu: list[Any], letter: str) -> Any | None:
    """The option of a pairing's menu that a letter means, when the
    dashboard resolves it (:func:`resolved_here`): the paired attack for
    ``""``, else the first option of that letter. ``None`` when the menu
    holds no such option the dashboard resolves.

    The one reading of a letter, for the row's line
    (:func:`read_exchange`), the workbench's outcome and dice
    (:func:`play_held`) and the resolving
    (:func:`expeditions.resolve.resolve_action`).
    """
    if not letter:
        attack = paired_attack(pairing, menu)
        return (
            attack
            if attack is not None and resolved_here(pairing, menu, attack)
            else None
        )
    return next(
        (
            option
            for option in menu
            if option.letter == letter and resolved_here(pairing, menu, option)
        ),
        None,
    )


def _distance_note(pairing: Pairing, attacker: str, target: str) -> str:
    """What a row says when its reverse pairing states another distance
    (:attr:`Exchange.distance_note`)."""
    if not at_another_distance(reverse_of(pairing), pairing):
        return ""
    return words().combat_panel.distance_note.format(attacker=attacker, target=target)


def read_exchange(
    pairing: Pairing, *, letter: str = "", response: str | None = None
) -> Exchange:
    """Read one pairing from the records: the line, or why there is none,
    and the attacker's options.

    The engine's menu is never asked of a figure that cannot act: the dead
    and the unconscious are said to be so, and offered nothing.

    Args:
        pairing: The pairing, which may be one never saved, between seats
            never saved (the combat workbench's draft).
        letter: The attacker's option to price, by the engine's letter,
            when it is one aimed at the target; otherwise the option the
            dice held are for (``Pairing.held_letter``), and with none the
            paired attack, as a row of the panel prices it.
        response: How the target answers, for the workbench: ``"none"`` or
            a stance by the engine's field name, set on the target before
            the table is laid, in place of the stances the target holds.
            With one given, the target's own menu is read too
            (:attr:`Exchange.target_offers`).
    """
    said = words().combat_panel
    # The held letter means nothing once the dice are let go: a release that
    # predates it lets them go without clearing it.
    letter = letter or (pairing.held_letter if pairing.stated else "")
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
        # A fighter fallen or gone since dice were held: their table is not
        # the one the dice were thrown against.
        return read(
            why_not=why_not, stated_note=stale_words() if pairing.stated else ""
        )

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
    offers: frozenset[str] = frozenset()
    if response is not None:
        target.defending = response == DEFENDING
        target.dodging = response == DODGING
    laid = lay_pairing(pairing, attacker, target)
    menu = menu_for(laid, attacker)
    if response is not None:
        offers = frozenset(
            option.name for option in player_menu(TARMAR_PROFILE, laid.state, target)
        )
    attack = paired_attack(pairing, menu)
    # Only an option the dashboard resolves is priced in place of the
    # paired attack; whether each is offered does not depend on which.
    chosen = option_meant(pairing, menu, letter) if letter else None
    if chosen is not None and chosen.target_id == TARGET_ID:
        attack = chosen
    position = position_of(attacker, target)
    line = why_not = breakdown = ""
    target_number = bonus = face = None
    forecast = getattr(attack, "forecast", None)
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
    # A blow from a range is the engine's charge, whose move is made at the
    # table; a shot from there is resolved here.
    is_charge = attack is not None and not resolved_here(pairing, menu, attack)
    table_note = said.charge_note if line and is_charge else ""
    options = tuple(
        OptionReading(
            letter=option.letter,
            # The engine's sentence for the paired attack gives odds that do
            # not know the Game Master's modifier; the row's own line does.
            line=line if option is attack else option.plain,
            cost=option.cost,
            # The paired attack is resolved here whatever the engine calls it
            # (a blow from the rear is its CHARGE ATTACK), unless it is a
            # blow from a range, where the charge is moved at the table. A
            # shot is resolved here from any range.
            on_dashboard=resolved_here(pairing, menu, option),
            # Anyone's option that rolls nothing is taken with a button; a
            # member's too, since a weapon a fumble took must be picked up.
            # It depends on which option is priced, so only the panel's old
            # row reads it (the workbench reads on_dashboard); it goes with
            # that row in slice 5.
            can_act=option is not attack and may_act(option),
            aimed=option.target_id == TARGET_ID,
        )
        for option in menu
    )
    # Read before anything is played on the scratch figures.
    mark = table_mark(laid, attack)
    can_state = bool(line) and not is_charge
    complete = False
    if pairing.stated and pairing.stated_against not in ("", mark):
        # The dice held were thrown against another table.
        owed, stale = None, stale_words()
    elif can_state:
        # Last, because it plays the attack on these scratch figures as far
        # as the first die nobody has stated: what the row asks for next.
        owed, stale, complete = _owed(pairing, laid, attacker, attack)
    else:
        owed, stale = None, ""
    return read(
        owed=owed,
        stated_note=stale,
        table_mark=mark,
        line=line,
        target_number=target_number,
        bonus=bonus,
        face=face,
        why_not=why_not,
        arc_note="" if laid.arc_placed else said.arc_not_placed,
        distance_note=_distance_note(pairing, attacker_name, target_name),
        left_off_note=(
            said.left_off_note.format(
                attacker=attacker_name,
                names=said.left_off_joiner.join(laid.left_off),
            )
            if laid.left_off
            else ""
        ),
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
        target_offers=offers,
        priced_letter=getattr(attack, "letter", ""),
        complete=complete,
    )


@dataclass(frozen=True)
class CombatTable:
    """The combat panel as it stands.

    Attributes:
        turn: The turn the table is in.
        initiative: The initiative rolled for that turn, if it has been.
        party: The party's cards, in the roster's order.
        others: Everyone else's, in the order they stood.
        exchanges: Each pairing between fighters still at the table.
    """

    turn: int
    initiative: initiative.InitiativeReading
    party: tuple[FighterCard, ...]
    others: tuple[FighterCard, ...]
    exchanges: tuple[Exchange, ...]


def seats_at_the_table(
    expedition: Expedition,
    members: Sequence[Any] | None = None,
    figures: Sequence[ExpeditionFigure] | None = None,
) -> list[Seat]:
    """The seat of every fighter at the table, in the list written before
    the fight: the party in the roster's order, then the figures in the
    order they stood. A fighter with no seat yet is given one that is never
    saved.

    Args:
        expedition: The expedition.
        members: Those of the party at the table, when the caller has read
            them already (:func:`members_at_the_table`).
        figures: And the figures (:func:`figures_at_the_table`).
    """
    members = members_at_the_table(expedition) if members is None else members
    figures = figures_at_the_table(expedition) if figures is None else figures
    seats = {
        (seat.member_id, seat.figure_id): seat
        for seat in expedition.seats.select_related(
            "member", "figure__character", "figure__beast"
        )
    }
    return [
        seats.get((character.pk, None)) or Seat(expedition=expedition, member=character)
        for character in members
    ] + [
        seats.get((None, figure.pk)) or Seat(expedition=expedition, figure=figure)
        for figure in figures
    ]


def combat_table(expedition: Expedition) -> CombatTable:
    """The combat panel, read from the records.

    Reads only: nothing is locked and nothing is written, so a fighter with
    no seat yet is read through one that is never saved, and a pairing whose
    fighter has left the table is passed over until the next change clears
    it.
    """
    members = members_at_the_table(expedition)
    figures = figures_at_the_table(expedition)
    at_the_table = seats_at_the_table(expedition, members, figures)
    here = {seat.pk for seat in at_the_table if seat.pk is not None}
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
        initiative=initiative.reading(expedition, at_the_table),
        party=tuple(
            card_of(expedition, seat, expedition.rolled_here)
            for seat in at_the_table[: len(members)]
        ),
        others=tuple(
            card_of(expedition, seat) for seat in at_the_table[len(members) :]
        ),
        exchanges=tuple(
            read_exchange(pairing)
            for pairing in pairings
            if pairing.attacker_id in here and pairing.target_id in here
        ),
    )
