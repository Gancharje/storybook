"""Versioned plans, inactive stages and variant drafts."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trips", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="FunnelPlan",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("model_call_id", models.UUIDField(unique=True)),
                ("input_hash", models.CharField(max_length=64)),
                ("prompt_version", models.CharField(max_length=100)),
                ("config_version", models.CharField(max_length=100)),
                ("version", models.PositiveIntegerField(default=1)),
                ("active_order", models.JSONField(default=list)),
                ("backlog_order", models.JSONField(default=list)),
                ("reserved_steps", models.PositiveSmallIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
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
                        fields=("trip", "revision", "version"), name="interview_plan_version"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="Funnel",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("local_id", models.CharField(max_length=100)),
                ("scope_kind", models.CharField(max_length=6)),
                ("scope_ref", models.CharField(max_length=112)),
                ("title", models.CharField(max_length=200)),
                ("information_goal", models.CharField(max_length=500)),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="funnels",
                        to="interview.funnelplan",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("plan", "local_id"), name="interview_funnel_local"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="Stage",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveSmallIntegerField()),
                (
                    "funnel",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="stages",
                        to="interview.funnel",
                    ),
                ),
            ],
            options={
                "ordering": ["number"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("funnel", "number"), name="interview_stage_once"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(number__gte=1, number__lte=4),
                        name="interview_stage_bounds",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Variant",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("local_id", models.CharField(max_length=100)),
                ("position", models.PositiveSmallIntegerField()),
                ("draft", models.JSONField()),
                (
                    "stage",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="variants",
                        to="interview.stage",
                    ),
                ),
            ],
            options={
                "ordering": ["position"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("stage", "local_id"), name="interview_variant_local"
                    ),
                    models.UniqueConstraint(
                        fields=("stage", "position"), name="interview_variant_order"
                    ),
                ],
            },
        ),
    ]
