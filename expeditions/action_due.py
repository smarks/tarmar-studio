"""Every die of an action, thrown before the action is accepted: the server
side of the workbench's Action Resolution panel.

Once an action is chosen on the combat workbench, all the dice it asks for
are thrown and kept (:class:`expeditions.models.ActionDue`), and the page
shows them with what they do. The Game Master throws any again, types what
the dice at the table showed, sets the points the target loses, and accepts:
only then is anything written at the table.

**Which rolls there are** is never decided here. The action is played whole
on scratch figures by the engine, whose rolls are answered by their place in
the action (:class:`expeditions.dice.SlotDice`), and the rows are whatever
it asked for, in its order. Points set by hand are played too
(:class:`expeditions.damage_set.SetDamageRunner`), since a loss can bring a
second shot about or prevent it.

**A die is thrown by a press, never by drawing a page.** The press that
completes the choice calls :func:`throw`; :func:`change` and :func:`roll`
throw whatever their own change brings about. :func:`reading` writes
nothing: where a die is wanting (a monster's stat block came to roll other
dice since, say) it stops at that roll and shows it still to be thrown.

**Accept** (:func:`accept`) takes the numbers in the boxes with it, and
records only a result the page has shown. The choices, the dice and what
they do must all be as the page had them, and a number typed that brings
another result is kept and shown, and nothing is recorded.

Only a Game Master or an admin may do any of it
(:func:`expeditions.services.locked`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from battle.models import BattleEvent
from battle.roll_lines import (
    DAMAGE_PURPOSE,
    OUTCOME_KEY,
    PURPOSE_KEY,
    ROLL_UNDER_KEY,
)
from battle.roll_outcomes import ATTACK_PURPOSE
from characters.rules import DiceRollRules
from common.rolling import Roller

from . import free_options, workbench
from .combat import (
    ATTACKER_ID,
    TARGET_ID,
    laid_attack,
    lay_own,
    lowest_winning_face,
    seats_at_the_table,
    table_mark,
)
from .damage_set import (
    LOSS_BODY,
    LOSS_FATIGUE,
    PAYLOAD_RULES_LOSS,
    PAYLOAD_SET_LOSS,
    SetDamageRunner,
    record_holds,
    whole_number,
)
from .dice import (
    DieOwed,
    HeldDie,
    LowestFaces,
    SlotDice,
    SlotDie,
    SlotRoll,
    refuse_unless_shown,
    whole_total,
)
from .log_entries import names_among
from .models import ActionDue, Expedition, ExpeditionEvent, Seat, Workbench
from .panels import ACTION_PANELS
from .resolve import (
    BODY_LOST,
    FATIGUE_LOST,
    PAYLOAD_SEATS,
    SetLoss,
    engine_lines,
    own_option,
)
from .seating import NOBODY, seat_name, seat_ref, seated
from .services import ExpeditionRefusal, MovedOn, locked, refuse_unless_seen
from .table import ENGINE_EVENT_TYPE, ENGINE_PAYLOAD, Table, TableRunner, play
from .wording import words

#: The Fatigue and the Body a figure loses.
Loss = tuple[int, int]
NO_LOSS: Loss = (0, 0)


@dataclass(frozen=True)
class DieRow:
    """One roll of the action, as the panel shows it.

    Attributes:
        slot: Its place in the action, which names its box and its Roll.
        attack: Which of the action's attacks it belongs to, from 1; 0 for a
            roll before any.
        kind: What it is for, in the engine's word alone.
        place: Which of its kind it is in that attack, from 1.
        dice: The dice alone (``"1d20"``).
        minimum: The least they can show.
        maximum: The most.
        modifier: What the action adds to them.
        target_number: What the roll is made against, or ``None``.
        outcome: What the engine makes of it (``"hit"``), or ``""``.
        total: What the dice show; ``None`` while they are to be thrown.
        rolled_again: How many times Roll was pressed for it.
        replaced: That it was thrown again because the action came to ask
            for other dice, in words; or ``""``.
        roll_under: Whether a low roll makes it, as the engine told it.
    """

    slot: str
    attack: int
    kind: str
    place: int
    dice: str
    minimum: int
    maximum: int
    modifier: int
    target_number: int | None
    outcome: str = ""
    total: int | None = None
    rolled_again: int = 0
    replaced: str = ""
    roll_under: bool = False


@dataclass(frozen=True)
class ActionReading:
    """The action chosen, with its dice and what they do. While a die is to be
    thrown it says nothing of what they do.

    Attributes:
        key: Which choice the dice are for, which every press sends back.
        revision: How many times its numbers have changed; sent back too.
        result: A mark of what the action does as shown; sent back too. Two
            numbers that do the same share it: a 15 and a 16 that both hit.
        rows: The rolls the action asks for, in the engine's order. While
            one is to be thrown it is the last, since what follows depends
            on it.
        waiting: Whether a die is still to be thrown: one of the rows', or
            one that only what the dice alone give rests on, while points
            set keep the action from asking for it.
        aimed: Whether the action strikes a target, whose points may be set.
        unneeded: For each attack that brought no damage roll, the one a
            hit would have made, whose number does nothing; in the attacks'
            order.
        dice_loss: The Fatigue and the Body the dice take from the target.
        loss: What the target loses: what was set, or what the dice take.
        loss_is_set: Whether the Game Master set it.
        attacker_loss: What the action takes from its actor.
        told: The engine's events for the action, in order.
        lines: Its lines, as the engine tells them. Where points are set the
            log has one more, saying what the dice gave.
        names: What the fighters and the weapons on its table are called.
    """

    key: str
    revision: int
    result: str
    rows: tuple[DieRow, ...]
    waiting: bool
    aimed: bool
    unneeded: tuple[DieRow, ...] = ()
    dice_loss: Loss = NO_LOSS
    loss: Loss = NO_LOSS
    loss_is_set: bool = False
    attacker_loss: Loss = NO_LOSS
    told: Sequence[dict[str, Any]] = ()
    lines: Sequence[str] = ()
    names: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Shown:
    """What a press's page was showing, off the request.

    Attributes:
        seen: The choices (:attr:`expeditions.workbench.WorkbenchReading.mark`).
        key: :attr:`ActionReading.key`.
        revision: :attr:`ActionReading.revision`.
        result: :attr:`ActionReading.result`.
    """

    seen: object
    key: object
    revision: object
    result: object


@dataclass(frozen=True)
class _Action:
    """The action chosen, laid once on scratch figures; every playing of it
    is on a copy.

    Attributes:
        laid: The table, the actor its first figure and a target its second.
        option: The engine's option; ``None`` for one that takes no action.
        free: The code of one that does not (:mod:`expeditions.free_options`),
            which the engine's menu does not have; else ``""``.
        modifier: The Game Master's modifier to its attacks.
        target: The seat of whom it strikes; ``None`` for an action aimed
            at nobody.
    """

    laid: Table
    option: Any
    modifier: int
    target: Seat | None
    free: str = ""


@dataclass(frozen=True)
class _Played:
    """The action played through once (:func:`_play`)."""

    dice: SlotDice
    after: Table
    told: list[dict[str, Any]]
    losses: tuple[Loss, ...]

    @property
    def target_loss(self) -> Loss:
        """What the second figure lost; nothing where there is none."""
        return self.losses[1] if len(self.losses) > 1 else NO_LOSS


@dataclass
class _Bench:
    """What a press works on: the choice read in the lock, and its dice."""

    expedition: Expedition
    game_master: Any
    draft: Workbench
    read: workbench.WorkbenchReading
    due: ActionDue
    action: _Action
    now: ActionReading


def _key(expedition: Expedition, read: workbench.WorkbenchReading) -> str:
    """Which choice of action dice are thrown for. The response, the side,
    the range and the modifier are not in it: they move the numbers needed,
    and the dice stay. So the option is in it by what it is and not by the
    engine's letter, which changes with the side. A weapon thrown once a
    range is given is a shot, and so another action than the blow."""
    parts = (expedition.turn, read.actor, read.target, read.option_identity)
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _due_for(expedition: Expedition, read: workbench.WorkbenchReading) -> ActionDue:
    """The dice kept for the choice, or a row not saved that holds none."""
    key = _key(expedition, read)
    return expedition.actions_due.filter(key=key).first() or ActionDue(
        expedition=expedition, key=key, actor=read.actor, target=read.target
    )


def _dice_of(due: ActionDue) -> dict[str, SlotDie]:
    """The dice kept for a choice, by slot."""
    return {slot: SlotDie.read(kept) for slot, kept in due.rolls.items()}


def _set_loss_of(due: ActionDue, action: _Action) -> Loss | None:
    """What the Game Master set the target to lose; ``None`` while the dice
    decide, and for an action that strikes nobody."""
    if action.target is None or due.set_fatigue is None or due.set_body is None:
        return None
    return due.set_fatigue, due.set_body


def _lay(expedition: Expedition, read: workbench.WorkbenchReading) -> _Action:
    """Seat the fighters and lay the action chosen, once for a whole draw."""
    if read.target == NOBODY or read.takes_no_action:
        (seat,) = (
            seat
            for seat in seats_at_the_table(expedition)
            if seat_ref(seat) == read.actor
        )
        figure = seated(seat, ATTACKER_ID)
        laid = Table(state=lay_own(seat, figure), arc_placed=True)
        if read.takes_no_action:
            return _Action(laid, None, 0, None, free=read.letter)
        return _Action(laid, own_option(laid.state, figure, read.letter), 0, None)
    assert read.exchange is not None, "a fighter chosen as the target is read"
    pairing = read.exchange.pairing
    laid, option = laid_attack(
        pairing, read.letter, read.response if read.priced else None
    )
    target = pairing.target if option.target_id == TARGET_ID else None
    return _Action(laid, option, pairing.modifier, target)


def _runner_for(loss: Loss | None) -> Any:
    """What plays the action: the table's own runner, or one told the loss
    set."""
    if loss is None:
        return TableRunner
    return partial(SetDamageRunner, set_on=TARGET_ID, fatigue=loss[0], body=loss[1])


def _play(action: _Action, dice: SlotDice, loss: Loss | None = None) -> _Played:
    """Play the action through on a copy of its table.

    Raises:
        DieOwed: The dice have no roller, and one is wanting.
    """
    state = deepcopy(action.laid.state)
    figures = state.combatants[:2] if action.target else state.combatants[:1]
    before = [(figure.fatigue, figure.body) for figure in figures]
    if action.free:
        free_options.play(figures[0], action.free)
        after = replace(action.laid, state=state)
        return _Played(dice=dice, after=after, told=[], losses=(NO_LOSS,))
    told = play(
        state,
        figures[0],
        action.option,
        dice,
        modifier=action.modifier,
        runner=_runner_for(loss),
    )
    return _Played(
        dice=dice,
        after=replace(action.laid, state=state),
        told=told,
        losses=tuple(
            (fatigue - figure.fatigue, body - figure.body)
            for figure, (fatigue, body) in zip(figures, before, strict=True)
        ),
    )


def _row(asked: SlotRoll) -> DieRow:
    """A roll before anything is known of its number."""
    owed = asked.owed
    return DieRow(
        slot=asked.slot,
        attack=asked.attack,
        kind=owed.purpose,
        place=asked.place,
        dice=owed.dice,
        minimum=owed.minimum,
        maximum=owed.maximum,
        modifier=owed.modifier,
        target_number=asked.target_number,
    )


def _with_die(row: DieRow, held: SlotDie) -> DieRow:
    """A row with the die that answers it."""
    return replace(
        row,
        total=held.die.total,
        rolled_again=held.die.rolled_again,
        replaced=(
            words().action_panel.die_replaced.format(was=held.replaced, dice=held.dice)
            if held.replaced
            else ""
        ),
    )


def _rows(played: _Played, unthrown: Collection[str]) -> tuple[DieRow, ...]:
    """The rolls of an action played, each with its die and what the engine
    made of it, as far as the first of those not thrown yet."""
    judged = [
        event[ENGINE_PAYLOAD]
        for event in played.told
        if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL
    ]
    rows = []
    for asked in played.dice.asked:
        if asked.slot in unthrown:
            return (*rows, _row(asked))
        row = _with_die(_row(asked), asked.held)
        # The engine tells its rolls in the order it asks for them, though a
        # roll it does not tell has no line to read.
        if judged and judged[0][PURPOSE_KEY] == asked.owed.purpose:
            judgement = judged.pop(0)
            row = replace(
                row,
                outcome=judgement[OUTCOME_KEY] or "",
                roll_under=bool(judgement[ROLL_UNDER_KEY]),
            )
        rows.append(row)
    return tuple(rows)


def _unneeded(
    action: _Action, played: _Played, loss: Loss | None
) -> tuple[DieRow, ...]:
    """The damage roll a hit would have made, for each attack that brought
    none, with the die its slot holds, if any; ``loss`` is what it was played
    with (:func:`_play`)."""
    asked = played.dice.asked
    hurt = {roll.attack for roll in asked if roll.owed.purpose == DAMAGE_PURPOSE}
    rows = (
        _damage_of_a_hit(action, played, roll, loss)
        for roll in asked
        if roll.owed.purpose == ATTACK_PURPOSE and roll.attack not in hurt
    )
    return tuple(row for row in rows if row is not None)


def _damage_of_a_hit(
    action: _Action, played: _Played, attack: SlotRoll, loss: Loss | None
) -> DieRow | None:
    """An attack's first damage roll had it hit: found by playing the action
    again with the lowest number that hits in the attack's place."""
    assert attack.target_number is not None, "an attack is rolled against a number"
    hits = lowest_winning_face(attack.target_number, attack.owed.modifier)
    a_hit = {**played.dice.kept, attack.slot: SlotDie(attack.owed.dice, HeldDie(hits))}
    probe = _play(action, SlotDice(a_hit, LowestFaces()), loss)
    damage = next(
        (
            roll
            for roll in probe.dice.asked
            if roll.attack == attack.attack and roll.owed.purpose == DAMAGE_PURPOSE
        ),
        None,
    )
    if damage is None:
        return None
    row = _row(damage)
    held = played.dice.kept.get(damage.slot)
    return _with_die(row, held) if held and held.dice == row.dice else row


def _wanting(played: _Played) -> set[str]:
    """The slots no die was kept for when the action was played."""
    return {asked.slot for asked in played.dice.asked if asked.thrown_now}


def _read(due: ActionDue, action: _Action) -> ActionReading:
    """The action with the dice and the points as they are kept. A die
    wanting is played at its lowest face, so that the engine can finish, and
    nothing that rests on it is shown."""
    kept, set_loss = _dice_of(due), _set_loss_of(due, action)
    played = _play(action, SlotDice(kept, LowestFaces()), set_loss)
    by_dice = (
        played if set_loss is None else _play(action, SlotDice(kept, LowestFaces()))
    )
    rows = _rows(played, _wanting(played))
    waiting = bool(_wanting(played) or _wanting(by_dice))
    # The table is left the same by a miss and then a hit as by a hit and then
    # a miss, where the damage is all stopped; and by points set as by dice
    # that give as many.
    does = [
        [row.outcome for row in rows],
        set_loss,
        table_mark(played.after),
    ]
    shown = ActionReading(
        key=due.key,
        revision=due.revision,
        result=hashlib.sha256(json.dumps(does).encode()).hexdigest(),
        rows=rows,
        waiting=waiting,
        aimed=action.target is not None,
        loss=set_loss or NO_LOSS,
        loss_is_set=set_loss is not None,
    )
    if waiting:
        return shown
    return replace(
        shown,
        unneeded=_unneeded(action, played, set_loss),
        dice_loss=by_dice.target_loss,
        loss=played.target_loss,
        attacker_loss=played.losses[0],
        told=played.told,
        lines=engine_lines(played.told, played.dice),
        names=names_among(
            action.laid.state.combatants,
            [lying.weapon for lying in action.laid.state.ground_weapons],
        ),
    )


def reading(
    expedition: Expedition, read: workbench.WorkbenchReading
) -> ActionReading | None:
    """The action chosen on a workbench with its dice, for a page to draw.
    Nothing is thrown and nothing is written.

    Args:
        expedition: The expedition.
        read: The workbench, read.

    Returns:
        The action, or ``None`` while there is none to throw for
        (:func:`expeditions.workbench.action_why_not` says why).
    """
    if workbench.action_why_not(read):
        return None
    return _read(_due_for(expedition, read), _lay(expedition, read))


def _throw_owed(
    due: ActionDue,
    action: _Action,
    roller: Roller | None,
    again: Collection[str] = (),
) -> bool:
    """Throw each die the action asks for and has not, and those a press
    throws again, with the points as they are set. The row is changed and not
    saved.

    Returns:
        Whether any was thrown.
    """
    kept, set_loss = _dice_of(due), _set_loss_of(due, action)
    dice = SlotDice(kept, roller or Roller(), again=again)
    _play(action, dice, set_loss)
    dice.throw_the_rest()
    if set_loss is not None:
        # What the dice alone give is said beside points set, and may rest
        # on a roll the points keep from being asked for.
        dice = SlotDice(dice.kept, roller or Roller())
        _play(action, dice)
    if dice.kept == kept:
        return False
    due.rolls = {slot: die.kept() for slot, die in dice.kept.items()}
    return True


def _changed(due: ActionDue) -> None:
    """Keep the numbers as they now are, as another revision of them."""
    due.revision += 1
    due.save()


def throw(
    expedition_id: int,
    game_master: Any,
    *,
    shown: Shown | None = None,
    roller: Roller | None = None,
) -> ActionReading | None:
    """Throw each die the action chosen asks for and has not yet: what the
    press that completes a choice does after it, in the same transaction.
    Dice thrown for the same choice before are kept.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Whose workbench it is.
        shown: What the page showed, for a press on the panel; ``None`` within
            the press that made the choice.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The action with its dice, or ``None`` while there is none to throw
        for.
    """
    with locked(expedition_id, game_master) as expedition:
        if shown is not None:
            _as_shown(expedition, game_master, shown)
        read = workbench.reading(expedition, game_master)
        if workbench.action_why_not(read):
            return None
        due, action = _due_for(expedition, read), _lay(expedition, read)
        if _throw_owed(due, action, roller):
            _changed(due)
        return _read(due, action)


def _as_shown(expedition: Expedition, game_master: Any, shown: Shown) -> _Bench:
    """The choice and its dice for a press, held to what its page showed.
    Called first, in the expedition's lock.

    Raises:
        ExpeditionRefusal: There is no action to throw for now, in the words
            the page shows.
        MovedOn: The page showed other choices, other dice, or another
            result of the same dice; or an action whose option is no longer
            offered, a fighter having since gone down, stood up, been made
            ready or changed weapons.
    """
    said = words().action_panel
    draft, fights = workbench.draft_as_shown(
        expedition, game_master, shown.seen, ACTION_PANELS
    )
    read = workbench.reading(expedition, game_master, draft, fights=fights)
    if shown.key and draft.letter and read.target and not read.letter:
        raise MovedOn(words().refusals.workbench_moved_on, ACTION_PANELS)
    if why_not := workbench.action_why_not(read):
        raise ExpeditionRefusal(why_not)
    due = _due_for(expedition, read)
    action = _lay(expedition, read)
    now = _read(due, action)
    moved_on = said.moved_on if now.rows else said.no_rolls_moved_on
    refuse_unless_seen(shown.key, due.key, moved_on, ACTION_PANELS)
    refuse_unless_seen(shown.revision, due.revision, moved_on, ACTION_PANELS)
    refuse_unless_seen(shown.result, now.result, said.result_moved_on, ACTION_PANELS)
    return _Bench(expedition, game_master, draft, read, due, action, now)


def _take_numbers(
    bench: _Bench,
    totals: Mapping[str, object],
    points: tuple[object, object] | None,
    roller: Roller | None,
) -> bool:
    """Keep the numbers sent that differ from those shown, and throw what
    they bring about.

    A total that differs is one typed in, and lets go of points set before,
    which were set for other dice. Points that differ from those shown are
    set, unless they are what the dice give.

    Returns:
        Whether any number changed.

    Raises:
        ExpeditionRefusal: A total its dice cannot show, or points that are
            no whole number from 0 up or more than the target's record can
            hold.
        MovedOn: A total for a roll the action does not ask for.
    """
    due, now = bench.due, bench.now
    rows = {row.slot: row for row in now.rows}
    typed: dict[str, SlotDie] = {}
    for slot, given in totals.items():
        row = rows.get(slot)
        if row is None:
            raise MovedOn(words().action_panel.moved_on, ACTION_PANELS)
        total = whole_total(given)
        if total != row.total:
            refuse_unless_shown(DiceRollRules(dice=row.dice), total)
            typed[slot] = SlotDie(row.dice, HeldDie(total, None, row.rolled_again))
    loss = None if points is None or points == now.loss else _loss(bench.action, points)
    if not typed and loss is None:
        return False
    if typed:
        due.rolls = {
            **due.rolls,
            **{slot: die.kept() for slot, die in typed.items()},
        }
        due.set_fatigue = due.set_body = None
    _throw_owed(due, bench.action, roller)
    if loss is not None:
        by_dice = _read(due, bench.action).dice_loss
        due.set_fatigue, due.set_body = (None, None) if loss == by_dice else loss
        _throw_owed(due, bench.action, roller)
    _changed(due)
    return True


def _loss(action: _Action, points: tuple[object, object]) -> Loss:
    """The points sent, held to what may be set.

    Raises:
        ExpeditionRefusal: The action strikes nobody, a loss is no whole
            number from 0 up, or the target's record cannot hold it.
    """
    refusals = words().refusals
    if action.target is None:
        raise ExpeditionRefusal(refusals.damage_set_not_aimed)
    fatigue, body = whole_number(points[0]), whole_number(points[1])
    if fatigue is None or body is None or min(fatigue, body) < 0:
        raise ExpeditionRefusal(refusals.damage_set_amount)
    if not record_holds(action.target, NO_LOSS, (fatigue, body)):
        raise ExpeditionRefusal(
            refusals.damage_set_past_record.format(target=seat_name(action.target))
        )
    return fatigue, body


def change(
    expedition_id: int,
    game_master: Any,
    shown: Shown,
    totals: Mapping[str, object],
    points: tuple[object, object] | None = None,
    *,
    roller: Roller | None = None,
) -> ActionReading:
    """Keep the numbers in the panel's boxes: what leaving a box does.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master pressing.
        shown: What the page showed.
        totals: What each box of a roll holds, by slot. One that holds what
            the page showed changes nothing.
        points: The Fatigue and the Body in the points boxes; ``None`` where
            the page has none.
        roller: What throws a die the numbers bring about.

    Returns:
        The action with its dice as they now are.

    Raises:
        ExpeditionRefusal: No action to throw for, or a number refused
            (:func:`_take_numbers`).
        MovedOn: The page no longer shows what is so (:func:`_as_shown`).
    """
    with locked(expedition_id, game_master) as expedition:
        bench = _as_shown(expedition, game_master, shown)
        _take_numbers(bench, totals, points, roller)
        return _read(bench.due, bench.action)


def roll(
    expedition_id: int,
    game_master: Any,
    shown: Shown,
    slot: str | None = None,
    *,
    roller: Roller | None = None,
) -> ActionReading:
    """Throw one roll again, or all of them, with whatever that brings
    about. Points set by hand are let go: they were set for other dice.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master pressing.
        shown: What the page showed.
        slot: Which roll; ``None`` for every die the choice holds, those a
            miss leaves unneeded among them.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The action with its dice as they now are.

    Raises:
        ExpeditionRefusal: No action to throw for.
        MovedOn: The page no longer shows what is so (:func:`_as_shown`), or
            the action does not ask for that roll.
    """
    with locked(expedition_id, game_master) as expedition:
        bench = _as_shown(expedition, game_master, shown)
        due = bench.due
        if slot is not None and slot not in {row.slot for row in bench.now.rows}:
            raise MovedOn(words().action_panel.moved_on, ACTION_PANELS)
        again = set(due.rolls) if slot is None else {slot} & set(due.rolls)
        due.set_fatigue = due.set_body = None
        _throw_owed(due, bench.action, roller, again)
        _changed(due)
        return _read(due, bench.action)


def accept(
    expedition_id: int,
    game_master: Any,
    shown: Shown,
    totals: Mapping[str, object],
    points: tuple[object, object] | None = None,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Accept the action as shown and write it: the choices committed, the
    wounds and the line written, and the workbench moved on, in one
    transaction.

    Args:
        expedition_id: The expedition's primary key.
        game_master: The Game Master pressing.
        shown: What the page showed.
        totals: As :func:`change` takes them.
        points: As :func:`change` takes them.
        roller: What throws a die the numbers bring about.

    Returns:
        The action's line.

    Raises:
        ExpeditionRefusal: No action to take, a number refused, a die still
            to be thrown, or a refusal of the resolving's.
        MovedOn: The page no longer shows what is so; or a number sent
            brings another result than it showed, which is kept, to be
            looked at and accepted. Nothing is recorded either way.
    """
    with locked(expedition_id, game_master) as expedition:
        bench = _as_shown(expedition, game_master, shown)
        if _take_numbers(bench, totals, points, roller):
            bench.now = _read(bench.due, bench.action)
        if bench.now.waiting:
            raise ExpeditionRefusal(words().action_panel.still_to_roll)
        if bench.now.result == shown.result:
            return _record(bench)
    # Raised once the lock's transaction has kept the number.
    raise MovedOn(words().action_panel.number_changed, ACTION_PANELS)


def _record(bench: _Bench) -> ExpeditionEvent:
    """Write the action, and hold what was written to what was shown: it is
    played again on the records the commit leaves, not on scratch ones. One
    that takes no action rolls nothing, takes nothing from anybody and commits
    no choice, so what was shown is what is written.

    Raises:
        MovedOn: It asked for other dice or did something else, and is
            rolled back.
    """
    now, action = bench.now, bench.action
    dice = SlotDice(_dice_of(bench.due))
    changed = MovedOn(words().action_panel.result_moved_on, ACTION_PANELS)
    try:
        event = workbench.take_action(
            bench.expedition,
            bench.game_master,
            bench.draft,
            bench.read,
            dice,
            set_loss=_set_loss(action, now) if now.loss_is_set else None,
        )
    except DieOwed:
        raise changed from None
    if action.free:
        return event
    did = [
        (part[FATIGUE_LOST], part[BODY_LOST]) for part in event.payload[PAYLOAD_SEATS]
    ]
    showed = [now.attacker_loss, now.loss][: len(did)]
    if [asked.slot for asked in dice.asked] != [
        row.slot for row in now.rows
    ] or did != showed:
        raise changed
    return event


def _set_loss(action: _Action, now: ActionReading) -> SetLoss:
    """The points set, as the resolving takes them, held once more to what
    the target's record can hold: it may have been wounded since."""
    _loss(action, now.loss)
    return SetLoss(
        runner=_runner_for(now.loss),
        payload={
            PAYLOAD_RULES_LOSS: _loss_kept(now.dice_loss),
            PAYLOAD_SET_LOSS: _loss_kept(now.loss),
        },
        line=words().log.damage_by_dice.format(
            fatigue=now.dice_loss[0], body=now.dice_loss[1]
        ),
    )


def _loss_kept(loss: Loss) -> dict[str, int]:
    return {LOSS_FATIGUE: loss[0], LOSS_BODY: loss[1]}
