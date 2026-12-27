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

A roll owed (:func:`owing`) is thrown and shown before it counts, and is
kept once it is accepted (:mod:`expeditions.due`, #561), one fighter's at a
time or all of them together (:func:`accepted`). Until every one is in, those
who have rolled are ordered among themselves by the engine, and the rest
follow them.

What is kept is the turn it was rolled for and each fighter's die and total
in the engine's order (:data:`ROLLED_FOR`, :data:`ORDER`), on
``Expedition.initiative``. For any other turn it is no roll.

The workbench's Select actor and Next actor follow the turn's movement order
once it is rolled (Spencer's direction of 2026-12-25, issue #517, replacing
his ruling of 2026-12-24 that they follow the Actions order): the order kept
here, which the log prints as the movement order (:func:`turn_order`).
Before it is rolled they follow the Actions order, adjDEX high to low
(:func:`actions_order`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from tarmar_engine import combat_math, hexes
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState, CombatantState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from common.rolling import Roller, RollRecord

from .dice import HeldDice, HeldDie, LowestFaces, Owed
from .models import Expedition, Seat
from .seating import NotSeated, fall_of, seat_name, seat_ref, seated
from .table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE
from .wording import words

#: The keys of ``Expedition.initiative``: the turn it was rolled for, and
#: each fighter's roll in the engine's order.
ROLLED_FOR = "turn"
ORDER = "order"
#: The keys of one fighter's roll: who (as the page names them), their name
#: when it was rolled, the dice the engine named, the die and the total.
REF = "ref"
NAME = "name"
DICE = "dice"
FACE = "face"
TOTAL = "total"
#: The band a total set by hand is held to: far past any the dice can give
#: (a 1d6 and an adjDEX step), so it is no rule, only what keeps a mistyped
#: figure off the page.
LOWEST_TOTAL = -99
HIGHEST_TOTAL = 99
#: How a press names back the fighters it showed as not rolled.
REF_JOINER = " "
#: Between a fighter and their total in the order's mark (:func:`mark`).
TOTAL_JOINER = ":"
#: The keys of an initiative line's payload: the turn's initiative before
#: the roll and after it, which an undo puts back, and every die the engine
#: thrown for it.
PAYLOAD_BEFORE = "initiative_before"
PAYLOAD_AFTER = "initiative_after"
PAYLOAD_ROLLS = "rolls"
#: How far apart the fighters stand on the scratch table, in hexes: more
#: than the widest footprint the engine has, so none overlaps another.
#: Initiative reads no position.
SPACING = 8


@dataclass(frozen=True)
class Rolled:
    """Initiative as the engine rolled it for one turn.

    Attributes:
        kept: What ``Expedition.initiative`` keeps of it.
        told: The engine's own events for the dice thrown now.
        rolls: Every die thrown now, in the order the engine asked for them.
        joined: The names of those who rolled now, when they are not
            everyone who rolls for the turn: others had rolled for it
            already, or have yet to. Empty for a roll of the whole table.
        fallen: Who is kept in the order though they have fallen since they
            rolled, as the page names them.
    """

    kept: dict[str, Any]
    told: list[dict[str, Any]]
    rolls: list[RollRecord]
    joined: list[str]
    fallen: frozenset[str] = frozenset()

    @property
    def lines(self) -> list[str]:
        """The engine's own lines for the dice thrown now."""
        return [event[ENGINE_MESSAGE] for event in self.told]

    @property
    def names(self) -> list[str]:
        """The fighters in the order they move: those kept in the order who
        have fallen since they rolled (:attr:`fallen`) move no more."""
        return [
            entry[NAME] for entry in self.kept[ORDER] if entry[REF] not in self.fallen
        ]


class _KeptTotals:
    """What answers the engine's initiative rolls: for a fighter who rolled
    already this turn, their die and total as they were kept; for anyone
    else, a die of the roller under it.

    The engine asks for one roll a fighter, in the order its table holds
    them, so the answers are handed over in that order. A kept total is
    answered whole, whatever the fighter's modifier is now: they rolled once
    for the turn, and the engine orders them by that total.
    """

    def __init__(
        self,
        roller: Roller | HeldDice | None,
        kept: Sequence[dict[str, Any] | None],
    ) -> None:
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
            assert self._roller is not None, "a die owed with no roller"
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


def _ordered(
    figures: list[CombatantState],
    by_id: dict[int, Seat],
    turn: int,
    roller: Roller | HeldDice | None,
    known: dict[str, dict[str, Any]],
) -> Rolled:
    """Run the engine's initiative phase over ``figures``: each fighter in
    ``known`` answered with the die and total kept for them, anyone else
    with a die of ``roller``, and every one ordered by the engine."""
    active = [figure for figure in figures if figure.active]
    answers = [known.get(seat_ref(by_id[figure.combatant_id])) for figure in active]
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
    ids = [figure.combatant_id for figure in active]
    records = dict(zip(ids, dice.records, strict=True))
    kept_by_id = dict(zip(ids, answers, strict=True))

    def entry(figure: CombatantState) -> dict[str, Any]:
        seat = by_id[figure.combatant_id]
        was = kept_by_id[figure.combatant_id]
        if was is not None:
            return {**was, NAME: seat_name(seat)}
        record = records[figure.combatant_id]
        return {
            REF: seat_ref(seat),
            NAME: seat_name(seat),
            DICE: record.specification,
            FACE: record.faces[0],
            TOTAL: record.total,
        }

    # The engine's roll lines, one a fighter in the same order: those for a
    # total kept are left out, since nothing was thrown for it now. Its other
    # lines are left out too: the one that opens the phase, since the line
    # above the rolls already says what they are, and the order, which that
    # line gives (tarmar-studio #521).
    thrown_now = iter(kept_by_id[identity] is None for identity in ids)
    thrown = [
        event
        for event in told
        if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL and next(thrown_now)
    ]
    return Rolled(
        kept={ROLLED_FOR: turn, ORDER: [entry(figure) for figure in order]},
        told=thrown,
        rolls=dice.thrown,
        joined=(
            [
                seat_name(by_id[identity])
                for identity in ids
                if kept_by_id[identity] is None
            ]
            if known
            else []
        ),
    )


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
            rolled and cannot act now is not ordered, as the engine orders
            only those who can, but keeps their entry, after everyone who
            is (:func:`_keeping_the_fallen`).

    Returns:
        What was rolled, or ``None`` when nobody at the table can act, or
        nobody who can has yet to roll.
    """
    figures, by_id = _laid(seats)
    known = {entry[REF]: entry for entry in rolled_already}
    if not any(
        figure.active and seat_ref(by_id[figure.combatant_id]) not in known
        for figure in figures
    ):
        return None
    ordered = _ordered(figures, by_id, turn, roller, known)
    return _keeping_the_fallen(ordered, figures, by_id, known)


def accepted(
    seats: Sequence[Seat],
    turn: int,
    dice: Mapping[str, HeldDie],
    rolled_already: Sequence[dict[str, Any]],
) -> tuple[Rolled, HeldDice]:
    """The turn's initiative with the rolls just accepted in it, ordered by
    the engine: one fighter's, or several together.

    Everyone who has rolled keeps their die and total, as in :func:`roll`.
    Anyone who has not, and is not in ``dice``, is not ordered and still owes
    their roll. The list written before the fight breaks the last tie
    whatever order the rolls were accepted in.

    Args:
        seats: Every fighter at the table.
        turn: The turn the initiative is for.
        dice: The die accepted for each fighter, by how the page names them;
            every one of them owes a roll (:func:`owing`).
        rolled_already: The turn's initiative as kept.

    Returns:
        What was rolled, and the dice as they answered the engine.
    """
    known = {entry[REF]: entry for entry in rolled_already}
    figures, by_id = _laid(seats)
    refs = {
        figure.combatant_id: seat_ref(by_id[figure.combatant_id]) for figure in figures
    }
    rolled = [
        figure
        for figure in figures
        if refs[figure.combatant_id] in known or refs[figure.combatant_id] in dice
    ]
    throwing = [
        figure
        for figure in rolled
        if figure.active and refs[figure.combatant_id] not in known
    ]
    answers = HeldDice([dice[refs[figure.combatant_id]] for figure in throwing])
    ordered = _ordered(rolled, by_id, turn, answers, known)
    if any(figure.active and figure not in rolled for figure in figures):
        ordered = replace(
            ordered,
            joined=[seat_name(by_id[figure.combatant_id]) for figure in throwing],
        )
    return _keeping_the_fallen(ordered, rolled, by_id, known), answers


def _keeping_the_fallen(
    ordered: Rolled,
    figures: Sequence[CombatantState],
    by_id: dict[int, Seat],
    known: dict[str, dict[str, Any]],
) -> Rolled:
    """The turn's initiative as the engine ordered it, with the entry kept
    of each fighter who rolled for the turn and has fallen since, after
    everyone who moves: the strip shows them struck through, and if they
    are revived they read as rolled, not as joined. The line's order leaves
    them out (:attr:`Rolled.names`).

    Args:
        ordered: What the engine ordered, those who can act alone.
        figures: The fighters on the scratch table.
        by_id: Each one's seat, by their id there.
        known: What was kept for each who rolled, by how the page names
            them.
    """
    fallen = [
        known[ref]
        for figure in figures
        if not figure.active and (ref := seat_ref(by_id[figure.combatant_id])) in known
    ]
    return replace(
        ordered,
        kept={**ordered.kept, ORDER: [*ordered.kept[ORDER], *fallen]},
        fallen=frozenset(entry[REF] for entry in fallen),
    )


def set_total(
    seats: Sequence[Seat],
    turn: int,
    order: Sequence[dict[str, Any]],
    ref: str,
    total: int,
) -> Rolled:
    """The turn's initiative with one fighter's total set by hand, ordered
    again by the engine: the Game Master's word over the die.

    Everyone else keeps what they rolled. The die the fighter threw is kept
    beside the total set, so the line can say what the dice gave. Only those
    who rolled for the turn are ordered: one who joined since and has not
    rolled stays unrolled. One who rolled and has fallen since keeps their
    entry (:func:`_keeping_the_fallen`).

    Args:
        seats: Every fighter at the table.
        turn: The turn the initiative is for.
        order: The turn's initiative as kept.
        ref: The fighter whose total is set.
        total: The total set.
    """
    known = {entry[REF]: entry for entry in order}
    known[ref] = {**known[ref], TOTAL: total}
    figures, by_id = _laid(seats)
    rolled = [
        figure for figure in figures if seat_ref(by_id[figure.combatant_id]) in known
    ]
    # Kept in the list's own order, so the last tie still falls as it did.
    ordered = _ordered(rolled, by_id, turn, None, known)
    return _keeping_the_fallen(ordered, rolled, by_id, known)


def joined(
    seats: Sequence[Seat], rolled_already: Sequence[dict[str, Any]]
) -> list[Seat]:
    """Those at the table who can act and have not rolled for the turn: some
    of the turn's rolls are still to be accepted, or a figure stood, or a
    member was added, since they were."""
    figures, by_id = _laid(seats)
    known = {entry[REF] for entry in rolled_already}
    return [
        by_id[figure.combatant_id]
        for figure in figures
        if figure.active and seat_ref(by_id[figure.combatant_id]) not in known
    ]


def why_not_roll(seats: Sequence[Seat]) -> str:
    """Why initiative cannot be rolled at this table now, in the panel's
    words, or ``""`` when it can.

    It is rolled only once there is a fight to order: at least one of the
    party and at least one figure set against them who can act. A table of
    the party alone, or of figures alone, has nobody to fight.
    """
    return _why_no_fight(*_laid(seats))


def _why_no_fight(figures: Sequence[CombatantState], by_id: dict[int, Seat]) -> str:
    """:func:`why_not_roll`, for a table laid already."""
    sides = {
        by_id[figure.combatant_id].member is not None
        for figure in figures
        if figure.active
    }
    refusals = words().refusals
    if True not in sides:
        return refusals.initiative_no_party
    if False not in sides:
        return refusals.initiative_no_foe
    return ""


@dataclass(frozen=True)
class Owing:
    """One fighter's roll for initiative, owed for the turn.

    Attributes:
        ref: How the page names them.
        name: Their name now.
        owed: The die, and what the engine adds to it for them now.
    """

    ref: str
    name: str
    owed: Owed


def owing(
    seats: Sequence[Seat], rolled_already: Sequence[dict[str, Any]]
) -> tuple[Owing, ...]:
    """The rolls for initiative owed at this table now, in the list written
    before the fight: one for each who can act and has not rolled for the
    turn, while there is a fight to order (:func:`why_not_roll`).

    The die and what is added to it are what the engine asks for when it
    runs its own phase over them.

    Args:
        seats: Every fighter at the table.
        rolled_already: The turn's initiative as kept.
    """
    figures, by_id = _laid(seats)
    if _why_no_fight(figures, by_id):
        return ()
    known = {entry[REF] for entry in rolled_already}
    waiting = [
        figure
        for figure in figures
        if figure.active and seat_ref(by_id[figure.combatant_id]) not in known
    ]
    if not waiting:
        return ()
    asked = LowestFaces()
    # Only the asking is wanted: the turn it is for and the order it gives
    # are thrown away.
    _ordered(waiting, by_id, 0, asked, {})
    return tuple(
        Owing(ref=seat_ref(seat), name=seat_name(seat), owed=owed)
        for seat, owed in zip(
            (by_id[figure.combatant_id] for figure in waiting), asked.owed, strict=True
        )
    )


def mark(order: Sequence[dict[str, Any]] | None) -> str:
    """The turn's initiative as a page shows it, in one mark that a change
    to it sends back (:func:`expeditions.combat.set_initiative`): each
    fighter and their total, in order. Empty when none has been rolled for
    the turn."""
    return REF_JOINER.join(
        f"{entry[REF]}{TOTAL_JOINER}{entry[TOTAL]}" for entry in order or ()
    )


def actions_order(seats: Sequence[Seat]) -> list[Seat]:
    """Everyone at the table in the Actions order, by the engine's own key
    (``combat_math.action_order_key``): adjDEX high to low, a tie to the
    lower combatant id, which on the scratch table (:func:`_laid`) is the
    place in the list written before the fight. A seat whose fighter cannot
    be seated has no place on the scratch table, and is listed after
    everyone who has, in the table's order.

    Args:
        seats: Those at the table, in the list written before the fight.
    """
    figures, by_id = _laid(seats)
    ordered = [
        by_id[figure.combatant_id]
        for figure in sorted(figures, key=combat_math.action_order_key)
    ]
    return ordered + [seat for seat in seats if seat not in ordered]


def turn_order(seats: Sequence[Seat], reading: InitiativeReading) -> list[Seat]:
    """Everyone at the table in the order the workbench walks them this turn
    (Select actor, Next actor).

    Once initiative is rolled for the turn, those who rolled come in the
    movement order as kept (:attr:`InitiativeReading.entries`, the order the
    engine gave and the log prints), its ties broken as the engine broke
    them, with any who have fallen since in their place in it. Anyone who
    has not rolled (their roll not accepted yet, joined since, or down when
    it was rolled) follows, in the Actions order. Before it is rolled,
    everyone is in the Actions order (:func:`actions_order`).

    Args:
        seats: Those at the table, in the list written before the fight.
        reading: The turn's initiative (:func:`reading`).
    """
    by_ref = {seat_ref(seat): seat for seat in seats}
    moved = [by_ref[entry.ref] for entry in reading.entries]
    return moved + [seat for seat in actions_order(seats) if seat not in moved]


def of_turn(expedition: Expedition) -> list[dict[str, Any]] | None:
    """The initiative rolled for the turn the table is in, in the engine's
    order; ``None`` when none has been rolled for it."""
    kept = expedition.initiative or {}
    if kept.get(ROLLED_FOR) != expedition.turn or ORDER not in kept:
        return None
    return list(kept[ORDER])


def fight_is_on(expedition: Expedition) -> bool:
    """Whether a fight is on: a turn has been counted, or initiative has
    been rolled for the turn the table is in, which may be turn 0 (issue
    #540), on an expedition that has not ended.

    Ending an expedition keeps the turn and the initiative as they were
    left, so none is on while it is ended and reopening it resumes the fight
    (issue #543).

    The one test of it, read off the expedition's own row alone, with no
    query. The turn cannot say it by itself: the fight's first roll is made
    at turn 0, and End combat sets the turn back to 0. Nor can the log, which
    keeps the lines of rolls taken back and of fights ended: End combat and
    the undo of a roll each let the initiative kept go.
    """
    return expedition.is_under_way and (
        expedition.turn > 0 or of_turn(expedition) is not None
    )


@dataclass(frozen=True)
class InitiativeEntry:
    """One fighter's place in the turn's movement order, as the panel shows it.

    Attributes:
        ref: How the page names them.
        name: Their name now.
        total: What they rolled, all told, or what the Game Master set.
        words: The two together, in the panel's words.
        down: How they have fallen since they rolled (unconscious, dead),
            in the panel's words, or ``""`` while they can act.
    """

    ref: str
    name: str
    total: int
    words: str
    down: str = ""


@dataclass(frozen=True)
class Joined:
    """One who can act and has not rolled for the turn."""

    ref: str
    name: str


@dataclass(frozen=True)
class InitiativeReading:
    """The turn's initiative as the panel shows it.

    Attributes:
        rolled: Whether it has been rolled for the turn the table is in.
        entries: Each fighter still at the table who rolled, in the order
            they move. A fighter who has left since is passed over.
        joined: Those at the table who can act and have not rolled for the
            turn: everyone who can act, when it has not been rolled; when it
            has, those whose rolls are not accepted yet and those who joined
            since. They may roll now.
        why_not: Why it cannot be rolled now, or ``""`` when it can.
        mark: The order as a change to it sends back (:func:`mark`).
    """

    rolled: bool
    entries: tuple[InitiativeEntry, ...] = ()
    joined: tuple[Joined, ...] = ()
    why_not: str = ""
    mark: str = ""

    @property
    def settable(self) -> tuple[InitiativeEntry, ...]:
        """The entries a total can be set for by hand: those who can act.
        One fallen since they rolled is struck through in the strip and
        not offered (issue #518), as the engine orders only those who can
        act (:func:`expeditions.combat.set_initiative` refuses them)."""
        return tuple(entry for entry in self.entries if not entry.down)

    @property
    def is_owed(self) -> bool:
        """Whether anyone owes a roll for the turn: there is a fight to
        order, and somebody who can act has not rolled (:func:`owing`)."""
        return bool(self.joined) and not self.why_not

    def total_of(self, ref: str) -> int | None:
        """What a fighter rolled this turn, or ``None`` if they did not."""
        return next((entry.total for entry in self.entries if entry.ref == ref), None)

    @property
    def joined_names(self) -> str:
        """The names of those who have not rolled, as the panel lists them."""
        joiner = words().combat_panel.initiative_joiner
        return joiner.join(one.name for one in self.joined)

    @property
    def joined_refs(self) -> str:
        """The same fighters as a press names them back (:data:`REF_JOINER`)."""
        return REF_JOINER.join(one.ref for one in self.joined)


def named_refs(given: object) -> list[str] | None:
    """The fighters a press named as not rolled, off the request, as
    :attr:`InitiativeReading.joined_refs` wrote them; ``None`` when the
    press named none, which is no page of this panel."""
    if not isinstance(given, str):
        return None
    return [ref for ref in given.split(REF_JOINER) if ref]


def reading(expedition: Expedition, seats: Sequence[Seat]) -> InitiativeReading:
    """The turn's initiative for the panel, the names read from the seats of
    those at the table now."""
    order = of_turn(expedition)
    why_not = why_not_roll(seats)
    not_rolled = tuple(
        Joined(ref=seat_ref(seat), name=seat_name(seat))
        for seat in joined(seats, order or ())
    )
    if order is None:
        return InitiativeReading(rolled=False, joined=not_rolled, why_not=why_not)
    said = words().combat_panel
    figures, by_id = _laid(seats)
    falls = {
        seat_ref(by_id[figure.combatant_id]): fall_of(figure).state
        for figure in figures
    }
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
                down=falls.get(entry[REF], ""),
            )
            for entry in order
            if entry[REF] in here
        ),
        joined=not_rolled,
        why_not=why_not,
        mark=mark(order),
    )
