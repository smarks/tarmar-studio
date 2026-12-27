"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

A roll that falls due is thrown at once and shown, and the Game Master
accepts it, rolls it again, or types what the dice at the table showed. What
is shown is a proposal (:class:`expeditions.models.RollDue`): it is not a die
held, so it locks no choice, and it writes no log line. It is a row so that a
refresh or a second tab reads the same faces and never throws again.

Which rolls are due is read from the records each time (:func:`_dice_due`).
Today that is one: the die the combat workbench's chosen attack owes next.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from characters.rules import DiceRollRules
from common.rolling import Roller

from . import workbench
from .combat import MARK_JOINER
from .dice import HeldDie, refuse_unless_shown, whole_total
from .models import Expedition, RollDue
from .panels import ARRANGED_PANELS
from .services import locked, refuse_unless_seen
from .wording import words

#: What a key begins with: which of the dashboard's rolls it names.
WORKBENCH_ROLL = "workbench"


@dataclass(frozen=True)
class DieDue:
    """A roll due now.

    Attributes:
        key: Which roll it is. It changes with whatever makes it another
            roll, and with nothing else.
        dice: The dice alone, which are what is thrown.
        purpose: What it is for, in the engine's word.
    """

    key: str
    dice: str
    purpose: str


@dataclass(frozen=True)
class Taken:
    """A roll accepted.

    Attributes:
        die: The die to hold: with its faces when the number accepted is the
            one the site rolled, else a total typed in.
        times_rolled: How many times the site threw it before it was
            accepted, the first included.
    """

    die: HeldDie
    times_rolled: int


def _key(*parts: str | int) -> str:
    """What makes a roll the one it is, as one key of a fixed length."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _dice_due(expedition: Expedition, game_master: Any) -> tuple[DieDue, ...]:
    """The rolls due now on a Game Master's dashboard, read from the records;
    none on an expedition that has ended.

    The workbench's is another roll for another turn, actor, target, option,
    dice held or roll asked for. Its arc, range, modifier and response move
    the number needed and keep the die, for as long as the workbench keeps
    the option: a blow brought round from the front to the side is another
    option of the engine's menu, by another letter, and the workbench lets
    go of the first (:func:`expeditions.workbench.reading`).
    """
    if not expedition.is_under_way:
        return ()
    read = workbench.reading(expedition, game_master)
    exchange = read.exchange
    if read.dice_why_not or exchange is None or exchange.owed is None:
        return ()
    return (
        DieDue(
            key=_key(
                WORKBENCH_ROLL,
                read.turn,
                read.actor,
                read.target,
                read.letter,
                exchange.stated_mark,
                read.asked_mark,
            ),
            dice=exchange.owed.dice,
            purpose=exchange.owed.purpose,
        ),
    )


def _due_to_others(expedition: Expedition, game_master: Any) -> set[str]:
    """The keys of the rolls due on every other Game Master's workbench."""
    others = (
        expedition.workbenches.exclude(game_master=game_master)
        .exclude(target__in=("", workbench.NOBODY))
        .select_related("game_master")
    )
    return {
        die.key for other in others for die in _dice_due(expedition, other.game_master)
    }


def _throw(die: DieDue, roller: Roller | None) -> list[int]:
    """Throw a roll's dice: their faces, in order."""
    record = (roller or Roller()).roll(die.dice, purpose=die.purpose)
    return list(record.faces)


def ensure(
    expedition: Expedition, game_master: Any, *, roller: Roller | None = None
) -> tuple[RollDue, ...]:
    """Throw each roll that has fallen due and has not been thrown, and
    delete those no longer due.

    A roll due on another Game Master's workbench is left as it is: the page
    of one never throws away what the other is looking at. Two whose choices
    are the same are shown the same roll.

    Args:
        expedition: The expedition.
        game_master: Whose dashboard is drawn: someone who may change the
            expedition.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The rolls due to that Game Master, in the order they are due.

    Raises:
        PermissionDenied: ``game_master`` is not a Game Master or an admin.
    """
    with locked(expedition.pk, game_master, under_way=False) as held:
        due = _dice_due(held, game_master)
        thrown = {row.key: row for row in held.rolls_due.all()}
        stale = thrown.keys() - {die.key for die in due}
        if stale:
            stale -= _due_to_others(held, game_master)
            held.rolls_due.filter(key__in=stale).delete()
        for die in due:
            if die.key not in thrown:
                # The row's own key settles a race the lock did not: whoever
                # wrote first is read, and this throw is dropped.
                thrown[die.key], _made = RollDue.objects.get_or_create(
                    expedition=held,
                    key=die.key,
                    defaults={"dice": die.dice, "faces": _throw(die, roller)},
                )
        return tuple(thrown[die.key] for die in due)


def proposal_mark(proposal: RollDue) -> str:
    """A roll as a page shows it, which Roll and Accept send back: how many
    times it has been thrown, and its faces."""
    return MARK_JOINER.join(map(str, (proposal.times_rolled, *proposal.faces)))


def _shown(
    expedition: Expedition, game_master: Any, key: object, seen: object
) -> tuple[DieDue, RollDue]:
    """The roll a page names and its proposal, held to being due still and
    to showing what the page showed. Called with the expedition's row locked.

    Raises:
        ExpeditionRefusal: The page did not say what it showed.
        MovedOn: The roll is no longer due, or shows something else.
    """
    die = next(
        (die for die in _dice_due(expedition, game_master) if die.key == key), None
    )
    proposal = None if die is None else expedition.rolls_due.filter(key=die.key).first()
    refuse_unless_seen(
        seen,
        None if proposal is None else proposal_mark(proposal),
        words().roll.moved_on,
        ARRANGED_PANELS,
    )
    assert die is not None and proposal is not None, "a mark seen is a proposal's"
    return die, proposal


def reroll(
    expedition_id: int,
    game_master: Any,
    key: object,
    seen: object,
    *,
    roller: Roller | None = None,
) -> RollDue:
    """Throw a roll again, before it is accepted. No log line is written:
    the accepted roll's says how many times it was thrown.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master, whose dashboard it is due on.
        key: The roll (:attr:`DieDue.key`).
        seen: The roll as the page showed it (:func:`proposal_mark`).
        roller: What throws the dice; the site's own when not given.

    Returns:
        The proposal, its new faces showing.

    Raises:
        ExpeditionRefusal: The page showed the roll as it no longer is, or
            did not say; or the expedition has ended.
    """
    with locked(expedition_id, game_master) as expedition:
        die, proposal = _shown(expedition, game_master, key, seen)
        proposal.faces = _throw(die, roller)
        proposal.times_rolled += 1
        proposal.save()
        return proposal


def take(
    expedition_id: int, game_master: Any, key: object, total: object, seen: object
) -> Taken:
    """Accept a roll: the one the site threw when the number is its total,
    else one thrown at the table and typed in. Its proposal is spent. What
    is done with the die is the caller's, in the same transaction.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master, whose dashboard it is due on.
        key: The roll (:attr:`DieDue.key`).
        total: The number accepted, the dice alone.
        seen: The roll as the page showed it (:func:`proposal_mark`).

    Raises:
        ExpeditionRefusal: ``total`` is no whole number, or one the dice
            cannot show; the page showed the roll as it no longer is, or did
            not say; or the expedition has ended.
    """
    accepted = whole_total(total)
    with locked(expedition_id, game_master) as expedition:
        _die, proposal = _shown(expedition, game_master, key, seen)
        refuse_unless_shown(DiceRollRules(dice=proposal.dice), accepted)
        rolled = accepted == sum(proposal.faces)
        proposal.delete()
        return Taken(
            die=HeldDie(accepted, tuple(proposal.faces) if rolled else None),
            times_rolled=proposal.times_rolled,
        )
