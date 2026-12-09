from django.db import migrations, models

# A deactivation keeps its reason (Q2): the field stands beside ``active`` and
# is written by ``knowledge.services.invalidate`` alone, with the flip it
# explains -- what the command of the person was that took the memory out of
# force. A memory deactivated before the field stood carries the empty string.


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0008_correction_written_once"),
    ]

    operations = [
        migrations.AddField(
            model_name="memory",
            name="inactive_reason",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
