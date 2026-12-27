"""The lines that lead to the survival saves waiting to be accepted (#561).

The saves stand at the top of the dashboard, out of sight of most of the
controls that can make one due. So a line that names who owes one, linked to
them, stands at each of those places (:data:`WAITING_PLACES`), and one on each
fighter's own card leads to theirs.

Every line has an element of its own, named by its place, and an answer that
draws the saves draws every line, whether or not the panel or the card around
it is drawn (``expeditions.views``'s ``_rendered``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .due import RollSet
from .wording import words

#: Where a line names everybody who owes one: under "+1 day", under Next turn,
#: beside the last blow on the workbench, and over Undo. Each is written in the
#: template that has it (``saves_waiting_at``).
WAITING_PLACES = ("days", "turn", "workbench", "undo")

#: The line itself, drawn into its element with the page and by each answer.
WAITING_TEMPLATE = "expeditions/_saves_waiting.html"
#: The id of the saves' own set on the page, which each row's id begins with
#: (``_saves_panel.html``).
SAVES_ROLLS_ID = "expedition-saves-rolls"


@dataclass(frozen=True)
class SavesWaiting:
    """The line at one place.

    Attributes:
        leads_to: The id of what it links to: all the saves, or, from a
            fighter's own card, their own.
        words: What it says.
    """

    leads_to: str
    words: str


def waiting_at(context: Mapping[str, Any] | Any, place: str) -> dict[str, Any]:
    """What ``_saves_waiting.html`` and the element around it take at one place.

    Args:
        context: The dashboard's context
            (:func:`expeditions.views.dashboard_context`).
        place: One of :data:`WAITING_PLACES`, or how the page names the fighter
            whose card it is (:func:`expeditions.seating.seat_ref`).
    """
    return {
        "place": place,
        "waiting": _line(context["bench_drawn"]().saves, place),
    }


def _line(saves: RollSet | None, place: str) -> SavesWaiting | None:
    """The line at one place; ``None`` when nobody it speaks of owes a save."""
    if saves is None:
        return None
    said = words().roll
    if place in WAITING_PLACES:
        return SavesWaiting(
            SAVES_ROLLS_ID, said.saves_waiting_link.format(names=saves.names)
        )
    own = saves.of(place)
    if own is None:
        return None
    return SavesWaiting(
        f"{SAVES_ROLLS_ID}-{own.row}", said.save_waiting_link.format(name=own.name)
    )
