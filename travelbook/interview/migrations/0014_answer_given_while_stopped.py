# Ported from the lane's interview 0005_answer_given_while_stopped (PR-14),
# renumbered after 0013 (2026-12-11).

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0013_dispatch"),
    ]

    operations = [
        migrations.AddField(
            model_name="answer",
            name="given_while_stopped",
            field=models.BooleanField(default=False),
        ),
    ]
