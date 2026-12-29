"""What a fighter may do on the combat workbench without taking an action
(issue #597).

Every option on the workbench but these is one of the engine's own and takes
the fighter's action for the turn. These four take none, so the engine's menu
has none of them:

* **Stop defending** and **Stop dodging** let go of a stance held. The action
  the stance took stays spent: only Undo gives that back.
* **Goes down** and **Ready to shoot again** are the Game Master's call, over
  the rules. The second loads the weapon in hand and gives back a spent last
  shot, as the engine readies a figure. A weapon thrown and lying at another
  figure's feet stays where it lies: going to it is played at the table.

Each is offered only while it would do something, whether or not the fighter
has acted, and is chosen and accepted as any option is
(:mod:`expeditions.workbench`, :mod:`expeditions.action_due`). Each writes a
line of its own, which holds the seat's whole table state before and after, so
that one undo serves them all (:func:`expeditions.undo._undo_free_option`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from tarmar_engine.state import CombatantState

from .combat import (
    ATTACKER_ID,
    SETUP_SEATS,
    STANCE_CHANGED,
    STANCE_OF_ITS_OWN,
    STANCE_SEAT,
    STANCE_TABLE_STATE,
    STANCE_TAKEN,
    STANCE_TAKES_ACTION,
)
from .events import record_event
from .models import KIND_READIED, KIND_STANCE, Expedition, ExpeditionEvent, Seat
from .seating import (
    DEFENDING,
    DODGING,
    PRONE,
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    character_of,
    keep_table_state,
    kept_after,
    seat_name,
    seat_ref,
    seated,
    stance_in,
)
from .services import PAYLOAD_CHARACTER
from .wording import words

#: What the workbench's form sends for each, where an option of the engine's
#: sends its letter (``Workbench.letter`` holds eight characters). None of the
#: engine's own has a hyphen.
STOP_DEFENDING = "stop-def"
STOP_DODGING = "stop-dod"
GOES_DOWN = "gm-down"
READY_AGAIN = "gm-ready"

#: The stance each of the first three changes, and whether it takes it.
_STANCE_CHANGES: dict[str, tuple[str, bool]] = {
    STOP_DEFENDING: (DEFENDING, False),
    STOP_DODGING: (DODGING, False),
    GOES_DOWN: (PRONE, True),
}


@dataclass(frozen=True)
class FreeOption:
    """One of them, as the workbench lists it.

    Attributes:
        code: What a choice of it sends, and what it is wherever the fighter
            stands.
        name: What the page calls it.
        details: What is said of it under its name.
        is_the_game_masters: Whether it is the Game Master's call, which the
            page sets apart from the fighter's own options.
    """

    code: str
    name: str
    details: str
    is_the_game_masters: bool = False


def offered(figure: CombatantState) -> tuple[FreeOption, ...]:
    """Those that would do something for a fighter now; none for one who is
    dead or unconscious.

    Args:
        figure: The fighter, seated.
    """
    if not figure.active:
        return ()
    said = words().free_options
    options = []
    if figure.defending:
        options.append(
            FreeOption(
                STOP_DEFENDING, said.stop_defending_name, said.stop_defending_details
            )
        )
    if figure.dodging:
        options.append(
            FreeOption(STOP_DODGING, said.stop_dodging_name, said.stop_dodging_details)
        )
    if not figure.prone:
        options.append(
            FreeOption(GOES_DOWN, said.goes_down_name, said.goes_down_details, True)
        )
    readies = [
        *([said.ready_loads] if figure.weapon.reload_turns_left > 0 else []),
        *([said.ready_last_shot] if figure.last_shot_spent else []),
    ]
    if readies:
        options.append(
            FreeOption(READY_AGAIN, said.ready_name, " ".join(readies), True)
        )
    return tuple(options)


def play(figure: CombatantState, code: str) -> None:
    """Do one of them to a seated figure, which is changed in place."""
    if code == READY_AGAIN:
        figure.weapon = replace(figure.weapon, reload_turns_left=0)
        figure.last_shot_spent = False
        return
    stance, taken = _STANCE_CHANGES[code]
    setattr(figure, stance, taken)


def take(
    expedition: Expedition, game_master: Any, seat: Seat, code: str
) -> ExpeditionEvent:
    """Do one of them at the table, and write its line. Called in the
    expedition's lock, with an option the workbench offers.

    Args:
        expedition: The expedition, its row locked.
        game_master: The account making the change.
        seat: The fighter's seat, which is saved if it never was; the line
            keeps that for its undo.
        code: Which.

    Returns:
        The line. The keys beside the state before and after it are those a
        stance's line has always had, which this page's order of the turn
        reads, and the release before this one its undo.
    """
    is_new = seat.pk is None
    if is_new:
        seat.save()
    figure = seated(seat, ATTACKER_ID)
    play(figure, code)
    before = seat.table_state
    fresh = seated(seat, ATTACKER_ID, with_table_state=False)
    keep_table_state(seat, kept_after(figure, fresh))
    character = character_of(seat)
    payload: dict[str, Any] = {
        SEAT_ID: seat.pk,
        TABLE_STATE_BEFORE: before,
        TABLE_STATE_AFTER: seat.table_state,
        SETUP_SEATS: [seat.pk] if is_new else [],
        PAYLOAD_CHARACTER: None if character is None else character.pk,
        STANCE_TAKES_ACTION: False,
        STANCE_SEAT: seat_ref(seat),
    }
    name = seat_name(seat)
    if code == READY_AGAIN:
        return record_event(
            expedition, KIND_READIED, actor=game_master, payload=payload, name=name
        )
    stance, taken = _STANCE_CHANGES[code]
    payload |= {
        STANCE_TABLE_STATE: seat.table_state,
        STANCE_CHANGED: stance,
        STANCE_TAKEN: taken,
        STANCE_OF_ITS_OWN: stance_in(before),
    }
    said = words().combat_panel
    return record_event(
        expedition,
        KIND_STANCE,
        actor=game_master,
        payload=payload,
        name=name,
        stance={
            STOP_DEFENDING: said.log_not_defending,
            STOP_DODGING: said.log_not_dodging,
            GOES_DOWN: said.log_down,
        }[code],
    )
