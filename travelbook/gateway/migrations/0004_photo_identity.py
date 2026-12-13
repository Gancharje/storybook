"""RS2: bind L1 attempts to the original photo independently of logical jobs.

Older calls keep a blank digest. Their original job's canonical photo
reference identifies the immutable upload; no historical hash is invented.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gateway", "0003_response_digest")]

    operations = [
        migrations.AddField(
            model_name="modelcall",
            name="photo_identity",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="modelcall",
            constraint=models.CheckConstraint(
                condition=models.Q(photo_identity="")
                | models.Q(
                    operation="l1", job__isnull=False, photo_identity__regex=r"^[0-9a-f]{64}$"
                ),
                name="gateway_photo_identity",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelcall",
            constraint=models.UniqueConstraint(
                fields=["photo_identity"],
                condition=models.Q(status="prepared") & ~models.Q(photo_identity=""),
                name="gateway_photo_one_prepared",
            ),
        ),
    ]
