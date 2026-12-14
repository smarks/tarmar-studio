"""A battle whose every figure a person plays, for tests (#337).

Before #337 a test asked for this with ``create_battle(control_mode=MANUAL)``,
a battle-wide default every figure followed. Every figure now has its own
player, so the same battle is asked for figure by figure: each generated
fighter, beast and saved character on the roster is played by hand, which
leaves the unseated ones to whoever runs the battle.
"""

from battle.models import Battle
from battle.services import DEFAULT_COMBATANTS, create_battle


def create_battle_played_by_hand(user, **arguments) -> Battle:
    """:func:`battle.services.create_battle`, every figure played by hand.

    Args:
        user: The battle's maker, as ``create_battle`` takes it.
        **arguments: ``create_battle``'s keyword arguments, without the
            manual lists this fills in.

    Returns:
        The battle.
    """
    count = arguments.get("count", DEFAULT_COMBATANTS)
    beasts = (
        len(arguments.get("beast_slugs", ()))
        + arguments.get("beast_count", 0)
        + len(arguments.get("random_beast_specs", ()))
    )
    return create_battle(
        user,
        manual_fighter_slots=tuple(range(count)),
        manual_beast_slots=tuple(range(beasts)),
        manual_character_ids=tuple(arguments.get("character_ids", ())),
        **arguments,
    )
