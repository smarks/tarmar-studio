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
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from typing import Any, TypeGuard

import tarmar_rules
from django.db.models import Q
from tarmar_engine import combat_math, hexes, weapons
from tarmar_engine.actions import YIELD_SUFFIX
from tarmar_engine.state import BattleState, CombatantState, WeaponState

from battle import mounted_only
from battle.models import Battle, BattleEvent
from battle.persistence import TARMAR_PROFILE
from battle.roll_lines import OUTCOME_KEY, PURPOSE_KEY
from battle.roll_outcomes import ATTACK_PURPOSE
from battle.turn_menu import player_menu
from characters.attack import MAX_SITUATIONAL
from common.helpers import database_integer
from common.rolling import dice_total_range
from common.signed_numbers import signed

from . import initiative
from .dice import DieOwed, HeldDice, HeldDie, LowestFaces, Owed, held_dice
from .encounters import standing_figure
from .events import record_event
from .models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    KIND_COMBAT_ENDED,
    KIND_DICE_LET_GO,
    KIND_DICE_SET_ASIDE,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_READIED,
    KIND_STANCE,
    KIND_TURN,
    MAX_RANGE_HEXES,
    ONE_TURN_KINDS,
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
    ACTION_STANCES,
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
    Answer,
    NotSeated,
    battles_holding,
    character_of,
    fall_of,
    keep_table_state,
    kept_after,
    seat_name,
    seat_ref,
    seated,
    stance_in,
    weapon_held,
)

# How the page names a fighter, which the combat table's callers read from here.
from .seating import figure_ref as figure_ref
from .seating import member_ref as member_ref
from .services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    ExpeditionRefusal,
    MovedOn,
    NotAMember,
    Unchanged,
    leave_table,
    live_fights,
    lock_everybody,
    locked,
    member_character,
    pairings_at_the_table,
    places_in_the_party,
    refuse_unless_seen,
    saved_seats_at_the_table,
    standing_figures,
)
from .table import (
    ENGINE_EVENT_TYPE,
    ENGINE_PAYLOAD,
    FIRST_BESIDE_ID,
    MELEE_DISTANCE,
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
#: (``tarmar_engine.actions``), each list in the order a pairing's line prefers them.
#: A blow: the weapon in hand from where the figure stands; the same after a
#: charge, which is also what the engine calls a blow from the side or the
#: rear; then a strike in close, bare-handed or with a dagger, which is all
#: the engine offers a figure with empty hands or a bow; then that strike
#: after a charge. The row prices whichever the engine offers, under the
#: engine's own name for it.
ATTACK = "ATTACK"
CHARGE_ATTACK = "CHARGE ATTACK"
HTH_ATTACK = "HTH ATTACK"
CHARGE_HTH_ATTACK = "CHARGE ATTACK (HTH)"
MISSILE_ATTACK = "MISSILE ATTACK"
BLOWS: tuple[str, ...] = (ATTACK, CHARGE_ATTACK, HTH_ATTACK, CHARGE_HTH_ATTACK)
ONE_LAST_SHOT = "ONE LAST SHOT"
SHOTS: tuple[str, ...] = (MISSILE_ATTACK, ONE_LAST_SHOT)
#: The strikes made in close, with bare hands or a short weapon whatever is in
#: the hand (:func:`_strikes_with`).
IN_CLOSE: frozenset[str] = frozenset({HTH_ATTACK, CHARGE_HTH_ATTACK})
#: The attacks that are another one by the name the engine gives them where
#: the attacker stands: a blow from the side is its charge, and a shot at a
#: target in melee with the archer its last one (:func:`option_identity`).
SAME_ATTACK: Mapping[str, str] = {
    CHARGE_ATTACK: ATTACK,
    CHARGE_HTH_ATTACK: HTH_ATTACK,
    ONE_LAST_SHOT: MISSILE_ATTACK,
}
#: The engine's names for a figure's own options, aimed at nobody.
DEFEND = "DEFEND"
DODGE = "DODGE"
STAND_UP = "STAND UP"
READY_WEAPON = "READY WEAPON"
CHANGE_WEAPON = "CHANGE WEAPON"
PICK_UP_WEAPON = "PICK UP WEAPON"
DRAW_DAGGER = "DRAW DAGGER"
SHEATHE_WEAPON = "SHEATHE WEAPON"
#: Those that put a weapon in the hand.
REARMING: frozenset[str] = frozenset({READY_WEAPON, CHANGE_WEAPON, PICK_UP_WEAPON})
#: The options the dashboard resolves: the attacks above, shots and throws
#: among them, the two stances, standing up, and the weapon handling a figure
#: needs once a fumble has taken its weapon. Everything else the engine lists
#: is played at the table: moves, charges into hand to hand, grapples, casts.
#: The workbench has a short name for each (:func:`option_words`).
ON_THE_DASHBOARD: frozenset[str] = frozenset(
    {
        ATTACK,
        *SHOTS,
        DEFEND,
        DODGE,
        STAND_UP,
        READY_WEAPON,
        CHANGE_WEAPON,
        PICK_UP_WEAPON,
        DRAW_DAGGER,
        SHEATHE_WEAPON,
    }
)
#: The stances a seat's controls set, by the engine's field names.
STANCES: tuple[str, ...] = (DEFENDING, DODGING, PRONE)
#: A modifier as the form sends it: a sign and a few ASCII digits.
_SIGNED_NUMBER = re.compile(r"[+-]?[0-9]{1,3}")

#: What stands between the parts of a mark a form sends back to say what it
#: was showing (:func:`asked_mark`, :func:`stated_mark`, :func:`ready_mark`).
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


def members_at_the_table(expedition: Expedition) -> list[Any]:
    """The party's members who can be paired: each living row of the roster
    whose character has not been deleted, in the roster's order."""
    return [
        membership.character
        for membership in places_in_the_party(expedition).select_related("character")
    ]


def figures_at_the_table(expedition: Expedition) -> list[ExpeditionFigure]:
    """Every figure standing in an encounter that has not been cleared."""
    return list(standing_figures(expedition).select_related("character", "beast"))


def clear_departed(expedition: Expedition, actor: Any) -> None:
    """Take from the table the seats of whoever has left it: a member no
    longer in the party, and a figure whose encounter was cleared.

    A member may leave on another page (the party's own, or by withdrawing
    their character), and the dashboard hears nothing. So every change to
    the table calls this first, with the expedition's row locked, and they
    leave it (:func:`expeditions.services.leave_table`), the fight of each
    closed with its line in their history and in the log. One with no seat
    may still have a response chosen for them on a workbench, and leaves the
    same way; and one who left and is back in the party leaves the seat they
    had before (:func:`expeditions.services.saved_seats_at_the_table`).
    Drawing the page never calls it, and shows only those still here: a mark
    read there of what this changes must read as if they had left already
    (:func:`expeditions.workbench.page_mark`), or every change sent from
    that page would be refused.

    It locks everybody's record first (:func:`expeditions.services
    .lock_everybody`): the fights closed here and what the change then writes
    may be several characters'.
    """
    lock_everybody(expedition)
    here = seats_at_the_table(expedition)
    kept = {seat.pk for seat in here}
    left = {seat_ref(seat) for seat in expedition.seats.all() if seat.pk not in kept}
    answered = Workbench.objects.filter(expedition=expedition).exclude(response="")
    left |= set(answered.values_list("target", flat=True)) - {
        seat_ref(seat) for seat in here
    }
    leave_table(expedition, actor, left, reason=words().combat_panel.closed_left)


def reverse_of(pairing: Pairing) -> Pairing | None:
    """The pairing of the same two figures the other way round, if the table
    has one. The two share a distance: two figures stand in melee or so
    many hexes apart, never both, so the range is written to both together
    (:func:`even_the_reverse`).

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
        ExpeditionRefusal: Dice are held for it: parting the two would drop
            them without handing back what was set up to hold them, so Start
            over lets them go first (:func:`let_go_of_dice`).
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = expedition.pairings.get(pk=pairing_id)
        if pairing.stated:
            raise ExpeditionRefusal(words().refusals.parted_while_held)
        pairing.delete()


def parse_range(given: object) -> int | None:
    """A pairing's range off the form: nothing for a blow in melee, or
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
    written = str(given).strip()
    if _SIGNED_NUMBER.fullmatch(written) is None:
        raise refusal
    modifier = int(written)
    if not -MAX_SITUATIONAL <= modifier <= MAX_SITUATIONAL:
        raise refusal
    return modifier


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
    if not at_another_distance(reverse, pairing):
        return ""
    return held_on_the_reverse(reverse)


def held_on_the_reverse(reverse: Pairing | None) -> str:
    """Why a pairing's range may not move, in words: the pairing the other
    way round (:func:`reverse_of`) holds dice, thrown against the distance
    the two share; ``""`` when it holds none, or there is none."""
    if reverse is None or not reverse.stated:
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
        # A guard: the workbench refuses the same thing in the same lock
        # before it commits (expeditions.workbench._choices_why_not), so no
        # press reaches this one.
        raise ExpeditionRefusal(why_not)
    if not at_another_distance(reverse, pairing):
        return False
    reverse.range_hexes = pairing.range_hexes
    reverse.save(update_fields=["range_hexes"])
    return True


def asked_mark(owed: Owed) -> str:
    """The roll a pairing's dice ask for as one mark, which the workbench's
    roll sends back with the number accepted
    (:func:`expeditions.workbench.hold_die`): the dice and what they are
    for."""
    return f"{owed.dice}{MARK_JOINER}{owed.purpose}"


def stated_mark(stated: Sequence[int]) -> str:
    """The dice held for a pairing as one mark, which Start over sends back
    to say which dice it is letting go of (:func:`start_over`)."""
    return MARK_JOINER.join(str(total) for total in stated)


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


def held_with_a_stance(seat: Seat) -> list[tuple[Pairing, str, str]]:
    """The pairings whose dice are held against a fighter with a response that
    changed their stance (``SETUP_STANCE``), each with the stance it was given
    over, which it hands back if the dice are let go, and the one it gave.
    None for a seat never saved."""
    if seat.pk is None:
        return []
    held = []
    for pairing in seat.attacked_by.select_related(*PAIRING_FIGHTERS):
        if pairing.stated and SETUP_STANCE in pairing.held_setup:
            under, given = pairing.held_setup[SETUP_STANCE]
            held.append((pairing, stance_in(under), stance_in(given)))
    return held


def stance_of_its_own(seat: Seat, stance: str) -> str:
    """The stance under every one that dice held on the combat workbench gave
    a fighter, as the response they are held for: that is provisional until
    the blow is resolved, and nobody's action before.

    Args:
        seat: The fighter's seat.
        stance: One it holds, or held, as a table state gives it
            (:func:`expeditions.seating.stance_in`).

    Returns:
        ``stance`` itself when no dice held gave it: it is the table's own.
    """
    given_by = held_with_a_stance(seat)
    while layer := next((one for one in given_by if one[2] == stance), None):
        given_by.remove(layer)
        stance = layer[1]
    return stance


def hand_back_setup(
    pairing_id: int,
    target_seat_id: int,
    setup: Mapping[str, Any],
    *,
    answer: Answer | None = None,
) -> HandedBack:
    """Hand back what the combat workbench set up to hold a blow's first
    die (``Pairing.held_setup``), each part only while it still holds what
    the workbench left; called with the expedition's row locked, once the
    dice are let go or the blow they were for is undone.

    The target's stance is put back only while it is as the workbench left
    it: Defend and Dodge are one stance, so either taken since is the table's
    newer word, whichever of the two the workbench changed. The rest of the
    table state is left as it stands. The pairing, while it holds no dice and
    the facts the workbench left on it, is deleted if the workbench made it,
    and is otherwise given back the facts it had; the pairing the other way
    round gets its range back while it holds no dice and still stands at the
    distance the workbench gave it. A seat the workbench saved for the first
    time is deleted only when it holds nothing else: no pairing either way,
    no table state, no fight begun through it and no weapon on the ground.

    Args:
        pairing_id: The pairing the blow was for; it may be gone.
        target_seat_id: The target's seat; it may be gone.
        setup: What the workbench set up.
        answer: The response the dice were held for, when they are let go
            and not resolved: the workbench that chose it keeps it chosen
            (:func:`expeditions.seating.keep_table_state`).
    """
    stance_kept = False
    if SETUP_STANCE in setup:
        before, left = setup[SETUP_STANCE]
        answered = {
            *ACTION_STANCES,
            *(
                field
                for field in {*before, *left}
                if before.get(field) != left.get(field)
            ),
        }
        seat = Seat.objects.filter(pk=target_seat_id).first()
        if seat is not None and all(
            seat.table_state.get(field) == left.get(field) for field in answered
        ):
            kept = dict(seat.table_state)
            for field in answered:
                if field in before:
                    kept[field] = before[field]
                else:
                    kept.pop(field, None)
            keep_table_state(seat, kept, answer=answer)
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
    hand_back_seats(setup.get(SETUP_SEATS, []))
    return HandedBack(
        stance_kept=stance_kept, pairing_kept=pairing is not None and not as_left
    )


def hand_back_seats(seat_ids: Iterable[int]) -> None:
    """Delete the seats the combat workbench saved for the first time to
    take an action, each only while it holds nothing else: no pairing
    either way (so none whose dice are held), no table state, no fight
    begun through it and no weapon on the ground. Their fighters stay at the
    table, as they were before they had a seat. Called with the expedition's
    row locked, by :func:`hand_back_setup`, by the undo of a fighter's own
    action, and by a stance pressed that changed nothing.
    """
    for seat in Seat.objects.filter(pk__in=list(seat_ids)):
        if (
            not seat.table_state
            and seat.started_pools is None
            and not seat.ground_weapons
            and not Pairing.objects.filter(Q(attacker=seat) | Q(target=seat)).exists()
        ):
            seat.delete()


def dice_held(pairing: Pairing) -> list[HeldDie]:
    """The dice a pairing holds, in the order they were taken."""
    return held_dice(pairing.stated, pairing.held_faces, pairing.held_rolled_again)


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
    rolled = tuple(die.total for die in dice_held(pairing) if die.rolled_here)
    attacker, target = seat_name(pairing.attacker), seat_name(pairing.target)
    answer = Answer(seat_ref(pairing.attacker), pairing.held_response)
    # Saving no dice lets go of what they were held for, the setup with them.
    pairing.stated = []
    pairing.save(update_fields=["stated"])
    back = hand_back_setup(pairing.pk, pairing.target_id, setup, answer=answer)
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


def _answer_with(figure: CombatantState, response: str) -> None:
    """Set a figure's stance to its response to a blow: Defend, Dodge, or
    neither for ``"none"``."""
    figure.defending = response == DEFENDING
    figure.dodging = response == DODGING


def kept_with_response(seat: Seat, response: str) -> dict[str, Any]:
    """A seat's table state with a target's response as their stance:
    Defend, Dodge, or neither for ``"none"``.

    Raises:
        NotSeated: The seat's fighter cannot be seated.
    """
    figure = seated(seat, ATTACKER_ID)
    _answer_with(figure, response)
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


def laid_attack(
    pairing: Pairing, letter: str, response: str | None = None
) -> tuple[Table, Any]:
    """A pairing's scratch table and the attack to play on it: the option of
    that letter aimed at the target, or the paired attack for ``""``. The
    attacker and then the target are the table's first two figures.

    Args:
        pairing: The pairing, which may be one never saved.
        letter: The engine's letter for the option.
        response: How the target answers, in place of the stance they hold;
            ``None`` leaves that as it is.

    Raises:
        ExpeditionRefusal: The attacker's menu offers no such attack at the
            target.
    """
    attacker = seated(pairing.attacker, ATTACKER_ID)
    target = seated(pairing.target, TARGET_ID)
    if response is not None:
        _answer_with(target, response)
    laid = lay_pairing(pairing, attacker, target)
    attack = option_meant(pairing, menu_for(laid, attacker), letter)
    if attack is None:
        raise ExpeditionRefusal(
            words().refusals.not_on_the_menu.format(
                attacker=seat_name(pairing.attacker), target=seat_name(pairing.target)
            )
        )
    return laid, attack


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
    laid, attack = laid_attack(pairing, letter)
    attacker, target = laid.state.combatants[:2]
    before = [(figure.fatigue, figure.body) for figure in (attacker, target)]
    told = play(laid.state, attacker, attack, dice, modifier=pairing.modifier)
    return Played(
        told=told,
        losses=tuple(
            (figure.name, fatigue - figure.fatigue, body - figure.body)
            for figure, (fatigue, body) in zip((attacker, target), before, strict=True)
        ),
    )


#: The engine's word for a natural 20's confirming roll.
CONFIRM_PURPOSE = "confirm"
#: The engine's word for a blow a natural 1 spoils, and for the roll that says
#: what comes of it.
FUMBLE = "fumble"
#: What a figure rolls against another: the attack and its confirming roll.
AT_A_TARGET = frozenset({ATTACK_PURPOSE, CONFIRM_PURPOSE})
#: A blow's rolls whose number decides something: whether it lands, whether a
#: natural 20 is severe, and what a natural 1 comes to. The rest add up
#: (damage).
JUDGED_PURPOSES = AT_A_TARGET | {FUMBLE}


def attack_outcomes(
    pairing: Pairing, letter: str, owed: Owed, *, response: str | None = None
) -> dict[int, str]:
    """What the engine calls a roll that is owed and that it judges
    (:data:`JUDGED_PURPOSES`), for each total its dice can show: ``"miss"``,
    ``"hit"`` and the rest of its own words.

    Each total is played on a copy of the pairing's scratch table after the
    dice held, and the outcome read off the engine's line for that roll.
    Any dice after it show their lowest faces (:class:`LowestFaces`), so a
    natural 20 is told as the critical it is before its confirming roll.
    Nothing is written.

    Args:
        pairing: The pairing, which may be one never saved.
        letter: The engine's letter for the option, or ``""`` for the
            paired attack.
        owed: The die owed, as the pairing's reading has it
            (:attr:`Exchange.owed`).
        response: How the target answers, in place of the stance they hold.

    Returns:
        The engine's word for each total, lowest first; empty when the
        engine does not judge the roll owed (damage).

    Raises:
        ExpeditionRefusal: The attacker's menu offers no such attack at the
            target, or a die held is one its roll cannot show.
    """
    held = dice_held(pairing)
    laid, attack = laid_attack(pairing, letter, response)
    outcomes: dict[int, str] = {}
    for total in range(owed.minimum, owed.maximum + 1):
        state = deepcopy(laid.state)
        dice = HeldDice([*held, HeldDie(total)], LowestFaces())
        told = play(state, state.combatants[0], attack, dice, modifier=pairing.modifier)
        # The engine tells its rolls in the order it asks for them.
        rolls = [
            event[ENGINE_PAYLOAD]
            for event in told
            if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL
        ]
        tried = rolls[len(held)]
        if tried[PURPOSE_KEY] not in JUDGED_PURPOSES:
            return {}
        outcomes[total] = tried[OUTCOME_KEY]
    return outcomes


def note_sheet_changed(expedition: Expedition, character_id: int) -> int:
    """Mark the pairings holding dice with a character in them (a member, or a
    person among the monsters) whose sheet was just changed in the
    dashboard's edit panel (#427, #576).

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
        character_id: The character whose sheet changed.

    Returns:
        How many pairings were marked.
    """
    seats = expedition.seats.filter(
        Q(member_id=character_id) | Q(figure__character_id=character_id)
    )
    return (
        expedition.pairings.exclude(stated=[])
        .filter(Q(attacker__in=seats) | Q(target__in=seats))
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
#: before 2026-12-24 hold the first two alone). The line of one that took a
#: fighter's action (:data:`expeditions.seating.ACTION_STANCES`) keeps for its
#: undo, beside them: the character whose seat it is, if it is one's; what the
#: seat kept before the change (``TABLE_STATE_BEFORE``), which no other stance
#: line holds and by which the line is known for one that could be undone; the
#: stance under it then that no dice held had given (:func:`stance_of_its_own`);
#: and the seat's primary key under ``SETUP_SEATS`` when the press made it.
STANCE_SEAT = "seat"
STANCE_TABLE_STATE = "table_state"
STANCE_CHANGED = "stance"
STANCE_OF_ITS_OWN = "stance_of_its_own"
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

    The same button lets a stance go again, but the action a Defend or a
    Dodge took is spent all the same. So the line of one of those, and of no
    other stance, can be undone until the turn is over
    (:mod:`expeditions.undo`).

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
                hand_back_seats([seat.pk])
            return None
        before = seat.table_state
        keep_table_state(seat, kept)
        payload: dict[str, Any] = {
            STANCE_SEAT: seat_ref(seat),
            STANCE_TABLE_STATE: seat.table_state,
            STANCE_CHANGED: stance,
            STANCE_TAKEN: taken,
        }
        takes_the_action = taken and stance in ACTION_STANCES
        if takes_the_action:
            character = character_of(seat)
            payload |= {
                PAYLOAD_CHARACTER: None if character is None else character.pk,
                TABLE_STATE_BEFORE: before,
                STANCE_OF_ITS_OWN: stance_of_its_own(seat, stance_in(before)),
                SETUP_SEATS: [seat.pk] if seat_made else [],
            }
        return record_event(
            expedition,
            KIND_STANCE,
            actor=actor,
            payload=payload,
            final=not takes_the_action,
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
        keep_table_state(seat, kept_after(figure, fresh))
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
    on a table of the fighter's own with whoever it is set in melee
    with beside it (:func:`in_melee_with`), so the engine reads whether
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
    begin_turn(lay_alone(figure, in_melee_with(seat)))
    return kept_after(figure, fresh)


def keep_initiative(
    expedition: Expedition,
    actor: Any,
    rolled: initiative.Rolled,
    *,
    lines: Sequence[str],
    rolls: Sequence[dict[str, Any]],
) -> ExpeditionEvent:
    """Keep initiative rolled for the turn the table is in, and write its
    line: the one way a roll is kept, once it has been shown and accepted
    (:mod:`expeditions.due`). Called with the expedition's row locked.

    A workbench Next turn left open needs no word of it: it reads who moves
    first each time (:func:`expeditions.workbench.draft_of`).

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        rolled: The initiative as the engine ordered it.
        lines: The lines under the line, one a die thrown now.
        rolls: The dice thrown now, as the line keeps them.
    """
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
            initiative.PAYLOAD_ROLLS: list(rolls),
        },
        lines=lines,
        turn=expedition.turn,
        order=joiner.join(rolled.names),
        joined=(
            words().log.initiative_joined.format(names=joiner.join(rolled.joined))
            if rolled.joined
            else ""
        ),
    )


def set_initiative(
    expedition_id: int, actor: Any, seen: object, fighter: object, total: object
) -> ExpeditionEvent | Unchanged:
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
        The line, the engine's order under it; or, where the total is the
        one they have already, that nothing changed.

    Raises:
        ExpeditionRefusal: The page did not say what it showed or the order
            has changed since; the turn has no initiative yet; the fighter
            did not roll for it, or cannot act now; or the total is not a
            whole number in the band.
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
            return Unchanged(
                words().combat_panel.initiative_total_same.format(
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
            name=entry[initiative.NAME],
            turn=expedition.turn,
            total=total,
            before=entry[initiative.TOTAL],
            order=words().combat_panel.initiative_joiner.join(rolled.names),
        )


def close_the_turn_s_lines(expedition: Expedition) -> None:
    """The turn is over, by the next begun or by End combat: Undo passes over
    the lines that mattered only in it (:data:`expeditions.models
    .ONE_TURN_KINDS`) from here, rather than offering one it would refuse or
    one whose undo would change nothing. Its initiative was played on, and
    the action a stance took in it is nobody's to have back."""
    expedition.events.filter(
        kind__in=ONE_TURN_KINDS, undoable=True, undone_at__isnull=True
    ).update(undoable=False)


def next_turn(expedition_id: int, actor: Any, seen: object) -> ExpeditionEvent:
    """Begin the next turn of combat (:func:`_begin_the_next_turn`), once
    everybody who can act has acted (issue #583): Next turn.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn the page that asked was showing. "Next" is the turn
            after that one: a page drawn before the turn moved on would
            otherwise begin yet another, and let go of stances taken in the
            turn it never showed.

    Returns:
        The turn's log line, naming the turn begun.

    Raises:
        ExpeditionRefusal: The page did not say which turn it showed.
        MovedOn: The turn is no longer that one; or somebody can act and has
            not, or owes a roll for the turn's initiative
            (:class:`expeditions.workbench.TurnStanding`).
    """
    # Imported here: the workbench is built on this module and imports it.
    from . import workbench

    with _turn_shown(expedition_id, actor, seen) as expedition:
        standing = workbench.turn_standing(expedition)
        if standing.to_act:
            raise MovedOn(standing.refusal, TURN_PANELS)
        return _begin_the_next_turn(expedition, actor)


def end_turn(
    expedition_id: int, actor: Any, seen: object, without: object
) -> ExpeditionEvent:
    """End the turn though somebody has still to act, and begin the next
    exactly as :func:`next_turn` does (issue #583): End turn, confirmed.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        seen: The turn the page that asked was showing, as for
            :func:`next_turn`.
        without: The confirmation: whom the question named, and as what
            (:attr:`expeditions.workbench.TurnStanding.mark`).

    Returns:
        The turn's log line, naming the turn begun.

    Raises:
        ExpeditionRefusal: The page did not say which turn it showed, or
            whom the question named.
        MovedOn: The turn is no longer that one; or the question would now
            name others, or say something else of them; or nobody keeps the
            turn open.
    """
    from . import workbench

    with _turn_shown(expedition_id, actor, seen) as expedition:
        standing = workbench.turn_standing(expedition)
        refuse_unless_seen(
            without,
            standing.mark if standing.to_act else None,
            words().refusals.end_turn_moved_on,
            TURN_PANELS,
        )
        return _begin_the_next_turn(expedition, actor)


@contextmanager
def _turn_shown(expedition_id: int, actor: Any, seen: object) -> Iterator[Expedition]:
    """The expedition with its row locked, held to being in the turn the page
    showed, with whoever has left the table taken off it."""
    with locked(expedition_id, actor) as expedition:
        refuse_unless_seen(
            seen,
            expedition.turn,
            words().refusals.turn_moved_on.format(turn=expedition.turn),
            TURN_PANELS,
        )
        clear_departed(expedition, actor)
        yield expedition


def _begin_the_next_turn(expedition: Expedition, actor: Any) -> ExpeditionEvent:
    """Begin the next turn, in the lock of :func:`next_turn` or
    :func:`end_turn`.

    The count goes up by one and every figure's turn begins the engine's
    way (:func:`_turn_begun`): Defend and Dodge are let go, a figure that is
    down stays where it lies, a crossbow in hand comes a turn closer to
    loaded, and a figure that starts the turn disengaged has its One Last
    Shot again. The combat workbench's responses are let go with the
    stances, and dice still held are let go, with what the workbench
    changed to hold them (:func:`let_go_of_dice`). So are the dice thrown for
    an action nobody took.

    No initiative is rolled (#561): the rules reroll it every turn, so each
    fighter who can act now owes a roll, which the panel shows to be accepted
    (:mod:`expeditions.due`). The turn before's stays on the record and is no
    roll for this one. Last, the combat workbench of the Game Master who
    pressed lets go of its choices, and until they choose again is on nobody
    while those rolls are owed, then on the first fighter who can act
    (:func:`expeditions.workbench.begin_turn`).

    A turn begun stands: Undo passes over its line, and reaches the lines
    before it.

    Returns:
        The turn's log line, naming the turn begun.
    """
    from . import workbench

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
            keep_table_state(seat, kept)
    expedition.turn += 1
    expedition.save(update_fields=["turn", "updated_at"])
    # A response is a turn's choice, as Defend and Dodge are let go at
    # the turn's start: the workbench's drafts let go of theirs.
    Workbench.objects.filter(expedition=expedition).update(response="")
    expedition.actions_due.all().delete()
    close_the_turn_s_lines(expedition)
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
    workbench.begin_turn(expedition, actor)
    return begun


def fight_to_end(expedition: Expedition, seats: Iterable[Seat]) -> bool:
    """Whether End combat has anything to end: a fight is on
    (:func:`expeditions.initiative.fight_is_on`), or somebody at the table
    has a seat, which holds a stance, a pairing or a wound's fight even
    before any turn is counted.

    The one test of it: :func:`end_combat` does nothing without it, and the
    combat panel has no button without it (:attr:`CombatTable.can_end`), so
    the button is never there for a press that would change nothing (issues
    #544 and #582). It makes no query of its own.

    Args:
        expedition: The expedition.
        seats: The seats of those at the table now, without those who have
            left it (:func:`seats_at_the_table`). One never saved, made to
            draw a fighter who has none, does not count.
    """
    return initiative.fight_is_on(expedition) or any(
        seat.pk is not None for seat in seats
    )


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

    With nothing at the table to end (:func:`fight_to_end`), nothing is
    changed: a press from a page drawn before the fight ended leaves the
    choices on the workbench as they are, and the seat of somebody who has
    left the table waits for the next change to it (:func:`clear_departed`).

    Returns:
        The log line, naming the turn the fight ended in, or ``None`` when
        there was no fight to end.
    """
    with locked(expedition_id, actor) as expedition:
        if not fight_to_end(expedition, seats_at_the_table(expedition)):
            return None
        clear_departed(expedition, actor)
        # Whatever was chosen on the workbench was chosen for this fight.
        Workbench.objects.filter(expedition=expedition).delete()
        expedition.actions_due.all().delete()
        turn = expedition.turn
        closed = leave_table(
            expedition, actor, [seat_ref(seat) for seat in expedition.seats.all()]
        )
        expedition.turn = 0
        expedition.initiative = {}
        expedition.save(update_fields=["turn", "initiative", "updated_at"])
        close_the_turn_s_lines(expedition)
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
        is_dead: Whether they are dead, and so are set against nobody.
        ready: The Game Master's "ready to shoot again", for a fighter in
            the fight whose weapon in hand is being reloaded or whose last
            shot is spent; else ``None``. How many turns the reload has left
            is on its chip.
        carries_no_weapon: Said in place of the weapon in hand: their
            character has no weapon at all (``Character.carries_no_weapon``)
            and the table has given them none since: nothing in hand, none
            carried, none at their feet (issue #524). Never a monster's.
        battles: The live battles on the hex board that hold them, whose own
            turns write their wounds, the oldest first
            (:func:`expeditions.services.live_fights`); empty for none.
    """

    ref: str
    name: str
    figure: CombatantState | None
    state: str = ""
    chips: tuple[str, ...] = ()
    controls: tuple[StanceControl, ...] = ()
    is_dead: bool = False
    ready: ReadyControl | None = None
    carries_no_weapon: bool = False
    battles: tuple[Battle, ...] = ()

    @property
    def battle_refusal(self) -> str:
        """Why a fighter a live battle holds takes no part here, as the
        resolving refuses them
        (:func:`expeditions.resolve.live_fight_refusal`); ``""`` for one
        none holds."""
        if not self.battles:
            return ""
        return words().refusals.in_a_live_fight.format(name=self.name)

    @property
    def only_a_battle_holds(self) -> bool:
        """Whether a live battle is all that keeps them from acting here:
        they are seated, and neither dead nor unconscious."""
        return bool(self.battles) and self.figure is not None and self.figure.active


def card_of(seat: Seat, fights: Mapping[int, tuple[Battle, ...]]) -> FighterCard:
    """A fighter's card, read from a seat that may not be saved.

    Args:
        seat: The fighter's seat.
        fights: The live battles holding those at the table
            (:func:`expeditions.services.live_fights`).
    """
    name = seat_name(seat)
    ref = seat_ref(seat)
    character = character_of(seat)
    try:
        figure = seated(seat, ATTACKER_ID)
    except NotSeated:
        return FighterCard(ref=ref, name=name, figure=None)
    said = words().combat_panel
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
        is_dead=fall.is_dead,
        ready=(
            ReadyControl(label=said.ready_button, seen=ready_mark(figure))
            if figure.active and is_spent(figure)
            else None
        ),
        carries_no_weapon=(
            character is not None
            and character.carries_no_weapon
            and not figure.weapon.item_id
            and not figure.spare_weapons
            and not seat.ground_weapons
        ),
        battles=battles_holding(seat, fights),
    )


@dataclass(frozen=True)
class OptionReading:
    """One option of the engine's menu for a pairing's attacker.

    Attributes:
        letter: The engine's letter for it.
        identity: What it is, wherever the attacker stands
            (:func:`option_identity`).
        name: What the workbench calls it, in a few words; for one played at
            the table, which no page lists, the engine's own sentence.
        details: What is said of it under its name: for an attack, what it
            needs, the Game Master's modifier in it, and what a hit does;
            ``""`` for one played at the table.
        cost: What it costs in words, or ``""``.
        on_dashboard: Whether the dashboard resolves it; otherwise it is
            played at the table.
        aimed: Whether it is aimed at the target; else at nobody.
    """

    letter: str
    identity: str
    name: str
    details: str
    cost: str
    on_dashboard: bool
    aimed: bool = False


@dataclass(frozen=True)
class Exchange:
    """One pairing as the workbench reads it now.

    Attributes:
        pairing: The pairing.
        attacker: The attacker's name.
        target: The target's name.
        attacker_ref: How the page names the attacker.
        target_ref: And the target.
        line: The attack priced in one piece, for the page's live status: its
            name, what the attacker needs and what a hit does; ``""`` when
            there is no attack to price.
        target_number: The Target Number, or ``None`` with no attack.
        bonus: The whole bonus to the d20, or ``None``.
        face: The lowest face of the d20 that hits, or ``None``.
        blow: All that decides what the attack comes to, by the engine: that
            face, the damage it rolls and the armour stops that come off it;
            ``None`` with no attack.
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
        left_off_note: Said when some of those the attacker is set in
            melee with in pairings of their own found no room beside it on
            this pairing's table, naming them; ``""`` otherwise.
        options: The engine's menu for the attacker against this target.
        table_note: Why a priced attack has no Resolve, in words: a charge
            from a range is moved at the table first. Else ``""``.
        owed: The next die of the paired attack to be thrown at the table
            and stated, with the dice already stated taken as thrown;
            ``None`` when the attack cannot be stated from here.
        stated: The totals stated so far for the attack being entered.
        stated_note: Why the dice held can go no further, in words, when
            the table has changed under them (:func:`table_mark`), or they
            no longer fit the figures as they stand; else ``""``.
        table_mark: What dice stated now would be thrown against
            (:func:`table_mark`); ``""`` when nothing is laid out.
        target_offers: The engine's names for the options the target's own
            menu offers on the same table, read only when a response was
            asked about (:func:`read_exchange`); else empty.
        priced_letter: The engine's letter for the attack the line prices,
            or ``""``.
        priced_attack: The engine's name for that attack, or ``""``.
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
    blow: tuple[int, str, int] | None = None
    why_not: str = ""
    arc_note: str = ""
    left_off_note: str = ""
    distance_note: str = ""
    arc_moot: str = ""
    breakdown: str = ""
    position_bonus: int | None = None
    priced_arc: str = ""
    options: tuple[OptionReading, ...] = ()
    table_note: str = ""
    owed: Owed | None = None
    stated: tuple[int, ...] = ()
    stated_note: str = ""
    table_mark: str = ""
    target_offers: frozenset[str] = frozenset()
    priced_letter: str = ""
    priced_attack: str = ""
    complete: bool = False

    @property
    def asked_mark(self) -> str:
        """The roll the workbench's box asks for, as the box sends it back with
        the total typed (:func:`asked_mark`); ``""`` when it asks for none."""
        return asked_mark(self.owed) if self.owed is not None else ""

    @property
    def stated_mark(self) -> str:
        """The dice held as the workbench shows them (:func:`stated_mark`)."""
        return stated_mark(self.stated)


def lowest_winning_face(target_number: int, bonus: int) -> int:
    """The lowest face of the d20 that hits, the two naturals counted as the
    rules count them (``tarmar_rules.hit_probability``): from 2, when only a
    natural 1 misses, to the die's highest, when only a natural hit lands."""
    faces = tarmar_rules.DIE_FACES
    winning = round(tarmar_rules.hit_probability(target_number, bonus) * faces)
    return faces - winning + 1


def _needs_words(target_number: int, bonus: int, needs: str) -> str:
    """What a roll with these numbers needs on the d20.

    Args:
        target_number: The Target Number.
        bonus: The whole bonus to the roll.
        needs: The sentence that says so, unless only the highest face hits,
            which has a sentence of its own.
    """
    face = lowest_winning_face(target_number, bonus)
    if face == tarmar_rules.DIE_FACES:
        needs = words().combat_panel.needs_natural
    return needs.format(face=face)


def response_needs_words(target_number: int, bonus: int) -> str:
    """What the attack chosen needs with a response, as the target's box says
    it."""
    return _needs_words(target_number, bonus, words().combat_panel.response_needs)


def stale_words() -> str:
    """What the workbench says, and a die stated for it is refused in, when the dice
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
    (:func:`read_exchange`, :func:`expeditions.workbench.hold_die`).

    The pairing's own facts (arc, range and modifier, which the runner
    applies) are not in it: the workbench locks its choices while dice are
    held, and the range of the pairing the other way round with them
    (``reverse_facts_locked``).

    Args:
        laid: The pairing's table, before anything is played on it.
        attack: The attack the pairing's line prices there, or ``None``.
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
    dice = HeldDice(dice_held(pairing))
    try:
        play(laid.state, attacker, attack, dice, modifier=pairing.modifier)
    except DieOwed as asked:
        return asked.owed, "", False
    except ExpeditionRefusal as refused:
        return None, words().combat_panel.stated_stale.format(reason=refused), False
    if pairing.held_letter and pairing.stated and not dice.left_over:
        # The workbench holds every die of the blow until it is resolved.
        return None, "", True
    # The dice held would finish the blow as things stand now, and they did
    # not when they were stated (held dice that finished it were complete,
    # waiting on Resolve, and these are not); or the blow ends before every
    # die held is used. Either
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
    """What the log adds to an attack's name to say it came from the side or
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
    """The arcs a pairing may be set to, each with its label for the
    workbench's choice: the arc's word and what the engine adds for it."""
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


def _weapon_striking(option: str, attacker: CombatantState) -> WeaponState | None:
    """The weapon an attack is made with: the one in hand, or for a strike in
    close, which another weapon in hand has no part in, a short one or
    ``None``, bare hands."""
    if option in IN_CLOSE and not weapons.has_short_weapon(attacker):
        return None
    return attacker.weapon


def _strikes_with(option: str, attacker: CombatantState) -> str:
    """What an attack is made with (:func:`_weapon_striking`), by name."""
    weapon = _weapon_striking(option, attacker)
    return words().party_panel.bare_hands if weapon is None else weapon.name


def option_identity(state: BattleState, figure: CombatantState, option: Any) -> str:
    """What an option of a figure's menu is, wherever the figure stands: a
    blow, a shot, an attack hand to hand or an action of the figure's own,
    with the weapon it uses.

    The engine's letter does not say: the blow that is ``j`` from the front
    is ``b`` from the side, and neither says with which weapon. So whatever
    has to know a choice again once the side or the range has
    changed goes by this. No two options the workbench offers at once share
    one.

    Args:
        state: The table the option was offered on.
        figure: The figure it was offered to.
        option: The option, off the engine's menu.
    """
    if option.name in BLOWS or option.name in SHOTS:
        weapon = _weapon_striking(option.name, figure)
    elif option.name in REARMING:
        weapon = mounted_only.taken_up(state, figure, option.letter)
    elif option.name == SHEATHE_WEAPON:
        weapon = figure.weapon
    else:
        weapon = None
    return json.dumps(
        [
            SAME_ATTACK.get(option.name, option.name),
            None if weapon is None else [weapon.item_id, weapon.name],
        ]
    )


def _attack_name(option: str, attacker: CombatantState, position: Position) -> str:
    """What the workbench calls an attack: by what it is made with, and what
    sets it apart from a plain blow or shot from the front.

    A charge from a range is played at the table and never listed, so its
    name does not say it is one. Nor does a name give a side of a target that
    is down: the bonus is for its being down, whichever side it is struck
    from."""
    said = words().combat_panel
    from_an_arc = position.arc != ARC_FRONT and not position.down
    how = [
        *([said.attack_last_shot] if option == ONE_LAST_SHOT else []),
        *([said.attack_hand_to_hand] if option in IN_CLOSE else []),
        *([_from_words()[position.arc]] if from_an_arc else []),
    ]
    weapon = _strikes_with(option, attacker)
    if not how:
        return said.attack_name.format(weapon=weapon)
    return said.attack_name_how.format(
        weapon=weapon, how=said.attack_how_joiner.join(how)
    )


def _attack_details(forecast: Any, modifier: int) -> str:
    """What an attack needs, with the Game Master's modifier, and what a hit
    does, from the engine's forecast of it."""
    said = words().combat_panel
    return said.attack_details.format(
        needs=_needs_words(
            forecast.target_number, forecast.bonus + modifier, said.needs
        ),
        damage=_damage(forecast.damage_expression, forecast.armour_stops),
    )


def option_words(
    state: BattleState, figure: CombatantState, option: Any
) -> tuple[str, str]:
    """A figure's own option as the workbench lists it: its name and its
    details. One the dashboard does not resolve is never listed, and keeps
    the engine's sentence for its name.

    Args:
        state: The table the option was offered on.
        figure: The figure it was offered to.
        option: The option, off the engine's menu.
    """
    said = words().combat_panel
    if option.name == DEFEND:
        name, effects = said.defend_name, _defend_effects(figure)
    elif option.name == DODGE:
        bonus = hexes.DEFEND_DODGE_TN_BONUS
        name, effects = said.dodge_name, [said.dodge_details.format(bonus=bonus)]
    elif option.name == STAND_UP:
        name, effects = said.stand_up_name, []
    elif option.name == DRAW_DAGGER:
        name, effects = said.draw_dagger_name, [said.draw_dagger_details]
    elif option.name == SHEATHE_WEAPON:
        name, effects = said.sheathe_name.format(weapon=figure.weapon.name), []
    elif option.name in REARMING:
        taken = mounted_only.taken_up(state, figure, option.letter)
        assert taken is not None, "a rearming is offered only with a weapon to take"
        takes_in_hand = {
            READY_WEAPON: said.ready_name,
            CHANGE_WEAPON: said.change_name,
            PICK_UP_WEAPON: said.pick_up_name,
        }[option.name]
        name, effects = takes_in_hand.format(weapon=taken.name), []
    else:
        return option.plain, ""
    return name, " ".join([*effects, said.takes_the_action])


def _defend_effects(figure: CombatantState) -> list[str]:
    """What a figure's Defend does: the engine's bonus, Weapon Parry in it,
    and what is left of that hand to hand, where a long weapon parries
    nothing."""
    said = words().combat_panel
    bonus = combat_math.defend_bonus(figure)
    hand_to_hand = combat_math.defend_bonus(figure, close=True)
    effects = [said.defend_details.format(bonus=bonus)]
    if hand_to_hand < bonus:
        effects.append(said.defend_hand_to_hand.format(bonus=hand_to_hand))
    return effects


def _damage(expression: str, stops: int) -> str:
    """What a hit rolls and what armour takes off it, in words."""
    said = words().combat_panel
    if not stops:
        return said.damage.format(dice=expression)
    _least, most = dice_total_range(expression)
    if most <= stops:
        return said.damage_stopped.format(dice=expression, stops=stops)
    return said.damage_less_armour.format(dice=expression, stops=stops)


def in_melee_with(seat: Seat, *, apart_from: Seat | None = None) -> list[Beside]:
    """Everyone a seat's fighter is set in melee with (no range stated)
    in a pairing of its own, seated, each with how it stands to the fighter
    as that pairing says: to stand beside the fighter on a table laid for
    it, so the engine, and not the dashboard, reads whether it is engaged.

    One set against it in two pairings stands once, as the first of them
    says. Whoever has left the table or cannot be seated (a character
    deleted) engages nobody, and a seat never saved is in no pairing, so
    engages nobody either.

    Args:
        seat: The fighter's seat.
        apart_from: A seat already on the table: the target of the pairing
            the table is laid for, which stands where that pairing says.
    """
    if seat.pk is None:
        return []
    pairings = (
        pairings_at_the_table(seat.expedition)
        .filter(Q(attacker=seat) | Q(target=seat), range_hexes__isnull=True)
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
    set in melee with in pairings of its own beside it."""
    return lay_out(
        attacker,
        target,
        arc=pairing.arc,
        distance=pairing.range_hexes or MELEE_DISTANCE,
        at_attacker_s_feet=[
            weapon_held(kept) for kept in pairing.attacker.ground_weapons
        ],
        at_target_s_feet=[weapon_held(kept) for kept in pairing.target.ground_weapons],
        beside_attacker=in_melee_with(pairing.attacker, apart_from=pairing.target),
    )


def lay_own(seat: Seat, figure: CombatantState) -> BattleState:
    """Lay a fighter's seated figure on a table of its own, for an action
    aimed at nobody: whoever it is set in melee with beside it, so the
    engine reads its engagement, and the weapons lying at its feet."""
    return lay_alone(
        figure,
        in_melee_with(seat),
        at_feet=[weapon_held(kept) for kept in seat.ground_weapons],
    )


def own_menu(state: BattleState, figure: CombatantState) -> list[Any]:
    """The engine's options aimed at nobody for a figure on its own table
    (:func:`lay_own`), without the doubles it lists for a figure yielding
    its move. Whether the dashboard resolves one is :func:`may_act`'s."""
    return [
        option
        for option in player_menu(TARMAR_PROFILE, state, figure)
        if option.target_id is None and not option.letter.endswith(YIELD_SUFFIX)
    ]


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
    the engine gives an archer caught in melee. Each in the order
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

    Which option is chosen does not enter into it: the pairing's line, the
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

    The one reading of a letter, for the pairing's line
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
    """What a pairing's line says when its reverse pairing states another distance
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
            paired attack (:func:`paired_attack`).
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

    def read(**found: Any) -> Exchange:
        return Exchange(
            pairing=pairing,
            attacker=attacker_name,
            target=target_name,
            attacker_ref=seat_ref(pairing.attacker),
            target_ref=seat_ref(pairing.target),
            # Whatever else the line can or cannot say, dice held for it are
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
        _answer_with(target, response)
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
    target_number = bonus = face = blow = None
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
        face = lowest_winning_face(target_number, bonus)
        blow = (face, forecast.damage_expression, forecast.armour_stops)
        line = said.attack_said.format(
            name=_attack_name(attack.name, attacker, position),
            details=_attack_details(forecast, pairing.modifier),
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
    # A blow from a range is the engine's charge, whose move is made at the
    # table; a shot from there is resolved here.
    is_charge = attack is not None and not resolved_here(pairing, menu, attack)
    table_note = said.charge_note if line and is_charge else ""

    def words_of(option: Any) -> tuple[str, str]:
        """An option's name and details. Every attack resolved here is priced,
        the one chosen and any other alike, with the Game Master's modifier,
        which the engine's own sentence does not know."""
        if (
            option.target_id == TARGET_ID
            and option.forecast is not None
            and (option is attack or resolved_here(pairing, menu, option))
        ):
            return (
                _attack_name(option.name, attacker, position),
                _attack_details(option.forecast, pairing.modifier),
            )
        return option_words(laid.state, attacker, option)

    named = [(option, *words_of(option)) for option in menu]
    options = tuple(
        OptionReading(
            letter=option.letter,
            identity=option_identity(laid.state, attacker, option),
            name=name,
            details=details,
            cost=option.cost,
            # The paired attack is resolved here whatever the engine calls it
            # (a blow from the rear is its CHARGE ATTACK), unless it is a
            # blow from a range, where the charge is moved at the table. A
            # shot is resolved here from any range.
            on_dashboard=resolved_here(pairing, menu, option),
            aimed=option.target_id == TARGET_ID,
        )
        for option, name, details in named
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
        # as the first die nobody has stated: what the dice ask for next.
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
        blow=blow,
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
        table_note=table_note,
        target_offers=offers,
        priced_letter=getattr(attack, "letter", ""),
        priced_attack=getattr(attack, "name", ""),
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
        can_end: Whether there is a fight for End combat to end
            (:func:`fight_to_end`).
    """

    turn: int
    initiative: initiative.InitiativeReading
    party: tuple[FighterCard, ...]
    others: tuple[FighterCard, ...]
    can_end: bool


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
        for seat in saved_seats_at_the_table(expedition).select_related(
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


def combat_table(
    expedition: Expedition, fights: Mapping[int, tuple[Battle, ...]] | None = None
) -> CombatTable:
    """The combat panel, read from the records.

    Reads only: nothing is locked and nothing is written, so a fighter with
    no seat yet is read through one that is never saved. Who is set against
    whom is the workbench's to list (:func:`expeditions.workbench.reading`).

    Args:
        expedition: The expedition.
        fights: The live battles holding those at the table, when the caller
            has read them already (:func:`expeditions.services.live_fights`).
    """
    fights = live_fights(expedition) if fights is None else fights
    members = members_at_the_table(expedition)
    at_the_table = seats_at_the_table(expedition, members)
    return CombatTable(
        turn=expedition.turn,
        initiative=initiative.reading(expedition, at_the_table, fights),
        party=tuple(card_of(seat, fights) for seat in at_the_table[: len(members)]),
        others=tuple(card_of(seat, fights) for seat in at_the_table[len(members) :]),
        can_end=fight_to_end(expedition, at_the_table),
    )
