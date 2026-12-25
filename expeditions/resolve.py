"""Resolving an action on the dashboard's combat table (issue #427).

A pairing's row says what its attacker needs; here the action is taken. The
dice are the site's roller's and the arithmetic is the engine's: the two
figures are seated fresh from their records and laid on the pairing's table
(:mod:`expeditions.seating`, :mod:`expeditions.table`), the engine's own menu
is built for them, and the option asked for is run by the engine's turn
runner exactly as the hex board runs it (``TurnRunner.execute_action``).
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
situational one, in a runner that differs from the engine's in that alone
(:class:`expeditions.table.TableRunner`).

Whose dice: the site's roller throws them (:func:`act`), for a monster, a
person or a party member; or they were thrown at the table, by a player or
by the Game Master, and he types what they showed, one roll at a time as the
engine asks for them (:func:`state_die`). For a stated blow the roller is
never asked, and the action is written, marked as stated, only when the
engine asks for no more. A party member's row offers both.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.db.models import Q
from tarmar_engine.state import BattleState, CombatantState

from characters import services as character_services
from characters.models import Character
from common.rolling import Roller, roll_payload

from .combat import (
    ATTACKER_ID,
    TARGET_ID,
    came_from,
    clear_departed,
    lay_pairing,
    menu_for,
    option_meant,
    paired_attack,
    position_of,
    read_exchange,
    seat_ref,
    stale_words,
)
from .dice import (
    DieOwed,
    HeldDice,
    HeldDie,
    KeptRolls,
    MatchedDice,
    Owed,
    StatedDice,
    held_dice,
)
from .events import record_event
from .models import KIND_ACTION, Expedition, ExpeditionEvent, Pairing, Seat
from .panels import ACTION_PANELS
from .payload_keys import SEATS
from .seating import (
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    NotSeated,
    kept_after,
    seat_name,
    seated,
    weapon_kept,
)
from .services import (
    STARTED_BODY,
    STARTED_FATIGUE,
    ExpeditionRefusal,
    locked,
    refuse_unless_seen,
)
from .table import ENGINE_PAYLOAD, play
from .wording import words

#: What an action's event keeps, beside the dice (``rolls``).
PAYLOAD_PAIRING = "pairing_id"
PAYLOAD_LETTER = "letter"
PAYLOAD_OPTION = "option"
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
#: The engine's own events for the action, each as the engine wrote it: what
#: kind it is, who acted, its numbers and its line.
PAYLOAD_ENGINE = "engine"
ENGINE_EVENT_KEPT: tuple[str, ...] = ("event_type", "actor", ENGINE_PAYLOAD, "message")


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
        if self.seat.figure is not None:
            return self.seat.figure.character
        return self.seat.member


def _character_of(seat: Seat) -> Character | None:
    """The character a seat's fighter is, or ``None`` for a monster."""
    return seat.figure.character if seat.figure is not None else seat.member


def live_fight_refusal(seat: Seat) -> str:
    """Why a seat's fighter cannot take part in an action here, in words:
    a character on a live board, whose own turns write the same wounds;
    ``""`` for anyone else. The one test, for the resolving
    (:func:`_seat_both`) and for what the combat workbench offers."""
    character = _character_of(seat)
    if character is not None and character_services.seated_in_a_live_fight(character):
        return words().refusals.in_a_live_fight.format(name=seat_name(seat))
    return ""


def _seat_both(pairing: Pairing) -> tuple[Side, Side]:
    """Seat a pairing's attacker and target for an action.

    Raises:
        ExpeditionRefusal: Either cannot be seated, either is on a live
            board whose own turns write the same wounds, or the attacker is
            out of the fight.
    """
    refusals = words().refusals
    sides = []
    for seat, combatant_id in (
        (pairing.attacker, ATTACKER_ID),
        (pairing.target, TARGET_ID),
    ):
        name = seat_name(seat)
        if refused := live_fight_refusal(seat):
            raise ExpeditionRefusal(refused)
        try:
            figure = seated(seat, combatant_id)
        except NotSeated:
            raise ExpeditionRefusal(refusals.not_seated.format(name=name)) from None
        sides.append(
            Side(
                seat=seat,
                figure=figure,
                fatigue=figure.fatigue,
                body=figure.body,
                alive=figure.alive,
            )
        )
    attacker, target = sides
    if not attacker.figure.active:
        raise ExpeditionRefusal(
            refusals.acts_while_down.format(name=attacker.figure.name)
        )
    return attacker, target


def _write_wounds(
    expedition: Expedition, actor: Any, side: Side
) -> tuple[int, int, bool, bool]:
    """Write what the action took from one figure where its wounds live.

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
) -> dict[str, Any]:
    """Write one figure's part of an action, and say what was written.

    The wounds first; then, with the records as they now stand, the seat is
    read fresh and keeps only what the engine's figure has that a fresh one
    does not (:func:`expeditions.seating.kept_after`).
    """
    seat = side.seat
    table_state_before = dict(seat.table_state)
    ground_before = list(seat.ground_weapons)
    fatigue_lost, body_lost, died, opened = _write_wounds(expedition, actor, side)
    if seat.figure is not None:
        seat.figure.refresh_from_db()
    if seat.member is not None:
        seat.member.refresh_from_db()
    fresh = seated(seat, side.figure.combatant_id, with_table_state=False)
    seat.table_state = kept_after(side.figure, fresh)
    seat.ground_weapons = _lying_at(state, side.figure)
    seat.save(update_fields=["table_state", "ground_weapons", "started_pools"])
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
#: table, or the combat workbench's, which mixes the two die by die; or an
#: action's own, played again with its damage set by hand.
Dice = KeptRolls | StatedDice | HeldDice | MatchedDice


def engine_lines(told: list[dict[str, Any]], dice: Dice) -> list[str]:
    """The engine's lines for an action, as the log shows them.

    A roll thrown here is the engine's line as written, its faces with it.
    The engine prints a stated roll the same way, as if the server had
    thrown it, so each stated roll's line, die by die, has its faces
    replaced by the configured words for a total stated at the table.
    """
    flags = dice.stated_rolls
    if not any(flags):
        return [event["message"] for event in told]
    # Each roll line is matched to the first roll kept for it, in the order
    # the engine asked: one thrown here keeps its line as written.
    waiting = list(zip(dice.records, flags, strict=True))
    lines = []
    for event in told:
        line = event["message"]
        rolled = event[ENGINE_PAYLOAD] if event["event_type"] == "roll" else None
        kept = next(
            (
                (record, stated)
                for record, stated in waiting
                if rolled is not None
                and (record.purpose, record.specification, record.total)
                == (rolled["purpose"], rolled["specification"], rolled["total"])
            ),
            None,
        )
        if kept is not None:
            waiting.remove(kept)
        record = kept[0] if kept is not None and kept[1] else None
        if record is not None:
            stated = words().log.stated_faces.format(total=record.faces[0])
            as_thrown = f"{record.specification}: [{record.faces[0]}]"
            if as_thrown in line:
                line = line.replace(as_thrown, f"{record.specification}: {stated}", 1)
            else:
                line = words().log.stated_marked.format(line=line, stated=stated)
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

    Raises:
        ExpeditionRefusal: Either figure cannot be seated or is on a live
            board; the attacker is out of the fight; the option is not on
            the menu the engine builds for the pair now; or a stated total
            is one its dice cannot show.
        DieOwed: The dice are stated ones, and the engine asked for one not
            stated yet.
    """
    attacker, target = _seat_both(pairing)
    laid = lay_pairing(pairing, attacker.figure, target.figure)
    menu = menu_for(laid, attacker.figure)
    option = _option_for(pairing, menu, letter)
    # Read before the engine turns the attacker to face its target: an
    # attack from the side or the rear is logged as one, since the engine's
    # name for it (CHARGE ATTACK) does not say.
    where = came_from(position_of(attacker.figure, target.figure))
    told = play(laid, attacker.figure, option, dice, modifier=pairing.modifier)

    settled = [
        settle(expedition, actor, laid.state, side) for side in (attacker, target)
    ]
    said = words().log
    aimed = option.target_id is not None
    flags = dice.stated_rolls
    return record_event(
        expedition,
        KIND_ACTION,
        actor=actor,
        payload={
            PAYLOAD_PAIRING: pairing.pk,
            PAYLOAD_LETTER: option.letter,
            PAYLOAD_OPTION: option.name,
            PAYLOAD_SEATS: settled,
            ROLLS: [
                {**roll, ROLL_STATED: stated}
                for roll, stated in zip(roll_payload(dice.records), flags, strict=True)
            ],
            PAYLOAD_ENGINE: [
                {key: event[key] for key in ENGINE_EVENT_KEPT} for event in told
            ],
            **({PAYLOAD_SETUP: dict(setup)} if setup else {}),
        },
        lines=engine_lines(told, dice),
        attacker=attacker.figure.name,
        option=option.name,
        where=where if aimed else "",
        against=(
            said.action_against.format(target=target.figure.name) if aimed else ""
        ),
        stated=said.action_stated if any(flags) else "",
    )


def act(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    letter: object = None,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Resolve one action of a pairing's attacker with the site's dice.

    For a monster, a person or a party member alike. A member's blow may be
    rolled here or thrown at the table and typed in (:func:`state_die`); the
    Game Master chooses, blow by blow, by which he presses.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        pairing_id: The pairing.
        letter: The engine's letter for the option to take, or ``None`` for
            the paired attack.
        roller: What throws the dice; the site's own when not given (a test
            names the dice through this).

    Returns:
        The log line, the engine's own lines under it.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
        ExpeditionRefusal: Dice stated at the table are held for the
            pairing; or any refusal of :func:`resolve_action`.
    """
    refusals = words().refusals
    if letter is not None and not isinstance(letter, str):
        raise ExpeditionRefusal(refusals.unknown_option)
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = pairing_of(expedition, pairing_id)
        if pairing.stated:
            raise ExpeditionRefusal(refusals.dice_held)
        return resolve_action(
            expedition, actor, pairing, letter, KeptRolls(roller or Roller())
        )


def state_die(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    total: object,
    held: object,
    asked: object,
) -> ExpeditionEvent | Owed:
    """Take one total thrown at the table for a pairing's attack.

    The paired blow is resolved with the dice stated so far, this one last,
    by the engine as any blow is. Where the engine then asks for a die not
    stated yet (the damage after a hit, the confirm after a natural 20, the
    fumble's die after a natural 1), nothing of the action is written: the
    totals are held on the pairing, and the answer says what to throw next.
    When the engine asks for no more, the action is written as one resolved
    here is, marked as stated, and the held totals are let go.

    The site's roller is never asked. Anyone's dice may be stated: a
    player's for their character, or the Game Master's own for a monster.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        pairing_id: The pairing.
        total: What the dice showed, the dice alone: the engine adds what
            the roll adds.
        held: How many dice the page that asked was showing as held for
            the row. A total answers the roll the page asked for, and a page
            drawn before another die was stated or the dice were started
            over asks for a different roll than the row now does: a 3 typed
            for a d20 must not be taken as the damage.
        asked: The roll the page that asked was asking for, as
            :func:`asked_mark` writes one: its dice and what they are for.
            The count alone does not name the roll: after the dice are
            started over and one is stated afresh, the row may hold as many
            as the stale page showed and be asking for a different die.

    Returns:
        The log line when the action is resolved, else the die now owed.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
        ExpeditionRefusal: ``total`` is no whole number, or one the dice the
            engine asked for cannot show; the row holds another number of
            dice than the page that asked was showing, or asks for another
            roll than that page asked for; the dice held no
            longer fit the figures as they now stand; or any refusal of
            :func:`resolve_action`.
    """
    refusals = words().refusals
    if isinstance(total, bool) or not isinstance(total, int):
        raise ExpeditionRefusal(refusals.stated_not_a_number)
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = pairing_of(expedition, pairing_id)
        # Another tab may have resolved the blow: every panel an action
        # touches is drawn again.
        refuse_unless_seen(
            held, len(pairing.stated), refusals.stated_out_of_step, ACTION_PANELS
        )
        row = read_exchange(pairing)
        if row.stated_note:
            # The dice held no longer fit the table they were thrown against.
            raise ExpeditionRefusal(row.stated_note)
        # A row that asks for no die now draws no box, and its mark is empty:
        # a total for it is refused below, as coming from a page that showed
        # another roll, or in the words that say why nothing is priced.
        refuse_unless_seen(
            asked, row.asked_mark, refusals.stated_out_of_step, ACTION_PANELS
        )
        stated = [*pairing.stated, total]
        # Dice the combat workbench holds keep the faces it rolled, so the
        # line shows them as thrown; a total typed in is one face.
        dice = HeldDice(
            [*held_dice(pairing.stated, pairing.held_faces), HeldDie(total)]
        )
        try:
            # Dice the combat workbench holds are for its option, which the
            # row reads and prices too, and the line carries what it set up
            # to hold them, for the undo; a row's own are for the paired
            # attack, and set up nothing.
            event = resolve_action(
                expedition,
                actor,
                pairing,
                pairing.held_letter or None,
                dice,
                setup=pairing.held_setup or None,
            )
        except DieOwed as asked:
            if not pairing.stated:
                # The first die: what every die of the attack is thrown
                # against from here (expeditions.combat.table_mark).
                pairing.stated_against = row.table_mark
            pairing.stated = stated
            # The die typed here was stated, not rolled: its faces are none.
            pairing.held_faces = [*pairing.held_faces[: len(stated) - 1], None]
            pairing.save(update_fields=["stated", "stated_against", "held_faces"])
            return asked.owed
        if dice.left_over:
            # The blow ended before the dice held ran out, which it did not
            # when they were stated: the figures have changed under them.
            # Raised, so that what the action wrote is rolled back.
            raise ExpeditionRefusal(stale_words())
        if pairing.stated:
            pairing.stated = []
            pairing.save(update_fields=["stated"])
        return event


@dataclass(frozen=True)
class ResolvedAll:
    """What one press of "Resolve every attack rolled here" did.

    Attributes:
        events: The log lines written, in order: one for each attack
            resolved.
        passed_over: One line for each pairing passed over, naming the two
            and why, in the words its own Resolve would have been refused in.
    """

    events: list[ExpeditionEvent]
    passed_over: list[str]


def resolve_all(expedition_id: int, actor: Any) -> ResolvedAll:
    """Resolve the paired attack of everyone whose dice the site rolls, in
    the order the pairings stand: every monster and person, and each party
    member the Game Master has set to be rolled here
    (:func:`expeditions.combat.set_rolled_here`). A member whose player
    rolls is left for their player.

    Each is its own action and its own log line, resolved from the records
    as the one before it left them, so a figure felled by an earlier blow
    strikes no later one. A pairing with no attack to resolve now is passed
    over, and the answer says which and why.

    Returns:
        What was resolved and what was passed over.

    Raises:
        ExpeditionRefusal: Nobody whose dice are rolled here is set against
            anyone, or every one that is was passed over: a press that
            resolves nothing says so, and why (Spencer, 2026-12-23, after
            four presses that answered with the same page and said nothing).
    """
    said = words().combat_panel
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        waiting = [
            (pairing.pk, seat_name(pairing.attacker), seat_name(pairing.target))
            for pairing in expedition.pairings.filter(
                Q(attacker__member__isnull=True)
                | Q(attacker__member_id__in=expedition.rolled_here)
            ).select_related(
                "attacker__member",
                "attacker__figure",
                "target__member",
                "target__figure",
            )
        ]
    events = []
    passed_over = []
    for pairing_id, attacker, target in waiting:
        try:
            events.append(act(expedition_id, actor, pairing_id))
        except ExpeditionRefusal as refusal:
            passed_over.append(
                said.passed_over.format(
                    attacker=attacker, target=target, reason=str(refusal)
                )
            )
        except Pairing.DoesNotExist:
            # Parted since the list was read: nobody to resolve or to name.
            continue
    if not events and not passed_over:
        raise ExpeditionRefusal(said.no_monster_set)
    if not events:
        raise ExpeditionRefusal(
            said.resolved_none.format(passed=said.passed_over_joiner.join(passed_over))
        )
    return ResolvedAll(events, passed_over)
