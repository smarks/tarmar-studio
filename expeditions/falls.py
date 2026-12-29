"""Who falls, who owes a survival save, and who dies, on the dashboard's
combat table (issue #427).

A figure struck to nothing falls as the engine says it does: it is seated
unconscious and down (:mod:`expeditions.seating`), is priced nothing, and
strikes nobody. Deep enough below nothing, it owes a survival save, by the
engine's rule (:func:`expeditions.seating.save_due`), and the dashboard shows
it over the rest of the page. Here the save is made and a death is written.

Whose rules:

* a party member's save, and a person's whose numbers are a character's,
  are the character record's own (``characters.services.roll_survival_save``,
  the sheet's path);
* a monster's save is the engine's own (``TurnRunner.survival_saves``, which
  a board fight runs in its sixth phase), on a scratch state holding the
  monster. A monster that fails it dies, and its figure says so
  (``ExpeditionFigure.is_dead``).

The dice are the ones the Game Master accepts, thrown and shown before they
count (Spencer's ruling of 2026-12-26, #561; :mod:`expeditions.due`): each
fighter who is dying owes one save a turn, or a day off the fight, for the
wounds they have (:func:`saves_owed` holds the whole rule), and
:func:`make_accepted_save` makes it. A further save at the same wounds is
the character's sheet's to roll.

A death and a revive may also be the Game Master's own word, for anyone: a
member and a person through the character record, a monster on its figure.

Nothing is decided here by anything but those rules and dice.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tarmar_engine.engine import SURVIVAL_SAVE_DICE, TurnRunner
from tarmar_engine.state import BattleState, CombatantState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from characters.models import Character
from characters.services import SurvivalSaveOwed

from .combat import ATTACKER_ID, fighter_named
from .deaths import take_back_death
from .dice import HeldDice, HeldDie
from .encounters import PAYLOAD_FIGURE, PAYLOAD_ROLLS
from .events import record_event
from .kept import keep
from .models import (
    EVENT_SEQUENCE,
    KIND_DEATH,
    KIND_REVIVE,
    KIND_SURVIVAL_SAVE,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
)
from .panels import TURN_PANELS
from .payload_keys import KEPT
from .resolve import as_accepted, engine_lines, rolls_kept
from .seating import (
    NotSeated,
    character_of,
    save_due,
    seat_name,
    seat_ref,
    seated,
)
from .services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_SAVED,
    ExpeditionRefusal,
    MovedOn,
    SavePeriod,
    characters_of,
    close_fights,
    last_save_at,
    locked,
    mark_member_dead,
    revive_member,
    save_for_character,
    save_made,
    save_period,
)
from .table import ENGINE_EVENT_TYPE
from .wording import words

#: What the roll of a survival save is for, in the engine's word.
SURVIVAL_PURPOSE = "survival"


@dataclass(frozen=True)
class SaveOwing:
    """One fighter's survival save, owed for the turn or day the table is in.

    Attributes:
        ref: How the page names them (:func:`expeditions.seating.seat_ref`).
        name: What the table calls them.
        period: Where in the log the turn or day it is owed for began
            (:attr:`expeditions.services.SavePeriod.sequence`).
        save: The save their wounds call for: the pools, CON and penalty.
        last_line: The newest line of the log about a save, a death or a
            revive of theirs in that turn or day, by its sequence; 0 for none.
        saved_at: When the last save on their record was
            (:func:`expeditions.services.last_save_at`).
        seats: Every seat they have, as the page names each: a person who is
            one of the party too has two, and one save.
    """

    ref: str
    name: str
    period: int
    save: SurvivalSaveOwed
    last_line: int
    saved_at: str | None = None
    seats: tuple[str, ...] = ()

    @property
    def occasion(self) -> tuple[str | int, ...]:
        """What makes this save the one it is: who owes it, for which turn or
        day, the pools, CON and penalty, and what last happened to them of
        its kind. A turn begun, a day added, a wound, healing, a death and a
        revive, or a save made anywhere, makes the next one another save."""
        return (
            self.ref,
            self.period,
            self.save.pools,
            self.save.constitution,
            self.save.penalty,
            self.last_line,
            self.saved_at or "",
        )

    def refuse_unless_still(self, held: Character) -> None:
        """Refuse a save whose character's record, now locked, is no longer
        what the dice were shown for.

        Raises:
            MovedOn: Their wounds, their CON or their last save has changed.
        """
        if (
            character_services.survival_save_owed(held) != self.save
            or last_save_at(held) != self.saved_at
        ):
            raise MovedOn(words().roll.moved_on, TURN_PANELS)


def _monster_owes(
    figure: ExpeditionFigure, monster: CombatantState
) -> SurvivalSaveOwed | None:
    """The save a monster seated owes, by the engine's own reactions, or
    ``None``. The engine adds the penalty to the dice; taken off CON, as the
    rule is written, it asks for the same numbers."""
    if not save_due(monster):
        return None
    reactions = tarmar_engine_profile().reactions
    penalty = reactions.survival_save_penalty(monster)
    assert penalty is not None, "a save due has a penalty"
    return SurvivalSaveOwed(
        pools=figure.pools,
        constitution=reactions.survival_save_target(monster),
        penalty=-penalty,
    )


def _owes(seat: Seat) -> SurvivalSaveOwed | None:
    """The save a seat's fighter's wounds call for, or ``None``, whether or
    not they have made it (:func:`saves_owed`)."""
    character = character_of(seat)
    if character is not None:
        if character.is_deleted or not character.is_complete:
            return None
        return character_services.survival_save_owed(character)
    assert seat.figure is not None, "a seat with no character is a figure's"
    try:
        return _monster_owes(seat.figure, seated(seat, ATTACKER_ID))
    except NotSeated:
        return None


def saves_owed(expedition: Expedition, seats: Sequence[Seat]) -> tuple[SaveOwing, ...]:
    """The survival saves owed now: the whole rule of who is asked for one.

    A fighter at the table who is dying, in a fight or off it, owes one save
    for the turn or day the table is in at the pools they have now. It is the
    same for a character and for a monster: each record holds its last save,
    made or failed, with the pools it was made at and when
    (``last_survival_save_pools`` and ``last_survival_save_at``), and lets it
    go as soon as the pools move.

    What asks for another:

    * a turn begun;
    * a day begun. Setting the count lower takes back every day above it, as
      if those had not been reached; the day now shown began when the count
      last came up to it or past it;
    * a wound or healing, or anything else that moves the pools, even when
      they later come back to what they were (tarmar-studio #228).

    What asks for none:

    * a save made at these pools in this turn or day, wherever it was made:
      here, on the sheet, in the Games Master chat or on a hex board;
    * a save failed, and then a revive, until something above asks;
    * the end of combat;
    * the start of the expedition: until its first turn or day, a save on
      record at these pools stands, whenever it was made;
    * the day count set lower, for a save made since the day it comes down to
      began;
    * Undo of a day, of a change to the pools or of a blow, which puts
      everything back as it was, the save on record with it; and so does
      setting a blow's damage back to what it was. A blow is undone even when
      the character has saved on their sheet since, and the record then
      forgets that save; one who died of it stays dead, and the blow stands.

    Undo of a save itself takes the save away, so it is owed again. A
    character a live battle on the hex board holds owes none here: the board
    rolls it. A person who is one of the party too has two seats and one
    record, so they owe one save, by the first of the two.

    Reads only, and with nobody dying makes no query.

    Args:
        expedition: The expedition.
        seats: Every fighter at the table, in the list written before the
            fight.
    """
    dying = []
    met: dict[int, list[str]] = {}
    for seat in seats:
        character = character_of(seat)
        if character is not None:
            refs = met.setdefault(character.pk, [])
            refs.append(seat_ref(seat))
            if len(refs) > 1:
                continue
        save = _owes(seat)
        if save is not None:
            dying.append((seat, save))
    if not dying:
        return ()
    fights = character_services.live_fights_of(
        [character.pk for seat, _save in dying if (character := character_of(seat))]
    )
    period = save_period(expedition)
    # They say only which save it is: what is on record says who has made one.
    lines = list(
        expedition.events.filter(
            kind__in=(KIND_SURVIVAL_SAVE, KIND_DEATH, KIND_REVIVE),
            sequence__gt=period.sequence,
        ).order_by(f"-{EVENT_SEQUENCE}")
    )
    owing = []
    for seat, save in dying:
        character = character_of(seat)
        if character is not None and character.pk in fights:
            continue
        record = character or seat.figure
        assert record is not None, "a seat is a member's or a figure's"
        if _has_saved(record, save, period):
            continue
        about = [event for event in lines if _is_about(event, seat)]
        owing.append(
            SaveOwing(
                ref=seat_ref(seat),
                name=seat_name(seat),
                period=period.sequence,
                save=save,
                last_line=about[0].sequence if about else 0,
                saved_at=last_save_at(record),
                seats=(
                    (seat_ref(seat),) if character is None else tuple(met[character.pk])
                ),
            )
        )
    return tuple(owing)


def _is_about(event: ExpeditionEvent, seat: Seat) -> bool:
    """Whether a line of a save, a death or a revive is about a seat's
    fighter: by their character for a member or a person, else by the
    figure."""
    character = character_of(seat)
    if character is not None:
        return event.payload.get(PAYLOAD_CHARACTER) == character.pk
    return event.payload.get(PAYLOAD_FIGURE) == seat.figure_id


def _has_saved(
    record: character_services.HoldsLastSave,
    save: SurvivalSaveOwed,
    period: SavePeriod,
) -> bool:
    """Whether a record holds a save against the pools it has, made since the
    turn or day began: a character's record and a monster's figure alike, by
    the rule :func:`saves_owed` lists."""
    saved = character_services.last_save_of(record)
    return saved.pools == save.pools and (
        period.at is None or (saved.at is not None and saved.at >= period.at)
    )


def _seats_of(expedition: Expedition, figure: ExpeditionFigure) -> Any:
    """A figure's seat at the table, if it has one."""
    return expedition.seats.filter(figure=figure).select_related("figure__character")


def make_accepted_save(
    expedition: Expedition,
    actor: Any,
    owing: SaveOwing,
    die: HeldDie,
) -> ExpeditionEvent:
    """Make a fighter's survival save on the dice the Game Master accepted
    for it, and write its line. Called with the expedition's row locked, for
    a save owed as read under that lock (:func:`saves_owed`).

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        owing: The save.
        die: The dice accepted, the site's own or a number typed in.

    Returns:
        The line.

    Raises:
        MovedOn: A character's record has changed since it was read.
        CharacterChangeError: The record's own refusal: they are on a live
            board by now.
    """
    member, figure = fighter_named(expedition, owing.ref)
    dice = HeldDice([die])
    payload: dict[str, Any] = {}
    character = member if figure is None else figure.character
    if character is None:
        assert figure is not None, "a fighter is a member or a figure"
        return _monster_s_save(expedition, actor, figure, owing, dice, payload)
    record = dice.roll(SURVIVAL_SAVE_DICE, purpose=SURVIVAL_PURPOSE)
    payload[PAYLOAD_ROLLS] = rolls_kept(dice)
    if figure is not None:
        payload[PAYLOAD_FIGURE] = figure.pk
    return save_for_character(
        expedition,
        actor,
        character,
        name=owing.name,
        payload=payload,
        accepted=character_services.AcceptedSave(
            total=die.total, faces=die.faces, said=as_accepted(record, die)
        ),
        still_as_shown=owing.refuse_unless_still,
    )


def _monster_s_save(
    expedition: Expedition,
    actor: Any,
    figure: ExpeditionFigure,
    owing: SaveOwing,
    dice: HeldDice,
    payload: dict[str, Any],
) -> ExpeditionEvent:
    """Make a monster's survival save as a board fight's sixth phase does:
    the engine's own, on a scratch state that holds the monster alone."""
    monster = seated(Seat(expedition=expedition, figure=figure), ATTACKER_ID)
    told: list[dict[str, Any]] = []
    TurnRunner(
        BattleState(arena_radius=1, combatants=[monster]),
        dice,
        told.append,
        tarmar_engine_profile(),
    ).survival_saves()
    survived = monster.alive
    saved_before = character_services.last_save_of(figure)
    character_services.keep_survival_save(figure, owing.save.pools)
    figure.is_dead = not survived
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
            **save_made(saved_before, figure),
            PAYLOAD_ROLLS: rolls_kept(dice),
            **payload,
        },
        # The roll alone: the engine's line for what came of it says what the
        # line above it says (tarmar-studio #521).
        lines=engine_lines(
            [event for event in told if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL],
            dice,
        ),
        name=owing.name,
        note=said.save_made if survived else said.save_failed,
    )


def _is_dead_already(figure: ExpeditionFigure) -> bool:
    """Whether a standing figure is dead: a monster's own mark, or a person's
    character's record."""
    if figure.character is None:
        return figure.is_dead
    return not figure.character.is_alive


def mark_dead(
    expedition_id: int, actor: Any, fighter: object, cause: object
) -> ExpeditionEvent:
    """Record a fighter's death by the Game Master's own word, with its
    cause.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, no
            cause was given or it is longer than a record holds, or they are
            dead already.
        CharacterChangeError: For a member or a person, the record's own
            refusal: the cause is too long.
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
        if _is_dead_already(figure):
            raise ExpeditionRefusal(refusals.already_dead.format(name=name))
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
                final=True,
                payload={
                    PAYLOAD_FIGURE: figure.pk,
                    PAYLOAD_CHARACTER: figure.character.pk,
                    PAYLOAD_CLOSED: characters_of(closed),
                    KEPT: keep(closed=closed),
                },
                name=name,
                note=result.note,
            )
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
            final=True,
            payload={PAYLOAD_FIGURE: figure.pk},
            name=name,
            note=words().log.marked_dead.format(cause=cause),
        )


def revive(expedition_id: int, actor: Any, fighter: object) -> ExpeditionEvent:
    """Bring a dead fighter back to life, by the Game Master's own word, which
    takes back the line of their death
    (:func:`expeditions.deaths.take_back_death`).

    Their wounds are as they were: a monster brought back at nothing is
    alive and down until its Fatigue and Body are set.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, or one
            who is not dead.
    """
    with locked(expedition_id, actor) as expedition:
        member, figure = fighter_named(expedition, fighter)
        if member is not None:
            return revive_member(expedition_id, actor, member.pk)
        assert figure is not None
        name = figure.display_name
        if not _is_dead_already(figure):
            raise ExpeditionRefusal(words().refusals.not_dead.format(name=name))
        if figure.character is not None:
            result = character_services.revive(figure.character.pk, actor=actor)
            take_back_death(expedition, actor, character_id=figure.character.pk)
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
        figure.is_dead = False
        figure.save(update_fields=["is_dead"])
        take_back_death(expedition, actor, figure_id=figure.pk)
        return record_event(
            expedition,
            KIND_REVIVE,
            actor=actor,
            payload={PAYLOAD_FIGURE: figure.pk},
            name=name,
            note=words().log.monster_revived,
        )
