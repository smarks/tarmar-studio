"""Put down every Cavalry Lance a player readied before #372.

Spencer ruled on 2026-12-15 that a weapon used mounted only can't be taken in
hand on foot, unless a Game Master says so. From this release only a Game
Master can ready one, so a lance marked as in hand is read as his ruling
(``characters.equipment.barred_on_foot``). Before it, any player could ready
one, and the record does not say who did. Each is put down here, and a Game
Master who wants one in hand readies it again. Only that mark changes: the
lance stays among the character's equipment, and nothing else on the record is
written. It prints the ids of the characters it changed, when it changed any.

Players go on using the release before while this runs. So each character is
read again and written by itself, under the lock the sheet's own edits take,
and an edit made meanwhile is kept. A lance readied on that release after its
character was passed stays in hand: accepted, since it lasts only the minutes
both releases run (coordinator's ruling on #372).

The item's id is written here rather than read from the canon: a migration is
a record of one change, and must do the same thing whenever it runs.
"""

from django.db import migrations, transaction

CAVALRY_LANCE = "cavalry_lance"


def lances_in_hand(equipment) -> list[dict]:
    """The Cavalry Lances of an equipment list that are marked as in hand."""
    return [
        item
        for item in equipment or []
        if isinstance(item, dict)
        and item.get("item_id") == CAVALRY_LANCE
        and item.get("equipped")
    ]


def put_lances_down(apps, schema_editor) -> None:
    """Forward: no stored Cavalry Lance is in hand."""
    characters = apps.get_model("characters", "Character").objects.using(
        schema_editor.connection.alias
    )
    with_one_in_hand = [
        pk
        for pk, equipment in characters.values_list("pk", "equipment").iterator()
        if lances_in_hand(equipment)
    ]
    changed = []
    for pk in with_one_in_hand:
        with transaction.atomic(using=schema_editor.connection.alias):
            character = characters.select_for_update().filter(pk=pk).first()
            lances = lances_in_hand(character.equipment) if character else []
            if not lances:
                continue  # deleted or put down since it was read
            for lance in lances:
                lance["equipped"] = False
            # The one column, so the record's last-saved time stays as it was.
            characters.filter(pk=pk).update(equipment=character.equipment)
            changed.append(pk)
    # Quiet when nothing changed, as on every test database and gate run. Ids
    # and no names: a deploy's output is kept in logs.
    if changed:
        ids = ", ".join(str(pk) for pk in changed)
        print(f"  Put down the Cavalry Lance of character ids: {ids}.")


class Migration(migrations.Migration):
    # Each character is its own transaction, so a lock is held only while that
    # one is written. Stopped partway, it can simply run again.
    atomic = False

    dependencies = [("characters", "0033_consult_dm_origin")]

    operations = [
        # Which were in hand is not recorded, so going back changes nothing.
        migrations.RunPython(put_lances_down, migrations.RunPython.noop),
    ]
