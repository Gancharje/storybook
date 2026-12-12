from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0002_asset"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="corpus_generation",
            field=models.PositiveBigIntegerField(default=0, editable=False),
        ),
    ]
