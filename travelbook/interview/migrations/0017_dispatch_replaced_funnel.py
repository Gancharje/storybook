# The exact root replaced by an admitted adaptive branch (PR-14).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0016_remove_plan_interview_plan_branch_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="dispatch",
            name="replaced_funnel",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replacement_dispatches",
                to="interview.funnel",
            ),
        ),
    ]
