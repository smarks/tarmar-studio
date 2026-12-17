"""What a player is asked when their figure may force a retreat (#385).

special-combat-situations.md, Forced Retreat: a figure that hurt an enemy and
came through the turn unhurt may push that enemy back a hex, in any direction,
and follow or stand still. The engine asks its retreat chooser as the turn
ends (``tarmar_engine.engine.RetreatChooser``). For a figure a person plays,
the turn pauses there as it does for their action: the answers are a menu of
:class:`~battle.turn_menu.DescribedCandidate` like any other, so the page, the
menu's token and the act endpoint treat an answer as they treat an action.

The answer is stored beside the figure's action for the same turn, under a key
of its own (:func:`push_key`), and the resumed turn replays both.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tarmar_engine import policy
from tarmar_engine.policy import RetreatChoice
from tarmar_engine.state import BattleState, CombatantState

from . import profiles
from .turn_menu import (
    LET_BE,
    PUSH_AND_FOLLOW,
    PUSH_AND_STAND,
    PUSH_OPTIONS,
    DescribedCandidate,
)
from .wording import words

#: What sets a push's stored answer apart from the figure's action.
_PUSH_KEY_ENDING = ":push"


def push_key(combatant_id: int | str) -> str:
    """The key a figure's answer about its push is stored under."""
    return f"{combatant_id}{_PUSH_KEY_ENDING}"


def figure_of(choice_key: str) -> int:
    """The figure a stored choice belongs to, its action or its push."""
    return int(choice_key.removesuffix(_PUSH_KEY_ENDING))


def without_figure(choices: Mapping[str, Any], combatant_id: int) -> dict[str, Any]:
    """The stored choices less everything one figure chose this turn."""
    return {
        key: choice for key, choice in choices.items() if figure_of(key) != combatant_id
    }


def asks_about_a_push(candidates: Sequence[dict]) -> bool:
    """Is this stored menu about a push, and not an action?"""
    return any(candidate.get("letter") in PUSH_OPTIONS for candidate in candidates)


def push_menu(
    state: BattleState,
    pusher: CombatantState,
    victim: CombatantState,
    hexes: list[tuple[int, int]],
    may_follow: list[tuple[int, int]],
) -> list[DescribedCandidate]:
    """The answers open to a pusher: push and follow, push and stand still,
    or let the enemy be, each saying what it does and the AI's own marked.

    Args:
        state: The board as the turn ends.
        pusher: The figure a person plays.
        victim: The enemy it may push back.
        hexes: Where the enemy may go, the engine's own order, straight back
            first; empty for an enemy with nowhere to go, who must save or
            fall.
        may_follow: Those of ``hexes`` the pusher may follow a push to.
    """
    said = words().push
    advice = policy.choose_retreat(state, pusher, victim, hexes, may_follow)
    in_close = victim.combatant_id in pusher.hth_with

    def option(
        letter: str, name: str, plain: str, cells: list[tuple[int, int]], taken: bool
    ) -> DescribedCandidate:
        return DescribedCandidate(
            letter=letter,
            name=name,
            score=float(taken),
            rationale=said.ai_rule,
            target_id=victim.combatant_id,
            ai_choice=taken,
            plain=plain,
            target_name=victim.name,
            described=True,
            destinations=tuple(cells),
            destination_bearings=tuple(
                profiles.tarmar_hex_bearing(victim.position, cell) for cell in cells
            ),
        )

    def pushed(sentence: str, cells: list[tuple[int, int]]) -> str:
        line = sentence.format(
            aimed=victim.name,
            bearing=profiles.tarmar_hex_bearing(victim.position, cells[0]),
        )
        if not in_close:
            return line
        return said.ends_close.format(line=line, aimed=victim.name)

    menu = []
    if may_follow:
        menu.append(
            option(
                PUSH_AND_FOLLOW,
                said.follow_name,
                pushed(said.follow, may_follow),
                may_follow,
                advice.push and advice.advance,
            )
        )
    if hexes:
        menu.append(
            option(
                PUSH_AND_STAND,
                said.stand_name,
                pushed(said.stand, hexes),
                hexes,
                advice.push and not advice.advance,
            )
        )
    else:
        menu.append(
            option(
                PUSH_AND_STAND,
                said.blocked_name,
                said.blocked.format(aimed=victim.name),
                [],
                advice.push,
            )
        )
    menu.append(
        option(
            LET_BE,
            said.let_be_name,
            said.let_be.format(aimed=victim.name),
            [],
            not advice.push,
        )
    )
    return menu


def retreat_choice(
    chosen: DescribedCandidate, destination: Sequence[int] | None
) -> RetreatChoice | None:
    """The engine's answer for the option a player took, or ``None`` when the
    hex they picked is not one of that option's.

    With no hex picked the enemy goes to the option's first, the one its line
    names.

    Args:
        chosen: The option, off the menu the replayed turn built.
        destination: The hex picked for it, or ``None``.
    """
    if chosen.letter == LET_BE:
        return RetreatChoice(destination=None, advance=False, push=False)
    if destination is not None:
        cell = (int(destination[0]), int(destination[1]))
        if cell not in chosen.destinations:
            return None
    else:
        cell = chosen.destinations[0] if chosen.destinations else None
    return RetreatChoice(destination=cell, advance=chosen.letter == PUSH_AND_FOLLOW)
