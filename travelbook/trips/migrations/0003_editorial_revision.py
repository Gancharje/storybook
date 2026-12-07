"""Record an explicit editorial revision without rewriting source rows."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trips", "0002_asset_uploadbatch")]
    operations = [
        migrations.AlterField(
            model_name="revision",
            name="reason",
            field=models.CharField(
                choices=[
                    ("created", "Trip created"),
                    ("asset_removed", "Photo removed"),
                    ("editorial_edit", "Editorial edit"),
                ],
                max_length=32,
            ),
        ),
    ]
