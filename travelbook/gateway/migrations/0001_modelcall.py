"""Private model-call metadata (no prompts, raw images or secrets)."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [("trips", "0002_asset_uploadbatch")]
    operations = [
        migrations.CreateModel(
            name="ModelCall",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("revision", models.PositiveSmallIntegerField()),
                ("job_id", models.UUIDField(blank=True, null=True)),
                ("operation", models.CharField(max_length=32)),
                (
                    "mode",
                    models.CharField(
                        choices=[("offline", "Offline"), ("live", "Live")], max_length=8
                    ),
                ),
                ("model", models.CharField(max_length=160)),
                ("prompt_version", models.CharField(max_length=100)),
                ("input_hash", models.CharField(max_length=64)),
                ("config_hash", models.CharField(max_length=64)),
                ("status", models.CharField(max_length=32)),
                ("usage", models.JSONField(default=dict)),
                ("cost_usd", models.DecimalField(decimal_places=12, max_digits=20, null=True)),
                ("provider_id", models.CharField(blank=True, max_length=160)),
                ("latency_ms", models.PositiveIntegerField(default=0)),
                ("error_code", models.CharField(blank=True, max_length=40)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["trip", "revision", "operation"], name="gateway_call_scope"
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(mode__in=["offline", "live"]), name="gateway_call_mode"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(revision__gte=1), name="gateway_call_revision"
                    ),
                ],
            },
        ),
    ]
