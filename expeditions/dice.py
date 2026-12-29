"""Whose dice an action on the dashboard's combat table is resolved with
(issue #427).

The engine asks one roller for every die it needs. These answer it here:

* :class:`SlotDice`, the Action Resolution panel's, which holds every die of
  an action by its place in it;
* :class:`HeldDice`, for a survival save or a turn's initiative, which holds
  its dice in the order they are asked for;
* :class:`KeptRolls`, around the site's own roller, which throws each die as
  it is asked for.

A die is one the site rolled, or a total thrown at the table and typed in,
which is held to what the dice the engine asked for can show. When the engine
asks for a die nobody has thrown yet, the first two stop there
(:class:`DieOwed`) and say which. All keep every roll, for the log line, and
say of each whether it was stated at the table (``stated_rolls``).

What the dashboard and its log call dice is here too (:func:`dice_in_words`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from django.utils.text import slugify

from battle.roll_outcomes import ATTACK_PURPOSE
from characters.rules import PERCENTILE_DICE, DiceRollRules
from characters.services import CharacterChangeError
from characters.skill_checks import check_stated_total
from common.rolling import (
    Roller,
    RollRecord,
    parse_dice_specification,
    standard_dice_specification,
)

from .services import ExpeditionRefusal
from .wording import words


def dice_in_words(specification: str) -> str:
    """Dice as the dashboard and its log name them: percentile dice by their
    name (Spencer, 2026-12-26, #549), any others as they are written.

    For the words shown alone. A roll's record and an event's payload keep
    the specification.

    Args:
        specification: The dice, ``1d100`` or ``2d6``; or one die as a table
            heads its column, ``d100``.

    Raises:
        ValueError: It is no dice specification.
    """
    counted = specification if specification[:1].isdigit() else f"1{specification}"
    if standard_dice_specification(counted) == PERCENTILE_DICE:
        return words().dice.percentile
    return specification


def whole_total(total: object) -> int:
    """A total typed in, held to being a whole number.

    Raises:
        ExpeditionRefusal: It is not one.
    """
    if isinstance(total, bool) or not isinstance(total, int):
        raise ExpeditionRefusal(words().refusals.stated_not_a_number)
    return total


def refuse_unless_shown(thrown: DiceRollRules, total: int) -> None:
    """Hold a total typed in to what its dice can show, by the sheet's own
    check and in its words.

    Args:
        thrown: The dice, by themselves.
        total: What they are said to have shown.

    Raises:
        ExpeditionRefusal: The total is one those dice cannot show.
    """
    try:
        check_stated_total(thrown, total)
    except CharacterChangeError as refused:
        raise ExpeditionRefusal(str(refused)) from None


class LowestFaces(Roller):
    """A roller whose every die shows its lowest face: for the dice of an
    action not thrown yet (:mod:`expeditions.action_due`), which must come
    from somewhere for the engine to finish, and are thrown away; and for rolls
    asked for only to learn what they are
    (:func:`expeditions.initiative.owing`).

    Attributes:
        owed: Each roll asked for, in order, as a die owed.
    """

    def __init__(self) -> None:
        super().__init__()
        self.owed: list[Owed] = []

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Answer the engine's roll with the least its dice can show."""
        asked = _Asked(specification, purpose, modifier, target_number, outcome)
        owed = asked.owed()
        self.owed.append(owed)
        # The least of some dice is one from each.
        return asked.rolled(HeldDie(owed.minimum, (1,) * owed.minimum))


class KeptRolls:
    """A roller that keeps every roll made through it, whoever rolls.

    The engine asks its roller for each die of an action; an action's event
    keeps them all, whether the dice are the site's or ones a test names.
    """

    def __init__(self, roller: Roller) -> None:
        self._roller = roller
        self.records: list[RollRecord] = []

    @property
    def stated_rolls(self) -> list[bool]:
        """For each roll kept, whether it was stated at the table: none."""
        return [False] * len(self.records)

    @property
    def held(self) -> list[HeldDie]:
        """The dice kept, each with its faces."""
        return [
            HeldDie(sum(record.faces), tuple(record.faces)) for record in self.records
        ]

    def roll(self, specification: str, **asked: Any) -> RollRecord:
        """Roll as the roller under this one does, and keep the record."""
        record = self._roller.roll(specification, **asked)
        self.records.append(record)
        return record


@dataclass(frozen=True)
class Owed:
    """A die the engine asked for that nobody has stated yet.

    Attributes:
        specification: The roll as the engine asked for it (``"2d6+2"``).
        purpose: What it is for, in the engine's word (``"damage"``); for a
            die of a quick archer's second shot in the same action, that
            word in the configured words for the second shot
            (:func:`expeditions.table.play`).
        dice: The dice alone, which is what is thrown (``"2d6"``).
        minimum: The least those dice can show.
        maximum: The most.
        modifier: What is added to the dice, by the roll itself and by the
            engine: stated dice are the dice alone.
        note: The engine's own word on the roll, when it gave one (which of
            a critical's damage rolls this is), else ``""``.
    """

    specification: str
    purpose: str
    dice: str
    minimum: int
    maximum: int
    modifier: int
    note: str


class DieOwed(Exception):
    """The engine asked for a die that has not been stated.

    Raised out of the engine's run, which is on scratch figures: nothing has
    been written, and nothing is.
    """

    def __init__(self, owed: Owed) -> None:
        super().__init__(owed.specification)
        self.owed = owed


@dataclass(frozen=True)
class HeldDie:
    """One die shown on the dashboard before it is accepted (#427).

    Attributes:
        total: What the dice showed, the dice alone: the engine adds what
            the roll adds.
        faces: The faces the site rolled, in order; ``None`` for a total
            stated at the table, whose dice were not seen one by one.
        rolled_again: How many times Roll was pressed before it was accepted
            (:mod:`expeditions.due`, :mod:`expeditions.action_due`).
    """

    total: int
    faces: tuple[int, ...] | None = None
    rolled_again: int = 0

    @property
    def rolled_here(self) -> bool:
        """Whether the site rolled it."""
        return self.faces is not None


class HeldDice:
    """Dice accepted on the dashboard, answered in the order the engine asks
    for its rolls, and none rolled: one it asks for past them is owed.

    A total stated at the table is held to what its dice can show, and kept
    as one face, their sum: the dice were not seen one by one, and the engine
    reads a face only off the d20, where the total is the face. A die the site
    rolled keeps its faces, so the line can show what was thrown. Every die it
    has answered with is in :attr:`held`.
    """

    def __init__(self, held: Sequence[HeldDie]) -> None:
        self._waiting = list(held)
        self.held: list[HeldDie] = []
        self.records: list[RollRecord] = []

    @property
    def stated_rolls(self) -> list[bool]:
        """For each roll kept, whether it was stated at the table, die by
        die: a total typed in was, a die the site rolled was not."""
        return [not die.rolled_here for die in self.held]

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Answer the engine's roll with the next die held.

        Raises:
            DieOwed: Every die held has been used.
            ExpeditionRefusal: A die held is one those dice cannot show.
        """
        asked = _Asked(specification, purpose, modifier, target_number, outcome)
        if not self._waiting:
            raise DieOwed(asked.owed())
        die = self._waiting.pop(0)
        record = asked.stated(die.total) if die.faces is None else asked.rolled(die)
        self.held.append(die)
        self.records.append(record)
        return record


@dataclass(frozen=True)
class SlotDie:
    """A die of an action, kept under its slot (:class:`SlotDice`).

    Attributes:
        dice: The dice alone, as they were asked for when it was thrown.
        die: What it showed.
        replaced: The dice of the throw it took the place of, when the
            action came to ask for others; else ``""``.
    """

    dice: str
    die: HeldDie
    replaced: str = ""

    def kept(self) -> dict[str, Any]:
        """The die as a record keeps it, for :meth:`read`."""
        return asdict(self)

    @classmethod
    def read(cls, kept: Mapping[str, Any]) -> SlotDie:
        """A die as :meth:`kept` wrote it."""
        faces = kept["die"]["faces"]
        die = HeldDie(**{**kept["die"], "faces": None if faces is None else (*faces,)})
        return cls(kept["dice"], die, kept["replaced"])


@dataclass(frozen=True)
class SlotRoll:
    """One roll an action asked for, and the die that answered it.

    Attributes:
        slot: Its place in the action (:meth:`SlotDice.roll`).
        attack: Which of the action's attacks it belongs to, from 1; 0 for a
            roll before any.
        place: Which of its kind it is in that attack, from 1.
        owed: The roll as it was asked for.
        target_number: What it is rolled against, when it is.
        held: The die.
        thrown_now: Whether the die was thrown for this asking.
    """

    slot: str
    attack: int
    place: int
    owed: Owed
    target_number: int | None
    held: SlotDie
    thrown_now: bool


class SlotDice:
    """The dice of an action, each answering by its place in the action and
    not by its turn in a queue.

    A roll's place, its slot, is the attack it belongs to, what it is for
    and which of its kind it is there: the second damage roll of the first
    attack. So a hit made a miss leaves the damage die where it was, and a
    hit made a critical adds a roll and moves none.

    A die kept answers its slot only while the action asks for the dice it
    was thrown with. A slot with no such die is thrown by the roller given,
    and is owed without one.

    Attributes:
        kept: Each slot's die, those thrown here among them, and those the
            action did not ask for this time.
        asked: Each roll the action asked for, in order.
    """

    def __init__(
        self,
        kept: Mapping[str, SlotDie],
        roller: Roller | None = None,
        *,
        again: Collection[str] = (),
    ) -> None:
        """Hold the dice.

        Args:
            kept: Each slot's die.
            roller: What throws a die no slot holds.
            again: The slots whose dice are thrown again, by a press.
        """
        self.kept = dict(kept)
        self.asked: list[SlotRoll] = []
        self.records: list[RollRecord] = []
        self._roller = roller
        self._again = set(again)
        self._times: Counter[tuple[int, str]] = Counter()
        self._attack = 0

    @property
    def held(self) -> list[HeldDie]:
        """The dice that answered, in the order they were asked for."""
        return [asked.held.die for asked in self.asked]

    @property
    def stated_rolls(self) -> list[bool]:
        """For each roll, whether its total was typed in."""
        return [not die.rolled_here for die in self.held]

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Answer the engine's roll with its slot's die, else throw it.

        Raises:
            DieOwed: The slot has no die for this roll, and there is no
                roller.
        """
        asked = _Asked(specification, purpose, modifier, target_number, outcome)
        owed = asked.owed()
        if purpose == ATTACK_PURPOSE:
            self._attack += 1
        self._times[self._attack, purpose] += 1
        place = self._times[self._attack, purpose]
        slot = slugify(f"{self._attack} {purpose} {place}")
        kept = self.kept.get(slot)
        thrown_now = kept is None or kept.dice != owed.dice or slot in self._again
        if thrown_now:
            kept = self._throw(slot, owed.dice, purpose)
        assert kept is not None
        die = kept.die
        record = asked.stated(die.total) if die.faces is None else asked.rolled(die)
        self.asked.append(
            SlotRoll(slot, self._attack, place, owed, target_number, kept, thrown_now)
        )
        self.records.append(record)
        return record

    def throw_the_rest(self) -> None:
        """Throw again each die that was to be and that the action did not
        ask for, so none is left for a later choice to bring back."""
        for slot in sorted(self._again):
            self._throw(slot, self.kept[slot].dice, slot)

    def _throw(self, slot: str, dice: str, purpose: str) -> SlotDie:
        before = self.kept.get(slot)
        if self._roller is None:
            raise DieOwed(_Asked(dice, purpose, 0, None, None).owed())
        faces = tuple(self._roller.roll(dice, purpose=purpose).faces)
        if before is None:
            presses, replaced = 0, ""
        elif before.dice == dice:
            presses, replaced = before.die.rolled_again + 1, ""
        else:
            presses, replaced = 0, before.dice
        thrown = SlotDie(dice, HeldDie(sum(faces), faces, presses), replaced)
        self._again.discard(slot)
        self.kept[slot] = thrown
        return thrown


@dataclass(frozen=True)
class _Asked:
    """One roll the engine asked for, as both kinds of dice answer it."""

    specification: str
    purpose: str
    modifier: int
    target_number: int | None
    outcome: str | None

    @property
    def _thrown(self) -> tuple[DiceRollRules, int, int, int]:
        """The dice alone, which are what is thrown and stated (what the
        roll adds is the engine's to add); how many; their sides; and what
        the specification adds."""
        count, sides, own = parse_dice_specification(self.specification)
        return DiceRollRules(dice=f"{count}d{sides}"), count, sides, own

    def owed(self) -> Owed:
        """The roll as a die owed."""
        thrown, _count, _sides, own = self._thrown
        return Owed(
            specification=self.specification.strip().lower(),
            purpose=self.purpose,
            dice=thrown.dice,
            minimum=thrown.minimum,
            maximum=thrown.maximum,
            modifier=own + self.modifier,
            note=self.outcome or "",
        )

    def stated(self, total: int) -> RollRecord:
        """The roll answered by a total stated at the table, kept as one face.

        Raises:
            ExpeditionRefusal: The total is one those dice cannot show.
        """
        thrown, _count, _sides, own = self._thrown
        refuse_unless_shown(thrown, total)
        return self._record((total,), own)

    def rolled(self, die: HeldDie) -> RollRecord:
        """The roll answered by a die the site rolled before, its faces kept.

        Raises:
            ExpeditionRefusal: The faces are not as many as the dice asked
                for, or one is a face those dice do not have: the blow now
                asks for other dice than were rolled.
        """
        assert die.faces is not None
        _thrown, count, sides, own = self._thrown
        if len(die.faces) != count or not all(1 <= face <= sides for face in die.faces):
            raise ExpeditionRefusal(words().refusals.held_faces_do_not_fit)
        return self._record(die.faces, own)

    def _record(self, faces: tuple[int, ...], own: int) -> RollRecord:
        return RollRecord(
            purpose=self.purpose,
            specification=self.specification.strip().lower(),
            faces=faces,
            modifier=own + self.modifier,
            total=sum(faces) + own + self.modifier,
            target_number=self.target_number,
            outcome=self.outcome,
        )
