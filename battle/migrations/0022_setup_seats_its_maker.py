"""Seat each battle's maker in their own characters on its roster (#252).

A battle built through the full setup put its maker's own characters on the
roster unseated, so a Game Master who opened it read "Manual — played by you"
on the maker's card and was treated as the one who plays it. Spencer's ruling
of 2026-12-08: the maker's own characters are seated to the maker, and the
battle keeps the control mode the maker chose. The setup now seats them
(``battle.services.makers_own_character_ids``); this brings the battles
still under way across the deploy the same way.

A figure is seated here when it is a saved character picked onto the roster
(``is_saved_character``; not a lobby seat, and not a generated fighter, which
the setup also saves as a character of the maker's but which is nobody's to
sit in) whose owner made the battle, nobody sits in it, and the battle is
not over and did not come from a Games Master session, whose fight seats its
party itself (#853).

A session fight is recognised only through ``GMSession.battle``, which the
session's next ``/fight`` points at the new battle. An earlier fight it no
longer points at is no exception to worry about: a session fight's party is
seated to its owners from the start (#853), so its maker's characters are
already held and the filter's "nobody sits in it" passes over them; and a
fight a session no longer points at is over or abandoned in any case, since
``/fight`` is refused while one is under way. Nothing else about the figure changes: its control
mode stays as it is, so a battle under automatic control still has the AI
play it. Every path that seats a character seats its owner or a Game Master
standing in, and none empties a roster character's seat, so an unseated
maker's character is one the setup left unseated, never one somebody chose
to leave empty. Finished battles are left as they were fought.
"""

from django.db import migrations
from django.db.models import F

#: The battle states over: nothing more happens on these boards.
TERMINAL_STATUSES = ("finished", "stalemate")


def unseated_makers_figures(apps):
    """Each unseated roster character its battle's maker owns, under way.

    Args:
        apps: The migration's app registry.

    Returns:
        A queryset of the ``BattleCombatant`` rows to seat.
    """
    combatant_model = apps.get_model("battle", "BattleCombatant")
    session_model = apps.get_model("gm", "GMSession")
    session_battles = session_model.objects.filter(battle__isnull=False).values(
        "battle_id"
    )
    return (
        combatant_model.objects.filter(
            character__isnull=False,
            # A picked character, never a generated fighter: the setup saves
            # each of those as a Character of the maker's too.
            is_saved_character=True,
            character__user_id=F("battle__created_by_id"),
            player__isnull=True,
            guest_key="",
            is_open_seat=False,
            battle__created_by__isnull=False,
        )
        .exclude(battle__status__in=TERMINAL_STATUSES)
        .exclude(battle_id__in=session_battles)
    )


def seat_makers(apps, schema_editor) -> None:
    """Seat each battle's maker in their own unseated characters."""
    for figure in unseated_makers_figures(apps).select_related("battle"):
        figure.player_id = figure.battle.created_by_id
        figure.save(update_fields=["player"])


class Migration(migrations.Migration):
    dependencies = [
        ("battle", "0021_quick_start_seats_its_player"),
        ("gm", "0025_mode_choices_from_role_names"),
    ]

    operations = [
        # The reverse leaves the seats: the code before this change reads a
        # held seat under any control mode (a holder may already hand their
        # figure to the AI or set it to follow the battle), and it cannot tell
        # a seat this step filled from one a player holds by their own hand.
        migrations.RunPython(seat_makers, migrations.RunPython.noop),
    ]
