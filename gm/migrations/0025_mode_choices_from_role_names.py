"""Read the GM modes' labels through a callable (issue #198).

The labels name the AI from config/role-names.toml, so the mode fields'
choices are ``gm.models.mode_choices`` rather than the labels frozen into a
migration, which a renamed role would leave stale. Choices are not stored in
the database: this changes no column, and reversing restores the old frozen
labels.
"""

from django.db import migrations, models

import gm.models


class Migration(migrations.Migration):
    dependencies = [
        ("gm", "0024_sessioncharacter_luck_spent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="gmsession",
            name="mode",
            field=models.CharField(
                choices=gm.models.mode_choices, default="play", max_length=8
            ),
        ),
        migrations.AlterField(
            model_name="gmturnrecord",
            name="mode",
            field=models.CharField(choices=gm.models.mode_choices, max_length=8),
        ),
    ]
