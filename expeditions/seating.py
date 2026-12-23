"""Seating a figure for the dashboard's combat table (issue #427).

Every number the combat panel shows is the hex board's own: a figure is
seated by the board's seat functions (``battle.services.snapshot_character``
for a character, ``battle.adaptation.snapshot_beast`` for a monster, fed its
own stat block), and this module is the only place the dashboard does it.

The board seats a fighter for a fight that is beginning. The dashboard seats
one from its record at any moment, so four things the board has no need of
are set right here, each read from the record or asked of the engine, and
none a rule of this module's:

* a monster's wounds, which its figure keeps as the loss;
* a character dead on the record, whom the board's seat leaves alive;
* a figure whose pools the engine's own reactions call emptied, which is
  unconscious and down, where the board's seat for a beast is always
  conscious and for a character always standing;
* what the table alone knows of the figure (:data:`TABLE_STATE_FIELDS`),
  applied last.

A character that has been soft-deleted is not seated at all.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tarmar_engine.state import CombatantState

from battle.adaptation import snapshot_beast
from battle.profiles import tarmar_engine_profile
from battle.services import snapshot_character
from bestiary.models import Beast
from characters.magic import battle_loadout
from characters.models import Character

from .figures import STAT_FIELDS
from .models import ExpeditionFigure, Seat

#: What a seat may keep of the table's own state, by the engine's field
#: names (``tarmar_engine.state.CombatantState``): the two stances, being
#: down, and the penalty a fumble leaves on the next action. Each is a flag.
DEFENDING = "defending"
DODGING = "dodging"
PRONE = "prone"
OFF_BALANCE = "off_balance"
TABLE_STATE_FIELDS: tuple[str, ...] = (DEFENDING, DODGING, PRONE, OFF_BALANCE)


class NotSeated(LookupError):
    """A seat whose fighter cannot be put at the table: a member or a person
    whose character has been deleted, or is not yet complete."""


def _beast_of(figure: ExpeditionFigure) -> Beast:
    """An unsaved beast holding a monster's own stat block, for the board's
    seat function, which reads attributes and never a primary key."""
    stats = figure.stats
    assert stats is not None, "a person is seated from their character"
    return Beast(name=figure.species, **{name: stats[name] for name in STAT_FIELDS})


def _seat_character(
    character: Character | None, combatant_id: int, name: str
) -> CombatantState:
    """A character seated as the board seats one, dead if the record says so.

    Raises:
        NotSeated: There is no such character any more, or it is incomplete.
    """
    if character is None or character.is_deleted or not character.is_complete:
        raise NotSeated(name)
    loadout = battle_loadout(character)
    seated = snapshot_character(
        character,
        combatant_id,
        display_name=name,
        archetype="",
        spells=loadout.spells,
        mana=loadout.mana,
    )
    seated.alive = character.is_alive
    return seated


def _seat_monster(figure: ExpeditionFigure, combatant_id: int) -> CombatantState:
    """A monster seated from its own stat block, as hurt as its figure says."""
    seated = snapshot_beast(
        _beast_of(figure), combatant_id, figure.display_name, (0, 0), 0
    )
    seated.fatigue = figure.current_fatigue
    seated.body = figure.current_body
    return seated


def apply_table_state(seated: CombatantState, table_state: Mapping[str, Any]) -> None:
    """Set on a seated figure what the table alone knows of it.

    Only :data:`TABLE_STATE_FIELDS` are read, each as a flag; anything else
    a row holds is passed over.
    """
    for name in TABLE_STATE_FIELDS:
        if name in table_state:
            setattr(seated, name, bool(table_state[name]))


def seat_name(seat: Seat) -> str:
    """What the table calls a seat's fighter: a member's own name, or a
    figure's name on the dashboard."""
    if seat.figure is not None:
        return seat.figure.display_name
    assert seat.member is not None
    return seat.member.name


def seated(seat: Seat, combatant_id: int) -> CombatantState:
    """A seat's fighter as the engine holds one, read from the records now.

    Args:
        seat: The seat; one never saved will do, for a fighter who has none.
        combatant_id: The id the figure has on the table it is seated for.

    Raises:
        NotSeated: The fighter's character is gone or incomplete.
    """
    name = seat_name(seat)
    if seat.figure is not None and seat.figure.is_monster:
        figure = _seat_monster(seat.figure, combatant_id)
    else:
        character = seat.figure.character if seat.figure is not None else seat.member
        figure = _seat_character(character, combatant_id, name)
    # A figure the engine's own reactions call emptied is unconscious, and an
    # unconscious figure is down, as the engine leaves one it fells.
    if figure.alive and tarmar_engine_profile().reactions.emptied_pools(figure):
        figure.conscious = False
    apply_table_state(figure, seat.table_state)
    if not figure.active:
        figure.prone = True
        figure.defending = figure.dodging = False
    return figure


def kept_after(seated_figure: CombatantState) -> dict[str, bool]:
    """What a seat keeps of a figure as the engine has it: each of
    :data:`TABLE_STATE_FIELDS` that is set, and nothing that is not."""
    return {name: True for name in TABLE_STATE_FIELDS if getattr(seated_figure, name)}
