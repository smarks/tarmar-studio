"""Undoing what the dashboard did (issue #427).

Undo goes back one entry of the log at a time. It stops at a death, and asks at
the start of a turn (the Game Master's rule of #592).

**Which entry.** The last one: the newest line that has not been undone.
Pressing again takes the one before it. No line is ever passed over in silence.
Only the lines that report something and change nothing for Undo to put back are
no entries (:data:`expeditions.models.REPORTS`): dice let go, a revive, an
undo's own line.

**Where it stops.** Where the last entry cannot be taken back, Undo stops at it
and says why, and what to do next, and nothing older is offered
(:func:`_refuse_unless_it_can_go`). Nothing is marked: the reason is read afresh
each time, and once it is gone Undo goes on. The page says it before a press,
and a press is refused in the same words. The reasons are:

* somebody it is about is dead. Undo brings nobody back; a Game Master's revive
  does (Spencer's ruling on #854), and takes the line of the death back with it
  (:mod:`expeditions.deaths`);
* what the line left has been changed since, on a sheet or another page. The
  dashboard does not guess which of two changes should win;
* the line does not hold what to put back: it was written before Undo took back
  lines like it, as a stance's line was while a fighter's card had a button for
  each (:func:`_holds_what_to_put_back`);
* something is in its way for now: a live battle on the hex board holds a
  character it would write to, or a seat taken since holds something where one
  would be put back (:func:`_held_at_the_table`).

**Only what the line changed.** Every change worth undoing wrote, in its log
line, what it changed: the value before and the value after, or what it made, or
what it took. Undo reads that and puts back exactly it, and nothing else. For a
line that stood figures it asks first, since their going may delete a person's
character (:func:`offer`). A day count's line whose checks met encounters
(:mod:`expeditions.days`) is such a line: undoing the day takes back what it
stood.

A survival save is taken back by itself, those accepted together one after
another, and is then owed again; the fight it closed is open again. One that was
failed is a death: Undo stops at it until the fighter is revived, and then takes
back the save.

A stance taken as a fighter's action is undone with the action, and one taken in
response to a blow with the blow. What takes no action
(:mod:`expeditions.free_options`: a stance let go, a fighter gone down, one made
ready to shoot again) has a line of its own with the whole state of the
fighter's seat before and after, and one way back (:func:`_undo_free_option`).

Until those were chosen on the workbench, a fighter's card had a button for each
stance, and its lines are still read. One that took a Defend or a Dodge took the
fighter's action with it, and is undone as it was (:func:`_undo_stance`). Any
other holds nothing to put back, and Undo stops at it.

What a figure's or a member's removal, or an encounter's clearing, took off the
dashboard is put back under the keys it had (:mod:`expeditions.kept`): the
figure, or the member's place in the party, the place at the combat table while
its turn lasts, the fights that closed and the characters that were deleted. So
the lines before it find the figure they name, and are undone in their turn.

A turn begun is taken back once everything done in it has been, and Undo asks
first (:func:`_undo_turn`): the table stands again as the turn before left it,
and the next press takes back the last thing done in that one.

Combat ended is put back the same way, whole: every place at the table and every
attack between them, the turn, its initiative and each Game
Master's workbench. So is the place of one who left on another page, let go by
the next change here with any fight they had open: it is put back though they are
gone, for what they did before it to be undone, and the next change to the table
lets it go again.

What has been set up at the table since a turn began, combat ended or a place
was let go goes with the undo, which says so.

Dice thrown for an action nobody has taken yet
(:class:`expeditions.models.ActionDue`) are no entry of the log. The undo of a
turn begun, of combat ended or of a removal brings back those that were waiting at
that moment, and takes away those thrown since; the same change made again gives
those back. The undo of an action accepted, or of initiative accepted, brings
back no dice: chosen or rolled for again, it is thrown for anew (#594), and the
undo's own line says so.

A member added is taken out of the party again, and a party chosen is let go:
the expedition has none, as before, and its members leave this table and no
other. What they do in a battle or on another expedition is not touched.

A blow is handed back as the engine's own fights hand one back: the pools it
took are returned, with the last survival save the record held before it
(:func:`expeditions.falls.saves_owed`), to the character's record through
:func:`characters.services.record_fight`, which never lifts anyone above
unhurt, and to a monster's own figure.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db.models import Q, QuerySet
from django.utils import timezone

from battle.models import Battle
from characters import services as character_services
from characters.models import Character
from parties.models import Party, PartyMembership

from . import initiative, workbench
from .combat import (
    PAYLOAD_INITIATIVE_LEFT,
    PAYLOAD_SEATED,
    PAYLOAD_TURN,
    SETUP_SEATS,
    STANCE_OF_ITS_OWN,
    STANCE_SEAT,
    STANCE_TABLE_STATE,
    clear_departed,
    hand_back_seats,
    hand_back_setup,
    left_as_is_said,
    seats_at_the_table,
)
from .days import PAYLOAD_STOOD
from .deaths import holds_fights_closed, open_fights_again
from .encounters import PAYLOAD_ENCOUNTER, taken_names
from .events import record_event
from .kept import (
    KEPT_DICE,
    KEPT_FIGURES,
    KEPT_PLACES,
    KEPT_TABLE,
    PLACE_PARTY,
    ROW_FIELDS,
    ROW_MODEL,
    attack_rows,
    characters_kept,
    dice_rows,
    restore_kept,
)
from .log_entries import heading_of
from .models import (
    EVENT_SEQUENCE,
    HELD_FOR_UNDO,
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_COMBAT_ENDED,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REFINED,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_LEFT_TABLE,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_PEOPLE_ADDED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_POOLS,
    KIND_READIED,
    KIND_RENAMED,
    KIND_STANCE,
    KIND_SURVIVAL_SAVE,
    KIND_TERRAIN_SET,
    KIND_TURN,
    KIND_UNDONE,
    STARTING_TERRAIN,
    UNDOABLE_KINDS,
    Encounter,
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
    ROLLS,
    SEAT,
    SEAT_CHARACTER,
    SEAT_FIGURE,
)
from .seating import (
    ACTION_STANCES,
    MEMBER_REF,
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    TURN_TABLE_STATES,
    character_of,
    figure_ref,
    is_dead,
    keep_table_state,
    member_ref,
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
    PAYLOAD_SAVED_AT_AFTER,
    PAYLOAD_SAVED_AT_BEFORE,
    ExpeditionRefusal,
    damage_columns,
    last_save_at,
    leave_table,
    live_party,
    lock_everybody,
    locked,
    places_in_the_party,
    refuse_unless_seen,
    retire_generated,
    save_on_record,
    saves_kept,
    standing_figures,
    take_off_roster,
)
from .wording import of_turn, words


@dataclass(frozen=True)
class _Way:
    """How one kind of line is taken back.

    Attributes:
        refuse: Raises the refusal of a line that cannot be taken back as things
            stand, and reads only. Asked by the page before a press, and by the
            press before it writes, so the undo itself does not ask again but
            of a character's row it has locked, which a sheet may write to
            without the expedition's lock.
        put_back: Puts back what the line changed, and gives what the undo has
            to say beside the line it names.
    """

    refuse: Callable[[Expedition, ExpeditionEvent], None]
    put_back: Callable[[Expedition, Any, ExpeditionEvent], list[str]]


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


#: The kinds of line that stood figures on the dashboard. Taking one back
#: takes its figures off the page, and may delete a person's character, so
#: Undo asks first for these, as it does for a character made for the party and
#: a turn begun (:func:`offer`).
STOOD_FIGURES: frozenset[str] = frozenset(
    {KIND_ENCOUNTER_ROLLED, KIND_BEASTS_ADDED, KIND_PEOPLE_ADDED}
)


def next_undo(expedition: Expedition) -> tuple[ExpeditionEvent | None, str]:
    """The log's last entry, which is the line Undo would undo now, and why it
    cannot in the words it is refused with; ``""`` when it can. ``None`` and
    ``""`` when there is nothing to undo, and in an expedition that has ended,
    which takes no change until it is reopened. Reads only."""
    event = _last_entry(expedition) if expedition.is_under_way else None
    if event is None:
        return None, ""
    try:
        _refuse_unless_it_can_go(expedition, event)
    except ExpeditionRefusal as stopped:
        return event, str(stopped)
    return event, ""


def _last_entry(expedition: Expedition) -> ExpeditionEvent | None:
    """The newest line of the log that has not been undone and is an entry of
    Undo's; ``None`` for none.

    That is a line of a kind Undo takes back, and any other that closed a fight
    without keeping it: an expedition ended before its line kept the fights,
    and reopened since. A line of a kind no longer in the code is no entry, for
    all that the release before may still write one during a deploy.
    """
    standing = expedition.events.filter(
        Q(kind__in=UNDOABLE_KINDS) | Q(kind=KIND_ENDED), undone_at__isnull=True
    ).order_by(f"-{EVENT_SEQUENCE}")
    for event in standing.iterator():
        if event.kind in UNDOABLE_KINDS or not holds_fights_closed(event):
            return event
    return None


def _holds_what_to_put_back(event: ExpeditionEvent) -> bool:
    """Whether a line holds what its undo needs: the key of its kind
    (:data:`expeditions.models.HELD_FOR_UNDO`), and the fights it closed."""
    held = HELD_FOR_UNDO.get(event.kind)
    if event.kind == KIND_SURVIVAL_SAVE and not _is_a_monster_s(event):
        # The first lines of a character's save held only whose it was. A
        # monster's of that time is whole: its figure kept no save.
        held = PAYLOAD_AFTER
    return (held is None or held in event.payload) and holds_fights_closed(event)


def _is_a_monster_s(event: ExpeditionEvent) -> bool:
    """Whether a survival save's or a death's line is about a monster, which has
    no character's record."""
    return (
        PAYLOAD_FIGURE in event.payload and event.payload.get(PAYLOAD_CHARACTER) is None
    )


def _refuse_unless_it_can_go(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse the undo of a line that cannot be taken back as things stand.
    Reads only: the page asks it before a press, and the press itself again.

    Raises:
        ExpeditionRefusal: Why Undo stops there, and what to do next.
    """
    if not _holds_what_to_put_back(event):
        raise ExpeditionRefusal(words().refusals.undo_not_held)
    _UNDO[event.kind].refuse(expedition, event)
    if waits := _held_at_the_table(expedition, event):
        raise ExpeditionRefusal(waits)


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
        event: The log's last entry, which a press names; ``None`` for none.
        line: That line, as the log names it; ``""`` for none.
        why_not: Why Undo is stopped there, and what to do next; ``""`` when it
            is not.
        question: What the page asks before it sends the undo, when the
            line stood figures or made a character for the party: it names
            the line and what goes with it. For a turn begun, which turn the
            table goes back into and what comes back.
            ``""`` for every other line, which stays one press, and where Undo
            is stopped.
        into: The turn the table would go back into, for a turn begun; else
            ``None``. The page draws it with the question and sends it back,
            so a page that asked nothing takes back no turn (:func:`undo`).
    """

    event: ExpeditionEvent | None
    line: str = ""
    why_not: str = ""
    question: str = ""
    into: int | None = None


def offer(expedition: Expedition) -> Offer:
    """What Undo would do now, for the page to say (:func:`next_undo`).

    Reads only.
    """
    event, why_not = next_undo(expedition)
    if event is None:
        return Offer(None)
    return Offer(
        event,
        heading_of(event),
        why_not,
        "" if why_not else _question(expedition, event),
        _turn_gone_back_into(event),
    )


def _turn_gone_back_into(event: ExpeditionEvent) -> int | None:
    """The turn before the one a line began; ``None`` for any other line."""
    return event.payload[PAYLOAD_TURN] - 1 if event.kind == KIND_TURN else None


def _held_at_the_table(expedition: Expedition, event: ExpeditionEvent) -> str:
    """Why an undo waits for something at the combat table, in the words it is
    refused with; ``""`` when it does not. The page says it before the press,
    and once it is out of the way the undo goes. Only an undo that puts places
    at the table back waits, for what a new seat there holds
    (:func:`_new_seat_holds`).
    """
    if event.kind not in PUT_THE_TABLE_BACK:
        return ""
    return _new_seat_holds(event, _seats_since(expedition, event))


def _question(expedition: Expedition, event: ExpeditionEvent) -> str:
    """What the page asks before it sends the undo of ``event``, or ``""``
    for a line that stays one press."""
    if event.kind == KIND_CHARACTER_CREATED:
        return _created_question(event)
    if (into := _turn_gone_back_into(event)) is not None:
        return of_turn(
            words().log,
            "undo_turn_confirm",
            into,
            turn=event.payload[PAYLOAD_TURN],
            into=into,
        )
    stood = _encounters_stood(expedition, event)
    if not stood:
        return ""
    # Those still here: a figure may have been removed since. An encounter
    # cleared since has stopped Undo before anything is asked.
    standing = expedition.figures.filter(encounter_id__in=stood)
    said = words().log
    question = (
        said.undo_stood_confirm_people
        if standing.filter(character__isnull=False).exists()
        else said.undo_stood_confirm
    )
    return question.format(line=heading_of(event), count=standing.count())


def _created_question(event: ExpeditionEvent) -> str:
    """What the page asks before Undo takes back a character made for the
    party: it names the line and the character, as the line does, and what
    goes with it. Reads no record: the line holds the name."""
    return words().create_character.undo_confirm.format(
        line=heading_of(event), name=event.payload[PAYLOAD_NAME]
    )


def _changed_since() -> ExpeditionRefusal:
    """The refusal of a line whose change has been changed again since."""
    return ExpeditionRefusal(words().refusals.undo_changed_since)


def _gone() -> ExpeditionRefusal:
    """The refusal of a line about something nothing can bring back."""
    return ExpeditionRefusal(words().refusals.undo_gone)


def _dead(
    expedition: Expedition, name: str, character_id: int | None
) -> ExpeditionRefusal:
    """The refusal of a line about somebody who is dead now, which names every
    place where they can be revived and no other.

    Args:
        expedition: The expedition.
        name: Who.
        character_id: Their character, whose sheet has a Revive; ``None`` for a
            monster, which has only its card.
    """
    refusals = words().refusals
    if character_id is None:
        where = refusals.undo_revive_card
    elif (
        places_in_the_party(expedition).filter(character_id=character_id).exists()
        or standing_figures(expedition).filter(character_id=character_id).exists()
    ):
        where = refusals.undo_revive_either
    else:
        where = refusals.undo_revive_sheet
    return ExpeditionRefusal(
        refusals.undo_dead.format(name=name, revive=where.format(name=name))
    )


def _dead_at(expedition: Expedition, seat: Seat) -> ExpeditionRefusal:
    """:func:`_dead`, for the fighter of a seat."""
    character = character_of(seat)
    return _dead(
        expedition, seat_name(seat), None if character is None else character.pk
    )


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


def _name_here(expedition: Expedition, character: Character) -> str:
    """What the dashboard calls a character: the name on their card, which for
    a person met is their figure's."""
    figure = expedition.figures.filter(character=character).first()
    return character.name if figure is None else figure.display_name


def _living(
    expedition: Expedition,
    character_ids: Sequence[int],
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> dict[int, Character]:
    """The characters an undo is about to write to, by primary key, each
    asked in turn before any is written to.

    Args:
        expedition: The expedition.
        character_ids: Who they are (:func:`_writes_to`).
        fights: The live battles that hold any of them, when the caller has
            read them already; read here when not given.

    Raises:
        ExpeditionRefusal: A character is deleted, or is dead; or is on a live
            board whose own turns write the same wounds.
    """
    refusals = words().refusals
    if fights is None:
        fights = character_services.live_fights_of(character_ids)
    standing = Character.objects.filter(is_deleted=False).in_bulk(character_ids)
    for character_id in character_ids:
        character = standing.get(character_id)
        if character is None:
            # One deleted can be restored, on the page of those deleted.
            deleted = Character.objects.filter(pk=character_id).exists()
            raise _changed_since() if deleted else _gone()
        if not character.is_alive:
            raise _dead(expedition, _name_here(expedition, character), character_id)
        if character_id in fights:
            raise ExpeditionRefusal(
                refusals.in_a_live_fight.format(name=_name_here(expedition, character))
            )
    return standing


def _save_changed_since(
    record: character_services.HoldsLastSave, event: ExpeditionEvent
) -> bool:
    """Whether a record's last survival save is no longer the one a change to
    its pools left. A line from before lines kept the save says nothing."""
    left = event.payload.get(PAYLOAD_LAST_SAVE_AFTER)
    return left is not None and save_on_record(record) != left


def _refuse_pools_moved(event: ExpeditionEvent, held: Character) -> None:
    """Refuse where a character's pools, or the last survival save beside them,
    are no longer what a line that set the pools left."""
    if damage_columns(held) != event.payload[PAYLOAD_AFTER] or _save_changed_since(
        held, event
    ):
        raise _changed_since()


def _refuse_pools(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse the undo of pools set on a character's record that it could not
    write (:func:`_living`), or that has changed since."""
    (character,) = _living(expedition, _writes_to(event)).values()
    _refuse_pools_moved(event, character)


def _undo_pools(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Set a character's pools back to what they were before a Game Master
    set them, and with them the last survival save on their record
    (:func:`expeditions.falls.saves_owed`), while the record still holds what
    that set left."""
    (character_id,) = _writes_to(event)
    before = event.payload[PAYLOAD_BEFORE]
    fatigue, body = Character.objects.get(pk=character_id).pools()
    character_services.set_current_pools(
        character_id,
        fatigue=fatigue - before["fatigue_damage"],
        body=body - before["body_damage"],
        actor=actor,
        # Asked of the row the change has locked, as the set itself read
        # its own "before" there.
        authorize=lambda held: _refuse_pools_moved(event, held),
        is_game_master=True,
        saves_put_back=saves_kept([event.payload]),
    )


def _refuse_unless_as_left(
    event: ExpeditionEvent, held: character_services.HoldsLastSave
) -> None:
    """Refuse to take back a survival save that is no longer the last on the
    record it was written to.

    Raises:
        ExpeditionRefusal: The record holds another, or none.
    """
    kept = event.payload
    # A line written before lines kept the time says nothing of it.
    if held.last_survival_save_pools != kept[PAYLOAD_AFTER] or (
        last_save_at(held) != kept.get(PAYLOAD_SAVED_AT_AFTER, last_save_at(held))
    ):
        raise _changed_since()


def _monster_of(
    expedition: Expedition, event: ExpeditionEvent
) -> ExpeditionFigure | None:
    """The monster a survival save's or a death's line is about, alive;
    ``None`` when the line is about a character.

    Raises:
        ExpeditionRefusal: The monster is gone or dead.
    """
    if not _is_a_monster_s(event):
        return None
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    if figure.is_dead:
        raise _dead(expedition, figure.display_name, None)
    return figure


def _refuse_save(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse the undo of a survival save whose fighter is dead, of it or
    since, or whose record holds another by now."""
    figure = _monster_of(expedition, event)
    if figure is None:
        (character,) = _living(expedition, _writes_to(event)).values()
        _refuse_unless_as_left(event, character)
    elif PAYLOAD_AFTER in event.payload:
        _refuse_unless_as_left(event, figure)


def _undo_save(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Take back a survival save, which is then owed again.

    A save leaves on a character's record or a monster's the pools it was
    rolled against, and when. That is put back as it was, while the record
    still holds what the save left; and the fight it closed is open again,
    unless a revive has opened it already (:mod:`expeditions.deaths`).

    Nobody is brought back from the dead by this: one that was failed is
    reached only once the fighter is alive again.
    """
    kept = event.payload
    at_before = kept.get(PAYLOAD_SAVED_AT_BEFORE)
    saved_before = None if at_before is None else datetime.fromisoformat(at_before)
    figure = _monster_of(expedition, event)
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
    (character_id,) = _writes_to(event)
    character_services.take_back_survival_save(
        character_id,
        pools_before=kept[PAYLOAD_BEFORE],
        at_before=saved_before,
        note=words().log.save_taken_back,
        actor=actor,
        authorize=lambda held: _refuse_unless_as_left(event, held),
    )
    open_fights_again(expedition, actor, event)


def _refuse_death(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Stop at a death while its fighter is dead."""
    if _monster_of(expedition, event) is None:
        # Only their history is written, which no battle's turns write.
        _living(expedition, [event.payload[PAYLOAD_CHARACTER]], fights={})


def _undo_death(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Take back the line of a death whose fighter is alive again already.

    Revive takes the line back itself (:mod:`expeditions.deaths`), but for a
    revive on the character's own sheet, one from before Revive did, or one
    pressed while their place at the table was gone. What is left to put back is
    the fight the death closed.
    """
    open_fights_again(expedition, actor, event)


def _undo_days(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> list[str]:
    """Set the count back, taking back with it every encounter its days'
    checks stood, each as Undo takes back an encounter rolled.

    Undoing a count set lower sets it higher again, and it is done even on an
    expedition with no terrain, where "+1 day" is refused (#490), on purpose:
    it puts back a count the log holds, adds no day of its own and rolls
    nothing."""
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


def _refuse_terrain(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the terrain is no longer what the line set."""
    if expedition.terrain != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()


def _undo_terrain(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Put back the terrain the days panel changed (:func:`_terrain_put_back`)."""
    expedition.terrain = _terrain_put_back(event.payload[PAYLOAD_BEFORE])
    expedition.save(update_fields=["terrain", "updated_at"])


def _encounter_of(
    expedition: Expedition, event: ExpeditionEvent, *, cleared: bool = False
) -> Encounter:
    """The encounter a line names.

    Raises:
        ExpeditionRefusal: It is gone, or is not on the dashboard, or off it
            (``cleared``), as the line left it.
    """
    encounter = expedition.encounters.filter(
        pk=event.payload[PAYLOAD_ENCOUNTER], cleared_at__isnull=not cleared
    ).first()
    if encounter is None:
        raise _gone()
    return encounter


def _refuse_generated(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the encounter a line stood is off the dashboard."""
    _encounter_of(expedition, event)


def _undo_generated(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Take back an encounter the line stood: its figures leave the page as
    figures removed do, each person's generated character retired by the
    same rule, and the encounter goes with them."""
    encounter = _encounter_of(expedition, event)
    figures = list(encounter.figures.select_related("character"))
    leave_table(expedition, actor, [figure_ref(figure.pk) for figure in figures])
    encounter.delete()
    for figure in figures:
        if figure.character_id is not None:
            retire_generated(figure.character_id)


def _refuse_days(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the day count is no longer what the line left, or an
    encounter its checks stood is off the dashboard."""
    if expedition.days_in_wilderness != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    for line in _stood_with_the_day(expedition, event):
        _refuse_generated(expedition, line)


def _refuse_removed(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse to put back a figure whose encounter is off the dashboard, or
    whose name another figure standing here has now."""
    _encounter_of(expedition, event)
    _refuse_names_taken(
        expedition,
        [row[ROW_FIELDS]["display_name"] for row in event.payload[KEPT][KEPT_FIGURES]],
    )


def _refuse_cleared(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse to put back an encounter that is gone, or one of whose figures
    has a name another standing here has now."""
    encounter = _encounter_of(expedition, event, cleared=True)
    _refuse_names_taken(
        expedition, encounter.figures.values_list("display_name", flat=True)
    )


def _undo_cleared(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put back an encounter cleared, whose figures stayed on the record
    (:func:`expeditions.kept.restore_kept`)."""
    encounter = _encounter_of(expedition, event, cleared=True)
    encounter.cleared_at = None
    encounter.save(update_fields=["cleared_at"])
    return restore_kept(expedition, actor, event)


def _refuse_member_removed(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse to put a member back where the expedition's party is another now,
    or gone or disbanded; where the character is in it again already, added on
    the party's own page; or where the character's record is gone."""
    (place,) = event.payload[KEPT][KEPT_PLACES]
    character_id = event.payload[PAYLOAD_CHARACTER]
    party = live_party(expedition)
    if not (
        Character.objects.filter(pk=character_id).exists()
        and Party.objects.filter(pk=place[ROW_FIELDS][PLACE_PARTY]).exists()
    ):
        raise _gone()
    if party is None or party.pk != place[ROW_FIELDS][PLACE_PARTY]:
        raise _changed_since()
    back = party.memberships.filter(character_id=character_id).select_related(
        "character"
    )
    if (again := back.first()) is not None:
        raise ExpeditionRefusal(
            words().refusals.undo_back_in_party.format(name=again.character.name)
        )


def _undo_member_removed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put a member removed back in the party, as if never gone
    (:func:`expeditions.kept.restore_kept`): the same place in it, added when and by
    whom it was."""
    # Back on the party's page since, seated here and gone again there: that
    # seat leaves first, as at every change to the table.
    clear_departed(expedition, actor)
    return restore_kept(expedition, actor, event)


def _place_added(
    expedition: Expedition, event: ExpeditionEvent
) -> PartyMembership | None:
    """The place in the party a line added; ``None`` when it has been given up
    since, which leaves nothing for the line's undo to take back.

    Raises:
        ExpeditionRefusal: The party it is in is disbanded, or no longer the
            expedition's.
    """
    place = (
        PartyMembership.objects.filter(pk=event.payload[PLACE])
        .select_related("character", "party")
        .first()
    )
    if place is not None and place.party != live_party(expedition):
        raise _changed_since()
    return place


def _refuse_member_added(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the party a member was added to is disbanded, or another
    now."""
    _place_added(expedition, event)


def _undo_member_added(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take a member added out of the party again. A fight they have open here
    closes with a line of its own. One who has left on the party's own page since
    is out already, and one back there since was put back by somebody else: the
    party is left as it is.

    Returns:
        A line when the party is left as it is.
    """
    place = _place_added(expedition, event)
    if place is None:
        return [words().log.undo_place_given_up]
    take_off_roster(expedition, actor, place, reason=words().combat_panel.closed_left)
    return []


def _refuse_party_chosen(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the expedition's party is another now, or gone."""
    if expedition.party_id is None:
        raise _gone()
    if expedition.party_id != event.payload[PARTY]:
        raise _changed_since()


def _undo_party_chosen(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Let go of the party chosen: the expedition has none again, and the
    party's members leave its combat table as they do when a party is gone.
    The party itself, and all its members do elsewhere, are left alone."""
    expedition.party = None
    expedition.save(update_fields=["party", "updated_at"])
    clear_departed(expedition, actor)


def _refuse_renamed(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the expedition has another name by now."""
    if expedition.name != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()


def _undo_renamed(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
    """Give the expedition the name it had."""
    expedition.name = event.payload[PAYLOAD_BEFORE]
    expedition.save(update_fields=["name", "updated_at"])


def _refuse_figure_renamed(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the figure is gone, or has another name by now, the one it
    had included; or another standing here has taken that name since."""
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    if figure.display_name != event.payload[PAYLOAD_AFTER]:
        raise _changed_since()
    _refuse_names_taken(expedition, [event.payload[PAYLOAD_BEFORE]])


def _refuse_names_taken(expedition: Expedition, names: Iterable[str]) -> None:
    """Refuse to put back a name another figure has taken since: no two standing
    on a dashboard have one name.

    Args:
        expedition: The expedition.
        names: The names an undo would put back on the dashboard.

    Raises:
        ExpeditionRefusal: A figure standing here has one of them.
    """
    taken = taken_names(expedition)
    for name in names:
        if name in taken:
            raise ExpeditionRefusal(words().refusals.undo_name_taken.format(name=name))


#: The kinds of line whose undo puts back what the combat table held, over
#: what may have been set up there since.
PUT_THE_TABLE_BACK: frozenset[str] = frozenset(
    {KIND_TURN, KIND_COMBAT_ENDED, KIND_FIGHT_CLOSED, KIND_LEFT_TABLE}
)
#: Those of them that are about one who had left, and put back only their place.
ONE_PLACE_LET_GO: frozenset[str] = frozenset({KIND_FIGHT_CLOSED, KIND_LEFT_TABLE})
#: The choices on a workbench that are lost when it is put back as it was. A
#: response is one too, but a turn begun lets it go by itself, so an empty one is
#: no choice made since (:func:`_choices_lost`).
CHOICES = ("actor", "target", "letter", "arc", "range_hexes", "modifier")


def _choices_lost(bench: Workbench, kept: Mapping[str, Any]) -> bool:
    """Whether a workbench holds something chosen since a line, which goes when
    the line's undo puts the bench back.

    Args:
        bench: The workbench now.
        kept: Its fields as the line kept them; empty when it kept none.
    """
    if not (bench.actor or bench.target):
        return False
    return any(
        getattr(bench, name) != kept.get(name) for name in CHOICES
    ) or bench.response not in ("", kept.get("response"))


def _seats_since(expedition: Expedition, event: ExpeditionEvent) -> QuerySet[Seat]:
    """The seats that stand where an undo puts things back: every one at the
    table, or, for a fight closed, the one its fighter has taken since."""
    if event.kind not in ONE_PLACE_LET_GO:
        return expedition.seats.all()
    whose = event.payload[KEPT][KEPT_TABLE][0][ROW_FIELDS]
    return expedition.seats.filter(member=whose["member"], figure=whose["figure"])


def _new_seat_holds(event: ExpeditionEvent, seats: QuerySet[Seat]) -> str:
    """What the new seat of one whose old one comes back holds of the table (a
    stance, a weapon on the ground, a fight open), in the words the undo is
    refused with; ``""`` for nothing. Everything done there since has been
    taken back before the line is reached, so this is what no entry of the log
    accounts for.

    Args:
        event: The line.
        seats: The seats that stand there now (:func:`_seats_since`).
    """
    if event.kind == KIND_TURN:
        # The same seats stand in the turn before, with what they hold now.
        return ""
    for seat in seats.select_related("member", "figure"):
        if seat.table_state or seat.ground_weapons or seat.started_pools is not None:
            return words().refusals.undo_seat_in_the_way.format(name=seat_name(seat))
    return ""


def _clear_what_was_set_up(expedition: Expedition, event: ExpeditionEvent) -> list[str]:
    """Take away what was set up at the table since a line, where its undo is
    about to put back what stood there: the attacks and the workbenches, and
    the seats that nothing has come of, since a fighter has one seat. The dice
    thrown since for actions not taken go onto the line, for the same change made
    again to give back (:func:`expeditions.kept.put_back_dice`).

    Returns:
        A line for the attacks lost, and one for the choices.
    """
    said = words().log
    kept = event.payload[KEPT][KEPT_TABLE]
    since = _seats_since(expedition, event)
    attacks = expedition.pairings.filter(Q(attacker__in=since) | Q(target__in=since))
    lines = []
    if any(row not in kept for row in attack_rows(attacks)):
        lines.append(said.undo_attacks_let_go)
    attacks.delete()
    if event.kind not in ONE_PLACE_LET_GO:
        chosen = {
            row[ROW_FIELDS]["game_master"]: row[ROW_FIELDS]
            for row in kept
            if row[ROW_MODEL] == Workbench._meta.label_lower
        }
        benches = expedition.workbenches.all()
        if any(
            _choices_lost(bench, chosen.get(bench.game_master_id, {}))
            for bench in benches
        ):
            lines.append(said.undo_choices_let_go)
        benches.delete()
        event.payload = {**event.payload, KEPT_DICE: dice_rows(expedition)}
        event.save(update_fields=["payload"])
        expedition.actions_due.all().delete()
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
    the attacks between them, the dice thrown for actions not taken, and the
    fights it closed.
    """
    lines = _clear_what_was_set_up(expedition, event)
    expedition.turn = event.payload[PAYLOAD_TURN]
    expedition.initiative = event.payload[PAYLOAD_INITIATIVE_LEFT]
    expedition.save(update_fields=["turn", "initiative", "updated_at"])
    return [*lines, *restore_kept(expedition, actor, event)]


def _refuse_fight_closed(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse to open the fight of one who is dead now, or whose record is
    gone."""
    # Only their history is written, which no battle's turns write.
    _living(expedition, event.payload[PAYLOAD_CLOSED], fights={})


def _undo_fight_closed(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put back the place at the table of one who had left it, let go by the next
    change here, with the attacks set up from and against them, and open their
    fight again where one closed. They are still gone: the page does not show
    them, and the next change to the table but an undo lets the place go again
    (:func:`expeditions.combat.clear_departed`).
    """
    lines = _clear_what_was_set_up(expedition, event)
    return [*lines, *restore_kept(expedition, actor, event)]


def _place_of(expedition: Expedition, character_id: int) -> PartyMembership:
    """A character's place in the expedition's party.

    Raises:
        ExpeditionRefusal: They have none, or the party is gone or disbanded.
    """
    party = live_party(expedition)
    membership = (
        None
        if party is None
        else party.memberships.filter(character_id=character_id)
        .select_related("character")
        .first()
    )
    if membership is None:
        raise _left(expedition, character_id)
    return membership


def _refuse_created(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where a character made for the party is in it no longer."""
    _place_of(expedition, event.payload[PAYLOAD_CHARACTER])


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
    """
    character_id = event.payload[PAYLOAD_CHARACTER]
    membership = _place_of(expedition, character_id)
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
        raise _gone()
    return figure


def _refuse_figure_pools(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse as the undo of pools set does, on a person's record or a
    monster's figure; and where the line does not say whose record it changed,
    and its figure, or that person's character, is gone."""
    if _writes_to(event):
        _refuse_pools(expedition, event)
        return
    if _names_only_its_figure(event):
        figure = expedition.figures.filter(pk=event.payload[PAYLOAD_FIGURE]).first()
        if figure is None or not figure.is_monster:
            raise ExpeditionRefusal(words().refusals.undo_nobody_named)
    _figure_as_it_was(expedition, event)


def _undo_figure_pools(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Set a monster's pools back, or a person's on their character's own
    record (:func:`_undo_pools`)."""
    if _writes_to(event):
        _undo_pools(expedition, actor, event)
        return
    _put_figure_back(expedition, event)


def _figure_as_it_was(
    expedition: Expedition, event: ExpeditionEvent, field: str = ""
) -> ExpeditionFigure:
    """A figure with its fields as a line found them, and the last survival
    save its record held with them (:func:`expeditions.falls.saves_owed`), not
    saved: for :func:`_put_figure_back` to save, and for the page to ask first
    whether it could.

    Args:
        expedition: The expedition.
        event: The line.
        field: The one field the line replaced whole; ``""`` for a line that
            names its fields itself, as one that set the pools does.

    Raises:
        ExpeditionRefusal: The figure is gone; or one of the fields has changed
            since, or the save on record where the line moved the pools.
    """
    figure = _standing(expedition, event.payload[PAYLOAD_FIGURE])
    before, after = (
        {field: event.payload[key]} if field else event.payload[key]
        for key in (PAYLOAD_BEFORE, PAYLOAD_AFTER)
    )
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
    return figure


def _put_figure_back(
    expedition: Expedition, event: ExpeditionEvent, field: str = ""
) -> None:
    """Put a figure's fields back as a line found them
    (:func:`_figure_as_it_was`)."""
    before = event.payload[PAYLOAD_BEFORE]
    _figure_as_it_was(expedition, event, field).save(
        update_fields=[field] if field else list(before)
    )


def _figure_field(field: str) -> _Way:
    """The way back for a line that replaced one whole field of a figure: its
    stat block, or what the canon's tables rolled for a person."""

    def refuse(expedition: Expedition, event: ExpeditionEvent) -> None:
        _figure_as_it_was(expedition, event, field)

    def undo(expedition: Expedition, actor: Any, event: ExpeditionEvent) -> None:
        _put_figure_back(expedition, event, field)

    return _Way(refuse, _nothing_to_say(undo))


#: A field a table state does not hold, told apart from any value it may.
_ABSENT = object()


def _put_back(
    now: dict[str, Any], before: dict[str, Any], after: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """A seat's table state with a line's changes put back, field by field.

    Only the fields the line changed, and each only while it still holds what
    the line left. A field something else has changed since is the table's newer
    word, and is left as it is. A stance is not put back beside another
    taken since, a fighter holding one at a time.

    Args:
        now: The seat's table state now.
        before: Before the line.
        after: As the line left it.

    Returns:
        The state to keep, and whether any field was left as it is.
    """
    kept = dict(now)
    left = False
    for name in {*before, *after}:
        expected = after.get(name, _ABSENT)
        if before.get(name, _ABSENT) == expected:
            continue
        if kept.get(name, _ABSENT) != expected:
            left = True
        elif name in before:
            kept[name] = before[name]
        else:
            kept.pop(name, None)
    if all(kept.get(stance) for stance in ACTION_STANCES):
        for stance in ACTION_STANCES:
            if not now.get(stance):
                del kept[stance]
        left = True
    return kept, left


def _seat_of_line(expedition: Expedition, event: ExpeditionEvent) -> Seat:
    """The seat of the fighter a stance's line is about, or that of one made
    ready to shoot again: the one the line names; or, that one gone, the one its
    fighter has now, never saved when they have none.

    Raises:
        ExpeditionRefusal: They are not at the table; or they are dead, and the
            line is a stance's.
    """
    payload = event.payload
    ref = payload.get(STANCE_SEAT)
    if ref is None and payload.get(PAYLOAD_CHARACTER) is not None:
        # The release before did not write who was made ready but as this.
        ref = member_ref(payload[PAYLOAD_CHARACTER])
    saved = expedition.seats.select_related("member", "figure__character")
    seat = saved.filter(pk=payload.get(SEAT_ID)).first() or next(
        (
            seat
            for seat in (*saved, *seats_at_the_table(expedition))
            if seat_ref(seat) == ref
        ),
        None,
    )
    if seat is None:
        kind, _dash, number = (ref or "").partition("-")
        raise _left(expedition, int(number)) if kind == MEMBER_REF else _gone()
    if event.kind == KIND_STANCE and is_dead(seat):
        raise _dead_at(expedition, seat)
    return seat


def _left(expedition: Expedition, character_id: int) -> ExpeditionRefusal:
    """The refusal of a line about a member who is in the party no longer: what
    would let Undo go on, or that nothing would."""
    character = Character.objects.filter(pk=character_id).first()
    if character is None or expedition.party is None:
        return _gone()
    if character.is_deleted or live_party(expedition) is None:
        return _changed_since()
    return ExpeditionRefusal(
        words().refusals.undo_left_party.format(name=character.name)
    )


def _keep_on(seat: Seat, kept: dict[str, Any]) -> None:
    """Write what a seat keeps of the table, saving one that never was only
    for something to keep."""
    if kept == seat.table_state:
        return
    if seat.pk is None:
        seat.save()
    keep_table_state(seat, kept)


def _refuse_free_option(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the fighter's seat is gone, or they are dead."""
    _seat_of_line(expedition, event)


def _undo_free_option(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back what took no action (:mod:`expeditions.free_options`): what
    it changed of the fighter's stance, posture, reload or last shot is put
    back, where it still stands, and a seat it saved handed back. No workbench
    is moved: accepting it moved none.

    Returns:
        A line when something has changed it since and is left as it is.
    """
    seat = _seat_of_line(expedition, event)
    name = seat_name(seat)
    kept, left = _put_back(
        seat.table_state,
        event.payload[TABLE_STATE_BEFORE],
        event.payload[TABLE_STATE_AFTER],
    )
    _keep_on(seat, kept)
    # A line written before these were chosen on the workbench names none.
    hand_back_seats(event.payload.get(SETUP_SEATS, []))
    return [words().log.undo_left_table.format(name=name)] if left else []


def _refuse_stance(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the fighter has left the table, or is dead."""
    _seat_of_line(expedition, event)


def _undo_stance(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back what a stance's line did: one that took no action by
    :func:`_undo_free_option`.

    The rest is for a line written while the fighters' cards had their stance
    buttons: a Defend or a Dodge taken there. The stance goes back to what it
    was before, and the action it took is the fighter's again, which is read
    from the lines that stand (:func:`expeditions.workbench.turn_standing`).

    The stance before may have been the response of dice the release before this
    one held on the workbench then, and no action's. Those dice are gone, so
    the stance under it is put back (``STANCE_OF_ITS_OWN``).

    A stance is put back only while the fighter holds the one the line left.
    One let go since, or another taken by an action that stands, is the
    table's newer word: it is left, and the action goes back all the same.

    No workbench is moved. The press moved none, so where the fighter was the
    actor they are again, with what was chosen for them.

    Returns:
        A line when the stance they hold is neither the one before nor after.
    """
    if TABLE_STATE_AFTER in event.payload:
        return _undo_free_option(expedition, actor, event)
    seat = _seat_of_line(expedition, event)
    name = seat_name(seat)
    before = event.payload[STANCE_OF_ITS_OWN]
    lines = []
    if stance_held(seat) == stance_in(event.payload[STANCE_TABLE_STATE]):
        kept = {
            field: value
            for field, value in seat.table_state.items()
            if field not in ACTION_STANCES
        }
        _keep_on(seat, kept | ({before: True} if before else {}))
    elif stance_held(seat) != before:
        lines = [words().log.undo_left_table.format(name=name)]
    hand_back_seats(event.payload[SETUP_SEATS])
    return lines


def _refuse_initiative(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse where the turn's initiative is no longer what the line left."""
    if expedition.initiative != event.payload[initiative.PAYLOAD_AFTER]:
        raise _changed_since()


def _undo_initiative(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back an initiative roll, or a total set by hand: the turn's
    initiative goes back to what the line found, which for a roll of a turn
    just begun is none, and the panel then offers the roll again.

    Returns:
        For a roll, that it is rolled with new dice.
    """
    expedition.initiative = event.payload[initiative.PAYLOAD_BEFORE]
    expedition.save(update_fields=["initiative", "updated_at"])
    if event.kind == KIND_INITIATIVE_ROLLED:
        return [words().log.undo_initiative_new_dice]
    return []


def _monster_hurt(
    expedition: Expedition, side: Mapping[str, Any]
) -> ExpeditionFigure | None:
    """The monster one part of a line hurt, while its figure is on the record;
    ``None`` for a character, or somebody it took nothing from."""
    if side[SEAT_CHARACTER] is not None or not (side[FATIGUE_LOST] or side[BODY_LOST]):
        return None
    return expedition.figures.filter(pk=side[SEAT_FIGURE]).first()


def _refuse_sides(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Refuse to hand anything back to the dead, a monster or anyone, or to a
    character a live board holds."""
    _living(expedition, _writes_to(event))
    for side in event.payload[PAYLOAD_SEATS]:
        monster = _monster_hurt(expedition, side)
        if monster is not None and monster.is_dead:
            raise _dead(expedition, monster.display_name, None)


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
    characters = Character.objects.in_bulk(_writes_to(event))
    lines = []
    for side in sides:
        fatigue, body = side[FATIGUE_LOST], side[BODY_LOST]
        character = characters.get(side[SEAT_CHARACTER])
        monster = _monster_hurt(expedition, side)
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
            seat.table_state, side[TABLE_STATE_BEFORE], side[TABLE_STATE_AFTER]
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

    Then what the combat workbench set up to take the action, which the line
    carries (:func:`expeditions.combat.hand_back_setup`): the target's stance,
    the pairing's facts, and the pairing itself when the workbench made it, each
    only while it still holds what the workbench left. A fighter's own action (no
    pairing) set up only the seat it
    saved, handed back only while it holds nothing else
    (:func:`expeditions.combat.hand_back_seats`).

    Last, the Game Master's workbench goes back to the action's actor and
    target, to take it again (:func:`expeditions.workbench.return_to`).

    Returns:
        The lines of :func:`_hand_back_sides`, one for a pairing the workbench
        set up that is left as it is, and one that says the action gets new dice,
        if it rolled any.
    """
    sides = event.payload[PAYLOAD_SEATS]
    names, left_as_is, lines = _hand_back_sides(expedition, actor, event)
    setup = event.payload.get(PAYLOAD_SETUP)
    if setup and event.payload[PAYLOAD_PAIRING] is None:
        hand_back_seats(setup.get(SETUP_SEATS, []))
    elif setup:
        target = sides[1]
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
    if event.payload.get(ROLLS):
        lines.append(words().log.undo_action_new_dice)
    return lines


def _undo_damage_set(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Take back the damage of a blow set by hand: each figure is left as
    the blow, or the setting before this one, left it, where its seat still
    holds what this setting left (:func:`_hand_back_sides`)."""
    _names, _left, lines = _hand_back_sides(expedition, actor, event)
    return lines


def _never(expedition: Expedition, event: ExpeditionEvent) -> None:
    """Nothing about the line itself stops its undo: what may is at the table
    (:func:`_held_at_the_table`)."""


#: How each kind of line Undo takes back is taken back. Every kind in
#: ``expeditions.models.UNDOABLE_KINDS`` has one.
_UNDO: dict[str, _Way] = {
    KIND_POOLS: _Way(_refuse_pools, _nothing_to_say(_undo_pools)),
    KIND_DAYS: _Way(_refuse_days, _undo_days),
    KIND_TERRAIN_SET: _Way(_refuse_terrain, _nothing_to_say(_undo_terrain)),
    # A roll leaves the expedition's terrain as it was (#490), so its undo,
    # like any other line's that stood figures, takes back only what it
    # stood. A line written while a roll still moved the terrain puts none
    # back either: only the days panel sets it.
    **dict.fromkeys(
        STOOD_FIGURES, _Way(_refuse_generated, _nothing_to_say(_undo_generated))
    ),
    KIND_FIGURE_POOLS: _Way(_refuse_figure_pools, _nothing_to_say(_undo_figure_pools)),
    KIND_FIGURE_VARIED: _figure_field("stats"),
    KIND_FIGURE_REFINED: _figure_field("stats"),
    KIND_PERSON_TABLES_ROLLED: _figure_field("person_tables"),
    KIND_ACTION: _Way(_refuse_sides, _undo_action),
    KIND_DAMAGE_SET: _Way(_refuse_sides, _undo_damage_set),
    KIND_STANCE: _Way(_refuse_stance, _undo_stance),
    KIND_SURVIVAL_SAVE: _Way(_refuse_save, _nothing_to_say(_undo_save)),
    KIND_DEATH: _Way(_refuse_death, _nothing_to_say(_undo_death)),
    KIND_CHARACTER_CREATED: _Way(_refuse_created, _undo_created),
    KIND_FIGURE_REMOVED: _Way(_refuse_removed, restore_kept),
    KIND_ENCOUNTER_CLEARED: _Way(_refuse_cleared, _undo_cleared),
    KIND_TURN: _Way(_never, _undo_turn),
    KIND_COMBAT_ENDED: _Way(_never, _undo_combat_ended),
    **dict.fromkeys(ONE_PLACE_LET_GO, _Way(_refuse_fight_closed, _undo_fight_closed)),
    KIND_MEMBER_ADDED: _Way(_refuse_member_added, _undo_member_added),
    KIND_MEMBER_REMOVED: _Way(_refuse_member_removed, _undo_member_removed),
    KIND_PARTY_CHOSEN: _Way(_refuse_party_chosen, _nothing_to_say(_undo_party_chosen)),
    KIND_RENAMED: _Way(_refuse_renamed, _nothing_to_say(_undo_renamed)),
    KIND_FIGURE_RENAMED: _Way(
        _refuse_figure_renamed, _figure_field("display_name").put_back
    ),
    KIND_READIED: _Way(_refuse_free_option, _undo_free_option),
    KIND_INITIATIVE_ROLLED: _Way(_refuse_initiative, _undo_initiative),
    KIND_INITIATIVE_SET: _Way(_refuse_initiative, _undo_initiative),
}


def undo(
    expedition_id: int, actor: Any, sequence: object, into: object = None
) -> ExpeditionEvent:
    """Undo the log's last entry.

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
        The undo's own line, naming the line it undid.

    Raises:
        ExpeditionRefusal: There is nothing to undo; the log's last entry is no
            longer the one the page named; or it cannot be taken back as things
            stand (:func:`_refuse_unless_it_can_go`). Nothing is changed, and
            nothing marked.
    """
    with locked(expedition_id, actor) as expedition:
        event = _last_entry(expedition)
        if event is None:
            raise ExpeditionRefusal(words().refusals.undo_nothing)
        refuse_unless_seen(
            sequence,
            event.sequence,
            words().refusals.undo_moved_on.format(line=heading_of(event)),
            UNDO_PANELS,
        )
        lock_everybody(expedition, [*_writes_to(event), *characters_kept(event)])
        _refuse_unless_it_can_go(expedition, event)
        back_into = _turn_gone_back_into(event)
        if back_into is not None:
            # A page that sent nothing is drawn again too, with the question.
            refuse_unless_seen(
                "" if into is None else into,
                back_into,
                of_turn(words().refusals, "undo_turn_not_asked", back_into),
                UNDO_PANELS,
            )
        lines = _UNDO[event.kind].put_back(expedition, actor, event)
        event.undone_at = timezone.now()
        event.save(update_fields=["undone_at"])
        return record_event(
            expedition,
            KIND_UNDONE,
            actor=actor,
            payload={PAYLOAD_UNDONE: event.sequence},
            lines=lines,
            line=heading_of(event),
        )
