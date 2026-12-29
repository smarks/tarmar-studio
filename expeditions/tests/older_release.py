"""What the release before the Action Resolution panel (tarmar-studio #594)
leaves behind: dice held on a pairing, a line that set a blow's damage after the
blow, and the lines of the stance buttons on a fighter's card (#597). This
release writes none of them, and still meets them all: one may run beside the
other while a deploy goes out, and the log keeps its lines.
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import Any

from expeditions import combat, damage_set, resolve, services, workbench
from expeditions.dice import HeldDice, HeldDie
from expeditions.events import last_sequence, record_event
from expeditions.models import (
    KIND_DAMAGE_SET,
    KIND_READIED,
    KIND_STANCE,
    Expedition,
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
from expeditions.seating import (
    ACTION_STANCES,
    DEFENDING,
    DODGING,
    PRONE,
    SEAT_ID,
    character_of,
    keep_table_state,
    kept_after,
    seat_name,
    seated,
    stance_in,
)
from expeditions.services import PAYLOAD_CHARACTER, PAYLOAD_LAST_SAVE_BEFORE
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


#: What the log said a fighter did, for a stance taken on their card or let go.
STANCES_SAID = {
    (DEFENDING, True): "defends",
    (DEFENDING, False): "stops defending",
    (DODGING, True): "dodges",
    (DODGING, False): "stops dodging",
    (PRONE, True): "goes down",
    (PRONE, False): "stands up",
}


def _seat_pressed(expedition: Expedition, fighter: str) -> tuple[Seat, bool]:
    """The seat of the fighter whose card was pressed, saved if it never was,
    and whether it was saved now."""
    member, figure = combat.fighter_named(expedition, fighter)
    if figure is not None:
        return Seat.objects.get_or_create(
            figure=figure, defaults={"expedition": expedition}
        )
    return Seat.objects.get_or_create(expedition=expedition, member=member)


def set_stance_on_the_card(
    expedition_id: int, game_master: Any, fighter: str, stance: str, taken: bool
) -> ExpeditionEvent | None:
    """Press a stance's button on a fighter's card, as it was before #597: to
    take the stance (a Defend or a Dodge was the fighter's action for the turn,
    whether or not the engine's menu offered it) or to let it go."""
    with services.locked(expedition_id, game_master) as expedition:
        combat.clear_departed(expedition, game_master)
        seat, seat_made = _seat_pressed(expedition, fighter)
        figure = seated(seat, combat.ATTACKER_ID)
        setattr(figure, stance, taken)
        if taken and stance in ACTION_STANCES:
            other = DODGING if stance == DEFENDING else DEFENDING
            setattr(figure, other, False)
        fresh = seated(seat, combat.ATTACKER_ID, with_table_state=False)
        kept, before = kept_after(figure, fresh), seat.table_state
        if kept == before:
            if seat_made:
                combat.hand_back_seats([seat.pk])
            return None
        keep_table_state(seat, kept)
        payload: dict[str, Any] = {
            combat.STANCE_SEAT: combat.seat_ref(seat),
            combat.STANCE_TABLE_STATE: seat.table_state,
            combat.STANCE_CHANGED: stance,
            combat.STANCE_TAKEN: taken,
        }
        takes_the_action = taken and stance in ACTION_STANCES
        if takes_the_action:
            character = character_of(seat)
            payload |= {
                PAYLOAD_CHARACTER: None if character is None else character.pk,
                TABLE_STATE_BEFORE: before,
                combat.STANCE_OF_ITS_OWN: stance_in(before),
                combat.SETUP_SEATS: [seat.pk] if seat_made else [],
            }
        return record_event(
            expedition,
            KIND_STANCE,
            actor=game_master,
            payload=payload,
            final=not takes_the_action,
            name=seat_name(seat),
            stance=STANCES_SAID[stance, taken],
        )


def make_ready_on_the_card(
    expedition_id: int, game_master: Any, fighter: str
) -> ExpeditionEvent:
    """Press "Ready to shoot again" on a fighter's card, as it was before
    #597."""
    with services.locked(expedition_id, game_master) as expedition:
        seat, _made = _seat_pressed(expedition, fighter)
        fresh = seated(seat, combat.ATTACKER_ID, with_table_state=False)
        figure = seated(seat, combat.ATTACKER_ID)
        figure.weapon = replace(figure.weapon, reload_turns_left=0)
        figure.last_shot_spent = False
        before = seat.table_state
        keep_table_state(seat, kept_after(figure, fresh))
        return record_event(
            expedition,
            KIND_READIED,
            actor=game_master,
            payload={
                SEAT_ID: seat.pk,
                TABLE_STATE_BEFORE: before,
                TABLE_STATE_AFTER: seat.table_state,
            },
            name=seat_name(seat),
        )
