"""Undoing what the dashboard did (issue #427).

Every change worth undoing wrote, in its log line, what it changed: the
value before and the value after, or what it made, or what it took. Undo
reads that and puts back exactly it, and nothing else.

**Which line.** The newest line that can be undone and has not been. Pressing
again walks further back. Lines that cannot be undone are passed over (a
fighter gone down has a way back of its own), but four kinds of line seal a
character: a survival save that cannot itself be undone
(one that was failed, or set aside), a death, a revive, and one that closed
their fight, which has written a line in the character's history. A save
that was made is a line Undo takes back in its turn, so it is reached before
anything older; so is a figure or a member removed, an encounter cleared,
combat ended or a fight closed, whose undo opens again the fights it closed, and
they seal nobody then. Reopening an expedition does the same for the line that
ended it.
A line that touched a character sealed since is not undone, and is passed
over too: a blow is not handed back across a death, and one player's fight
closing does not take Undo from the rest of the table. The page says which
line Undo would take back before it is pressed, names the lines it passes over
to get there and why (:func:`_passed_over`), and for a line that stood
figures it asks first, since their going may delete a person's character
(:func:`offer`). A day count's line whose checks met encounters
(:mod:`expeditions.days`) is such a line: undoing the day takes back what it
stood.

**Only what the line changed, and only where it still stands.** A value is
put back only while the record still holds what the line left. Where
something else has changed it since, on a sheet or another page, the undo is
refused and says so: the dashboard does not guess which of two changes
should win. A line refused that way, or because its character has died, is
set aside (:class:`SetAside`), so the next press goes on to the line before
it and Undo is not stopped for good by one line.

Survival saves accepted together are taken back together: undoing one takes
back every other that was made, by the same rules. Any of them changed since,
the newest included, is set aside and named while the rest go; only when none
can go is the undo refused. A save that was failed stays
where it is, alone or in a set: a death is reversed by a Game Master's
revive, never by Undo.

A stance has its own way back, the same button on the fighter's card, but one
thing the button does not give back: a Defend or a Dodge is the fighter's
action for the turn. So the line of one taken by hand is undone, in its own
turn, and no other stance's is (letting one go, going down, standing up):
the stance goes back as it was, and with its line gone the action is theirs
again (:func:`_undo_stance`). One given as the response to a blow is part of
that action, and goes back with it. A line written before a stance could be
undone holds nothing to put back, and is passed over in silence as it always
was.

What a figure's or a member's removal, or an encounter's clearing, took off the
dashboard is put back under the keys it had (:mod:`expeditions.kept`): the
figure, or the member's place in the party, the place at the combat table while
its turn lasts, the fights that closed and the characters that were deleted. So
the lines before it find the figure they name, and are undone in their turn.

A turn begun is taken back once everything done in it has been, and Undo asks
first (:func:`_undo_turn`): the table stands again as the turn before left it,
and the next press takes back the last thing done in that one.

Combat ended is put back the same way, whole: every place at the table and every
attack between them, dice held included, the turn, its initiative and each Game
Master's workbench. So is the fight of one who left on another page, closed by
the next change here: their place is put back though they are gone, for the blows
before it to be undone, and the next change to the table closes it again.

What has been set up at the table since a turn began, combat ended or a fight
closed goes with the undo, which says so. What was done there since does not:
the undo waits for it (:func:`_held_at_the_table`).

A member added is taken out of the party again, and a party chosen is let go:
the expedition has none, as before, and its members leave this table and no
other. What they do in a battle or on another expedition is not touched.

A blow is handed back as the engine's own fights hand one back: the pools it
took are returned, with the last survival save the record held before it
(:func:`expeditions.falls.saves_owed`), to the character's record through
:func:`characters.services.record_fight`, which never lifts anyone above
unhurt, and to a monster's own figure. Nobody is brought back from the dead
by it: only a revive does that (Spencer's ruling on #854).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from battle.models import Battle
from characters import services as character_services
from characters.models import Character
from parties.models import PartyMembership

from . import initiative, workbench
from .combat import (
    PAIRING_FIGHTERS,
    PAYLOAD_INITIATIVE_LEFT,
    PAYLOAD_SEATED,
    PAYLOAD_TURN,
    SETUP_SEATS,
    SETUP_STANCE,
    STANCE_OF_ITS_OWN,
    STANCE_SEAT,
    STANCE_TABLE_STATE,
    clear_departed,
    hand_back_seats,
    hand_back_setup,
    held_with_a_stance,
    left_as_is_said,
    seats_at_the_table,
    stance_of_its_own,
)
from .days import PAYLOAD_STOOD
from .encounters import PAYLOAD_ENCOUNTER, taken_names
from .events import record_event
from .kept import (
    KEPT_FIGURES,
    KEPT_PLACES,
    KEPT_TABLE,
    PLACE_PARTY,
    ROW_FIELDS,
    ROW_MODEL,
    attack_rows,
    characters_kept,
    restore_kept,
)
from .log_entries import heading_of
from .models import (
    EVENT_SEQUENCE,
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_COMBAT_ENDED,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGHT_CLOSED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REFINED,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_PEOPLE_ADDED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_POOLS,
    KIND_READIED,
    KIND_RENAMED,
    KIND_REVIVE,
    KIND_STANCE,
    KIND_SURVIVAL_SAVE,
    KIND_TERRAIN_SET,
    KIND_TURN,
    KIND_UNDONE,
    ONE_TURN_KINDS,
    STARTING_TERRAIN,
    UNDOABLE_KINDS,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
    Workbench,
)
from .new_character import PAYLOAD_NAME
from .panels import UNDO_PANELS
from .payload_keys import KEPT, PARTY, PAYLOAD_UNDONE, PLACE
from .resolve import (
    BODY_LOST,
    FATIGUE_LOST,
    FIGHT_CLOSED,
    GROUND_AFTER,
    GROUND_BEFORE,
    OPENED_FIGHT,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    PAYLOAD_SETUP,
    SEAT,
    SEAT_CHARACTER,
    SEAT_FIGURE,
)
from .seating import (
    ACTION_STANCES,
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    TURN_TABLE_STATES,
    figure_ref,
    is_dead,
    keep_table_state,
    seat_name,
    seat_ref,
    stance_held,
    stance_in,
)
from .services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_FIGURE,
    PAYLOAD_LAST_SAVE_AFTER,
    PAYLOAD_REOPENED,
    PAYLOAD_SAVED,
    PAYLOAD_SAVED_AT_AFTER,
    PAYLOAD_SAVED_AT_BEFORE,
    PAYLOAD_SAVED_TOGETHER,
    TURN_BOUNDARIES,
    ExpeditionRefusal,
    damage_columns,
    last_save_at,
    leave_table,
    live_party,
    lock_everybody,
    locked,
    refuse_unless_seen,
    retire_generated,
    save_on_record,
    saves_kept,
    take_off_roster,
    turn_began,
)
from .wording import words

#: The kinds of line that stood figures on the dashboard. Taking one back
#: takes its figures off the page, and may delete a person's character, so
#: Undo asks first for these and for no other (:func:`offer`).
STOOD_FIGURES: frozenset[str] = frozenset(
    {KIND_ENCOUNTER_ROLLED, KIND_BEASTS_ADDED, KIND_PEOPLE_ADDED}
)
#: The kinds of line that seal the character they are about.
SEALING_KINDS: frozenset[str] = frozenset({KIND_SURVIVAL_SAVE, KIND_DEATH, KIND_REVIVE})


def _touched(event: ExpeditionEvent) -> set[int]:
    """The characters a line that can be undone touched: whose records it
    changed, or whose action it took."""
    if event.kind in (KIND_POOLS, KIND_CHARACTER_CREATED, KIND_MEMBER_ADDED):
        return {event.payload[PAYLOAD_CHARACTER]}
    if event.kind == KIND_FIGURE_POOLS:
        # A person's; a monster's are on no character's record.
        return set(_writes_to(event))
    if event.kind in (KIND_ACTION, KIND_DAMAGE_SET):
        return {
            side[SEAT_CHARACTER]
            for side in event.payload[PAYLOAD_SEATS]
            if side[SEAT_CHARACTER] is not None
        }
    if event.kind == KIND_STANCE:
        # On no record, but the blows struck at them since were struck at this
        # stance: where a seal holds those, it holds.
        return {event.payload.get(PAYLOAD_CHARACTER)} - {None}
    if event.kind in (
        KIND_FIGURE_REMOVED,
        KIND_ENCOUNTER_CLEARED,
        KIND_MEMBER_REMOVED,
        KIND_COMBAT_ENDED,
        KIND_FIGHT_CLOSED,
    ):
        # Whose fights it closed, which its undo opens again.
        return _fights_closed(event)
    # A turn taken back writes on no character's record, and what a seal holds in
    # it is waited for (:func:`_held_at_the_table`).
    # A survival save taken back hands no pool to anyone: it changes only
    # what the record holds of the save itself, so no seal stands in its way.
    # A name put back, or a party let go, is on no character's record.
    return set()


def _fights_closed(event: ExpeditionEvent) -> set[int]:
    """The characters whose fights a line closed, with a line in their
    history, but for those its undo has opened again."""
    return set(event.payload.get(PAYLOAD_CLOSED, [])) - set(
        event.payload.get(PAYLOAD_REOPENED, [])
    )


class PassedOver(Enum):
    """Why Undo passes over a line that still stands, of a kind it takes back."""

    SEALED = auto()
    FAILED_SAVE = auto()
    TURN_OVER = auto()
    SET_ASIDE = auto()

    @property
    def reason(self) -> str:
        """Why, in configured words: a seal's are those Undo is refused in."""
        said = words().log
        return {
            PassedOver.SEALED: words().refusals.undo_sealed,
            PassedOver.FAILED_SAVE: said.undo_passed_failed_save,
            PassedOver.TURN_OVER: said.undo_passed_turn_over,
            PassedOver.SET_ASIDE: said.undo_passed_set_aside,
        }[self]


@dataclass(frozen=True)
class NextUndo:
    """Where Undo's walk back through the log ends.

    Attributes:
        event: The line Undo would undo now, or ``None`` for none.
        passed_over: The lines that still stand, of kinds Undo takes back,
            that it passed over to get there, the newest first, by why.
    """

    event: ExpeditionEvent | None
    passed_over: Mapping[PassedOver, Sequence[ExpeditionEvent]]


def _why_final(event: ExpeditionEvent, *, turn_over_since: bool) -> PassedOver:
    """Why a line that is final (``ExpeditionEvent.is_final``) is so.

    Args:
        event: The line.
        turn_over_since: Whether its turn is over: another has begun after it,
            or combat has ended.
    """
    if event.kind == KIND_SURVIVAL_SAVE and not event.payload.get(PAYLOAD_SAVED, True):
        return PassedOver.FAILED_SAVE
    if event.kind in ONE_TURN_KINDS and turn_over_since:
        return PassedOver.TURN_OVER
    return PassedOver.SET_ASIDE


def next_undo(expedition: Expedition) -> tuple[ExpeditionEvent | None, str]:
    """The line Undo would undo now (:func:`_walk_back`).

    Returns:
        The line and ``""``; or ``None`` and why not, in words, when every
        line left that could be undone touches a character sealed since; or
        ``None`` and ``""`` when there is nothing to undo.
    """
    reached = _walk_back(expedition)
    return reached.event, _why_stopped(reached)


def _why_stopped(reached: NextUndo) -> str:
    """Why Undo has no line to take back, when seals are why; else ``""``."""
    if reached.event is None and PassedOver.SEALED in reached.passed_over:
        return words().refusals.undo_sealed
    return ""


def _walk_back(expedition: Expedition) -> NextUndo:
    """Walk back through the log to the line Undo would undo now.

    Reads only. A line counts as one Undo can take back only when it is
    marked undoable and its kind is one Undo still knows how to take back.
    The mark alone is not enough: a kind since removed from the code keeps
    whatever mark its lines were written with, and lines of it can still be
    written marked undoable after the migration that clears the mark, by the
    release still serving during a deploy (the migration runs before the
    switch) or by one rolled back to (a rollback reverses no migration).
    Undo passes over such a line rather than fail on it.
    """
    sealed: set[int] = set()
    passed_over: dict[PassedOver, list[ExpeditionEvent]] = {}
    turn_over_since = False
    newest_first = expedition.events.order_by(f"-{EVENT_SEQUENCE}")
    for event in newest_first.iterator():
        undoable = (
            event.undone_at is None and event.undoable and event.kind in UNDOABLE_KINDS
        )
        if undoable and turn_over_since and event.kind in ONE_TURN_KINDS:
            # Behind a turn, or an end of combat, from before Undo took those
            # back: the turn it counted in is not coming back.
            sealed |= _fights_closed(event)
            passed_over.setdefault(PassedOver.TURN_OVER, []).append(event)
            continue
        # Asked before its own fights are counted: what seals a line is newer.
        if undoable and not _touched(event) & sealed:
            return NextUndo(event, passed_over)
        # A fight closed wrote a history line that stands whatever becomes
        # of the line that closed it, unless its undo opened the fight again:
        # a save taken back still closed it.
        sealed |= _fights_closed(event)
        if event.undone_at is not None:
            continue
        if undoable:
            passed_over.setdefault(PassedOver.SEALED, []).append(event)
            continue
        if event.is_final:
            why = _why_final(event, turn_over_since=turn_over_since)
            passed_over.setdefault(why, []).append(event)
        if event.kind in TURN_BOUNDARIES:
            turn_over_since = True
        if event.kind in SEALING_KINDS:
            sealed.add(event.payload.get(PAYLOAD_CHARACTER))
    return NextUndo(None, passed_over)


def _stood_with_the_day(
    expedition: Expedition, event: ExpeditionEvent
) -> list[ExpeditionEvent]:
    """The encounter lines a day count's line stood with its checks
    (:mod:`expeditions.days`), still to be taken back with it."""
    return list(
        expedition.events.filter(
            pk__in=event.payload.get(PAYLOAD_STOOD, []), undone_at__isnull=True
        ).order_by(EVENT_SEQUENCE)
    )


def _accepted_together(
    expedition: Expedition, event: ExpeditionEvent
) -> list[ExpeditionEvent]:
    """The other survival saves accepted in the same press as this one
    (:func:`expeditions.due.accept_all_saves`) that Undo can still take back,
    the newest first."""
    together = event.payload.get(PAYLOAD_SAVED_TOGETHER)
    if event.kind != KIND_SURVIVAL_SAVE or not together:
        return []
    return list(
        expedition.events.filter(
            **{f"payload__{PAYLOAD_SAVED_TOGETHER}": together},
            kind=KIND_SURVIVAL_SAVE,
            undoable=True,
            undone_at__isnull=True,
        )
        .exclude(pk=event.pk)
        .order_by(f"-{EVENT_SEQUENCE}")
    )


def _encounters_stood(expedition: Expedition, event: ExpeditionEvent) -> list[int]:
    """The encounters undoing ``event`` would take back: the one a line that
    stood figures stood, or those a day's checks met. Empty for any other
    line."""
    if event.kind in STOOD_FIGURES:
        return [event.payload[PAYLOAD_ENCOUNTER]]
    if event.kind == KIND_DAYS:
        return [
            line.payload[PAYLOAD_ENCOUNTER]
            for line in _stood_with_the_day(expedition, event)
        ]
    return []


@dataclass(frozen=True)
class Offer:
    """What the page says of Undo before it is pressed.

    Attributes:
        event: The line a press names, or ``None``: the newest Undo may try.
        line: What the page says Undo would take back, as the log names it:
            that line, or, where the save it holds would be set aside and
            others accepted with it would go, the newest that would; ``""``
            for none.
        why_not: Why Undo is stopped, in words, when it is; else ``""``.
            With an ``event``, the undo of that line waits: a live battle on
            the hex board holds a character it would write to, or something at
            the table is in its way (:func:`_held_at_the_table`).
        question: What the page asks before it sends the undo, when the
            line stood figures or made a character for the party: it names
            the line and what goes with it. For a turn begun, which turn the
            table goes back into and what comes back.
            ``""`` for every other line, which stays one press.
        last_stands: Said when the newest line of the log is one Undo will
            not take back though its kind is one it does (a survival save
            that was failed, a line set aside): that it stands, and what
            Undo would take back in its place, if anything. Else ``""``.
        with_it: The lines the same press takes back beside it: the other
            survival saves accepted together. Empty for every other line.
        passed_over: One sentence for each reason Undo passes over lines that
            still stand to reach ``event``, naming the newest of them
            (:func:`_passed_over`). Empty when it passes over none.
        into: The turn the table would go back into, for a turn begun; else
            ``None``. The page draws it with the question and sends it back,
            so a page that asked nothing takes back no turn (:func:`undo`).
    """

    event: ExpeditionEvent | None
    why_not: str
    question: str
    last_stands: str = ""
    with_it: tuple[str, ...] = ()
    line: str = ""
    passed_over: tuple[str, ...] = ()
    into: int | None = None


def offer(expedition: Expedition) -> Offer:
    """What Undo would do now, for the page to say (:func:`next_undo`).

    Reads only.
    """
    reached = _walk_back(expedition)
    event = reached.event
    newest = _newest_standing(expedition)
    passed_over = _passed_over(reached, newest)
    if event is None:
        return Offer(
            None,
            _why_stopped(reached),
            "",
            _last_stands(newest, ""),
            passed_over=passed_over,
        )
    together = _accepted_together(expedition, event)
    named = [event]
    if together:
        # A save whose record has changed since is set aside by the press, so
        # it is not promised; with none left that would go, the newest is
        # named, whose refusal the press then says.
        everyone = [event, *together]
        named = [save for save in everyone if _would_go(expedition, save)] or named
    line, *with_it = map(heading_of, named)
    return Offer(
        event,
        _held_by_a_battle(event, together) or _held_at_the_table(expedition, event),
        _question(expedition, event),
        _last_stands(newest, line),
        tuple(with_it),
        line,
        passed_over,
        _turn_gone_back_into(event),
    )


def _turn_gone_back_into(event: ExpeditionEvent) -> int | None:
    """The turn before the one a line began; ``None`` for any other line."""
    return event.payload[PAYLOAD_TURN] - 1 if event.kind == KIND_TURN else None


def _passed_over(reached: NextUndo, newest: ExpeditionEvent | None) -> tuple[str, ...]:
    """What the page says of the lines Undo passes over that still stand:
    which, and why (issue #575).

    A long fight closed can seal dozens of lines at once, so each reason is
    said once, with how many it holds for and the newest of them. The log's
    newest line, which :func:`_last_stands` has named already when it is
    final, is not named again: why it stands is said apart from the rest.
    Seals that leave Undo nothing to take back are not given as a reason here,
    since the page says them as why Undo is stopped (:func:`_why_stopped`).

    Args:
        reached: Where Undo's walk back ended.
        newest: The log's newest line that stands.
    """
    said = words().log
    sentences = []
    for why, lines in reached.passed_over.items():
        stopped_by_it = why is PassedOver.SEALED and reached.event is None
        reason = "" if stopped_by_it else why.reason
        if lines[0].is_final and lines[0] == newest:
            sentences.append(said.undo_last_stands_why.format(reason=reason))
            lines = lines[1:]
        if not lines:
            continue
        line = heading_of(lines[0])
        sentence = (
            said.undo_passes_over.format(line=line, reason=reason)
            if len(lines) == 1
            else said.undo_passes_over_several.format(
                count=len(lines), line=line, reason=reason
            )
        )
        sentences.append(sentence.rstrip())
    return tuple(sentences)


def _held_by_a_battle(
    event: ExpeditionEvent, together: Sequence[ExpeditionEvent] = ()
) -> str:
    """Why the undo of a line waits for a live battle, in the words it would
    be refused with; ``""`` when it does not. The check is the undo's own
    (:func:`_living`). A line it would set aside instead is not waiting: a
    press passes over it, so Undo stays on for that.

    Everybody the line writes to is asked about in one query, not only those
    at the table: a line can be about somebody who has left it since. Their
    records are read, a second query, only while a battle holds one of them.

    Args:
        event: The line.
        together: The lines the same press takes back beside it: a battle
            holding any of theirs stops the whole press.
    """
    lines = (event, *together)
    fights = character_services.live_fights_of(
        [character_id for line in lines for character_id in _writes_to(line)]
    )
    if not fights:
        return ""
    for line in lines:
        try:
            _living(_writes_to(line), fights)
        except SetAside:
            continue
        except ExpeditionRefusal as waits:
            return str(waits)
    return ""


def _seat_of_stance(expedition: Expedition, event: ExpeditionEvent) -> Seat | None:
    """The seat of the fighter a stance's line is about, never saved when they
    have none; ``None`` when they have left the table."""
    return next(
        (
            seat
            for seat in seats_at_the_table(expedition)
            if seat_ref(seat) == event.payload[STANCE_SEAT]
        ),
        None,
    )


def _stances_taken(
    expedition: Expedition, event: ExpeditionEvent
) -> list[tuple[Seat, str]]:
    """Each fighter still at the table whose Defend or Dodge a line was the
    action of, and which: one taken by hand, or by an action resolved."""
    if event.kind == KIND_STANCE:
        seat = _seat_of_stance(expedition, event)
        stance = stance_in(event.payload[STANCE_TABLE_STATE])
        return [] if seat is None else [(seat, stance)]
    if event.kind != KIND_ACTION:
        return []
    sides = event.payload[PAYLOAD_SEATS]
    before = {side[SEAT]: side[TABLE_STATE_BEFORE] for side in sides}
    setup = event.payload.get(PAYLOAD_SETUP) or {}
    if SETUP_STANCE in setup:
        # The target's response, which they had taken as the dice were thrown.
        before[sides[1][SEAT]], _given = setup[SETUP_STANCE]
    taken = {
        side[SEAT]: stance
        for side in sides
        if (stance := stance_in(side[TABLE_STATE_AFTER]))
        and stance != stance_in(before[side[SEAT]])
    }
    if not taken:
        return []
    return [
        (seat, taken[seat.pk])
        for seat in Seat.objects.filter(pk__in=taken, expedition=expedition)
    ]


def _held_at_the_table(expedition: Expedition, event: ExpeditionEvent) -> str:
    """Why an undo waits for something at the combat table, in the words it is
    refused with; ``""`` when it does not. The page says it before the press,
    and once it is out of the way the undo goes.

    A turn begun, combat ended and a fight closed wait for whatever was done
    since where they put things back (:func:`_done_since`), and for dice held
    there. The lines that took a stance wait for dice alone.

    Dice held against a fighter with a response that changed their stance
    keep the stance they had, to hand back if the dice are let go. When it is
    the one this line took, and the fighter does not hold it now, it may be
    this line's: undone meanwhile, it would come back with nobody's action
    spent on it. One the fighter holds is taken from them by the undo, and
    the dice hand nothing back over what is there instead.
    """
    if event.kind in PUT_THE_TABLE_BACK:
        since = _seats_since(expedition, event)
        if done := _done_since(expedition, event, since):
            return done
        for pairing in expedition.pairings.filter(
            Q(attacker__in=since) | Q(target__in=since)
        ).select_related(*PAIRING_FIGHTERS):
            if pairing.stated:
                return words().refusals.undo_table_dice_held.format(
                    attacker=seat_name(pairing.attacker),
                    target=seat_name(pairing.target),
                )
        return ""
    for seat, stance in _stances_taken(expedition, event):
        for pairing, under, _given in held_with_a_stance(seat):
            if stance == under != stance_held(seat):
                return words().refusals.undo_stance_dice_held.format(
                    attacker=seat_name(pairing.attacker),
                    target=seat_name(pairing.target),
                )
    return ""


def _question(expedition: Expedition, event: ExpeditionEvent) -> str:
    """What the page asks before it sends the undo of ``event``, or ``""``
    for a line that stays one press."""
    if event.kind == KIND_CHARACTER_CREATED:
        return _created_question(event)
    if (into := _turn_gone_back_into(event)) is not None:
        return words().log.undo_turn_confirm.format(
            turn=event.payload[PAYLOAD_TURN], into=into
        )
    stood = _encounters_stood(expedition, event)
    if not stood:
        return ""
    standing = expedition.figures.filter(
        encounter_id__in=stood, encounter__cleared_at__isnull=True
    )
    said = words().log
    question = (
        said.undo_stood_confirm_people
        if standing.filter(character__isnull=False).exists()
        else said.undo_stood_confirm
    )
    return question.format(line=heading_of(event), count=standing.count())


def _newest_standing(expedition: Expedition) -> ExpeditionEvent | None:
    """The newest line that has not been undone and is not an undo's own."""
    return (
        expedition.events.filter(undone_at__isnull=True)
        .exclude(kind=KIND_UNDONE)
        .order_by(f"-{EVENT_SEQUENCE}")
        .first()
    )


def _last_stands(newest: ExpeditionEvent | None, offered: str) -> str:
    """What the page says when the log's newest line is one Undo will not
    take back though its kind is one it does (``ExpeditionEvent.is_final``).

    Without it the page names an older line as what Undo would take back,
    and a failed save, the newest thing that happened, reads as if Undo had
    simply not got to it yet.

    Args:
        newest: The log's newest line that stands (:func:`_newest_standing`).
        offered: What Undo would take back in its place (:attr:`Offer.line`).
    """
    if newest is None or not newest.is_final:
        return ""
    said = words().log
    if not offered:
        return said.undo_last_stands.format(last=heading_of(newest))
    return said.undo_last_stands_instead.format(last=heading_of(newest), line=offered)


def _created_question(event: ExpeditionEvent) -> str:
    """What the page asks before Undo takes back a character made for the
    party: it names the line and the character, as the line does, and what
    goes with it. Reads no record: the line holds the name."""
    return words().create_character.undo_confirm.format(
        line=heading_of(event), name=event.payload[PAYLOAD_NAME]
    )


class SetAside(ExpeditionRefusal):
    """An undo refused for good: what its line changed has been changed
    again since by something else, or its character has died.

    Left where it is, such a line would stop Undo for everything older than
    it. So it is set aside: marked as one that cannot be undone, and the
    next press goes on to the line before it. The refusal says so.
    """


def _changed_since() -> SetAside:
    return SetAside(words().refusals.undo_changed_since)


def _names_only_its_figure(event: ExpeditionEvent) -> bool:
    """Whether a line that set a figure's pools is from before such lines
    said whose record holds them: its figure has to be asked."""
    return event.kind == KIND_FIGURE_POOLS and PAYLOAD_CHARACTER not in event.payload


def _writes_to(event: ExpeditionEvent) -> list[int]:
    """The characters whose pools, or last survival save, the undo of a line
    writes to their own records, in the order it asks each whether it may
    (:func:`_living`)."""
    if event.kind in (KIND_POOLS, KIND_FIGURE_POOLS, KIND_SURVIVAL_SAVE):
        character_id = event.payload.get(PAYLOAD_CHARACTER)
        if _names_only_its_figure(event):
            character_id = (
                ExpeditionFigure.objects.filter(pk=event.payload[PAYLOAD_FIGURE])
                .values_list("character_id", flat=True)
                .first()
            )
        # A monster's pools and its save are on no character's record.
        return [] if character_id is None else [character_id]
    if event.kind in (KIND_ACTION, KIND_DAMAGE_SET):
        return [
            side[SEAT_CHARACTER]
            for side in event.payload[PAYLOAD_SEATS]
            if side[SEAT_CHARACTER] is not None
            and (side[FATIGUE_LOST] or side[BODY_LOST])
        ]
    return []


def _living(
    character_ids: Sequence[int], fights: Mapping[int, tuple[Battle, ...]] | None = None
) -> dict[int, Character]:
    """The characters an undo is about to write to, by primary key, each
    asked in turn before any is written to.

    Args:
        character_ids: Who they are (:func:`_writes_to`).
        fights: The live battles that hold any of them, when the caller has
            read them already; read here when not given.

    Raises:
        SetAside: A character is gone, or has died since.
        ExpeditionRefusal: A character is on a live board whose own turns
            write the same wounds.
    """
    refusals = words().refusals
    if fights is None:
        fights = character_services.live_fights_of(character_ids)
    standing = Character.objects.filter(is_deleted=False).in_bulk(character_ids)
    for character_id in character_ids:
        character = standing.get(character_id)
        if character is None:
            raise _changed_since()
        if not character.is_alive:
            raise SetAside(refusals.undo_dead.format(name=character.name))
        if character_id in fights:
            raise ExpeditionRefusal(
                refusals.in_a_live_fight.format(name=character.name)
            )
    return standing


def _save_changed_since(
    record: character_services.HoldsLastSave, event: ExpeditionEvent
) -> bool:
    """Whether a record's last survival save is no longer the one a change to
    its pools left. A line from before lines kept the save says nothing."""
    left = event.payload.get(PAYLOAD_LAST_SAVE_AFTER)
    return left is not None and save_on_record(record) != left


def _undo_pools(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Set a character's pools back to what they were before a Game Master
    set them, and with them the last survival save on their record
    (:func:`expeditions.falls.saves_owed`), while the record still holds what
    that set left."""
    (character,) = _living(_writes_to(event)).values()
    before, after = event.payload[PAYLOAD_BEFORE], event.payload[PAYLOAD_AFTER]
    fatigue, body = character.pools()

    def still_as_left(held: Character) -> None:
        """Asked of the row the change has locked, as the set itself read
        its own "before" there."""
        if damage_columns(held) != after or _save_changed_since(held, event):
            raise _changed_since()

    character_services.set_current_pools(
        character.pk,
        fatigue=fatigue - before["fatigue_damage"],
        body=body - before["body_damage"],
        actor=actor,
        authorize=still_as_left,
        is_game_master=True,
        saves_put_back=saves_kept([event.payload]),
    )


def _refuse_unless_as_left(
    event: ExpeditionEvent, held: character_services.HoldsLastSave
) -> None:
    """Refuse to take back a survival save that is no longer the last on the
    record it was written to.

    Raises:
        SetAside: The record holds another, or none.
    """
    kept = event.payload
    # A line written before lines kept the time says nothing of it.
    if held.last_survival_save_pools != kept[PAYLOAD_AFTER] or (
        last_save_at(held) != kept.get(PAYLOAD_SAVED_AT_AFTER, last_save_at(held))
    ):
        raise _changed_since()


def _saved_figure(
    expedition: Expedition, event: ExpeditionEvent
) -> ExpeditionFigure | None:
    """The monster a survival save was made for, held to being as the save
    left it; ``None`` when it was a character's.

    Raises:
        SetAside: The monster is gone or dead, or its save has changed since.
    """
    if event.payload.get(PAYLOAD_CHARACTER) is not None:
        return None
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    if figure.is_dead:
        raise SetAside(words().refusals.undo_dead.format(name=figure.display_name))
    if PAYLOAD_AFTER in event.payload:
        _refuse_unless_as_left(event, figure)
    return figure


def _would_go(expedition: Expedition, event: ExpeditionEvent) -> bool:
    """Whether a press of Undo would take back a survival save, by the checks
    :func:`_undo_save` makes, or would set it aside. Reads only. A battle that
    holds its character stops the whole press, and is not asked about here
    (:func:`_held_by_a_battle`)."""
    try:
        if _saved_figure(expedition, event) is None:
            (character,) = _living(_writes_to(event), fights={}).values()
            _refuse_unless_as_left(event, character)
    except SetAside:
        return False
    return True


def _undo_save(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Take back a survival save that was made.

    A save that was made leaves one thing on a character's record or a
    monster's: the pools it was rolled against, and when. That is put back as
    it was, while the record still holds what the save left.

    Nobody is brought back from the dead by this: a save that was failed is
    never undoable, and a fighter dead since by any other way is refused.
    """
    kept = event.payload
    at_before = kept.get(PAYLOAD_SAVED_AT_BEFORE)
    saved_before = None if at_before is None else datetime.fromisoformat(at_before)
    figure = _saved_figure(expedition, event)
    if figure is not None:
        if PAYLOAD_AFTER in kept:
            character_services.keep_survival_save(
                figure, kept[PAYLOAD_BEFORE], saved_before
            )
        elif figure.last_survival_save_at == event.created_at:
            # A line from before figures kept their save, whose record the
            # migration made from the line itself.
            character_services.keep_survival_save(figure, "")
        figure.save(update_fields=[])
        return
    (character,) = _living(_writes_to(event)).values()
    character_services.take_back_survival_save(
        character.pk,
        pools_before=kept[PAYLOAD_BEFORE],
        at_before=saved_before,
        note=words().log.save_taken_back,
        actor=actor,
        authorize=lambda held: _refuse_unless_as_left(event, held),
    )


def _undo_days(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> list[str]:
    """Set the count back, taking back with it every encounter its days'
    checks stood, each as Undo takes back an encounter rolled.

    Undoing a count set lower sets it higher again, and it is done even on an
    expedition with no terrain, where "+1 day" is refused (#490), on purpose:
    it puts back a count the log holds, adds no day of its own and rolls
    nothing."""
    if expedition.days_in_wilderness != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    lines = []
    for line in _stood_with_the_day(expedition, event):
        _undo_generated(expedition, actor, line)
        line.undone_at = timezone.now()
        line.save(update_fields=["undone_at"])
        lines.append(words().day_encounters.undone_with.format(line=heading_of(line)))
    expedition.days_in_wilderness = event.payload[PAYLOAD_BEFORE]
    expedition.save(update_fields=["days_in_wilderness", "updated_at"])
    return lines


def _terrain_put_back(before: str) -> str:
    """The terrain an undo puts back for a line that logged ``before``.

    A line written before every expedition had a terrain (#490) may have
    logged none: an undo puts the expedition on the plains it would have
    started on, never back to no terrain, where no day could be added.
    """
    return before or STARTING_TERRAIN


def _undo_terrain(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Put back the terrain the days panel changed (:func:`_terrain_put_back`)."""
    if expedition.terrain != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    expedition.terrain = _terrain_put_back(event.payload[PAYLOAD_BEFORE])
    expedition.save(update_fields=["terrain", "updated_at"])


def _undo_generated(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Take back an encounter the line stood: its figures leave the page as
    figures removed do, each person's generated character retired by the
    same rule, and the encounter goes with them."""
    encounter = expedition.encounters.filter(
        pk=event.payload[PAYLOAD_ENCOUNTER], cleared_at__isnull=True
    ).first()
    if encounter is None:
        raise _changed_since()
    figures = list(encounter.figures.select_related("character"))
    leave_table(expedition, actor, [figure_ref(figure.pk) for figure in figures])
    encounter.delete()
    for figure in figures:
        if figure.character_id is not None:
            retire_generated(figure.character_id)


def _undo_removed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put back a figure removed (:func:`expeditions.kept.restore_kept`).

    Raises:
        SetAside: The encounter it stood in is off the dashboard; or another
            figure standing here has its name now.
    """
    if not expedition.encounters.filter(
        pk=event.payload[PAYLOAD_ENCOUNTER], cleared_at__isnull=True
    ).exists():
        raise _changed_since()
    _refuse_names_taken(
        expedition,
        [row[ROW_FIELDS]["display_name"] for row in event.payload[KEPT][KEPT_FIGURES]],
    )
    return restore_kept(expedition, actor, event)


def _undo_cleared(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put back an encounter cleared, whose figures stayed on the record
    (:func:`expeditions.kept.restore_kept`).

    Raises:
        SetAside: The encounter is gone; or another figure standing here has
            the name of one of its figures now.
    """
    encounter = expedition.encounters.filter(
        pk=event.payload[PAYLOAD_ENCOUNTER], cleared_at__isnull=False
    ).first()
    if encounter is None:
        raise _changed_since()
    _refuse_names_taken(
        expedition, encounter.figures.values_list("display_name", flat=True)
    )
    encounter.cleared_at = None
    encounter.save(update_fields=["cleared_at"])
    return restore_kept(expedition, actor, event)


def _undo_member_removed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put a member removed back in the party, as if never gone
    (:func:`expeditions.kept.restore_kept`): the same place in it, added when and by
    whom it was.

    Raises:
        SetAside: The expedition's party is another now, or gone or disbanded;
            the character is in it again already, added on the party's own
            page; or the character's record is gone.
    """
    (place,) = event.payload[KEPT][KEPT_PLACES]
    character_id = event.payload[PAYLOAD_CHARACTER]
    party = live_party(expedition)
    if (
        party is None
        or party.pk != place[ROW_FIELDS][PLACE_PARTY]
        or party.memberships.filter(character_id=character_id).exists()
        or not Character.objects.filter(pk=character_id).exists()
    ):
        raise _changed_since()
    # Back on the party's page since, seated here and gone again there: that
    # seat leaves first, as at every change to the table.
    clear_departed(expedition, actor)
    return restore_kept(expedition, actor, event)


def _undo_member_added(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Take a member added out of the party again. A fight they have open here
    closes with a line of its own.

    Raises:
        SetAside: They have left that place in the party since.
    """
    membership = _place_in_the_party(expedition, pk=event.payload[PLACE])
    take_off_roster(
        expedition, actor, membership, reason=words().combat_panel.closed_left
    )


def _undo_party_chosen(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Let go of the party chosen: the expedition has none again, and the
    party's members leave its combat table as they do when a party is gone.
    The party itself, and all its members do elsewhere, are left alone.

    Raises:
        SetAside: The expedition's party is another now, or gone.
    """
    if expedition.party_id != event.payload[PARTY]:
        raise _changed_since()
    expedition.party = None
    expedition.save(update_fields=["party", "updated_at"])
    clear_departed(expedition, actor)


def _undo_renamed(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Give the expedition the name it had."""
    if expedition.name != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    expedition.name = event.payload[PAYLOAD_BEFORE]
    expedition.save(update_fields=["name", "updated_at"])


def _undo_figure_renamed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Give a figure the name it had.

    Raises:
        SetAside: The figure is gone, or has another name by now, the one it
            had included; or another standing here has taken that name since.
    """
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    if figure.display_name != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    _refuse_names_taken(expedition, [event.payload[PAYLOAD_BEFORE]])
    _undo_figure_field("display_name")(expedition, actor, event)


def _refuse_names_taken(expedition: Expedition, names: Iterable[str]) -> None:
    """Refuse to put back a name another figure has taken since: no two standing
    on a dashboard have one name.

    Args:
        expedition: The expedition.
        names: The names an undo would put back on the dashboard.

    Raises:
        SetAside: A figure standing here has one of them.
    """
    taken = taken_names(expedition)
    for name in names:
        if name in taken:
            raise SetAside(words().refusals.undo_name_taken.format(name=name))


#: The kinds of line whose undo puts back what the combat table held, over
#: what may have been set up there since.
PUT_THE_TABLE_BACK: frozenset[str] = frozenset(
    {KIND_TURN, KIND_COMBAT_ENDED, KIND_FIGHT_CLOSED}
)
#: The choices on a workbench that are lost when it is put back as it was.
CHOICES = ("actor", "target", "letter", "arc", "range_hexes", "modifier")


def _seats_since(expedition: Expedition, event: ExpeditionEvent) -> QuerySet[Seat]:
    """The seats that stand where an undo puts things back: every one at the
    table, or, for a fight closed, the one its fighter has taken since."""
    if event.kind != KIND_FIGHT_CLOSED:
        return expedition.seats.all()
    whose = event.payload[KEPT][KEPT_TABLE][0][ROW_FIELDS]
    return expedition.seats.filter(member=whose["member"], figure=whose["figure"])


def _done_since(
    expedition: Expedition, event: ExpeditionEvent, seats: QuerySet[Seat]
) -> str:
    """What has been done since a line where its undo puts things back, in the
    words the undo is refused with; ``""`` for nothing.

    That is a line that stands: an action, a stance that took one, or a turn's
    initiative. Each is taken back before the line is reached, unless Undo
    passes over it (a blow struck at somebody who has died since). And it is
    what the new seat of one whose old one comes back holds of the table: a
    stance, a weapon on the ground, a fight open.

    Args:
        expedition: The expedition.
        event: The line.
        seats: The seats that stand there now (:func:`_seats_since`).
    """
    refusals = words().refusals
    standing = expedition.events.filter(
        Q(kind__in=(KIND_ACTION, KIND_INITIATIVE_ROLLED, KIND_INITIATIVE_SET))
        | Q(kind=KIND_STANCE, payload__has_key=TABLE_STATE_BEFORE),
        undone_at__isnull=True,
        sequence__gt=event.sequence,
    ).order_by(f"-{EVENT_SEQUENCE}")
    if event.kind == KIND_FIGHT_CLOSED:
        theirs = set(seats.values_list("pk", flat=True))
        standing = [
            line
            for line in standing.filter(kind=KIND_ACTION)
            if any(side[SEAT] in theirs for side in line.payload[PAYLOAD_SEATS])
        ]
    for line in standing[:1]:
        return refusals.undo_line_in_the_way.format(line=heading_of(line))
    if event.kind == KIND_TURN:
        # The same seats stand in the turn before, with what they hold now.
        return ""
    for seat in seats.select_related("member", "figure"):
        if seat.table_state or seat.ground_weapons or seat.started_pools is not None:
            return refusals.undo_seat_in_the_way.format(name=seat_name(seat))
    return ""


def _clear_what_was_set_up(expedition: Expedition, event: ExpeditionEvent) -> list[str]:
    """Take away what was set up at the table since a line, where its undo is
    about to put back what stood there: the attacks and the workbenches, and
    the seats that nothing has come of, since a fighter has one seat.

    Returns:
        A line for the attacks lost, and one for the choices.

    Raises:
        ExpeditionRefusal: Something is in the way (:func:`_held_at_the_table`).
    """
    if waits := _held_at_the_table(expedition, event):
        raise ExpeditionRefusal(waits)
    said = words().log
    kept = event.payload[KEPT][KEPT_TABLE]
    since = _seats_since(expedition, event)
    attacks = expedition.pairings.filter(Q(attacker__in=since) | Q(target__in=since))
    lines = []
    if any(row not in kept for row in attack_rows(attacks)):
        lines.append(said.undo_attacks_let_go)
    attacks.delete()
    if event.kind != KIND_FIGHT_CLOSED:
        chosen = {
            row[ROW_FIELDS]["game_master"]: [row[ROW_FIELDS][name] for name in CHOICES]
            for row in kept
            if row[ROW_MODEL] == Workbench._meta.label_lower
        }
        benches = expedition.workbenches.all()
        if any(
            (bench.actor or bench.target)
            and [getattr(bench, name) for name in CHOICES]
            != chosen.get(bench.game_master_id)
            for bench in benches
        ):
            lines.append(said.undo_choices_let_go)
        benches.delete()
    if event.kind == KIND_TURN:
        hand_back_seats(
            since.exclude(pk__in=event.payload[PAYLOAD_SEATED]).values_list(
                "pk", flat=True
            )
        )
    else:
        since.delete()
    return lines


def _undo_turn(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> list[str]:
    """Take back a turn begun: the table stands as the turn before left it.

    Each seat is given back what the turn's own steps changed, field by field
    (:func:`_put_back`): the stances let go, a reload a turn further on, a last
    shot come back. The attacks and each Game Master's workbench are as they
    were kept. The turn before's initiative never left the expedition's row;
    who had acted in it is read from its lines
    (:func:`expeditions.services.turn_began`); and a roll due is made anew when
    the turn begins again.

    Raises:
        ExpeditionRefusal: Something is in the way (:func:`_held_at_the_table`).
    """
    lines = _clear_what_was_set_up(expedition, event)
    steps = event.payload[TURN_TABLE_STATES]
    for seat in expedition.seats.filter(pk__in=steps).select_related(
        "member", "figure"
    ):
        step = steps[str(seat.pk)]
        kept, left = _put_back(
            seat.table_state, step[TABLE_STATE_BEFORE], step[TABLE_STATE_AFTER]
        )
        keep_table_state(seat, kept)
        if left:
            lines.append(words().log.undo_left_table.format(name=seat_name(seat)))
    expedition.turn = event.payload[PAYLOAD_TURN] - 1
    expedition.save(update_fields=["turn", "updated_at"])
    return [*lines, *restore_kept(expedition, actor, event)]


def _undo_combat_ended(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put the fight back as End combat found it: the turn and its
    initiative, each Game Master's workbench, everybody's place at the table,
    the attacks between them with the dice held for them, and the fights it
    closed.

    Raises:
        ExpeditionRefusal: Something is in the way (:func:`_held_at_the_table`).
    """
    lines = _clear_what_was_set_up(expedition, event)
    expedition.turn = event.payload[PAYLOAD_TURN]
    expedition.initiative = event.payload[PAYLOAD_INITIATIVE_LEFT]
    expedition.save(update_fields=["turn", "initiative", "updated_at"])
    return [*lines, *restore_kept(expedition, actor, event)]


def _undo_fight_closed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Open again the fight of one who had left the table, closed by the next
    change here, with their place at it and the attacks set up from and against
    them. They are still gone: the page does not show them, and the next change
    to the table closes it again (:func:`expeditions.combat.clear_departed`).

    Raises:
        SetAside: They have died since, or their record is gone.
        ExpeditionRefusal: Something is in the way (:func:`_held_at_the_table`).
    """
    # Only their history is written, which no battle's turns write.
    _living(event.payload[PAYLOAD_CLOSED], fights={})
    lines = _clear_what_was_set_up(expedition, event)
    return [*lines, *restore_kept(expedition, actor, event)]


def _place_in_the_party(expedition: Expedition, **which: int) -> PartyMembership:
    """One place in the expedition's party, by its key or by whose it is.

    Raises:
        SetAside: The party has no such place, or is gone or disbanded.
    """
    party = live_party(expedition)
    membership = (
        None
        if party is None
        else party.memberships.filter(**which).select_related("character").first()
    )
    if membership is None:
        raise _changed_since()
    return membership


def _undo_created(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back a character made for the party: out of the party, as the
    panel's Remove takes a member out (their fight closed, their place at
    the table gone), and the character retired by the rule a generated
    person is (:func:`expeditions.services.retire_generated`).

    Returns:
        A line when the character was kept, since somebody has taken it up;
        else none.

    Raises:
        SetAside: The character is no longer in the expedition's party.
    """
    character_id = event.payload[PAYLOAD_CHARACTER]
    membership = _place_in_the_party(expedition, character_id=character_id)
    name = membership.character.name
    take_off_roster(expedition, actor, membership)
    if retire_generated(character_id) is not None:
        return []
    return [words().create_character.undo_kept.format(name=name)]


def _standing(expedition: Expedition, figure_id: int) -> ExpeditionFigure:
    figure = expedition.figures.filter(
        pk=figure_id, encounter__cleared_at__isnull=True
    ).first()
    if figure is None:
        raise _changed_since()
    return figure


def _undo_figure_pools(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Set a monster's pools back, or a person's on their character's own
    record (:func:`_undo_pools`).

    Raises:
        SetAside: The line does not say whose record it changed, and its
            figure, or that person's character, is gone; or as the undo of
            either refuses.
    """
    if _writes_to(event):
        _undo_pools(expedition, actor, event)
        return
    if _names_only_its_figure(event):
        figure = expedition.figures.filter(pk=event.payload[PAYLOAD_FIGURE]).first()
        if figure is None or not figure.is_monster:
            raise SetAside(words().refusals.undo_nobody_named)
    _put_figure_back(
        expedition,
        event,
        before=event.payload[PAYLOAD_BEFORE],
        after=event.payload[PAYLOAD_AFTER],
    )


def _put_figure_back(
    expedition: Expedition,
    event: ExpeditionEvent,
    *,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> None:
    """Put a figure's fields back as a line found them, while they are still
    as it left them, and the last survival save its record held with them
    (:func:`expeditions.falls.saves_owed`).

    Raises:
        SetAside: The figure is gone; or one of them has changed since, or
            the save on record where the line moved the pools.
    """
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    if {name: getattr(figure, name) for name in after} != after:
        raise _changed_since()
    pools_left = figure.pools if figure.is_monster else ""
    for name, value in before.items():
        setattr(figure, name, value)
    # A line that moved no pools (a DEX refined) has no say in the save.
    if figure.is_monster and figure.pools != pools_left:
        if _save_changed_since(figure, event):
            raise _changed_since()
        character_services.put_back_last_save(
            figure, figure.pools, saves_kept([event.payload])
        )
    figure.save(update_fields=list(before))


def _undo_figure_field(field: str) -> Callable[..., None]:
    """An undo for a line that replaced one whole field of a figure: its
    stat block, or what the canon's tables rolled for a person."""

    def undo(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
        _put_figure_back(
            expedition,
            event,
            before={field: event.payload[PAYLOAD_BEFORE]},
            after={field: event.payload[PAYLOAD_AFTER]},
        )

    return undo


#: A field a table state does not hold, told apart from any value it may.
_ABSENT = object()
#: A field changed since an action by something other than a turn begun.
_CHANGED_ELSEWHERE = object()


def _turns_begun_since(
    expedition: Expedition, event: ExpeditionEvent
) -> QuerySet[ExpeditionEvent]:
    """The lines of the turns begun since a line that have not been taken back."""
    return expedition.events.filter(
        kind=KIND_TURN, sequence__gt=event.sequence, undone_at__isnull=True
    )


def _turns_since(
    expedition: Expedition, event: ExpeditionEvent, seat_id: int
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """What each turn begun since a line changed of one seat's table state,
    oldest first: the state before the turn and after it."""
    turns = _turns_begun_since(expedition, event).order_by(EVENT_SEQUENCE)
    return [
        (step[TABLE_STATE_BEFORE], step[TABLE_STATE_AFTER])
        for turn in turns
        if (step := turn.payload.get(TURN_TABLE_STATES, {}).get(str(seat_id)))
    ]


def _stances_over(expedition: Expedition, event: ExpeditionEvent) -> bool:
    """Whether every stance of a line's turn is over: the next turn has begun,
    or combat ended, and Defend and Dodge went with it. Put back later, one
    would stand in a turn in which nobody spent an action on it."""
    return turn_began(expedition) > event.sequence


def _put_back(
    now: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    turns: Sequence[tuple[dict[str, Any], dict[str, Any]]] = (),
    *,
    stances_over: bool = False,
) -> tuple[dict[str, Any], bool]:
    """A seat's table state with an action's changes put back, field by
    field.

    Only the fields the action changed, and each only while it still holds
    what the action left, or what the turns begun since made of that and
    nothing else: after a shot, a crossbow a turn nearer loaded, a last shot
    come back. Those follow from the action, so they go with it. A stance
    taken or let go since by hand, or a field another action changed, is the
    table's newer word, and is left as it is. (A fighter made ready to shoot
    again is never followed through a turn: its line is set aside once one
    begins, :func:`_undo_readied`.)

    Args:
        now: The seat's table state now.
        before: Before the action.
        after: As the action left it.
        turns: For each turn begun since, oldest first, the seat's state
            before the turn and after it (:func:`_turns_since`).
        stances_over: The turn the line was in is over, and a stance held
            before the action does not come back (:func:`_stances_over`).

    Returns:
        The state to keep, and whether any field was left as it is.
    """
    kept = dict(now)
    left = False
    for name in {*before, *after}:
        if before.get(name, _ABSENT) == after.get(name, _ABSENT):
            continue
        expected = after.get(name, _ABSENT)
        for turn_before, turn_after in turns:
            if turn_before.get(name, _ABSENT) != expected:
                # Changed between the action and this turn by something
                # else: the turn's step no longer follows from the action.
                expected = _CHANGED_ELSEWHERE
                break
            expected = turn_after.get(name, _ABSENT)
        if expected is _CHANGED_ELSEWHERE or kept.get(name, _ABSENT) != expected:
            left = True
        elif name in before and not (stances_over and name in ACTION_STANCES):
            kept[name] = before[name]
        else:
            # Gone with the action, if a turn has not let it go already.
            kept.pop(name, None)
    return kept, left


def _undo_readied(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back the Game Master's "ready to shoot again": the reload and
    the spent last shot it let go of are put back, where they still stand.

    Once a turn has begun after it, it is not: the turn's own step reloaded
    the weapon and gave back last shots by how the fighter stood then, and
    the word left nothing for that step to change, so the turn's line holds
    nothing to follow (:func:`_turns_since`). Putting back what stood before
    the word would leave a reload too long, or a last shot spent that the
    rules gave back.

    Returns:
        A line when something has changed it since and is left as it is.

    Raises:
        SetAside: The fighter's seat is gone, the table cleared since, or a
            turn has begun since.
    """
    seat = (
        Seat.objects.filter(pk=event.payload[SEAT_ID], expedition=expedition)
        .select_related("member", "figure")
        .first()
    )
    if seat is None:
        raise _changed_since()
    if _turns_begun_since(expedition, event).exists():
        raise SetAside(
            words().refusals.undo_readied_turn_passed.format(name=seat_name(seat))
        )
    # No turn has begun since, so there is no turn's step to follow.
    kept, left = _put_back(
        seat.table_state,
        event.payload[TABLE_STATE_BEFORE],
        event.payload[TABLE_STATE_AFTER],
    )
    keep_table_state(seat, kept)
    return [words().log.undo_left_table.format(name=seat_name(seat))] if left else []


def _undo_stance(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back a Defend or a Dodge taken by hand: the stance goes back to
    what it was before, and the action it took is the fighter's again, which
    is read from the lines that stand
    (:func:`expeditions.workbench.turn_standing`).

    The stance before may have been the response of dice held on the workbench
    then, and no action's. It is put back only while those dice are held, to
    be handed back or resolved with them; once they are let go or resolved,
    the stance under it is (``STANCE_OF_ITS_OWN``).

    A stance is put back only while the fighter holds the one the line left.
    One let go by hand since, or another taken by an action that stands, is
    the table's newer word: it is left, and the action goes back all the same.

    No workbench is moved. The press moved none, so where the fighter was the
    actor they are again, with what was chosen for them.

    Returns:
        A line when the stance they hold is neither the one before nor after.

    Raises:
        SetAside: The fighter has left the table, or is dead.
        ExpeditionRefusal: Dice held keep the stance (:func:`_held_at_the_table`).
    """
    seat = _seat_of_stance(expedition, event)
    if seat is None:
        raise _changed_since()
    name = seat_name(seat)
    if is_dead(seat):
        raise SetAside(words().refusals.undo_dead.format(name=name))
    if waits := _held_at_the_table(expedition, event):
        raise ExpeditionRefusal(waits)
    before = stance_in(event.payload[TABLE_STATE_BEFORE])
    own = event.payload[STANCE_OF_ITS_OWN]
    if stance_of_its_own(seat, before) != own:
        before = own
    lines = []
    if stance_held(seat) == stance_in(event.payload[STANCE_TABLE_STATE]):
        kept = {
            field: value
            for field, value in seat.table_state.items()
            if field not in ACTION_STANCES
        }
        keep_table_state(seat, kept | ({before: True} if before else {}))
    elif stance_held(seat) != before:
        lines = [words().log.undo_left_table.format(name=name)]
    hand_back_seats(event.payload[SETUP_SEATS])
    return lines


def _undo_initiative(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Take back an initiative roll, or a total set by hand: the turn's
    initiative goes back to what the line found, which for a roll of a turn
    just begun is none, and the panel then offers the roll again.

    Only the turn's own lines are offered: once it is over they are ones Undo
    passes over (:func:`_walk_back`).

    Raises:
        SetAside: The initiative is no longer what the line left.
    """
    if expedition.initiative != event.payload[initiative.PAYLOAD_AFTER]:
        raise _changed_since()
    expedition.initiative = event.payload[initiative.PAYLOAD_BEFORE]
    expedition.save(update_fields=["initiative", "updated_at"])


def _hand_back_sides(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> tuple[list[str], set[int], list[str]]:
    """Hand back what a line took from each of its two figures, and put
    back what the table knew of each, where it still stands: an action's
    line, or a setting of its damage by hand, whose parts run from what the
    blow had left to what the setting left (so a loss there may be less than
    nothing, and handing it back takes it again).

    The last survival save on record goes back to what it was before the blow,
    even when a character has made one on their sheet since: undoing the blow
    puts a mistake right (:func:`expeditions.falls.saves_owed`). One who died
    of that later save is not brought back, and nothing is undone.

    Returns:
        Each seat's name (``""`` for a seat gone), the seats whose table
        state was left as it is, and a line for each figure handed anything
        back, giving its pools as they now stand (the record never lifts
        anyone above unhurt, so they need not be what they were before the
        blow), and one for each seat left as it is.
    """
    said = words().log
    sides = event.payload[PAYLOAD_SEATS]
    names: list[str] = []
    left_as_is: set[int] = set()
    # Everybody an undo would write to is asked first, so a refusal for one
    # leaves the other untouched.
    characters = _living(_writes_to(event))
    lines = []
    for side in sides:
        fatigue, body = side[FATIGUE_LOST], side[BODY_LOST]
        character = characters.get(side[SEAT_CHARACTER])
        monster = (
            expedition.figures.filter(pk=side[SEAT_FIGURE]).first()
            if side[SEAT_CHARACTER] is None and (fatigue or body)
            else None
        )
        if character is not None:
            result = character_services.record_fight(
                character_services.FightReport(
                    character_id=character.pk,
                    fight=expedition.name,
                    turn=expedition.turn,
                    fatigue_lost=-fatigue,
                    body_lost=-body,
                    author=actor.username,
                    saves_put_back=saves_kept([side]),
                )
            )
            now = result.character if result is not None else character
            lines.append(
                said.undo_pools_now.format(
                    name=now.name, fatigue=now.current_fatigue, body=now.current_body
                )
            )
        if monster is not None:
            if monster.is_dead:
                # Nothing is handed back to the dead, a monster or anyone.
                raise SetAside(
                    words().refusals.undo_dead.format(name=monster.display_name)
                )
            monster.fatigue_damage = max(0, monster.fatigue_damage - fatigue)
            monster.body_damage = max(0, monster.body_damage - body)
            character_services.put_back_last_save(
                monster, monster.pools, saves_kept([side])
            )
            monster.save(update_fields=["fatigue_damage", "body_damage"])
            lines.append(
                said.undo_pools_now.format(
                    name=monster.display_name,
                    fatigue=monster.current_fatigue,
                    body=monster.current_body,
                )
            )
        seat = (
            Seat.objects.filter(pk=side[SEAT], expedition=expedition)
            .select_related("member", "figure")
            .first()
        )
        if seat is None:
            names.append("")
            continue
        names.append(seat_name(seat))
        kept, left = _put_back(
            seat.table_state,
            side[TABLE_STATE_BEFORE],
            side[TABLE_STATE_AFTER],
            _turns_since(expedition, event, seat.pk),
            stances_over=_stances_over(expedition, event),
        )
        if seat.ground_weapons == side[GROUND_AFTER]:
            seat.ground_weapons = side[GROUND_BEFORE]
        elif side[GROUND_BEFORE] != side[GROUND_AFTER]:
            left = True
        if side[OPENED_FIGHT]:
            # The fight this line opened never was.
            seat.started_pools = None
        if side.get(FIGHT_CLOSED):
            # The fight a setting closed, open again as the blow left it.
            seat.started_pools = side[FIGHT_CLOSED]
        keep_table_state(seat, kept, "ground_weapons", "started_pools")
        if left:
            left_as_is.add(seat.pk)
            lines.append(said.undo_left_table.format(name=seat_name(seat)))
    return names, left_as_is, lines


def _undo_action(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Hand back what an action took from each of its figures (two, or the
    one of a fighter's own action), and put back what the table knew of
    each, where it still stands (:func:`_hand_back_sides`).

    Then what the combat workbench set up to hold the action's first die,
    which the line carries (:func:`expeditions.combat.hand_back_setup`): the
    target's stance, unless a turn begun or combat ended since has let every
    stance go (:func:`_stances_over`), the pairing's facts, and the pairing
    itself when the workbench made it, each only while it still holds what the
    workbench left. A fighter's own action (no pairing) set up only the seat it
    saved, handed back only while it holds nothing else
    (:func:`expeditions.combat.hand_back_seats`).

    Last, the Game Master's workbench goes back to the action's actor and
    target, to take it again (:func:`expeditions.workbench.return_to`).

    Returns:
        The lines of :func:`_hand_back_sides`, and one for a pairing the
        workbench set up that is left as it is.

    Raises:
        ExpeditionRefusal: Dice held keep a stance it took
            (:func:`_held_at_the_table`).
    """
    if waits := _held_at_the_table(expedition, event):
        raise ExpeditionRefusal(waits)
    sides = event.payload[PAYLOAD_SEATS]
    names, left_as_is, lines = _hand_back_sides(expedition, actor, event)
    setup = event.payload.get(PAYLOAD_SETUP)
    if setup and event.payload[PAYLOAD_PAIRING] is None:
        hand_back_seats(setup.get(SETUP_SEATS, []))
    elif setup:
        target = sides[1]
        if _stances_over(expedition, event):
            setup = {part: was for part, was in setup.items() if part != SETUP_STANCE}
        back = hand_back_setup(event.payload[PAYLOAD_PAIRING], target[SEAT], setup)
        lines.extend(
            left_as_is_said(
                names[0],
                names[1],
                # Said once, if the blow's own seat was said to be left.
                stance_kept=back.stance_kept and target[SEAT] not in left_as_is,
                pairing_kept=back.pairing_kept,
            )
        )
    workbench.return_to(expedition, actor, event)
    return lines


def _undo_damage_set(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back the damage of a blow set by hand: each figure is left as
    the blow, or the setting before this one, left it, where its seat still
    holds what this setting left (:func:`_hand_back_sides`)."""
    _names, _left, lines = _hand_back_sides(expedition, actor, event)
    return lines


def _nothing_to_say(
    undo_it: Callable[[Expedition, Any, ExpeditionEvent], None],
) -> Callable[[Expedition, Any, ExpeditionEvent], list[str]]:
    """An undo that puts back exactly what its line names, and so has no
    line of its own to add."""

    def undo_and_say_nothing(
        expedition: Expedition, actor: Any, event: ExpeditionEvent
    ) -> list[str]:
        undo_it(expedition, actor, event)
        return []

    return undo_and_say_nothing


#: How each kind of line that can be undone is undone. Every kind in
#: ``expeditions.models.UNDOABLE_KINDS`` has one.
_UNDO: dict[str, Callable[[Expedition, Any, ExpeditionEvent], list[str]]] = {
    KIND_POOLS: _nothing_to_say(_undo_pools),
    KIND_DAYS: _undo_days,
    KIND_TERRAIN_SET: _nothing_to_say(_undo_terrain),
    # A roll leaves the expedition's terrain as it was (#490), so its undo,
    # like any other line's that stood figures, takes back only what it
    # stood. A line written while a roll still moved the terrain puts none
    # back either: only the days panel sets it.
    **dict.fromkeys(STOOD_FIGURES, _nothing_to_say(_undo_generated)),
    KIND_FIGURE_POOLS: _nothing_to_say(_undo_figure_pools),
    KIND_FIGURE_VARIED: _nothing_to_say(_undo_figure_field("stats")),
    KIND_FIGURE_REFINED: _nothing_to_say(_undo_figure_field("stats")),
    KIND_PERSON_TABLES_ROLLED: _nothing_to_say(_undo_figure_field("person_tables")),
    KIND_ACTION: _undo_action,
    KIND_DAMAGE_SET: _undo_damage_set,
    KIND_STANCE: _undo_stance,
    KIND_SURVIVAL_SAVE: _nothing_to_say(_undo_save),
    KIND_CHARACTER_CREATED: _undo_created,
    KIND_FIGURE_REMOVED: _undo_removed,
    KIND_ENCOUNTER_CLEARED: _undo_cleared,
    KIND_TURN: _undo_turn,
    KIND_COMBAT_ENDED: _undo_combat_ended,
    KIND_FIGHT_CLOSED: _undo_fight_closed,
    KIND_MEMBER_ADDED: _nothing_to_say(_undo_member_added),
    KIND_MEMBER_REMOVED: _undo_member_removed,
    KIND_PARTY_CHOSEN: _nothing_to_say(_undo_party_chosen),
    KIND_RENAMED: _nothing_to_say(_undo_renamed),
    KIND_FIGURE_RENAMED: _nothing_to_say(_undo_figure_renamed),
    KIND_READIED: _undo_readied,
    KIND_INITIATIVE_ROLLED: _nothing_to_say(_undo_initiative),
    KIND_INITIATIVE_SET: _nothing_to_say(_undo_initiative),
}


def _undo_line(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> list[str]:
    """Undo one line by the way of its kind, and mark it undone.

    Returns:
        What the undo has to say beside the line it names.
    """
    lines = _UNDO[event.kind](expedition, actor, event)
    event.undone_at = timezone.now()
    event.save(update_fields=["undone_at"])
    return lines


def _undo_saves(
    expedition: Expedition, actor: Any, saves: Sequence[ExpeditionEvent]
) -> tuple[ExpeditionEvent, list[str]]:
    """Take back the survival saves made in one press, each by itself: one
    that something has changed since is set aside, and the rest go.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        saves: Every save of the set that Undo can still take back
            (:func:`_accepted_together`), the newest first.

    Returns:
        The newest that was taken back, and a line for each of the others:
        taken back too, or left as it is and why.

    Raises:
        SetAside: None could be taken back; the reason is the newest one's.
        ExpeditionRefusal: A battle holds one of their characters. None is
            then taken back.
    """
    said = words().log
    taken: list[ExpeditionEvent] = []
    refused: list[SetAside] = []
    lines = []
    for save in saves:
        heading = heading_of(save)
        try:
            with transaction.atomic():
                _undo_line(expedition, actor, save)
        except SetAside as reason:
            save.undoable = False
            save.save(update_fields=["undoable"])
            refused.append(reason)
            lines.append(said.save_not_undone_with.format(line=heading, reason=reason))
        else:
            if taken:
                lines.append(said.saves_undone_with.format(line=heading))
            taken.append(save)
    if not taken:
        raise refused[0]
    return taken[0], lines


def undo(
    expedition_id: int, actor: Any, sequence: object, into: object = None
) -> ExpeditionEvent:
    """Undo the newest line that can be undone.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        sequence: The number of the line the page that asked said Undo
            would take back. The page names one line, and for one that
            stood figures it asks first: a page drawn before the log moved
            on must not take back some other line it never named.
        into: For a turn begun, the turn the page's question said the table
            would go back into (:attr:`Offer.into`). A page that asked nothing
            sends none, and is refused with the question drawn.

    Returns:
        The undo's own line, naming the line it undid: for saves accepted
        together, the newest that was taken back, with the others under it.

    Raises:
        ExpeditionRefusal: There is nothing to undo; every line left touches
            a character sealed since (a save, a death, a revive, a fight
            closed); the line Undo would take back is no longer the one the
            page named; or a character it would write to is on a live board.
        SetAside: A character it would write to has died or is gone, or
            what the line left has been changed since by something else; for
            saves accepted together, every one of them is refused so.
            Nothing is undone, and the line is set aside so that the next
            press goes on to the one before it.
    """
    trying: list[int] = []
    try:
        with locked(expedition_id, actor) as expedition:
            event, why_not = next_undo(expedition)
            if event is None:
                raise ExpeditionRefusal(why_not or words().refusals.undo_nothing)
            refuse_unless_seen(
                sequence,
                event.sequence,
                words().refusals.undo_moved_on.format(line=heading_of(event)),
                UNDO_PANELS,
            )
            back_into = _turn_gone_back_into(event)
            if back_into is not None:
                # A page that sent nothing is drawn again too, with the question.
                refuse_unless_seen(
                    "" if into is None else into,
                    back_into,
                    words().refusals.undo_turn_not_asked.format(turn=back_into),
                    UNDO_PANELS,
                )
            together = _accepted_together(expedition, event)
            lock_everybody(
                expedition,
                [
                    pk
                    for line in (event, *together)
                    for pk in (*_writes_to(line), *characters_kept(line))
                ],
            )
            trying = [line.pk for line in (event, *together)]
            if together:
                event, lines = _undo_saves(expedition, actor, [event, *together])
            else:
                lines = _undo_line(expedition, actor, event)
            return record_event(
                expedition,
                KIND_UNDONE,
                actor=actor,
                payload={PAYLOAD_UNDONE: event.sequence},
                lines=lines,
                line=heading_of(event),
            )
    except SetAside:
        # The refusal has rolled back whatever the undo began; this one
        # mark is written after it, on the line alone, or on every save of a
        # set of which none could go.
        ExpeditionEvent.objects.filter(
            pk__in=trying, expedition_id=expedition_id
        ).update(undoable=False)
        raise
