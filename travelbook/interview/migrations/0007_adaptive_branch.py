"""Bounded targeted L3 execution lineage."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0006_adaptive_prompt")]
    operations = [
        migrations.CreateModel(
            name="AdaptiveBranch",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("source_job_id", models.UUIDField(unique=True)),
                ("job_id", models.UUIDField(null=True, unique=True)),
                ("parent_memory_ref", models.CharField(max_length=112)),
                ("parent_funnel_ref", models.CharField(blank=True, max_length=112)),
                ("replacement_ref", models.CharField(blank=True, max_length=112)),
                ("goal", models.CharField(max_length=500)),
                ("depth", models.PositiveSmallIntegerField()),
                ("epoch", models.PositiveIntegerField()),
                ("remaining_slots", models.PositiveSmallIntegerField(default=4)),
                ("global_reserved", models.PositiveSmallIntegerField()),
                ("state", models.CharField(default="pending", max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "funnel",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="adaptive_branch",
                        to="interview.funnel",
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="adaptive_branches",
                        to="interview.interviewsession",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("session",),
                        condition=models.Q(state="pending"),
                        name="interview_one_pending_branch",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            depth__gte=1, remaining_slots__lte=4, global_reserved__lte=4
                        ),
                        name="interview_branch_bounds",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            state__in=["pending", "ready", "started", "completed", "canceled"]
                        ),
                        name="interview_branch_state",
                    ),
                ],
            },
        ),
    ]
