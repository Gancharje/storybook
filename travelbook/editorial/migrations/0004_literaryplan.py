"""Immutable L5 global plan with model and source provenance."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0003_supplementinterpretation")]
    operations = [
        migrations.CreateModel(
            name="LiteraryPlan",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("job_id", models.UUIDField(unique=True)),
                ("model_call_id", models.UUIDField(unique=True)),
                ("input_hash", models.CharField(max_length=64)),
                ("prompt_version", models.CharField(max_length=100)),
                ("config_version", models.CharField(max_length=100)),
                ("data", models.JSONField()),
                ("unit_refs", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "source",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="editorial.knowledgesnapshot",
                    ),
                ),
            ],
        ),
    ]
