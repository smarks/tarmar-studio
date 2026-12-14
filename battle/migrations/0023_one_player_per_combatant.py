"""Give every combatant its own mode: the battle's, where it followed it (#337).

A combatant's ``control_mode`` was ``automatic``, ``manual``, or empty to
follow its battle's ``control_mode``. Spencer's play-test of 2026-12-11 ruled
the battle-wide level out: every combatant has one designated player, a
person or the AI. So each row that followed its battle takes the battle's
mode, which is the mode it was playing under, and the field stops allowing
the empty value.

A draft's roster lines now say who plays each (``"plays"``). A draft made
manual before this change meant its fighters and beasts to be played by hand,
so each such line that names nobody is given to whoever runs the battle; a
saved character's line keeps its default, its owner where the maker may name
the owner.

``Battle.control_mode`` and ``BattleDraft.control_mode`` stay as columns for
this release: production deploys blue/green against one database, so the old
release still writes them, and an empty row it writes meanwhile, while the
new one starts; ``battle.control.effective_mode`` reads the battle's mode
behind such a row. A later migration re-runs this fill and drops them.

The values below are this migration's own, as they stood on its day.
"""

from django.db import migrations, models

#: The two modes a battle could hold, and so the two a row can take from it.
MODES = ("automatic", "manual")
#: What a row held when it followed its battle.
FOLLOWS_THE_BATTLE = ""
#: A draft's mode that meant its figures were played by hand.
MANUAL = "manual"
#: A roster line's key for who plays it, and its value for the runner.
PLAYS_KEY = "plays"
PLAYS_RUNNER = "runner"
#: The roster lines whose player a manual draft meant to be its runner: the
#: generated fighters and the beasts, chosen or drawn.
RUNNERS_LINES = ("fighter", "beast", "random_beast")


def take_the_battles_mode(apps, schema_editor) -> None:
    """Write each following row's battle mode onto the row itself."""
    combatant_model = apps.get_model("battle", "BattleCombatant")
    for mode in MODES:
        combatant_model.objects.filter(
            control_mode=FOLLOWS_THE_BATTLE, battle__control_mode=mode
        ).update(control_mode=mode)


def give_manual_drafts_lines_to_their_runner(apps, schema_editor) -> None:
    """Name the runner on each unnamed fighter and beast of a manual draft.

    A roster that is not a list, and an entry that is not a dict, are left as
    they are, as migration 0016 leaves them: this step only names players.
    """
    draft_model = apps.get_model("battle", "BattleDraft")
    for draft in draft_model.objects.filter(control_mode=MANUAL):
        if not isinstance(draft.roster_json, list):
            continue
        roster = [
            {**entry, PLAYS_KEY: PLAYS_RUNNER}
            if isinstance(entry, dict)
            and entry.get("kind") in RUNNERS_LINES
            and not entry.get(PLAYS_KEY)
            else entry
            for entry in draft.roster_json
        ]
        if roster != draft.roster_json:
            draft.roster_json = roster
            draft.save(update_fields=["roster_json"])


class Migration(migrations.Migration):
    dependencies = [
        ("battle", "0022_setup_seats_its_maker"),
    ]

    operations = [
        # The reverse leaves the modes written: the code before this change
        # reads an explicit mode as an override, so each row plays as it did,
        # and it cannot tell a mode this step wrote from one somebody chose.
        migrations.RunPython(take_the_battles_mode, migrations.RunPython.noop),
        # The reverse leaves the names written: the code before this change
        # reads no line's player, so they change nothing it does.
        migrations.RunPython(
            give_manual_drafts_lines_to_their_runner, migrations.RunPython.noop
        ),
        migrations.AlterField(
            model_name="battlecombatant",
            name="control_mode",
            field=models.CharField(
                choices=[
                    ("automatic", "Automatic — the AI plays it"),
                    ("manual", "Manual — its owner plays it"),
                ],
                default="automatic",
                max_length=10,
            ),
        ),
    ]
