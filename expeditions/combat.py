"""The dashboard's combat table: who is set against whom, and what each
needs to roll (issue #427).

A Game Master running a fight at a real table points one figure at another:
a pairing. For each the panel says what the attacker needs on the d20 and
what a hit does, and lists everything else the figure may do. Nothing here
rolls a die, and no number is this module's own:

* the two figures are seated from their records by the hex board's own seat
  functions (:mod:`expeditions.seating`) and laid on a table of their own
  (:mod:`expeditions.table`);
* the Target Number and the bonus are ``tarmar_engine.combat_math
  .attack_numbers`` for the pair, with the Game Master's modifier where the
  engine takes a situational one, less what ``tarmar_engine.policy
  .action_roll_penalties`` says the roll owes for injury and for being
  off-balance;
* the face needed is counted by ``tarmar_rules.hit_probability``, naturals
  and all;
* the damage, the armour off it and the list of options are the engine's
  menu for the attacker (``battle.turn_menu.player_menu``), the one a seated
  player chooses from on the hex board.

The numbers are read each time the panel is drawn and never stored. What is
stored is what the table has and no record does: the pairings and the facts
stated of each (:class:`expeditions.models.Pairing`), each figure's stance
(:class:`expeditions.models.Seat`), and the turn count.

Arranging the table (pairing, parting, stating an arc, a range or a
modifier) writes no line in the log: it is where things stand, and the panel
shows it. A stance taken and a turn begun are things that happened, and each
writes its line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import tarmar_rules
from django.db.models import Q
from tarmar_engine import combat_math, policy
from tarmar_engine.actions import YIELD_SUFFIX
from tarmar_engine.state import CombatantState

from battle.persistence import TARMAR_PROFILE
from battle.turn_menu import player_menu
from characters.attack import MAX_SITUATIONAL
from common.helpers import database_integer

from .encounters import standing_figure
from .events import record_event
from .models import (
    ARCS,
    KIND_COMBAT_ENDED,
    KIND_STANCE,
    KIND_TURN,
    MAX_RANGE_HEXES,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from .seating import (
    DEFENDING,
    DODGING,
    PRONE,
    TABLE_STATE_FLAGS,
    NotSeated,
    kept_after,
    seat_name,
    seated,
    weapon_held,
)
from .services import (
    PAYLOAD_CLOSED,
    ExpeditionRefusal,
    NotAMember,
    close_fights,
    live_party,
    locked,
    member_character,
    open_fights,
)
from .table import HAND_TO_HAND, Table, lay_out
from .wording import words

#: How the page names a fighter: a party member by their character, anyone
#: else by their figure on the dashboard.
MEMBER_REF = "member"
FIGURE_REF = "figure"
#: The ids the two figures of a pairing have on its table.
ATTACKER_ID = 1
TARGET_ID = 2

#: The engine's names for the ways a figure attacks with the weapon in hand
#: (``tarmar_engine.actions``): a blow from where it stands, engaged or not,
#: and a shot.
BLOWS: frozenset[str] = frozenset({"ATTACK", "CHARGE ATTACK"})
SHOTS: frozenset[str] = frozenset({"MISSILE ATTACK", "ONE LAST SHOT"})
#: The options a later slice resolves on the dashboard: the attacks above,
#: the two stances, standing up, and the weapon handling a figure needs once
#: a fumble has taken its weapon. Everything else the engine lists is played
#: at the table: moves, charges into hand to hand, grapples, casts.
ON_THE_DASHBOARD: frozenset[str] = frozenset(
    {
        "ATTACK",
        "MISSILE ATTACK",
        "ONE LAST SHOT",
        "DEFEND",
        "DODGE",
        "STAND UP",
        "READY WEAPON",
        "CHANGE WEAPON",
        "PICK UP WEAPON",
        "DRAW DAGGER",
        "SHEATHE WEAPON",
    }
)
#: The stances a seat's controls set, by the engine's field names.
STANCES: tuple[str, ...] = (DEFENDING, DODGING, PRONE)
#: A modifier as the form sends it: a sign and a few ASCII digits.
_SIGNED_NUMBER = re.compile(r"[+-]?[0-9]{1,3}")


def member_ref(character_id: int) -> str:
    """How the page names a party member at the table."""
    return f"{MEMBER_REF}-{character_id}"


def figure_ref(figure_id: int) -> str:
    """How the page names a monster or a person at the table."""
    return f"{FIGURE_REF}-{figure_id}"


def seat_ref(seat: Seat) -> str:
    """How the page names a seat's fighter."""
    if seat.figure_id is not None:
        return figure_ref(seat.figure_id)
    assert seat.member_id is not None
    return member_ref(seat.member_id)


def _fighter(
    expedition: Expedition, ref: object
) -> tuple[Any, ExpeditionFigure | None]:
    """The party member or the standing figure a reference names.

    Returns:
        ``(member, None)`` or ``(None, figure)``.

    Raises:
        ExpeditionRefusal: It names nobody at this table: not a reference,
            not a current member of the party, not a figure standing here.
    """
    nobody = ExpeditionRefusal(words().refusals.unknown_fighter)
    if not isinstance(ref, str):
        raise nobody
    kind, _dash, number = ref.partition("-")
    try:
        key = database_integer(number)
    except ValueError:
        raise nobody from None
    try:
        if kind == MEMBER_REF:
            return member_character(expedition, key), None
        if kind == FIGURE_REF:
            return None, standing_figure(expedition, key)
    except (NotAMember, ExpeditionFigure.DoesNotExist):
        raise nobody from None
    raise nobody


def _seat_for(expedition: Expedition, ref: object) -> Seat:
    """The seat of the fighter a reference names, made if they have none.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table.
    """
    member, figure = _fighter(expedition, ref)
    if figure is not None:
        seat, _made = Seat.objects.get_or_create(
            figure=figure, defaults={"expedition": expedition}
        )
    else:
        seat, _made = Seat.objects.get_or_create(expedition=expedition, member=member)
    return seat


def members_at_the_table(expedition: Expedition) -> list[Any]:
    """The party's members who can be paired: each living row of the roster
    whose character has not been deleted, in the roster's order."""
    party = live_party(expedition)
    if party is None:
        return []
    return [
        membership.character
        for membership in party.memberships.select_related("character")
        if not membership.character.is_deleted
    ]


def figures_at_the_table(expedition: Expedition) -> list[ExpeditionFigure]:
    """Every figure standing in an encounter that has not been cleared."""
    return list(
        expedition.figures.filter(encounter__cleared_at__isnull=True).select_related(
            "character", "beast"
        )
    )


def clear_departed(expedition: Expedition, actor: Any) -> None:
    """Take from the table the seats of whoever has left it: a member no
    longer in the party, and a figure whose encounter was cleared.

    A member may leave on another page (the party's own, or by withdrawing
    their character), and the dashboard hears nothing. So every change to
    the table calls this first, with the expedition's row locked: the fight
    of each who has left is closed, with its line in their history and in
    the log, and their seat and pairings go. Drawing the page never calls
    it, and shows only those still here.
    """
    members = [character.pk for character in members_at_the_table(expedition)]
    standing = [figure.pk for figure in figures_at_the_table(expedition)]
    gone = expedition.seats.filter(
        Q(member__isnull=False) & ~Q(member__in=members)
        | Q(figure__isnull=False) & ~Q(figure__in=standing)
    ).select_related("member", "figure__character")
    close_fights(expedition, actor, list(gone), reason=words().combat_panel.closed_left)
    gone.delete()


def pair(expedition_id: int, actor: Any, attacker: object, target: object) -> Pairing:
    """Set one fighter against another.

    Any figure may be set against any other: a monster against a monster,
    a member against a member.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        attacker: The attacker's reference (:func:`seat_ref`).
        target: The target's.

    Raises:
        ExpeditionRefusal: A reference names nobody at this table, the two
            are one figure, or the pair is set already.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        attacking, attacked = (
            _seat_for(expedition, attacker),
            _seat_for(expedition, target),
        )
        refusals = words().refusals
        if attacking == attacked:
            raise ExpeditionRefusal(refusals.paired_with_themself)
        pairing, made = Pairing.objects.get_or_create(
            attacker=attacking, target=attacked, defaults={"expedition": expedition}
        )
        if not made:
            raise ExpeditionRefusal(
                refusals.paired_already.format(
                    attacker=seat_name(attacking), target=seat_name(attacked)
                )
            )
        return pairing


def unpair(expedition_id: int, actor: Any, pairing_id: int) -> None:
    """Take a pairing off the table.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        expedition.pairings.get(pk=pairing_id).delete()


def _range(given: object) -> int | None:
    """A pairing's range off the form: nothing for a blow hand to hand, or
    how many hexes a shot flies.

    Raises:
        ExpeditionRefusal: It is no whole number from 1 to the farthest a
            range may be set.
    """
    if given is None or given == "":
        return None
    try:
        hexes = database_integer(given)
    except ValueError:
        hexes = 0
    if not 1 <= hexes <= MAX_RANGE_HEXES:
        raise ExpeditionRefusal(
            words().refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES)
        )
    return hexes


def _modifier(given: object) -> int:
    """The Game Master's modifier off the form, held to the band the sheet's
    own attack panel holds a situational modifier to.

    Raises:
        ExpeditionRefusal: It is no whole number in that band.
    """
    refusal = ExpeditionRefusal(
        words().refusals.modifier_out_of_range.format(maximum=MAX_SITUATIONAL)
    )
    if given is None or given == "":
        return 0
    if isinstance(given, bool) or not isinstance(given, int | str):
        raise refusal
    written = str(given).strip()
    if _SIGNED_NUMBER.fullmatch(written) is None:
        raise refusal
    modifier = int(written)
    if not -MAX_SITUATIONAL <= modifier <= MAX_SITUATIONAL:
        raise refusal
    return modifier


def set_facts(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    *,
    arc: object,
    range_hexes: object,
    modifier: object,
) -> Pairing:
    """State where a pairing's attacker stands, and the Game Master's own
    modifier to the roll.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        pairing_id: The pairing.
        arc: One of :data:`expeditions.models.ARCS`.
        range_hexes: Nothing for a blow hand to hand, or how many hexes a
            shot or a throw flies.
        modifier: A whole number added to the attacker's roll.

    Raises:
        Pairing.DoesNotExist: The expedition has no such pairing.
        ExpeditionRefusal: A fact is not one a pairing may have.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        pairing = expedition.pairings.get(pk=pairing_id)
        if arc not in ARCS:
            raise ExpeditionRefusal(words().refusals.unknown_arc)
        pairing.arc = str(arc)
        pairing.range_hexes = _range(range_hexes)
        pairing.modifier = _modifier(modifier)
        pairing.save(update_fields=["arc", "range_hexes", "modifier"])
        return pairing


def _stance_words(stance: str, taken: bool) -> str:
    """What the log says a figure did, for a stance taken or let go."""
    said = words().combat_panel
    return {
        (DEFENDING, True): said.log_defending,
        (DEFENDING, False): said.log_not_defending,
        (DODGING, True): said.log_dodging,
        (DODGING, False): said.log_not_dodging,
        (PRONE, True): said.log_down,
        (PRONE, False): said.log_standing,
    }[(stance, taken)]


def set_stance(
    expedition_id: int, actor: Any, fighter: object, stance: object, taken: bool
) -> ExpeditionEvent:
    """Have a figure take a stance or let it go: Defend, Dodge, or down.

    Defend and Dodge are each a figure's action for its turn, so taking one
    lets go of the other; the engine clears both when the next turn begins.
    Down stays until the figure stands.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        fighter: The figure's reference (:func:`seat_ref`).
        stance: One of :data:`STANCES`.
        taken: True to take it, False to let it go.

    Returns:
        The log line.

    Raises:
        ExpeditionRefusal: The reference names nobody at this table, the
            stance is not one, or the figure is dead or unconscious and
            takes none.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        seat = _seat_for(expedition, fighter)
        refusals = words().refusals
        if stance not in STANCES:
            raise ExpeditionRefusal(refusals.unknown_stance)
        name = seat_name(seat)
        try:
            figure = seated(seat, ATTACKER_ID)
        except NotSeated:
            raise ExpeditionRefusal(refusals.not_seated.format(name=name)) from None
        if not figure.active:
            raise ExpeditionRefusal(refusals.stance_while_down.format(name=name))
        setattr(figure, str(stance), taken)
        if taken and stance == DEFENDING:
            figure.dodging = False
        if taken and stance == DODGING:
            figure.defending = False
        seat.table_state = kept_after(
            figure, seated(seat, ATTACKER_ID, with_table_state=False)
        )
        seat.save(update_fields=["table_state"])
        return record_event(
            expedition,
            KIND_STANCE,
            actor=actor,
            payload={"seat": seat_ref(seat), "table_state": seat.table_state},
            name=name,
            stance=_stance_words(str(stance), taken),
        )


def next_turn(expedition_id: int, actor: Any) -> ExpeditionEvent:
    """Begin the next turn of combat.

    The count goes up by one and every figure's turn begins the engine's
    way (``CombatantState.reset_for_turn``), which lets go of Defend and
    Dodge and leaves a figure that is down where it lies. Nothing is rolled.

    Returns:
        The log line, naming the turn begun.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        for seat in expedition.seats.exclude(table_state={}):
            # Only the flags are the turn's to change; a weapon out of the
            # hand stays out of it.
            figure = CombatantState(combatant_id=ATTACKER_ID, name="")
            for flag in TABLE_STATE_FLAGS:
                setattr(figure, flag, bool(seat.table_state.get(flag)))
            figure.reset_for_turn()
            kept = {
                name: value
                for name, value in seat.table_state.items()
                if name not in TABLE_STATE_FLAGS or getattr(figure, name)
            }
            if kept != seat.table_state:
                seat.table_state = kept
                seat.save(update_fields=["table_state"])
        expedition.turn += 1
        expedition.save(update_fields=["turn", "updated_at"])
        return record_event(
            expedition,
            KIND_TURN,
            actor=actor,
            payload={"turn": expedition.turn},
            turn=expedition.turn,
        )


def end_combat(expedition_id: int, actor: Any) -> ExpeditionEvent:
    """End the fight at the table.

    Every character this table's blows have hurt gets the fight's one line
    in their history, as a board fight writes one when it ends. The table is
    then cleared: every pairing, every stance, every weapon out of a hand,
    and the turn count goes back to nothing. The figures, the party and
    their wounds stay as they are.

    A history line cannot be taken back, so this is not undone, and no
    action before it that touched one of those characters is.

    Returns:
        The log line, naming the turn the fight ended in.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        closed = close_fights(expedition, actor, open_fights(expedition))
        turn = expedition.turn
        expedition.seats.all().delete()
        expedition.turn = 0
        expedition.save(update_fields=["turn", "updated_at"])
        return record_event(
            expedition,
            KIND_COMBAT_ENDED,
            actor=actor,
            payload={PAYLOAD_CLOSED: closed, "turn": turn},
            turn=turn,
        )


@dataclass(frozen=True)
class StanceControl:
    """One of a card's stance buttons.

    Attributes:
        stance: Which stance, by the engine's field name.
        takes: Whether a press takes it (True) or lets it go.
        label: What the button says.
    """

    stance: str
    takes: bool
    label: str


@dataclass(frozen=True)
class FighterCard:
    """One fighter as the combat panel's card shows them.

    Every figure is the seated figure's own: what the engine would fight
    with if a blow were struck now.

    Attributes:
        ref: How the page names them (:func:`seat_ref`).
        name: What the table calls them.
        figure: The fighter seated, or ``None`` for one who cannot be: a
            member or a person whose character is unfinished or gone.
        state: The words for how they are: dead, unconscious, or ``""``.
        chips: The stances they hold, in words.
        controls: The stance buttons they are offered; none for a fighter
            who is not seated, or is dead or unconscious.
    """

    ref: str
    name: str
    figure: CombatantState | None
    state: str = ""
    chips: tuple[str, ...] = ()
    controls: tuple[StanceControl, ...] = ()


def _card(seat: Seat) -> FighterCard:
    """A fighter's card, read from a seat that may not be saved."""
    name = seat_name(seat)
    ref = seat_ref(seat)
    try:
        figure = seated(seat, ATTACKER_ID)
    except NotSeated:
        return FighterCard(ref=ref, name=name, figure=None)
    said = words().combat_panel
    state = "" if figure.active else (said.unconscious if figure.alive else said.dead)
    chips = tuple(
        word
        for held, word in (
            (figure.defending, said.defending),
            (figure.dodging, said.dodging),
            (figure.prone and figure.active, said.down),
            (figure.off_balance, said.off_balance),
        )
        if held
    )
    controls = tuple(
        StanceControl(stance=stance, takes=not held, label=let_go if held else take)
        for stance, held, take, let_go in (
            (
                DEFENDING,
                figure.defending,
                said.defend_button,
                said.stop_defending_button,
            ),
            (DODGING, figure.dodging, said.dodge_button, said.stop_dodging_button),
            (PRONE, figure.prone, said.down_button, said.stand_button),
        )
    )
    return FighterCard(
        ref=ref,
        name=name,
        figure=figure,
        state=state,
        chips=chips,
        controls=controls if figure.active else (),
    )


@dataclass(frozen=True)
class OptionReading:
    """One option of the engine's menu for a pairing's attacker.

    Attributes:
        letter: The engine's letter for it.
        line: The engine's plain sentence, or for the paired attack the
            row's own line, which knows the Game Master's modifier.
        cost: What it costs in words, or ``""``.
        on_dashboard: Whether the dashboard resolves it; otherwise it is
            played at the table.
        can_act: Whether the row offers a button for it: one the dashboard
            resolves, other than the paired attack (which has Resolve), for
            an attacker whose dice the server rolls.
    """

    letter: str
    line: str
    cost: str
    on_dashboard: bool
    can_act: bool = False


@dataclass(frozen=True)
class Exchange:
    """One pairing as the panel reads it now.

    Attributes:
        pairing: The pairing.
        attacker: The attacker's name.
        target: The target's name.
        attacker_ref: How the page names the attacker.
        target_ref: And the target.
        line: What the attacker needs and what a hit does, in words; ``""``
            when there is no attack to price.
        target_number: The Target Number, or ``None`` with no attack.
        bonus: The whole bonus to the d20, or ``None``.
        face: The lowest face of the d20 that hits, or ``None``.
        why_not: Why there is no number, in words; ``""`` when there is one.
        arc_note: Said when the arc could not be laid out for figures of
            their size; ``""`` otherwise.
        options: The engine's menu for the attacker against this target.
        can_resolve: Whether the row offers Resolve: there is a blow to
            price, and the attacker is a monster or a person, whose dice
            the server rolls.
        table_note: Who rolls a priced attack that has no Resolve, in
            words: a party member's player, at the table; and a shot or a
            throw, at the table too for now. Else ``""``.
    """

    pairing: Pairing
    attacker: str
    target: str
    attacker_ref: str
    target_ref: str
    line: str = ""
    target_number: int | None = None
    bonus: int | None = None
    face: int | None = None
    why_not: str = ""
    arc_note: str = ""
    options: tuple[OptionReading, ...] = ()
    can_resolve: bool = False
    table_note: str = ""


def lowest_winning_face(target_number: int, bonus: int) -> int:
    """The lowest face of the d20 that hits, the two naturals counted as the
    rules count them (``tarmar_rules.hit_probability``): from 2, when only a
    natural 1 misses, to the die's highest, when only a natural hit lands."""
    faces = tarmar_rules.DIE_FACES
    winning = round(tarmar_rules.hit_probability(target_number, bonus) * faces)
    return faces - winning + 1


def _needs(target_number: int, bonus: int) -> tuple[int, str]:
    """The face needed and the sentence that says so."""
    said = words().combat_panel
    face = lowest_winning_face(target_number, bonus)
    sentence = said.needs_natural if face == tarmar_rules.DIE_FACES else said.needs
    return face, sentence.format(
        face=face, target_number=target_number, bonus=f"{bonus:+d}"
    )


def _damage(expression: str, stops: int) -> str:
    """What a hit rolls and what armour takes off it, in words."""
    said = words().combat_panel
    if not stops:
        return said.damage.format(dice=expression)
    return said.damage_less_armour.format(dice=expression, stops=stops)


def lay_pairing(
    pairing: Pairing, attacker: CombatantState, target: CombatantState
) -> Table:
    """Lay a pairing's two seated figures on its table, as its facts say,
    with the weapons lying at each one's feet."""
    return lay_out(
        attacker,
        target,
        arc=pairing.arc,
        distance=pairing.range_hexes or HAND_TO_HAND,
        at_attacker_s_feet=[
            weapon_held(kept) for kept in pairing.attacker.ground_weapons
        ],
        at_target_s_feet=[weapon_held(kept) for kept in pairing.target.ground_weapons],
    )


def menu_for(laid: Table, attacker: CombatantState) -> list[Any]:
    """The engine's menu for the attacker on a pairing's table, without the
    doubles it lists for a figure yielding its move."""
    return [
        option
        for option in player_menu(TARMAR_PROFILE, laid.state, attacker)
        if not option.letter.endswith(YIELD_SUFFIX)
    ]


def paired_attack(pairing: Pairing, menu: list[Any]) -> Any | None:
    """The menu's attack at the paired target: a shot where a range is
    stated, else a blow; ``None`` when the engine offers none."""
    wanted = SHOTS if pairing.range_hexes is not None else BLOWS
    return next(
        (
            option
            for option in menu
            if option.name in wanted and option.target_id == TARGET_ID
        ),
        None,
    )


def may_act(option: Any) -> bool:
    """Whether an option of the menu is one the dashboard resolves now,
    aimed at nobody or at the paired target.

    A shot or a throw is not, until the slice that keeps what a shot leaves
    behind (a bow to reload, a weapon thrown and lying where it fell).
    """
    return (
        option.name in ON_THE_DASHBOARD
        and option.name not in SHOTS
        and option.target_id in (None, TARGET_ID)
    )


def read_exchange(pairing: Pairing) -> Exchange:
    """Read one pairing from the records: the line, or why there is none,
    and the attacker's options.

    The engine's menu is never asked of a figure that cannot act: the dead
    and the unconscious are said to be so, and offered nothing.
    """
    said = words().combat_panel
    attacker_name = seat_name(pairing.attacker)
    target_name = seat_name(pairing.target)
    names = {"attacker": attacker_name, "target": target_name}

    def read(**found: Any) -> Exchange:
        return Exchange(
            pairing=pairing,
            attacker=attacker_name,
            target=target_name,
            attacker_ref=seat_ref(pairing.attacker),
            target_ref=seat_ref(pairing.target),
            **found,
        )

    def unread(why_not: str) -> Exchange:
        return read(why_not=why_not)

    not_seated = words().refusals.not_seated
    try:
        attacker = seated(pairing.attacker, ATTACKER_ID)
    except NotSeated:
        return unread(not_seated.format(name=attacker_name))
    try:
        target = seated(pairing.target, TARGET_ID)
    except NotSeated:
        return unread(not_seated.format(name=target_name))
    if not attacker.alive:
        return unread(said.is_dead.format(name=attacker_name))
    if not attacker.active:
        return unread(said.is_down.format(name=attacker_name))
    if not target.alive:
        return unread(said.is_dead.format(name=target_name))
    if not target.active:
        # The engine offers no blow at a figure out of the fight, so there is
        # none to price; what becomes of the fallen is the Game Master's.
        return unread(said.target_is_down.format(name=target_name))

    shot = pairing.range_hexes is not None
    laid = lay_pairing(pairing, attacker, target)
    menu = menu_for(laid, attacker)
    attack = paired_attack(pairing, menu)
    line = why_not = ""
    target_number = bonus = face = None
    forecast = getattr(attack, "forecast", None)
    if attack is None or forecast is None:
        why_not = (said.no_shot if shot else said.no_blow).format(**names)
    else:
        numbers = combat_math.attack_numbers(
            attacker, target, ranged=shot, extra_situational=pairing.modifier
        )
        injury, off_balance = policy.action_roll_penalties(attacker)
        target_number = numbers.target_number
        bonus = numbers.bonus - injury - off_balance
        face, needs = _needs(target_number, bonus)
        line = said.line.format(
            weapon=attacker.weapon.name,
            needs=needs,
            damage=_damage(forecast.damage_expression, forecast.armour_stops),
        )
    rolled_here = pairing.attacker.member_id is None
    table_note = ""
    if line and not rolled_here:
        table_note = said.member_note.format(name=attacker_name)
    elif line and shot:
        table_note = said.shot_note
    options = tuple(
        OptionReading(
            letter=option.letter,
            # The engine's sentence for the paired attack gives odds that do
            # not know the Game Master's modifier; the row's own line does.
            line=line if option is attack else option.plain,
            cost=option.cost,
            on_dashboard=option.name in ON_THE_DASHBOARD,
            can_act=rolled_here and option is not attack and may_act(option),
        )
        for option in menu
    )
    return read(
        line=line,
        target_number=target_number,
        bonus=bonus,
        face=face,
        why_not=why_not,
        arc_note="" if laid.arc_placed else said.arc_not_placed,
        options=options,
        can_resolve=rolled_here and bool(line) and not shot,
        table_note=table_note,
    )


@dataclass(frozen=True)
class CombatTable:
    """The combat panel as it stands.

    Attributes:
        turn: The turn the table is in.
        party: The party's cards, in the roster's order.
        others: Everyone else's, in the order they stood.
        exchanges: Each pairing between fighters still at the table.
    """

    turn: int
    party: tuple[FighterCard, ...]
    others: tuple[FighterCard, ...]
    exchanges: tuple[Exchange, ...]


def combat_table(expedition: Expedition) -> CombatTable:
    """The combat panel, read from the records.

    Reads only: nothing is locked and nothing is written, so a fighter with
    no seat yet is read through one that is never saved, and a pairing whose
    fighter has left the table is passed over until the next change clears
    it.
    """
    members = members_at_the_table(expedition)
    figures = figures_at_the_table(expedition)
    seats = {
        (seat.member_id, seat.figure_id): seat
        for seat in expedition.seats.select_related(
            "member", "figure__character", "figure__beast"
        )
    }

    def seat_of(member: Any = None, figure: ExpeditionFigure | None = None) -> Seat:
        key = (member.pk if member else None, figure.pk if figure else None)
        return seats.get(key) or Seat(
            expedition=expedition, member=member, figure=figure
        )

    present = {character.pk for character in members}
    standing = {figure.pk for figure in figures}
    here = {
        seat.pk
        for seat in seats.values()
        if seat.member_id in present or seat.figure_id in standing
    }
    pairings = expedition.pairings.select_related(
        "attacker__member",
        "attacker__figure__character",
        "attacker__figure__beast",
        "target__member",
        "target__figure__character",
        "target__figure__beast",
    )
    return CombatTable(
        turn=expedition.turn,
        party=tuple(_card(seat_of(member=character)) for character in members),
        others=tuple(_card(seat_of(figure=figure)) for figure in figures),
        exchanges=tuple(
            read_exchange(pairing)
            for pairing in pairings
            if pairing.attacker_id in here and pairing.target_id in here
        ),
    )
