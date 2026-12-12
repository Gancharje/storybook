from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trips", "0003_corpus_generation")]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="editorial_exclusions",
            field=models.JSONField(default=list, editable=False),
        ),
        migrations.AlterField(
            model_name="revision",
            name="reason",
            field=models.CharField(
                max_length=32,
                choices=[
                    ("created", "Trip created"),
                    ("assets_added", "Photos added"),
                    ("asset_removed", "Photo removed"),
                    ("correction", "Editorial correction"),
                    ("exclusion", "Editorial exclusion"),
                    ("protection", "Editorial protection"),
                ],
            ),
        ),
    ]
