"""Link private responses to durable financial attempts without cascading accounting."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gateway", "0002_budget")]
    operations = [
        migrations.AddField(
            model_name="modelcall",
            name="budget_attempt_id",
            field=models.UUIDField(null=True, unique=True),
        ),
        migrations.AddField(
            model_name="modelcall",
            name="raw_content",
            field=models.TextField(blank=True, default=""),
        ),
    ]
