# Ported from the lane's knowledge 0007 (PR-14) onto the plan of this app:
# Plan moved from the knowledge app to interview with PR-08, so the model is
# ``interview.plan`` and the constraint names keep the app here (2026-12-11).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0014_answer_given_while_stopped"),
    ]

    operations = [
        migrations.AddField(
            model_name="plan",
            name="branched_from",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="branches",
                to="interview.plan",
            ),
        ),
        migrations.AddField(
            model_name="plan",
            name="kind",
            field=models.CharField(
                choices=[
                    ("root", "The plan of the whole trip"),
                    ("branch", "A branch an action of the interview asked for"),
                ],
                default="root",
                max_length=8,
            ),
        ),
        migrations.AddConstraint(
            model_name="plan",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ("root", "branch"))), name="interview_plan_kind"
            ),
        ),
        migrations.AddConstraint(
            model_name="plan",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("branched_from__isnull", True), ("kind", "root")),
                    models.Q(("branched_from__isnull", False), ("kind", "branch")),
                    _connector="OR",
                ),
                name="interview_plan_branch",
            ),
        ),
    ]
