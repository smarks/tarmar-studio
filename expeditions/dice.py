"""Whose dice an action on the dashboard's combat table is resolved with
(issue #427).

The engine asks one roller for every die of an action. Two answer it here:

* :class:`KeptRolls`, around the site's own roller: the server throws, for a
  monster or a person;
* :class:`StatedDice`: the dice were thrown at the table, by a player or by
  the Game Master, and he types what they showed. Nothing is rolled: the
  site's roller is never asked. Each total is held to what the dice the
  engine asked for can show, and when the engine asks for a die nobody has
  stated yet, the action stops there (:class:`DieOwed`) and says which.

Both keep every roll, for the action's log line.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from characters.rules import DiceRollRules
from characters.services import CharacterChangeError
from characters.skill_checks import check_stated_total
from common.rolling import Roller, RollRecord, parse_dice_specification

from .services import ExpeditionRefusal


class KeptRolls:
    """A roller that keeps every roll made through it, whoever rolls.

    The engine asks its roller for each die of an action; an action's event
    keeps them all, whether the dice are the site's or ones a test names.
    """

    #: The server threw these.
    stated = False

    def __init__(self, roller: Roller) -> None:
        self._roller = roller
        self.records: list[RollRecord] = []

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


class StatedDice:
    """The dice of an action as they were thrown at the table.

    Handed the totals stated so far, in the order the engine asks for its
    rolls. Each is the dice alone: the engine adds what the roll adds.

    A total of several dice is kept as one face, their sum: the dice were
    not seen one by one. The engine reads a face only off the d20, where the
    total is the face.
    """

    #: Nobody rolled these here.
    stated = True

    def __init__(self, totals: Sequence[int] = ()) -> None:
        self._waiting = list(totals)
        self.records: list[RollRecord] = []

    @property
    def left_over(self) -> int:
        """How many totals stated the engine has not asked for."""
        return len(self._waiting)

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Answer the engine's roll with the next total stated.

        Raises:
            DieOwed: Every total stated has been used.
            ExpeditionRefusal: The total is one those dice cannot show.
        """
        count, sides, own = parse_dice_specification(specification)
        # The dice alone are what is thrown and stated; what the roll adds
        # is the engine's to add.
        thrown = DiceRollRules(dice=f"{count}d{sides}")
        dice, minimum, maximum = thrown.dice, thrown.minimum, thrown.maximum
        if not self._waiting:
            raise DieOwed(
                Owed(
                    specification=specification.strip().lower(),
                    purpose=purpose,
                    dice=dice,
                    minimum=minimum,
                    maximum=maximum,
                    modifier=own + modifier,
                    note=outcome or "",
                )
            )
        total = self._waiting.pop(0)
        try:
            # The sheet's own check, and its words, for a stated total its
            # dice cannot make.
            check_stated_total(thrown, total)
        except CharacterChangeError as refused:
            raise ExpeditionRefusal(str(refused)) from None
        record = RollRecord(
            purpose=purpose,
            specification=specification.strip().lower(),
            faces=(total,),
            modifier=own + modifier,
            total=total + own + modifier,
            target_number=target_number,
            outcome=outcome,
        )
        self.records.append(record)
        return record
