"""The part of an act-endpoint body that names the pause it answers."""

from typing import Any

from battle.services import MENU_TOKEN_KEY


def pause_answered(pending: dict[str, Any]) -> dict[str, Any]:
    """The figure, turn and menu a choice on ``pending`` names, as battle.js
    sends them (#644, #215 review).

    The menu token goes only when the pause carries one: a pause stored
    before the token existed is held to the figure and turn alone.

    Args:
        pending: The battle's ``pending_input_json``.

    Returns:
        ``combatant_id`` and ``turn``, and the menu token when there is one.
    """
    body = {"combatant_id": pending["combatant_id"], "turn": pending["turn"]}
    if MENU_TOKEN_KEY in pending:
        body[MENU_TOKEN_KEY] = pending[MENU_TOKEN_KEY]
    return body
