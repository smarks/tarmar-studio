"""Resolving an action on the dashboard's combat table (issue #427).

The combat workbench says what the actor needs; here the action is taken. The
dice are the site's roller's and the arithmetic is the engine's: the two
figures are seated fresh from their records and laid on the pairing's table
(:mod:`expeditions.seating`, :mod:`expeditions.table`), the engine's own menu
is built for them, and the option asked for is run by the engine's turn
runner exactly as the hex board runs it (``OnFootRunner.execute_action``).
Nothing is decided here that the engine does not decide: whether the blow
lands, what it does, what the armour takes off it, what a fumble costs.

What the engine did is then written where it belongs, in one transaction:

* a wound to a character (a party member, or a person the dashboard
  generated) goes to their own record through
  :func:`characters.services.record_fight`, as a board fight's does, so the
  sheet and the dashboard cannot disagree;
* a wound to a monster goes to its figure's own damage;
* what only the table knows of either figure afterwards (off-balance, a
  stance, a weapon out of the hand, a crossbow being reloaded, a last shot
  spent) is kept on its seat, a weapon dropped lies at its feet, and a
  weapon thrown lies at its target's, where the engine lands it;
* one line is written in the log, with the engine's own lines under it, every
  die, and what a later undo needs to hand it all back.

Only an option on the menu just built for the pair is run. The engine runs
whatever letter a figure carries without asking whether it was offered, so
the question is asked here first.

The Game Master's own modifier to an attack is added where the engine takes a
situational one, in a runner that differs from the hex board's in that alone
(:class:`expeditions.table.TableRunner`).

Whose dice: the site's roller throws them, for a monster, a person or a
party member; or they were thrown at the table, by a player or by the Game
Master, and he types what they showed, one roll at a time as the engine asks
for them. The workbench holds each die as it is accepted
(:func:`expeditions.due.accept`), and with the last they are replayed here
(:func:`expeditions.workbench.resolve_chosen`); the line says of each whether
it was rolled or typed in.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from tarmar_engine.state import BattleState, CombatantState

from battle.models import BattleEvent
from characters import services as character_services
from characters.models import Character
from common.rolling import RollRecord, roll_payload

from .combat import (
    ATTACKER_ID,
    TARGET_ID,
    came_from,
    lay_own,
    lay_pairing,
    may_act,
    menu_for,
    option_meant,
    own_menu,
    paired_attack,
    position_of,
    seat_ref,
)
from .dice import (
    DieOwed,
    HeldDice,
    HeldDie,
    KeptRolls,
    MatchedDice,
    SlotDice,
    StatedDice,
)
from .events import record_event
from .models import KIND_ACTION, Expedition, ExpeditionEvent, Pairing, Seat
from .payload_keys import SEATS
from .seating import (
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    NotSeated,
    character_of,
    keep_table_state,
    kept_after,
    seat_name,
    seated,
    weapon_kept,
)
from .services import (
    PAYLOAD_LAST_SAVE_BEFORE,
    STARTED_BODY,
    STARTED_FATIGUE,
    ExpeditionRefusal,
    save_on_record,
)
from .table import (
    ENGINE_ACTOR,
    ENGINE_EVENT_TYPE,
    ENGINE_MESSAGE,
    ENGINE_PAYLOAD,
    TableRunner,
    play,
)
from .wording import words

#: What an action's event keeps, beside the dice (``rolls``).
PAYLOAD_PAIRING = "pairing_id"
PAYLOAD_LETTER = "letter"
PAYLOAD_OPTION = "option"
#: Whether the option was aimed at a figure, by the engine's own target: a
#: fighter's own action is not, though it was taken facing a target on the
#: combat workbench (issue #524). Lines written before it say nothing.
PAYLOAD_AIMED = "aimed"
PAYLOAD_SEATS = SEATS
#: What the combat workbench set up to hold the action's first die
#: (``Pairing.held_setup``), which an undo of the action hands back.
PAYLOAD_SETUP = "setup"
#: And of each of its two figures.
SEAT = "seat"
SEAT_REF = "ref"
SEAT_CHARACTER = "character_id"
SEAT_FIGURE = "figure_id"
FATIGUE_LOST = "fatigue_lost"
BODY_LOST = "body_lost"
DIED = "died"
GROUND_BEFORE = "ground_before"
GROUND_AFTER = "ground_after"
OPENED_FIGHT = "opened_fight"
#: On a part of a blow's damage set by hand (expeditions.damage_set): the
#: fight the blow had opened for a character and the setting closed, as it
#: left them unhurt by it (the pools the fight found); its undo opens it.
FIGHT_CLOSED = "fight_closed"
ROLLS = "rolls"
#: On each roll kept: whether it was stated at the table, not thrown here.
ROLL_STATED = "stated"
#: And how many times Roll was pressed before it was accepted (#561); a line
#: written before that was counted lacks it.
ROLL_AGAIN = "rolled_again"
#: The engine's own events for the action, each as the engine wrote it: what
#: kind it is, who acted, its numbers and its line.
PAYLOAD_ENGINE = "engine"
ENGINE_EVENT_KEPT: tuple[str, ...] = (
    ENGINE_EVENT_TYPE,
    ENGINE_ACTOR,
    ENGINE_PAYLOAD,
    ENGINE_MESSAGE,
)


@dataclass
class Side:
    """One of an action's two figures, before the engine touches it."""

    seat: Seat
    figure: CombatantState
    fatigue: int
    body: int
    alive: bool

    @property
    def character(self) -> Character | None:
        """The character whose record holds this figure's wounds, if any."""
        return character_of(self.seat)


def live_fight_refusal(seat: Seat) -> str:
    """Why a seat's fighter cannot take part in an action here, in words:
    a character on a live board, whose own turns write the same wounds;
    ``""`` for anyone else. The one test, for the resolving
    (:func:`_seat_both`) and for what the combat workbench offers."""
    character = character_of(seat)
    if character is not None and character_services.seated_in_a_live_fight(character):
        return words().refusals.in_a_live_fight.format(name=seat_name(seat))
    return ""


def _seat_side(seat: Seat, combatant_id: int) -> Side:
    """Seat one figure for an action, as the engine is to find it.

    Raises:
        ExpeditionRefusal: It cannot be seated, or is on a live board whose
            own turns write the same wounds.
    """
    if refused := live_fight_refusal(seat):
        raise ExpeditionRefusal(refused)
    try:
        figure = seated(seat, combatant_id)
    except NotSeated:
        raise ExpeditionRefusal(
            words().refusals.not_seated.format(name=seat_name(seat))
        ) from None
    return Side(
        seat=seat,
        figure=figure,
        fatigue=figure.fatigue,
        body=figure.body,
        alive=figure.alive,
    )


def _refuse_unless_active(side: Side) -> None:
    """Refuse an action by a figure out of the fight.

    Raises:
        ExpeditionRefusal: It is down and out: unconscious, dead.
    """
    if not side.figure.active:
        raise ExpeditionRefusal(
            words().refusals.acts_while_down.format(name=side.figure.name)
        )


def _seat_both(pairing: Pairing) -> tuple[Side, Side]:
    """Seat a pairing's attacker and target for an action.

    Raises:
        ExpeditionRefusal: Either cannot be seated, either is on a live
            board whose own turns write the same wounds, or the attacker is
            out of the fight.
    """
    attacker = _seat_side(pairing.attacker, ATTACKER_ID)
    target = _seat_side(pairing.target, TARGET_ID)
    _refuse_unless_active(attacker)
    return attacker, target


def _write_wounds(
    expedition: Expedition,
    actor: Any,
    side: Side,
    saves_put_back: tuple[character_services.LastSave, ...],
) -> tuple[int, int, bool, bool]:
    """Write what the action took from one figure where its wounds live.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        side: The figure's part in the action.
        saves_put_back: As :func:`settle` takes them.

    Returns:
        The Fatigue and the Body it lost, whether it died of it, and whether
        this is the first hurt of a fight for a character (the pools the
        fight found are then kept on the seat, for the fight's one history
        line when it closes).
    """
    fatigue_lost = side.fatigue - side.figure.fatigue
    body_lost = side.body - side.figure.body
    died = side.alive and not side.figure.alive
    if not (fatigue_lost or body_lost or died):
        return 0, 0, False, False
    character = side.character
    if character is None:
        monster = side.seat.figure
        assert monster is not None
        monster.fatigue_damage = max(0, monster.fatigue_damage + fatigue_lost)
        monster.body_damage = max(0, monster.body_damage + body_lost)
        character_services.put_back_last_save(monster, monster.pools, saves_put_back)
        monster.save(update_fields=["fatigue_damage", "body_damage"])
        return fatigue_lost, body_lost, died, False
    opened = side.seat.started_pools is None
    if opened:
        side.seat.started_pools = {
            STARTED_FATIGUE: side.fatigue,
            STARTED_BODY: side.body,
        }
    character_services.record_fight(
        character_services.FightReport(
            character_id=character.pk,
            fight=expedition.name,
            turn=expedition.turn,
            fatigue_lost=fatigue_lost,
            body_lost=body_lost,
            died=died,
            author=actor.username,
            saves_put_back=saves_put_back,
        )
    )
    return fatigue_lost, body_lost, died, opened


def _lying_at(state: BattleState, figure: CombatantState) -> list[dict[str, Any]]:
    """The weapons lying in a figure's hexes on the table, as a seat keeps
    them."""
    return [
        weapon_kept(lying.weapon)
        for lying in state.ground_weapons
        if lying.position in figure.footprint
    ]


def settle(
    expedition: Expedition,
    actor: Any,
    state: BattleState,
    side: Side,
    *,
    saves_put_back: tuple[character_services.LastSave, ...] = (),
) -> dict[str, Any]:
    """Write one figure's part of an action, and say what was written.

    The wounds first; then, with the records as they now stand, the seat is
    read fresh and keeps only what the engine's figure has that a fresh one
    does not (:func:`expeditions.seating.kept_after`).

    Args:
        expedition: The expedition, its row locked, and every character's
            record that is written to (:func:`expeditions.services
            .lock_everybody`).
        actor: The account making the change.
        state: The engine's state of the table.
        side: The figure's part in the action.
        saves_put_back: For a blow's damage set by hand, the last survival
            saves the figure's record held before the blow and before each
            earlier setting of it, the newest first: pools set back to what
            they were get their save back with them.

    Returns:
        What the line keeps of it, for the undo.
    """
    seat = side.seat
    table_state_before = dict(seat.table_state)
    ground_before = list(seat.ground_weapons)
    record = side.character or seat.figure
    assert record is not None, "a seat is a member's or a figure's"
    saved = save_on_record(record)
    fatigue_lost, body_lost, died, opened = _write_wounds(
        expedition, actor, side, saves_put_back
    )
    if seat.figure is not None:
        seat.figure.refresh_from_db()
    if seat.member is not None:
        seat.member.refresh_from_db()
    fresh = seated(seat, side.figure.combatant_id, with_table_state=False)
    seat.ground_weapons = _lying_at(state, side.figure)
    keep_table_state(
        seat, kept_after(side.figure, fresh), "ground_weapons", "started_pools"
    )
    return {
        SEAT: seat.pk,
        SEAT_REF: seat_ref(seat),
        SEAT_CHARACTER: character.pk if (character := side.character) else None,
        SEAT_FIGURE: seat.figure_id,
        FATIGUE_LOST: fatigue_lost,
        BODY_LOST: body_lost,
        DIED: died,
        TABLE_STATE_BEFORE: table_state_before,
        TABLE_STATE_AFTER: seat.table_state,
        GROUND_BEFORE: ground_before,
        GROUND_AFTER: seat.ground_weapons,
        OPENED_FIGHT: opened,
        PAYLOAD_LAST_SAVE_BEFORE: saved,
    }


def _option_for(pairing: Pairing, menu: list[Any], letter: str | None) -> Any:
    """The option of the menu just built that an action asks for, as
    :func:`expeditions.combat.option_meant` reads the letter.

    Args:
        pairing: The pairing.
        menu: The engine's menu for its attacker, built now.
        letter: The engine's letter for the option, or ``None`` for the
            paired attack.

    Raises:
        ExpeditionRefusal: The menu holds no attack at the target; the
            attack is a charge from a range, moved at the table first; or
            the menu holds no option of that letter that the dashboard
            resolves.
    """
    # An empty letter names no option: only None asks for the paired attack.
    option = None if letter == "" else option_meant(pairing, menu, letter or "")
    if option is not None:
        return option
    refusals = words().refusals
    names = {
        "attacker": seat_name(pairing.attacker),
        "target": seat_name(pairing.target),
    }
    if letter is not None:
        raise ExpeditionRefusal(refusals.not_on_the_menu.format(**names))
    if paired_attack(pairing, menu) is not None:
        # A blow from a range is a charge, whose move is made at the table.
        raise ExpeditionRefusal(refusals.charge_at_the_table)
    raise ExpeditionRefusal(refusals.no_attack_to_resolve.format(**names))


def pairing_of(expedition: Expedition, pairing_id: int) -> Pairing:
    """A pairing of the expedition, with both its fighters."""
    return expedition.pairings.select_related(
        "attacker__member",
        "attacker__figure__character",
        "attacker__figure__beast",
        "target__member",
        "target__figure__character",
        "target__figure__beast",
    ).get(pk=pairing_id)


#: Whose dice an action is resolved with: the site's, dice thrown at the
#: table, or the combat workbench's, which mixes the two die by die, held one
#: at a time or all thrown first (:mod:`expeditions.action_due`); or an
#: action's own, played again with its damage set by hand.
Dice = KeptRolls | StatedDice | HeldDice | SlotDice | MatchedDice


@dataclass(frozen=True)
class SetLoss:
    """What the Game Master set an action to do to its target, in place of
    what its dice give (:func:`expeditions.action_due.accept`).

    Attributes:
        runner: What makes the turn runner that writes it.
        payload: What the action's line keeps of it.
        line: What is said under the action's line, after the engine's own.
    """

    runner: Callable[..., TableRunner]
    payload: Mapping[str, Any]
    line: str


def rolls_kept(dice: Dice) -> list[dict[str, Any]]:
    """The dice of an action as its line keeps them: each roll as the record
    writes it, with whether it was typed in and how many times Roll was
    pressed for it."""
    return [
        {**roll, ROLL_STATED: not die.rolled_here, ROLL_AGAIN: die.rolled_again}
        for roll, die in zip(roll_payload(dice.records), dice.held, strict=True)
    ]


def as_accepted(record: RollRecord, die: HeldDie) -> str:
    """What a roll's line says the dice showed: the faces rolled here or the
    total typed in, which of the two it was, and how many times Roll was
    pressed first."""
    said = words().log
    if not die.rolled_again:
        again = ""
    elif die.rolled_again == 1:
        again = said.rolled_again_once
    else:
        again = said.rolled_again.format(times=die.rolled_again)
    if die.rolled_here:
        return said.rolled_faces.format(faces=_faces(record), again=again)
    return said.stated_faces.format(total=die.total, again=again)


def _faces(record: RollRecord) -> str:
    """A roll's faces as the engine's line lists them."""
    return ", ".join(map(str, record.faces))


def engine_lines(told: list[dict[str, Any]], dice: Dice) -> list[str]:
    """The engine's lines for an action, as the log shows them.

    The engine prints every roll as if it had just thrown it, so on each
    roll's line the faces are replaced by the configured words for a die
    rolled here or a total typed in (:func:`as_accepted`). Dice nobody was
    shown first (``KeptRolls``) were not accepted, and their lines stand as
    written.
    """
    if isinstance(dice, KeptRolls):
        return [event[ENGINE_MESSAGE] for event in told]
    # Each roll line is matched to the first roll kept for it, in the order
    # the engine asked.
    waiting = list(zip(dice.records, dice.held, strict=True))
    lines = []
    for event in told:
        line = event[ENGINE_MESSAGE]
        rolled = (
            event[ENGINE_PAYLOAD]
            if event[ENGINE_EVENT_TYPE] == BattleEvent.ROLL
            else None
        )
        kept = next(
            (
                (record, die)
                for record, die in waiting
                if rolled is not None
                and (record.purpose, record.specification, record.total)
                == (rolled["purpose"], rolled["specification"], rolled["total"])
            ),
            None,
        )
        if kept is not None:
            waiting.remove(kept)
            record, die = kept
            accepted = as_accepted(record, die)
            as_thrown = f"{record.specification}: [{_faces(record)}]"
            if as_thrown in line:
                line = line.replace(as_thrown, f"{record.specification}: {accepted}", 1)
            else:
                line = words().log.roll_marked.format(line=line, roll=accepted)
        lines.append(line)
    return lines


def resolve_action(
    expedition: Expedition,
    actor: Any,
    pairing: Pairing,
    letter: str | None,
    dice: Dice,
    *,
    setup: Mapping[str, Any] | None = None,
    set_loss: SetLoss | None = None,
) -> ExpeditionEvent:
    """Take one option for a pairing's attacker and write what became of it.

    Called with the expedition's row locked. Everything up to the engine's
    last roll happens on scratch figures; a refusal, or a die still owed,
    leaves nothing written.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        pairing: The pairing.
        letter: The engine's letter for the option, or ``None`` for the
            paired attack.
        dice: Whose dice.
        setup: What the combat workbench set up to hold the first die
            (``Pairing.held_setup``), kept in the line for its undo to hand
            back; nothing for a blow the workbench did not set up.
        set_loss: What the Game Master set the target to lose, if anything.

    Raises:
        ExpeditionRefusal: Either figure cannot be seated or is on a live
            board; the attacker is out of the fight; the option is not on
            the menu the engine builds for the pair now; or a stated total
            is one its dice cannot show.
        DieOwed: The dice throw none of their own, and the engine asked for
            one they do not hold.
    """
    attacker, target = _seat_both(pairing)
    laid = lay_pairing(pairing, attacker.figure, target.figure)
    menu = menu_for(laid, attacker.figure)
    option = _option_for(pairing, menu, letter)
    aimed = option.target_id is not None
    # Read before the engine turns the attacker to face its target: an
    # attack from the side or the rear is logged as one, since the engine's
    # name for it (CHARGE ATTACK) does not say.
    where = came_from(position_of(attacker.figure, target.figure))
    return _take_action(
        expedition,
        actor,
        laid.state,
        attacker,
        (attacker, target),
        option,
        dice,
        modifier=pairing.modifier,
        pairing_id=pairing.pk,
        where=where if aimed else "",
        against=(
            words().log.action_against.format(target=target.figure.name)
            if aimed
            else ""
        ),
        setup=setup,
        set_loss=set_loss,
    )


def own_option(state: BattleState, figure: CombatantState, letter: str) -> Any:
    """The option of that letter among a fighter's own on a table of its own
    (:func:`expeditions.combat.lay_own`).

    Raises:
        ExpeditionRefusal: It is not one of them the dashboard resolves.
    """
    for option in own_menu(state, figure):
        if option.letter == letter and may_act(option):
            return option
    raise ExpeditionRefusal(words().refusals.not_on_own_menu.format(name=figure.name))


def resolve_own_action(
    expedition: Expedition,
    actor: Any,
    seat: Seat,
    letter: str,
    dice: Dice | None = None,
    *,
    setup: Mapping[str, Any] | None = None,
) -> ExpeditionEvent:
    """Take one option aimed at nobody, the fighter's own action (Defend,
    Stand up, Pick up a weapon), and write what became of it.

    Called with the expedition's row locked. The fighter is laid on a table
    of its own, with whoever it is set in melee with beside it and the
    weapons at its feet (:func:`expeditions.combat.lay_own`), and only its
    own seat is written: those beside it are there for the engine to read
    its engagement from. No die is thrown here: an option that asks for one
    not in ``dice`` is refused.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        seat: The fighter's seat, saved.
        letter: The engine's letter for the option.
        dice: The dice thrown for it; none when not given.
        setup: What the combat workbench saved to take the action (the seat
            itself, if it never was), kept in the line for its undo to hand
            back.

    Raises:
        ExpeditionRefusal: The fighter cannot be seated, is on a live board
            or is out of the fight; the option is not one of its own the
            dashboard resolves now; or it asks for a die.
    """
    side = _seat_side(seat, ATTACKER_ID)
    _refuse_unless_active(side)
    state = lay_own(seat, side.figure)
    option = own_option(state, side.figure, letter)
    try:
        return _take_action(
            expedition,
            actor,
            state,
            side,
            (side,),
            option,
            dice or StatedDice(),
            modifier=0,
            pairing_id=None,
            where="",
            against="",
            setup=setup,
            set_loss=None,
        )
    except DieOwed:
        # Refused at the press, not by a disabled Resolve: whether an option
        # rolls is known only by playing it, and none the dashboard offers
        # under Nobody does (Draw dagger needs hand to hand it never keeps).
        raise ExpeditionRefusal(words().refusals.own_action_rolls) from None


def _take_action(
    expedition: Expedition,
    actor: Any,
    state: BattleState,
    acting: Side,
    sides: tuple[Side, ...],
    option: Any,
    dice: Dice,
    *,
    modifier: int,
    pairing_id: int | None,
    where: str,
    against: str,
    setup: Mapping[str, Any] | None,
    set_loss: SetLoss | None,
) -> ExpeditionEvent:
    """Have a figure take an option on its table, write each of ``sides``
    where it belongs (:func:`settle`), and write the line: the one path of a
    pairing's action (:func:`resolve_action`) and a fighter's own
    (:func:`resolve_own_action`). The dice thrown for any choice of the
    actor's (:mod:`expeditions.action_due`) go with it.

    Args:
        state: The engine's state of the table, the figures on it seated.
        acting: The figure taking the option.
        sides: The figures written afterwards, the acting one first; any
            other on the table is thrown away.
        modifier: The Game Master's modifier to any attack in it.
        pairing_id: The pairing the action is for; ``None`` for a fighter's
            own.
        where: The side or the rear the blow came from, in words, or ``""``.
        against: Whom it was aimed at, in words, or ``""``.
        setup: What the combat workbench set up to take it, for the undo.
        set_loss: What the Game Master set the target to lose, if anything.
    """
    told = play(
        state,
        acting.figure,
        option,
        dice,
        modifier=modifier,
        runner=TableRunner if set_loss is None else set_loss.runner,
    )
    expedition.actions_due.filter(actor=seat_ref(acting.seat)).delete()
    settled = [settle(expedition, actor, state, side) for side in sides]
    return record_event(
        expedition,
        KIND_ACTION,
        actor=actor,
        payload={
            PAYLOAD_PAIRING: pairing_id,
            PAYLOAD_LETTER: option.letter,
            PAYLOAD_OPTION: option.name,
            PAYLOAD_AIMED: option.target_id is not None,
            PAYLOAD_SEATS: settled,
            ROLLS: rolls_kept(dice),
            PAYLOAD_ENGINE: [
                {key: event[key] for key in ENGINE_EVENT_KEPT} for event in told
            ],
            **({PAYLOAD_SETUP: dict(setup)} if setup else {}),
            **({} if set_loss is None else set_loss.payload),
        },
        lines=[
            *engine_lines(told, dice),
            *(() if set_loss is None else (set_loss.line,)),
        ],
        attacker=acting.figure.name,
        option=option.name,
        where=where,
        against=against,
        stated=words().log.action_stated if any(dice.stated_rolls) else "",
    )
