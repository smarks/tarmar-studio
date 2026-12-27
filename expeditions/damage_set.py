"""The damage of a blow set by hand on the combat workbench (issue #427).

The Game Master's override of what a blow resolved here did to its target,
above all to change a blow that dropped someone, or did not. It is never
refused for the amount: any whole number from 0 up in each pool, past the
target's whole pool included (issue #552). The one bound is what the
target's record can hold (:func:`_record_holds`).

**The action played again with the set damage.** In one locked change the
two fighters are seated as they stood before the blow (the records as they
are now, with what the blow took given back, and the table states and the
weapons lying as the blow found them), laid on the pairing's table, and the
action is played again with its own option and its own dice, through a turn
runner told the loss (:class:`SetDamageRunner`). At the first blow that
reaches the target it writes the set loss to the pools once, asks the
engine's own unconsciousness check once, and makes at most one interruption
roll, under the engine's own condition; a later blow of the same action on
the target writes nothing and says nothing. Where no blow reached the target
the same three steps run once after the action. Then both seats are settled
as any action's are (:func:`expeditions.resolve.settle`), from what the blow
had left to what the setting leaves, so the record ends as if the blow had
done the set damage: a target the rules dropped and the Game Master did not
stays up, and one the rules left standing and he dropped is down and owes
its save.

Before that, the action is played again with its own dice and nothing set,
and must play out exactly as its line says. It is the one check that the
table around the blow (the pair's facts, whoever stands beside them) is
still the table it was resolved on.

The dice are the blow's own while the action played again asks for the
same rolls; from the first roll that differs (a craft's interruption roll
the setting adds or skips), each is thrown on the site's roller and marked
new, and the blow's dice never asked for are set aside, and said to be
(:class:`expeditions.dice.MatchedDice`).

**When it is refused**, in words shown beside the control (:func:`setting`)
and given to a press (:func:`set_damage`) alike: a blow of an earlier turn;
a blow whose damage was shared among several figures; either fighter dead
since, or a character on a live board; a later line that touched either of
them; either seat holding other than the blow left; the two no longer
paired; and the blow no longer playing out as it did.

**Recorded** as a line of its own, which Undo takes back like an action's,
only while both seats hold what it left. A second setting corrects the
action again from before the blow, and names the setting it replaces; it is
allowed only while the first is the last thing that touched the two.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from tarmar_engine.state import BODY_POOL, FATIGUE_POOL, CombatantState

from battle.models import BattleEvent
from characters.models import MAX_INT_FIELD_VALUE
from characters.services import MAX_POOL_DAMAGE
from common.rolling import Roller

from .combat import (
    ATTACKER_ID,
    LET_GO_ATTACKER,
    LET_GO_TARGET,
    STANCE_SEAT,
    TARGET_ID,
    clear_departed,
    lay_pairing,
    menu_for,
    option_meant,
    seats_at_the_table,
)
from .dice import DieOwed, HeldDice, HeldDie, KeptRoll, MatchedDice
from .encounters import PAYLOAD_ENCOUNTER
from .events import record_event
from .models import (
    EVENT_SEQUENCE,
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_DICE_LET_GO,
    KIND_DICE_SET_ASIDE,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REFINED,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PEOPLE_ADDED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_POOLS,
    KIND_READIED,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_REVIVE,
    KIND_STANCE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    KIND_TERRAIN_SET,
    KIND_TURN,
    KIND_UNDONE,
    Expedition,
    ExpeditionEvent,
    Pairing,
    Seat,
)
from .panels import ACTION_PANELS
from .resolve import (
    BODY_LOST,
    ENGINE_EVENT_KEPT,
    FATIGUE_LOST,
    FIGHT_CLOSED,
    GROUND_AFTER,
    GROUND_BEFORE,
    OPENED_FIGHT,
    PAYLOAD_AIMED,
    PAYLOAD_ENGINE,
    PAYLOAD_LETTER,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    ROLL_AGAIN,
    ROLL_STATED,
    ROLLS,
    SEAT,
    SEAT_REF,
    Side,
    engine_lines,
    live_fight_refusal,
    pairing_of,
    rolls_kept,
    settle,
)
from .seating import (
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    TURN_TABLE_STATES,
    NotSeated,
    character_of,
    seat_name,
    seat_ref,
    seated,
)
from .services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_FIGURE,
    POOL_DAMAGE_FIELDS,
    ExpeditionRefusal,
    Unchanged,
    locked,
    refuse_unless_seen,
    saved_seats_at_the_table,
    saves_kept,
    turn_began,
)
from .table import (
    ENGINE_EVENT_TYPE,
    ENGINE_MESSAGE,
    ENGINE_PAYLOAD,
    Table,
    TableRunner,
    play,
)
from .wording import words

#: What a setting's line keeps, beside the seats, the dice and the engine's
#: events (as an action's line keeps them): which action it set, the line it
#: replaces (``None`` for the first), what the rules gave the target and
#: what was set.
PAYLOAD_ACTION = "action_sequence"
PAYLOAD_REPLACES = "replaces_sequence"
PAYLOAD_RULES_LOSS = "rules_loss"
PAYLOAD_SET_LOSS = "set_loss"
LOSS_FATIGUE = "fatigue"
LOSS_BODY = "body"
#: On each roll kept: whether it was thrown for this setting, because the
#: action played again asked, at that place or before it, for another roll
#: than the blow did (:class:`expeditions.dice.MatchedDice`).
ROLL_NEW = "new"
#: The blow's own rolls the action played again never asked for, as its
#: line kept them.
PAYLOAD_LEFT_OVER = "left_over"
#: How the engine marks the line of a figure's share of a burst
#: (``TurnRunner.apply_damage``'s ``share_of``).
SHARE_DIVISOR = "divisor"
#: What the payload of the engine's damage line (``BattleEvent.DAMAGE``)
#: names: whom the damage struck and the rolls that caused it.
DAMAGE_TARGET = "target"
DAMAGE_CHAIN = "chain"

#: Kinds of line that touch no fighter's seat or record. Every other kind
#: is read for whom it touched (:func:`_touches`), and a kind this module
#: does not know is taken to touch both, so a new kind cannot slip past.
_TOUCHES_NOBODY: frozenset[str] = frozenset(
    {
        KIND_STARTED,
        KIND_ENDED,
        KIND_REOPENED,
        KIND_RENAMED,
        KIND_MEMBER_ADDED,
        KIND_DAYS,
        KIND_TERRAIN_SET,
        KIND_ENCOUNTER_ROLLED,
        KIND_BEASTS_ADDED,
        KIND_PEOPLE_ADDED,
        KIND_CHARACTER_CREATED,
        KIND_INITIATIVE_ROLLED,
        KIND_INITIATIVE_SET,
        KIND_FIGURE_RENAMED,
        KIND_UNDONE,
    }
)
#: Kinds of line about one character, named by the line.
_ABOUT_A_CHARACTER: frozenset[str] = frozenset(
    {KIND_POOLS, KIND_MEMBER_REMOVED, KIND_SURVIVAL_SAVE, KIND_DEATH, KIND_REVIVE}
)
#: Kinds of line about one figure, named by the line.
_ABOUT_A_FIGURE: frozenset[str] = frozenset(
    {
        KIND_FIGURE_POOLS,
        KIND_FIGURE_VARIED,
        KIND_FIGURE_REFINED,
        KIND_PERSON_TABLES_ROLLED,
        KIND_FIGURE_REMOVED,
        KIND_SURVIVAL_SAVE,
        KIND_DEATH,
        KIND_REVIVE,
    }
)
#: Kinds of line that hand back a workbench's setup between two fighters,
#: who are named by name.
_SETUP_LET_GO: frozenset[str] = frozenset({KIND_DICE_SET_ASIDE, KIND_DICE_LET_GO})


@dataclass(frozen=True)
class Setting:
    """The control that sets a blow's damage by hand, as the page shows it.

    Attributes:
        action: The sequence of the action's line.
        seen: The sequence of the line the blow's damage now stands on: the
            action's, or the newest setting of it. A press sends it back,
            and one from a page showing another is refused.
        target: Who the blow struck.
        fatigue: The Fatigue the blow takes from the target now.
        body: And the Body.
        why_not: Why the damage cannot be set, in words; ``""`` when it can.
    """

    action: int
    seen: int
    target: str
    fatigue: int
    body: int
    why_not: str = ""


@dataclass(frozen=True)
class _Ready:
    """A blow whose damage may be set: everything the playing again needs.

    Attributes:
        course: The action's line, then each setting of it standing, oldest
            first.
        pairing: The pair, with both fighters.
        back: For each seat by primary key, the Fatigue and Body the blow
            (and its settings) took, to be given back to seat the fighter as
            it stood before the blow.
        option: The option of the engine's menu the action took.
        opened: The seats whose character's fight the blow opened, as its
            course now stands.
    """

    course: tuple[ExpeditionEvent, ...]
    pairing: Pairing
    back: Mapping[int, tuple[int, int]]
    option: Any
    opened: frozenset[int]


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


def _kept(rolls: Sequence[Mapping[str, Any]]) -> list[KeptRoll]:
    """An action's dice as its line keeps them, to play it again with: each
    roll's dice and purpose, and what it showed (a total stated at the table
    as one face, a die thrown here with its own)."""
    return [
        KeptRoll(
            specification=roll["specification"],
            purpose=roll["purpose"],
            die=HeldDie(
                sum(roll["faces"]),
                None if roll.get(ROLL_STATED) else tuple(roll["faces"]),
                roll.get(ROLL_AGAIN, 0),
            ),
        )
        for roll in rolls
    ]


def aimed(action: ExpeditionEvent) -> bool:
    """Whether an action's line was aimed at a target, and so may have
    damage to set: as the resolving wrote it (``PAYLOAD_AIMED``). A
    fighter's own action is not, taken alone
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


def _shared(action: ExpeditionEvent) -> bool:
    """Whether the engine shared the action's damage among several figures."""
    return any(
        event[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
        and SHARE_DIVISOR in (event.get(ENGINE_PAYLOAD) or {})
        for event in action.payload.get(PAYLOAD_ENGINE) or []
    )


def _is_dead(seat: Seat) -> bool:
    """Whether a seat's fighter is dead, by its own record."""
    if seat.figure is not None and seat.figure.is_monster:
        return seat.figure.is_dead
    character = seat.figure.character if seat.figure is not None else seat.member
    return character is not None and not character.is_alive


def _touches(event: ExpeditionEvent, seats: Sequence[Seat]) -> bool:
    """Whether a line touched either fighter: their seat, or their record.

    Read from what each kind of line keeps. A kind not known here is taken
    to touch them both.
    """
    kind = event.kind
    payload = event.payload
    if kind in _TOUCHES_NOBODY:
        return False
    seat_ids = {seat.pk for seat in seats}
    characters = {
        seat.member_id or (seat.figure.character_id if seat.figure else None)
        for seat in seats
    } - {None}
    figures = {seat.figure_id for seat in seats} - {None}
    if kind in (KIND_ACTION, KIND_DAMAGE_SET):
        return any(side[SEAT] in seat_ids for side in payload.get(PAYLOAD_SEATS, []))
    if kind == KIND_STANCE:
        return payload.get(STANCE_SEAT) in {seat_ref(seat) for seat in seats}
    if kind == KIND_READIED:
        return payload.get(SEAT_ID) in seat_ids
    if kind == KIND_TURN:
        return any(str(pk) in payload.get(TURN_TABLE_STATES, {}) for pk in seat_ids)
    if kind == KIND_FIGHT_CLOSED:
        return bool(characters & set(payload.get(PAYLOAD_CLOSED, [])))
    if kind == KIND_ENCOUNTER_CLEARED:
        return any(
            seat.figure is not None
            and seat.figure.encounter_id == payload.get(PAYLOAD_ENCOUNTER)
            for seat in seats
        )
    if kind in _SETUP_LET_GO:
        # Named by name: a name either fighter goes by is taken as theirs.
        return bool(
            {payload.get(LET_GO_ATTACKER), payload.get(LET_GO_TARGET)}
            & {seat_name(seat) for seat in seats}
        )
    if kind in _ABOUT_A_CHARACTER | _ABOUT_A_FIGURE:
        return (
            payload.get(PAYLOAD_CHARACTER) in characters
            or payload.get(PAYLOAD_FIGURE) in figures
        )
    return True


def _laid_before(
    pairing: Pairing,
    back: Mapping[int, tuple[int, int]],
    parts: Sequence[Mapping[str, Any]],
) -> tuple[Table, CombatantState, CombatantState]:
    """The two fighters seated as they stood before the blow and laid on the
    pair's table: the records now with what the blow took given back, and
    each seat's table state and weapons lying as the blow found them.

    The pairing's seats are changed in memory, never saved: each call lays a
    fresh pair of scratch figures from them.
    """
    figures = []
    for seat, combatant_id, part in zip(
        (pairing.attacker, pairing.target), (ATTACKER_ID, TARGET_ID), parts, strict=True
    ):
        seat.table_state = dict(part[TABLE_STATE_BEFORE])
        seat.ground_weapons = list(part[GROUND_BEFORE])
        figures.append(seated(seat, combatant_id, pools_back=back[seat.pk]))
    attacker, target = figures
    return lay_pairing(pairing, attacker, target), attacker, target


def _ready(expedition: Expedition, action: ExpeditionEvent) -> _Ready:
    """Whether an action's damage may be set now, and what setting it needs.

    Reads only: the playing again is on scratch figures.

    Raises:
        ExpeditionRefusal: It may not, in the words the control shows.
    """
    refusals = words().refusals
    if not aimed(action):
        raise ExpeditionRefusal(refusals.damage_set_not_aimed)
    course = _course(expedition, action)
    standing = course[-1]
    sides = action.payload[PAYLOAD_SEATS]
    if action.sequence < turn_began(expedition):
        # As the page offers it: only on a blow of the turn the table is in.
        raise ExpeditionRefusal(refusals.damage_set_turn_passed)
    if _shared(action):
        raise ExpeditionRefusal(refusals.damage_set_shared)
    by_pk = {
        seat.pk: seat
        for seat in saved_seats_at_the_table(expedition)
        .filter(pk__in=[side[SEAT] for side in sides])
        .select_related("member", "figure__character")
    }
    if len(by_pk) != len(sides):
        # A seat gone without a line saying so: the table was cleared, or
        # is by the next press, the fighter having left the party.
        raise ExpeditionRefusal(refusals.damage_set_replay)
    seats = [by_pk[side[SEAT]] for side in sides]
    names = {"attacker": seat_name(seats[0]), "target": seat_name(seats[1])}
    for seat in seats:
        if _is_dead(seat):
            raise ExpeditionRefusal(
                refusals.damage_set_dead.format(name=seat_name(seat))
            )
    for seat in seats:
        # A character on a live board, whose own turns write the same wounds.
        if refused := live_fight_refusal(seat):
            raise ExpeditionRefusal(refused)
    later = expedition.events.filter(
        undone_at__isnull=True, **{f"{EVENT_SEQUENCE}__gt": standing.sequence}
    ).order_by(EVENT_SEQUENCE)
    if any(_touches(line, seats) for line in later.iterator()):
        raise ExpeditionRefusal(refusals.damage_set_later.format(**names))
    for seat, part in zip(seats, standing.payload[PAYLOAD_SEATS], strict=True):
        if (
            seat.table_state != part[TABLE_STATE_AFTER]
            or seat.ground_weapons != part[GROUND_AFTER]
        ):
            raise ExpeditionRefusal(refusals.damage_set_changed.format(**names))
    try:
        pairing = pairing_of(expedition, action.payload[PAYLOAD_PAIRING])
    except Pairing.DoesNotExist:
        raise ExpeditionRefusal(refusals.damage_set_parted.format(**names)) from None
    back = {seat.pk: _taken(course, index) for index, seat in enumerate(seats)}
    opened = set()
    for line in course:
        for part in line.payload[PAYLOAD_SEATS]:
            if part[OPENED_FIGHT]:
                opened.add(part[SEAT])
            if part.get(FIGHT_CLOSED):
                opened.discard(part[SEAT])
    try:
        laid, attacker, _before = _laid_before(pairing, back, sides)
    except NotSeated:
        raise ExpeditionRefusal(refusals.damage_set_replay) from None
    option = option_meant(
        pairing, menu_for(laid, attacker), action.payload[PAYLOAD_LETTER]
    )
    # ``aimed`` says what the line was when it was taken; this says what its
    # letter names now. The two part when the rules data has changed since,
    # or when a line from before ``PAYLOAD_AIMED`` misreads by its shape, so
    # both are read and either refuses.
    if option is not None and option.target_id != TARGET_ID:
        raise ExpeditionRefusal(refusals.damage_set_not_aimed)
    dice = HeldDice([kept.die for kept in _kept(action.payload[ROLLS])])
    if option is None:
        raise ExpeditionRefusal(refusals.damage_set_replay)
    try:
        told = play(laid.state, attacker, option, dice, modifier=pairing.modifier)
    except (DieOwed, ExpeditionRefusal):
        raise ExpeditionRefusal(refusals.damage_set_replay) from None
    as_written = [
        (event[ENGINE_EVENT_TYPE], event[ENGINE_MESSAGE])
        for event in action.payload.get(PAYLOAD_ENGINE) or []
    ]
    if (
        dice.left_over
        or [(event[ENGINE_EVENT_TYPE], event[ENGINE_MESSAGE]) for event in told]
        != as_written
    ):
        raise ExpeditionRefusal(refusals.damage_set_replay)
    return _Ready(
        course=course,
        pairing=pairing,
        back=back,
        option=option,
        opened=frozenset(opened),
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


def setting(
    expedition: Expedition,
    action: ExpeditionEvent,
    names: Mapping[str, str] | None = None,
) -> Setting:
    """The control for setting a blow's damage by hand, as the page shows
    it: what the blow takes from its target now, and why that cannot be set,
    if it cannot. Reads only.

    Args:
        expedition: The expedition.
        action: The line of the action that dealt the blow.
        names: The name of everyone at the table by their page's name, when
            the caller has read the table; read here when not given.
    """
    standing = standing_on(expedition, action)
    if not aimed(action):
        return Setting(
            action=action.sequence,
            seen=standing.sequence,
            target="",
            fatigue=0,
            body=0,
            why_not=words().refusals.damage_set_not_aimed,
        )
    struck, fatigue, body = blow_losses(expedition, action)[1]
    # By the page's name, not the seat: one back in the party has no seat yet.
    if names is None:
        names = {
            seat_ref(seat): seat_name(seat) for seat in seats_at_the_table(expedition)
        }
    shown = Setting(
        action=action.sequence,
        seen=standing.sequence,
        target=names.get(struck, ""),
        fatigue=fatigue,
        body=body,
    )
    try:
        _ready(expedition, action)
    except ExpeditionRefusal as refusal:
        return replace(shown, why_not=str(refusal))
    return shown


def _whole_number(given: object) -> int | None:
    """A whole number off a request, or ``None`` for anything else."""
    if isinstance(given, bool) or not isinstance(given, int):
        return None
    return given


def _record_holds(seat: Seat, taken: tuple[int, int], loss: tuple[int, int]) -> bool:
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


def set_damage(
    expedition_id: int,
    actor: Any,
    action: object,
    seen: object,
    fatigue: object,
    body: object,
    *,
    roller: Roller | None = None,
) -> ExpeditionEvent | Unchanged:
    """Set the damage of a blow resolved here by hand, for a Game Master.

    The action is played again from before the blow with its own option and
    dice and the loss set on its target, and both seats are settled from
    what the blow had left to what the setting leaves. A die the playing
    again asks for that the blow did not is thrown on the site's roller.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        action: The sequence of the action's line.
        seen: The sequence of the line the page showed the blow's damage
            standing on (:attr:`Setting.seen`).
        fatigue: The Fatigue the blow takes from its target.
        body: And the Body.
        roller: What throws a die the blow did not ask for; the site's own
            when not given (a test names the dice through this).

    Returns:
        The setting's line, the engine's own lines under it; or, where the
        loss is what the blow takes now, that nothing changed.

    Raises:
        PermissionDenied: ``actor`` is not a Game Master or an admin.
        ExpeditionRefusal: No such action stands; the loss is no whole
            number from 0 up, or is more than the target's record can hold;
            or any reason :func:`setting` shows.
        MovedOn: The page showed the blow's damage standing on another
            line.
    """
    refusals = words().refusals
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        line = (
            expedition.events.filter(
                kind=KIND_ACTION, undone_at__isnull=True, **{EVENT_SEQUENCE: action}
            ).first()
            if _whole_number(action) is not None
            else None
        )
        if line is None:
            raise ExpeditionRefusal(refusals.damage_set_moved_on)
        refuse_unless_seen(
            seen,
            standing_on(expedition, line).sequence,
            refusals.damage_set_moved_on,
            ACTION_PANELS,
        )
        ready = _ready(expedition, line)
        set_fatigue, set_body = _whole_number(fatigue), _whole_number(body)
        if set_fatigue is None or set_body is None or min(set_fatigue, set_body) < 0:
            raise ExpeditionRefusal(refusals.damage_set_amount)
        sides = line.payload[PAYLOAD_SEATS]
        target_seat = ready.pairing.target
        name = seat_name(target_seat)
        now = ready.back[target_seat.pk]
        if (set_fatigue, set_body) == now:
            return Unchanged(
                words().workbench.set_same.format(
                    target=name, fatigue=now[0], body=now[1]
                )
            )
        if not _record_holds(target_seat, now, (set_fatigue, set_body)):
            raise ExpeditionRefusal(refusals.damage_set_past_record.format(target=name))
        laid, attacker, struck = _laid_before(ready.pairing, ready.back, sides)
        # Known limit: a die the setting throws new is the site's, rolled at
        # the press; it cannot be stated at the table, nor seen before it.
        dice = MatchedDice(_kept(line.payload[ROLLS]), roller or Roller())
        told = play(
            laid.state,
            attacker,
            ready.option,
            dice,
            modifier=ready.pairing.modifier,
            runner=partial(
                SetDamageRunner, set_on=TARGET_ID, fatigue=set_fatigue, body=set_body
            ),
        )
        settled = _settle_both(expedition, actor, ready, laid, (attacker, struck))
        return _record(
            expedition, actor, ready, line, settled, told, dice, (set_fatigue, set_body)
        )


def _settle_both(
    expedition: Expedition,
    actor: Any,
    ready: _Ready,
    laid: Table,
    played: tuple[CombatantState, CombatantState],
) -> list[dict[str, Any]]:
    """Write both figures' parts, from what the blow had left to what the
    setting leaves, as any action's are (:func:`expeditions.resolve.settle`);
    and close a fight the blow had opened for a character it now leaves
    unhurt."""
    # Read afresh: the pairing's own seats were laid as they stood before.
    pairing = pairing_of(expedition, ready.pairing.pk)
    settled = []
    for index, (seat, figure) in enumerate(
        zip((pairing.attacker, pairing.target), played, strict=True)
    ):
        now = seated(seat, figure.combatant_id, with_table_state=False)
        part = settle(
            expedition,
            actor,
            laid.state,
            Side(
                seat=seat, figure=figure, fatigue=now.fatigue, body=now.body, alive=True
            ),
            saves_put_back=saves_kept(
                line.payload[PAYLOAD_SEATS][index] for line in reversed(ready.course)
            ),
        )
        taken = ready.back[seat.pk]
        unhurt = taken[0] + part[FATIGUE_LOST] == 0 and taken[1] + part[BODY_LOST] == 0
        if seat.pk in ready.opened and unhurt and seat.started_pools is not None:
            part[FIGHT_CLOSED] = seat.started_pools
            seat.started_pools = None
            seat.save(update_fields=["started_pools"])
        settled.append(part)
    return settled


def _record(
    expedition: Expedition,
    actor: Any,
    ready: _Ready,
    action: ExpeditionEvent,
    settled: list[dict[str, Any]],
    told: list[dict[str, Any]],
    dice: MatchedDice,
    loss: tuple[int, int],
) -> ExpeditionEvent:
    """Write the setting's line."""
    said = words().log
    rules = action.payload[PAYLOAD_SEATS][1]
    replaced = ready.course[-1] if len(ready.course) > 1 else None
    before = ready.back[ready.pairing.target_id]
    rolls = action.payload[ROLLS]
    left_over = rolls[len(rolls) - len(dice.left_over) :]
    lines = engine_lines(told, dice)
    if left_over:
        lines.append(
            said.damage_set_left_over.format(
                totals=said.dice_set_aside_joiner.join(
                    str(sum(roll["faces"])) for roll in left_over
                )
            )
        )
    return record_event(
        expedition,
        KIND_DAMAGE_SET,
        actor=actor,
        payload={
            PAYLOAD_ACTION: action.sequence,
            PAYLOAD_REPLACES: replaced.sequence if replaced is not None else None,
            PAYLOAD_PAIRING: ready.pairing.pk,
            PAYLOAD_SEATS: settled,
            PAYLOAD_RULES_LOSS: {
                LOSS_FATIGUE: rules[FATIGUE_LOST],
                LOSS_BODY: rules[BODY_LOST],
            },
            PAYLOAD_SET_LOSS: {LOSS_FATIGUE: loss[0], LOSS_BODY: loss[1]},
            ROLLS: [
                {**roll, ROLL_NEW: new}
                for roll, new in zip(rolls_kept(dice), dice.new_rolls, strict=True)
            ],
            PAYLOAD_LEFT_OVER: left_over,
            PAYLOAD_ENGINE: [
                {key: event[key] for key in ENGINE_EVENT_KEPT} for event in told
            ],
        },
        lines=lines,
        attacker=seat_name(ready.pairing.attacker),
        target=seat_name(ready.pairing.target),
        fatigue=loss[0],
        body=loss[1],
        rules_fatigue=rules[FATIGUE_LOST],
        rules_body=rules[BODY_LOST],
        replaces=(
            said.damage_set_replaces.format(fatigue=before[0], body=before[1])
            if replaced is not None
            else ""
        ),
    )
