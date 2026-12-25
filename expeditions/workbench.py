"""The combat workbench of the adventure dashboard (tarmar-studio #427).

Spencer's sketch of 2026-12-24: the Game Master picks an actor and a
target, sees both fighters with every number the engine gives for what the
actor may do and what the target may answer with, chooses one of each, and
then rolls and resolves that one action. This module holds what is chosen
before anything happens, and reads it.

**What is chosen writes nothing at the table.** Making a pairing marks two
fighters engaged, which moves other figures' numbers
(:func:`expeditions.combat.hand_to_hand_with`), so the choices are kept on a
row of their own, :class:`expeditions.models.Workbench`, one for each
expedition and Game Master, and never on a pairing or a seat. Choosing writes
no log line. The row survives a redraw, a reload and a second device.

**Nothing is worked out here.** Each reading is the combat panel's own:
both fighters seated fresh, laid by :func:`expeditions.combat.lay_pairing`,
the engine's menu and its forecast for the option chosen
(:func:`expeditions.combat.read_exchange`), read through a pairing that is
never saved, between seats that may never have been saved either.

**The order of the choices.** An actor; then a target, or nobody for an
option aimed at nobody; then one of the actor's options; then, for an option
aimed at the target, the target's response. Arc, range and modifier belong
to the pair. A new actor lets go of everything after it, a new target of the
option and the response. Each control that cannot be used yet says why
beside it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from tarmar_engine.actions import YIELD_SUFFIX
from tarmar_engine.combat_math import stops_counted

from battle.persistence import TARMAR_PROFILE
from battle.turn_menu import player_menu

from . import initiative
from .combat import (
    ON_THE_DASHBOARD,
    STANCE_SEAT,
    STANCE_TABLE_STATE,
    Exchange,
    FighterCard,
    card_of,
    clear_departed,
    hand_to_hand_with,
    needs_words,
    parse_modifier,
    parse_range,
    read_exchange,
    reverse_of,
    seats_at_the_table,
)
from .models import (
    ARC_FRONT,
    ARCS,
    EVENT_SEQUENCE,
    KIND_ACTION,
    KIND_STANCE,
    Expedition,
    Pairing,
    Seat,
    Workbench,
)
from .panels import ARRANGED_PANELS
from .resolve import PAYLOAD_SEATS, SEAT_REF
from .seating import DEFENDING, DODGING, seat_ref
from .services import ExpeditionRefusal, locked, refuse_unless_seen, turn_began
from .table import lay_alone
from .wording import words

#: The target chosen for an option aimed at nobody: Defend, picking up a
#: weapon.
NOBODY = "nobody"
#: The target's responses, by the engine's field names, and "none": the
#: target answers the blow with nothing.
RESPONSE_NONE = "none"
RESPONSES: tuple[str, ...] = (RESPONSE_NONE, DEFENDING, DODGING)
#: The engine's option for each response, which the target's own menu must
#: offer for the response to be one it may take.
RESPONSE_OPTIONS: dict[str, str] = {DEFENDING: "DEFEND", DODGING: "DODGE"}
#: The names the workbench's form sends, one a choice.
ACTOR = "actor"
TARGET = "target"
LETTER = "letter"
RESPONSE = "response"
ARC = "arc"
RANGE = "range"
MODIFIER = "modifier"
#: The fields of the draft, in the order a choice lets go of what follows it.
DRAFT_FIELDS: tuple[str, ...] = (
    "actor",
    "target",
    "letter",
    "response",
    "arc",
    "range_hexes",
    "modifier",
)


def draft_of(expedition: Expedition, game_master: Any) -> Workbench:
    """A Game Master's draft on an expedition: the row, or an empty one that
    is not saved until something is chosen."""
    return Workbench.objects.filter(
        expedition=expedition, game_master=game_master
    ).first() or Workbench(expedition=expedition, game_master=game_master)


def draft_mark(draft: Workbench) -> str:
    """The draft as a page shows it, which every choice sends back: a choice
    from a page drawn before another tab changed the draft is refused, so
    two tabs never write over each other's choices unseen."""
    written = json.dumps([getattr(draft, field) for field in DRAFT_FIELDS])
    return hashlib.sha256(written.encode()).hexdigest()


@dataclass(frozen=True)
class Choice:
    """One entry of Select actor or Select target.

    Attributes:
        ref: What a choice of it sends: a fighter as the page names them,
            or :data:`NOBODY`.
        words: What the entry says.
        why_not: Why it cannot be chosen, in words; ``""`` when it can.
        chosen: Whether it is the one chosen.
    """

    ref: str
    words: str
    why_not: str = ""
    chosen: bool = False


@dataclass(frozen=True)
class Box:
    """One fighter as the Actor box or the Target box shows them.

    Attributes:
        card: The fighter as the combat panel's card reads them: pools,
            weapon in hand, how they are, the stances they hold.
        strength: Their ST.
        adjusted_dexterity: Their adjDEX now.
        intelligence: Their IQ.
        stops: The armour stops that come off a blow now.
        initiative: Their initiative this turn in the panel's words, or
            that they have not rolled.
    """

    card: FighterCard
    strength: int
    adjusted_dexterity: int
    intelligence: int
    stops: int
    initiative: str


@dataclass(frozen=True)
class OptionChoice:
    """One of the actor's options, as a choice.

    Attributes:
        letter: The engine's letter, which a choice sends.
        line: The engine's sentence for it, or for the attack priced the
            panel's own line.
        cost: What it costs, in words, or ``""``.
        aimed: Whether it is aimed at the target; else at nobody.
        why_not: Why it cannot be chosen here (played at the table); ``""``
            when it can.
        chosen: Whether it is the one chosen.
    """

    letter: str
    line: str
    cost: str
    aimed: bool
    why_not: str = ""
    chosen: bool = False


@dataclass(frozen=True)
class ResponseChoice:
    """One of the target's responses, as a choice.

    Attributes:
        value: What a choice sends (:data:`RESPONSES`).
        label: What it is called.
        needs: What the chosen attack needs on the d20 with it, in the
            panel's words; ``""`` when it cannot be taken.
        why_not: Why the target cannot take it; ``""`` when it can.
        chosen: Whether it is the one chosen.
    """

    value: str
    label: str
    needs: str = ""
    why_not: str = ""
    chosen: bool = False


@dataclass(frozen=True)
class WorkbenchReading:
    """The workbench as it stands, for one Game Master.

    Attributes:
        mark: The draft as this reading shows it (:func:`draft_mark`).
        actors: Select actor's entries, in the turn's Actions order.
        next_actor: Who Next actor moves to, or ``""``.
        next_actor_why_not: Why Next actor cannot be pressed; ``""`` when
            it can.
        targets: Select target's entries: everyone else, then nobody.
        target_why_not: Why Select target cannot be used yet.
        actor_box: The actor, once chosen.
        target_box: The target, once a fighter is chosen.
        options: The actor's options, once actor and target are chosen.
        options_why_not: Why there are none to choose yet.
        exchange: The pair read with the option and response chosen, for
            the line, its breakdown and its notes; ``None`` without a
            fighter as target.
        responses: The target's responses, once an option aimed at them is
            chosen.
        responses_why_not: Why there are none to choose.
        order_note: Whether the target has acted this turn or acts after
            the actor, in words; ``""`` otherwise.
        arc: The arc chosen for the pair.
        range_hexes: The range chosen, or ``None`` hand to hand.
        modifier: The Game Master's modifier chosen.
        facts_shown: Whether arc, range and modifier apply: a fighter is
            the target.
    """

    mark: str
    actors: tuple[Choice, ...] = ()
    next_actor: str = ""
    next_actor_why_not: str = ""
    targets: tuple[Choice, ...] = ()
    target_why_not: str = ""
    actor_box: Box | None = None
    target_box: Box | None = None
    options: tuple[OptionChoice, ...] = ()
    options_why_not: str = ""
    exchange: Exchange | None = None
    responses: tuple[ResponseChoice, ...] = ()
    responses_why_not: str = ""
    order_note: str = ""
    arc: str = ARC_FRONT
    range_hexes: int | None = None
    modifier: int = 0
    facts_shown: bool = False

    @property
    def actor(self) -> str:
        """The actor chosen, or ``""``."""
        return next((choice.ref for choice in self.actors if choice.chosen), "")

    @property
    def target(self) -> str:
        """The target chosen (a fighter or :data:`NOBODY`), or ``""``."""
        return next((choice.ref for choice in self.targets if choice.chosen), "")

    @property
    def priced(self) -> bool:
        """Whether the option chosen is aimed at the target, so the line
        prices it."""
        return any(option.chosen and option.aimed for option in self.options)

    @property
    def letter(self) -> str:
        """The option chosen, or ``""``."""
        return next((option.letter for option in self.options if option.chosen), "")

    @property
    def response(self) -> str:
        """The response chosen, or ``""``."""
        return next(
            (response.value for response in self.responses if response.chosen), ""
        )


def _why_not_act(card: FighterCard) -> str:
    """Why a fighter can do nothing now, in words; ``""`` when they can."""
    said = words().combat_panel
    if card.figure is None:
        return words().refusals.not_seated.format(name=card.name)
    if card.is_dead:
        return said.is_dead.format(name=card.name)
    if not card.figure.active:
        return said.is_down.format(name=card.name)
    return ""


def _why_not_struck(card: FighterCard) -> str:
    """Why nothing can be aimed at a fighter now; ``""`` when it can."""
    said = words().combat_panel
    if card.figure is not None and not card.is_dead and not card.figure.active:
        return said.target_is_down.format(name=card.name)
    return _why_not_act(card)


def _initiative_words(reading: initiative.InitiativeReading, ref: str) -> str:
    """A fighter's initiative this turn, in the workbench's words."""
    total = reading.total_of(ref)
    said = words().workbench
    if total is None:
        return said.initiative_not_rolled
    return said.initiative.format(total=total)


def _box(card: FighterCard, reading: initiative.InitiativeReading) -> Box | None:
    """A fighter's box, or ``None`` for one who cannot be seated."""
    figure = card.figure
    if figure is None:
        return None
    return Box(
        card=card,
        strength=figure.strength,
        adjusted_dexterity=figure.adjusted_dexterity,
        intelligence=figure.intelligence,
        stops=stops_counted(figure),
        initiative=_initiative_words(reading, card.ref),
    )


def _draft_pairing(draft: Workbench, actor: Seat, target: Seat) -> Pairing:
    """The pair as the draft has it, as a pairing that is never saved."""
    return Pairing(
        expedition=draft.expedition,
        attacker=actor,
        target=target,
        arc=draft.arc,
        range_hexes=draft.range_hexes,
        modifier=draft.modifier,
    )


def _alone_options(actor: Seat, card: FighterCard) -> tuple[OptionChoice, ...]:
    """The actor's options aimed at nobody, read from the engine's menu for
    the actor on a table of its own, with whoever it is engaged with beside
    it, for an action with no target."""
    figure = card.figure
    assert figure is not None
    state = lay_alone(figure, hand_to_hand_with(actor))
    at_the_table = words().workbench.played_at_the_table
    return tuple(
        OptionChoice(
            letter=option.letter,
            line=option.plain,
            cost=option.cost,
            aimed=False,
            why_not="" if option.name in ON_THE_DASHBOARD else at_the_table,
        )
        for option in player_menu(TARMAR_PROFILE, state, figure)
        if option.target_id is None and not option.letter.endswith(YIELD_SUFFIX)
    )


def _has_acted(expedition: Expedition, ref: str) -> bool:
    """Whether a fighter has acted this turn, by the log since the turn
    began: an action they took that has not been undone, or Defend or Dodge
    taken by hand and not let go since (each is the figure's action for the
    turn)."""
    this_turn = expedition.events.filter(
        undone_at__isnull=True,
        **{f"{EVENT_SEQUENCE}__gt": turn_began(expedition)},
    )
    if any(
        (action.payload.get(PAYLOAD_SEATS) or [{}])[0].get(SEAT_REF) == ref
        for action in this_turn.filter(kind=KIND_ACTION)
    ):
        return True
    stances = [
        line.payload
        for line in this_turn.filter(kind=KIND_STANCE).order_by(EVENT_SEQUENCE)
        if line.payload.get(STANCE_SEAT) == ref
    ]
    held = (stances[-1].get(STANCE_TABLE_STATE) or {}) if stances else {}
    return bool(held.get(DEFENDING) or held.get(DODGING))


def reading(
    expedition: Expedition, game_master: Any, draft: Workbench | None = None
) -> WorkbenchReading:
    """The workbench for one Game Master, read from the records.

    Reads only: nothing is locked and nothing is written. A choice naming a
    fighter who has left the table or can no longer be chosen reads as not
    chosen, and so does whatever follows it.

    Args:
        expedition: The expedition.
        game_master: Whose draft.
        draft: The draft, when the caller holds it already.
    """
    draft = draft_of(expedition, game_master) if draft is None else draft
    said = words().workbench
    mark = draft_mark(draft)
    seats = seats_at_the_table(expedition)
    cards = {seat_ref(seat): card_of(expedition, seat) for seat in seats}
    by_ref = {seat_ref(seat): seat for seat in seats}
    order = initiative.reading(expedition, seats)
    acting = [seat_ref(seat) for seat in initiative.actions_order(seats, order)]
    actor = draft.actor if draft.actor in by_ref else ""
    if actor and _why_not_act(cards[actor]):
        actor = ""
    actors = tuple(
        Choice(
            ref=ref,
            words=said.actor_entry.format(
                name=cards[ref].name, initiative=_initiative_words(order, ref)
            ),
            why_not=_why_not_act(cards[ref]),
            chosen=ref == actor,
        )
        for ref in acting
    )
    after = acting[acting.index(actor) + 1 :] if actor else acting
    next_actor = next((ref for ref in after if not _why_not_act(cards[ref])), "")
    base = WorkbenchReading(
        mark=mark,
        actors=actors,
        next_actor=next_actor,
        next_actor_why_not="" if next_actor else said.next_actor_none,
        arc=draft.arc,
        range_hexes=draft.range_hexes,
        modifier=draft.modifier,
    )
    if not actor:
        return replace(base, target_why_not=said.choose_actor_first)
    target = draft.target
    if target != NOBODY and (
        target not in by_ref or target == actor or _why_not_struck(cards[target])
    ):
        target = ""
    targets = tuple(
        Choice(
            ref=seat_ref(seat),
            words=cards[seat_ref(seat)].name,
            why_not=_why_not_struck(cards[seat_ref(seat)]),
            chosen=seat_ref(seat) == target,
        )
        for seat in seats
        if seat_ref(seat) != actor
    ) + (Choice(ref=NOBODY, words=said.nobody, chosen=target == NOBODY),)
    actor_box = _box(cards[actor], order)
    base = replace(base, targets=targets, actor_box=actor_box)
    if not target:
        return replace(base, options_why_not=said.choose_target_first)
    if target == NOBODY:
        options = _alone_options(by_ref[actor], cards[actor])
        return replace(
            base,
            options=_chosen(options, draft.letter),
            responses_why_not=said.responses_nobody,
        )
    return _read_pair(expedition, draft, by_ref, cards, order, acting, base, target)


def _chosen(options: tuple[OptionChoice, ...], letter: str) -> tuple[OptionChoice, ...]:
    """The options with the one chosen marked, if it can be chosen."""
    return tuple(
        replace(option, chosen=option.letter == letter and not option.why_not)
        for option in options
    )


def _read_pair(
    expedition: Expedition,
    draft: Workbench,
    by_ref: Mapping[str, Seat],
    cards: Mapping[str, FighterCard],
    order: initiative.InitiativeReading,
    acting: Sequence[str],
    base: WorkbenchReading,
    target: str,
) -> WorkbenchReading:
    """The rest of the reading once a fighter is the target: the options,
    the responses and what each does to the attack chosen."""
    said = words().workbench
    actor = base.actor
    pairing = _draft_pairing(draft, by_ref[actor], by_ref[target])
    held = cards[target].figure
    assert held is not None
    holding = DEFENDING if held.defending else DODGING if held.dodging else ""
    response = draft.response or holding
    as_is = read_exchange(pairing, letter=draft.letter)
    at_the_table = said.played_at_the_table
    options = _chosen(
        tuple(
            OptionChoice(
                letter=option.letter,
                line=option.line,
                cost=option.cost,
                aimed=option.aimed,
                why_not="" if option.on_dashboard else at_the_table,
            )
            for option in as_is.options
        ),
        draft.letter,
    )
    base = replace(
        base,
        target_box=_box(cards[target], order),
        options=options,
        options_why_not="" if options else as_is.why_not,
        exchange=as_is,
        facts_shown=True,
    )
    chosen = next((option for option in options if option.chosen), None)
    if chosen is None:
        return replace(base, responses_why_not=said.choose_option_first)
    if not chosen.aimed:
        return replace(base, responses_why_not=said.responses_nobody)
    names = {
        RESPONSE_NONE: said.response_none,
        DEFENDING: said.response_defending,
        DODGING: said.response_dodging,
    }
    read_with = {
        value: read_exchange(pairing, letter=chosen.letter, response=value)
        for value in RESPONSES
    }
    offered = read_with[RESPONSE_NONE].target_offers
    responses = tuple(
        ResponseChoice(
            value=value,
            label=names[value],
            needs=(
                needs_words(read.target_number, read.bonus)
                if read.target_number is not None and read.bonus is not None
                else ""
            ),
            why_not=(
                ""
                if value == RESPONSE_NONE or RESPONSE_OPTIONS[value] in offered
                else said.response_not_offered.format(
                    name=cards[target].name, response=names[value]
                )
            ),
            chosen=value == response,
        )
        for value, read in read_with.items()
    )
    responses = tuple(
        replace(one, chosen=one.chosen and not one.why_not) for one in responses
    )
    picked = next((one.value for one in responses if one.chosen), "")
    return replace(
        base,
        responses=responses,
        exchange=read_with[picked] if picked else as_is,
        order_note=_order_note(expedition, cards, acting, actor, target),
    )


def _order_note(
    expedition: Expedition,
    cards: Mapping[str, FighterCard],
    acting: Sequence[str],
    actor: str,
    target: str,
) -> str:
    """What the response control says of the target's own action this turn
    (Defend and Dodge are it): that the target has acted, or acts after the
    actor. Either way the response stays the Game Master's to choose."""
    said = words().workbench
    name = cards[target].name
    if _has_acted(expedition, target):
        return said.target_has_acted.format(name=name)
    if acting.index(target) > acting.index(actor):
        return said.target_acts_later.format(name=name, actor=cards[actor].name)
    return ""


def _fighter(given: object, by_ref: Mapping[str, Seat]) -> str:
    """A fighter a choice names, as the page names them.

    Raises:
        ExpeditionRefusal: It names nobody at this table.
    """
    if not isinstance(given, str) or given not in by_ref:
        raise ExpeditionRefusal(words().refusals.unknown_fighter)
    return given


def _facts_of(draft: Workbench, actor: Seat, target: Seat) -> None:
    """Take the pair's facts from its pairing, if the table has one; else
    the range from the pairing the other way round, as
    :func:`expeditions.combat.pair` does; else none."""
    draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0
    if actor.pk is None or target.pk is None:
        return
    existing = Pairing.objects.filter(attacker=actor, target=target).first()
    if existing is not None:
        draft.arc = existing.arc
        draft.range_hexes = existing.range_hexes
        draft.modifier = existing.modifier
        return
    reverse = reverse_of(Pairing(attacker=actor, target=target))
    if reverse is not None:
        draft.range_hexes = reverse.range_hexes


def choose(
    expedition_id: int, actor: Any, seen: object, given: Mapping[str, object]
) -> WorkbenchReading:
    """Make one choice on the workbench.

    The form sends every control it holds, so a choice is the first field,
    in the order the choices are made, that differs from the draft: a new
    actor lets go of the target, the option, the response and the pair's
    facts; a new target of the option and the response, and takes the
    pair's facts from the table. Otherwise the option, the response and the
    facts are taken as sent. A field the form does not send is left as it
    is.

    Args:
        expedition_id: The expedition's primary key.
        actor: The Game Master choosing, whose draft it is.
        seen: The draft as the page showed it (:func:`draft_mark`).
        given: The form's fields.

    Returns:
        The workbench read again.

    Raises:
        ExpeditionRefusal: A choice names nobody at the table, or one who
            cannot be chosen now (and says why); an option or a response
            the workbench does not offer; a fact out of its bounds; or the
            page showed another draft.
    """
    refusals = words().refusals
    chosen = ""
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        draft = draft_of(expedition, actor)
        refuse_unless_seen(
            seen, draft_mark(draft), refusals.workbench_moved_on, ARRANGED_PANELS
        )
        seats = seats_at_the_table(expedition)
        by_ref = {seat_ref(seat): seat for seat in seats}
        cards = {ref: card_of(expedition, seat) for ref, seat in by_ref.items()}
        if ACTOR in given and given[ACTOR] != draft.actor:
            chosen = "" if given[ACTOR] == "" else _fighter(given[ACTOR], by_ref)
            if chosen and (why_not := _why_not_act(cards[chosen])):
                raise ExpeditionRefusal(why_not)
            draft.actor, draft.target, draft.letter, draft.response = chosen, "", "", ""
            draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0
        elif TARGET in given and given[TARGET] != draft.target:
            if not draft.actor:
                raise ExpeditionRefusal(words().workbench.choose_actor_first)
            target = given[TARGET]
            if target not in ("", NOBODY):
                target = _fighter(target, by_ref)
                if target == draft.actor:
                    raise ExpeditionRefusal(refusals.paired_with_themself)
                if why_not := _why_not_struck(cards[target]):
                    raise ExpeditionRefusal(why_not)
            draft.target, draft.letter, draft.response = str(target), "", ""
            if target in by_ref:
                _facts_of(draft, by_ref[draft.actor], by_ref[target])
            else:
                draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0
        else:
            chosen = _take_the_rest(draft, given)
        # One reading, both to hold the choice to what is offered and to
        # draw the answer.
        read = reading(expedition, actor, draft)
        _check_offered(read, draft, chosen)
        draft.save()
        return read


def _take_the_rest(draft: Workbench, given: Mapping[str, object]) -> str:
    """Take the pair's facts, the option and the response off a choice,
    each as sent; what the workbench offers is checked afterwards, against
    the one reading the answer draws (:func:`_check_offered`).

    Returns:
        Which of :data:`LETTER` and :data:`RESPONSE` was chosen anew, if
        either was; else ``""``.

    Raises:
        ExpeditionRefusal: A fact out of its bounds.
    """
    refusals = words().refusals
    if ARC in given:
        if given[ARC] not in ARCS:
            raise ExpeditionRefusal(refusals.unknown_arc)
        draft.arc = str(given[ARC])
    if RANGE in given:
        draft.range_hexes = parse_range(given[RANGE])
    if MODIFIER in given:
        draft.modifier = parse_modifier(given[MODIFIER])
    if LETTER in given and given[LETTER] != draft.letter:
        draft.letter = given[LETTER] if isinstance(given[LETTER], str) else "?"
        # The response sent with a new option was chosen for the old one.
        draft.response = ""
        return LETTER if draft.letter else ""
    if RESPONSE in given and given[RESPONSE] not in ("", draft.response):
        draft.response = given[RESPONSE] if given[RESPONSE] in RESPONSES else "?"
        return RESPONSE
    return ""


def _check_offered(read: WorkbenchReading, draft: Workbench, chosen: str) -> None:
    """Hold an option or a response just chosen to what the workbench, read
    with it, offers.

    Raises:
        ExpeditionRefusal: It is not offered, or is offered disabled; the
            refusal gives the reason the page shows beside it.
    """
    refusals = words().refusals
    if chosen == LETTER:
        option = next((one for one in read.options if one.letter == draft.letter), None)
        if option is None:
            raise ExpeditionRefusal(
                read.options_why_not or refusals.workbench_option_not_offered
            )
        if option.why_not:
            raise ExpeditionRefusal(option.why_not)
    elif chosen == RESPONSE:
        response = next(
            (one for one in read.responses if one.value == draft.response), None
        )
        if response is None:
            raise ExpeditionRefusal(
                read.responses_why_not or refusals.workbench_response_not_offered
            )
        if response.why_not:
            raise ExpeditionRefusal(response.why_not)


def next_actor(expedition_id: int, actor: Any, seen: object) -> WorkbenchReading:
    """Move the workbench to the next fighter in the turn's Actions order
    who can act, letting go of everything chosen after the actor.

    Raises:
        ExpeditionRefusal: Nobody after the actor can act, or the page
            showed another draft.
    """
    with locked(expedition_id, actor) as expedition:
        clear_departed(expedition, actor)
        draft = draft_of(expedition, actor)
        refuse_unless_seen(
            seen,
            draft_mark(draft),
            words().refusals.workbench_moved_on,
            ARRANGED_PANELS,
        )
        read = reading(expedition, actor, draft)
        if not read.next_actor:
            raise ExpeditionRefusal(read.next_actor_why_not)
        draft.actor, draft.target, draft.letter, draft.response = (
            read.next_actor,
            "",
            "",
            "",
        )
        draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0
        draft.save()
        return reading(expedition, actor, draft)


def said_of(read: WorkbenchReading) -> str:
    """What the page's live status says after a choice: the attack chosen as
    it now reads, so a screen reader hears the number move; else nothing."""
    if read.priced and read.exchange is not None:
        return read.exchange.line or read.exchange.why_not
    return ""
