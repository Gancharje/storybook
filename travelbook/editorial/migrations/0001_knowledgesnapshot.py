"""Content-addressed historical L5 source snapshots."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [("trips", "0002_asset_uploadbatch")]
    operations = [
        migrations.CreateModel(
            name="KnowledgeSnapshot",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("schema_version", models.PositiveSmallIntegerField()),
                ("content_hash", models.CharField(max_length=64)),
                ("data", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("trip", "revision", "content_hash"), name="editorial_snapshot_once"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(content_hash__regex=r"^[0-9a-f]{64}$"),
                        name="editorial_snapshot_hash",
                    ),
                ],
            },
        ),
    ]
