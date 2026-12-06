"""Persistent all-modality development budget and per-project limits."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gateway", "0001_modelcall")]
    operations = [
        migrations.CreateModel(
            name="BudgetAccount",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False),
                ),
                ("cap_usd", models.DecimalField(decimal_places=12, max_digits=20)),
                ("external_by_stage", models.JSONField(default=dict)),
                ("enabled", models.BooleanField(default=False)),
                ("reconciled", models.BooleanField(default=False)),
                ("frozen", models.BooleanField(default=False)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(id=1), name="budget_single_account"),
                    models.CheckConstraint(
                        condition=models.Q(cap_usd__gte=0, cap_usd__lte=5), name="budget_dev_cap"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="BudgetProject",
            fields=[
                ("id", models.UUIDField(editable=False, primary_key=True, serialize=False)),
                ("cap_usd", models.DecimalField(decimal_places=12, max_digits=20)),
                ("call_cap", models.PositiveIntegerField()),
                ("token_cap", models.PositiveBigIntegerField()),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(cap_usd__gte=0, call_cap__gte=1, token_cap__gte=1),
                        name="budget_project_caps",
                    )
                ]
            },
        ),
        migrations.CreateModel(
            name="BudgetAttempt",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("stage", models.CharField(max_length=32)),
                ("logical_key", models.CharField(max_length=64)),
                ("number", models.PositiveSmallIntegerField()),
                ("modality", models.CharField(max_length=8)),
                ("snapshot", models.JSONField()),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("reserved", "Reserved"),
                            ("dispatched", "Dispatched"),
                            ("unknown", "Unknown"),
                            ("estimated", "Estimated"),
                            ("actual", "Actual"),
                            ("released", "Released"),
                        ],
                        max_length=12,
                    ),
                ),
                ("reserved_usd", models.DecimalField(decimal_places=12, max_digits=20)),
                ("charged_usd", models.DecimalField(decimal_places=12, max_digits=20)),
                ("actual_usd", models.DecimalField(decimal_places=12, max_digits=20, null=True)),
                (
                    "estimated_usd",
                    models.DecimalField(decimal_places=12, max_digits=20, null=True),
                ),
                ("token_bound", models.PositiveBigIntegerField()),
                ("charged_tokens", models.PositiveBigIntegerField()),
                ("actual_tokens", models.PositiveBigIntegerField(null=True)),
                ("repair_allowed", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="gateway.budgetproject"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "logical_key", "number"), name="budget_logical_attempt"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(number__gte=1, number__lte=2),
                        name="budget_attempt_bound",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            reserved_usd__gt=0,
                            charged_usd__gte=0,
                            state__in=[
                                "reserved",
                                "dispatched",
                                "unknown",
                                "estimated",
                                "actual",
                                "released",
                            ],
                        ),
                        name="budget_attempt_valid",
                    ),
                ],
                "indexes": [models.Index(fields=["stage", "state"], name="budget_stage_state")],
            },
        ),
    ]
