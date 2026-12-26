"""Keep a weapon used mounted only out of a hand on the board (#372).

Spencer ruled on 2026-12-15 that the Cavalry Lance can't be taken in hand on
foot, and the board has no mounts. Every way a weapon reaches a hand in a
Tarmar battle is held to that here, for the figures a person plays and for the
AI's alike:

* **in a turn**, by READY WEAPON, CHANGE WEAPON and PICK UP WEAPON. The engine
  picks the weapon each takes up and knows none as mounted only, so it is
  shown none: neither while a figure decides (:func:`choose_option`) nor while
  its option is played (:class:`OnFootRunner`). It takes the best of the rest.
  DRAW DAGGER takes only a dagger.
* **as a battle starts or is restarted**, from a figure saved before the
  ruling (:func:`put_down`). A figure seated since is dealt none
  (``characters.equipment.barred_on_foot``).

A Game Master may rule otherwise. On the sheet he readies the weapon, and the
figure is seated with it in hand. In a turn, an option that could take up
nothing else is on a person's menu and names the weapon
(:func:`barred_weapon`); only he may choose it
(``battle.services.record_player_action``; on the adventure dashboard, whose
workbench is his alone, any option resolved is his choice), and the runner then
lets the figure have it (:meth:`OnFootRunner.allow_as_chosen`). A weapon already
in hand in a battle under way stays there: the board doesn't say who put it
there.

Classic has no such weapon, so no turn of a classic battle comes here. A classic
lobby's figures do, as it starts: they are the studio's own until they cross.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager, nullcontext
from typing import Any

from tarmar_engine import actions, weapons
from tarmar_engine.engine import TurnRunner
from tarmar_engine.policy import Decision, best_weapon, weapons_in_reach
from tarmar_engine.state import (
    BattleState,
    CombatantState,
    WeaponState,
    bare_handed_damage,
)

from characters.equipment import is_mounted_only, is_two_handed

from . import policy

_READY, _CHANGE, _PICK_UP = actions.REARM_OPTIONS


def _within_grasp(
    state: BattleState, actor: CombatantState, option: str
) -> list[WeaponState]:
    """The weapons a rearming option chooses among, a mounted-only one too."""
    if option == _READY:
        return weapons.carried_weapons(actor)
    if option == _CHANGE:
        return weapons.carried_hand_weapons(actor)
    if option == _PICK_UP:
        return weapons_in_reach(state, actor)
    return []


def taken_up(
    state: BattleState, actor: CombatantState, letter: str
) -> WeaponState | None:
    """The weapon a rearming option would put in this figure's hand.

    Args:
        state: The board.
        actor: The figure.
        letter: The option's menu letter.

    Returns:
        The engine's own pick of the weapons usable on foot. With none, a
        mounted-only one, which is a Game Master's to allow
        (:func:`barred_weapon`). ``None`` for an option that takes up nothing.
    """
    within = _within_grasp(state, actor, actions.base_option(letter))
    usable = [weapon for weapon in within if not is_mounted_only(weapon.item_id)]
    return best_weapon(actor, usable) or best_weapon(actor, within)


def barred_weapon(state: BattleState, actor: CombatantState, letter: str) -> str:
    """The id of the mounted-only weapon an option would take up, or ""."""
    weapon = taken_up(state, actor, letter)
    return weapon.item_id if weapon and is_mounted_only(weapon.item_id) else ""


@contextmanager
def _out_of_reach(state: BattleState, actor: CombatantState) -> Iterator[None]:
    """Hide every mounted-only weapon ``actor`` could take up from the engine.

    Those it carries and those on the ground. Each goes back in its place
    among the rest, whatever the engine did with them meanwhile.
    """
    carried, lying = actor.spare_weapons, state.ground_weapons
    actor.spare_weapons = [
        spare for spare in carried if not is_mounted_only(spare.item_id)
    ]
    state.ground_weapons = [
        each for each in lying if not is_mounted_only(each.weapon.item_id)
    ]
    shown_carried, shown_lying = list(actor.spare_weapons), list(state.ground_weapons)
    try:
        yield
    finally:
        actor.spare_weapons = _put_back(carried, shown_carried, actor.spare_weapons)
        state.ground_weapons = _put_back(lying, shown_lying, state.ground_weapons)


def _put_back[Thing](
    whole: list[Thing], shown: list[Thing], now: list[Thing]
) -> list[Thing]:
    """``now`` with what ``shown`` left out of ``whole`` back in its place.

    Compared as objects: two weapons of a kind are equal.
    """
    shown_ids = {id(thing) for thing in shown}
    kept_ids = {id(thing) for thing in now}
    return [
        thing for thing in whole if id(thing) not in shown_ids or id(thing) in kept_ids
    ] + [thing for thing in now if id(thing) not in shown_ids]


def choose_option(
    state: BattleState, actor: CombatantState, *, every_target: bool, **rules: Any
) -> Decision:
    """The engine's policy, for a figure that takes up no mounted-only weapon.

    Args:
        state: The board.
        actor: The figure deciding.
        every_target: Whether the menu is a person's
            (:func:`battle.profiles.decider_for`). Theirs also holds each
            option that could take up nothing but a mounted-only weapon, after
            the rest and never as the AI's pick, for a Game Master to choose.
        rules: The policy's other keywords.
    """
    with _out_of_reach(state, actor):
        decision = policy.choose_option(
            state, actor, every_target=every_target, **rules
        )
    if not every_target:
        return decision
    barred = {
        option
        for option in actions.REARM_OPTIONS
        if barred_weapon(state, actor, option)
    }
    if not barred:
        return decision
    whole = policy.choose_option(state, actor, every_target=every_target, **rules)
    return Decision(
        chosen=decision.chosen,
        candidates=[
            *decision.candidates,
            *(
                candidate
                for candidate in whole.candidates
                if actions.base_option(candidate.letter) in barred
            ),
        ],
    )


class OnFootRunner(TurnRunner):
    """The engine's turn, with no mounted-only weapon taken up by itself.

    The engine picks the weapon again as it plays the option, after others
    have acted, so the weapon chosen may be gone by then. A figure is given a
    mounted-only one only where its chosen option named it
    (``battle.turn_menu.DescribedCandidate.mounted_only_weapon``), which only a
    Game Master may choose (:meth:`allow_as_chosen`).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._allowed: set[int] = set()

    def run(self, choose_option: Callable[[Any, Any], Decision]) -> None:
        """Run the turn, noting each figure a Game Master's choice allows."""

        def choose(state: BattleState, combatant: CombatantState) -> Decision:
            decision = choose_option(state, combatant)
            self.allow_as_chosen(combatant, decision.chosen)
            return decision

        super().run(choose)

    def allow_as_chosen(self, combatant: CombatantState, chosen: Any) -> None:
        """Let a figure take up a mounted-only weapon if its option names one.

        :meth:`run` asks this of each option as it is chosen. A caller that
        plays one option by itself, with ``execute_action``, asks it first
        (``expeditions.table.play``).

        Args:
            combatant: The figure.
            chosen: The option it takes, as the menu described it before
                anything was played.
        """
        if getattr(chosen, "mounted_only_weapon", ""):
            self._allowed.add(combatant.combatant_id)

    def _on_foot(self, combatant: CombatantState):
        if combatant.combatant_id in self._allowed:
            return nullcontext()
        return _out_of_reach(self.state, combatant)

    def ready_weapon(self, combatant: CombatantState) -> None:
        """READY WEAPON (e)."""
        with self._on_foot(combatant):
            super().ready_weapon(combatant)

    def change_weapon(self, combatant: CombatantState) -> None:
        """CHANGE WEAPON (m)."""
        with self._on_foot(combatant):
            super().change_weapon(combatant)

    def pick_up_weapon(self, combatant: CombatantState) -> None:
        """PICK UP WEAPON (q)."""
        with self._on_foot(combatant):
            super().pick_up_weapon(combatant)


def _next_in_hand(figure: CombatantState) -> WeaponState:
    """Take what the sheet would put in hand from the figure's spares.

    With a shield carried, the first that leaves it a hand, as
    ``Character.weapon_in_hand_index`` chooses; else the first; with none, bare
    hands.

    Beside a weapon that says it takes both hands, the engine leaves the shield
    out and lets it back in (``CombatantState.shield_counts``), so the shield
    stays as it is. A figure saved before weapons said so (#373) loses its
    shield's bonus for good; that snapshot doesn't say which of its stops and
    DEX penalty are the shield's, so they stay, nor does it name a shield
    without a bonus, so that one isn't chosen for.
    """
    spares = figure.spare_weapons
    if not spares:
        return WeaponState(damage=bare_handed_damage(figure.strength))
    place = next(
        (
            index
            for index, spare in enumerate(spares)
            if figure.has_shield and not is_two_handed(spare.item_id)
        ),
        0,
    )
    chosen = spares.pop(place)
    if is_two_handed(chosen.item_id) and not chosen.two_handed:
        figure.shield_bonus = 0
    return chosen


def put_down(state: BattleState, readied: Collection[int]) -> None:
    """Leave every mounted-only weapon off the board a battle starts on.

    A figure's snapshot is taken as its seat is filled, so one filled before
    the ruling may hold a lance a player readied, in hand or slung. Its figure
    is armed as the sheet would arm it now (:func:`_next_in_hand`).

    Args:
        state: The board, changed in place.
        readied: The ids of the figures whose sheet has a mounted-only weapon
            in hand, which only a Game Master can have put there.
    """
    for figure in state.combatants:
        figure.spare_weapons = [
            spare
            for spare in figure.spare_weapons
            if not is_mounted_only(spare.item_id)
        ]
        if not is_mounted_only(figure.weapon.item_id):
            continue
        if figure.combatant_id in readied:
            continue
        figure.weapon = _next_in_hand(figure)
        figure.weapon_skill_level = figure.weapon_skills.get(figure.weapon.item_id, 0)
