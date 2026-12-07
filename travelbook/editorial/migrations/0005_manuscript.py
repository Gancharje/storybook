"""Persist accepted L5 unit prose and immutable complete manuscript."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0004_literaryplan")]
    operations = [
        migrations.CreateModel(
            name="UnitWriting",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("unit_ref", models.CharField(max_length=112)),
                ("job_id", models.UUIDField(unique=True)),
                ("model_call_id", models.UUIDField(unique=True)),
                ("input_hash", models.CharField(max_length=64)),
                ("data", models.JSONField()),
                ("components", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="writings",
                        to="editorial.literaryplan",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("plan", "unit_ref"), name="editorial_unit_written_once"
                    )
                ]
            },
        ),
        migrations.CreateModel(
            name="ManuscriptVersion",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("content_hash", models.CharField(max_length=64)),
                ("data", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "plan",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="editorial.literaryplan",
                    ),
                ),
            ],
        ),
    ]
