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
three columns, but first writes a line back into the log for each record the
log no longer shows (``log_from_records``): once the cap has trimmed a log,
its oldest lines, the buy's and the rolls', may be gone, and the code before
this migration would otherwise let a player roll scores still on hold or roll
a rolled field again. Each line has the shape the readers above parse.

A deploy runs this while the old code still serves, so a character created,
typed or rolled in that gap gets only the log line and not the field. Deploys
wait for an idle site, so that risk is accepted rather than fixed.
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


#: A bought score's line written back when the migration is reversed: the
#: attribute's field name and ``point-buy = `` open it, as the sheet's typed
#: score does (``dice.point_buy_log_line``), so the frozen reader finds it.
RESTORED_BUY_LINE = "{field_name}: point-buy = {value} {restored}"

#: What a restored buy line states in place of a score when the hold stands
#: but no attribute holds one (a Game Master cleared them after the buy).
NO_SCORE_RECORDED = "no score recorded"

#: A roll's line written back when the migration is reversed, under its
#: :data:`ROLL_LINE_OPENINGS` opening.
RESTORED_ROLL_LINE = "{opening}{value} {restored}"

#: End each line written back, a buy's or a roll's, so a reader of the log
#: knows where it came from. Frozen here, not read from the wording files: a
#: migration must write the same lines whenever it runs.
RESTORED_BUY_NOTE = "(from the record, after the dice log's cap had dropped the buy)"
RESTORED_ROLL_NOTE = "(from the record, after the dice log's cap had dropped the roll)"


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


def missing_lines(
    dice_log: str,
    scores_bought: bool,
    rolled_fields: list[str],
    values: dict[str, object],
) -> list[str]:
    """The lines a log needs for the frozen readers to see both records.

    Args:
        dice_log: The character's log, perhaps trimmed by the cap.
        scores_bought: The character's point-buy hold.
        rolled_fields: The fields whose one roll the record holds.
        values: The character's value of each attribute and each rolled
            field, by field name, for the lines to state.

    Returns:
        When the log no longer shows the hold, a line for each attribute that
        holds a score (or one stating none, when none does); then one for
        each roll it no longer shows, in :data:`ROLL_LINE_OPENINGS`' order.
        None when the log shows every record.
    """
    logged_buy, logged_rolls = records_in_log(dice_log)
    lines: list[str] = []
    if scores_bought and not logged_buy:
        # The record holds the hold, not which scores were bought, so each
        # attribute that holds a score gets its line under its own name: the
        # buy set every score it gave. A hold with no score left still needs
        # one line for the reader to find.
        scored = [
            (field_name, values[field_name])
            for field_name, _short_label in CORE_ATTRIBUTE_FIELDS
            if values.get(field_name) is not None
        ]
        first_attribute, _short_label = CORE_ATTRIBUTE_FIELDS[0]
        for field_name, value in scored or [(first_attribute, NO_SCORE_RECORDED)]:
            lines.append(
                RESTORED_BUY_LINE.format(
                    field_name=field_name, value=value, restored=RESTORED_BUY_NOTE
                )
            )
    for field_name, opening in ROLL_LINE_OPENINGS.items():
        if field_name in rolled_fields and field_name not in logged_rolls:
            lines.append(
                RESTORED_ROLL_LINE.format(
                    opening=opening,
                    value=values.get(field_name),
                    restored=RESTORED_ROLL_NOTE,
                )
            )
    return lines


def log_from_records(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None
) -> None:
    """Write back the lines a trimmed log lost, before the fields go."""
    character_model = apps.get_model("characters", "Character")
    value_fields = [
        *(field_name for field_name, _short_label in CORE_ATTRIBUTE_FIELDS),
        *ROLL_LINE_OPENINGS,
    ]
    changed = []
    held = character_model.objects.filter(
        models.Q(scores_bought=True) | ~models.Q(rolled_fields=[])
    ).only("dice_log", "scores_bought", "rolled_fields", *value_fields)
    for character in held.iterator():
        lines = missing_lines(
            character.dice_log or "",
            character.scores_bought,
            list(character.rolled_fields or []),
            {field_name: getattr(character, field_name) for field_name in value_fields},
        )
        if not lines:
            continue
        character.dice_log = "\n".join(
            part for part in (character.dice_log, *lines) if part
        )
        changed.append(character)
    character_model.objects.bulk_update(changed, ["dice_log"], batch_size=500)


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
        migrations.RunPython(record_from_logs, log_from_records),
    ]
