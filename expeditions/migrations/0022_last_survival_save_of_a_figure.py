"""Keep each monster's last survival save on its figure (tarmar-studio #561).

A character's record holds the pools their last save was made at and when, and
the adventure dashboard asks for no other in the same turn or day while the
pools have not moved. A monster's save was known only from its line in the
log, which cannot say whether the pools have moved since.

So each monster is given the newest save the log holds for it and Undo has not
taken back. No line says what pools it was made at: they are taken to be those
the figure has now, since a save can kill and nobody who made one is to be
asked for it again.

Going back drops the columns, and there is nothing else to put back.
"""

from django.db import migrations, models


def keep_the_saves_in_the_log(apps, schema_editor) -> None:
    """Give every monster with a save in the log that save."""
    figure_model = apps.get_model("expeditions", "ExpeditionFigure")
    event_model = apps.get_model("expeditions", "ExpeditionEvent")
    saves = event_model.objects.filter(
        kind="survival_save", undone_at__isnull=True
    ).order_by("expedition_id", "sequence")
    saved_at = {}
    for payload, created_at in saves.values_list("payload", "created_at").iterator():
        if payload.get("character_id") is None and "figure_id" in payload:
            saved_at[payload["figure_id"]] = created_at
    figures = figure_model.objects.filter(pk__in=saved_at, stats__isnull=False)
    for figure in figures.iterator():
        fatigue = figure.stats["fatigue_pool"] - figure.fatigue_damage
        body = figure.stats["body_pool"] - figure.body_damage
        figure.last_survival_save_pools = f"{fatigue},{body}"
        figure.last_survival_save_at = saved_at[figure.pk]
        figure.save(update_fields=["last_survival_save_pools", "last_survival_save_at"])


class Migration(migrations.Migration):
    dependencies = [
        ("expeditions", "0021_first_mover_open"),
    ]

    operations = [
        migrations.AddField(
            model_name="expeditionfigure",
            name="last_survival_save_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="expeditionfigure",
            name="last_survival_save_pools",
            field=models.TextField(blank=True, db_default="", default=""),
        ),
        migrations.RunPython(keep_the_saves_in_the_log, migrations.RunPython.noop),
    ]
