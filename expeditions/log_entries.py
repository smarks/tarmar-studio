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
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .models import KIND_ACTION, KIND_DAMAGE_SET, ExpeditionEvent
from .resolve import PAYLOAD_ENGINE, ROLL_STATED, ROLLS
from .table import ENGINE_PAYLOAD
from .wording import words

#: The engine's event that sums up what a figure did (``TurnRunner.emit``'s
#: ``event_type``): an attack's outcome, a weapon readied or picked up.
SUMMARY_EVENT = "action"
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


def _plain(told: Mapping[str, Any]) -> str:
    """The engine's summary of an action, without the dice it restates."""
    message = str(told["message"])
    numbers = told.get(ENGINE_PAYLOAD) or {}
    if ENGINE_BONUS in numbers and ENGINE_TARGET_NUMBER in numbers:
        clause = ENGINE_DICE_CLAUSE.format(
            bonus=numbers[ENGINE_BONUS], target_number=numbers[ENGINE_TARGET_NUMBER]
        )
        message = message.replace(clause, "", 1)
    return message


def _stated(payload: Mapping[str, Any]) -> str:
    """The words that end a summary whose dice were stated at the table."""
    rolls = payload.get(ROLLS) or []
    stated = any(roll.get(ROLL_STATED) for roll in rolls)
    return words().log.action_stated if stated else ""


def _blow(payload: Mapping[str, Any], lines: Sequence[str]) -> _Blow | None:
    """An action's lines as its summary and the rest, or ``None`` when its
    payload does not say which line is the summary.

    The lines are the engine's events' own, one an event in the engine's
    order (``expeditions.resolve.engine_lines``), with any of the site's
    after them. The summary is each event of the engine's that sums up what
    the figure did (a quick archer's two shots are two, joined); an option
    the engine answers with one event alone (Defend) has that one as its
    summary.
    """
    told = payload.get(PAYLOAD_ENGINE)
    if not isinstance(told, list) or not told or len(lines) < len(told):
        return None
    places = [
        place
        for place, event in enumerate(told)
        if event.get("event_type") == SUMMARY_EVENT
    ]
    if not places and len(told) == 1:
        places = [0]
    # A summary is never a roll, so the line kept for it is the engine's own
    # word for word; one that is not means the lines are not the engine's.
    if not places or any(
        lines[place] != told[place].get("message") for place in places
    ):
        return None
    log = words().log
    return _Blow(
        summary=log.action_summary.format(
            summary=log.action_summary_joiner.join(
                _plain(told[place]) for place in places
            ),
            stated=_stated(payload),
        ),
        played=tuple(
            line for place, line in enumerate(lines[: len(told)]) if place not in places
        ),
        after=tuple(lines[len(told) :]),
    )


def entry_of(event: ExpeditionEvent) -> LogEntry:
    """How the log draws a line: an action's as its summary with the dice
    under it, a setting of a blow's damage with the blow so drawn under it,
    any other as it was written."""
    lines = list(event.lines)
    as_written = LogEntry(
        heading=event.message, details=tuple(Detail(line) for line in lines)
    )
    if event.kind not in (KIND_ACTION, KIND_DAMAGE_SET):
        return as_written
    blow = _blow(event.payload, lines)
    if blow is None:
        return as_written
    if event.kind == KIND_ACTION:
        return LogEntry(
            heading=blow.summary,
            details=tuple(Detail(line) for line in (*blow.played, *blow.after)),
        )
    # A setting's own line after the engine's says which of the blow's dice
    # it set aside: under the setting, beside the blow.
    return LogEntry(
        heading=event.message,
        details=(
            Detail(blow.summary, under=blow.played),
            *(Detail(line) for line in blow.after),
        ),
    )
