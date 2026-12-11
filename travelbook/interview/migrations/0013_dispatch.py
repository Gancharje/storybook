# Ported from the lane's interview 0004_dispatch (PR-14), renumbered after
# main's interview 0012_extraction: extraction and funnel moved into this app
# with them (2026-12-11), as the knowledge app's 0006 did on the lane.

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0012_extraction"),
        ("jobs", "0001_job"),
        ("trips", "0002_asset"),
    ]

    operations = [
        migrations.AddField(
            model_name="session",
            name="resumed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="session",
            name="stopped_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="Dispatch",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("position", models.PositiveSmallIntegerField(blank=True, null=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("continue_funnel", "Continue the funnel"),
                            ("skip_stage", "Skip a stage"),
                            ("invite_story", "Invite a story"),
                            ("clarify_memory", "Clarify a memory"),
                            ("switch_funnel", "Switch to a funnel"),
                            ("create_funnel", "Create a branch"),
                            ("close_topic", "Close the topic"),
                            ("finish_interview", "Finish the interview"),
                        ],
                        max_length=16,
                    ),
                ),
                ("action", models.JSONField()),
                ("target_ref", models.CharField(blank=True, max_length=112)),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("waiting", "Its effect is still to be taken"),
                            ("done", "Its effect was taken or given up"),
                        ],
                        max_length=8,
                    ),
                ),
                ("invalidated", models.BooleanField(default=False)),
                ("stage", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("depth", models.PositiveSmallIntegerField(default=0)),
                ("extra", models.PositiveSmallIntegerField(default=0)),
                ("refusals", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "extraction",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="dispatches",
                        to="interview.extraction",
                    ),
                ),
                (
                    "funnel",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="dispatches",
                        to="interview.funnel",
                    ),
                ),
                (
                    "job",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="dispatches",
                        to="jobs.job",
                    ),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="dispatches",
                        to="interview.session",
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Invite",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("continue_funnel", "continue_funnel"),
                            ("skip_stage", "skip_stage"),
                            ("invite_story", "invite_story"),
                            ("clarify_memory", "clarify_memory"),
                            ("switch_funnel", "switch_funnel"),
                            ("create_funnel", "create_funnel"),
                            ("close_topic", "close_topic"),
                            ("finish_interview", "finish_interview"),
                        ],
                        max_length=16,
                    ),
                ),
                ("question", models.TextField()),
                ("digest", models.CharField(max_length=64)),
                ("question_version", models.PositiveBigIntegerField()),
                ("shown", models.JSONField()),
                ("answered_at", models.DateTimeField(blank=True, null=True)),
                (
                    "answer",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="invites",
                        to="interview.answer",
                    ),
                ),
                (
                    "dispatch",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="invite",
                        to="interview.dispatch",
                    ),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="invites",
                        to="interview.session",
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
        ),
        migrations.AddIndex(
            model_name="dispatch",
            index=models.Index(fields=["session", "state"], name="interview_dispatch_turn"),
        ),
        migrations.AddConstraint(
            model_name="dispatch",
            constraint=models.UniqueConstraint(
                fields=("extraction",), name="interview_dispatch_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="dispatch",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "kind__in",
                        (
                            "continue_funnel",
                            "skip_stage",
                            "invite_story",
                            "clarify_memory",
                            "switch_funnel",
                            "create_funnel",
                            "close_topic",
                            "finish_interview",
                        ),
                    )
                ),
                name="interview_dispatch_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="dispatch",
            constraint=models.CheckConstraint(
                condition=models.Q(("state__in", ("waiting", "done"))),
                name="interview_dispatch_state",
            ),
        ),
        migrations.AddConstraint(
            model_name="dispatch",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Func(
                        models.F("action"),
                        function="check",
                        output_field=models.BooleanField(),
                        template="jsonb_typeof(%(expressions)s) IN ('object')",
                    ),
                    models.Func(
                        models.F("refusals"),
                        function="check",
                        output_field=models.BooleanField(),
                        template="jsonb_typeof(%(expressions)s) IN ('array')",
                    ),
                ),
                name="interview_dispatch_json",
            ),
        ),
        migrations.AddConstraint(
            model_name="invite",
            constraint=models.CheckConstraint(
                condition=models.Q(("question_version__gte", 1)), name="interview_invite_version"
            ),
        ),
        migrations.AddConstraint(
            model_name="invite",
            constraint=models.CheckConstraint(
                condition=models.Q(("digest__regex", "^[0-9a-f]{64}$")),
                name="interview_invite_digest",
            ),
        ),
        migrations.AddConstraint(
            model_name="invite",
            constraint=models.CheckConstraint(
                condition=models.Func(
                    models.F("shown"),
                    function="check",
                    output_field=models.BooleanField(),
                    template="jsonb_typeof(%(expressions)s) IN ('object')",
                ),
                name="interview_invite_shown",
            ),
        ),
        migrations.AddConstraint(
            model_name="invite",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ("invite_story", "clarify_memory"))),
                name="interview_invite_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="invite",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("answer__isnull", True), ("answered_at__isnull", True)),
                    models.Q(("answer__isnull", False), ("answered_at__isnull", False)),
                    _connector="OR",
                ),
                name="interview_invite_answered",
            ),
        ),
    ]
