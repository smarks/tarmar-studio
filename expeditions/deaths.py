"""Taking back the line of a death (tarmar-studio #592).

Undo stops at a death: only a Game Master's revive brings anybody back
(Spencer's ruling on #854). So Revive takes back what the death's line did, as
Reopen does for an expedition's end: the fight it closed is open again, and the
line is marked undone, for Undo to go on past it (:mod:`expeditions.undo`).

A failed survival save is a death and a save. Revive takes back the death, and
its line stands for the save, which a revive leaves on the record (it asks for
no other, :func:`expeditions.falls.saves_owed`): Undo takes it back next.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from .kept import FIGHT_SEAT, KEPT_FIGHTS, restore_kept
from .models import (
    EVENT_SEQUENCE,
    KIND_ACTION,
    KIND_DAMAGE_SET,
    KIND_DEATH,
    KIND_SURVIVAL_SAVE,
    Expedition,
    ExpeditionEvent,
)
from .payload_keys import KEPT
from .resolve import PAYLOAD_SEATS, SEAT_CHARACTER, SEAT_FIGURE
from .services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_FIGURE,
    PAYLOAD_REOPENED,
    PAYLOAD_SAVED,
)


def holds_fights_closed(event: ExpeditionEvent) -> bool:
    """Whether a line keeps the fights it closed, for its undo to open again;
    true too of one that closed none. One from before #592 kept only whose they
    were."""
    return KEPT in event.payload or not event.payload.get(PAYLOAD_CLOSED)


def open_fights_again(
    expedition: Expedition, actor: Any, event: ExpeditionEvent
) -> None:
    """Open the fights a death's or a survival save's line closed, unless they
    have been opened again already (:func:`expeditions.kept.restore_kept`)."""
    if KEPT in event.payload and PAYLOAD_REOPENED not in event.payload:
        restore_kept(expedition, actor, event)


def take_back_death(
    expedition: Expedition,
    actor: Any,
    *,
    character_id: int | None = None,
    figure_id: int | None = None,
) -> None:
    """Take back the line of the death somebody has just been revived from.

    Nothing is done where no line here tells of it (they died on their own
    sheet, or of a blow, whose line Undo hands back itself), nor yet where the
    fight it closed cannot be opened now, their place at the table being gone:
    the line stands, and Undo takes it back once it has put that place back.

    Args:
        expedition: The expedition, its row locked.
        actor: The Game Master.
        character_id: Whom, for a member or a person.
        figure_id: And for a monster.
    """
    line = _last_told_of(expedition, character_id, figure_id)
    if (
        line is None
        or not _is_a_death(line)
        or not _can_open_its_fights(expedition, line)
    ):
        return
    open_fights_again(expedition, actor, line)
    if line.kind == KIND_DEATH:
        line.undone_at = timezone.now()
        line.save(update_fields=["undone_at"])


def _last_told_of(
    expedition: Expedition, character_id: int | None, figure_id: int | None
) -> ExpeditionEvent | None:
    """The newest line that stands of somebody's death, survival save, or part
    in an action. The dead do nothing, so one after a death says it was not the
    last of them."""
    lines = expedition.events.filter(
        kind__in=(KIND_DEATH, KIND_SURVIVAL_SAVE, KIND_ACTION, KIND_DAMAGE_SET),
        undone_at__isnull=True,
    ).order_by(f"-{EVENT_SEQUENCE}")
    for line in lines.iterator():
        payload = line.payload
        told_of = (
            [
                (side[SEAT_CHARACTER], side[SEAT_FIGURE])
                for side in payload[PAYLOAD_SEATS]
            ]
            if PAYLOAD_SEATS in payload
            else [(payload.get(PAYLOAD_CHARACTER), payload.get(PAYLOAD_FIGURE))]
        )
        if any(
            character == character_id
            if character_id is not None
            else character is None and figure == figure_id
            for character, figure in told_of
        ):
            return line
    return None


def _is_a_death(line: ExpeditionEvent) -> bool:
    """Whether a line tells of a death: one marked, or a survival save that was
    failed. An old save's line that does not say was marked as one Undo could
    take back when it was made."""
    if line.kind == KIND_SURVIVAL_SAVE:
        return not line.payload.get(PAYLOAD_SAVED, line.undoable)
    return line.kind == KIND_DEATH


def _can_open_its_fights(expedition: Expedition, line: ExpeditionEvent) -> bool:
    """Whether every fight a line closed can be opened now: it kept them, and
    each of their seats is at the table with no fight open."""
    if KEPT not in line.payload:
        return holds_fights_closed(line)
    fights = line.payload[KEPT][KEPT_FIGHTS]
    seats = expedition.seats.in_bulk([fight[FIGHT_SEAT] for fight in fights])
    return all(
        (seat := seats.get(fight[FIGHT_SEAT])) is not None
        and seat.started_pools is None
        for fight in fights
    )
