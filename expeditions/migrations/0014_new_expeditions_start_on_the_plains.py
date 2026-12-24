"""Every expedition is out in a terrain: new ones start on the plains (#490).

An expedition with no terrain checked none of the days added to it, and the
days panel said so only in a line of the log: Spencer added 36 days to one
in play before he saw it. A day may no longer be added to an expedition with
no terrain, so a new expedition starts on the plains, and every expedition
already written with no terrain is put on the plains here.

Production deploys blue/green against one database, so the release before
this one still serves while the new one starts, and it names the column on
every insert with its own default of blank: an expedition it starts
meanwhile has no terrain, whatever the column's default. The new release
refuses a day to it until a terrain is set, and says so beside "+1 day". A
later migration runs this fill again, once no release that writes blank
serves.

Run backwards, the field's default goes back to blank and the terrains
written here stay: the plains is a terrain the code before this reads like
any other, and an expedition the Game Master had put on the plains himself
cannot be told apart from one this put there, so blanking them all would
take a terrain he chose.

The values below are this migration's own, as they stood on its day.
"""

from django.db import migrations, models

#: What an expedition with no terrain held, and the terrain it is put on.
NO_TERRAIN = ""
PLAINS = "plains"


def onto_the_plains(apps, schema_editor) -> None:
    """Put every expedition with no terrain on the plains."""
    expedition = apps.get_model("expeditions", "Expedition")
    expedition.objects.filter(terrain=NO_TERRAIN).update(terrain=PLAINS)


class Migration(migrations.Migration):
    dependencies = [
        ("expeditions", "0013_dice_held_and_the_table_they_were_thrown_against"),
    ]

    operations = [
        migrations.AlterField(
            model_name="expedition",
            name="terrain",
            field=models.CharField(
                blank=True, db_default=PLAINS, default=PLAINS, max_length=20
            ),
        ),
        migrations.RunPython(onto_the_plains, migrations.RunPython.noop),
    ]
