"""A log line as the log shows it: one summary, its detail under it
(tarmar-studio #521).

An action's line is stored as it was written when it happened (its sentence
names the engine's option, ``ATTACK``, and under it come the engine's own
lines, the dice and the engine's summary of the blow side by side). Shown so,
one blow read as two. So the log draws it from what the line keeps: the
engine's summary of the action is the heading, in the log's configured
sentence, and every other line of the engine's (the dice, the damage, what a
fumble did) is the detail under it, the summary not printed twice.

This is done when the line is drawn, from the payload every action's line
has kept since the dashboard first resolved one, so the lines already
written, and still standing on live expeditions, read the same way; nothing
stored is rewritten. A line whose payload does not hold what is needed is
shown as it was stored.

A setting of a blow's damage by hand keeps its own sentence as the heading,
and under it the blow played again is drawn as an action's line is: its
summary, with its dice under that.

Wherever else a line is named (what Undo would take back, the line an undo
writes, what the page's live status says) it is named by its heading, and
the combat workbench draws what an action would do, and did, the same way
(:func:`played_entry`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from battle.models import BattleEvent

from .models import KIND_ACTION, KIND_DAMAGE_SET, ExpeditionEvent
from .resolve import PAYLOAD_ENGINE, ROLL_STATED, ROLLS
from .table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE, ENGINE_PAYLOAD
from .wording import words

#: The engine's summary of what a figure did is its event of the kind
#: ``BattleEvent.ACTION``: an attack's outcome, a weapon readied or picked up.
#: The engine's summary of an attack restates the dice it faced, which the
#: roll line under it already shows: this clause, filled from the summary's
#: own payload, is left out of the heading (``TurnRunner.resolve_attack``).
ENGINE_DICE_CLAUSE = " (d20 {bonus:+d} vs TN {target_number})"
ENGINE_BONUS = "to_hit_bonus"
ENGINE_TARGET_NUMBER = "target_number"


@dataclass(frozen=True)
class Detail:
    """One line under a log line's heading, and any lines under it."""

    text: str
    under: tuple[str, ...] = ()


@dataclass(frozen=True)
class LogEntry:
    """A log line as the log draws it.

    Attributes:
        heading: What happened, in one line.
        details: What is under it, one level in.
    """

    heading: str
    details: tuple[Detail, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _Blow:
    """An action's lines split into its summary, the engine's other lines,
    and the site's own after them."""

    summary: str
    played: tuple[str, ...]
    after: tuple[str, ...]


def _is_whole_number(value: object) -> bool:
    """Whether a value is a whole number, as the engine writes one (a bool
    is not, though Python counts it an int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _plain(told: Mapping[str, Any]) -> str | None:
    """The engine's summary of an action, without the dice it restates; or
    ``None`` when what it keeps is not what the engine writes (a message
    that is not text, numbers that are not whole numbers), and the line is
    then drawn as it was stored."""
    message = told.get(ENGINE_MESSAGE)
    numbers = told.get(ENGINE_PAYLOAD) or {}
    if not isinstance(message, str) or not isinstance(numbers, Mapping):
        return None
    if ENGINE_BONUS not in numbers and ENGINE_TARGET_NUMBER not in numbers:
        return message
    bonus = numbers.get(ENGINE_BONUS)
    target_number = numbers.get(ENGINE_TARGET_NUMBER)
    if not (_is_whole_number(bonus) and _is_whole_number(target_number)):
        return None
    clause = ENGINE_DICE_CLAUSE.format(bonus=bonus, target_number=target_number)
    return message.replace(clause, "", 1)


def _blow(told: object, lines: Sequence[str], *, stated: bool) -> _Blow | None:
    """An action's lines as its summary and the rest, or ``None`` when the
    engine's events kept with them do not say which line is the summary.

    The lines are the engine's events' own, one an event in the engine's
    order (``expeditions.resolve.engine_lines``), with any of the site's
    after them. The summary is each event of the engine's that sums up what
    the figure did (a quick archer's two shots are two, joined); an option
    the engine answers with one event alone (Defend) has that one as its
    summary. ``stated`` is whether any of its dice were stated at the table.
    """
    if (
        not isinstance(told, list)
        or not told
        or not all(isinstance(event, Mapping) for event in told)
        or len(lines) < len(told)
    ):
        return None
    places = [
        place
        for place, event in enumerate(told)
        if event.get(ENGINE_EVENT_TYPE) == BattleEvent.ACTION
    ]
    if not places and len(told) == 1:
        places = [0]
    # A summary is never a roll, so the line kept for it is the engine's own
    # word for word; one that is not means the lines are not the engine's.
    if not places or any(
        lines[place] != told[place].get(ENGINE_MESSAGE) for place in places
    ):
        return None
    summaries = [_plain(told[place]) for place in places]
    if any(summary is None for summary in summaries):
        return None
    log = words().log
    return _Blow(
        summary=log.action_summary.format(
            summary=log.action_summary_joiner.join(
                summary for summary in summaries if summary is not None
            ),
            stated=log.action_stated if stated else "",
        ),
        played=tuple(
            line for place, line in enumerate(lines[: len(told)]) if place not in places
        ),
        after=tuple(lines[len(told) :]),
    )


def _flat(lines: Sequence[str]) -> tuple[Detail, ...]:
    """Lines under a heading, none with lines of its own."""
    return tuple(Detail(line) for line in lines)


def _summed(blow: _Blow) -> LogEntry:
    """An action drawn as its summary, everything else under it."""
    return LogEntry(heading=blow.summary, details=_flat((*blow.played, *blow.after)))


def played_entry(
    told: Sequence[Mapping[str, Any]], lines: Sequence[str], *, stated: bool
) -> LogEntry:
    """What an action does, drawn as its log line will be: the summary as
    the heading, the rest under it; for the combat workbench's outcome,
    before the line is written. When the engine's events do not say which
    line is the summary, the heading is empty and the lines are under it as
    they are."""
    blow = _blow(list(told), lines, stated=stated)
    if blow is None:
        return LogEntry(heading="", details=_flat(lines))
    return _summed(blow)


def entry_of(event: ExpeditionEvent) -> LogEntry:
    """How the log draws a line: an action's as its summary with the dice
    under it, a setting of a blow's damage with the blow so drawn under it,
    any other as it was written."""
    lines = list(event.lines)
    as_written = LogEntry(heading=event.message, details=_flat(lines))
    if event.kind not in (KIND_ACTION, KIND_DAMAGE_SET):
        return as_written
    rolls = event.payload.get(ROLLS)
    stated = isinstance(rolls, list) and any(
        isinstance(roll, Mapping) and roll.get(ROLL_STATED) for roll in rolls
    )
    blow = _blow(event.payload.get(PAYLOAD_ENGINE), lines, stated=stated)
    if blow is None:
        return as_written
    if event.kind == KIND_ACTION:
        return _summed(blow)
    # A setting's own line after the engine's says which of the blow's dice
    # it set aside: under the setting, beside the blow.
    return LogEntry(
        heading=event.message,
        details=(Detail(blow.summary, under=blow.played), *_flat(blow.after)),
    )


def heading_of(event: ExpeditionEvent) -> str:
    """How a line is named wherever it is quoted (Undo, the line an undo
    writes, a confirmation, the page's live status): by the heading the log
    draws it with, so no kind of line is named one way there and another in
    the log."""
    return entry_of(event).heading
