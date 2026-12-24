"""Initiative on the dashboard's combat table (issue #427).

Each turn every fighter who can act rolls for their place in the turn's
movement order (``turn-sequence.md``: 1d6 plus their adjDEX on the attribute
ladder, less what their wounds take off a roll, rerolled every turn; the
higher total moves first, a tie to the higher adjDEX, then to the list
written before the fight). Nothing of that is written here: the fighters are
seated on a scratch table and the engine's own ``TurnRunner
.phase_initiative`` rolls and orders them, with the site's roller.

The list written before the fight, which breaks the last tie, is the order
the combat panel lists its fighters in: the party in the roster's order,
then the figures in the order they stood. It is each fighter's id on the
scratch table, which is what the engine breaks that tie on.

What is kept is the turn it was rolled for and each fighter's die and total
in the engine's order (:data:`ROLLED_FOR`, :data:`ORDER`), on
``Expedition.initiative``. For any other turn it is no roll.

Initiative orders the moves. The blows are struck in the Actions order,
adjDEX high to low, which nobody rolls for (Spencer's ruling of 2026-12-24:
the actor list runs in that order, each fighter's initiative beside them).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tarmar_engine import hexes
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState, CombatantState

from battle.profiles import tarmar_engine_profile
from common.rolling import Roller, RollRecord

from .models import Expedition, Seat
from .seating import NotSeated, seat_name, seat_ref, seated
from .wording import words

#: The keys of ``Expedition.initiative``: the turn it was rolled for, and
#: each fighter's roll in the engine's order.
ROLLED_FOR = "turn"
ORDER = "order"
#: The keys of one fighter's roll: who (as the page names them), their name
#: when it was rolled, the die and the total.
REF = "ref"
NAME = "name"
FACE = "face"
TOTAL = "total"
#: The keys of an initiative line's payload: the turn's initiative before
#: the roll and after it, which an undo puts back, and every die the engine
#: thrown for it.
PAYLOAD_BEFORE = "initiative_before"
PAYLOAD_AFTER = "initiative_after"
PAYLOAD_ROLLS = "rolls"
#: The engine's kind of event for the line that opens a phase, which the
#: log leaves out: the line above the rolls already says what they are.
PHASE_EVENT = "phase"
#: And for a roll.
ROLL_EVENT = "roll"
#: How far apart the fighters stand on the scratch table, in hexes: more
#: than the widest footprint the engine has, so none overlaps another.
#: Initiative reads no position.
SPACING = 8


@dataclass(frozen=True)
class Rolled:
    """Initiative as the engine rolled it for one turn.

    Attributes:
        kept: What ``Expedition.initiative`` keeps of it.
        lines: The engine's own lines for the dice thrown now and the order.
        rolls: Every die thrown now, in the order the engine asked for them.
        joined: The names of those who rolled now for a turn others had
            rolled for already; empty for a roll of the whole table.
    """

    kept: dict[str, Any]
    lines: list[str]
    rolls: list[RollRecord]
    joined: list[str]

    @property
    def names(self) -> list[str]:
        """The fighters in the order they move."""
        return [entry[NAME] for entry in self.kept[ORDER]]


class _KeptTotals:
    """What answers the engine's initiative rolls: for a fighter who rolled
    already this turn, their die and total as they were kept; for anyone
    else, a die of the roller under it.

    The engine asks for one roll a fighter, in the order its table holds
    them, so the answers are handed over in that order. A kept total is
    answered whole, whatever the fighter's modifier is now: they rolled once
    for the turn, and the engine orders them by that total.
    """

    def __init__(self, roller: Roller, kept: Sequence[dict[str, Any] | None]) -> None:
        self._roller = roller
        self._kept = list(kept)
        #: Every answer, kept or thrown, in order.
        self.records: list[RollRecord] = []
        #: The dice thrown now.
        self.thrown: list[RollRecord] = []

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Answer one of the engine's rolls."""
        kept = self._kept.pop(0)
        if kept is None:
            record = self._roller.roll(
                specification,
                purpose=purpose,
                modifier=modifier,
                target_number=target_number,
                outcome=outcome,
            )
            self.thrown.append(record)
        else:
            # The die as it fell, and what was added to it then: the total
            # stands, whatever the fighter would add now.
            face, total = kept[FACE], kept[TOTAL]
            record = RollRecord(
                purpose=purpose,
                specification=specification.strip().lower(),
                faces=(face,),
                modifier=total - face,
                total=total,
                target_number=target_number,
                outcome=outcome,
            )
        self.records.append(record)
        return record


def _laid(seats: Sequence[Seat]) -> tuple[list[CombatantState], dict[int, Seat]]:
    """The fighters at the table who can be seated, apart on a scratch
    table, with each one's seat by their id there."""
    figures: list[CombatantState] = []
    by_id: dict[int, Seat] = {}
    for seat in seats:
        try:
            figure = seated(seat, len(figures) + 1)
        except NotSeated:
            continue
        figure.position = (len(figures) * SPACING, 0)
        by_id[figure.combatant_id] = seat
        figures.append(figure)
    return figures, by_id


def roll(
    seats: Sequence[Seat],
    turn: int,
    roller: Roller,
    rolled_already: Sequence[dict[str, Any]] = (),
) -> Rolled | None:
    """Roll initiative for one turn, by the engine's own rule.

    Args:
        seats: Every fighter at the table, in the list written before the
            fight; a seat never saved will do. One who cannot be seated (a
            character deleted or unfinished) does not roll, and nor, by the
            engine's rule, does one who is dead or unconscious.
        turn: The turn it is rolled for.
        roller: What throws the dice: the site's own, or one a test names.
        rolled_already: The turn's initiative as kept, when some have rolled
            for it already and others have joined the table since. Each who
            rolled keeps their die and total, matched by who they are; only
            those who joined throw, and the engine orders everyone. One who
            rolled and cannot act now drops out of the order, as the engine
            orders only those who can.

    Returns:
        What was rolled, or ``None`` when nobody at the table can act, or
        nobody who can has yet to roll.
    """
    figures, by_id = _laid(seats)
    known = {entry[REF]: entry for entry in rolled_already}
    active = [figure for figure in figures if figure.active]
    answers = [known.get(seat_ref(by_id[figure.combatant_id])) for figure in active]
    if all(answer is not None for answer in answers):
        return None
    reach = max(
        hexes.distance((0, 0), cell) for figure in figures for cell in figure.footprint
    )
    state = BattleState(arena_radius=reach + SPACING, combatants=figures)
    dice = _KeptTotals(roller, answers)
    told: list[dict[str, Any]] = []
    runner = TurnRunner(state, dice, told.append, tarmar_engine_profile())
    order = runner.phase_initiative()
    # The engine rolls for its active figures in the order the table holds
    # them, one roll each.
    records = dict(
        zip((figure.combatant_id for figure in active), dice.records, strict=True)
    )
    kept_by_id = dict(
        zip((figure.combatant_id for figure in active), answers, strict=True)
    )

    def entry(figure: CombatantState) -> dict[str, Any]:
        seat = by_id[figure.combatant_id]
        was = kept_by_id[figure.combatant_id]
        if was is not None:
            return {**was, NAME: seat_name(seat)}
        record = records[figure.combatant_id]
        return {
            REF: seat_ref(seat),
            NAME: seat_name(seat),
            FACE: record.faces[0],
            TOTAL: record.total,
        }

    # The engine's roll lines, one a fighter in the same order: those for a
    # total kept are left out, since nothing was thrown for it now.
    roll_lines = iter(kept_by_id[figure.combatant_id] is None for figure in active)
    lines = [
        event["message"]
        for event in told
        if event["event_type"] != PHASE_EVENT
        and (event["event_type"] != ROLL_EVENT or next(roll_lines))
    ]
    return Rolled(
        kept={ROLLED_FOR: turn, ORDER: [entry(figure) for figure in order]},
        lines=lines,
        rolls=dice.thrown,
        joined=(
            [
                seat_name(by_id[figure.combatant_id])
                for figure in active
                if kept_by_id[figure.combatant_id] is None
            ]
            if known
            else []
        ),
    )


def joined(
    seats: Sequence[Seat], rolled_already: Sequence[dict[str, Any]]
) -> list[Seat]:
    """Those at the table who can act and have not rolled for the turn: a
    figure stood, or a member added, since the turn's initiative was rolled."""
    figures, by_id = _laid(seats)
    known = {entry[REF] for entry in rolled_already}
    return [
        by_id[figure.combatant_id]
        for figure in figures
        if figure.active and seat_ref(by_id[figure.combatant_id]) not in known
    ]


def of_turn(expedition: Expedition) -> list[dict[str, Any]] | None:
    """The initiative rolled for the turn the table is in, in the engine's
    order; ``None`` when none has been rolled for it."""
    kept = expedition.initiative or {}
    if kept.get(ROLLED_FOR) != expedition.turn or ORDER not in kept:
        return None
    return list(kept[ORDER])


@dataclass(frozen=True)
class InitiativeEntry:
    """One fighter's place in the turn's movement order, as the panel shows it.

    Attributes:
        ref: How the page names them.
        name: Their name now.
        total: What they rolled, all told.
        words: The two together, in the panel's words.
    """

    ref: str
    name: str
    total: int
    words: str


@dataclass(frozen=True)
class InitiativeReading:
    """The turn's initiative as the panel shows it.

    Attributes:
        rolled: Whether it has been rolled for the turn the table is in.
        entries: Each fighter still at the table who rolled, in the order
            they move. A fighter who has left since is passed over.
        joined: The names of those at the table who can act and have not
            rolled for the turn: everyone who can act, when it has not been
            rolled; when it has, those who joined since. They may roll now.
    """

    rolled: bool
    entries: tuple[InitiativeEntry, ...] = ()
    joined: tuple[str, ...] = ()

    def total_of(self, ref: str) -> int | None:
        """What a fighter rolled this turn, or ``None`` if they did not."""
        return next((entry.total for entry in self.entries if entry.ref == ref), None)


def reading(expedition: Expedition, seats: Sequence[Seat]) -> InitiativeReading:
    """The turn's initiative for the panel, the names read from the seats of
    those at the table now."""
    order = of_turn(expedition)
    if order is None:
        return InitiativeReading(
            rolled=False, joined=tuple(seat_name(seat) for seat in joined(seats, ()))
        )
    said = words().combat_panel
    here = {seat_ref(seat): seat_name(seat) for seat in seats}
    return InitiativeReading(
        rolled=True,
        entries=tuple(
            InitiativeEntry(
                ref=entry[REF],
                name=here[entry[REF]],
                total=entry[TOTAL],
                words=said.initiative_entry.format(
                    name=here[entry[REF]], total=entry[TOTAL]
                ),
            )
            for entry in order
            if entry[REF] in here
        ),
        joined=tuple(seat_name(seat) for seat in joined(seats, order)),
    )
