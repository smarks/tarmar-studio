"""How a decision reads in the battle log (tarmar-studio #205).

The engine writes each figure's decision as the AI's working: "Forecast —
Ulfa chooses ATTACK (j): Strike Ravan: Saber at 1 hex, d20 +3 vs TN 15 —
P(hit) 0.450 (9 of 20 faces) x 5.350 expected damage ... = 2.408". That
message stays the event's own, stored as the engine wrote it, and the Games
Master's battle report reads it so. What a reader of the battle page sees
first is a line of play built here from the decision's payload, in the
configured words (``config/battle-rulings.toml``'s ``[battle_log]``): who
chose, the option's name as the turn menu shows it, and whom it is aimed at.
The working sits behind the AI's scoring switch (``battle/_event.html``,
``battle.js``'s ``SCORING_PREFERENCE_KEY``), off until a reader asks.

The figure aimed at is named as its roster row is named now: the payload
carries only its id. The deciding figure is named as the engine named it,
the event's ``actor``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .models import BattleCombatant, BattleEvent
from .wording import words

#: The event type of a figure's decision, as both rules profiles write it.
DECISION_EVENT = "decision"

#: The decision payload's key for the option chosen, and the chosen option's
#: keys this module reads (``tarmar_engine.policy.Candidate.to_payload``).
CHOSEN_KEY = "chosen"
OPTION_NAME_KEY = "name"
TARGET_ID_KEY = "target_id"


def decision_play_line(
    actor: str, chosen: Mapping[str, object], names: Mapping[int, str]
) -> str:
    """The line a decision reads as in play.

    Args:
        actor: The deciding figure's name, as the event names it.
        chosen: The decision payload's chosen option.
        names: The battle's figures' names by ``BattleCombatant`` pk.

    Returns:
        "Ulfa chooses ATTACK against Ravan", or without its target where the
        option names none, or one this battle does not hold.
    """
    said = words().battle_log
    option = str(chosen.get(OPTION_NAME_KEY) or "")
    target_id = chosen.get(TARGET_ID_KEY)
    target = names.get(target_id) if isinstance(target_id, int) else None
    if target is None:
        return said.decision.format(name=actor, option=option)
    return said.decision_aimed.format(name=actor, option=option, target=target)


def with_play_lines(events: Sequence[BattleEvent]) -> Sequence[BattleEvent]:
    """Give each decision among ``events`` its ``play_line``, for the log.

    The names of the figures aimed at are read once, from the battle of the
    first decision: every caller hands over one battle's events.

    Args:
        events: One battle's events, in log order.

    Returns:
        ``events``, each decision carrying ``play_line``.
    """
    decisions = [event for event in events if event.event_type == DECISION_EVENT]
    if not decisions:
        return events
    names = dict(
        BattleCombatant.objects.filter(battle_id=decisions[0].battle_id).values_list(
            "pk", "display_name"
        )
    )
    for event in decisions:
        event.play_line = decision_play_line(
            event.actor, (event.payload or {}).get(CHOSEN_KEY) or {}, names
        )
    return events
