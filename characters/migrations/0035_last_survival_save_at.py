"""Keep when each character's last survival save was made (tarmar-studio #561).

The adventure dashboard asks each dying character for one survival save a turn
or a day, and reads this to tell who has made theirs. A save already on record
has no time, and a character who made one must not be asked again for it, since
a save can kill. So each is taken to have been made as this runs: its character
owes the next at the next turn, day or change of the pools.

Going back drops the column, and there is nothing else to put back.
"""

from django.db import migrations, models
from django.utils import timezone


def time_the_saves_on_record(apps, schema_editor) -> None:
    """Give every save on record with no time the time this runs."""
    character_model = apps.get_model("characters", "Character")
    character_model.objects.filter(last_survival_save_at__isnull=True).exclude(
        last_survival_save_pools=""
    ).update(last_survival_save_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [
        ("characters", "0034_mounted_only_weapons_put_down"),
    ]

    operations = [
        migrations.AddField(
            model_name="character",
            name="last_survival_save_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(time_the_saves_on_record, migrations.RunPython.noop),
    ]
