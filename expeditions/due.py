"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

A roll that falls due is thrown at once and shown, and the Game Master
accepts it, rolls it again, or types what the dice at the table showed. What
is shown is a proposal (:class:`expeditions.models.RollDue`): it is not a die
held, so it locks no choice, and it writes no log line. It is a row so that a
refresh or a second tab reads the same faces and never throws again.

Which rolls are due is read from the records each time (:func:`_dice_due`):
the die the combat workbench's chosen attack owes next, which is one Game
Master's; and, for the turn the table is in, each fighter's roll for
initiative that has not been accepted, which is the table's, so that every
Game Master is shown the same set (:func:`expeditions.initiative.owing`).

Only a Game Master or an admin may throw, throw again, accept or type any of
them (:func:`expeditions.services.locked`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.text import capfirst

from battle.models import Battle
from characters.rules import DiceRollRules
from common.rolling import Roller
from common.signed_numbers import signed
from common.wording import fill_with_markup

from . import initiative, workbench
from .combat import (
    MARK_JOINER,
    asked_mark,
    clear_departed,
    keep_initiative,
    seats_at_the_table,
)
from .dice import HeldDie, Owed, refuse_unless_shown, whole_total
from .models import Expedition, ExpeditionEvent, RollDue
from .panels import ARRANGED_PANELS, TURN_PANELS
from .resolve import engine_lines, rolls_kept
from .services import ExpeditionRefusal, MovedOn, locked, refuse_unless_seen
from .wording import words

#: What a key begins with: which of the dashboard's rolls it names.
WORKBENCH_ROLL = "workbench"
INITIATIVE_ROLL = "initiative"

#: What a roll's buttons send, by name: the number accepted; the roll and the
#: proposal the page was showing; and, of the workbench it stood on, the
#: draft, how many dice were held and the roll asked for. A roll for
#: initiative sends the roll asked for too.
TOTAL = "total"
KEY = "key"
SHOWN = "shown"
SEEN = "seen"
HELD = "held"
ASKED = "asked"
#: The rolls of a set accepted together, each with the names above.
SET_OF_ROLLS = "rolls"


@dataclass(frozen=True)
class DieDue:
    """A roll due now.

    Attributes:
        key: Which roll it is. It changes with whatever makes it another
            roll, and with nothing else.
        owed: The dice, what they are for in the engine's word, and what is
            added to them.
        fighter: Whose roll it is, as the page names them, for one of a set;
            ``""`` for the workbench's.
        name: Their name.
    """

    key: str
    owed: Owed
    fighter: str = ""
    name: str = ""


@dataclass(frozen=True)
class RollUrls:
    """Where a roll's three buttons post.

    Attributes:
        roll: Throw it again.
        accept: Take the number in its box.
        accept_all: Take it and let the site roll all that follows; ``""``
            for one of a set, whose Accept all stands once for them all
            (:attr:`RollSet.accept_all`).
    """

    roll: str
    accept: str
    accept_all: str = ""


@dataclass(frozen=True)
class RollView:
    """A roll due as the page draws it (``expeditions/_roll.html``), read
    from its proposal. The script works out nothing of its own: whatever
    number is in the box, what it does is in :attr:`bands`.

    Attributes:
        key: The roll (:attr:`DieDue.key`).
        label: What to throw, what for and what it can show; for one of
            several, whose it is first.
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
        row: Which of its set it is, for one of several (the fighter, as the
            page names them): its element's id ends in it, so what is typed
            in one row and the keyboard's place in it outlast another row's
            going. ``""`` for a roll that stands alone.
        name: Whose it is, for one of several; ``""`` for one alone.
        dice: The dice to throw.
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
    row: str = ""
    name: str = ""
    dice: str = ""

    @property
    def row_label(self) -> SafeString:
        """The label as it is shown on one of several, whose title says what
        they are for: whose it is, set apart, and the dice."""
        return fill_with_markup(
            words().roll.row_label,
            name=format_html("<strong>{}</strong>", self.name),
            roll=self.dice,
        )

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
class RollSet:
    """Several rolls waiting to be accepted together, as the page draws them
    (``expeditions/_roll_set.html``): a row each, and one Accept all.

    Attributes:
        rolls: The rolls, in the order the page lists them.
        accept_all: Where Accept all posts every one of them together
            (:data:`SET_OF_ROLLS`).
    """

    rolls: tuple[RollView, ...]
    accept_all: str


@dataclass(frozen=True)
class BenchDrawn:
    """The combat workbench as one page draws it.

    Attributes:
        read: The workbench.
        roll: The die its chosen attack owes, thrown and waiting to be
            accepted; ``None`` when it owes none, or the page only shows the
            expedition.
        initiative: The rolls for the turn's initiative waiting to be
            accepted, one a fighter; ``None`` when nobody owes one, or the
            page only shows the expedition.
    """

    read: workbench.WorkbenchReading
    roll: RollView | None
    initiative: RollSet | None = None


def _key(*parts: str | int) -> str:
    """What makes a roll the one it is, as one key of a fixed length."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _dice_due(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None = None,
) -> tuple[DieDue, ...]:
    """The rolls due now on a Game Master's dashboard, read from the records:
    their workbench's first, then the table's for initiative. None on an
    expedition that has ended.

    Args:
        expedition: The expedition.
        game_master: Whose dashboard.
        read: The workbench, when the caller has read it already.
    """
    return (
        *_workbench_due(expedition, game_master, read),
        *_initiative_due(expedition),
    )


def _initiative_key(turn: int, fighter: str) -> str:
    """The key of one fighter's roll for one turn's initiative."""
    return _key(INITIATIVE_ROLL, turn, fighter)


def _initiative_due(expedition: Expedition) -> tuple[DieDue, ...]:
    """The rolls for initiative owed for the turn the table is in
    (:func:`expeditions.initiative.owing`); none on an expedition that has
    ended.

    Each belongs to the turn and the fighter. A wound taken since it was
    thrown moves what is added and keeps the die.
    """
    if not expedition.is_under_way:
        return ()
    return tuple(
        DieDue(
            key=_initiative_key(expedition.turn, one.ref),
            owed=one.owed,
            fighter=one.ref,
            name=one.name,
        )
        for one in initiative.owing(
            seats_at_the_table(expedition), initiative.of_turn(expedition) or ()
        )
    )


def _workbench_due(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None = None,
) -> tuple[DieDue, ...]:
    """The die a Game Master's workbench asks for now, if it asks for one.

    It is another roll for another turn, actor, target, option,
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
            owed=exchange.owed,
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
        die.key
        for other in others
        for die in _workbench_due(expedition, other.game_master)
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

    @property
    def for_initiative(self) -> tuple[DieDue, ...]:
        """Those due for the turn's initiative."""
        return tuple(die for die in self.due if die.fighter)

    @property
    def for_the_workbench(self) -> RollDue | None:
        """The workbench's, as it was thrown."""
        return next((self.thrown[die.key] for die in self.due if not die.fighter), None)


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
    record = (roller or Roller()).roll(die.owed.dice, purpose=die.owed.purpose)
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
        The rolls due to that Game Master, their workbench's first, then the
        table's for initiative.

    Raises:
        PermissionDenied: ``game_master`` is not a Game Master or an admin.
    """
    return _ensured(expedition, game_master, read, roller).proposals


def _ensured(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None,
    roller: Roller | None = None,
) -> _Standing:
    """:func:`ensure`, returning what is due beside what is thrown."""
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
                    defaults={"dice": die.owed.dice, "faces": _throw(die, roller)},
                )
        return standing


def proposal_mark(proposal: RollDue) -> str:
    """A roll as a page shows it, which Roll and Accept send back: how many
    times it has been thrown, and its faces."""
    return MARK_JOINER.join(map(str, (proposal.times_rolled, *proposal.faces)))


def _posts_to(expedition: Expedition, name: str) -> str:
    """The address of one of the expedition's endpoints."""
    return reverse(f"expeditions:{name}", args=[expedition.pk])


def _initiative_asked(owed: Owed) -> str:
    """A roll for initiative as its page asked for it: the die, and what was
    added to it, which a wound taken since moves."""
    return MARK_JOINER.join((asked_mark(owed), str(owed.modifier)))


def _initiative_set(expedition: Expedition, standing: _Standing) -> RollSet | None:
    """The rolls for the turn's initiative as the page draws them, in the
    list written before the fight."""
    due = standing.for_initiative
    if not due:
        return None
    said = words().roll
    accept = _posts_to(expedition, "roll_initiative")
    urls = RollUrls(roll=_posts_to(expedition, "reroll"), accept=accept)

    def view(die: DieDue) -> RollView:
        owed, proposal = die.owed, standing.thrown[die.key]
        shown = {"minimum": owed.minimum, "maximum": owed.maximum}
        return RollView(
            key=die.key,
            label=said.row_label.format(
                name=die.name,
                roll=said.label.format(dice=owed.dice, purpose=owed.purpose, **shown),
            ),
            value=shown_total(proposal),
            adds=(
                said.adds.format(modifier=signed(owed.modifier))
                if owed.modifier
                else ""
            ),
            needs="",
            bands=workbench.sum_bands(owed),
            why_not=said.cannot_show.format(dice=owed.dice, **shown),
            mark=proposal_mark(proposal),
            urls=urls,
            sends={ASKED: _initiative_asked(owed)},
            row=die.fighter,
            name=die.name,
            dice=owed.dice,
            **shown,
        )

    return RollSet(rolls=tuple(view(die) for die in due), accept_all=accept)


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
            roll=_posts_to(expedition, "workbench_roll"),
            accept=_posts_to(expedition, "workbench_state"),
            accept_all=_posts_to(expedition, "workbench_resolve"),
        ),
        sends={
            SEEN: read.mark,
            HELD: len(read.exchange.stated),
            ASKED: read.asked_mark,
        },
        minimum=owed.minimum,
        maximum=owed.maximum,
    )


def bench_drawn(
    expedition: Expedition,
    game_master: Any,
    *,
    fights: Mapping[int, Battle] | None = None,
) -> BenchDrawn:
    """The combat workbench for a page or a panel being drawn, with the die
    it owes, and the rolls owed for initiative, thrown if they have not been
    (:func:`ensure`).

    Most pages find every die thrown already and nothing to delete: they read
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
    if not standing.settled:
        with locked(expedition.pk, game_master, under_way=False) as held:
            # The caller read the battles before the lock, and one may have
            # ended since, or the expedition itself.
            read = workbench.reading(held, game_master)
            if not held.is_under_way:
                return BenchDrawn(read, None)
            standing = _ensured(held, game_master, read)
    proposal = standing.for_the_workbench
    return BenchDrawn(
        read,
        None if proposal is None else _workbench_roll(expedition, read, proposal),
        _initiative_set(expedition, standing),
    )


def _shown(
    expedition: Expedition,
    due: Sequence[DieDue],
    key: object,
    seen: object,
    redraw: tuple[str, ...] = ARRANGED_PANELS,
) -> tuple[DieDue, RollDue]:
    """The roll a page names and its proposal, held to being due still and
    to showing what the page showed. Called with the expedition's row locked.

    Args:
        expedition: The expedition.
        due: The rolls due now that the press may name, read under the lock.
        key: The roll.
        seen: The roll as the page showed it.
        redraw: The panels a refusal draws again.

    Raises:
        ExpeditionRefusal: The page did not say what it showed.
        MovedOn: The roll is no longer due, or shows something else.
    """
    die = next((die for die in due if die.key == key), None)
    proposal = None if die is None else expedition.rolls_due.filter(key=die.key).first()
    refuse_unless_seen(
        seen,
        None if proposal is None else proposal_mark(proposal),
        words().roll.moved_on,
        redraw,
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
        due = _dice_due(expedition, game_master)
        # A new turn begun in another tab is one way a roll is no longer due:
        # every panel a turn touches is drawn again.
        die, proposal = _shown(expedition, due, key, seen, TURN_PANELS)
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
    with locked(expedition_id, game_master) as expedition:
        due = _dice_due(expedition, game_master)
        return _spent(_shown(expedition, due, key, seen)[1], total)


def _spent(proposal: RollDue, total: object) -> HeldDie:
    """A roll accepted at ``total``, its proposal deleted (:func:`take`)."""
    accepted = whole_total(total)
    refuse_unless_shown(DiceRollRules(dice=proposal.dice), accepted)
    rolled = accepted == shown_total(proposal)
    proposal.delete()
    return HeldDie(
        accepted,
        tuple(proposal.faces) if rolled else None,
        # The first throw was made as the roll fell due, with no press.
        rolled_again=proposal.times_rolled - 1,
    )


def _take_from_the_bench(
    expedition: Expedition, game_master: Any, page: BenchShown, total: object
) -> HeldDie:
    """:func:`take` for the workbench's own roll, and no other: a fighter's
    die for initiative is never held for a blow. Called with the expedition's
    row locked."""
    due = _workbench_due(expedition, game_master)
    return _spent(_shown(expedition, due, page.key, page.shown)[1], total)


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
    with locked(expedition_id, game_master) as expedition:
        die = _take_from_the_bench(expedition, game_master, page, total)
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
    with locked(expedition_id, game_master) as expedition:
        die = _take_from_the_bench(expedition, game_master, page, total)
        return workbench.resolve_chosen(
            expedition_id,
            game_master,
            page.seen,
            page.held,
            page.asked,
            accepted=die,
            roller=roller,
        )


@dataclass(frozen=True)
class RollShown:
    """One of a set's rolls as a page showed it when it was accepted.

    Attributes:
        key: The roll (:attr:`DieDue.key`).
        total: The number in its box.
        shown: The roll as it stood (:func:`proposal_mark`).
        asked: The roll asked for, what is added to it included
            (:attr:`RollView.sends`).
    """

    key: object
    total: object
    shown: object
    asked: object


def accept_initiative(
    expedition_id: int, game_master: Any, roll: RollShown
) -> ExpeditionEvent:
    """Accept one fighter's roll for the turn's initiative: it is kept, the
    engine orders everyone who has rolled, and a line is written. The rest
    still owe theirs.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts it: any Game Master of the site, for any
            fighter.
        roll: The roll as the page showed it, and the number in its box.

    Returns:
        The line.

    Raises:
        ExpeditionRefusal: The roll is no longer due (accepted or rolled by
            another way, the turn moved on, the fighter fallen or gone) or
            shows something else; what is added to it has changed; the page
            did not say what it showed; the number is none the die can show;
            or the expedition has ended. The roll is then still waiting, if
            it is due.
    """
    with locked(expedition_id, game_master) as expedition:
        clear_departed(expedition, game_master)
        return _accept_for_initiative(
            expedition, game_master, [roll], _initiative_due(expedition)
        )


def accept_all_initiative(
    expedition_id: int, game_master: Any, rolls: Sequence[RollShown]
) -> ExpeditionEvent:
    """Accept every roll owed for the turn's initiative together, each at the
    number in its box, in one line that Undo takes back in one press.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts them: any Game Master of the site.
        rolls: Every roll the page showed, and the number in each box.

    Returns:
        The line.

    Raises:
        ExpeditionRefusal: The page showed other rolls than are owed now, or
            any one of them is refused as :func:`accept_initiative` refuses
            it. None is then taken.
    """
    with locked(expedition_id, game_master) as expedition:
        clear_departed(expedition, game_master)
        due = _initiative_due(expedition)
        if sorted(str(roll.key) for roll in rolls) != sorted(die.key for die in due):
            raise MovedOn(words().refusals.initiative_fighters_moved_on, TURN_PANELS)
        if not due:
            raise ExpeditionRefusal(
                initiative.why_not_roll(seats_at_the_table(expedition))
                or words().refusals.initiative_already_rolled.format(
                    turn=expedition.turn
                )
            )
        return _accept_for_initiative(expedition, game_master, rolls, due)


def _accept_for_initiative(
    expedition: Expedition,
    game_master: Any,
    rolls: Sequence[RollShown],
    due: Sequence[DieDue],
) -> ExpeditionEvent:
    """Take each roll at its number and keep them, in one line. Called with
    the expedition's row locked: a refusal of any one rolls back the rest."""
    dice: dict[str, HeldDie] = {}
    for roll in rolls:
        die, proposal = _shown(expedition, due, roll.key, roll.shown, TURN_PANELS)
        refuse_unless_seen(
            roll.asked,
            _initiative_asked(die.owed),
            words().roll.moved_on,
            TURN_PANELS,
        )
        try:
            dice[die.fighter] = _spent(proposal, roll.total)
        except ExpeditionRefusal as refused:
            # Several boxes stand together: the refusal says whose it is.
            raise ExpeditionRefusal(
                words().refusals.initiative_roll_refused.format(
                    name=die.name, reason=refused
                )
            ) from None
    rolled, answers = initiative.accepted(
        seats_at_the_table(expedition),
        expedition.turn,
        dice,
        initiative.of_turn(expedition) or (),
    )
    return keep_initiative(
        expedition,
        game_master,
        rolled,
        lines=engine_lines(rolled.told, answers),
        rolls=rolls_kept(answers),
    )
