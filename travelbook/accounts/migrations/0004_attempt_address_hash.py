from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_attempt"),
    ]

    operations = [
        migrations.AddField(
            model_name="attempt",
            name="address_hash",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
