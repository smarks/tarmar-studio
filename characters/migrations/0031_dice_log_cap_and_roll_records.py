"""The point-buy hold and the one-roll record become fields (issue #157).

Before this, ``services.bought_scores`` and ``services.field_rolled`` read
their answers out of the dice log, so the log could never be trimmed without
changing a rule. This adds ``scores_bought`` and ``rolled_fields``, which the
code that writes the matching dice-log lines now sets, and
``dice_log_lines_dropped``, the count the log's new cap
(``models.MAX_DICE_LOG_LINES``) keeps of the lines it drops. Then it decides
the two records for every existing character from its log, with the readers
the code used until now, frozen here as they stood:

* a line opening with an attribute's field name or short label and
  ``point-buy = `` ("STR: point-buy = 14", "strength: point-buy = 14 (typed on
  the sheet)") is a bought score (``dice.is_point_buy_log_line``);
* a line opening with ``Height: ``, ``Weight: `` or ``Location: `` is a roll of
  that field (``services.roll_lines``); the Origin's effects line ("Location
  effects: ...") is not.

So no character's hold or one-roll record changes. Going back removes the
three columns and leaves the log as it is, which still holds every line the
readers read.
"""

from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

import characters.models

#: The six attributes as (field name, short label) (``constants.
#: CORE_ATTRIBUTE_FIELDS`` as of #157).
CORE_ATTRIBUTE_FIELDS: tuple[tuple[str, str], ...] = (
    ("strength", "STR"),
    ("dexterity", "DEX"),
    ("intelligence", "INT"),
    ("wisdom", "WIS"),
    ("constitution", "CON"),
    ("charisma", "CHR"),
)

#: How a bought score's line opens, lowercased (``dice._POINT_BUY_LOG_OPENINGS``).
POINT_BUY_OPENINGS: tuple[str, ...] = tuple(
    f"{name}: point-buy = ".lower()
    for field_name, short_label in CORE_ATTRIBUTE_FIELDS
    for name in (field_name, short_label)
)

#: How a roll of each "choose or roll" field's line opens
#: (``services.ROLL_LOG_LABELS``), in ``services.ROLL_FIXED_REASONS``' order.
ROLL_LINE_OPENINGS: dict[str, str] = {
    "height_roll": "Height: ",
    "weight_roll": "Weight: ",
    "location": "Location: ",
}


def records_in_log(dice_log: str) -> tuple[bool, list[str]]:
    """``(scores_bought, rolled_fields)`` as the log's lines record them."""
    lines = dice_log.splitlines()
    bought = any(line.lower().startswith(POINT_BUY_OPENINGS) for line in lines)
    rolled = [
        field_name
        for field_name, opening in ROLL_LINE_OPENINGS.items()
        if any(line.startswith(opening) for line in lines)
    ]
    return bought, rolled


def record_from_logs(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None
) -> None:
    """Set both records on every character whose log holds them."""
    character_model = apps.get_model("characters", "Character")
    changed = []
    for character in character_model.objects.only("dice_log").iterator():
        bought, rolled = records_in_log(character.dice_log or "")
        if not (bought or rolled):
            continue
        character.scores_bought = bought
        character.rolled_fields = rolled
        changed.append(character)
    character_model.objects.bulk_update(
        changed, ["scores_bought", "rolled_fields"], batch_size=500
    )


class Migration(migrations.Migration):
    dependencies = [
        ("characters", "0030_schools_the_roll_no_longer_names"),
    ]

    operations = [
        migrations.AddField(
            model_name="character",
            name="dice_log_lines_dropped",
            field=models.PositiveIntegerField(db_default=0, default=0),
        ),
        migrations.AddField(
            model_name="character",
            name="rolled_fields",
            field=models.JSONField(
                blank=True,
                db_default=[],
                default=list,
                validators=[characters.models.validate_rolled_fields],
            ),
        ),
        migrations.AddField(
            model_name="character",
            name="scores_bought",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunPython(record_from_logs, migrations.RunPython.noop),
    ]
