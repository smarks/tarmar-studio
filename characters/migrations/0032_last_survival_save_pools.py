"""The pools of the last survival save become a field (issue #228).

Before this, ``services.survival_save_refusal`` found the pools a
character's last survival save was rolled against by reading the history for
the newest entry under the field ``survival save``, whose old value is those
pools. The history keeps only its newest ``MAX_HISTORY_ENTRIES`` (50)
entries, so after 50 other changes to the sheet the save's entry was gone and
a player could roll the save again on the same wounds. This adds
``last_survival_save_pools``, which ``services.apply_survival_save`` now
writes, and sets it for every existing character from its history with the
reader the code used until now, frozen here as it stood. So no character
that is held to its save today stops being held.

Going back removes the column, but first writes an entry back into the
history of each character whose history no longer shows the save it records
(``history_from_records``), so the code before this migration still finds
it. The entry is appended as the newest, the one that reader reads.

A deploy runs this while the old code still serves, so a save rolled in that
gap writes only the history entry and not the field. Deploys wait for an idle
site, so that risk is accepted rather than fixed, as for migration 0031.
"""

from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.utils import timezone

#: The history field a survival save is kept under
#: (``services.SURVIVAL_SAVE_FIELD`` as of #228).
SURVIVAL_SAVE_FIELD = "survival save"

#: How many history entries a character keeps (``characters.models``).
MAX_HISTORY_ENTRIES = 50

#: The new value of a history entry written back when this is reversed.
#: Frozen here, not read from the wording files: a migration must write the
#: same entry whenever it runs.
RESTORED_SAVE_NOTE = (
    "from the record, after the history's cap had dropped the survival save"
)

#: Whom a written-back entry names.
RESTORED_BY = "system"


def last_save_against(history: object) -> str:
    """The pools the newest ``survival save`` entry was rolled against, or ""."""
    if not isinstance(history, list):
        return ""
    for entry in reversed(history):
        if isinstance(entry, dict) and entry.get("field") == SURVIVAL_SAVE_FIELD:
            return str(entry.get("old") or "")
    return ""


def record_from_histories(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None
) -> None:
    """Set the field on every character whose history holds a save."""
    character_model = apps.get_model("characters", "Character")
    changed = []
    for character in character_model.objects.only("history").iterator():
        pools = last_save_against(character.history)
        if not pools:
            continue
        character.last_survival_save_pools = pools
        changed.append(character)
    character_model.objects.bulk_update(
        changed, ["last_survival_save_pools"], batch_size=500
    )


def history_from_records(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None
) -> None:
    """Write back the save a capped history lost, before the field goes."""
    character_model = apps.get_model("characters", "Character")
    changed = []
    held = character_model.objects.exclude(last_survival_save_pools="").only(
        "history", "last_survival_save_pools"
    )
    for character in held.iterator():
        pools = character.last_survival_save_pools
        if last_save_against(character.history) == pools:
            continue
        history = list(character.history or [])
        history.append(
            {
                "ts": timezone.now().isoformat(),
                "field": SURVIVAL_SAVE_FIELD,
                "old": pools,
                "new": RESTORED_SAVE_NOTE,
                "by": RESTORED_BY,
            }
        )
        character.history = history[-MAX_HISTORY_ENTRIES:]
        changed.append(character)
    character_model.objects.bulk_update(changed, ["history"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("characters", "0031_dice_log_cap_and_roll_records"),
    ]

    operations = [
        migrations.AddField(
            model_name="character",
            name="last_survival_save_pools",
            field=models.TextField(blank=True, db_default="", default=""),
        ),
        migrations.RunPython(record_from_histories, history_from_records),
    ]
