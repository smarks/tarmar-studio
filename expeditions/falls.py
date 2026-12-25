"""Who falls, who owes a survival save, and who dies, on the dashboard's
combat table (issue #427).

A figure struck to nothing falls as the engine says it does: it is seated
unconscious and down (:mod:`expeditions.seating`), is priced nothing, and
strikes nobody. Deep enough below nothing, it owes a survival save, by the
engine's rule (:func:`expeditions.seating.save_due`), and the dashboard says
so and offers it. Here the save is rolled and a death is written.

Whose rules:

* a party member's save, and a person's whose numbers are a character's,
  are the character record's own (``characters.services.roll_survival_save``,
  the sheet's path): the server's one roll, by code, recorded. Nobody states
  that die (Spencer's ruling, kept in ``apply_survival_save``);
* a monster's save is the engine's own (``TurnRunner.survival_saves``, which
  a board fight runs in its sixth phase), on a scratch state holding the
  monster, with the site's roller. A monster that fails it dies, and its
  figure says so (``ExpeditionFigure.is_dead``).

A death and a revive may also be the Game Master's own word, for anyone: a
member and a person through the character record, a monster on its figure.

Nothing is decided here by anything but those rules and dice.
"""

from __future__ import annotations

from typing import Any

from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from common.rolling import Roller, roll_payload

from .combat import ATTACKER_ID, fighter_named
from .dice import KeptRolls
from .encounters import PAYLOAD_FIGURE, PAYLOAD_ROLLS
from .events import record_event
from .models import (
    KIND_DEATH,
    KIND_REVIVE,
    KIND_SURVIVAL_SAVE,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
)
from .seating import save_due, seated
from .services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_SAVED,
    ExpeditionRefusal,
    SaveSeen,
    close_fights,
    hold_to_the_save_seen,
    locked,
    mark_member_dead,
    revive_member,
    roll_member_survival_save,
    save_for_character,
    saves_this_turn,
)
from .table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE
from .wording import words


def _seats_of(expedition: Expedition, figure: ExpeditionFigure) -> Any:
    """A figure's seat at the table, if it has one."""
    return expedition.seats.filter(figure=figure).select_related("figure__character")


def roll_save(
    expedition_id: int,
    actor: Any,
    fighter: object,
    seen: SaveSeen,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Roll the survival save a fighter owes.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        fighter: Who owes it (:func:`expeditions.seating.seat_ref`).
        seen: What the page that asked was showing: the turn, and how many
            saves the log held for the fighter in it. One press rolls one
            save (:func:`expeditions.services.hold_to_the_save_seen`).
        roller: For a monster, what throws the dice; the site's own when not
            given (a test names the dice through this).

    Returns:
        The log line. One for a save that was failed cannot be undone.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, or a
            monster that owes no save now.
        MovedOn: The page has not seen the fighter's last save, or the turn
            has moved on. Nothing is rolled.
        CharacterChangeError: For a member or a person, the record's own
            refusal: no save is due, or they are on a live board.
    """
    with locked(expedition_id, actor) as expedition:
        member, figure = fighter_named(expedition, fighter)
        if member is not None:
            return roll_member_survival_save(expedition_id, actor, member.pk, seen)
        assert figure is not None
        if figure.character is not None:
            return save_for_character(
                expedition,
                actor,
                figure.character,
                seen,
                name=figure.display_name,
                seats=_seats_of(expedition, figure),
                payload={PAYLOAD_FIGURE: figure.pk},
            )
        return _monster_s_save(expedition, actor, figure, seen, roller)


def _monster_s_save(
    expedition: Expedition,
    actor: Any,
    figure: ExpeditionFigure,
    seen: SaveSeen,
    roller: Roller | None,
) -> ExpeditionEvent:
    """Roll a monster's survival save as a board fight's sixth phase does:
    the engine's own, on a scratch state that holds the monster alone."""
    name = figure.display_name
    hold_to_the_save_seen(
        expedition, seen, name, saves_this_turn(expedition, figure=figure)
    )
    monster = seated(Seat(expedition=expedition, figure=figure), ATTACKER_ID)
    if not save_due(monster):
        raise ExpeditionRefusal(words().refusals.no_save_due.format(name=name))
    dice = KeptRolls(roller or Roller())
    told: list[dict[str, Any]] = []
    TurnRunner(
        BattleState(arena_radius=1, combatants=[monster]),
        dice,
        told.append,
        tarmar_engine_profile(),
    ).survival_saves()
    survived = monster.alive
    if not survived:
        figure.is_dead = True
        figure.save(update_fields=["is_dead"])
    said = words().log
    return record_event(
        expedition,
        KIND_SURVIVAL_SAVE,
        actor=actor,
        final=not survived,
        payload={
            PAYLOAD_FIGURE: figure.pk,
            PAYLOAD_SAVED: survived,
            PAYLOAD_ROLLS: roll_payload(dice.records),
        },
        # The roll alone: the engine's line for what came of it says what the
        # line above it says (tarmar-studio #521).
        lines=[
            event[ENGINE_MESSAGE]
            for event in told
            if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL
        ],
        name=name,
        note=said.save_made if survived else said.save_failed,
    )


def mark_dead(
    expedition_id: int, actor: Any, fighter: object, cause: object
) -> ExpeditionEvent:
    """Record a fighter's death by the Game Master's own word, with its
    cause.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, no
            cause was given or it is longer than a record holds, or a
            monster is dead already.
        CharacterChangeError: For a member or a person, the record's own
            refusal: dead already, or the cause too long.
    """
    refusals = words().refusals
    if not isinstance(cause, str) or not cause.strip():
        raise ExpeditionRefusal(refusals.cause_required)
    cause = cause.strip()
    with locked(expedition_id, actor) as expedition:
        member, figure = fighter_named(expedition, fighter)
        if member is not None:
            return mark_member_dead(expedition_id, actor, member.pk, cause)
        assert figure is not None
        name = figure.display_name
        if figure.character is not None:
            # The dead take no fight line, so the fight closes while they live.
            closed = close_fights(expedition, actor, _seats_of(expedition, figure))
            result = character_services.mark_dead(
                figure.character.pk,
                cause,
                actor=actor,
                is_game_master=actor.can_manage_users,
            )
            return record_event(
                expedition,
                KIND_DEATH,
                actor=actor,
                payload={
                    PAYLOAD_FIGURE: figure.pk,
                    PAYLOAD_CHARACTER: figure.character.pk,
                    PAYLOAD_CLOSED: closed,
                },
                name=name,
                note=result.note,
            )
        if figure.is_dead:
            raise ExpeditionRefusal(refusals.already_dead.format(name=name))
        # A monster's cause is held to the length a character's record
        # holds, in the record's own words: a member's and a person's get
        # the same refusal from the record itself, just above.
        too_long = character_services.death_cause_refusal(cause)
        if too_long:
            raise ExpeditionRefusal(too_long)
        figure.is_dead = True
        figure.save(update_fields=["is_dead"])
        return record_event(
            expedition,
            KIND_DEATH,
            actor=actor,
            payload={PAYLOAD_FIGURE: figure.pk},
            name=name,
            note=words().log.marked_dead.format(cause=cause),
        )


def revive(expedition_id: int, actor: Any, fighter: object) -> ExpeditionEvent:
    """Bring a dead fighter back to life, by the Game Master's own word.

    Their wounds are as they were: a monster brought back at nothing is
    alive and down until its Fatigue and Body are set.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, or a
            monster that is not dead.
        CharacterChangeError: For a member or a person, the record's own
            refusal: they are alive.
    """
    with locked(expedition_id, actor) as expedition:
        member, figure = fighter_named(expedition, fighter)
        if member is not None:
            return revive_member(expedition_id, actor, member.pk)
        assert figure is not None
        name = figure.display_name
        if figure.character is not None:
            result = character_services.revive(figure.character.pk, actor=actor)
            return record_event(
                expedition,
                KIND_REVIVE,
                actor=actor,
                payload={
                    PAYLOAD_FIGURE: figure.pk,
                    PAYLOAD_CHARACTER: figure.character.pk,
                },
                name=name,
                note=result.note,
            )
        if not figure.is_dead:
            raise ExpeditionRefusal(words().refusals.not_dead.format(name=name))
        figure.is_dead = False
        figure.save(update_fields=["is_dead"])
        return record_event(
            expedition,
            KIND_REVIVE,
            actor=actor,
            payload={PAYLOAD_FIGURE: figure.pk},
            name=name,
            note=words().log.monster_revived,
        )
