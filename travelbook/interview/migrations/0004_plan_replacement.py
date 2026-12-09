from django.db import migrations, models


class Migration(migrations.Migration):
    # A plan that is out of force is replaced, never reused: the replacement
    # number orders the accepted plans of one identity, and the unique
    # constraint of an accepted plan gains it -- two first plans of one
    # identity still collide. The reverse puts the four-field constraint and
    # the column-less state back; it fails when a replacement exists, as any
    # reverse of a replacement would.

    dependencies = [
        ("interview", "0003_plan_compaction"),
    ]

    operations = [
        migrations.AddField(
            model_name="plan",
            name="replacement",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.RemoveConstraint(
            model_name="plan",
            name="interview_plan_accepted",
        ),
        migrations.AddConstraint(
            model_name="plan",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "accepted")),
                fields=(
                    "trip",
                    "input_hash",
                    "prompt_version",
                    "config_version",
                    "replacement",
                ),
                name="interview_plan_accepted",
            ),
        ),
    ]
