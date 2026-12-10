from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0002_plan_tables_written_once"),
    ]

    operations = [
        migrations.AddField(
            model_name="plan",
            name="compaction",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
