"""The origin "Consult GM" is renamed "Consult DM" (issue #234).

Both shipping canons renamed the location table's last row on 2026-12-03,
after the human role was settled as "DM" (informal) or "Game Master" (formal)
in issue #198, so one sheet no longer shows "Consult GM" for the origin next
to "Consult DM" for a Rich character's coin. The row's label is stored data:
a character who rolled 100 on origin holds it in ``Character.location``, and
a Games Master session's character in progress holds it in
``GMSession.character_draft["location"]``. Both are moved to the new label
here, and back on reversal.

The labels are written here rather than read from the canon: a migration is a
record of one change, and must do the same thing whenever it runs. A file
exported before the rename still imports, through the row's ``former_labels``
in the canon (``characters.import_service``).

Left as written: the dice log's lines ("Location: d100=100 -> Consult GM")
and the history's entries, which record what was rolled and changed in the
words of the day, as the Game Masters' hand edits and review snapshots do.
"""

from django.db import migrations

OLD_LABEL = "Consult GM"
NEW_LABEL = "Consult DM"
#: The draft's key for the origin, the ``Character`` field it is saved to.
LOCATION_KEY = "location"


def _relabel(apps, old_label: str, new_label: str) -> None:
    """Move every stored origin of ``old_label`` to ``new_label``."""
    character_model = apps.get_model("characters", "Character")
    character_model.objects.filter(location=old_label).update(location=new_label)

    session_model = apps.get_model("gm", "GMSession")
    renamed_sessions = []
    for session in session_model.objects.only("character_draft").iterator():
        draft = session.character_draft
        if isinstance(draft, dict) and draft.get(LOCATION_KEY) == old_label:
            session.character_draft = {**draft, LOCATION_KEY: new_label}
            renamed_sessions.append(session)
    session_model.objects.bulk_update(renamed_sessions, ["character_draft"])


def rename_origin(apps, schema_editor) -> None:
    """Forward: "Consult GM" becomes "Consult DM"."""
    _relabel(apps, OLD_LABEL, NEW_LABEL)


def restore_origin(apps, schema_editor) -> None:
    """Reverse: "Consult DM" becomes "Consult GM" again."""
    _relabel(apps, NEW_LABEL, OLD_LABEL)


class Migration(migrations.Migration):
    dependencies = [
        ("characters", "0032_last_survival_save_pools"),
        ("gm", "0025_mode_choices_from_role_names"),
    ]

    operations = [migrations.RunPython(rename_origin, restore_origin)]
