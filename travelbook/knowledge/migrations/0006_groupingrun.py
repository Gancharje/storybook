"""Durable plans and provisional chunk results for L2."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("knowledge", "0005_topics")]
    operations = [
        migrations.CreateModel(
            name="GroupingRun",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("corpus_hash", models.CharField(max_length=64)),
                ("config_version", models.CharField(max_length=100)),
                ("max_bytes", models.PositiveIntegerField()),
                ("manifest", models.JSONField()),
                ("final_job_id", models.UUIDField(null=True, unique=True)),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("trip", "revision"), name="knowledge_grouping_once"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="GroupingPart",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("position", models.PositiveSmallIntegerField()),
                ("job_id", models.UUIDField(unique=True)),
                ("model_call_id", models.UUIDField(unique=True)),
                ("response", models.JSONField()),
                (
                    "run",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="parts",
                        to="knowledge.groupingrun",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("run", "position"), name="knowledge_grouping_part"
                    ),
                ]
            },
        ),
    ]
