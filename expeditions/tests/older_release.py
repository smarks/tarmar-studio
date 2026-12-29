"""What the release before the Action Resolution panel (tarmar-studio #594)
leaves behind: dice held on a pairing, and a line that set a blow's damage
after the blow. This release writes neither, and still meets both: one may run
beside the other while a deploy goes out, and the log keeps its lines.
"""

from __future__ import annotations

from functools import partial
from typing import Any

from expeditions import combat, damage_set, resolve, services, workbench
from expeditions.dice import HeldDice, HeldDie
from expeditions.events import last_sequence
from expeditions.models import (
    KIND_DAMAGE_SET,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.resolve import (
    BODY_LOST,
    FATIGUE_LOST,
    FIGHT_CLOSED,
    GROUND_AFTER,
    GROUND_BEFORE,
    OPENED_FIGHT,
    PAYLOAD_ENGINE,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    ROLLS,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
)
from expeditions.seating import character_of, kept_after, seated
from expeditions.services import PAYLOAD_LAST_SAVE_BEFORE
from expeditions.table import play


def hold_the_old_way(expedition_id: int, game_master: Any, *held: HeldDie) -> Pairing:
    """Hold dice for the attack chosen on the workbench as the release before
    the Action Resolution panel did, which may still run beside this one while
    a deploy goes out: the choices committed (``workbench._commit``), and the
    dice and what was set up kept on the pairing (``Pairing.stated`` and the
    fields after it)."""
    with services.locked(expedition_id, game_master) as expedition:
        read = workbench.reading(expedition, game_master)
        draft = Workbench.objects.get(expedition=expedition, game_master=game_master)
        by_ref = {
            combat.seat_ref(seat): seat
            for seat in combat.seats_at_the_table(expedition)
        }
        pairing, setup = workbench._commit(  # noqa: SLF001
            expedition,
            draft,
            by_ref[draft.actor],
            by_ref[draft.target],
            response=read.response,
        )
        pairing.stated = [die.total for die in held]
        pairing.held_faces = [
            None if die.faces is None else list(die.faces) for die in held
        ]
        pairing.held_rolled_again = [die.rolled_again for die in held]
        pairing.held_letter, pairing.held_response = draft.letter, read.response
        pairing.held_setup = setup
        pairing.save()
    return pairing


def set_damage_the_old_way(
    expedition_id: int, game_master: Any, action: ExpeditionEvent, loss: tuple[int, int]
) -> ExpeditionEvent:
    """Set the damage of a blow once it is on the record, as the release
    before the Action Resolution panel did, whose lines the log still holds:
    the blow played again with its own dice and the loss set, the target left
    as that leaves it, and a line of its own (``KIND_DAMAGE_SET``)."""
    with services.locked(expedition_id, game_master) as expedition:
        sides = action.payload[PAYLOAD_SEATS]
        pairing = resolve.pairing_of(expedition, action.payload[PAYLOAD_PAIRING])
        _ref, *now = damage_set.blow_losses(expedition, action)[1]
        change = [set_to - was for set_to, was in zip(loss, now, strict=True)]
        for seat, side in zip((pairing.attacker, pairing.target), sides, strict=True):
            seat.table_state = side[TABLE_STATE_BEFORE]
        target = pairing.target
        record = character_of(target) or target.figure
        assert record is not None
        # Laid as they stood before the blow, on records nothing saves.
        for column, taken in zip(services.POOL_DAMAGE_FIELDS, now, strict=True):
            setattr(record, column, getattr(record, column) - taken)
        table, option = combat.laid_attack(pairing, "")
        attacker, struck = table.state.combatants[:2]
        dice = HeldDice(
            [
                HeldDie(sum(roll["faces"]), (*roll["faces"],))
                for roll in action.payload[ROLLS]
            ]
        )
        told = play(
            table.state,
            attacker,
            option,
            dice,
            modifier=pairing.modifier,
            runner=partial(
                damage_set.SetDamageRunner,
                set_on=combat.TARGET_ID,
                fatigue=loss[0],
                body=loss[1],
            ),
        )
        seat = Seat.objects.get(pk=target.pk)
        kept_record = character_of(seat) or seat.figure
        assert kept_record is not None
        last_save = services.save_on_record(kept_record)
        for column, more in zip(services.POOL_DAMAGE_FIELDS, change, strict=True):
            setattr(kept_record, column, getattr(kept_record, column) + more)
        kept_record.save()
        table_state, started = seat.table_state, seat.started_pools
        seat.table_state = kept_after(
            struck, seated(seat, combat.TARGET_ID, with_table_state=False)
        )
        opened = started is None and seat.figure is None and any(loss)
        closed = sides[1][OPENED_FIGHT] and not any(loss)
        if opened:
            seat.started_pools = {services.STARTED_FATIGUE: 0, services.STARTED_BODY: 0}
        elif closed:
            seat.started_pools = None
        seat.save()
        unmoved = {FATIGUE_LOST: 0, BODY_LOST: 0, OPENED_FIGHT: False}
        settled = [
            {
                **side,
                **unmoved,
                TABLE_STATE_BEFORE: side[TABLE_STATE_AFTER],
                GROUND_BEFORE: side[GROUND_AFTER],
            }
            for side in sides
        ]
        settled[1] |= {
            FATIGUE_LOST: change[0],
            BODY_LOST: change[1],
            TABLE_STATE_BEFORE: table_state,
            TABLE_STATE_AFTER: seat.table_state,
            OPENED_FIGHT: opened,
            FIGHT_CLOSED: started if closed else None,
            PAYLOAD_LAST_SAVE_BEFORE: last_save,
        }
        return ExpeditionEvent.objects.create(
            expedition=expedition,
            sequence=last_sequence(expedition) + 1,
            kind=KIND_DAMAGE_SET,
            message="The damage of a blow set by hand",
            lines=resolve.engine_lines(told, dice),
            payload={
                damage_set.PAYLOAD_ACTION: action.sequence,
                PAYLOAD_PAIRING: pairing.pk,
                PAYLOAD_SEATS: settled,
                ROLLS: resolve.rolls_kept(dice),
                PAYLOAD_ENGINE: [
                    {key: event[key] for key in resolve.ENGINE_EVENT_KEPT}
                    for event in told
                ],
            },
            undoable=True,
            created_by=game_master,
        )
