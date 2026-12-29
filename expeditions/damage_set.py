"""The damage of a blow set by hand (issue #427).

The Game Master's override of what a blow does to its target, above all to
change one that dropped someone, or did not. He sets it in the Action
Resolution panel before the blow is accepted (:mod:`expeditions.action_due`).
It is never refused for the amount: any whole number from 0 up in each pool,
past the target's whole pool included (issue #552). The one bound is what the
target's record can hold (:func:`record_holds`).

The action is played through a turn runner told the loss
(:class:`SetDamageRunner`). At the first blow that reaches the target it
writes the set loss to the pools once, asks the engine's own unconsciousness
check once, and makes at most one interruption roll, under the engine's own
condition; a later blow of the same action on the target writes nothing and
says nothing. Where no blow reached the target the same three steps run once
after the action. So the record ends as if the blow had done the set damage.

**An older log** also holds settings made after a blow was accepted, each a
line of its own (``KIND_DAMAGE_SET``), which this release writes no more and
still reads: what a blow took with every setting of it that stands
(:func:`standing_on`, :func:`blow_losses`). Undo takes one back
(:mod:`expeditions.undo`).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from tarmar_engine.state import BODY_POOL, FATIGUE_POOL, CombatantState

from battle.models import BattleEvent
from characters.models import MAX_INT_FIELD_VALUE
from characters.services import MAX_POOL_DAMAGE

from .models import (
    EVENT_SEQUENCE,
    KIND_DAMAGE_SET,
    Expedition,
    ExpeditionEvent,
    Seat,
)
from .resolve import (
    BODY_LOST,
    FATIGUE_LOST,
    PAYLOAD_AIMED,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    SEAT_REF,
)
from .seating import character_of
from .services import POOL_DAMAGE_FIELDS
from .table import TableRunner
from .wording import words

#: What an older line that set a blow's damage keeps, beside the seats, the
#: dice and the engine's events (as an action's line keeps them): which action
#: it set.
PAYLOAD_ACTION = "action_sequence"
#: What the line of an action whose damage was set keeps: what the rules gave
#: the target and what was set.
PAYLOAD_RULES_LOSS = "rules_loss"
PAYLOAD_SET_LOSS = "set_loss"
LOSS_FATIGUE = "fatigue"
LOSS_BODY = "body"
#: What the payload of the engine's damage line (``BattleEvent.DAMAGE``)
#: names: whom the damage struck and the rolls that caused it.
DAMAGE_TARGET = "target"
DAMAGE_CHAIN = "chain"


class SetDamageRunner(TableRunner):
    """The table's turn runner, told the loss the Game Master set on one
    figure.

    ``apply_damage`` is where the engine writes a blow's damage, and the
    one place overridden: for the figure set, the engine's own is never
    called. The set loss is written once (:meth:`set_the_loss`); a later
    blow on the same figure writes and says nothing. Every other figure's
    damage is the engine's.
    """

    def __init__(
        self,
        *args: Any,
        set_on: int,
        fatigue: int,
        body: int,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.set_on = set_on
        self.set_fatigue = fatigue
        self.set_body = body
        self.set_done = False

    def apply_damage(
        self,
        attacker: CombatantState,
        defender: CombatantState,
        net: int,
        *,
        raw: int,
        reaches_body: bool,
        chain: list[int],
        body_only: bool = False,
        share_of: tuple[int, int] | None = None,
        armour_helps: bool = True,
    ) -> None:
        """The engine's own for anyone but the figure set; for that figure,
        the set loss at the first blow and nothing at any later one."""
        if defender.combatant_id != self.set_on:
            super().apply_damage(
                attacker,
                defender,
                net,
                raw=raw,
                reaches_body=reaches_body,
                chain=chain,
                body_only=body_only,
                share_of=share_of,
                armour_helps=armour_helps,
            )
            return
        if not self.set_done:
            self.set_the_loss(attacker, defender, chain)

    def set_the_loss(
        self, attacker: CombatantState, defender: CombatantState, chain: list[int]
    ) -> None:
        """Write the set loss on the figure, once: the pools, then the
        engine's own unconsciousness check, then at most one interruption
        roll, under the condition the engine's ``apply_damage`` makes one
        (damage that lands on a figure with a craft standing and leaves it
        active)."""
        self.set_done = True
        fatigue, body = self.set_fatigue, self.set_body
        defender.fatigue -= fatigue
        defender.body -= body
        landed = bool(fatigue or body)
        if landed:
            # As the engine's own marks a blow that lands; a severe blow's
            # damage, taken from both pools, counts once there too.
            defender.took_damage_this_turn = True
            defender.hits_this_turn += max(fatigue, body)
            attacker.dealt_damage_this_turn = True
            defender.fatal_chain = list(chain)
        self.emit(
            BattleEvent.DAMAGE,
            words().log.damage_set_line.format(
                name=defender.name, fatigue=fatigue, body=body
            ),
            actor=attacker.name,
            payload={
                DAMAGE_TARGET: defender.combatant_id,
                LOSS_FATIGUE: fatigue,
                LOSS_BODY: body,
                FATIGUE_POOL: defender.fatigue,
                BODY_POOL: defender.body,
                DAMAGE_CHAIN: list(chain),
            },
        )
        self.check_unconsciousness(defender, chain)
        if landed and defender.crafting is not None and defender.active:
            self._interruption_roll(defender, chain)

    def execute_action(self, combatant: CombatantState) -> None:
        """The action, and after it the set loss, if no blow reached the
        figure set."""
        super().execute_action(combatant)
        if not self.set_done:
            self.set_the_loss(combatant, self.state.by_id(self.set_on), [])


def _course(
    expedition: Expedition, action: ExpeditionEvent
) -> tuple[ExpeditionEvent, ...]:
    """An action's line and each setting of its damage still standing,
    oldest first: the last is what the blow's damage now stands on."""
    settings = expedition.events.filter(
        kind=KIND_DAMAGE_SET,
        undone_at__isnull=True,
        **{f"{EVENT_SEQUENCE}__gt": action.sequence},
    ).order_by(EVENT_SEQUENCE)
    return (
        action,
        *(
            line
            for line in settings
            if line.payload.get(PAYLOAD_ACTION) == action.sequence
        ),
    )


def aimed(action: ExpeditionEvent) -> bool:
    """Whether an action's line was aimed at a target: as the resolving wrote
    it (``PAYLOAD_AIMED``). A fighter's own action is not, taken alone
    (``expeditions.resolve.resolve_own_action``) or facing a target on the
    combat workbench (issue #524). A line written before the resolving said
    is read by its shape: an own action alone keeps one part and no
    pairing."""
    payload = action.payload
    if PAYLOAD_AIMED in payload:
        return bool(payload[PAYLOAD_AIMED])
    return (
        len(payload.get(PAYLOAD_SEATS) or []) == 2
        and payload.get(PAYLOAD_PAIRING) is not None
    )


def standing_on(expedition: Expedition, action: ExpeditionEvent) -> ExpeditionEvent:
    """The line a blow's damage now stands on: its action's line, or the
    newest setting of it. Reads only."""
    return _course(expedition, action)[-1]


def _taken(course: Sequence[ExpeditionEvent], index: int) -> tuple[int, int]:
    """The Fatigue and Body a blow takes now from one of its two figures
    (0 the attacker, 1 the target), with each setting of it standing."""
    return (
        sum(line.payload[PAYLOAD_SEATS][index][FATIGUE_LOST] for line in course),
        sum(line.payload[PAYLOAD_SEATS][index][BODY_LOST] for line in course),
    )


def blow_losses(
    expedition: Expedition, action: ExpeditionEvent
) -> list[tuple[str, int, int]]:
    """What a blow takes from each of its two figures now, with any setting
    of it: each seat's page name, Fatigue and Body. Reads only."""
    course = _course(expedition, action)
    return [
        (side[SEAT_REF], *_taken(course, index))
        for index, side in enumerate(action.payload[PAYLOAD_SEATS])
    ]


def whole_number(given: object) -> int | None:
    """A whole number off a request, or ``None`` for anything else."""
    if isinstance(given, bool) or not isinstance(given, int):
        return None
    return given


def record_holds(seat: Seat, taken: tuple[int, int], loss: tuple[int, int]) -> bool:
    """Whether the record that keeps a seat's wounds can hold a loss, on top
    of the wounds it carried before the blow.

    A record keeps its wounds as damage, in a column of its own size: a
    character's, whose own writer would cap a larger sum without a word
    (``characters.services.record_fight``), or a monster's figure's.

    Args:
        seat: The target's seat.
        taken: The Fatigue and Body the blow takes now, which the loss
            replaces.
        loss: The Fatigue and Body to set.
    """
    character = character_of(seat)
    record, most = (
        (seat.figure, MAX_INT_FIELD_VALUE)
        if character is None
        else (character, MAX_POOL_DAMAGE)
    )
    return all(
        getattr(record, column) - now + lost <= most
        for column, now, lost in zip(POOL_DAMAGE_FIELDS, taken, loss, strict=True)
    )
