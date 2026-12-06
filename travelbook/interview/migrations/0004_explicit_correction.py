"""Optional user-selected correction target, separate from the frozen L4 schema."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0003_voluntary_story")]
    operations = [
        migrations.AddField(
            model_name="answer",
            name="corrects_claim_ref",
            field=models.CharField(blank=True, max_length=112),
        ),
    ]
