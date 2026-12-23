"""An expedition's log: writing a line, and reading the newest (issue #427).

Every change the dashboard makes writes one :class:`ExpeditionEvent`, in the
transaction that made the change, so the log never lags what the panels show.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Max

from .models import (
    EVENT_KINDS,
    KIND_SENTENCE_TABLES,
    UNDOABLE_KINDS,
    Expedition,
    ExpeditionEvent,
)
from .wording import words

#: The wording file's table of the log's sentences (``ExpeditionsWording.log``).
LOG_TABLE = "log"
#: How many of the newest lines the dashboard's log shows.
LOG_LINES_SHOWN = 50

#: How many times a line is offered a sequence number before the write gives
#: up. A writer loses a number only to another writer that took it, so each
#: further try is against a log one line longer.
SEQUENCE_ATTEMPTS = 5


def last_sequence(expedition: Expedition) -> int:
    """The highest sequence number in the expedition's log; 0 for none."""
    return expedition.events.aggregate(last=Max("sequence"))["last"] or 0


def kind_sentence(kind: str) -> str:
    """The configured sentence a line of ``kind`` is written in: ``[log]``'s
    of the kind's name, or the one in the table
    :data:`~expeditions.models.KIND_SENTENCE_TABLES` names for it."""
    table = KIND_SENTENCE_TABLES.get(kind, LOG_TABLE)
    return getattr(getattr(words(), table), kind)


def record_event(
    expedition: Expedition,
    kind: str,
    *,
    actor: Any,
    payload: dict[str, Any] | None = None,
    lines: Sequence[str] = (),
    final: bool = False,
    **fields: object,
) -> ExpeditionEvent:
    """Write one line to the expedition's log.

    The line's words are ``config/expeditions.toml``'s ``[log]`` sentence of
    the kind's own name (:func:`kind_sentence`), filled with ``fields``.

    The sequence number is the last one plus one. Callers hold the
    expedition's row locked, which keeps two writers apart on a database that
    locks rows; where it does not, or a caller forgot, the unique constraint
    refuses the second writer's number and it takes the next, so two posts at
    once both land, on different numbers.

    Args:
        expedition: The expedition, its row locked by the caller.
        kind: One of :data:`expeditions.models.EVENT_KINDS`.
        actor: The account that made the change.
        payload: What changed, field by field, for a later undo.
        lines: What the log shows under the line, each as the server wrote
            it: the rolls that led to an encounter, a figure's new numbers.
        final: True for a line of a kind that can be undone which this once
            cannot: a survival save that was failed, which is a death.
        **fields: What fills the kind's sentence.

    Returns:
        The saved event.

    Raises:
        ValueError: ``kind`` is not one of the log's kinds.
        IntegrityError: No free sequence number was found in
            :data:`SEQUENCE_ATTEMPTS` tries.
    """
    if kind not in EVENT_KINDS:
        raise ValueError(f"Unknown event kind: {kind}")
    message = kind_sentence(kind).format(**fields)
    refused: IntegrityError | None = None
    for _attempt in range(SEQUENCE_ATTEMPTS):
        try:
            # A savepoint, so a refused number does not poison the caller's
            # transaction.
            with transaction.atomic():
                return ExpeditionEvent.objects.create(
                    expedition=expedition,
                    sequence=last_sequence(expedition) + 1,
                    kind=kind,
                    message=message,
                    lines=list(lines),
                    payload=payload or {},
                    undoable=kind in UNDOABLE_KINDS and not final,
                    created_by=actor,
                )
        except IntegrityError as taken:
            refused = taken
    assert refused is not None
    raise refused


@dataclass(frozen=True)
class LogPage:
    """The newest lines of a log, and how many it holds in all.

    Attributes:
        events: The newest lines, newest first.
        total: Every line the log holds.
    """

    events: list[ExpeditionEvent]
    total: int

    @property
    def shown_line(self) -> str:
        """What the log says when it holds more than it shows, else ``""``."""
        if self.total <= len(self.events):
            return ""
        return words().log.shown.format(shown=len(self.events), total=self.total)


def newest_events(expedition: Expedition) -> LogPage:
    """The newest :data:`LOG_LINES_SHOWN` lines of the log, newest first."""
    events = list(
        expedition.events.select_related("created_by").order_by(
            f"-{ExpeditionEvent.SEQUENCE}"
        )[:LOG_LINES_SHOWN]
    )
    return LogPage(events=events, total=expedition.events.count())
