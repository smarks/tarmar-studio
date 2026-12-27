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
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.urls import reverse
from django.utils.text import capfirst

from battle.models import Battle
from characters.rules import DiceRollRules
from common.rolling import Roller
from common.signed_numbers import signed

from . import workbench
from .combat import MARK_JOINER
from .dice import HeldDie, refuse_unless_shown, whole_total
from .models import Expedition, ExpeditionEvent, RollDue
from .panels import ARRANGED_PANELS
from .services import locked, refuse_unless_seen
from .wording import words

#: What a key begins with: which of the dashboard's rolls it names.
WORKBENCH_ROLL = "workbench"

#: What a roll's buttons send, by name: the number accepted; the roll and the
#: proposal the page was showing; and, of the workbench it stood on, the
#: draft, how many dice were held and the roll asked for.
TOTAL = "total"
KEY = "key"
SHOWN = "shown"
SEEN = "seen"
HELD = "held"
ASKED = "asked"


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
class RollUrls:
    """Where a roll's three buttons post.

    Attributes:
        roll: Throw it again.
        accept: Take the number in its box.
        accept_all: Take it and let the site roll all that follows.
    """

    roll: str
    accept: str
    accept_all: str


@dataclass(frozen=True)
class RollView:
    """A roll due as the page draws it (``expeditions/_roll.html``), read
    from its proposal. The script works out nothing of its own: whatever
    number is in the box, what it does is in :attr:`bands`.

    Attributes:
        key: The roll (:attr:`DieDue.key`).
        label: What to throw, what for and what it can show.
        value: What the site threw, the dice alone.
        minimum: The least the dice can show.
        maximum: The most.
        adds: What is added to the dice, and the rules' own word on the
            roll; ``""`` with neither.
        needs: The number needed, or ``""`` when none passes or fails.
        bands: What each number comes to.
        why_not: Why a number the dice cannot show is not accepted.
        mark: The proposal as it stands (:func:`proposal_mark`).
        urls: Where its buttons post.
        sends: What else the page was showing that a press sends back, by
            name.
    """

    key: str
    label: str
    value: int
    minimum: int
    maximum: int
    adds: str
    needs: str
    bands: tuple[workbench.Band, ...]
    why_not: str
    mark: str
    urls: RollUrls
    sends: Mapping[str, str | int]

    @property
    def terms(self) -> str:
        """The number needed and what is added, as one line; ``""`` with
        neither."""
        return " ".join(filter(None, (self.needs, self.adds)))

    @property
    def verdict(self) -> str:
        """What the number the site threw comes to."""
        return next(
            band.words
            for band in self.bands
            if band.lowest <= self.value <= band.highest
        )

    @property
    def bands_json(self) -> str:
        """The bands for the script: lowest, highest and words of each."""
        return json.dumps(
            [[band.lowest, band.highest, band.words] for band in self.bands]
        )


@dataclass(frozen=True)
class BenchDrawn:
    """The combat workbench as one page draws it.

    Attributes:
        read: The workbench.
        roll: The die its chosen attack owes, thrown and waiting to be
            accepted; ``None`` when it owes none, or the page only shows the
            expedition.
    """

    read: workbench.WorkbenchReading
    roll: RollView | None


def _key(*parts: str | int) -> str:
    """What makes a roll the one it is, as one key of a fixed length."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _dice_due(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None = None,
) -> tuple[DieDue, ...]:
    """The rolls due now on a Game Master's dashboard, read from the records;
    none on an expedition that has ended.

    The workbench's is another roll for another turn, actor, target, option,
    dice held or roll asked for. Its arc, range, modifier and response move
    the number needed and keep the die, for as long as the workbench keeps
    the option: a blow brought round from the front to the side is another
    option of the engine's menu, by another letter, and the workbench lets
    go of the first (:func:`expeditions.workbench.reading`).

    Args:
        expedition: The expedition.
        game_master: Whose dashboard.
        read: The workbench, when the caller has read it already.
    """
    if not expedition.is_under_way:
        return ()
    if read is None:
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


@dataclass(frozen=True)
class _Standing:
    """The rolls due on a Game Master's dashboard beside those thrown.

    Attributes:
        due: The rolls due, in order.
        thrown: Every proposal the expedition holds, by its key.
        stale: The keys of those due on nobody's dashboard any more.
    """

    due: tuple[DieDue, ...]
    thrown: dict[str, RollDue]
    stale: set[str]

    @property
    def settled(self) -> bool:
        """Whether there is nothing to throw and nothing to delete."""
        return not self.stale and all(die.key in self.thrown for die in self.due)

    @property
    def proposals(self) -> tuple[RollDue, ...]:
        """The rolls due, each as it was thrown."""
        return tuple(self.thrown[die.key] for die in self.due)


def _standing(
    expedition: Expedition, game_master: Any, read: workbench.WorkbenchReading | None
) -> _Standing:
    """What is due and what has been thrown, read and nothing written."""
    due = _dice_due(expedition, game_master, read)
    thrown = {row.key: row for row in expedition.rolls_due.all()}
    stale = thrown.keys() - {die.key for die in due}
    if stale:
        stale -= _due_to_others(expedition, game_master)
    return _Standing(due, thrown, stale)


def _throw(die: DieDue, roller: Roller | None) -> list[int]:
    """Throw a roll's dice: their faces, in order."""
    record = (roller or Roller()).roll(die.dice, purpose=die.purpose)
    return list(record.faces)


def ensure(
    expedition: Expedition,
    game_master: Any,
    *,
    read: workbench.WorkbenchReading | None = None,
    roller: Roller | None = None,
) -> tuple[RollDue, ...]:
    """Throw each roll that has fallen due and has not been thrown, and
    delete those no longer due.

    A roll due on another Game Master's workbench is left as it is: the page
    of one never throws away what the other is looking at. Two whose choices
    are the same are shown the same roll.

    A roll no longer due goes with its count of Roll presses: another actor,
    target or option chosen asks for another roll, whose count starts afresh
    even when the first choice is made again. The count describes the roll
    that was accepted, not every die thrown before it.

    Args:
        expedition: The expedition.
        game_master: Whose dashboard is drawn: someone who may change the
            expedition.
        read: The workbench, when the caller has read it already with the
            expedition's row locked (:func:`bench_drawn`): one read before
            the lock could throw away a roll another tab was just shown.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The rolls due to that Game Master, in the order they are due.

    Raises:
        PermissionDenied: ``game_master`` is not a Game Master or an admin.
    """
    with locked(expedition.pk, game_master, under_way=False) as held:
        standing = _standing(held, game_master, read)
        if standing.stale:
            # Their counts of Roll presses go with them, by design.
            held.rolls_due.filter(key__in=standing.stale).delete()
        for die in standing.due:
            if die.key not in standing.thrown:
                # The row's own key settles a race the lock did not: whoever
                # wrote first is read, and this throw is dropped.
                standing.thrown[die.key], _made = RollDue.objects.get_or_create(
                    expedition=held,
                    key=die.key,
                    defaults={"dice": die.dice, "faces": _throw(die, roller)},
                )
        return standing.proposals


def proposal_mark(proposal: RollDue) -> str:
    """A roll as a page shows it, which Roll and Accept send back: how many
    times it has been thrown, and its faces."""
    return MARK_JOINER.join(map(str, (proposal.times_rolled, *proposal.faces)))


def _workbench_roll(
    expedition: Expedition, read: workbench.WorkbenchReading, proposal: RollDue
) -> RollView:
    """The workbench's roll as the page draws it."""
    assert read.exchange is not None and read.exchange.owed is not None
    owed = read.exchange.owed
    said = words().roll
    bands = workbench.verdict_bands(read)
    wins = next((band.lowest for band in bands if band.wins), None)
    adds = [
        *(
            [
                (said.adds if wins is None else said.counted).format(
                    modifier=signed(owed.modifier)
                )
            ]
            if owed.modifier
            else []
        ),
        *([said.note.format(note=capfirst(owed.note))] if owed.note else []),
    ]
    shown = {"minimum": owed.minimum, "maximum": owed.maximum}

    def posts_to(name: str) -> str:
        return reverse(f"expeditions:{name}", args=[expedition.pk])

    return RollView(
        key=proposal.key,
        label=said.label.format(dice=owed.dice, purpose=owed.purpose, **shown),
        value=shown_total(proposal),
        adds=" ".join(adds),
        needs="" if wins is None else said.needs.format(lowest=wins),
        bands=bands,
        why_not=said.cannot_show.format(dice=owed.dice, **shown),
        mark=proposal_mark(proposal),
        urls=RollUrls(
            roll=posts_to("workbench_roll"),
            accept=posts_to("workbench_state"),
            accept_all=posts_to("workbench_resolve"),
        ),
        sends={
            SEEN: read.mark,
            HELD: len(read.exchange.stated),
            ASKED: read.asked_mark,
        },
        **shown,
    )


def bench_drawn(
    expedition: Expedition,
    game_master: Any,
    *,
    fights: Mapping[int, Battle] | None = None,
) -> BenchDrawn:
    """The combat workbench for a page or a panel being drawn, with the die
    it owes thrown if it has not been (:func:`ensure`).

    Most pages find that die thrown already and nothing to delete: they read
    the workbench once, take no lock and write nothing. Only a page with
    something to write takes the expedition's row, and reads the workbench
    again once it holds it, since another tab may have moved it on. A roll
    accepted as the page was being read may still be on it, as on a page
    drawn a moment before: pressing it is refused, and drawn again.

    Someone who may not change the expedition is shown the workbench and
    causes no write, and so is anyone once it has ended.

    Args:
        expedition: The expedition.
        game_master: Whose dashboard is drawn.
        fights: The live battles holding those at the table, when the caller
            has read them already: for the first reading alone.
    """
    read = workbench.reading(expedition, game_master, fights=fights)
    if not (expedition.is_under_way and game_master.can_manage_users):
        return BenchDrawn(read, None)
    standing = _standing(expedition, game_master, read)
    if standing.settled:
        proposals = standing.proposals
    else:
        with locked(expedition.pk, game_master, under_way=False) as held:
            # The caller read the battles before the lock, and one may have
            # ended since, or the expedition itself.
            read = workbench.reading(held, game_master)
            proposals = (
                ensure(held, game_master, read=read) if held.is_under_way else ()
            )
    return BenchDrawn(
        read, _workbench_roll(expedition, read, proposals[0]) if proposals else None
    )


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


def shown_total(proposal: RollDue) -> int:
    """The number a roll shows, the dice alone."""
    return sum(proposal.faces)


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
) -> HeldDie:
    """Accept a roll: the one the site threw when the number is its total,
    else one thrown at the table and typed in. Its proposal is spent. What
    is done with the die is the caller's, in the same transaction.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master, whose dashboard it is due on.
        key: The roll (:attr:`DieDue.key`).
        total: The number accepted, the dice alone.
        seen: The roll as the page showed it (:func:`proposal_mark`).

    Returns:
        The die: with its faces when the number accepted is the one the site
        rolled, else a total typed in; and how many times Roll was pressed.

    Raises:
        ExpeditionRefusal: ``total`` is no whole number, or one the dice
            cannot show; the page showed the roll as it no longer is, or did
            not say; or the expedition has ended.
    """
    accepted = whole_total(total)
    with locked(expedition_id, game_master) as expedition:
        _die, proposal = _shown(expedition, game_master, key, seen)
        refuse_unless_shown(DiceRollRules(dice=proposal.dice), accepted)
        rolled = accepted == shown_total(proposal)
        proposal.delete()
        return HeldDie(
            accepted,
            tuple(proposal.faces) if rolled else None,
            # The first throw was made as the roll fell due, with no press.
            rolled_again=proposal.times_rolled - 1,
        )


@dataclass(frozen=True)
class BenchShown:
    """What a page was showing of the workbench when a roll was accepted.

    Attributes:
        seen: The draft (:func:`expeditions.workbench.page_mark`).
        held: How many dice were held.
        asked: The roll asked for (:func:`expeditions.combat.asked_mark`).
        key: The roll (:attr:`DieDue.key`).
        shown: The roll as it stood (:func:`proposal_mark`).
    """

    seen: object
    held: object
    asked: object
    key: object
    shown: object


def accept(
    expedition_id: int, game_master: Any, page: BenchShown, total: object
) -> ExpeditionEvent | workbench.WorkbenchReading:
    """Accept the workbench's roll: the die is held and the next one falls
    due, or, when it was the last, the action is written.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master, whose workbench it is.
        page: What the page was showing.
        total: The number in the roll's box.

    Returns:
        The action's line when that was its last die, else the workbench
        read again.

    Raises:
        ExpeditionRefusal: As :func:`take`,
            :func:`expeditions.workbench.hold_die` and
            :func:`expeditions.workbench.resolve_chosen`. The roll is then
            still waiting to be accepted.
    """
    with locked(expedition_id, game_master):
        die = take(expedition_id, game_master, page.key, total, page.shown)
        read = workbench.hold_die(
            expedition_id, game_master, page.seen, die, page.held, page.asked
        )
        exchange = read.exchange
        if exchange is None or not exchange.complete:
            return read
        return workbench.resolve_chosen(
            expedition_id,
            game_master,
            read.mark,
            len(exchange.stated),
            read.asked_mark,
        )


def accept_all(
    expedition_id: int,
    game_master: Any,
    page: BenchShown,
    total: object,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Accept the workbench's roll and let the site roll every die that
    follows it, and write the action: a whole blow by one press.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master, whose workbench it is.
        page: What the page was showing.
        total: The number in the roll's box.
        roller: What throws the dice that follow; the site's own when not
            given.

    Returns:
        The action's line.

    Raises:
        ExpeditionRefusal: As :func:`take` and
            :func:`expeditions.workbench.resolve_chosen`. The roll is then
            still waiting to be accepted.
    """
    with locked(expedition_id, game_master):
        die = take(expedition_id, game_master, page.key, total, page.shown)
        return workbench.resolve_chosen(
            expedition_id,
            game_master,
            page.seen,
            page.held,
            page.asked,
            accepted=die,
            roller=roller,
        )
