# Ported from the lane's knowledge 0008 (PR-14): the constraint that closes
# the failed branch admits the branch refused by its own call -- it is kept,
# with nothing of the trip attached to it, but the interview never serves it
# again. On the lane the constraint was knowledge_plan_branch; here the plan
# lives in this app, and with it the name (2026-12-11).

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0015_plan_branched_from_plan_kind_and_more"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="plan",
            name="interview_plan_branch",
        ),
        migrations.AddConstraint(
            model_name="plan",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("branched_from__isnull", True), ("kind", "root")),
                    models.Q(("branched_from__isnull", False), ("kind", "branch")),
                    models.Q(
                        ("branched_from__isnull", True), ("kind", "branch"), ("status", "failed")
                    ),
                    _connector="OR",
                ),
                name="interview_plan_branch",
            ),
        ),
    ]
