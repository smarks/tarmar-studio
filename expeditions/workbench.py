"""The combat workbench of the adventure dashboard (tarmar-studio #427).

Spencer's sketch of 2026-12-24: the Game Master picks an actor and a
target, sees both fighters with every number the engine gives for what the
actor may do and what the target may answer with, chooses one of each, and
then rolls and resolves that one action. This module holds what is chosen
before anything happens, and reads it.

**What is chosen writes nothing at the table.** Making a pairing marks two
fighters engaged, which moves other figures' numbers
(:func:`expeditions.combat.in_melee_with`), so the choices are kept on a
row of their own, :class:`expeditions.models.Workbench`, one for each
expedition and Game Master, and never on a pairing or a seat. Choosing writes
no log line. The row survives a redraw, a reload and a second device.

**Nothing is worked out here.** Each reading is the combat panel's own:
both fighters seated fresh, laid by :func:`expeditions.combat.lay_pairing`,
the engine's menu and its forecast for the option chosen
(:func:`expeditions.combat.read_exchange`), read through a pairing that is
never saved, between seats that may never have been saved either.

**The order of the choices.** An actor; then a target, or Nobody for the
actor's own action facing no one; then one of the actor's options, those
aimed at nobody among them (a weapon changed or sheathed, a Defend: the
actor's own action, taken facing the target as the menu was read, issue
#524); then, for an option aimed at the target, the target's response. Arc,
range and modifier belong to the pair. A new actor lets go of everything
after it, a new target of the option and the response. The response shown is
the last thing done about it: the one chosen here, or, with none chosen
since the target's stance last changed, by their card, an action, an undo or
a turn, the stance they hold (issue #546). A pairing on the list of who is
set against whom chooses both of its fighters at once. Each control that
cannot be used yet says why beside it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import groupby
from typing import Any

from django.utils.text import capfirst
from tarmar_engine.combat_math import stops_counted
from tarmar_engine.engine import ATTACK_HIT, ATTACK_MISS

from battle.models import Battle
from battle.roll_outcomes import WINNING_OUTCOMES
from battle.wording import listed
from common.prose_list import listed_in_words
from common.rolling import Roller
from parties.models import PartyMembership

from . import damage_set, initiative
from .combat import (
    AT_A_TARGET,
    FUMBLE,
    MARK_JOINER,
    SETUP_FACTS,
    SETUP_LEFT,
    SETUP_MADE,
    SETUP_REVERSE_RANGE,
    SETUP_SEATS,
    SETUP_STANCE,
    STANCE_CHANGED,
    STANCE_SEAT,
    STANCE_TABLE_STATE,
    STANCE_TAKEN,
    Exchange,
    FighterCard,
    OptionReading,
    at_another_distance,
    attack_outcomes,
    card_of,
    clear_departed,
    dice_held,
    even_the_reverse,
    fighter_named,
    held_on_the_reverse,
    kept_with_response,
    lay_own,
    may_act,
    option_identity,
    option_words,
    own_menu,
    parse_modifier,
    parse_range,
    play_held,
    read_exchange,
    response_needs_words,
    reverse_of,
    reverse_refusal,
    seats_at_the_table,
    stale_words,
)
from .dice import DieOwed, HeldDice, HeldDie, Owed, SlotDice
from .log_entries import LogEntry, entry_of, played_entry
from .models import (
    ARC_FRONT,
    ARCS,
    EVENT_SEQUENCE,
    KIND_ACTION,
    KIND_STANCE,
    Expedition,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from .panels import ACTION_PANELS, ARRANGED_PANELS
from .resolve import (
    PAYLOAD_OPTION,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    PAYLOAD_SETUP,
    SEAT_REF,
    SetLoss,
    engine_lines,
    pairing_of,
    resolve_action,
    resolve_own_action,
)
from .seating import (
    ACTION_STANCES,
    DEFENDING,
    DODGING,
    Answer,
    keep_table_state,
    member_ref,
    seat_ref,
    stance_held,
)
from .services import (
    ExpeditionRefusal,
    MovedOn,
    live_fights,
    locked,
    refuse_unless_seen,
    turn_began,
)
from .wording import words

#: The target chosen for the actor's own action facing no one: Defend,
#: readying a weapon, picking one up.
NOBODY = "nobody"
#: The target's responses, by the engine's field names, and "none": the
#: target answers the blow with nothing.
RESPONSE_NONE = "none"
RESPONSES: tuple[str, ...] = (RESPONSE_NONE, DEFENDING, DODGING)
#: The engine's option for each response, which the target's own menu must
#: offer for the response to be one it may take, unless the target holds that
#: stance already.
RESPONSE_OPTIONS: dict[str, str] = {DEFENDING: "DEFEND", DODGING: "DODGE"}
#: The kinds of log line that can be a fighter's action for the turn
#: (:func:`_is_action_of` reads which).
ACTION_KINDS: tuple[str, ...] = (KIND_ACTION, KIND_STANCE)
#: The engine's word for an attack roll of a natural 20 not yet confirmed
#: (``tarmar_engine.resolution.resolve_attack``).
CRITICAL = "critical"
#: The names the workbench's form sends, one a choice.
ACTOR = "actor"
TARGET = "target"
LETTER = "letter"
RESPONSE = "response"
ARC = "arc"
RANGE = "range"
MODIFIER = "modifier"
#: What a pairing's Select sends: the pairing, whose two fighters it chooses
#: as actor and target.
PAIRING = "pairing"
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


def draft_of(
    expedition: Expedition,
    game_master: Any,
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> Workbench:
    """A Game Master's draft on an expedition: the row, or an empty one that
    is not saved until something is chosen.

    **Who is on it by default** (issues #545 and #579). While this Game
    Master has chosen nobody, the draft is open and is read with whoever moves
    first now as its actor (:func:`_first_to_move`), on turn 0 as on any
    other. So a roll accepted or undone, a total set by hand, a fall, a
    battle taking or freeing somebody, and a fighter leaving or joining all
    move it with no write of their own. Every reader and every change gets
    the draft here, so the page and its mark name the same fighter.

    It is open where nothing has been chosen in this fight (no row: End combat
    deletes them), where they began the turn and have chosen nothing since
    (:attr:`Workbench.first_mover_open`), and where the actor it names has
    left the table, with whatever was chosen for them. A choice made, dice
    held for it among them, closes it, and so does clearing the actor, which
    leaves it on nobody. An actor chosen who has fallen, or whom a battle
    holds, is still their choice, and reads as chosen again once they can act.

    A target added to the party since the draft was last chosen from had
    left it, and is back: the response chosen for them before is read as let
    go, as their seat is
    (:func:`expeditions.services.saved_seats_at_the_table`)."""
    draft = Workbench.objects.filter(
        expedition=expedition, game_master=game_master
    ).first()
    if draft is None:
        draft = Workbench(
            expedition=expedition, game_master=game_master, first_mover_open=True
        )
    elif draft.actor and not _is_at_the_table(expedition, draft.actor):
        _choose_actor(draft, "")
        draft.first_mover_open = True
    if draft.response:
        added_since = PartyMembership.objects.filter(
            party_id=expedition.party_id, added_at__gt=draft.updated_at
        ).values_list("character_id", flat=True)
        if draft.target in {member_ref(character_id) for character_id in added_since}:
            draft.response = ""
    if draft.first_mover_open:
        draft.actor = _first_to_move(
            expedition, live_fights(expedition) if fights is None else fights
        )
    return draft


def _is_at_the_table(expedition: Expedition, ref: str) -> bool:
    """Whether a fighter a draft names is still at the table."""
    try:
        fighter_named(expedition, ref)
    except ExpeditionRefusal:
        return False
    return True


def _first_to_move(
    expedition: Expedition, fights: Mapping[int, tuple[Battle, ...]]
) -> str:
    """The fighter an open draft is on, as the page names them: nobody while
    no fight is on (:func:`expeditions.initiative.fight_is_on`: before the
    first roll of one is accepted) or a roll for the turn's initiative is
    owed, then the first in the turn's order who can act and has not acted.
    Who that is is :func:`_next_in_order`'s to say, as for a Resolve and Next
    actor: asked with nobody chosen it counts from the top of the order, and
    passes over the fallen and whoever a live battle holds. ``""`` with nobody
    left."""
    if not initiative.fight_is_on(expedition):
        return ""
    seats = seats_at_the_table(expedition)
    order = initiative.reading(expedition, seats, fights)
    if order.is_owed:
        return ""
    cards = {seat_ref(seat): card_of(seat, fights) for seat in seats}
    acting = [seat_ref(seat) for seat in initiative.turn_order(seats, order)]
    return _next_in_order(acting, cards, "", _acted_this_turn(expedition, acting))


def _response_meant(draft: Workbench, target: Seat | None) -> str:
    """The response the workbench means for the draft's target: the one
    chosen, or, with none chosen since the target's stance last changed
    (:func:`expeditions.seating.keep_table_state`), the stance they hold;
    ``""`` for neither, and for a target who is not at the table, whatever
    the draft still keeps of one. The one reading of it, for what is shown,
    what a page sends back unchosen and what is committed."""
    return "" if target is None else draft.response or stance_held(target)


def draft_as_shown(
    expedition: Expedition, actor: Any, seen: object, redraw: tuple[str, ...]
) -> tuple[Workbench, dict[int, tuple[Battle, ...]]]:
    """The Game Master's draft, for a change made from a page: whoever has
    left the table is taken off it, and the page must have shown the draft
    as it is. Called first, with the expedition's row locked.

    Args:
        expedition: The expedition.
        actor: The Game Master whose draft it is.
        seen: The draft as the page showed it (:func:`page_mark`).
        redraw: The panels to draw again when it did not.

    Returns:
        The draft, and the live battles holding those at the table, read for
        it, for the caller to read the rest with.

    Raises:
        MovedOn: The page showed another draft.
    """
    clear_departed(expedition, actor)
    fights = live_fights(expedition)
    draft = draft_of(expedition, actor, fights)
    refuse_unless_seen(
        seen,
        page_mark(expedition, draft, seats_at_the_table(expedition)),
        words().refusals.workbench_moved_on,
        redraw,
    )
    return draft, fights


def page_mark(expedition: Expedition, draft: Workbench, seats: Iterable[Seat]) -> str:
    """The draft as a page shows it, with the action its actor has taken
    this turn (:func:`_turn_so_far`), which every choice sends back: a
    choice from a page drawn before another tab changed the draft is
    refused, so two tabs never write over each other's choices unseen; and
    so is a Resolve from a page drawn before the actor acted, which would
    write a second action unseen. The response is marked as shown
    (:func:`_response_meant`), so a page that showed a stance the target has
    let go of since neither commits nor chooses another in its place.

    A target who has left the table has none: a page is drawn before their
    seat and the response are let go, the change it sends is marked after
    (:func:`expeditions.combat.clear_departed`), and the two must agree.

    Args:
        expedition: The expedition.
        draft: The draft.
        seats: Those at the table
            (:func:`expeditions.combat.seats_at_the_table`).
    """
    so_far = _turn_so_far(expedition, draft.actor) if draft.actor else None
    target = next((seat for seat in seats if seat_ref(seat) == draft.target), None)
    shown = {field: getattr(draft, field) for field in DRAFT_FIELDS}
    shown[RESPONSE] = _response_meant(draft, target)
    acted = None if so_far is None else so_far.acted_at
    written = json.dumps([*shown.values(), acted])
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

    @property
    def said(self) -> str:
        """The entry in words, where dice held keep it chosen: with why it
        could not be chosen now, if it could not."""
        return f"{self.words} ({self.why_not})" if self.why_not else self.words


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
        identity: What it is, wherever the actor stands
            (:func:`expeditions.combat.option_identity`).
        name: What the page calls it (``combat.OptionReading.name``).
        details: What is said of it under its name, chosen or not, or ``""``.
        cost: What it costs, in words, or ``""``.
        aimed: Whether it is aimed at the target; else at nobody.
        why_not: Why it cannot be chosen here (played at the table); ``""``
            when it can. The page leaves out an option it cannot choose;
            the reason is what the services refuse a post of it with.
        chosen: Whether it is the one chosen.
        attack: Whether it is the attack the exchange prices
            (``Exchange.priced_letter``).
    """

    letter: str
    identity: str
    name: str
    details: str
    cost: str
    aimed: bool
    why_not: str = ""
    chosen: bool = False
    attack: bool = False


@dataclass(frozen=True)
class ResponseChoice:
    """One of the target's responses, as a choice.

    Attributes:
        value: What a choice sends (:data:`RESPONSES`).
        label: What it is called.
        needs: What the chosen attack needs on the d20 with it, in words;
            ``""`` when it cannot be taken.
        why_not: Why it is not one to choose: the target cannot take it, or
            it would change nothing about the attack chosen (issue #582);
            ``""`` when it is.
        chosen: Whether it is the one chosen.
    """

    value: str
    label: str
    needs: str = ""
    why_not: str = ""
    chosen: bool = False


@dataclass(frozen=True)
class Outcome:
    """What an action does: the engine's own lines (the d20 against what it
    needed, hit or miss, the damage dice, the armour) and what it takes from
    each figure. Shown under the dice before Resolve, and above the choices
    once resolved (:attr:`WorkbenchReading.last_blow`).

    Attributes:
        heading: What it is, in words: what the dice held would do, or the
            action last resolved and whose it was.
        entry: The engine's lines drawn as the log draws the action's line:
            one summary, the rest under it (:mod:`expeditions.log_entries`,
            #521).
        losses: For each figure the action hurts, what it takes, in words;
            or one line saying nobody is hurt.
        written: Whether the action has been resolved and its line written;
            else it is what the dice held would do, and nothing is written.
        setting: Once written, the control that sets the damage by hand
            (:mod:`expeditions.damage_set`); else ``None``.
    """

    heading: str
    entry: LogEntry
    losses: tuple[str, ...]
    written: bool
    setting: damage_set.Setting | None = None


@dataclass(frozen=True)
class PairingChoice:
    """One pairing on the list of who is set against whom, with its
    Select and its Part.

    Attributes:
        pairing_id: The pairing, which Select and Part send.
        title: The two, in words.
        held: Said while dice are held for the pairing; else ``""``.
        select_why_not: Why there is no Select, in words, shown in its place;
            ``""`` when there is: it chooses the attacker as actor and the
            target as target.
        part_why_not: Why there is no Part; ``""`` when there is.
    """

    pairing_id: int
    title: str
    held: str = ""
    select_why_not: str = ""
    part_why_not: str = ""


@dataclass(frozen=True)
class OrderRow:
    """One fighter at the table as the list for initiative shows them, with
    how their turn stands (issue #583). One still to act has nothing beside
    them.

    Attributes:
        ref: How the page names them.
        words: Their name with their initiative this turn, or that it is not
            rolled yet.
        total: What they rolled, all told, or what the Game Master set;
            ``None`` while it is not rolled.
        is_down: Whether they are dead or unconscious.
        is_acting: Whether they are the actor on this Game Master's
            workbench now, their action still to take.
        deed: What they did with their action this turn, in words; ``""``
            while they have not acted.
        cannot: That they cannot act now and why, in words; ``""`` when they
            can, or have acted and stand.
    """

    ref: str
    words: str
    total: int | None = None
    is_down: bool = False
    is_acting: bool = False
    deed: str = ""
    cannot: str = ""


@dataclass(frozen=True)
class TurnStanding:
    """Who has still to act this turn, the table's own and so the same for
    every Game Master (issue #583): what decides whether the turn is over.

    Attributes:
        to_act: Those who can act and have not, or still owe a roll for the
            turn's initiative, in the turn's order. They hold the turn open.
        owing: Those of them who have acted, by a stance taken by hand, and
            owe only the roll: they are never said not to have acted.
        idle: Those who have not acted and cannot: down, dead, not seated,
            or held by a live battle. They do not hold it open.
        somebody: Whether anybody is at the table at all.
    """

    to_act: tuple[FighterCard, ...]
    owing: tuple[FighterCard, ...]
    idle: tuple[FighterCard, ...]
    somebody: bool

    @property
    def is_over(self) -> bool:
        """Whether everybody who can act has acted, so that Next turn is
        what comes next."""
        return self.somebody and not self.to_act

    @property
    def left_out(self) -> tuple[FighterCard, ...]:
        """Whom End turn's question names: everybody who holds the turn open,
        and whoever only a live battle holds, since freeing them would let
        them act."""
        return (
            *self.to_act,
            *(card for card in self.idle if card.only_a_battle_holds),
        )

    @property
    def mark(self) -> str:
        """:attr:`left_out` as End turn sends it back, each with what the
        question says of them: an answer to another question ends nothing."""
        named = json.dumps(
            [[card.ref, card.name, card in self.owing] for card in self.left_out]
        )
        return hashlib.sha256(named.encode()).hexdigest()

    def _still_open(self, named: Sequence[FighterCard]) -> str:
        """What keeps the turn open, of the fighters given: who has acted and
        owes only a roll for initiative, then who has not acted, each in a
        sentence of its own and only where there is somebody to name."""
        said = words().workbench
        owing = [card.name for card in named if card in self.owing]
        idle = [card.name for card in named if card not in self.owing]
        return " ".join(
            (one if len(names) == 1 else several).format(names=listed(names))
            for names, one, several in (
                (owing, said.owes_initiative_one, said.owes_initiative),
                (idle, said.not_acted_one, said.not_acted),
            )
            if names
        )

    @property
    def refusal(self) -> str:
        """Why Next turn begins no turn, naming :attr:`to_act`."""
        return words().refusals.turn_not_over.format(
            still_open=self._still_open(self.to_act)
        )

    @property
    def question(self) -> str:
        """What End turn asks before it ends the turn, naming
        :attr:`left_out`."""
        said = words().workbench
        left_out = self.left_out
        only_rolls = all(card in self.owing for card in left_out)
        asked = said.end_turn_confirm_owing if only_rolls else said.end_turn_confirm
        return asked.format(still_open=self._still_open(left_out))

    @property
    def reasons(self) -> tuple[str, ...]:
        """Why each of those who could not act could not, in words, but for
        whoever only a live battle holds: that is said with the link that
        frees them (:attr:`held_by_battles`)."""
        return tuple(
            _why_not_act(card) for card in self.idle if not card.only_a_battle_holds
        )

    @property
    def held_by_battles(self) -> tuple[FighterCard, ...]:
        """Those who could not act only because a live battle holds them."""
        return tuple(card for card in self.idle if card.only_a_battle_holds)


@dataclass(frozen=True)
class WorkbenchReading:
    """The workbench as it stands, for one Game Master.

    Attributes:
        mark: The draft as this reading shows it (:func:`page_mark`).
        actors: Select actor's entries, in the turn's order
            (:func:`expeditions.initiative.turn_order`).
        actor_acted: Why the actor chosen can take no action now, in words:
            they have taken their action for the turn; ``""`` while they
            have not.
        next_actor: Who Next actor moves to (:func:`_next_in_order`), or
            ``""``.
        next_actor_why_not: Why Next actor cannot be pressed; ``""`` when
            it can.
        targets: Select target's entries: everyone else, then nobody. Like
            :attr:`options` and :attr:`responses`, each entry that cannot be
            chosen carries its reason, which the services refuse a post of
            it with; the page draws only what can be chosen (issues #518 and
            #582: :attr:`shown_actors`, :attr:`shown_targets`,
            :attr:`shown_options`, :attr:`shown_responses`).
        in_battle: The cards of those a live battle on the hex board is all
            that keeps from acting or being struck, whose battle is linked
            beside the two lists (issue #522).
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
        order_note: That the target has acted this turn, or that a response
            would spend the action they have still to take, in words; ``""``
            otherwise.
        arc: The arc chosen for the pair.
        range_hexes: The range chosen, or ``None`` in melee.
        modifier: The Game Master's modifier chosen.
        facts_shown: Whether arc, range and modifier apply: a fighter is
            the target.
        range_why_not: Why the range cannot be changed: the pairing the
            other way round holds dice thrown against the distance as it
            stands; ``""`` when it can.
        pairings: Who is set against whom at the table, each with its
            Select and its Part.
        held: While dice are held for the pair, the words that say so and
            how to change the choices, which are locked; else ``""``.
        dice_why_not: Why no die can be accepted now; ``""`` when
            the exchange owes one.
        resolve_why_not: Why Resolve cannot be pressed now; ``""`` when it
            can: every die is held, or the action rolls none.
        outcome: With every die held for the draft's pair, what they would
            do; else ``None``.
        last_blow: The action last resolved this turn, whoever's it was,
            while it stands (:func:`_last_blow`): shown above the choices,
            with the control that sets its damage, though it felled either
            fighter and though the workbench has moved on to the next actor
            (issue #520); else ``None``.
        unchosen_why_not: Why the actor or the target the draft names reads
            as not chosen, in words: they can no longer act, or be struck
            (felled since, dead, or held by a live battle), or, with no
            actor left to choose, that the turn is over; else ``""``. The
            draft keeps naming them, so one who stands again, or whose
            battle lets them go, reads as chosen again.
        turn: The combat turn the table is in.
        order: Everybody at the table, each with how their turn stands: the
            turn's movement order, then whoever has not rolled for it yet.
        standing: Who has still to act this turn.
    """

    mark: str
    actors: tuple[Choice, ...] = ()
    actor_acted: str = ""
    next_actor: str = ""
    next_actor_why_not: str = ""
    targets: tuple[Choice, ...] = ()
    in_battle: tuple[FighterCard, ...] = ()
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
    range_why_not: str = ""
    pairings: tuple[PairingChoice, ...] = ()
    held: str = ""
    dice_why_not: str = ""
    resolve_why_not: str = ""
    outcome: Outcome | None = None
    last_blow: Outcome | None = None
    unchosen_why_not: str = ""
    turn: int = 0
    order: tuple[OrderRow, ...] = ()
    standing: TurnStanding = TurnStanding(to_act=(), owing=(), idle=(), somebody=False)

    @property
    def awaits_a_choice(self) -> bool:
        """Whether an attack may still be set up here and something is yet to
        be chosen for it: its dice are to come, so the page keeps their place
        (:attr:`expeditions.due.BenchDrawn.waiting`). Not so once the turn
        is over or the actor has acted, nor while there is nobody to attack,
        nor for an action aimed at nobody, which rolls none."""
        if self.held or self.actor_acted or self.standing.is_over:
            return False
        if self.nobody_to_attack:
            return False
        if self.target == NOBODY or self.options_note and self.target:
            return False
        if not self.letter:
            return True
        return self.priced and not self.response

    @property
    def nobody_to_attack(self) -> bool:
        """Whether nobody at the table but the actor can be attacked; with
        no actor chosen, whether nobody could be whoever is. Who can act can
        be attacked, and the other way round."""
        able = {choice.ref for choice in self.actors if not choice.why_not}
        return not able - {self.actor} if self.actor else len(able) < 2

    @property
    def acted_note(self) -> str:
        """Said in place of every choice but the actor's: that the one
        chosen has acted this turn, and what comes next (issue #583);
        ``""`` while they have not, or while dice held keep the choices they
        were thrown for in view."""
        return "" if self.held else self.actor_acted

    @property
    def shown_actors(self) -> tuple[Choice, ...]:
        """Select actor's entries as the page lists them: those that can be
        chosen. Why another cannot act is beside their name in the turn's
        order, and beside the list for one a live battle holds
        (:attr:`in_battle`)."""
        return tuple(choice for choice in self.actors if not choice.why_not)

    @property
    def shown_targets(self) -> tuple[Choice, ...]:
        """Select target's entries as the page lists them: those that can be
        chosen. Whoever a live battle holds is named beside the list
        (:attr:`in_battle`)."""
        return tuple(choice for choice in self.targets if not choice.why_not)

    @property
    def shown_options(self) -> tuple[OptionChoice, ...]:
        """The actor's options as the page lists them: those that can be
        chosen."""
        return tuple(option for option in self.options if not option.why_not)

    @property
    def shown_responses(self) -> tuple[ResponseChoice, ...]:
        """The target's responses as the page lists them: those that can be
        chosen."""
        return tuple(one for one in self.responses if not one.why_not)

    @property
    def options_note(self) -> str:
        """Said in place of the options when the page lists none: why there
        are none yet, or, when every option is one the workbench cannot
        take, that nothing here can be chosen and what to do instead: with
        Nobody the target, choose a target; else play it at the table or
        choose another target. While dice are held no choice can be made, so
        only why the actor has none is said."""
        if self.shown_options:
            return ""
        if self.options_why_not or self.held:
            return self.options_why_not
        said = words().workbench
        if self.target == NOBODY:
            return said.options_none_alone
        return said.options_none

    @property
    def option_first(self) -> str:
        """Said in place of the responses until an option is chosen: to
        choose one, or why there is none to choose; ``""`` while dice are
        held, when none can be."""
        if self.held:
            return ""
        return self.options_note or words().workbench.choose_option_first

    @property
    def actor(self) -> str:
        """The actor chosen, or ``""``."""
        return next((choice.ref for choice in self.actors if choice.chosen), "")

    @property
    def target(self) -> str:
        """The target chosen (a fighter or :data:`NOBODY`), or ``""``."""
        return next((choice.ref for choice in self.targets if choice.chosen), "")

    @property
    def pair_mark(self) -> str:
        """The turn, the actor and the target as one mark: what is typed on
        the workbench and not sent is for these, and the page drops it when
        it draws others."""
        return MARK_JOINER.join((str(self.turn), self.actor, self.target))

    @property
    def priced(self) -> bool:
        """Whether the option chosen is aimed at the target, so the line
        prices it."""
        return any(option.chosen and option.aimed for option in self.options)

    @property
    def asked_mark(self) -> str:
        """The roll the dice ask for, as the page sends it back
        (``Exchange.asked_mark``); ``""`` for the actor's own action, alone or
        facing the target, which asks for none."""
        if self.exchange is None or not self.priced:
            return ""
        return self.exchange.asked_mark

    @property
    def letter(self) -> str:
        """The option chosen, by the engine's letter for it where the actor
        stands, or ``""``."""
        return next((option.letter for option in self.options if option.chosen), "")

    @property
    def option_identity(self) -> str:
        """The option chosen, by what it is
        (:func:`expeditions.combat.option_identity`), or ``""``."""
        return next((option.identity for option in self.options if option.chosen), "")

    @property
    def response(self) -> str:
        """The response chosen, or ``""``."""
        return next(
            (response.value for response in self.responses if response.chosen), ""
        )


def _why_not_act(card: FighterCard) -> str:
    """Why a fighter can do nothing now, in words; ``""`` when they can. One
    a live battle on the hex board holds can do nothing here, as the
    resolving refuses them (issue #522)."""
    said = words().combat_panel
    if card.figure is None:
        return words().refusals.not_seated.format(name=card.name)
    if card.is_dead:
        return said.is_dead.format(name=card.name)
    if not card.figure.active:
        return said.is_down.format(name=card.name)
    return card.battle_refusal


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


def _name_and_initiative(
    card: FighterCard, reading: initiative.InitiativeReading
) -> str:
    """A fighter's name with their initiative this turn."""
    return words().workbench.actor_entry.format(
        name=card.name, initiative=_initiative_words(reading, card.ref)
    )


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


def stored_pairing(attacker: Seat, target: Seat) -> Pairing | None:
    """The table's pairing of one fighter against another, if it has one: a
    seat never saved is in none. It is handed the two seats given."""
    if attacker.pk is None or target.pk is None:
        return None
    pairing = Pairing.objects.filter(attacker=attacker, target=target).first()
    if pairing is not None:
        pairing.attacker, pairing.target = attacker, target
    return pairing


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
    the actor on a table of its own (:func:`expeditions.combat.lay_own`),
    for an action with no target: the menu
    :func:`expeditions.resolve.resolve_own_action` takes it from."""
    figure = card.figure
    assert figure is not None
    at_the_table = words().workbench.played_at_the_table
    state = lay_own(actor, figure)
    named = [
        (option, *option_words(state, figure, option))
        for option in own_menu(state, figure)
    ]
    return tuple(
        OptionChoice(
            letter=option.letter,
            identity=option_identity(state, figure, option),
            name=name,
            details=details,
            cost=option.cost,
            aimed=False,
            why_not="" if may_act(option) else at_the_table,
        )
        for option, name, details in named
    )


def _takes_an_action(table_state: Mapping[str, Any]) -> bool:
    """Whether a table state holds a stance that is the figure's action for
    the turn (:data:`ACTION_STANCES`)."""
    return any(table_state.get(stance) for stance in ACTION_STANCES)


def _stance_line_takes_an_action(payload: Mapping[str, Any]) -> bool:
    """Whether a stance line took Defend or Dodge itself
    (:data:`ACTION_STANCES`), not merely recorded one held already (a line
    keeps the figure's whole table state after its change, so a Prone taken
    while a response's Defend is held records the Defend too).

    A line says which stance it changed and whether it was taken
    (:data:`expeditions.combat.STANCE_CHANGED`). One written before lines
    carried that is read by what it holds: Defend or Dodge. That is the
    limit of the older lines: in a turn under way across the deploy, an
    older Prone line that recorded a response's Defend still counts as the
    action. The next turn clears it.
    """
    if STANCE_CHANGED in payload:
        return (
            payload[STANCE_CHANGED] in ACTION_STANCES
            and payload.get(STANCE_TAKEN) is True
        )
    return _takes_an_action(payload.get(STANCE_TABLE_STATE) or {})


def _is_action_of(line: ExpeditionEvent, ref: str) -> bool:
    """Whether a log line, an action's or a stance's, was a fighter's action
    for the turn: an action they took, or one that took Defend or Dodge for
    them, by hand (a stance line, :func:`_stance_line_takes_an_action`) or
    as the combat workbench's response (which writes no stance line of its
    own: the action's line carries it, in what the workbench set up)."""
    if line.kind == KIND_STANCE:
        return line.payload.get(STANCE_SEAT) == ref and (
            _stance_line_takes_an_action(line.payload)
        )
    sides = line.payload.get(PAYLOAD_SEATS) or [{}]
    if sides[0].get(SEAT_REF) == ref:
        return True
    if len(sides) < 2 or sides[1].get(SEAT_REF) != ref:
        return False
    return _response_takes_an_action(line.payload.get(PAYLOAD_SETUP) or {})


def _response_takes_an_action(setup: Mapping[str, Any]) -> bool:
    """Whether what the workbench set up for a blow (``SETUP_STANCE``: the
    target's table state before and after) took Defend or Dodge for the
    target as their response, which is the target's action for the turn."""
    stance = setup.get(SETUP_STANCE)
    if stance is None:
        return False
    _, left = stance
    return _takes_an_action(left)


@dataclass(frozen=True)
class TurnSoFar:
    """A fighter's action this turn, as the log has it.

    Attributes:
        acted_at: The sequence of the line that was their action this turn,
            the newest; ``None`` when they have taken none.
    """

    acted_at: int | None

    @property
    def has_acted(self) -> bool:
        """Whether their next action is refused: they have taken one this
        turn."""
        return self.acted_at is not None


def _deeds(expedition: Expedition, refs: Sequence[str]) -> dict[str, ExpeditionEvent]:
    """For each of the fighters named who has taken their action this turn,
    the line that was it (:func:`_is_action_of`): the first, whatever
    response the Game Master has since chosen for them. A Defend or Dodge is
    corrected by the other taken by hand, which is then what they did. Read
    in one pass of the turn's lines that stand, so an action undone is no
    deed."""
    deeds: dict[str, ExpeditionEvent] = {}
    for line in _turn_lines(expedition):
        for ref in refs:
            if not _is_action_of(line, ref):
                continue
            corrects = line.kind == KIND_STANCE and bool(
                _stance_of(deeds.get(ref), ref)
            )
            if ref not in deeds or corrects:
                deeds[ref] = line
    return deeds


def _stance_of(line: ExpeditionEvent | None, ref: str) -> str:
    """The stance (:data:`ACTION_STANCES`) that was a fighter's whole action,
    from the line that was it: taken by hand, as a response, or as an action
    of their own; ``""`` for any other action, or none."""
    if line is None:
        return ""
    if line.kind == KIND_STANCE or line.payload[PAYLOAD_SEATS][0].get(SEAT_REF) != ref:
        return _stance_taken(line)
    option = line.payload.get(PAYLOAD_OPTION)
    return next(
        (stance for stance, name in RESPONSE_OPTIONS.items() if name == option), ""
    )


def _stance_taken(line: ExpeditionEvent) -> str:
    """The stance a stance line, or a workbench action's response, took as
    somebody's action (:data:`ACTION_STANCES`)."""
    if line.kind == KIND_STANCE:
        if STANCE_CHANGED in line.payload:
            return line.payload[STANCE_CHANGED]
        held = line.payload[STANCE_TABLE_STATE]
    else:
        _, held = line.payload[PAYLOAD_SETUP][SETUP_STANCE]
    return next(stance for stance in ACTION_STANCES if held.get(stance))


def _deed_words(
    line: ExpeditionEvent, ref: str, cards: Mapping[str, FighterCard]
) -> str:
    """What a fighter did with their action, in a few words, from the line
    that was it (:func:`_deeds`)."""
    said = words().workbench
    if stance := _stance_of(line, ref):
        return {DEFENDING: said.deed_defended, DODGING: said.deed_dodged}[stance]
    if damage_set.aimed(line):
        target = cards.get(line.payload[PAYLOAD_SEATS][1].get(SEAT_REF))
        if target is None:
            return said.deed_attacked_departed
        return said.deed_attacked.format(target=target.name)
    option = line.payload.get(PAYLOAD_OPTION) or ""
    return said.deed_own.format(option=option.lower())


def _cannot_act_reason(card: FighterCard) -> str:
    """Why a fighter can do nothing now, in the few words that stand beside
    their name (:func:`_why_not_act` says it in a sentence); ``""`` when they
    can."""
    said = words().workbench
    if card.figure is None:
        return said.not_playable
    if card.only_a_battle_holds:
        return said.held_by_a_battle
    return card.state


def _order_rows(
    acting: Sequence[str],
    order: initiative.InitiativeReading,
    cards: Mapping[str, FighterCard],
    deeds: Mapping[str, ExpeditionEvent],
    actor: str,
) -> tuple[OrderRow, ...]:
    """Everybody at the table, each with how their turn stands: the turn's
    movement order, then whoever has not rolled for it yet, each saying so.

    Args:
        acting: Everybody at the table, in the turn's order
            (:func:`expeditions.initiative.turn_order`).
        order: The turn's initiative.
        cards: Each one's card.
        deeds: The line that was each one's action (:func:`_deeds`).
        actor: The actor on this Game Master's workbench, or ``""``.
    """
    said = words()
    rolled = {entry.ref: entry for entry in order.entries}
    rows = []
    for ref in acting:
        card, entry, line = cards[ref], rolled.get(ref), deeds.get(ref)
        why = _cannot_act_reason(card)
        if line is not None and card.only_a_battle_holds:
            why = ""
        rows.append(
            OrderRow(
                ref=ref,
                words=_name_and_initiative(card, order)
                if entry is None
                else entry.words,
                total=None if entry is None else entry.total,
                is_down=bool(card.state),
                is_acting=ref == actor and line is None and not why,
                deed="" if line is None else _deed_words(line, ref, cards),
                cannot=said.combat_panel.initiative_cannot_act.format(reason=why)
                if why
                else "",
            )
        )
    return tuple(rows)


def _standing(
    acting: Sequence[str],
    cards: Mapping[str, FighterCard],
    acted: set[str],
    order: initiative.InitiativeReading,
) -> TurnStanding:
    """Who has still to act (:class:`TurnStanding`), from what is read of the
    table already.

    Args:
        acting: Everybody at the table, in the turn's order.
        cards: Each one's card.
        acted: Those who have taken their action this turn.
        order: The turn's initiative: whoever can act and still owes a roll
            for it holds the turn open, though a stance taken by hand has
            been their action.
    """
    can_act = {ref for ref in acting if not _why_not_act(cards[ref])}
    owing: set[str] = set()
    if order.is_owed:
        owing = {ref for ref in can_act & acted if order.total_of(ref) is None}
    to_act = (can_act - acted) | owing
    return TurnStanding(
        to_act=tuple(cards[ref] for ref in acting if ref in to_act),
        owing=tuple(cards[ref] for ref in acting if ref in owing),
        idle=tuple(
            cards[ref] for ref in acting if ref not in can_act and ref not in acted
        ),
        somebody=bool(acting),
    )


def turn_standing(expedition: Expedition) -> TurnStanding:
    """Who has still to act this turn, read from the records: what Next turn
    and End turn are held to (:func:`expeditions.combat.next_turn`)."""
    seats = seats_at_the_table(expedition)
    fights = live_fights(expedition)
    order = initiative.reading(expedition, seats, fights)
    acting = [seat_ref(seat) for seat in initiative.turn_order(seats, order)]
    cards = {seat_ref(seat): card_of(seat, fights) for seat in seats}
    return _standing(acting, cards, _acted_this_turn(expedition, acting), order)


def _turn_so_far(expedition: Expedition, ref: str) -> TurnSoFar:
    """A fighter's action this turn (:func:`_is_action_of`), read from the
    lines since the turn began that stand (not undone).

    A figure takes one action a turn: the rules' turn sequence has each
    execute its chosen action in the Actions phase (the engine's
    ``spec/combat/turn-sequence.md``, phase 5). A Defend or Dodge held at
    any point of the turn is that action: letting it go by hand later does
    not un-take it. Only Undo gives it back (:mod:`expeditions.undo`): an
    action resolved on the workbench, with the response it was answered with,
    and a Defend or Dodge taken by hand.
    """
    acted_at: int | None = None
    for line in _turn_lines(expedition):
        if _is_action_of(line, ref):
            acted_at = line.sequence
    return TurnSoFar(acted_at=acted_at)


def _turn_lines(expedition: Expedition) -> list[ExpeditionEvent]:
    """The lines since the turn began that stand and could be a fighter's
    action (:func:`_is_action_of`), oldest first."""
    return list(
        expedition.events.filter(
            undone_at__isnull=True,
            kind__in=ACTION_KINDS,
            **{f"{EVENT_SEQUENCE}__gt": turn_began(expedition)},
        ).order_by(EVENT_SEQUENCE)
    )


def _acted_this_turn(expedition: Expedition, refs: Sequence[str]) -> set[str]:
    """Which of the fighters named have taken their action this turn
    (:attr:`TurnSoFar.has_acted`), read in one pass of the turn's lines."""
    return set(_deeds(expedition, refs))


def _has_acted(expedition: Expedition, ref: str) -> bool:
    """Whether a fighter's next action is refused this turn
    (:attr:`TurnSoFar.has_acted`)."""
    return _turn_so_far(expedition, ref).has_acted


def reading(
    expedition: Expedition,
    game_master: Any,
    draft: Workbench | None = None,
    *,
    fights: Mapping[int, tuple[Battle, ...]] | None = None,
) -> WorkbenchReading:
    """The workbench for one Game Master, read from the records, with why
    no die can be taken now, if none can (:func:`_dice_why_not`).

    Args:
        expedition: The expedition.
        game_master: Whose draft.
        draft: The draft, when the caller holds it already.
        fights: The live battles holding those at the table, when the caller
            has read them already (:func:`expeditions.services.live_fights`).
    """
    fights = live_fights(expedition) if fights is None else fights
    draft = draft_of(expedition, game_master, fights) if draft is None else draft
    read = _read(expedition, draft, fights)
    return replace(
        read,
        dice_why_not=_dice_why_not(read),
        resolve_why_not=_resolve_why_not(read),
    )


def _dice_why_not(read: WorkbenchReading) -> str:
    """Why no roll is asked for now, in words, the first missing choice
    first; ``""`` when the attack chosen owes a die."""
    if why_not := _choices_why_not(read):
        return why_not
    exchange = read.exchange
    if exchange is None or not read.priced:
        # The actor's own action, alone or facing the target, which throws
        # no die here.
        return words().workbench.rolls_no_dice
    if exchange.complete:
        return words().workbench.every_die_in
    return _rolls_none(exchange)


def _resolve_why_not(read: WorkbenchReading) -> str:
    """Why Resolve cannot be pressed now, in words: a choice missing, as the
    dice say it, or a roll still to be accepted; ``""`` when every die is
    held, or the action rolls none."""
    if why_not := _choices_why_not(read):
        return why_not
    exchange = read.exchange
    if exchange is None or not read.priced or exchange.complete:
        # The actor's own action takes no die; every die held is played.
        return ""
    if why_not := _rolls_none(exchange):
        return why_not
    said = words().roll
    return words().workbench.resolve_waits.format(
        accept=said.accept_button, accept_rest=said.accept_rest_button
    )


def action_why_not(read: WorkbenchReading) -> str:
    """Why the action chosen cannot have all its dice thrown and be taken
    (:mod:`expeditions.action_due`), in words, the first missing choice
    first; ``""`` when it can. Dice held one at a time are let go first."""
    if why_not := read.held or _choices_why_not(read):
        return why_not
    return _rolls_none(read.exchange) if read.priced and read.exchange else ""


def _either(labels: Sequence[str]) -> str:
    """Choices named in a sentence, the last after "or"."""
    return listed_in_words(labels, and_word=words().day_encounters.faces_or_word)


def _rolls_none(exchange: Exchange) -> str:
    """Why the attack chosen takes no die from here, once everything is
    chosen; ``""`` when it owes one."""
    if exchange.owed is not None or exchange.complete:
        return ""
    return exchange.table_note or exchange.why_not or words().workbench.rolls_no_dice


def _choices_why_not(read: WorkbenchReading) -> str:
    """What keeps the dice and Resolve waiting before any die is thrown, in
    words, the first missing choice first; ``""`` when the actor, the
    target and an option are chosen, with a response for an option aimed at
    the target, and nothing stands in the way of the first die or, for the
    actor's own action, of taking it."""
    said = words().workbench
    exchange = read.exchange
    if read.held and exchange is not None and exchange.stated_note:
        # The choices are locked: what keeps the dice held from going on is
        # the table moved under them, whatever the choices read as now.
        return exchange.stated_note
    if not read.actor:
        # In the words the actor's options wait in, for the same thing.
        return read.options_why_not
    if read.actor_acted:
        return read.actor_acted
    if not read.target:
        # In the words the actor's options wait in, for the same thing.
        return read.options_why_not
    if not read.letter:
        return read.option_first
    if read.target == NOBODY:
        # The actor's own action: no pairing, no response, and none of the
        # pair's dice (expeditions.resolve.resolve_own_action).
        return ""
    assert exchange is not None, "a fighter chosen as the target is read"
    for box in (read.actor_box, read.target_box):
        # Dice held keep a pair chosen though a live battle has taken one of
        # them since: the resolving would refuse them.
        if box is not None and box.card.battle_refusal:
            return box.card.battle_refusal
    if exchange.stated_note:
        return exchange.stated_note
    if read.priced and not read.response and not read.held:
        # Dice held from before the workbench were thrown with no response
        # chosen: the target's stance as it stands is the one. The actor's
        # own action, taken facing the target, has nothing to respond to.
        assert read.target_box is not None, "an attack is priced at a fighter"
        return said.choose_response_first.format(
            target=read.target_box.card.name,
            responses=_either([one.label for one in read.shown_responses]),
        )
    if not read.held and (
        refused := reverse_refusal(exchange.pairing, reverse_of(exchange.pairing))
    ):
        # The first die would give the range to the pairing the other way
        # round, whose dice were thrown against the distance as it stands.
        return refused
    return ""


def _read(
    expedition: Expedition, draft: Workbench, fights: Mapping[int, tuple[Battle, ...]]
) -> WorkbenchReading:
    """The workbench for one Game Master, read from the records.

    Reads only: nothing is locked and nothing is written. A choice naming a
    fighter who has left the table or can no longer be chosen reads as not
    chosen, and so does whatever follows it; but while dice are held for the
    draft's pair (:func:`_held_pairing`), the actor and the target stay
    chosen though either has fallen since, or been taken by a live battle on
    the hex board, locked, until the dice are let go.

    The action last resolved is read whoever the draft names
    (:func:`_last_blow`), so a blow that felled its target, or left its
    actor unable to act, keeps its outcome and the control that sets its
    damage by hand once the workbench has moved on: that is the control's
    main reason. The control is the damage setting's own
    (:func:`expeditions.damage_set.setting`): there while the felled
    fighter is unconscious, and its reason in its place once either is dead.

    Args:
        expedition: The expedition.
        draft: The Game Master's draft.
        fights: The live battles holding those at the table
            (:func:`expeditions.services.live_fights`).
    """
    said = words().workbench
    seats = seats_at_the_table(expedition)
    mark = page_mark(expedition, draft, seats)
    cards = {seat_ref(seat): card_of(seat, fights) for seat in seats}
    by_ref = {seat_ref(seat): seat for seat in seats}
    order = initiative.reading(expedition, seats, fights)
    acting = [seat_ref(seat) for seat in initiative.turn_order(seats, order)]
    # Dice held for the draft's pair keep it chosen, though either fighter
    # has fallen since, so that the page shows what the services hold the
    # choices to, and the way to let the dice go.
    held_for = _held_pairing(draft, by_ref)
    held = "" if held_for is None else _held_words(draft, cards)
    actor = draft.actor if draft.actor in by_ref else ""
    unchosen = ""
    if actor and held_for is None and (cannot := _why_not_act(cards[actor])):
        actor, unchosen = "", said.actor_unchosen.format(reason=cannot)
    actors = tuple(
        Choice(
            ref=ref,
            words=_name_and_initiative(cards[ref], order),
            why_not=_why_not_act(cards[ref]),
            chosen=ref == actor,
        )
        for ref in acting
    )
    deeds = _deeds(expedition, acting)
    acted = set(deeds)
    standing = _standing(acting, cards, acted, order)
    next_actor = _next_in_order(acting, cards, draft.actor, acted)
    # Nobody is chosen, and whoever moves first will be (:func:`draft_of`).
    waits = draft.first_mover_open and order.is_owed
    if waits:
        unchosen = said.waits_for_initiative.format(next_actor=said.next_actor_button)
    if not actor and not next_actor and standing.somebody:
        # Nobody chosen and nobody left to choose: Next turn is what is left,
        # or the rolls for initiative still owed.
        waits = False
        unchosen = (
            said.turn_over.format(next_turn=words().combat_panel.next_turn_button)
            if standing.is_over
            else said.initiative_still_owed
        )
    so_far = _turn_so_far(expedition, actor) if actor else None
    base = WorkbenchReading(
        mark=mark,
        actors=actors,
        actor_acted=(
            _acted_words(cards[actor].name, next_actor, standing)
            if so_far is not None and so_far.has_acted
            else ""
        ),
        next_actor=next_actor,
        next_actor_why_not=held or ("" if next_actor else said.next_actor_none),
        arc=draft.arc,
        range_hexes=draft.range_hexes,
        modifier=draft.modifier,
        pairings=_pairings(
            expedition,
            draft,
            by_ref,
            cards,
            held,
            {ref: _acted_words(cards[ref].name, next_actor, standing) for ref in acted},
        ),
        held=held,
        last_blow=_last_blow(expedition, cards),
        in_battle=tuple(cards[ref] for ref in acting if cards[ref].only_a_battle_holds),
        unchosen_why_not=unchosen,
        turn=expedition.turn,
        order=_order_rows(acting, order, cards, deeds, actor),
        standing=standing,
    )
    if not actor:
        first = unchosen or said.choose_actor_first
        # Why who moves first is not known is said in full once, under Select
        # target; what else waits for it says so in a few words.
        after = said.waits_too if waits else first
        return replace(
            base, target_why_not=first, options_why_not=after, responses_why_not=after
        )
    target = draft.target
    cannot = ""
    if held_for is None and target != NOBODY:
        if target in by_ref and target != actor:
            cannot = _why_not_struck(cards[target])
        if cannot or target not in by_ref or target == actor:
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
    # What can be done with nobody to attack: the engine always offers a
    # fighter who can act an option of their own (to dodge, to defend when
    # engaged, to stand up when down).
    instead = (
        said.nobody_to_attack.format(end_turn=said.end_turn_button)
        if base.nobody_to_attack
        else ""
    )
    if cannot:
        unchosen = (
            said.target_unchosen_last.format(reason=cannot, instead=instead)
            if instead
            else said.target_unchosen.format(reason=cannot)
        )
    actor_box = _box(cards[actor], order)
    base = replace(
        base, targets=targets, actor_box=actor_box, unchosen_why_not=unchosen
    )
    if not target:
        first = unchosen or instead or said.choose_target_first
        return replace(base, options_why_not=first, responses_why_not=first)
    if target == NOBODY:
        options = _alone_options(by_ref[actor], cards[actor])
        base = replace(base, options=_chosen(options, draft.letter))
        return replace(
            base,
            responses_why_not=(
                said.responses_nobody if base.letter else base.option_first
            ),
        )
    return _read_pair(expedition, draft, by_ref, cards, order, base, target, held_for)


def _pairings(
    expedition: Expedition,
    draft: Workbench,
    by_ref: Mapping[str, Seat],
    cards: Mapping[str, FighterCard],
    held: str,
    acted: Mapping[str, str],
) -> tuple[PairingChoice, ...]:
    """Who is set against whom, between fighters still at the table, each
    with why there is no Select or Part now, if there is none: Select as
    :func:`choose` refuses a pairing, or once its attacker has acted this
    turn and could do nothing with it; Part while the pairing holds dice
    (:func:`expeditions.combat.unpair`).

    Args:
        acted: Those who have acted this turn, each with the words that say
            so (:func:`_acted_words`).
        held: The words that say dice are held for the draft's pair, which
            lock every choice (:func:`_held_words`); else ``""``.
    """
    said = words().workbench
    refs = {seat.pk: ref for ref, seat in by_ref.items() if seat.pk is not None}
    entries = []
    for pairing in expedition.pairings.all():
        attacker, target = refs.get(pairing.attacker_id), refs.get(pairing.target_id)
        if attacker is None or target is None:
            continue
        entries.append(
            PairingChoice(
                pairing_id=pairing.pk,
                title=words().combat_panel.pair_title.format(
                    attacker=cards[attacker].name, target=cards[target].name
                ),
                held=said.pairing_held if pairing.stated else "",
                select_why_not=(
                    held
                    or _why_not_select(draft, cards, attacker, target)
                    or acted.get(attacker, "")
                ),
                part_why_not=(
                    words().refusals.parted_while_held if pairing.stated else ""
                ),
            )
        )
    return tuple(entries)


def _why_not_select(
    draft: Workbench, cards: Mapping[str, FighterCard], attacker: str, target: str
) -> str:
    """Why a pairing's two cannot be chosen as actor and target now, in
    words; ``""`` when they can. Choosing the two already chosen changes
    nothing: the draft names them, and either can be chosen, so the reading
    shows them chosen (:func:`_read`)."""
    if why_not := _why_not_act(cards[attacker]) or _why_not_struck(cards[target]):
        return why_not
    if (draft.actor, draft.target) == (attacker, target):
        return words().workbench.pairing_chosen
    return ""


def _acted_words(name: str, next_actor: str, standing: TurnStanding) -> str:
    """Why an actor who has taken their action this turn can take no other:
    pointing to Next actor; or to Next turn once the turn is over; or, with
    neither, to the rolls for initiative still owed
    (:attr:`WorkbenchReading.actor_acted`)."""
    said = words().workbench
    if next_actor:
        return said.actor_has_acted.format(name=name, next_actor=said.next_actor_button)
    if not standing.is_over:
        return said.actor_has_acted_owed.format(
            name=name, owed=said.initiative_still_owed
        )
    return said.actor_has_acted_last.format(
        name=name, next_turn=words().combat_panel.next_turn_button
    )


def _chosen(options: tuple[OptionChoice, ...], letter: str) -> tuple[OptionChoice, ...]:
    """The options with the one chosen marked, if it can be chosen."""
    return tuple(
        replace(option, chosen=option.letter == letter and not option.why_not)
        for option in options
    )


def _is_attack(option: OptionReading, exchange: Exchange) -> bool:
    """Whether an option is the attack the pair's line prices."""
    return bool(exchange.line) and option.letter == exchange.priced_letter


def _read_pair(
    expedition: Expedition,
    draft: Workbench,
    by_ref: Mapping[str, Seat],
    cards: Mapping[str, FighterCard],
    order: initiative.InitiativeReading,
    base: WorkbenchReading,
    target: str,
    stored: Pairing | None,
) -> WorkbenchReading:
    """The rest of the reading once a fighter is the target: the options,
    the responses and what each does to the attack chosen.

    Args:
        stored: The pair's pairing while dice are held for it
            (:func:`_held_pairing`), else ``None``.
    """
    said = words().workbench
    actor = base.actor
    if stored is not None:
        # Dice are held for the pair: it reads as it stands at the table,
        # with the facts, the option and the response they were thrown for.
        pairing = stored
        as_is = read_exchange(pairing)
        letter = stored.held_letter or as_is.priced_letter
        base = replace(
            base,
            arc=stored.arc,
            range_hexes=stored.range_hexes,
            modifier=stored.modifier,
            outcome=(
                _outcome_held(stored, letter)
                if as_is.complete and not as_is.stated_note
                else None
            ),
        )
    else:
        pairing = _draft_pairing(draft, by_ref[actor], by_ref[target])
        letter = draft.letter
        as_is = read_exchange(pairing, letter=letter)
        reverse = reverse_of(pairing)
        base = replace(
            base,
            # A range that differs from the one the dice there were thrown
            # against may still be put back to it; one that matches may not
            # move (expeditions.combat.reverse_refusal).
            range_why_not=(
                ""
                if at_another_distance(reverse, pairing)
                else held_on_the_reverse(reverse)
            ),
        )
    holding = stance_held(by_ref[target])
    response = (
        (stored.held_response or holding)
        if stored is not None
        else _response_meant(draft, by_ref[target])
    )
    options = _chosen(
        tuple(
            OptionChoice(
                letter=option.letter,
                identity=option.identity,
                name=option.name,
                details=option.details,
                attack=_is_attack(option, as_is),
                cost=option.cost,
                aimed=option.aimed,
                # An option aimed at nobody is the actor's own action, taken
                # facing the target as the menu was read (issue #524): a
                # weapon changed or sheathed, a Defend.
                why_not="" if option.on_dashboard else said.played_at_the_table,
            )
            for option in as_is.options
        ),
        letter,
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
        return replace(base, responses_why_not=base.option_first)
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
    # The stance the target holds already is theirs to keep, though the menu
    # of a fighter holding it does not offer to take it again (issue #539).
    unanswered = read_with[RESPONSE_NONE]

    def response_why_not(value: str, read: Exchange) -> str:
        """Why a response is not one to choose: the target's menu does not
        offer it, or the engine reads the same blow with it as without."""
        if value in (RESPONSE_NONE, holding):
            return ""
        if RESPONSE_OPTIONS[value] not in unanswered.target_offers:
            sentence = said.response_not_offered
        elif read.blow == unanswered.blow:
            sentence = said.response_changes_nothing
        else:
            return ""
        return sentence.format(name=cards[target].name, response=names[value])

    responses = tuple(
        ResponseChoice(
            value=value,
            label=names[value],
            needs=(
                response_needs_words(read.target_number, read.bonus)
                if read.target_number is not None and read.bonus is not None
                else ""
            ),
            why_not=response_why_not(value, read),
            chosen=value == response,
        )
        for value, read in read_with.items()
    )
    responses = tuple(
        replace(one, chosen=one.chosen and not one.why_not) for one in responses
    )
    picked = next((one.value for one in responses if one.chosen), "")
    # Held dice read the table as it stands, the response taken as the
    # target's stance when the first was held.
    exchange = read_with[picked] if picked and stored is None else as_is
    answered = {option.letter: option.details for option in exchange.options}
    return replace(
        base,
        # Every attack is listed with what it needs against the response
        # chosen (issue #522).
        options=tuple(
            replace(option, details=answered.get(option.letter, option.details))
            for option in options
        ),
        responses=responses,
        exchange=exchange,
        order_note=_order_note(expedition, cards[target].name, target, responses),
    )


def _losses(losses: Sequence[tuple[str, int, int]], sentence: str) -> tuple[str, ...]:
    """What an action takes from each figure it hurts, in words, by the
    sentence given; or that nobody is hurt."""
    hurt = tuple(
        sentence.format(name=name, fatigue=fatigue, body=body)
        for name, fatigue, body in losses
        if fatigue or body
    )
    return hurt or (words().workbench.outcome_unhurt,)


def _outcome_held(pairing: Pairing, letter: str) -> Outcome:
    """What every die held for a pair would do, played on scratch figures:
    nothing is written.

    Called only while the pair's reading has every die in and the dice as
    fitting the table (``Exchange.complete``, no ``stated_note``). So the
    table is the one the dice were held against (its mark unchanged), the
    menu is the one they were held for, which offered the letter, and the
    dice run to the attack's end: :func:`play_held` raises neither
    ``DieOwed`` nor its refusal here.
    """
    dice = HeldDice(dice_held(pairing))
    played = play_held(pairing, letter, dice)
    return Outcome(
        heading=words().workbench.outcome_before_heading,
        entry=played_entry(
            played.told,
            engine_lines(played.told, dice),
            stated=any(dice.stated_rolls),
        ),
        losses=_losses(played.losses, words().workbench.outcome_would_take),
        written=False,
    )


def _next_in_order(
    acting: Sequence[str],
    cards: Mapping[str, FighterCard],
    after: str,
    acted: set[str],
) -> str:
    """Who Next actor goes to, and a Resolve (issue #520): the first fighter
    after the one named, in the turn's order, who can act and has not acted
    this turn; when none is left after them, the first such before them, so
    that one stood up again behind the workbench is reached; ``""`` when
    there is nobody else. Counted from the one the draft names though they
    are down, so a Resolve that leaves its actor unable to act still goes to
    the fighter after them; from the top of the order when the one named is
    not in it."""
    start = acting.index(after) + 1 if after in acting else 0
    round_from_them = (*acting[start:], *acting[:start])
    return next(
        (
            ref
            for ref in round_from_them
            if ref != after and ref not in acted and not _why_not_act(cards[ref])
        ),
        "",
    )


def _last_blow(
    expedition: Expedition, cards: Mapping[str, FighterCard]
) -> Outcome | None:
    """The action last resolved this turn, read from its line, while it
    stands; else ``None``. Only the newest action line of the turn counts:
    once it is undone nothing is shown, not the one before it, until the
    next is resolved. With its damage set by hand, the entry and losses
    are the setting's, and the control to set it is beside them. An action of
    the actor's own hurts nobody and has no damage to set, so it shows its
    entry alone. A line naming a fighter no longer at the table is not
    shown."""
    line = (
        expedition.events.filter(
            kind=KIND_ACTION, **{f"{EVENT_SEQUENCE}__gt": turn_began(expedition)}
        )
        .order_by(f"-{EVENT_SEQUENCE}")
        .first()
    )
    if line is None or line.undone_at is not None:
        return None
    refs = [side.get(SEAT_REF) for side in line.payload.get(PAYLOAD_SEATS) or []]
    if not refs or any(ref not in cards for ref in refs):
        return None
    said = words().workbench
    if not damage_set.aimed(line):
        # The actor's own action, alone or facing a target (issue #524).
        return Outcome(
            heading=said.last_own_heading.format(actor=cards[refs[0]].name),
            entry=entry_of(line),
            losses=(),
            written=True,
        )
    return Outcome(
        heading=said.last_blow_heading.format(
            actor=cards[refs[0]].name, target=cards[refs[1]].name
        ),
        entry=entry_of(damage_set.standing_on(expedition, line)),
        losses=_losses(
            [
                (cards[ref].name, fatigue, body)
                for ref, fatigue, body in damage_set.blow_losses(expedition, line)
            ],
            said.outcome_took,
        ),
        written=True,
        setting=damage_set.setting(
            expedition, line, {ref: card.name for ref, card in cards.items()}
        ),
    )


def _order_note(
    expedition: Expedition,
    name: str,
    target: str,
    responses: Sequence[ResponseChoice],
) -> str:
    """What the response control says, before one is chosen, of the target's
    own action this turn (Defend and Dodge are it): that the target has acted
    already, or that a response offered would spend the action they have
    still to take (issue #583). ``""`` when none on offer would. Either way
    the response stays the Game Master's to choose."""
    said = words().workbench
    if _has_acted(expedition, target):
        return said.target_has_acted.format(name=name)
    spends = [
        one.label
        for one in responses
        if one.value in ACTION_STANCES and not one.why_not
    ]
    if not spends:
        return ""
    return said.response_spends_action.format(name=name, responses=_either(spends))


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
    the range from the pairing the other way round, since the two share a
    distance (:func:`expeditions.combat.reverse_of`); else none."""
    draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0
    existing = stored_pairing(actor, target)
    if existing is None and (actor.pk is None or target.pk is None):
        return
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

    A pairing's Select sends the pairing alone (:data:`PAIRING`): its
    attacker becomes the actor and its target the target, the option and the
    response are let go, and the pair's facts are taken from the table.
    Otherwise the form sends every control it holds, so a choice is the
    first field, in the order the choices are made, that differs from the
    draft: a new actor lets go of the target, the option, the response and
    the pair's facts; a new target of the option and the response, and takes
    the pair's facts from the table. Otherwise the option, the response and
    the facts are taken as sent, but for a response sent as the page showed
    it, which nobody chose (issue #546). A field the form does not send is
    left as it is.

    Args:
        expedition_id: The expedition's primary key.
        actor: The Game Master choosing, whose draft it is.
        seen: The draft as the page showed it (:func:`page_mark`).
        given: The form's fields.

    Returns:
        The workbench read again.

    Raises:
        ExpeditionRefusal: A choice names nobody at the table, or one who
            cannot be chosen now (and says why); a pairing whose two are
            chosen already; an option or a response the workbench does not
            offer; a fact out of its bounds; a range moved while the pairing
            the other way round holds dice; or the page showed another
            draft, or a pairing no longer at the table.
    """
    refusals = words().refusals
    chosen = ""
    with locked(expedition_id, actor) as expedition:
        draft, fights = draft_as_shown(expedition, actor, seen, ARRANGED_PANELS)
        seats = seats_at_the_table(expedition)
        by_ref = {seat_ref(seat): seat for seat in seats}
        cards = {ref: card_of(seat, fights) for ref, seat in by_ref.items()}
        if _held_pairing(draft, by_ref) is not None:
            # The choices the dice were thrown for stay as they are until
            # the dice are let go, as the page draws them
            # (:attr:`WorkbenchReading.held`).
            raise ExpeditionRefusal(_held_words(draft, cards))
        range_before = draft.range_hexes
        if PAIRING in given:
            attacker, target = _pair_named(expedition, given[PAIRING], by_ref)
            if why_not := _why_not_select(draft, cards, attacker, target):
                raise ExpeditionRefusal(why_not)
            draft.actor, draft.target, draft.letter, draft.response = (
                attacker,
                target,
                "",
                "",
            )
            _facts_of(draft, by_ref[attacker], by_ref[target])
        elif ACTOR in given and given[ACTOR] != draft.actor:
            chosen = "" if given[ACTOR] == "" else _fighter(given[ACTOR], by_ref)
            if chosen and (why_not := _why_not_act(cards[chosen])):
                raise ExpeditionRefusal(why_not)
            _choose_actor(draft, chosen)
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
            chosen = _take_the_rest(draft, given, by_ref.get(draft.target))
            if draft.range_hexes != range_before and draft.target in by_ref:
                # The page keeps the range off while this would be refused
                # (WorkbenchReading.range_why_not).
                pairing = _draft_pairing(
                    draft, by_ref[draft.actor], by_ref[draft.target]
                )
                if why_not := reverse_refusal(pairing, reverse_of(pairing)):
                    raise ExpeditionRefusal(why_not)
        # Whatever was chosen, and whoever it was chosen for, is now this
        # Game Master's own.
        draft.first_mover_open = False
        # One reading, both to hold the choice to what is offered and to
        # draw the answer.
        read = reading(expedition, actor, draft, fights=fights)
        _check_offered(read, draft, chosen)
        draft.save()
        return read


def _pair_named(
    expedition: Expedition, given: object, by_ref: Mapping[str, Seat]
) -> tuple[str, str]:
    """The attacker and the target of the pairing a Select names, as the
    page names them.

    Raises:
        MovedOn: The expedition has no such pairing, or either of its two
            has left the table: the page showed a list that has changed.
    """
    refs = {seat.pk: ref for ref, seat in by_ref.items() if seat.pk is not None}
    pairing = (
        expedition.pairings.filter(pk=given).first()
        if isinstance(given, int | str) and str(given).isdigit()
        else None
    )
    if (
        pairing is None
        or pairing.attacker_id not in refs
        or pairing.target_id not in refs
    ):
        raise MovedOn(words().refusals.workbench_moved_on, ARRANGED_PANELS)
    return refs[pairing.attacker_id], refs[pairing.target_id]


def _take_the_rest(
    draft: Workbench, given: Mapping[str, object], target: Seat | None
) -> str:
    """Take the pair's facts, the option and the response off a choice,
    each as sent; what the workbench offers is checked afterwards, against
    the one reading the answer draws (:func:`_check_offered`).

    The form sends the response it shows with every change. One that is the
    response meant already (:func:`_response_meant`) is no choice: shown
    only because the target holds that stance, it is not taken into the
    draft, where it would outlast the stance (issue #546).

    Args:
        draft: The draft, changed in place.
        given: The form's fields.
        target: The seat of the fighter who is the target, if one is.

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
    if RESPONSE in given and given[RESPONSE] not in (
        "",
        _response_meant(draft, target),
    ):
        draft.response = given[RESPONSE] if given[RESPONSE] in RESPONSES else "?"
        return RESPONSE
    return ""


def _check_offered(read: WorkbenchReading, draft: Workbench, chosen: str) -> None:
    """Hold an option or a response just chosen to what the workbench, read
    with it, offers. Whether an option is offered does not depend on which
    is chosen (:func:`expeditions.combat.resolved_here`), so reading with
    the choice made cannot offer it for having made it.

    Raises:
        ExpeditionRefusal: It is not offered, or cannot be chosen for the
            actor and target chosen; the refusal gives the reason (the page
            lists no such entry: :attr:`WorkbenchReading.shown_options`).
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


def _choose_actor(draft: Workbench, ref: str) -> None:
    """Choose the fighter named as the draft's actor, or nobody for ``""``,
    letting go of everything chosen after the actor: target, option,
    response and the pair's facts, and no longer leaving the first mover
    open. Not saved: the caller saves."""
    draft.first_mover_open = False
    draft.actor, draft.target, draft.letter, draft.response = ref, "", "", ""
    draft.arc, draft.range_hexes, draft.modifier = ARC_FRONT, None, 0


def next_actor(expedition_id: int, actor: Any, seen: object) -> WorkbenchReading:
    """Move the workbench to the next fighter in the turn's order
    (:func:`expeditions.initiative.turn_order`) who can act and has not
    acted this turn, round to the top of the order (:func:`_next_in_order`),
    letting go of everything chosen after the actor.

    Raises:
        MovedOn: The page showed another draft; or there is nobody to go on
            to (:attr:`WorkbenchReading.next_actor_why_not`): dice are held
            for the pair, or everyone else has acted or cannot act. The page
            draws the button only while there is, so one that sent it no
            longer shows the record, and is drawn again.
    """
    with locked(expedition_id, actor) as expedition:
        draft, fights = draft_as_shown(expedition, actor, seen, ARRANGED_PANELS)
        read = reading(expedition, actor, draft, fights=fights)
        if read.next_actor_why_not:
            raise MovedOn(read.next_actor_why_not, ARRANGED_PANELS)
        _choose_actor(draft, read.next_actor)
        draft.save()
        return reading(expedition, actor, draft, fights=fights)


def _held_pairing(draft: Workbench, by_ref: Mapping[str, Seat]) -> Pairing | None:
    """The pairing of the draft's actor against its target while dice are
    held for it, else ``None``: the one test of whether the choices are
    locked, for the page and the services alike. The two are taken as the
    draft names them, though either has fallen since the dice were held:
    the dice stay held until they are let go."""
    if draft.actor not in by_ref or draft.target not in by_ref:
        return None
    pairing = stored_pairing(by_ref[draft.actor], by_ref[draft.target])
    return pairing if pairing is not None and pairing.stated else None


def _held_words(draft: Workbench, cards: Mapping[str, FighterCard]) -> str:
    """The words that say dice are held for the draft's pair
    (:func:`_held_pairing`), and how to change the choices."""
    return words().workbench.dice_held.format(
        actor=cards[draft.actor].name, target=cards[draft.target].name
    )


@dataclass(frozen=True)
class Band:
    """A run of totals of the die owed that all come to the same thing.

    Attributes:
        lowest: The least of them.
        highest: The most.
        words: What any of them does, in words.
        wins: Whether that is what the roll was for: a hit, or a critical
            hit confirmed.
        grave: Whether a fighter dies of it, which the page sets apart from
            every other verdict, over and above its words.
    """

    lowest: int
    highest: int
    words: str
    wins: bool = False
    grave: bool = False


#: What the engine calls the rolls of a blow that come off.
_WON = frozenset().union(*(WINNING_OUTCOMES[purpose] for purpose in AT_A_TARGET))


def sum_bands(owed: Owed) -> tuple[Band, ...]:
    """What each number a die can show comes to, for a roll that neither
    passes nor fails: the number with what is added to it."""
    comes_to = words().roll.comes_to
    return tuple(
        Band(
            total,
            total,
            comes_to.format(total=total + owed.modifier, purpose=owed.purpose),
        )
        for total in range(owed.minimum, owed.maximum + 1)
    )


def verdict_bands(read: WorkbenchReading) -> tuple[Band, ...]:
    """What each number the die now owed can show comes to, for the attack
    as the workbench reads it, response and all, lowest first.

    A roll the engine judges is said by the engine, total by total
    (:func:`expeditions.combat.attack_outcomes`), an attack's in the
    configured words and any other's in the engine's own. One that only adds
    up (damage) is said as what it comes to with what the roll adds.

    Args:
        read: The workbench's reading (:func:`reading`).

    Returns:
        The bands, which between them cover every total; none when no die
        can be taken now.
    """
    exchange = read.exchange
    if read.dice_why_not or exchange is None or exchange.owed is None:
        return ()
    owed = exchange.owed
    said = words().roll
    outcomes = attack_outcomes(
        exchange.pairing,
        read.letter,
        owed,
        # With dice held, the response is the target's stance already.
        response=None if read.held else read.response,
    )
    if not outcomes:
        return sum_bands(owed)
    verdicts = {
        ATTACK_MISS: said.miss,
        ATTACK_HIT: said.hit,
        CRITICAL: said.critical,
        FUMBLE: said.fumble,
    }
    bands = []
    for outcome, run in groupby(outcomes, key=outcomes.__getitem__):
        totals = list(run)
        bands.append(
            Band(
                totals[0],
                totals[-1],
                verdicts.get(outcome) or capfirst(outcome),
                wins=outcome in _WON,
            )
        )
    return tuple(bands)


def hold_die(
    expedition_id: int,
    actor: Any,
    seen: object,
    die: HeldDie,
    held: object,
    asked: object,
) -> WorkbenchReading:
    """Hold one die accepted for the attack chosen on the workbench
    (:func:`expeditions.due.accept`): one the site rolled, or a total thrown
    at the table.

    The first die commits what was chosen (:func:`_commit`). The dice are
    played on scratch figures as far as they go, and held; nothing of the
    action is written, not even when they are every die it rolls:
    :func:`resolve_chosen` writes it.

    Args:
        expedition_id: The expedition's primary key.
        actor: The Game Master, whose draft it is.
        seen: The draft as the page showed it (:func:`page_mark`).
        die: The die.
        held: How many dice the page showed as held.
        asked: The roll the page asked for
            (:func:`expeditions.combat.asked_mark`).

    Returns:
        The workbench read again.

    Raises:
        ExpeditionRefusal: The die is one the dice asked for cannot show; the
            page showed another draft, other dice held or another roll asked
            for; or no die can be taken now, in the words the page shows
            (:func:`_dice_why_not`).
    """
    refusals = words().refusals
    with locked(expedition_id, actor) as expedition:
        draft, fights = draft_as_shown(expedition, actor, seen, ARRANGED_PANELS)
        read = reading(expedition, actor, draft, fights=fights)
        if read.dice_why_not:
            raise ExpeditionRefusal(read.dice_why_not)
        assert read.exchange is not None
        refuse_unless_seen(
            held,
            len(read.exchange.stated),
            refusals.stated_out_of_step,
            ARRANGED_PANELS,
        )
        refuse_unless_seen(
            asked, read.asked_mark, refusals.stated_out_of_step, ARRANGED_PANELS
        )
        if read.held:
            pairing = read.exchange.pairing
            letter = pairing.held_letter or read.exchange.priced_letter
            setup: dict[str, Any] | None = None
        else:
            by_ref = {seat_ref(seat): seat for seat in seats_at_the_table(expedition)}
            pairing, setup = _commit(
                expedition,
                draft,
                by_ref[draft.actor],
                by_ref[draft.target],
                response=read.response,
            )
            letter = draft.letter
        row = read_exchange(pairing, letter=letter)
        if row.stated_note:
            raise ExpeditionRefusal(row.stated_note)
        # What the commit made is in what the dice are thrown against; the
        # roll they answer must be the one the page asked for still.
        refuse_unless_seen(
            asked, row.asked_mark, refusals.stated_out_of_step, ARRANGED_PANELS
        )
        dice = HeldDice([*dice_held(pairing), die])
        try:
            play_held(pairing, letter, dice)
        except DieOwed:
            # The dice ran out with a die still owed: they are held as far
            # as they go, and the next is asked for. That is the usual end
            # of a die short of the last, not a failure.
            pass
        if dice.left_over:
            # The attack ends before the dice held run out, which it did not
            # when they were held: the figures have changed under them.
            raise ExpeditionRefusal(stale_words())
        pairing.stated = [one.total for one in dice.held]
        pairing.held_faces = [
            None if one.faces is None else list(one.faces) for one in dice.held
        ]
        pairing.held_rolled_again = [one.rolled_again for one in dice.held]
        pairing.held_letter = letter
        if setup is not None:
            pairing.stated_against = row.table_mark
            pairing.held_response = read.response
            pairing.held_setup = setup
        pairing.save()
        # Read again as the page will be: dice that are stale the moment
        # they are held are not held.
        after = read_exchange(pairing)
        if after.stated_note:
            raise ExpeditionRefusal(after.stated_note)
        return reading(expedition, actor, draft)


def resolve_chosen(
    expedition_id: int,
    actor: Any,
    seen: object,
    held: object,
    asked: object,
    *,
    accepted: HeldDie | None = None,
    roller: Roller | None = None,
) -> ExpeditionEvent:
    """Resolve the action chosen on the workbench and write its line.

    With every die held, the dice are played die by die as they were held,
    rolled here or typed in. With ``accepted``, the die now owed, the site
    rolls whatever follows it in the same press: a monster's blow by one
    press (:func:`expeditions.due.accept_all`). With neither, the action
    must be one that rolls no dice. The choices are committed
    (:func:`_commit`) if no die held has done so already. Whichever it was,
    the line carries what the workbench set up to hold the first die, so
    that its undo hands it back, and the dice are let go.

    Once the line is written the workbench moves on to the next fighter in
    the turn's order who can act and has not acted, as Next actor does,
    nothing chosen for them yet (issue #520; :func:`_move_on`); the action stays shown above
    the choices (:attr:`WorkbenchReading.last_blow`).

    Args:
        expedition_id: The expedition's primary key.
        actor: The Game Master, whose draft it is.
        seen: The draft as the page showed it (:func:`page_mark`).
        held: How many dice the page showed as held.
        asked: The roll the page asked for, ``""`` when every die is in.
        accepted: The die now owed, when it is accepted with all that follow.
        roller: What throws the dice; the site's own when not given.

    Returns:
        The line, the engine's own lines under it.

    Raises:
        ExpeditionRefusal: The page showed another draft, other dice held
            or another roll asked for; Resolve cannot be pressed now, or no
            die can be taken, in the words the page shows
            (:func:`_resolve_why_not`, :func:`_dice_why_not`); or the
            dice held no longer fit the figures, or any refusal of
            :func:`expeditions.resolve.resolve_action`.
    """
    refusals = words().refusals
    with locked(expedition_id, actor) as expedition:
        draft, fights = draft_as_shown(expedition, actor, seen, ACTION_PANELS)
        read = reading(expedition, actor, draft, fights=fights)
        why_not = read.resolve_why_not if accepted is None else read.dice_why_not
        if why_not:
            raise ExpeditionRefusal(why_not)
        given = [] if accepted is None else [accepted]
        if read.target == NOBODY:
            event = _resolve_own(expedition, actor, draft, held, asked)
            _move_on(expedition, actor, draft)
            return event
        assert read.exchange is not None
        refuse_unless_seen(
            held, len(read.exchange.stated), refusals.stated_out_of_step, ACTION_PANELS
        )
        refuse_unless_seen(
            asked, read.asked_mark, refusals.stated_out_of_step, ACTION_PANELS
        )
        if read.held:
            stored = read.exchange.pairing
            letter = stored.held_letter or read.exchange.priced_letter
            setup = dict(stored.held_setup)
            # Every die held is every die it rolls: none is thrown now
            # unless one was accepted for the site to roll the rest.
            rest = None if accepted is None else roller or Roller()
            dice = HeldDice([*dice_held(stored), *given], rest)
        else:
            stored, setup = _commit_as_read(expedition, draft, read)
            letter = draft.letter
            if read.priced:
                row = read_exchange(stored, letter=letter)
                # What the commit made is in what the dice are thrown against.
                refuse_unless_seen(
                    asked, row.asked_mark, refusals.stated_out_of_step, ACTION_PANELS
                )
            dice = HeldDice(given, roller or Roller())
        pairing = pairing_of(expedition, stored.pk)
        event = resolve_action(expedition, actor, pairing, letter, dice, setup=setup)
        if dice.left_over:
            # The action ended before the dice held ran out, which it did
            # not when they were held: the figures have changed under them.
            # Raised, so that what the action wrote is rolled back.
            raise ExpeditionRefusal(stale_words())
        if pairing.stated:
            pairing.stated = []
            pairing.save(update_fields=["stated"])
        _move_on(expedition, actor, draft)
        return event


def take_action(
    expedition: Expedition,
    game_master: Any,
    draft: Workbench,
    read: WorkbenchReading,
    dice: SlotDice,
    *,
    set_loss: SetLoss | None = None,
) -> ExpeditionEvent:
    """Take the action chosen with every die of it thrown, and move on:
    the choices committed, the line written and the next fighter chosen.
    Called in the expedition's lock, with nothing in the way of it
    (:func:`action_why_not`).

    Args:
        expedition: The expedition, its row locked.
        game_master: Whose draft it is.
        draft: The draft.
        read: The workbench, read from that draft in the same lock.
        dice: The action's dice.
        set_loss: What the Game Master set the target to lose, if anything.

    Raises:
        ExpeditionRefusal: Any refusal of :func:`expeditions.resolve
            .resolve_action` or :func:`expeditions.resolve
            .resolve_own_action`, which refuses in words an action of the
            actor's own that asks for a die not in ``dice``.
        DieOwed: An action of the pair's asks for a die not in ``dice``.
    """
    if read.target == NOBODY:
        event = _resolve_own(expedition, game_master, draft, 0, "", dice)
    else:
        stored, setup = _commit_as_read(expedition, draft, read)
        event = resolve_action(
            expedition,
            game_master,
            pairing_of(expedition, stored.pk),
            draft.letter,
            dice,
            setup=setup,
            set_loss=set_loss,
        )
    _move_on(expedition, game_master, draft)
    return event


def _move_on(expedition: Expedition, game_master: Any, draft: Workbench) -> None:
    """After a Resolve has written its line, choose the next fighter in the
    turn's order who can act and has not acted (:func:`_next_in_order`),
    read as the table now stands (the blow may have felled the one after the
    actor, or taken the target's action by their response), with nothing
    chosen for them. With nobody else to go to, the draft stays as it is,
    and the page says the actor has acted and the next turn is next."""
    after = reading(expedition, game_master, draft)
    if after.next_actor:
        _choose_actor(draft, after.next_actor)
        draft.save()


def begin_turn(expedition: Expedition, game_master: Any) -> None:
    """A turn has begun: the workbench of the Game Master who began it lets
    go of every choice and leaves the first mover open
    (:attr:`Workbench.first_mover_open`). Called inside the turn's lock.

    Until that Game Master chooses, or clears a choice, it is on whoever
    moves first as the table then stands (:func:`draft_of`, issue #545):
    nobody while rolls for the turn's initiative are owed, which the page
    says. Nothing is locked meanwhile: an actor may be chosen by hand, or by
    Next actor, which follows :func:`expeditions.initiative.turn_order` as
    it stands.

    Every other Game Master's draft is left as it is, as it is when this one
    resolves or presses Next actor: what they have chosen, or cleared, is
    theirs. One still open from a turn they began themselves stays open, and
    so is on the first mover of this turn.

    Before any turn has begun a draft is open by the same rule, until
    something is chosen on it (:func:`draft_of`)."""
    draft = draft_of(expedition, game_master)
    _choose_actor(draft, "")
    draft.first_mover_open = True
    draft.save()


def return_to(expedition: Expedition, game_master: Any, line: ExpeditionEvent) -> None:
    """Undo of an action: put the Game Master's workbench back on the
    action's actor and target (Nobody, for the actor's own), with the facts
    the workbench chose for the pair when the line carries them, so the
    action can be taken again (issue #520). The option and the response are
    chosen anew. Called inside the undo's lock, after the line's setup is
    handed back.

    While dice are held for the pair the draft is on, it stays there, as
    Next actor does: the dice are let go first, by Start over."""
    refs = [side[SEAT_REF] for side in line.payload[PAYLOAD_SEATS]]
    draft = draft_of(expedition, game_master)
    by_ref = {seat_ref(seat): seat for seat in seats_at_the_table(expedition)}
    if _held_pairing(draft, by_ref) is not None:
        return
    _choose_actor(draft, refs[0])
    if line.payload.get(PAYLOAD_PAIRING) is None:
        draft.target = NOBODY
    else:
        draft.target = refs[1]
        left = (line.payload.get(PAYLOAD_SETUP) or {}).get(SETUP_LEFT)
        if left is not None:
            draft.arc, draft.range_hexes, draft.modifier = left
        elif refs[0] in by_ref and refs[1] in by_ref:
            _facts_of(draft, by_ref[refs[0]], by_ref[refs[1]])
    draft.save()


def _resolve_own(
    expedition: Expedition,
    actor: Any,
    draft: Workbench,
    held: object,
    asked: object,
    dice: SlotDice | None = None,
) -> ExpeditionEvent:
    """Take the actor's own action chosen on the workbench (Nobody the
    target), in the caller's lock: no die is held for it nor asked, ``dice``
    are any thrown for it (:func:`take_action`), and the actor's seat is
    saved first if it never was, which the line keeps for its undo to hand
    back.
    """
    refusals = words().refusals
    refuse_unless_seen(held, 0, refusals.stated_out_of_step, ACTION_PANELS)
    refuse_unless_seen(asked, "", refusals.stated_out_of_step, ACTION_PANELS)
    by_ref = {seat_ref(seat): seat for seat in seats_at_the_table(expedition)}
    seat = by_ref[draft.actor]
    setup: dict[str, Any] = {}
    if seat.pk is None:
        seat.save()
        setup[SETUP_SEATS] = [seat.pk]
    return resolve_own_action(
        expedition, actor, seat, draft.letter, dice, setup=setup or None
    )


def _commit_as_read(
    expedition: Expedition, draft: Workbench, read: WorkbenchReading
) -> tuple[Pairing, dict[str, Any]]:
    """Commit the pair chosen (:func:`_commit`), with the response the page
    shows for an attack."""
    by_ref = {seat_ref(seat): seat for seat in seats_at_the_table(expedition)}
    return _commit(
        expedition,
        draft,
        by_ref[draft.actor],
        by_ref[draft.target],
        response=read.response if read.priced else None,
    )


def _commit(
    expedition: Expedition,
    draft: Workbench,
    attacker: Seat,
    target: Seat,
    *,
    response: str | None,
) -> tuple[Pairing, dict[str, Any]]:
    """Make what the workbench chose so at the table, for its first die
    held, in one lock: the pairing got or made (either seat saved first if
    it never was), the draft's facts written to it and the range to the
    pairing the other way round, and the target's response taken as their
    stance. No line is written: the action's own line will name them.

    Args:
        response: The target's response as the page shows it chosen
            (:attr:`WorkbenchReading.response`): the stance they hold already
            when the Game Master touched none, which the draft does not name
            (issue #539). ``None`` for the actor's own action taken facing
            them (issue #524), which leaves their stances as they are.

    Returns:
        The pairing, and what was changed, so that letting the dice go can
        hand it back (``Pairing.held_setup``).

    Raises:
        ExpeditionRefusal: The range would move under dice held for the
            pairing the other way round.
    """
    saved = []
    for seat in (attacker, target):
        if seat.pk is None:
            seat.save()
            saved.append(seat.pk)
    pairing = stored_pairing(attacker, target)
    setup: dict[str, Any] = {SETUP_MADE: pairing is None, SETUP_SEATS: saved}
    if pairing is None:
        pairing = Pairing(expedition=expedition, attacker=attacker, target=target)
    else:
        setup[SETUP_FACTS] = [pairing.arc, pairing.range_hexes, pairing.modifier]
    pairing.arc, pairing.range_hexes, pairing.modifier = (
        draft.arc,
        draft.range_hexes,
        draft.modifier,
    )
    pairing.save()
    setup[SETUP_LEFT] = [pairing.arc, pairing.range_hexes, pairing.modifier]
    reverse = reverse_of(pairing)
    was = None if reverse is None else reverse.range_hexes
    if even_the_reverse(pairing, reverse):
        setup[SETUP_REVERSE_RANGE] = was
    if response is not None:
        kept = kept_with_response(target, response)
        if kept != target.table_state:
            setup[SETUP_STANCE] = [target.table_state, kept]
            keep_table_state(target, kept, answer=Answer(seat_ref(attacker), response))
    return pairing, setup


def dice_said(read: WorkbenchReading) -> str:
    """What the live status says after a die is held: the next roll asked
    for, or that every die is in."""
    exchange = read.exchange
    if exchange is not None and exchange.owed is not None:
        return words().combat_panel.owed_said.format(
            dice=exchange.owed.dice, purpose=exchange.owed.purpose
        )
    return read.dice_why_not


def said_of(read: WorkbenchReading) -> str:
    """What the page's live status says after a choice: the attack chosen as
    it now reads, so a screen reader hears the number move; else nothing."""
    if read.priced and read.exchange is not None:
        return read.exchange.line or read.exchange.why_not
    return ""
