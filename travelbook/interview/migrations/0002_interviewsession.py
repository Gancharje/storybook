"""Session cursor, budget, immutable displayed interactions and answer receipts."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("interview", "0001_funnelplan")]
    operations = [
        migrations.CreateModel(
            name="InterviewSession",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "plan",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="session",
                        to="interview.funnelplan",
                    ),
                ),
                ("root_index", models.PositiveSmallIntegerField(default=0)),
                ("stage_number", models.PositiveSmallIntegerField(default=1)),
                ("stopped", models.BooleanField(default=False)),
                ("finished", models.BooleanField(default=False)),
                ("held_steps", models.PositiveSmallIntegerField(default=0)),
                ("completed_funnels", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(stage_number__gte=1, stage_number__lte=4),
                        name="interview_cursor_stage",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="BudgetLedger",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "session",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="ledger",
                        to="interview.interviewsession",
                    ),
                ),
                ("max_steps", models.PositiveSmallIntegerField()),
                ("reserved_steps", models.PositiveSmallIntegerField()),
                ("spent_steps", models.PositiveSmallIntegerField(default=0)),
                ("reserved_branches", models.PositiveSmallIntegerField(default=0)),
                ("started_branches", models.PositiveSmallIntegerField(default=0)),
                ("reserved_extra_steps", models.PositiveSmallIntegerField(default=0)),
                ("spent_extra_steps", models.PositiveSmallIntegerField(default=0)),
                ("reserved_clarifications", models.PositiveSmallIntegerField(default=0)),
                ("spent_clarifications", models.PositiveSmallIntegerField(default=0)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            max_steps__gte=models.F("reserved_steps") + models.F("spent_steps")
                        ),
                        name="interview_step_cap",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="Interaction",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="interactions",
                        to="interview.interviewsession",
                    ),
                ),
                (
                    "funnel",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="interview.funnel"
                    ),
                ),
                (
                    "variant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="interview.variant"
                    ),
                ),
                ("stage_number", models.PositiveSmallIntegerField()),
                ("question_version", models.CharField(max_length=64)),
                ("draft", models.JSONField()),
                ("displayed_at", models.DateTimeField(null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("session", "funnel", "stage_number"), name="interview_display_once"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(stage_number__gte=1, stage_number__lte=4),
                        name="interview_interaction_stage",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="Answer",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "interaction",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="answer",
                        to="interview.interaction",
                    ),
                ),
                ("status", models.CharField(max_length=14)),
                ("option_ids", models.JSONField(default=list)),
                ("asset_ref", models.CharField(blank=True, max_length=112)),
                ("photo_context_only", models.BooleanField(default=False)),
                ("text", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            status__in=[
                                "answered",
                                "skipped",
                                "unknown",
                                "declined",
                                "not_tried",
                                "none",
                                "not_applicable",
                            ]
                        ),
                        name="interview_answer_status",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="InterviewReceipt",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="interview.interviewsession"
                    ),
                ),
                ("key", models.CharField(max_length=100)),
                ("body_hash", models.CharField(max_length=64)),
                ("response", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("session", "key"), name="interview_receipt_key"
                    ),
                ]
            },
        ),
    ]
