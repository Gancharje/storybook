"""Retain the revision of an original added after acquisition was closed."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0007_adaptive_branch"),
        ("trips", "0003_editorial_revision"),
    ]
    operations = [
        migrations.AddField(
            model_name="answer",
            name="editorial_revision",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="supplemental_answers",
                to="trips.revision",
            ),
        ),
        migrations.AddConstraint(
            model_name="answer",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(editorial_revision__isnull=True)
                    | models.Q(story_session__isnull=False, status="answered")
                ),
                name="interview_editorial_answer_origin",
            ),
        ),
    ]
