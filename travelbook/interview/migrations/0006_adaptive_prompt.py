"""Separate optional L4 prompt and original-answer link."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0005_adaptive_decision")]
    operations = [
        migrations.CreateModel(
            name="AdaptivePrompt",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("job_id", models.UUIDField(unique=True)),
                ("kind", models.CharField(max_length=20)),
                ("scope_ref", models.CharField(blank=True, max_length=112)),
                ("question", models.TextField()),
                ("question_version", models.CharField(max_length=64)),
                ("state", models.CharField(default="reserved", max_length=12)),
                ("displayed_at", models.DateTimeField(null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "answer",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="adaptive_prompt",
                        to="interview.answer",
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="adaptive_prompts",
                        to="interview.interviewsession",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("session",),
                        condition=models.Q(state__in=["reserved", "displayed"]),
                        name="interview_one_active_adaptive_prompt",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(kind__in=["invite_story", "clarify_memory"]),
                        name="interview_adaptive_prompt_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            state__in=[
                                "reserved",
                                "displayed",
                                "answered",
                                "skipped",
                                "declined",
                                "unknown",
                                "canceled",
                            ]
                        ),
                        name="interview_adaptive_prompt_state",
                    ),
                ],
            },
        ),
    ]
