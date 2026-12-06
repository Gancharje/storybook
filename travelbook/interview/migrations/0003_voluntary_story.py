"""An answer can be a voluntary original, without consuming an interaction."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0002_interviewsession")]
    operations = [
        migrations.AlterField(
            model_name="answer",
            name="interaction",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="answer",
                to="interview.interaction",
            ),
        ),
        migrations.AddField(
            model_name="answer",
            name="story_session",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="stories",
                to="interview.interviewsession",
            ),
        ),
        migrations.AddField(
            model_name="answer",
            name="story_scope_ref",
            field=models.CharField(blank=True, max_length=112),
        ),
        migrations.AddConstraint(
            model_name="answer",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(interaction__isnull=False, story_session__isnull=True)
                    | models.Q(interaction__isnull=True, story_session__isnull=False)
                ),
                name="interview_answer_origin",
            ),
        ),
    ]
