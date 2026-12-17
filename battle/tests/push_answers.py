"""Answering the push a turn ends with, for a test about something else (#385)."""

from __future__ import annotations

from battle import push_menu
from battle.models import Battle, BattleEvent
from battle.services import record_player_action


def past_pushes(battle: Battle, user) -> tuple[Battle, list[BattleEvent]]:
    """The battle once the AI has answered each push it now asks about.

    A turn whose figures have all chosen may still stop for a manual one that
    can push an enemy back. An action still to be chosen is left unanswered.

    Args:
        battle: The battle, as a choice left it.
        user: Someone who may act for the figures asked.

    Returns:
        The battle, and the events its last resumed turn committed.
    """
    events: list[BattleEvent] = []
    while battle.pending_input_json and push_menu.asks_about_a_push(
        battle.pending_input_json["candidates"]
    ):
        battle, events = record_player_action(
            battle.pk,
            user,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter="",
            as_ai=True,
        )
    return battle, events
