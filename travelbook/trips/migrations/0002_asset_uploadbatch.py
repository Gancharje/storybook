"""Photo intake and replay receipts; no data backfill needed."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trips", "0001_initial")]
    operations = [
        migrations.AlterField(
            model_name="revision",
            name="reason",
            field=models.CharField(
                choices=[("created", "Trip created"), ("asset_removed", "Photo removed")],
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="Asset",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        primary_key=True, default=uuid.uuid4, editable=False, serialize=False
                    ),
                ),
                ("revision", models.PositiveSmallIntegerField()),
                ("name", models.CharField(max_length=255)),
                ("mime", models.CharField(max_length=32)),
                ("sha256", models.CharField(max_length=64)),
                ("proxy_sha256", models.CharField(max_length=64)),
                ("width", models.PositiveIntegerField()),
                ("height", models.PositiveIntegerField()),
                ("byte_count", models.PositiveBigIntegerField()),
                ("stored_bytes", models.PositiveBigIntegerField()),
                ("original_key", models.CharField(max_length=160, unique=True)),
                ("proxy_key", models.CharField(max_length=160, unique=True)),
                ("thumbnail_key", models.CharField(max_length=160, unique=True)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="assets",
                        to="trips.trip",
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(fields=["trip", "active", "id"], name="trips_asset_active_idx")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            width__gt=0,
                            height__gt=0,
                            byte_count__gt=0,
                            revision__gte=1,
                            stored_bytes__gte=models.F("byte_count"),
                        ),
                        name="trips_asset_positive",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="UploadBatch",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(max_length=100)),
                ("fingerprint", models.CharField(max_length=64)),
                ("result", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="upload_batches",
                        to="trips.trip",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["trip", "key"], name="trips_upload_batch_unique"
                    ),
                ],
            },
        ),
    ]
