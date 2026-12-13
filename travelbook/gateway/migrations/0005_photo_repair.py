"""Keep the same photo admission slot during the gap between repair attempts."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gateway", "0004_photo_identity")]

    operations = [
        migrations.AddField(
            model_name="modelcall",
            name="repair_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="modelcall",
            constraint=models.CheckConstraint(
                condition=models.Q(repair_until__isnull=True)
                | (
                    ~models.Q(photo_identity="")
                    & models.Q(
                        status="failed",
                        error_category="invalid_output",
                        started_at__isnull=False,
                        finished_at__isnull=False,
                        repair_until__gte=models.F("finished_at"),
                    )
                ),
                name="gateway_photo_repair_shape",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="modelcall",
            name="gateway_photo_one_prepared",
        ),
        migrations.AddConstraint(
            model_name="modelcall",
            constraint=models.UniqueConstraint(
                fields=["photo_identity"],
                condition=(models.Q(status="prepared") | models.Q(repair_until__isnull=False))
                & ~models.Q(photo_identity=""),
                name="gateway_photo_one_prepared",
            ),
        ),
    ]
