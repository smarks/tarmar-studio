"""What this app needs of a battle's state, whichever profile wrote it.

``battle.persistence`` (#251 slice 3) made *storage* profile-aware: a battle
row records which state type its snapshot holds, and the loader dispatches on
it. Everything above storage stayed Tarmar-only — the turn loop, the survivor
check, rename-by-combatant-id, the cast stage — reading through
``load_tarmar_state`` so a classic battle failed by name at the boundary
rather than by ``AttributeError`` three frames down.

This module is that boundary turned into a seam. It names the handful of
things the service layer actually asks of a battle's state, and answers them
per profile:

* **the dice** — Tarmar's rolls are recorded (``common.rolling.Roller``);
  the classic profile takes a ``hexarena.dice.Dice``. Both are seeded
  ``battle.seed + battle.turn_number``, which is what makes a turn replayable.
* **the turn** — run it, and hand back this app's event dicts.
* **the roster** — who is still standing, what a combatant is called, and
  what identifier the app knows it by.
* **the cast stage** — a caster's magical situation, or nothing.

Two asymmetries are real, not smoothed over:

**Identity.** A Tarmar combatant is an ``int`` (its ``BattleCombatant`` row's
pk); a classic figure is a string ``uid``. The app's own identifier is always
the row pk, so a classic battle's figures carry ``str(pk)`` as their uid —
:data:`CLASSIC_UID_IS_ROW_PK`, this app's contract with any code that builds a
classic battle here.

**Events.** The Tarmar engine emits structured events and numbers them itself
(``state.next_sequence``, snapshotted with the state). The classic runner
emits log *lines* and counts nothing, so the app supplies the numbering,
continuing from the rows it has already written. That is why an adapter is
built per battle rather than being a module-level singleton.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from django.db.models import Max
from hexarena.dice import Dice
from tarmar_engine import actions, combat_math, hexes, movement
from tarmar_engine.engine import RetreatChooser
from tarmar_engine.policy import Decision
from tarmar_engine.profile import TarmarProfile as EngineTarmarProfile

from common.rolling import Roller

from . import (
    agreement,
    magic_bounds,
    mounted_only,
    true_magic_narration,
    viewmodel,
    working_grants,
)
from .engine.engine import SURVIVAL_SAVER_KEY
from .engine.state import BODY_POOL, FATIGUE_POOL, BattleState
from .magic_rules import magic_rules
from .models import BattleEvent
from .persistence import CLASSIC_PROFILE, TARMAR_PROFILE, dump_state, load_state
from .roll_outcomes import OUTCOME_KEY
from .wording import words

#: A classic figure's ``uid`` is its ``BattleCombatant`` row's pk as a string.
#: The engine identifies figures by uid and this app by row pk; rather than
#: keep a mapping that can rot, the two are the same value.
CLASSIC_UID_IS_ROW_PK = True

#: The phase number recorded for a classic log line. The classic turn's own
#: phase table (movement/attacks/retreat/end) is not reported per line by the
#: runner, so pinning a line to its phase would mean guessing; 0 says "the
#: turn as a whole" instead of inventing a phase the line may not belong to.
CLASSIC_LINE_PHASE = 0

#: A decider: ``decide(state, actor)``, the choice as a Decision. The state
#: and the figure are each profile's own types.
Decider = Callable[[Any, Any], Decision]

#: ``pending_input_json``'s key for the board as it stood at the pause
#: (tarmar-studio #330): ``state_json``'s form, with every figure the turn
#: moved before the pause where it now stands. ``state_json`` stays the
#: turn's start, which the resumed turn replays from. Its event counter is
#: ``state_json``'s, not the paused turn's
#: (``battle.services._number_paused_board``): the turn counted events it
#: never saved, and a board that named a next number past the log would have
#: a page polling past real rows. :func:`shown_state` is what reads it.
PAUSED_BOARD_KEY = "board"
#: ``pending_input_json``'s key for the events the turn produced before the
#: pause (tarmar-studio #330): a preview of lines the resumed turn writes
#: again when it commits, never saved as rows. Each carries its type, actor,
#: payload and message, in the turn's order, and no ``sequence``: the rows
#: the turn writes may be numbered after a line filed while it waits, so a
#: preview's number could name another row (:class:`TurnPaused`).
EVENTS_SO_FAR_KEY = "events_so_far"


class TurnPaused(Exception):
    """A turn its decider stopped partway, and what the turn had done by then.

    Raised by a decider (``battle.services.PlayerInputNeeded`` is the one
    this app has) and let through by :meth:`BattleProfile.run_turn`, which
    fills in the two attributes on the way out (tarmar-studio #330). A
    caller that rolls the partial turn back still has the moment the pause
    asks about: where every figure stands, and what happened before it.

    Attributes:
        board: The state as it stood when the decider stopped, in
            :func:`~battle.persistence.dump_state`'s form, the form
            ``Battle.state_json`` holds; empty until ``run_turn`` fills it.
        events_so_far: The events the turn produced before the stop, in the
            form ``run_turn`` returns a whole turn's but with no
            :data:`BattleEvent.SEQUENCE`: they are not rows, and the rows the resumed
            turn writes may be numbered after a line filed in the meantime
            (a control change's, a ruling's), so a number here could name
            another row. They keep their order, type, actor, payload and
            message. Empty until ``run_turn`` fills it, and empty when the
            turn stopped before anything happened.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.board: dict = {}
        self.events_so_far: list[dict] = []


#: The purpose the engine's phase 6 gives a survival save's roll
#: (``TurnRunner.survival_saves``), which it writes as a ``BattleEvent.ROLL``.
SURVIVAL_ROLL_PURPOSE = "survival"


@dataclass(frozen=True)
class FigureVitals:
    """What a figure's record cares about: alive, Tarmar's two pools and Mana.

    The battle writes a saved character's record from the difference between
    two of these (:func:`battle.services.fight_reports`, issues #750/#751).

    Attributes:
        alive: The figure is not dead.
        fatigue: Current Fatigue, or ``None`` under rules with no Fatigue
            pool (classic's single ST track is not the character's Fatigue
            or Body, so it is not carried back to the record).
        body: Current Body, or ``None`` likewise.
        mana: Current Mana, or ``None`` under rules whose casters spend
            something else (classic wizards spend ST).
        debt: Mana borrowed and not paid back (tarmar-engine #28), or
            ``None`` under rules with no Borrowing.
    """

    alive: bool
    fatigue: int | None = None
    body: int | None = None
    mana: int | None = None
    debt: int | None = None


def tarmar_hex_bearing(origin: tuple[int, int], target: tuple[int, int]) -> str:
    """Where ``target`` lies from ``origin`` on the Tarmar board, in words.

    The one place a Tarmar hex is named to a player (tarmar-engine #97): the
    hex picker's words for each hex an option offers
    (:mod:`battle.turn_menu`), and a refused hex
    (:meth:`TarmarProfile.hex_bearing`).

    Args:
        origin: The hex counted from, axial ``(q, r)``.
        target: The hex named.

    Returns:
        ``"3 hexes north-east"`` and the like.
    """
    return hexes.bearing(origin, target).text


class BattleProfile:
    """One profile's answers, bound to the battle asking the questions."""

    name: str = ""

    def __init__(self, battle) -> None:
        self.battle = battle

    # -- state ---------------------------------------------------------
    def load(self, snapshot: dict):
        """Rebuild ``snapshot`` as this profile's state type."""
        return load_state(snapshot, self.name)

    def roller(self):
        """This profile's dice source, seeded so the turn replays exactly."""
        raise NotImplementedError

    # -- the turn ------------------------------------------------------
    def run_turn(
        self,
        state: Any,
        roller: Any,
        decide: Decider,
        choose_retreat: RetreatChooser | None = None,
    ) -> list[dict]:
        """Run one turn; return this app's event dicts, in order.

        ``decide(state, actor)`` returns a
        :class:`~tarmar_engine.policy.Decision` — the same contract for both
        profiles, which is what lets ``services`` keep one decider (and one
        player-input pause) rather than a branch per profile.

        A decider that stops the turn raises :class:`TurnPaused`, which
        leaves here carrying the board and the events as they stood at that
        moment (tarmar-studio #330). Both are taken here, once for every
        profile: each profile says only how it plays a turn
        (:meth:`_play_turn`) and how what it produced reads as events
        (:meth:`_finished_events`).

        Args:
            state: This profile's state, advanced in place.
            roller: This profile's dice (:meth:`roller`).
            decide: The decider each figure's choice comes from.
            choose_retreat: Who answers for each figure that may force a
                retreat as the turn ends (#385); omitted, the engine's AI.

        Returns:
            The turn's events, in order.

        Raises:
            TurnPaused: The decider stopped the turn; its ``board`` and
                ``events_so_far`` are filled in.
        """
        produced: list[dict] = []
        try:
            self._play_turn(state, roller, decide, produced, choose_retreat)
        except TurnPaused as paused:
            paused.board = dump_state(state)
            paused.events_so_far = [
                {
                    key: value
                    for key, value in event.items()
                    if key != BattleEvent.SEQUENCE
                }
                for event in self._finished_events(state, produced)
            ]
            raise
        return self._finished_events(state, produced)

    def _play_turn(
        self,
        state: Any,
        roller: Any,
        decide: Decider,
        produced: list[dict],
        choose_retreat: RetreatChooser | None = None,
    ) -> None:
        """Play one turn on ``state``, putting its events on ``produced``.

        Every event the turn made is on ``produced`` by the time this returns
        or a :class:`TurnPaused` leaves it, so a turn stopped partway leaves
        everything it made before the stop there. A profile whose engine
        hands its events over as they happen appends each then; one whose
        engine holds them to the end of the turn hands over what it holds
        when a pause stops it.

        Args:
            state: This profile's state, advanced in place.
            roller: This profile's dice.
            decide: The decider each figure's choice comes from.
            produced: Where the turn's events go, in the form
                :meth:`_finished_events` reads.
            choose_retreat: Who answers for each figure that may force a
                retreat (#385); omitted, the engine's AI. The classic rules
                have their own retreat, which nobody is asked about.
        """
        raise NotImplementedError

    def _finished_events(self, state: Any, produced: list[dict]) -> list[dict]:
        """What :meth:`_play_turn` produced, as this app's event dicts.

        Called on a whole turn's events and on the part of a turn played
        before a pause alike, so it must read any prefix of a turn.

        Args:
            state: The state as the turn left it, or as it stood at a pause.
            produced: What :meth:`_play_turn` appended, in order.

        Returns:
            The events, in log order.
        """
        raise NotImplementedError

    def mint_event(self, state, **fields) -> dict:
        """One more event dict, numbered after everything the turn produced.

        The app writes exactly one event of its own — the victory line — and
        it has to carry a sequence unique within the battle like any other.
        """
        raise NotImplementedError

    def carry_numbering(self, board: Any, saved: Any) -> None:
        """Number ``board``'s next event as ``saved``'s next event.

        For the board a pause keeps beside the saved state (tarmar-studio
        #330): a turn stopped partway has counted events it never saved, so
        its board would name a next number the log has not reached, and a
        page reading it would skip the rows in between.

        Args:
            board: A state of this profile's, changed in place.
            saved: The state whose numbering it takes.
        """
        raise NotImplementedError

    # -- the roster ----------------------------------------------------
    def survivors(self, state) -> list:
        """The combatants still able to fight; one left ends the battle."""
        raise NotImplementedError

    def vitals(self, state) -> dict:
        """Every combatant's hurt-state, keyed by the profile's own id.

        Each value is a tuple whose elements only *fall* when the combatant
        is worse off — pools drained, consciousness or life lost. The
        service layer compares a turn's start against its end, element by
        element, to judge whether the turn hurt anybody; a battle that goes
        :data:`~battle.services.STALEMATE_TURNS` turns hurting nobody is a
        stalemate (#289). Read from the state rather than the event stream
        because the classic runner logs prose lines, not typed events.
        """
        raise NotImplementedError

    def figure_vitals(self, state) -> dict[int, FigureVitals]:
        """Every figure's :class:`FigureVitals`, keyed by ``BattleCombatant`` pk."""
        raise NotImplementedError

    def survival_savers(self, events: list[dict]) -> dict[int, tuple[int, int]]:
        """The figures whose survival save the turn just run rolled (#248),
        each with the Fatigue and Body the save was rolled at.

        Keyed by ``BattleCombatant`` pk. A save the board rolls counts toward
        the rule that holds a player to one survival save per state of the
        pools (Spencer's ruling on #248), so the record has to hear of it.

        Args:
            events: The turn's events, as :meth:`run_turn` returned them.
        """
        raise NotImplementedError

    def actor_id(self, actor):
        """The app's identifier for this combatant (a ``BattleCombatant`` pk)."""
        raise NotImplementedError

    def actor_name(self, actor) -> str:
        raise NotImplementedError

    def actor_team(self, actor) -> str:
        """This combatant's team tag — empty for a free-for-all combatant.

        Victory is last team standing (#275), judged here so the service
        layer keeps one victory check for both profiles.
        """
        raise NotImplementedError

    def turn_number(self, state) -> int:
        raise NotImplementedError

    def rename(self, state, combatant_id: int, new_name: str) -> None:
        """Rename one combatant in the state — the engine's only name source."""
        raise NotImplementedError

    def hex_bearing(
        self, state, combatant_id: int, page_hex: tuple[int, int]
    ) -> str | None:
        """Where ``page_hex`` lies from one combatant, as a player is told.

        Since tarmar-engine #97 a hex is named to a player by its bearing
        from the figure ("3 hexes north-east"), never by coordinates; this is
        that naming for a hex the page sent (tarmar-studio #326). A hex off
        this battle's board is named by nothing: the engine counts a bearing
        out step by step, so a hex sent from far off the board would cost
        time in its distance, under the battle's lock.

        Args:
            state: This profile's state.
            combatant_id: The figure counted from.
            page_hex: The hex as the page names it, axial ``(q, r)``
                (:mod:`.viewmodel`'s ``q`` and ``r``).

        Returns:
            The engine's words for the bearing, or None for a hex off the
            board.
        """
        raise NotImplementedError

    def holds(self, state, combatant_id: int) -> bool:
        """Whether the figure is on the board: one that surrendered or was
        withdrawn has left it, and its ``BattleCombatant`` row stays."""
        return combatant_id in self.figure_vitals(state)

    def take_off_board(self, state, combatant_id: int) -> None:
        """Remove one combatant from the state, and every reference to it.

        For a figure that leaves the field alive: one its owner withdrew
        (#871 review), or one that surrendered (tarmar-studio #411). The
        ``BattleCombatant`` row stays, so the roster and the log still know
        who it was.
        """
        raise NotImplementedError

    def lay_dead(self, state, combatant_id: int) -> None:
        """Put one combatant on the board dead (issue #854).

        For a restart of a fight whose character is dead on the record: the
        death is a record, and only a Game Master's revive undoes it.
        """
        raise NotImplementedError

    def next_sequence(self, state) -> int:
        """The number the next event written for this battle will carry."""
        raise NotImplementedError

    # -- the page ------------------------------------------------------
    def view(self, state, *, detail_ids: frozenset[int] = frozenset()) -> dict:
        """What the arena and roster panels draw (see :mod:`.viewmodel`).

        ``detail_ids`` names the combatants whose attribute panel this
        viewer may open (#302). It defaults to none of them: the profiles
        answer the same way about who may read a sheet, and the default is
        the safe half of that answer.
        """
        raise NotImplementedError

    # -- the cast stage ------------------------------------------------
    def caster_magic(
        self, state, combatant_id: int, candidates: Collection[dict] = ()
    ) -> dict | None:
        """The cast stage's payload for this combatant, or ``None``.

        Args:
            state: The battle's state.
            combatant_id: The caster.
            candidates: The pending menu's options, as stored, for a profile
                whose stage reads castings off the menu (tarmar-studio #208).
        """
        raise NotImplementedError

    def pool_label(self) -> str:
        """The name of the pool a caster spends, in the cast stage's words
        (``[cast_stage]``, #145): what the stage says when it has no caster's
        payload to read the name from."""
        raise NotImplementedError

    # -- the turn menu ---------------------------------------------------
    def engagement(self, state, combatant_id: int) -> Engagement | None:
        """Who engages this figure, and why its menu is the one it is
        (tarmar-studio #360).

        Read through the engine's own tests, the ones its menu is built from,
        so the line over the menu never gives a reason the menu disagrees
        with. A Tarmar figure in hand-to-hand or in a hold has none: its menu
        is the hand-to-hand table or the hold's, and disengaging is not its
        way out. A classic one is read as the classic menu reads it.

        Args:
            state: The board the menu was built on.
            combatant_id: The figure whose menu it is.

        Returns:
            The engagement, or ``None`` when the figure is not engaged or its
            menu is not the engaged one.
        """
        raise NotImplementedError


#: Why an engaged figure's menu offers no run, each the ``[turn_menu]`` key
#: of the line the turn panel says over it (tarmar-studio #360): it may step
#: away first, it has no free hex to step into, or it is down and its menu
#: is getting up.
ENGAGED_MAY_DISENGAGE = "engaged"
ENGAGED_NO_FREE_HEX = "engaged_no_free_hex"
ENGAGED_DOWN = "engaged_down"


@dataclass(frozen=True)
class Engagement:
    """An engaged figure's engagers, by name in the board's order, and which
    of the ``ENGAGED_*`` reasons its menu was built from."""

    names: tuple[str, ...]
    way_out: str


class TarmarProfile(BattleProfile):
    """The six-phase Tarmar profile — every battle this app has ever run."""

    name = TARMAR_PROFILE

    def roller(self) -> Roller:
        return Roller(seed=self.battle.seed + self.battle.turn_number)

    def _play_turn(
        self,
        state: BattleState,
        roller: Any,
        decide: Decider,
        produced: list[dict],
        choose_retreat: RetreatChooser | None = None,
    ) -> None:
        # A Game Master's "HTH by agreement" ruling, read from the battle
        # every turn so a change takes effect on the next one (#867).
        agreement.fill(state, agreement.Agreement.of(self.battle))
        self._fill_magic_rulings(state)
        mounted_only.OnFootRunner(
            state,
            roller,
            produced.append,
            profile=tarmar_engine_profile(),
            choose_retreat=choose_retreat,
        ).run(decide)

    def _finished_events(self, state: BattleState, produced: list[dict]) -> list[dict]:
        # True Magic's events in the configured words (tarmar-studio #208).
        return true_magic_narration.narrated(state, produced)

    def _fill_magic_rulings(self, state: BattleState) -> None:
        """Write a Game Master's rulings on magic onto the board, read from
        the battle so a change takes effect on the next turn: the bounds
        lifted for each figure (#37), which the menu, the cast and the
        counter read, and the workings granted to each (tarmar-studio #208),
        which the menu and the craft read."""
        magic_bounds.fill(state, magic_bounds.LiftedBounds.of(self.battle))
        working_grants.fill(state, working_grants.WorkingGrants.of(self.battle))

    def mint_event(self, state: BattleState, **fields) -> dict:
        sequence = state.next_sequence
        state.next_sequence += 1
        return {"turn": state.turn, BattleEvent.SEQUENCE: sequence, **fields}

    def next_sequence(self, state: BattleState) -> int:
        return state.next_sequence

    def carry_numbering(self, board: BattleState, saved: BattleState) -> None:
        board.next_sequence = saved.next_sequence

    def view(
        self, state: BattleState, *, detail_ids: frozenset[int] = frozenset()
    ) -> dict:
        return viewmodel.tarmar_view(
            state, next_sequence=state.next_sequence, detail_ids=detail_ids
        )

    def survivors(self, state: BattleState) -> list:
        return state.active_combatants()

    def vitals(self, state: BattleState) -> dict:
        return {
            combatant.combatant_id: (
                combatant.fatigue,
                combatant.body,
                combatant.alive,
                combatant.conscious,
            )
            for combatant in state.combatants
        }

    def figure_vitals(self, state: BattleState) -> dict[int, FigureVitals]:
        return {
            combatant.combatant_id: FigureVitals(
                alive=combatant.alive,
                fatigue=combatant.fatigue,
                body=combatant.body,
                mana=combatant.mana,
                debt=combatant.debt,
            )
            for combatant in state.combatants
        }

    def survival_savers(self, events: list[dict]) -> dict[int, tuple[int, int]]:
        """Who phase 6 rolled a survival save for, read from the saves.

        Each survival save's ``roll`` event, made or failed, names its
        figure by ``combatant_id`` under the engine's
        ``SURVIVAL_SAVER_KEY`` and gives the Fatigue and Body it was rolled
        at (tarmar-engine v0.9.31). A Tarmar ``combatant_id`` is the
        ``BattleCombatant`` pk, so the figure is the key as it stands, two
        figures of one name are told apart, and the save that kills is read
        the same way as one made.
        """
        return {
            event["payload"][SURVIVAL_SAVER_KEY]: (
                event["payload"][FATIGUE_POOL],
                event["payload"][BODY_POOL],
            )
            for event in events
            if event["event_type"] == BattleEvent.ROLL
            and event["payload"].get("purpose") == SURVIVAL_ROLL_PURPOSE
        }

    def actor_id(self, actor):
        return actor.combatant_id

    def actor_name(self, actor) -> str:
        return actor.name

    def actor_team(self, actor) -> str:
        return actor.team

    def turn_number(self, state: BattleState) -> int:
        return state.turn

    def rename(self, state: BattleState, combatant_id: int, new_name: str) -> None:
        state.by_id(combatant_id).name = new_name

    def hex_bearing(
        self, state: BattleState, combatant_id: int, page_hex: tuple[int, int]
    ) -> str | None:
        # The page's (q, r) is the engine's own axial hex on this board.
        if not hexes.in_arena(page_hex, state.arena_radius):
            return None
        return tarmar_hex_bearing(state.by_id(combatant_id).position, page_hex)

    def take_off_board(self, state: BattleState, combatant_id: int) -> None:
        """Remove one figure from the board, and every reference to it.

        What a figure that leaves the field leaves behind: its hex, its holds,
        the per-turn lists that name it, an anchor aimed at its Runaway, the
        record that another figure's Runaway was caught from it (tarmar-engine
        #30), and a counter chosen or held against it and its place among the
        defenders of another's countered spell (tarmar-engine #31). A contest
        pressing a spell at it stays, and the engine ends it when its caster
        next chooses, since no cast can be aimed at a figure gone.
        """
        state.combatants = [
            figure for figure in state.combatants if figure.combatant_id != combatant_id
        ]
        for figure in state.combatants:
            for listed in (
                "hth_with",
                "disengaged_from",
                "retreat_push_targets_this_turn",
            ):
                setattr(
                    figure,
                    listed,
                    [
                        other
                        for other in getattr(figure, listed)
                        if other != combatant_id
                    ],
                )
            if figure.grappling == combatant_id:
                figure.grappling = None
            if figure.grappled_by == combatant_id:
                figure.grappled_by = None
            if figure.chosen_target == combatant_id:
                figure.chosen_target = None
            if figure.chosen_anchor == combatant_id:
                figure.chosen_anchor = None
            if (
                figure.runaway is not None
                and figure.runaway.caught_from == combatant_id
            ):
                figure.runaway.caught_from = None
            if (
                figure.chosen_counter is not None
                and figure.chosen_counter[0] == combatant_id
            ):
                figure.chosen_counter = None
            if figure.counter is not None and figure.counter.caster_id == combatant_id:
                figure.counter = None
            if figure.contest is not None:
                figure.contest.defender_ids = [
                    defender
                    for defender in figure.contest.defender_ids
                    if defender != combatant_id
                ]

    def lay_dead(self, state: BattleState, combatant_id: int) -> None:
        state.by_id(combatant_id).alive = False
        state.by_id(combatant_id).conscious = False

    def caster_magic(
        self, state: BattleState, combatant_id: int, candidates: Collection[dict] = ()
    ) -> dict | None:
        # Deferred: ``services`` imports this module, so the cast-stage
        # builder can only be reached from inside the call.
        from .services import caster_magic

        # The rulings as they stand now, not as the last turn left them (#37).
        self._fill_magic_rulings(state)
        return caster_magic(state, combatant_id, candidates)

    def pool_label(self) -> str:
        return words().cast_stage.mana_pool

    def engagement(self, state: BattleState, combatant_id: int) -> Engagement | None:
        actor = state.by_id(combatant_id)
        # The facts the engine's menu reads (policy._attack_facts): a hold on
        # either side, and hand-to-hand with a partner still beside the
        # figure (never a beast's), each give a menu of their own.
        if hexes.figure_locked_by_grapple(
            actor.grappled_by, actor.grappling
        ) or movement.in_hand_to_hand(state, actor):
            return None
        # Footprints and sizes counted as the engine counts them: a 3-6 hex
        # figure is held only by two one-hex engagers.
        if not combat_math.is_engaged(state, actor):
            return None
        body = set(actor.footprint)
        names = tuple(
            enemy.name
            for enemy in state.enemies_of(actor)
            if combat_math.engages(enemy) and enemy.front_hexes & body
        )
        # A prone figure's engaged menu is STAND UP alone; DISENGAGE is
        # offered only with a hex clear to step into (tarmar-engine #85).
        if actor.prone:
            return Engagement(names, ENGAGED_DOWN)
        if movement.legal_destinations(state, actor, actions.DISENGAGE_OPTION):
            return Engagement(names, ENGAGED_MAY_DISENGAGE)
        return Engagement(names, ENGAGED_NO_FREE_HEX)


class ClassicProfile(BattleProfile):
    """Classic *The Fantasy Trip: Melee*, over the engine's classic state.

    The SJG-derived classic subpackage stays quarantined per the unification
    plan's copyright note: every import of it here is inside the method that
    needs it, so a Tarmar-only battle never pulls it in.
    """

    name = CLASSIC_PROFILE

    def __init__(self, battle) -> None:
        super().__init__(battle)
        #: Where the next event's number comes from once a turn has run.
        #: ``None`` until then, so a mint before any turn still reads the rows.
        self._sequence_cursor: int | None = None

    def roller(self) -> Dice:
        return Dice(seed=self.battle.seed + self.battle.turn_number)

    def _next_sequence(self) -> int:
        """One past the highest event this battle has written.

        The classic state carries no counter of its own (the Tarmar state
        snapshots ``next_sequence``), so the app derives it from the rows —
        which is also the only place it could be authoritative, since a
        restart deletes events and the numbering has to start over with them.
        """
        highest = self.battle.events.aggregate(highest=Max(BattleEvent.SEQUENCE))[
            "highest"
        ]
        return 0 if highest is None else highest + 1

    def _play_turn(
        self,
        state: Any,
        roller: Any,
        decide: Decider,
        produced: list[dict],
        choose_retreat: RetreatChooser | None = None,
    ) -> None:
        """Drive a classic turn, logging each decision the way Tarmar does.

        The classic runner takes a callable returning the chosen
        :class:`~tarmar_engine.policy.Candidate` and enacts it; unlike the
        Tarmar engine it writes no decision event of its own, so this records
        one per figure — the same "what was considered" trail the command bar
        and the event log are built on. The runner's own output is log lines,
        which go on ``produced`` as ``info`` events. The runner keeps them on
        the state's log and hands them over only at the end of the turn, so a
        pause hands over the lines the log holds since the turn began, the
        movement of every figure that acted before it among them.
        :meth:`_finished_events` puts them after the decisions and numbers
        the lot.

        A line that tells of a to-hit, cast, save or escape roll carries the
        roll's outcome beside its sentence, which its event stores for the log
        to mark (``battle.roll_outcomes``, tarmar-studio #371). Text has none,
        and neither has any line of an engine from before outcomes.
        """
        from tarmar_engine.profile import get_profile

        turn = state.turn_number

        def choose(game, figure):
            decision = decide(game, figure)
            produced.append(
                {
                    "turn": turn,
                    "phase": CLASSIC_LINE_PHASE,
                    "event_type": BattleEvent.DECISION,
                    "actor": figure.name,
                    "payload": {
                        "chosen": decision.chosen.to_payload(),
                        "candidates": [
                            candidate.to_payload() for candidate in decision.candidates
                        ],
                    },
                    "message": (
                        f"{figure.name} chooses {decision.chosen.name} "
                        f"— {decision.chosen.rationale}"
                    ),
                }
            )
            return decision.chosen

        def log_line(line: str) -> None:
            outcome = getattr(line, "outcome", None)
            produced.append(
                {
                    "turn": turn,
                    "phase": CLASSIC_LINE_PHASE,
                    "event_type": BattleEvent.INFO,
                    "actor": "",
                    "payload": {} if outcome is None else {OUTCOME_KEY: outcome},
                    "message": str(line),
                }
            )

        from .classic_adaptation import label_sides

        # Every side named as a reader knows it (#909), from the figures as
        # they stand: a battle saved before its figures carried labels, and a
        # figure renamed since the last turn, both read right.
        label_sides(state.figures)
        # Where this turn's lines start on the state's log, which keeps every
        # turn's.
        log_mark = len(state.log)
        try:
            get_profile(self.name).run_turn(state, roller, log_line, choose)
        except TurnPaused:
            for line in state.log[log_mark:]:
                log_line(line)
            raise

    def _finished_events(self, state: Any, produced: list[dict]) -> list[dict]:
        """The turn's decisions, then the runner's lines, numbered in that order.

        The numbering continues from the rows this battle has written
        (:meth:`_next_sequence`), as it always has, and is a whole turn's: a
        turn's run writes no rows, so a committed turn's events take the
        numbers after the last row. A pause's events are numbered here too,
        and :meth:`BattleProfile.run_turn` drops the numbers, since the lines
        flushed at a pause and any row filed while the battle waits change
        what the committed turn's numbers will be.
        """
        decisions = [
            event for event in produced if event["event_type"] == BattleEvent.DECISION
        ]
        lines = [
            event for event in produced if event["event_type"] != BattleEvent.DECISION
        ]
        first = self._next_sequence()
        events = [
            {**event, BattleEvent.SEQUENCE: first + offset}
            for offset, event in enumerate(decisions + lines)
        ]
        self._sequence_cursor = first + len(events)
        return events

    def mint_event(self, state, **fields) -> dict:
        sequence = self.next_sequence(state)
        self._sequence_cursor = sequence + 1
        return {
            "turn": self.turn_number(state),
            BattleEvent.SEQUENCE: sequence,
            **fields,
        }

    def next_sequence(self, state) -> int:
        if self._sequence_cursor is None:
            return self._next_sequence()
        return self._sequence_cursor

    def carry_numbering(self, board: Any, saved: Any) -> None:
        """Nothing to carry: a classic state keeps no count of its events,
        which this app numbers from the rows (:meth:`_next_sequence`)."""

    def view(self, state, *, detail_ids: frozenset[int] = frozenset()) -> dict:
        return viewmodel.classic_view(
            state,
            turn=self.turn_number(state),
            next_sequence=self.next_sequence(state),
            detail_ids=detail_ids,
        )

    def survivors(self, state) -> list:
        """Figures that can still fight — deliberately not ``state.living()``.

        ``living()`` only excludes the *dead*, so a figure knocked unconscious
        still counts; a battle judged by it would never end while a collapsed
        loser lay on the field. ``can_act()`` is the classic analogue of the
        Tarmar state's ``active``: conscious and alive.
        """
        return [figure for figure in state.figures if figure.can_act()]

    def vitals(self, state) -> dict:
        """(remaining ST, still able to fight) per figure.

        ``current_st`` is ST less accumulated hits, so it falls exactly when
        damage lands; ``can_act()`` falls on collapse or death — the same
        judgement :meth:`survivors` reads.
        """
        return {
            figure.uid: (figure.current_st, figure.can_act())
            for figure in state.figures
        }

    def figure_vitals(self, state) -> dict[int, FigureVitals]:
        """Alive or dead only: classic ST is not the record's Fatigue or Body."""
        return {
            self.actor_id(figure): FigureVitals(alive=not figure.is_dead)
            for figure in state.figures
        }

    def survival_savers(self, events: list[dict]) -> dict[int, tuple[int, int]]:
        """Nobody: classic rules roll no survival save, and carry no pools
        back to the record to hold one against."""
        return {}

    def actor_id(self, actor):
        try:
            return int(actor.uid)
        except (TypeError, ValueError) as bad_uid:
            raise ValueError(
                f"classic figure {actor.name!r} has uid {actor.uid!r}, which is "
                f"not a BattleCombatant row pk (see CLASSIC_UID_IS_ROW_PK)"
            ) from bad_uid

    def actor_name(self, actor) -> str:
        return actor.name

    def actor_team(self, actor) -> str:
        """A classic figure's team, decoded from its side by ``classic_team``.

        A team's side is spelled with ``TEAM_SIDE_PREFIX`` and a teamless
        figure's is its own uid (``SIDE_IS_UID``), both in
        :mod:`battle.classic_adaptation`; the name returned is the team's
        own, never the side key (#930).
        """
        from .classic_adaptation import classic_team

        return classic_team(actor)

    def turn_number(self, state) -> int:
        """The last turn played — one behind the classic state's own counter.

        ``GameState.turn_number`` names the turn *about to be* played: it
        starts at 1 on an unplayed battle and ``end_turn`` increments it. This
        app's ``Battle.turn_number`` names the last turn *completed* (Tarmar's
        ``state.turn`` is 0 before its first turn), and everything built on it
        reads that way — the page's turn label beside a log whose top group is
        that turn, the seat prompt's ``turn + 1``, and the per-turn dice seed.
        Reporting the engine's own counter put a classic battle's label one
        ahead of its own event log.
        """
        return state.turn_number - 1

    @staticmethod
    def _figure(state, combatant_id: int):
        """The classic figure for ``combatant_id``.

        Raises:
            ValueError: no figure of that id in this battle's state.
        """
        from .classic_adaptation import figure_by_id

        figure = figure_by_id(state, combatant_id)
        if figure is None:
            raise ValueError(f"no combatant {combatant_id} in this battle's state")
        return figure

    def take_off_board(self, state, combatant_id: int) -> None:
        """Remove the figure, its grapples and the forced retreats owed it."""
        gone = self._figure(state, combatant_id)
        state.figures = [figure for figure in state.figures if figure is not gone]
        for figure in state.figures:
            for named in (
                figure.hth_opponents,
                figure.force_retreat_targets_this_turn,
            ):
                if gone.uid in named:
                    named.remove(gone.uid)

    def lay_dead(self, state, combatant_id: int) -> None:
        """ST -1 is dead in classic (p.3): the hits that put it there."""
        figure = self._figure(state, combatant_id)
        figure.damage_taken = max(figure.damage_taken, figure.strength + 1)

    def rename(self, state, combatant_id: int, new_name: str) -> None:
        self._figure(state, combatant_id).name = new_name

    def hex_bearing(
        self, state, combatant_id: int, page_hex: tuple[int, int]
    ) -> str | None:
        # The page's (q, r) is the layout's cube x and z
        # (viewmodel._classic_figure); the arena names the bearing on its own
        # layout, as the classic map is drawn. On the board is within the
        # map's columns and rows, a wall's hex included.
        arena = state.arena
        cube_x, cube_z = page_hex
        target = arena.layout.from_cube(cube_x, -cube_x - cube_z, cube_z)
        if not (1 <= target.col <= arena.cols and 1 <= target.row <= arena.rows):
            return None
        return arena.bearing(self._figure(state, combatant_id).position, target).text

    def caster_magic(
        self, state, combatant_id: int, candidates: Collection[dict] = ()
    ) -> dict | None:
        """The classic wizard's own hand, in the profile-neutral shape (#263).

        Slice 8 gave a classic battle real wizards and slice 9 seated a
        player beside them, which made this method the last thing between a
        seated classic wizard and its spells: with no payload the CAST
        option still rendered (the menu collapses every candidate carrying a
        ``spell_key`` into it) and opened a stage with nothing on it,
        advertising a mana pool classic does not have.

        What it publishes now is the same payload
        :func:`battle.services.caster_magic` publishes for Tarmar, in the
        vocabulary classic actually uses: a pool named ST — the very pool
        that holds the wizard's hit points — and a row per *(spell, target)*
        offer, since classic aims the same spell at several figures where
        Tarmar aims once. The building is in
        :func:`battle.classic_adaptation.classic_caster_magic`, imported
        inside this call so a Tarmar-only battle never pulls the SJG-derived
        subpackage in. ``candidates`` is not read: a classic wizard's rows
        are the classic engine's own offers.
        """
        from .classic_adaptation import classic_caster_magic

        return classic_caster_magic(state, combatant_id)

    def pool_label(self) -> str:
        # ST, the pool that also holds a classic wizard's hit points (#263).
        return words().cast_stage.strength_pool

    def engagement(self, state, combatant_id: int) -> Engagement | None:
        # Deferred, as caster_magic's builder is: a Tarmar-only battle never
        # pulls the classic subpackage in.
        from tarmar_engine.classic.facing import is_engaged_by
        from tarmar_engine.classic.figure import Posture
        from tarmar_engine.classic.options import Option
        from tarmar_engine.classic.policy import menu

        figure = self._figure(state, combatant_id)
        # The engine's engagement, a giant's two foes included: all the
        # classic menu reads, a figure in hand-to-hand too (the #405 review;
        # tarmar-engine #152 asks whether that menu is the right one).
        if not state.engaged(figure):
            return None
        layout = state.arena.layout
        names = tuple(
            enemy.name
            for enemy in state.enemies_of(figure)
            if is_engaged_by(layout, figure, enemy)
        )
        # A figure kneeling or prone gets up before it steps away, and the
        # menu offers DISENGAGE only with a hex to step into.
        if figure.posture != Posture.STANDING:
            return Engagement(names, ENGAGED_DOWN)
        if any(
            candidate.letter == Option.DISENGAGE.value
            for candidate in menu(state, figure)
        ):
            return Engagement(names, ENGAGED_MAY_DISENGAGE)
        return Engagement(names, ENGAGED_NO_FREE_HEX)


#: Every profile this app can run, by the name a battle row records.
PROFILES: dict[str, type[BattleProfile]] = {
    TarmarProfile.name: TarmarProfile,
    ClassicProfile.name: ClassicProfile,
}


def for_battle(battle) -> BattleProfile:
    """The adapter for this battle's rules profile.

    Raises:
        ValueError: for a profile this app cannot run — by name, because
            running a battle under the wrong rules is worse than stopping.
    """
    adapter = PROFILES.get(battle.rules_profile)
    if adapter is None:
        raise ValueError(
            f"unknown rules profile {battle.rules_profile!r}: this app can run "
            f"{', '.join(sorted(PROFILES))}"
        )
    return adapter(battle)


def view_of(battle, *, detail_ids: frozenset[int] = frozenset()) -> dict:
    """What this battle's page draws, in the one profile-neutral shape.

    Drawn from :func:`shown_state`: while a person is awaited, the board as
    it stood when the turn stopped for them. A battle still in its lobby has
    no state to draw — the roster rows exist but the snapshot is assembled
    at start — so the answer is an empty arena rather than a loader forced
    to invent one.

    ``detail_ids`` (#302) names the combatants this viewer may see the full
    attributes of — ``battle.access.detail_visible_ids`` is what works that
    out. Omitted, nobody's: this function has no viewer to ask, so the
    default is the answer that cannot leak.
    """
    profile = for_battle(battle)
    state = shown_state(battle)
    if state is None:
        return viewmodel.empty_view(profile.name, turn=battle.turn_number)
    return profile.view(state, detail_ids=detail_ids)


def shown_state(battle) -> Any:
    """The state the battle page shows: the board of the moment it is at.

    While the battle waits on a person, that is the board as it stood when
    the turn stopped for them (:data:`PAUSED_BOARD_KEY`, tarmar-studio #330):
    the figures that acted earlier in the turn where they now stand, which
    is the board the awaited figure's menu was built on. Otherwise, and for
    a pause stored before the board was kept, the saved state. Its event
    counter is the saved state's either way, so a page numbering its log
    from it reads the log's real end.

    The one answer for everything the page draws from a state: the arena
    and roster (:func:`view_of`), and the cast stage beside the menu.

    Args:
        battle: The battle.

    Returns:
        This profile's state; None for a battle still in its lobby, which
        has none.
    """
    if not battle.state_json:
        return None
    board = (battle.pending_input_json or {}).get(PAUSED_BOARD_KEY)
    return for_battle(battle).load(board or battle.state_json)


def figures_on_the_board(battle) -> frozenset[int] | None:
    """The figures standing on the battle's board, by ``BattleCombatant`` pk.

    The one answer to whether a figure is in the fight (tarmar-studio #412,
    #414): one that surrendered or was withdrawn has left the board and its
    row stays, so a battle's rows are not its figures. Read off the saved
    state, as :meth:`BattleProfile.holds` reads it; a fallen figure still
    lies on the board.

    Args:
        battle: The battle.

    Returns:
        The pks; None for a battle still in its lobby, which has no board.
    """
    if not battle.state_json:
        return None
    profile = for_battle(battle)
    return frozenset(profile.figure_vitals(profile.load(battle.state_json)))


def stands_on_the_board(on_the_board: frozenset[int] | None, figure_pk: int) -> bool:
    """Whether a figure counts as present, given :func:`figures_on_the_board`.

    Every figure does in a lobby (``on_the_board`` None), which has no board
    yet and where every seat may still be changed; once the fight has one,
    only the figures standing on it (tarmar-studio #412, #414).

    Args:
        on_the_board: What :func:`figures_on_the_board` answered for the
            figure's battle.
        figure_pk: The figure's ``BattleCombatant`` pk.
    """
    return on_the_board is None or figure_pk in on_the_board


def tarmar_engine_profile() -> EngineTarmarProfile:
    """The engine's Tarmar profile, carrying the loaded canon's magic rules.

    The one place a Tarmar turn's engine profile is built (issue #960): the
    casting success tiers, Push and Channel run on the numbers
    :func:`battle.magic_rules.magic_rules` reads from the canon, and on
    nothing a player or a Game Master sends.

    Raises:
        battle.magic_rules.MagicRulesError: The canon's file is missing or
            malformed (the system check reports the same at startup).
    """
    return EngineTarmarProfile(magic=magic_rules())


def decider(battle, *, every_target: bool = False) -> Callable[[Any, Any], Decision]:
    """This battle's AI: :func:`decider_for` its rules profile."""
    return decider_for(battle.rules_profile, every_target=every_target)


def decider_for(
    profile_name: str, *, every_target: bool = False
) -> Callable[[Any, Any], Decision]:
    """A rules profile's AI: the profile's own policy, in one Decision shape.

    A Tarmar menu is built with the same magic rules the turn runs on
    (:func:`tarmar_engine_profile`): the engine refuses a cast past the caster's
    Channel, so a menu built without them could offer one it will not run,
    and only with them does a cast gain the pushed variants a player may pick.
    It takes up no weapon used mounted only (:mod:`battle.mounted_only`).

    Args:
        profile_name: The rules profile that decides.
        every_target: For a seated player's menu (#775,
            :func:`battle.turn_menu.player_menu`): the Tarmar engine
            offers each aimed option at every enemy it may be aimed at, its
            own choice unchanged among them (tarmar-engine #21). The classic
            policy takes no such keyword; its menu already names its own
            targets, so a classic battle's decider is the same either way.
    """
    if profile_name == CLASSIC_PROFILE:
        from tarmar_engine.classic import policy as classic_policy

        return classic_policy.choose_option
    return functools.partial(
        mounted_only.choose_option,
        magic=tarmar_engine_profile().magic,
        every_target=every_target,
    )
