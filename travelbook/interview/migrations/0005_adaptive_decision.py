"""Session execution state and replay-safe adaptive decision trace."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0004_explicit_correction")]
    operations = [
        migrations.AddField(
            model_name="interviewsession",
            name="execution_order",
            field=models.JSONField(default=None, null=True),
        ),
        migrations.AddField(
            model_name="interviewsession",
            name="closed_funnels",
            field=models.JSONField(default=list),
        ),
        migrations.AddField(
            model_name="interviewsession",
            name="action_epoch",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.CreateModel(
            name="AdaptiveDecision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("job_id", models.UUIDField(unique=True)),
                ("epoch", models.PositiveIntegerField(null=True)),
                ("result", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="interview.interviewsession",
                    ),
                ),
            ],
        ),
    ]
