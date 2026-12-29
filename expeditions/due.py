"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

A roll that falls due is thrown at once and shown, and the Game Master
accepts it, rolls it again, or types what the dice at the table showed. What
is shown is a proposal (:class:`expeditions.models.RollDue`): it is not a die
held, so it locks no choice, and it writes no log line. It is a row so that a
refresh or a second tab reads the same faces and never throws again.

Which rolls are due is read from the records each time (:func:`_dice_due`):
the die the combat workbench's chosen attack owes next, which is one Game
Master's; and two sets that are the table's, so that every Game Master is
shown the same: for the turn the table is in, each fighter's roll for
initiative that has not been accepted (:func:`expeditions.initiative.owing`),
and the survival save each dying fighter owes for the turn or the day
(:func:`expeditions.falls.saves_owed`). A save that fails is a death, and
nobody dies until it is accepted.

Of the rolls for initiative, the party's are listed and everybody else's are
folded under one line (issue #596): a player may throw their own, and the rest
are nearly always taken as they fall. Accept all takes them all, and so does
accepting the last of the party's. When a change leaves only the others owing
one, theirs are taken with nothing to press
(:func:`take_the_others_initiative`), by the press that made the change and
never by a page being read.

What is the same for every set is written once: how a row is drawn
(:func:`_roll_set`) and how one roll, or all of them, is taken
(:func:`_accept_from`). A set says what it owes, what each number comes to
and what is written when its rolls are taken (:class:`_KindOfSet`).

Only a Game Master or an admin may throw, throw again, accept or type any of
them (:func:`expeditions.services.locked`).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.text import capfirst

from battle.models import Battle
from battle.profiles import tarmar_engine_profile
from battle.roll_outcomes import ATTACK_PURPOSE
from characters.rules import DiceRollRules
from characters.services import SURVIVAL_SAVE_DICE
from common.rolling import Roller
from common.signed_numbers import signed
from common.wording import fill_with_markup

from . import falls, initiative, workbench
from .combat import (
    MARK_JOINER,
    asked_mark,
    clear_departed,
    keep_initiative,
    seats_at_the_table,
)
from .dice import HeldDie, LowestFaces, Owed, refuse_unless_shown, whole_total
from .models import (
    EVENT_SEQUENCE,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    Expedition,
    ExpeditionEvent,
    RollDue,
    Seat,
)
from .panels import ARRANGED_PANELS, TURN_PANELS
from .resolve import engine_lines, rolls_kept
from .services import (
    ExpeditionRefusal,
    MovedOn,
    live_fights,
    locked,
    refuse_unless_seen,
    turn_began,
)
from .wording import words

#: What a key begins with: which of the dashboard's rolls it names.
WORKBENCH_ROLL = "workbench"
INITIATIVE_ROLL = "initiative"
SAVE_ROLL = "save"

#: What a roll's buttons send, by name: the number accepted; the roll and the
#: proposal the page was showing; and, of the workbench it stood on, the
#: draft, how many dice were held and the roll asked for. A roll of a set
#: sends the roll asked for too.
TOTAL = "total"
KEY = "key"
SHOWN = "shown"
SEEN = "seen"
HELD = "held"
ASKED = "asked"
#: Between the keys of a set's rolls, where a page says which it is showing.
SHOWN_JOINER = " "
#: The rolls of a set accepted together, each with the names above.
SET_OF_ROLLS = "rolls"
#: The folded rolls of the set, which one of the party's sends with its own,
#: for the last of the party's to take with it.
OTHER_ROLLS = "others"


@dataclass(frozen=True)
class DieDue:
    """A roll due now.

    Attributes:
        key: Which roll it is. It changes with whatever makes it another
            roll, and with nothing else.
        owed: The dice, what they are for in the engine's word, and what is
            added to them.
        kind: Which of the dashboard's rolls it is, as its key begins.
        fighter: Whose roll it is, as the page names them, for one of a set;
            ``""`` for the workbench's.
        name: Their name.
        save: The survival save it is for, when it is for one.
        in_party: Whether it is a roll for initiative of one of the party.
    """

    key: str
    owed: Owed
    kind: str = WORKBENCH_ROLL
    fighter: str = ""
    name: str = ""
    save: falls.SaveOwing | None = None
    in_party: bool = False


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
        seats: Every seat its fighter has, as the page names each
            (:attr:`expeditions.falls.SaveOwing.seats`); none but for a
            survival save.
        waits: What is still to be chosen before the roll is thrown, in
            words; ``""`` for one thrown. One that waits is drawn in its
            place with every control off and no number in its box.
        is_folded: Whether it is one of those its set folds under one line
            (:attr:`RollSet.folded`).
        sends_folded_as: The name its Accept sends the set's folded rolls
            under, beside its own; ``""`` for one that sends none.
        takes_folded: Whether its Accept takes those with it, however many
            there are, as the last of the party's does.
    """

    key: str
    label: str
    value: int | None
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
    seats: tuple[str, ...] = ()
    waits: str = ""
    is_folded: bool = False
    sends_folded_as: str = ""
    takes_folded: bool = False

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
    def comes_to(self) -> workbench.Band:
        """What the number the site threw comes to."""
        assert self.value is not None, "a roll that waits comes to nothing yet"
        return next(
            band for band in self.bands if band.lowest <= self.value <= band.highest
        )

    @property
    def is_grave(self) -> bool:
        """Whether a fighter dies of the number the site threw."""
        return not self.waits and self.comes_to.grave

    @property
    def verdict(self) -> str:
        """That, in words; or what a roll not thrown yet waits for."""
        return self.waits or self.comes_to.words

    @property
    def bands_json(self) -> str:
        """The bands for the script: of each, the lowest, the highest, the
        words and whether a fighter dies of it."""
        return json.dumps(
            [[band.lowest, band.highest, band.words, band.grave] for band in self.bands]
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

    @property
    def listed(self) -> tuple[RollView, ...]:
        """Those in view: the party's, of the rolls for initiative, and every
        survival save."""
        return tuple(roll for roll in self.rolls if not roll.is_folded)

    @property
    def folded(self) -> tuple[RollView, ...]:
        """Those folded under one line: everybody else's for initiative."""
        return tuple(roll for roll in self.rolls if roll.is_folded)

    @property
    def fold_line(self) -> str:
        """The line they are folded under, which says how many there are."""
        said = words().combat_panel
        count = len(self.folded)
        line = said.initiative_others_one if count == 1 else said.initiative_others
        return line.format(others=said.others_heading, count=count)

    @property
    def fold_why_not_one(self) -> str:
        """Why nothing is accepted while one number in the shut fold is none
        its dice can show; ``{names}`` is left for the script to fill."""
        return self._fold_why_not(words().combat_panel.initiative_others_why_not_one)

    @property
    def fold_why_not(self) -> str:
        """The same for several."""
        return self._fold_why_not(words().combat_panel.initiative_others_why_not)

    @staticmethod
    def _fold_why_not(sentence: str) -> str:
        return sentence.format(
            others=words().combat_panel.others_heading, names="{names}"
        )

    @property
    def names(self) -> str:
        """Whose rolls they are, joined as the order of movement joins them."""
        return words().combat_panel.initiative_joiner.join(
            roll.name for roll in self.rolls
        )

    @property
    def shown(self) -> str:
        """Which rolls they are, for the page to send back with a press
        (:meth:`not_among`)."""
        return SHOWN_JOINER.join(roll.key for roll in self.rolls)

    def not_among(self, shown: str) -> RollSet | None:
        """The rolls of it that a page was not showing; ``None`` for none.

        Args:
            shown: The rolls it was showing (:attr:`shown`).
        """
        had = set(shown.split(SHOWN_JOINER))
        new = tuple(roll for roll in self.rolls if roll.key not in had)
        return replace(self, rolls=new) if new else None

    def of(self, ref: str) -> RollView | None:
        """The roll of the fighter whose card the page names ``ref``."""
        return next((roll for roll in self.rolls if ref in roll.seats), None)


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
        saves: The survival saves waiting to be accepted, one for each
            fighter dying; ``None`` likewise.
        waiting: The first roll of the attack being set up, not thrown yet:
            every control off, and what is still to be chosen said by it
            (issue #581); ``None`` when no choice is wanting.
    """

    read: workbench.WorkbenchReading
    roll: RollView | None
    initiative: RollSet | None = None
    saves: RollSet | None = None
    waiting: RollView | None = None

    @property
    def shown_roll(self) -> RollView | None:
        """The roll the page draws on the workbench: the one due, or the
        one that waits, in the same place."""
        return self.roll or self.waiting


def _key(*parts: str | int) -> str:
    """What makes a roll the one it is, as one key of a fixed length."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _dice_due(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None = None,
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> tuple[DieDue, ...]:
    """The rolls due now on a Game Master's dashboard, read from the records:
    their workbench's first, then the table's, for initiative and for
    survival saves. None on an expedition that has ended.

    Args:
        expedition: The expedition.
        game_master: Whose dashboard.
        read: The workbench, when the caller has read it already.
        fights: The live battles holding those at the table, when the caller
            has read them already.
    """
    if not expedition.is_under_way:
        return ()
    seats = seats_at_the_table(expedition)
    return (
        *_workbench_due(expedition, game_master, read),
        *_initiative_due(expedition, seats, fights),
        *_saves_due(expedition, seats),
    )


def _initiative_key(turn: int, fighter: str) -> str:
    """The key of one fighter's roll for one turn's initiative."""
    return _key(INITIATIVE_ROLL, turn, fighter)


def _initiative_due(
    expedition: Expedition,
    seats: Sequence[Seat] | None = None,
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> tuple[DieDue, ...]:
    """The rolls for initiative owed for the turn the table is in
    (:func:`expeditions.initiative.owing`); none on an expedition that has
    ended.

    Each belongs to the turn and the fighter. A wound taken since it was
    thrown moves what is added and keeps the die.

    Args:
        expedition: The expedition.
        seats: Every fighter at the table, when the caller has read them.
        fights: The live battles holding them, when the caller has read them.
    """
    if not expedition.is_under_way:
        return ()
    if seats is None:
        seats = seats_at_the_table(expedition)
    if fights is None:
        fights = live_fights(expedition)
    return tuple(
        DieDue(
            key=_initiative_key(expedition.turn, one.ref),
            owed=one.owed,
            kind=INITIATIVE_ROLL,
            fighter=one.ref,
            name=one.name,
            in_party=one.in_party,
        )
        for one in initiative.owing(seats, initiative.of_turn(expedition) or (), fights)
    )


def _saves_due(
    expedition: Expedition, seats: Sequence[Seat] | None = None
) -> tuple[DieDue, ...]:
    """The survival saves owed for the turn or day the table is in
    (:func:`expeditions.falls.saves_owed`); none on an expedition that has
    ended.

    Each belongs to the wounds it is for as well as to the turn and the
    fighter: a wound, healing, a revive or a save made elsewhere asks for
    another roll, or for none (:attr:`expeditions.falls.SaveOwing.occasion`).

    Args:
        expedition: The expedition.
        seats: Every fighter at the table, when the caller has read them.
    """
    if not expedition.is_under_way:
        return ()
    if seats is None:
        seats = seats_at_the_table(expedition)
    saves = falls.saves_owed(expedition, seats)
    if not saves:
        return ()
    asked = LowestFaces()
    asked.roll(SURVIVAL_SAVE_DICE, purpose=words().roll.save_purpose)
    (owed,) = asked.owed
    return tuple(
        DieDue(
            key=_key(SAVE_ROLL, *save.occasion),
            owed=owed,
            kind=SAVE_ROLL,
            fighter=save.ref,
            name=save.name,
            save=save,
        )
        for save in saves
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

    def of_kind(self, kind: str) -> tuple[DieDue, ...]:
        """Those due of one kind (:attr:`DieDue.kind`)."""
        return tuple(die for die in self.due if die.kind == kind)

    @property
    def for_the_workbench(self) -> RollDue | None:
        """The workbench's, as it was thrown."""
        return next(
            (self.thrown[die.key] for die in self.of_kind(WORKBENCH_ROLL)), None
        )


def _standing(
    expedition: Expedition,
    game_master: Any,
    read: workbench.WorkbenchReading | None,
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> _Standing:
    """What is due and what has been thrown, read and nothing written."""
    due = _dice_due(expedition, game_master, read, fights)
    thrown = {row.key: row for row in expedition.rolls_due.all()}
    stale = thrown.keys() - {die.key for die in due}
    if stale:
        stale -= _due_to_others(expedition, game_master)
    return _Standing(due, thrown, stale)


def _throw(die: DieDue, roller: Roller | None) -> list[int]:
    """Throw a roll's dice: their faces, in order."""
    record = (roller or Roller()).roll(die.owed.dice, purpose=die.owed.purpose)
    return list(record.faces)


def _thrown(expedition: Expedition, die: DieDue, roller: Roller | None) -> RollDue:
    """A roll's proposal, thrown now if it has not been. Called with the
    expedition's row locked. The row's own key settles a race the lock did
    not: whoever wrote first is read, and this throw is dropped."""
    proposal, _made = RollDue.objects.get_or_create(
        expedition=expedition,
        key=die.key,
        defaults={"dice": die.owed.dice, "faces": _throw(die, roller)},
    )
    return proposal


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
        table's for initiative, then the survival saves.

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
                standing.thrown[die.key] = _thrown(held, die, roller)
        return standing


def proposal_mark(proposal: RollDue) -> str:
    """A roll as a page shows it, which Roll and Accept send back: how many
    times it has been thrown, and its faces."""
    return MARK_JOINER.join(map(str, (proposal.times_rolled, *proposal.faces)))


def _posts_to(expedition: Expedition, name: str) -> str:
    """The address of one of the expedition's endpoints."""
    return reverse(f"expeditions:{name}", args=[expedition.pk])


def _set_asked(owed: Owed) -> str:
    """A roll of a set as its page asked for it: the dice, and what was added
    to them, which for initiative a wound taken since moves."""
    return MARK_JOINER.join((asked_mark(owed), str(owed.modifier)))


@dataclass(frozen=True)
class _Terms:
    """What a roll of a set is judged by, as its row says it.

    Attributes:
        bands: What each number comes to.
        needs: The number needed; ``""`` when none passes or fails.
        adds: What is added to the dice, or taken off the number needed.
    """

    bands: tuple[workbench.Band, ...]
    needs: str = ""
    adds: str = ""


def _initiative_terms(die: DieDue) -> _Terms:
    """A roll for initiative neither passes nor fails: it adds up."""
    owed = die.owed
    return _Terms(
        bands=workbench.sum_bands(owed),
        adds=(
            words().roll.adds.format(modifier=signed(owed.modifier))
            if owed.modifier
            else ""
        ),
    )


def _save_terms(die: DieDue) -> _Terms:
    """A survival save is made on the number needed or less, and one that is
    failed is a death, which its words say before it is accepted."""
    assert die.save is not None, "a survival save says what it is for"
    said, owed, save = words().roll, die.owed, die.save.save
    most_that_saves = min(save.target, owed.maximum)
    bands = [
        workbench.Band(
            lowest,
            highest,
            verdict.format(name=die.name),
            wins=lives,
            grave=not lives,
        )
        for lowest, highest, verdict, lives in (
            (owed.minimum, most_that_saves, said.save_made, True),
            (max(save.target + 1, owed.minimum), owed.maximum, said.save_failed, False),
        )
        if lowest <= highest
    ]
    return _Terms(
        bands=tuple(bands),
        needs=(
            said.needs_or_less.format(highest=save.target)
            if save.target >= owed.minimum
            else said.save_past_making
        ),
        adds=(
            said.save_penalty.format(
                constitution=save.constitution, penalty=signed(save.penalty)
            )
            if save.penalty
            else ""
        ),
    )


def _roll_set(
    expedition: Expedition, standing: _Standing, kind: _KindOfSet[Any]
) -> RollSet | None:
    """One set of rolls as the page draws it, in the list written before the
    fight; ``None`` when nobody owes one."""
    due = standing.of_kind(kind.kind)
    if not due:
        return None
    said = words().roll
    accept = _posts_to(expedition, kind.accepted_at)
    urls = RollUrls(roll=_posts_to(expedition, "reroll"), accept=accept)
    party = [die for die in due if die.in_party] if kind.folds_others else []

    def view(die: DieDue) -> RollView:
        owed, proposal, terms = die.owed, standing.thrown[die.key], kind.terms(die)
        shown = {"minimum": owed.minimum, "maximum": owed.maximum}
        return RollView(
            key=die.key,
            label=said.row_label.format(
                name=die.name,
                roll=said.label.format(dice=owed.dice, purpose=owed.purpose, **shown),
            ),
            value=shown_total(proposal),
            adds=terms.adds,
            needs=terms.needs,
            bands=terms.bands,
            why_not=said.cannot_show.format(dice=owed.dice, **shown),
            mark=proposal_mark(proposal),
            urls=urls,
            sends={ASKED: _set_asked(owed)},
            row=die.fighter,
            name=die.name,
            dice=owed.dice,
            seats=() if die.save is None else die.save.seats,
            minimum=owed.minimum,
            maximum=owed.maximum,
            is_folded=kind.folds_others and not die.in_party,
            sends_folded_as=OTHER_ROLLS if die in party else "",
            takes_folded=party == [die],
        )

    return RollSet(rolls=tuple(view(die) for die in due), accept_all=accept)


def _workbench_urls(expedition: Expedition) -> RollUrls:
    """Where the workbench's roll posts."""
    return RollUrls(
        roll=_posts_to(expedition, "workbench_roll"),
        accept=_posts_to(expedition, "workbench_state"),
        accept_all=_posts_to(expedition, "workbench_resolve"),
    )


def _workbench_waiting(
    expedition: Expedition, read: workbench.WorkbenchReading
) -> RollView | None:
    """The first roll of the attack being set up on the workbench, before
    everything is chosen for it: nothing is thrown, and its controls are off
    until it is (issue #581). ``None`` when no choice is wanting
    (:attr:`expeditions.workbench.WorkbenchReading.awaits_a_choice`)."""
    if not read.awaits_a_choice:
        return None
    if read.priced and read.exchange is not None and read.exchange.owed is not None:
        owed = read.exchange.owed
    else:
        # No attack chosen yet: the roll every attack begins with.
        asked = LowestFaces()
        asked.roll(
            tarmar_engine_profile().resolution.attack_dice, purpose=ATTACK_PURPOSE
        )
        (owed,) = asked.owed
    return RollView(
        key="",
        label=words().roll.label.format(
            dice=owed.dice,
            purpose=owed.purpose,
            minimum=owed.minimum,
            maximum=owed.maximum,
        ),
        value=None,
        adds="",
        needs="",
        bands=(),
        why_not="",
        mark="",
        urls=_workbench_urls(expedition),
        sends={},
        waits=read.dice_why_not,
        minimum=owed.minimum,
        maximum=owed.maximum,
    )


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
        urls=_workbench_urls(expedition),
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
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> BenchDrawn:
    """The combat workbench for a page or a panel being drawn, with the die
    it owes, and the rolls owed for initiative and the survival saves, thrown
    if they have not been (:func:`ensure`).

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
    standing = _standing(expedition, game_master, read, fights)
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
        _roll_set(expedition, standing, _INITIATIVE),
        _roll_set(expedition, standing, _SAVES),
        _workbench_waiting(expedition, read) if proposal is None else None,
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


@dataclass(frozen=True)
class _KindOfSet[Written]:
    """A set of rolls of one kind: what is that kind's own, and no other's.

    Attributes:
        kind: Its name (:attr:`DieDue.kind`).
        accepted_at: The endpoint its Accept and Accept all post to.
        due: The rolls of it owed now, read from the records.
        terms: What one of them is judged by.
        write: Put the rolls taken on the record and in the log, in the
            order the page lists them. Called with the expedition's row
            locked.
        others_owed: Why Accept all is refused when the page showed other
            rolls than are owed.
        none_owed: Why it is refused when none was shown and none is owed.
        folds_others: Whether the rolls of those outside the party are folded
            under one line, and go with the last of the party's.
    """

    kind: str
    accepted_at: str
    due: Callable[[Expedition], tuple[DieDue, ...]]
    terms: Callable[[DieDue], _Terms]
    write: Callable[[Expedition, Any, Sequence[tuple[DieDue, HeldDie]]], Written]
    others_owed: Callable[[], str]
    none_owed: Callable[[Expedition], str]
    folds_others: bool = False


def _accept_from[Written](
    kind: _KindOfSet[Written],
    expedition_id: int,
    game_master: Any,
    rolls: Sequence[RollShown],
    *,
    every_one: bool,
    others: Sequence[RollShown] | None = None,
) -> Written:
    """Accept rolls of one set, each at the number in its box, and write them
    in one transaction: a refusal of any one takes back the rest.

    Args:
        kind: The set.
        expedition_id: The expedition's primary key.
        game_master: Who accepts them: any Game Master of the site.
        rolls: The rolls as the page showed them, and the numbers.
        every_one: Whether these must be every roll the set owes now.
        others: The folded rolls as the page showed them beside the one
            accepted, which are taken with it, and held to be every other
            roll owed, when it is the last the party owes. ``None`` when the
            page sent none: that one alone is then taken.

    Returns:
        What the set writes.

    Raises:
        ExpeditionRefusal: A roll is no longer due or shows something else;
            what is added to it has changed; the page did not say what it
            showed; the number is none its dice can show; ``every_one`` and
            the page showed other rolls than are owed; or the expedition has
            ended. Every roll still due is then still waiting.
    """
    with locked(expedition_id, game_master) as expedition:
        clear_departed(expedition, game_master)
        due = kind.due(expedition)
        if others is not None and [die.key for die in due if die.in_party] == [
            roll.key for roll in rolls
        ]:
            rolls, every_one = [*rolls, *others], True
        if every_one:
            if sorted(str(roll.key) for roll in rolls) != sorted(
                die.key for die in due
            ):
                raise MovedOn(kind.others_owed(), TURN_PANELS)
            if not due:
                raise ExpeditionRefusal(kind.none_owed(expedition))
        taken = _taken(expedition, rolls, due)
        return kind.write(
            expedition,
            game_master,
            [(die, taken[die.key]) for die in due if die.key in taken],
        )


def _taken(
    expedition: Expedition, rolls: Sequence[RollShown], due: Sequence[DieDue]
) -> dict[str, HeldDie]:
    """Take each roll of a set at its number, by its key."""
    taken = {}
    for roll in rolls:
        die, proposal = _shown(expedition, due, roll.key, roll.shown, TURN_PANELS)
        refuse_unless_seen(
            roll.asked, _set_asked(die.owed), words().roll.moved_on, TURN_PANELS
        )
        try:
            taken[die.key] = _spent(proposal, roll.total)
        except ExpeditionRefusal as refused:
            # Several boxes stand together: the refusal says whose it is.
            raise ExpeditionRefusal(
                words().refusals.roll_of_a_set_refused.format(
                    name=die.name, reason=refused
                )
            ) from None
    return taken


def _write_initiative(
    expedition: Expedition,
    game_master: Any,
    taken: Sequence[tuple[DieDue, HeldDie]],
) -> ExpeditionEvent:
    """Keep rolls for the turn's initiative, in one line."""
    rolled, answers = initiative.accepted(
        seats_at_the_table(expedition),
        expedition.turn,
        {die.fighter: held for die, held in taken},
        initiative.of_turn(expedition) or (),
        live_fights(expedition),
    )
    return keep_initiative(
        expedition,
        game_master,
        rolled,
        lines=engine_lines(rolled.told, answers),
        rolls=rolls_kept(answers),
    )


def _why_no_initiative(expedition: Expedition) -> str:
    """Why nobody owes a roll for the turn's initiative."""
    return initiative.why_not_roll(
        seats_at_the_table(expedition), live_fights(expedition)
    ) or words().refusals.initiative_already_rolled.format(turn=expedition.turn)


def _write_saves(
    expedition: Expedition,
    game_master: Any,
    taken: Sequence[tuple[DieDue, HeldDie]],
) -> tuple[ExpeditionEvent, ...]:
    """Make survival saves, each on its own line: a death is a line of its
    own. Several made together share a mark, by which Undo takes back
    together all it can (:mod:`expeditions.undo`)."""
    together = uuid.uuid4().hex if len(taken) > 1 else ""
    lines = []
    for die, held in taken:
        assert die.save is not None, "a survival save says what it is for"
        lines.append(
            falls.make_accepted_save(
                expedition, game_master, die.save, held, together=together
            )
        )
    return tuple(lines)


_INITIATIVE = _KindOfSet(
    kind=INITIATIVE_ROLL,
    accepted_at="roll_initiative",
    due=_initiative_due,
    terms=_initiative_terms,
    write=_write_initiative,
    others_owed=lambda: words().refusals.initiative_fighters_moved_on,
    none_owed=_why_no_initiative,
    folds_others=True,
)
_SAVES = _KindOfSet(
    kind=SAVE_ROLL,
    accepted_at="fighter_save",
    due=_saves_due,
    terms=_save_terms,
    write=_write_saves,
    others_owed=lambda: words().refusals.saves_owed_moved_on,
    none_owed=lambda _expedition: words().refusals.no_saves_owed,
)


def accept_initiative(
    expedition_id: int,
    game_master: Any,
    roll: RollShown,
    others: Sequence[RollShown] | None = None,
) -> ExpeditionEvent:
    """Accept one fighter's roll for the turn's initiative: it is kept, the
    engine orders everyone who has rolled, and a line is written. The rest
    still owe theirs, but for this: the last roll the party owes takes with
    it everybody else's, folded on the page, in the same line (issue #596).
    Refused as :func:`_accept_from` says; none is then taken.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts it: any Game Master of the site, for any
            fighter.
        roll: The roll as the page showed it, and the number in its box.
        others: The rolls folded on the page, each likewise. Every row of the
            party's sends them, since only the record knows, once its lock is
            held, which of two pressed at once is the last. ``None`` from a
            page that has no fold (one drawn before there was any): everybody
            else's then go on waiting, and nothing typed there is lost.

    Returns:
        The line.
    """
    return _accept_from(
        _INITIATIVE,
        expedition_id,
        game_master,
        [roll],
        every_one=False,
        others=others,
    )


def take_the_others_initiative(
    expedition_id: int, game_master: Any, *, roller: Roller | None = None
) -> ExpeditionEvent | None:
    """Take the rolls for the turn's initiative owed by those outside the
    party, when nobody of the party owes one: a monster that joined in the
    middle of a turn, or one left owing when the last of the party who did
    fell or went away (issue #596). Each is taken at the number the site
    threw, which its line says.

    Asked by the press that made such a change, once it is on the record, and
    never by a page being read, so drawing the dashboard puts nobody in the
    order. It reads who owes a roll again under the expedition's lock, so of
    two presses at once one takes them and the other finds none. Where the
    change was made on no press of the dashboard's (a battle on the hex board
    ended, a member taken off on the party's own page), they wait folded with
    Accept all until the next change.

    Nor are they taken in a turn in which a line of its initiative has been
    undone: they wait, folded, to be accepted, or the Undo would be reversed
    at once.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Whose press it was.
        roller: What throws a die not thrown yet; the site's own when not
            given.

    Returns:
        The line; ``None`` when there was nothing to take.
    """
    with locked(expedition_id, game_master, under_way=False) as expedition:
        # With no roll kept for the turn, any fight to order has one of the
        # party owing theirs: nothing need be seated to know it.
        if initiative.of_turn(expedition) is None:
            return None
        due = _initiative_due(expedition)
        if (
            not due
            or any(die.in_party for die in due)
            or _initiative_was_undone(expedition)
        ):
            return None
        taken = []
        for die in due:
            proposal = _thrown(expedition, die, roller)
            taken.append((die, _spent(proposal, shown_total(proposal))))
        return _write_initiative(expedition, game_master, taken)


def _initiative_was_undone(expedition: Expedition) -> bool:
    """Whether a line of the initiative of the turn the table is in has been
    undone."""
    return expedition.events.filter(
        kind__in=(KIND_INITIATIVE_ROLLED, KIND_INITIATIVE_SET),
        undone_at__isnull=False,
        **{f"{EVENT_SEQUENCE}__gt": turn_began(expedition)},
    ).exists()


def accept_all_initiative(
    expedition_id: int, game_master: Any, rolls: Sequence[RollShown]
) -> ExpeditionEvent:
    """Accept every roll owed for the turn's initiative together, each at the
    number in its box, in one line that Undo takes back in one press. Refused
    as :func:`_accept_from` says; none is then taken.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts them: any Game Master of the site.
        rolls: Every roll the page showed, and the number in each box.

    Returns:
        The line.
    """
    return _accept_from(_INITIATIVE, expedition_id, game_master, rolls, every_one=True)


def accept_save(
    expedition_id: int, game_master: Any, roll: RollShown
) -> ExpeditionEvent:
    """Accept one fighter's survival save, made or failed, and write its
    line. A save failed is a death. Refused as :func:`_accept_from` says.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts it: any Game Master of the site.
        roll: The save as the page showed it, and the number in its box.

    Returns:
        The line.

    Raises:
        CharacterChangeError: The character is on a live board by now, whose
            own turn rolls it.
    """
    (line,) = _accept_from(_SAVES, expedition_id, game_master, [roll], every_one=False)
    return line


def accept_all_saves(
    expedition_id: int, game_master: Any, rolls: Sequence[RollShown]
) -> tuple[ExpeditionEvent, ...]:
    """Accept every survival save owed together, each at the number in its
    box, with a line for each. Refused as :func:`accept_save` is; nobody has
    then saved or died.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who accepts them: any Game Master of the site.
        rolls: Every save the page showed, and the number in each box.

    Returns:
        The lines, in the order the page lists the saves.
    """
    return _accept_from(_SAVES, expedition_id, game_master, rolls, every_one=True)
