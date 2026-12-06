"""Accepted per-photo result and stable local-to-canonical reference mapping."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

from travelbook.core import db


class Migration(migrations.Migration):
    dependencies = [("knowledge", "0002_evidence_written_once")]
    operations = [
        migrations.CreateModel(
            name="PhotoAnalysis",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("asset_ref", models.CharField(max_length=112)),
                ("description", models.TextField()),
                ("model_call_id", models.UUIDField(unique=True)),
                ("input_hash", models.CharField(max_length=64)),
                ("local_refs", models.JSONField()),
                ("request_refs", models.JSONField()),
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
                        fields=("trip", "revision", "asset_ref"), name="knowledge_analysis_once"
                    ),
                    models.CheckConstraint(
                        condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                        name="knowledge_analysis_asset",
                    ),
                ]
            },
        ),
    ]
