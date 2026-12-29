"""What a change takes off the dashboard, kept so that Undo can put it back
(tarmar-studio #592).

A figure removed is deleted, and with it its place at the combat table and
the attacks set up from and against it; an encounter cleared loses those
places too, and a member removed theirs, with their place in the party. Combat
ended clears the table whole, the combat workbenches with it; one who left on
another page loses their place when the next change here closes their fight; and
an expedition ended closes every fight and leaves the table as it is. A turn
begun takes nothing away, but the attacks and the workbenches are set up anew in
it, so its line keeps those as they were. The
fights of characters close, and people nobody has taken up have their
characters deleted. The line of the log that says so keeps, under one key of
its payload (:data:`expeditions.payload_keys.KEPT`):

* the rows deleted, whole, each under the primary key it had and with the
  dates it had: a seat is held to when its member joined the party;
* the fights closed, each with the pools it found;
* the characters deleted, and when.

The rows come back under their own keys because the rest of the log names
them by those: a blow's line says whose seat it changed, and undoing it once
the figure is back must find that seat.

One thing let go is not kept: the response a Game Master had chosen on a combat
workbench for somebody who then left. It was a choice about the action being
set up and never on the table, so it is asked for again, as it is of anyone who
comes back (:func:`expeditions.services.leave_table`, #546).

Only the expedition's own rows are kept, and a member's place in its party,
which holds keys and a date. A workbench holds its Game Master's key and what
they had chosen. A character's record is never copied: it is named
by its key and restored where it lies, so a payload holds nothing from a sheet
but what the expedition's rows held already (a person's name, the Fatigue and
Body a fight found, a weapon on the ground).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from django.core import serializers
from django.db.models import CASCADE, ForeignKey, Model, Q, QuerySet

from characters import services as character_services
from characters.models import Character
from parties.models import PartyMembership

from .models import (
    EVENT_SEQUENCE,
    ActionDue,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from .payload_keys import KEPT
from .seating import NOBODY
from .services import (
    PAYLOAD_REOPENED,
    TAKEN_CHARACTER,
    ClosedFight,
    restore_retired,
    retired_rows,
)
from .wording import words

#: The parts of what is kept: a member's place in the party, the figure's own
#: row where it was deleted, the rows of the combat table, the fights closed
#: and the characters deleted.
KEPT_PLACES = "places"
KEPT_FIGURES = "figures"
KEPT_TABLE = "table"
KEPT_FIGHTS = "fights"
KEPT_CHARACTERS = "characters"
#: On the line of a turn begun or combat ended that Undo has taken back: the dice
#: thrown after it for actions nobody had taken (:func:`put_back_dice`).
KEPT_DICE = "dice_thrown_since"
#: One fight closed (:class:`expeditions.services.ClosedFight`).
FIGHT_CHARACTER = "character"
FIGHT_SEAT = "seat"
FIGHT_STARTED = "started"
FIGHT_IN_HISTORY = "in_history"

#: The form Django's serializers read and write a row in, and where a row in
#: that form holds its columns.
ROW_FORMAT = "python"
ROW_FIELDS = "fields"
ROW_MODEL = "model"
#: The seat's column that says a fight is open, kept with the fight.
STARTED_POOLS = "started_pools"
#: Whose place in a party a row is, and in which.
PLACE_CHARACTER = "character"
PLACE_PARTY = "party"


def _rows(
    rows: Iterable[
        PartyMembership | ExpeditionFigure | Seat | Pairing | Workbench | ActionDue
    ],
) -> list[dict[str, Any]]:
    """Rows of the expedition's own, or a place in its party, as a payload
    holds them: every column, in plain JSON. No other kind of row is written
    whole: a character's or an account's would copy what is theirs into the
    log.

    A moment is written to the microsecond. Django's own JSON form cuts it to
    the millisecond, and a seat is held to when it was made.
    """
    kept = serializers.serialize(ROW_FORMAT, rows)
    for row in kept:
        row[ROW_FIELDS] = {
            name: value.isoformat() if isinstance(value, datetime) else value
            for name, value in row[ROW_FIELDS].items()
        }
    return kept


def figure_rows(figure: ExpeditionFigure) -> list[dict[str, Any]]:
    """The row of a figure about to be deleted."""
    return _rows([figure])


def place_rows(membership: PartyMembership) -> list[dict[str, Any]]:
    """The row of a place in the party about to be deleted."""
    return _rows([membership])


def workbench_rows(expedition: Expedition) -> list[dict[str, Any]]:
    """Every combat workbench of the expedition's, about to be cleared."""
    return _rows(expedition.workbenches.all())


def attack_rows(attacks: Iterable[Pairing]) -> list[dict[str, Any]]:
    """Attacks set up at the combat table, about to be changed or to go."""
    return _rows(attacks)


def dice_rows(expedition: Expedition) -> list[dict[str, Any]]:
    """The dice thrown for every action chosen and not yet taken
    (:mod:`expeditions.action_due`), about to go: waiting still, they come back
    with the undo of what took them away. Those of an action accepted are no
    longer among them, and its undo brings back none.
    """
    return _rows(expedition.actions_due.all())


def put_back_dice(undone: QuerySet[ExpeditionEvent], here: Collection[str]) -> None:
    """Give the actions of a turn begun, or of a table at the end of combat, the
    dice they had been thrown when Undo last took the same change back
    (:data:`KEPT_DICE`), but those of a fighter who has left the table since.

    Args:
        undone: The lines of that change made before, and undone.
        here: The fighters at the table, as the page names them.
    """
    last = undone.order_by(f"-{EVENT_SEQUENCE}").first()
    if last is None:
        return
    fighters = {*here, NOBODY}
    _put_rows_back(
        [
            row
            for row in last.payload.get(KEPT_DICE, [])
            if {row[ROW_FIELDS]["actor"], row[ROW_FIELDS]["target"]} <= fighters
        ]
    )


def table_rows(
    expedition: Expedition,
    seats: Iterable[Seat],
    fighters: Collection[str],
    *,
    but_with: Collection[int] = (),
) -> list[dict[str, Any]]:
    """Some seats at the combat table, every attack set up from or against them,
    and the dice thrown for an action of their fighters', or at them, read before
    they leave it (:func:`expeditions.services.leave_table`). The seats come
    first, since an attack is set up between two.

    A fight open on a seat is left out: it closes as the fighter leaves, and
    is kept as a fight closed.

    Args:
        expedition: The expedition.
        seats: The seats.
        fighters: Who leaves, as the page names them; one may have dice thrown
            and no seat.
        but_with: Seats, by primary key, whose attacks with these another line
            keeps.
    """
    seats = list(seats)
    pairings = expedition.pairings.filter(
        Q(attacker__in=seats) | Q(target__in=seats)
    ).exclude(Q(attacker__in=but_with) | Q(target__in=but_with))
    rows = _rows([*seats, *pairings])
    for row in rows:
        if STARTED_POOLS in row[ROW_FIELDS]:
            row[ROW_FIELDS][STARTED_POOLS] = None
    thrown = expedition.actions_due.filter(
        Q(actor__in=fighters) | Q(target__in=fighters)
    )
    return [*rows, *_rows(thrown)]


def keep(
    *,
    places: Sequence[dict[str, Any]] = (),
    figures: Sequence[dict[str, Any]] = (),
    table: Sequence[dict[str, Any]] = (),
    closed: Iterable[ClosedFight] = (),
    retired: Mapping[int, datetime] = MappingProxyType({}),
) -> dict[str, Any]:
    """What a line keeps of what its change took off the dashboard.

    Args:
        places: The row of a member's place in the party (:func:`place_rows`).
        figures: The rows of figures deleted (:func:`figure_rows`).
        table: The rows of the combat table (:func:`table_rows`), and of its
            workbenches (:func:`workbench_rows`).
        closed: The fights the change closed.
        retired: The characters it deleted, and when.
    """
    return {
        KEPT_PLACES: list(places),
        KEPT_FIGURES: list(figures),
        KEPT_TABLE: list(table),
        KEPT_FIGHTS: [
            {
                FIGHT_CHARACTER: fight.character_id,
                FIGHT_SEAT: fight.seat_id,
                FIGHT_STARTED: fight.started_pools,
                FIGHT_IN_HISTORY: fight.in_history,
            }
            for fight in closed
        ],
        KEPT_CHARACTERS: retired_rows(retired),
    }


def characters_kept(event: ExpeditionEvent) -> list[int]:
    """The characters whose records putting back what a line kept writes to:
    those restored, those put back in the party, and those whose history says
    their fight is open again."""
    held = event.payload.get(KEPT)
    if held is None:
        return []
    return [
        *(row[TAKEN_CHARACTER] for row in held[KEPT_CHARACTERS]),
        *(row[ROW_FIELDS][PLACE_CHARACTER] for row in held[KEPT_PLACES]),
        *(fight[FIGHT_CHARACTER] for fight in held[KEPT_FIGHTS]),
    ]


def restore_kept(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> list[str]:
    """Put back what a line kept: the characters it deleted, the rows, and
    the fights it closed; and note on it whose fights are open again
    (:data:`expeditions.services.PAYLOAD_REOPENED`), so that none is opened twice
    (:func:`expeditions.deaths.open_fights_again`).

    The places at the combat table belong to the turn they were left in, which
    is the turn the table is in: Undo has taken back every turn begun since, and
    combat ended, before it reaches the line. The undo says when an attack is
    not put back because whoever it was set up with has left the table.

    Args:
        expedition: The expedition, its row locked, and everybody's record
            (:func:`expeditions.services.lock_everybody`).
        actor: The account taking the change back.
        event: The line, which holds :data:`KEPT`.

    Returns:
        What the undo's line says beside its own words.
    """
    held = event.payload[KEPT]
    restore_retired(held[KEPT_CHARACTERS])
    _put_rows_back(held[KEPT_PLACES])
    _put_rows_back(held[KEPT_FIGURES])
    lost = _put_rows_back(held[KEPT_TABLE])
    reopened = _reopen(expedition, actor, held[KEPT_FIGHTS])
    event.payload = {**event.payload, PAYLOAD_REOPENED: reopened}
    event.save(update_fields=["payload"])
    if any(isinstance(row, Pairing) for row in lost):
        return [words().log.undo_attacks_not_put_back]
    return []


def _put_rows_back(rows: Sequence[dict[str, Any]]) -> list[Model]:
    """Write rows again under their own keys, as they would now stand had
    they never been deleted.

    What a row points to may be gone since (a beast deleted from the
    bestiary, a character with its owner's account, the seat of a member who
    left the party). The row then becomes what the delete would have made of
    it: gone with what it hung on, or its link emptied.

    Returns:
        The rows not written, since what they hung on is gone.
    """
    lost = []
    for restored in serializers.deserialize(ROW_FORMAT, rows, ignorenonexistent=True):
        row = restored.object
        gone = [
            link
            for link in row._meta.concrete_fields
            if isinstance(link, ForeignKey)
            and getattr(row, link.attname) is not None
            and not link.related_model._base_manager.filter(
                pk=getattr(row, link.attname)
            ).exists()
        ]
        if any(link.remote_field.on_delete is CASCADE for link in gone):
            lost.append(row)
            continue
        for link in gone:
            setattr(row, link.attname, None)
        if isinstance(row, ActionDue):
            # One choice has one set of dice: those first thrown for it.
            ActionDue.objects.filter(expedition=row.expedition_id, key=row.key).delete()
        # As it was, moments and all: no save() of the model's own runs.
        restored.save()
    return lost


def _reopen(
    expedition: Expedition, actor: Any, fights: Sequence[Mapping[str, Any]]
) -> list[int]:
    """Open again each fight a line closed, from the pools it first found,
    with a line in the character's history where the close wrote one.

    A fight stays closed when its character has left the table since, or has
    been deleted or died: it would have closed then.

    Returns:
        The characters whose fights are open again.
    """
    seats = expedition.seats.in_bulk([fight[FIGHT_SEAT] for fight in fights])
    living = set(
        Character.objects.filter(
            pk__in=[fight[FIGHT_CHARACTER] for fight in fights],
            is_deleted=False,
            is_alive=True,
        ).values_list("pk", flat=True)
    )
    reopened = []
    for fight in fights:
        seat: Seat | None = seats.get(fight[FIGHT_SEAT])
        character_id = fight[FIGHT_CHARACTER]
        if seat is None or character_id not in living:
            continue
        seat.started_pools = fight[FIGHT_STARTED]
        seat.save(update_fields=[STARTED_POOLS])
        if fight[FIGHT_IN_HISTORY]:
            character_services.take_back_fight_line(
                character_id,
                note=words().log.fight_open_again.format(expedition=expedition.name),
                author=actor.username,
            )
        reopened.append(character_id)
    return reopened
