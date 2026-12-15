"""Put down every Cavalry Lance a player readied before #372.

Spencer ruled on 2026-12-15 that a weapon used mounted only can't be taken in
hand on foot, unless a Game Master says so. From this release only a Game
Master can ready one, so a lance marked as in hand is read as his ruling
(``characters.equipment.barred_on_foot``). Before it, any player could ready
one, and the record does not say who did. Each is put down here, and a Game
Master who wants one in hand readies it again. Only that mark changes: the
lance stays among the character's equipment, and nothing else on the record is
written. It prints the ids of the characters it changed, when it changed any.

The item's id is written here rather than read from the canon: a migration is
a record of one change, and must do the same thing whenever it runs.
"""

from django.db import migrations

CAVALRY_LANCE = "cavalry_lance"


def put_lances_down(apps, schema_editor) -> None:
    """Forward: no stored Cavalry Lance is in hand."""
    character_model = apps.get_model("characters", "Character")
    changed = []
    for character in character_model.objects.only("equipment").iterator():
        lances = [
            item
            for item in character.equipment or []
            if isinstance(item, dict)
            and item.get("item_id") == CAVALRY_LANCE
            and item.get("equipped")
        ]
        for lance in lances:
            lance["equipped"] = False
        if lances:
            changed.append(character)
    character_model.objects.bulk_update(changed, ["equipment"])
    # Quiet when nothing changed, as on every test database and gate run. Ids
    # and no names: a deploy's output is kept in logs.
    if changed:
        ids = ", ".join(str(character.pk) for character in changed)
        print(f"  Put down the Cavalry Lance of character ids: {ids}.")


class Migration(migrations.Migration):
    dependencies = [("characters", "0033_consult_dm_origin")]

    operations = [
        # Which were in hand is not recorded, so going back changes nothing.
        migrations.RunPython(put_lances_down, migrations.RunPython.noop),
    ]
