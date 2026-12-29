"""The workbench's Action Resolution panel as the page draws it (issue #594):
the action chosen, its dice and what they do, in the page's words.

What the dice are and what they do is :mod:`expeditions.action_due`'s and the
engine's. This module only names each roll, says what it needs and what came
of it, and says which of the panel's boxes are in use. It throws nothing and
writes nothing.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, replace
from itertools import groupby

import tarmar_rules
from django.utils.text import capfirst
from tarmar_engine.engine import ATTACK_HIT, ATTACK_MISS

from battle.models import BattleEvent
from battle.roll_lines import DAMAGE_PURPOSE
from battle.roll_outcomes import ATTACK_PURPOSE

from . import action_due, workbench
from .action_due import ActionReading, DieRow, Loss
from .combat import CONFIRM_PURPOSE, FUMBLE, lowest_winning_face
from .dice import dice_in_words
from .models import Expedition
from .table import ENGINE_EVENT_TYPE
from .wording import words

#: How a verdict reads, as the page's outcome classes name it.
GOOD = "good"
BAD = "bad"
PLAIN = "plain"

#: The engine's lines the panel says otherwise: each roll's in its row, the
#: blow's in the attack's, and the damage's in the points.
_SAID_IN_THE_ROWS = frozenset(
    {BattleEvent.ROLL, BattleEvent.ACTION, BattleEvent.DAMAGE}
)

#: What the engine adds to a line in brackets: numbers, the rule applied, or
#: who is to settle it. The log keeps it; the panel says the effect alone.
_ASIDE = re.compile(r" \([^()]*\)")


@dataclass(frozen=True)
class RowView:
    """One roll of the panel.

    Attributes:
        slot: Its place in the action (:attr:`DieRow.slot`), which names its
            box and its Roll; the purpose alone while nothing is chosen.
        title: What it is for.
        needs: What it needs, or what it throws.
        total: The number in its box; ``None`` for an empty one.
        minimum: The least the dice can show.
        maximum: The most.
        cannot_show: Said of a number they cannot.
        verdict: What came of it; ``""`` for a roll that only adds up.
        tone: :data:`GOOD`, :data:`BAD` or :data:`PLAIN`.
        typed_for: Which throw of which die a number typed in the box is for.
        replaced: That the dice changed and were thrown again, or ``""``.
        is_off: Whether its number does nothing, so that its controls are
            gray.
        has_points: Whether the points lost stand beside it.
    """

    slot: str
    title: str
    needs: str = ""
    total: int | None = None
    minimum: int = 0
    maximum: int = 0
    cannot_show: str = ""
    verdict: str = ""
    tone: str = PLAIN
    typed_for: str = ""
    replaced: str = ""
    is_off: bool = False
    has_points: bool = False


@dataclass(frozen=True)
class PointsView:
    """The points the target loses.

    Attributes:
        fatigue: The Fatigue in its box; ``None`` for an empty one, while a
            choice is wanting.
        body: The Body in its box, likewise.
        is_off: Whether no damage is done, so that the boxes are gray.
        typed_for: Which dice a loss typed in is for: another throw or number
            of any of them fills the boxes again.
        by_dice: What the dice give, while other points are set; or ``""``.
    """

    fatigue: int | None = None
    body: int | None = None
    is_off: bool = False
    typed_for: str = ""
    by_dice: str = ""


@dataclass(frozen=True)
class ActionPanel:
    """The panel.

    Attributes:
        why_not: What to choose next, or why no action can be taken; ``""``
            when one can.
        waits: Whether a choice is wanting, so that the panel keeps its place
            with every control gray.
        reading: The action with its dice, which every press sends back;
            ``None`` where there is none.
        rows: The rolls, each gray one after its own attack's.
        points: The points lost, or ``None`` where no box is drawn for them.
        points_apart: Whether they stand under all the rows, being lost to
            two shots, and not beside the damage.
        effects: What else the action's dice do, in the engine's words
            without their asides; none for an action with no dice.
    """

    why_not: str = ""
    waits: bool = False
    reading: ActionReading | None = None
    rows: tuple[RowView, ...] = ()
    points: PointsView | None = None
    points_apart: bool = False
    effects: tuple[str, ...] = ()

    @property
    def owes_a_die(self) -> bool:
        """Whether a die is still to be thrown before it can be accepted."""
        return self.reading is not None and self.reading.waiting


def panel_of(expedition: Expedition, read: workbench.WorkbenchReading) -> ActionPanel:
    """The panel for a workbench as it was read.

    Args:
        expedition: The expedition.
        read: The workbench, read.
    """
    said = words().action_panel
    if why_not := workbench.action_why_not(read):
        if not read.awaits_a_choice:
            return ActionPanel(why_not=why_not)
        return ActionPanel(
            why_not=why_not,
            waits=True,
            rows=(
                RowView(ATTACK_PURPOSE, said.attack_title, is_off=True),
                RowView(
                    DAMAGE_PURPOSE, said.damage_title, is_off=True, has_points=True
                ),
            ),
            points=PointsView(is_off=True),
        )
    reading = action_due.reading(expedition, read)
    assert reading is not None, "an action that can be taken is read"
    exchange = read.exchange
    stops = exchange.blow[2] if exchange is not None and exchange.blow else 0
    rows, points = _rows(reading, stops), _points(reading)
    damage = [row for row in reading.rows if row.kind == DAMAGE_PURPOSE] or list(
        reading.unneeded
    )
    # A roll made before any attack belongs to none (``DieRow.attack`` is 0).
    apart = any(row.attack > 1 for row in reading.rows)
    if not damage:
        points = None
    if points is not None and not apart:
        beside = damage[-1].slot
        rows = tuple(
            replace(row, has_points=True) if row.slot == beside else row for row in rows
        )
    return ActionPanel(
        reading=reading,
        rows=rows,
        points=points,
        points_apart=apart,
        effects=_effects(read, reading) if rows else (),
    )


def _rows(reading: ActionReading, stops: int) -> tuple[RowView, ...]:
    """The rolls in the engine's order, the damage an attack did not bring
    gray after that attack's own."""
    rows: list[RowView] = []
    unneeded = {row.attack: row for row in reading.unneeded}
    for attack, asked in groupby(reading.rows, key=lambda row: row.attack):
        rows.extend(_row(reading, row, stops) for row in asked)
        if attack in unneeded:
            rows.append(_row(reading, unneeded[attack], stops, is_off=True))
    return tuple(rows)


def _row(
    reading: ActionReading, row: DieRow, stops: int, *, is_off: bool = False
) -> RowView:
    """One roll in the page's words."""
    said = words().action_panel
    verdict, tone = ("", PLAIN) if is_off else _verdict(row)
    return RowView(
        slot=row.slot,
        title=_title(row),
        needs=said.no_damage if is_off else _needs(row, stops),
        total=row.total,
        minimum=row.minimum,
        maximum=row.maximum,
        cannot_show=said.cannot_show.format(
            dice=dice_in_words(row.dice), minimum=row.minimum, maximum=row.maximum
        ),
        verdict=verdict,
        tone=tone,
        typed_for=f"{reading.key},{row.slot},{row.dice},{row.rolled_again}",
        replaced=row.replaced,
        is_off=is_off,
    )


def _title(row: DieRow) -> str:
    """What a roll is called, a second shot's named as one."""
    said = words().action_panel
    damage = (said.damage_title, said.second_damage_title, said.third_damage_title)
    if row.kind == ATTACK_PURPOSE:
        title = said.attack_title
    elif row.kind == CONFIRM_PURPOSE:
        title = said.confirm_title
    elif row.kind == DAMAGE_PURPOSE and row.place <= len(damage):
        title = damage[row.place - 1]
    else:
        title = said.other_title.format(purpose=capfirst(row.kind))
    if row.attack > 1:
        return said.second_shot_title.format(title=title)
    return title


def _needs(row: DieRow, stops: int) -> str:
    """What a roll needs on the dice; or, for one that only adds up, what it
    throws and what armour takes off it, said once for all of a blow's."""
    said = words().action_panel
    highest = tarmar_rules.DIE_FACES
    thrown = _thrown(row)
    if row.kind in (ATTACK_PURPOSE, CONFIRM_PURPOSE) and row.target_number is not None:
        face = lowest_winning_face(row.target_number, row.modifier)
        only, needs = (
            (said.attack_needs_highest, said.attack_needs)
            if row.kind == ATTACK_PURPOSE
            else (said.confirm_needs_highest, said.confirm_needs)
        )
        return (only if face == highest else needs).format(face=face, highest=highest)
    if row.kind == DAMAGE_PURPOSE:
        if row.place > 1:
            return said.more_damage.format(dice=thrown)
        if stops:
            return said.damage_less_armour.format(dice=thrown, stops=stops)
    if row.target_number is not None:
        needs = said.other_needs_or_less if row.roll_under else said.other_needs
        return needs.format(dice=thrown, target=row.target_number)
    return said.throws.format(dice=thrown)


def _thrown(row: DieRow) -> str:
    """The dice a roll's box is for, which are typed alone, and what is added
    to them or taken off after."""
    said, dice = words().action_panel, dice_in_words(row.dice)
    if not row.modifier:
        return dice
    sentence = said.dice_then_added if row.modifier > 0 else said.dice_then_taken_off
    return sentence.format(dice=dice, modifier=abs(row.modifier))


def _verdict(row: DieRow) -> tuple[str, str]:
    """What came of a roll, in words, and its tone."""
    if row.total is None or not row.outcome or row.kind == DAMAGE_PURPOSE:
        return "", PLAIN
    rolled, said = words().roll, words().action_panel
    if row.kind == ATTACK_PURPOSE:
        if row.outcome == ATTACK_MISS:
            return rolled.miss, BAD
        if row.outcome == FUMBLE:
            return rolled.fumble, BAD
        return (rolled.hit if row.outcome == ATTACK_HIT else rolled.critical), GOOD
    if row.kind == CONFIRM_PURPOSE and row.target_number is not None:
        if row.total >= lowest_winning_face(row.target_number, row.modifier):
            return said.severe, GOOD
        return said.not_severe, PLAIN
    return capfirst(row.outcome), PLAIN


def _points(reading: ActionReading) -> PointsView | None:
    """The points lost, once they are known: every die thrown, or the points
    set. ``None`` for an action that strikes nobody."""
    if not reading.aimed or reading.waiting and not reading.loss_is_set:
        return None
    by_dice = ""
    if reading.loss_is_set and not reading.waiting:
        by_dice = _loss_said(words().action_panel.by_dice, reading.dice_loss)
    thrown = ";".join(
        f"{row.slot}={row.total}/{row.rolled_again}" for row in reading.rows
    )
    return PointsView(
        *reading.loss,
        is_off=not any(row.kind == DAMAGE_PURPOSE for row in reading.rows),
        typed_for=f"{reading.key},{thrown}",
        by_dice=by_dice,
    )


def _loss_said(sentence: str, loss: Loss) -> str:
    return sentence.format(fatigue=loss[0], body=loss[1])


def _effects(
    read: workbench.WorkbenchReading, reading: ActionReading
) -> tuple[str, ...]:
    """What else the action does: a weapon dropped, a fighter felled, a
    second shot not taken; and what it takes from its own actor. The engine's
    asides are left out (:data:`_ASIDE`)."""
    names = [box.card.name for box in (read.actor_box, read.target_box) if box]
    lines = [
        _plainly(line, names)
        for told, line in zip(reading.told, reading.lines, strict=True)
        if told[ENGINE_EVENT_TYPE] not in _SAID_IN_THE_ROWS
    ]
    if any(reading.attacker_loss) and read.actor_box is not None:
        fatigue, body = reading.attacker_loss
        lines.append(
            words().workbench.outcome_would_take.format(
                name=read.actor_box.card.name, fatigue=fatigue, body=body
            )
        )
    return tuple(lines)


def _plainly(line: str, names: Collection[str]) -> str:
    """One of the engine's lines without its asides, a fighter whose own name
    holds brackets still named in full."""
    return _ASIDE.sub(
        lambda aside: aside[0] if any(aside[0] in name for name in names) else "",
        line,
    )


def outcome_said(reading: ActionReading | None) -> str:
    """What the live status says of the dice as they stand: each roll, its
    number and what came of it, then the points lost.

    Args:
        reading: The action with its dice; ``None`` where there is none.
    """
    if reading is None:
        return ""
    said = words().action_panel
    parts = [
        (
            said.row_said if (verdict := _verdict(row)[0]) else said.row_said_plain
        ).format(title=_title(row), total=row.total, verdict=verdict)
        for row in reading.rows
        if row.total is not None
    ]
    if reading.waiting:
        parts.append(said.still_to_roll)
    elif any(row.kind == DAMAGE_PURPOSE for row in reading.rows):
        parts.append(_loss_said(said.loss_said, reading.loss))
    return " ".join(parts)
