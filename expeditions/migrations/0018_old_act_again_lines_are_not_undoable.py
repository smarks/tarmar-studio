"""Lines of the Game Master's leave to act again, removed with #519, are no
longer offered by Undo.

Such a line was written undoable, and Undo has no handler for its kind any
more, so offering it would fail. Forwards, each line of the removed kind is
marked not undoable; the log still shows it, from its stored message and
lines, and Undo passes over it to the line before. Backwards nothing is
changed: the code before can undo such a line, but which of them were
undoable before cannot be told from one this migration marked, and a line
left not undoable is harmless there.
"""

from django.db import migrations

#: The kind of line the removed leave to act again wrote. Named here only:
#: the code no longer writes or reads it.
REMOVED_KIND = "act_again"


def mark_not_undoable(apps, schema_editor) -> None:
    """Mark every line of the removed kind as one Undo passes over."""
    event = apps.get_model("expeditions", "ExpeditionEvent")
    event.objects.filter(kind=REMOVED_KIND, undoable=True).update(undoable=False)


class Migration(migrations.Migration):
    dependencies = [
        ("expeditions", "0017_held_dice_on_the_workbench"),
    ]

    operations = [
        migrations.RunPython(mark_not_undoable, migrations.RunPython.noop),
    ]
