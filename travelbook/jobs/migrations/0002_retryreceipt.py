"""Durable idempotency receipts for explicit retries."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("jobs", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="RetryReceipt",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(max_length=100)),
                ("job_id", models.UUIDField()),
                ("revision", models.PositiveSmallIntegerField()),
                ("response", models.JSONField()),
                (
                    "trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.trip"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("trip", "key"), name="jobs_retry_key"),
                    models.CheckConstraint(
                        condition=models.Q(revision__gte=1), name="jobs_retry_revision"
                    ),
                ],
            },
        ),
    ]
