"""Seat each player in the character they quick-started (#237).

Quick start (#202) put the player's own character on the roster unseated, so
a Game Master who opened the battle read "Manual — played by you" on the
player's card and was treated as the one who plays it. Quick start now seats
the player in that character, as a lobby claim does
(``battle.services.create_battle``'s ``seated_character_ids``). This brings
the quick-start battles still under way across the deploy the same way.

A battle does not record that it came from a quick start, so one is known by
what quick start makes and nothing else makes by default: a battle a player
made that writes to no record, with exactly two figures, the maker's own
saved character played by hand with nobody in its seat and one catalog beast,
under the name quick start gave it. A battle the player has renamed since,
or whose character has been renamed, is not recognised and is left as it is.
A full setup of the same shape under that exact name would be seated too,
which gives its maker the same answers and names them on a Game Master's
view. Finished battles are left as they were fought.
"""

from django.db import migrations

#: The battle states over: nothing more happens on these boards.
TERMINAL_STATUSES = ("finished", "stalemate")

#: The name quick start gave a battle when this deployed
#: (``config/battle-rulings.toml``, ``[quick_start] battle_name``), frozen
#: here, as a migration must be.
QUICK_START_NAME = "{character} against {beast}"

#: ``Battle.name``'s length, which quick start cut the name to.
BATTLE_NAME_LENGTH = 100

#: ``battle.control.MANUAL``.
MANUAL = "manual"


def quick_start_figures(apps, *, seated: bool):
    """The player's figure in each unfinished quick-start battle.

    Known by what quick start makes (see the module's docstring): its maker's
    own character, played by hand, against one beast, under the name quick
    start gave the battle.

    Args:
        apps: The migration's app registry.
        seated: Whether to yield the figures their maker sits in (for the
            reverse) or those nobody sits in (for the forward step).

    Yields:
        Each matching ``BattleCombatant``.
    """
    battle_model = apps.get_model("battle", "Battle")
    candidates = battle_model.objects.filter(
        created_by__isnull=False,
        writes_to_records=False,
        foes_belong_to_game_master=False,
    ).exclude(status__in=(*TERMINAL_STATUSES, "lobby"))
    for battle in candidates:
        figures = list(battle.combatants.select_related("character", "beast"))
        characters = [figure for figure in figures if figure.character_id]
        beasts = [figure for figure in figures if figure.beast_id]
        if len(figures) != 2 or len(characters) != 1 or len(beasts) != 1:
            continue
        (figure,) = characters
        (beast,) = beasts
        held_as_wanted = figure.player_id == (battle.created_by_id if seated else None)
        own_figure = (
            figure.character.user_id == battle.created_by_id
            and held_as_wanted
            and not figure.guest_key
            and not figure.is_open_seat
            and figure.control_mode == MANUAL
        )
        name = QUICK_START_NAME.format(
            character=figure.character.name, beast=beast.beast.name
        )[:BATTLE_NAME_LENGTH]
        if own_figure and battle.name == name:
            yield figure


def seat_quick_start_players(apps, schema_editor) -> None:
    """Seat the maker in the character of each unfinished quick-start battle."""
    for figure in quick_start_figures(apps, seated=False):
        figure.player_id = figure.battle.created_by_id
        figure.save(update_fields=["player"])


def unseat_quick_start_players(apps, schema_editor) -> None:
    """Reverse: leave each quick-start character unseated, as the code before
    this change did. It runs only with that code rolled back, which seats
    nobody, and every figure the shape matches is one it would have left
    unseated."""
    for figure in quick_start_figures(apps, seated=True):
        figure.player_id = None
        figure.save(update_fields=["player"])


class Migration(migrations.Migration):
    dependencies = [
        ("battle", "0020_battle_workings_granted"),
    ]

    operations = [
        migrations.RunPython(seat_quick_start_players, unseat_quick_start_players),
    ]
