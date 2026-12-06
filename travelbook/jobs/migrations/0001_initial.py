"""Initial durable queue records."""

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [("trips", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="Job",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("revision", models.PositiveSmallIntegerField()),
                ("operation", models.CharField(max_length=32)),
                ("input_hash", models.CharField(max_length=64)),
                ("prompt_version", models.CharField(max_length=100)),
                ("config_version", models.CharField(max_length=100)),
                ("payload", models.JSONField(default=dict)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "Queued"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("paused", "Paused"),
                            ("canceled", "Canceled"),
                            ("stale", "Stale"),
                        ],
                        default="queued",
                        max_length=12,
                    ),
                ),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("max_attempts", models.PositiveSmallIntegerField(default=2)),
                ("lease_token", models.UUIDField(blank=True, null=True)),
                ("lease_until", models.DateTimeField(blank=True, null=True)),
                ("heartbeat_at", models.DateTimeField(blank=True, null=True)),
                ("dispatch_after", models.DateTimeField(default=django.utils.timezone.now)),
                ("retry_after", models.DateTimeField(blank=True, null=True)),
                ("cancel_requested", models.BooleanField(default=False)),
                ("retryable", models.BooleanField(default=False)),
                ("error_code", models.CharField(blank=True, max_length=40)),
                ("result", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="jobs",
                        to="trips.trip",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=(
                            "trip",
                            "revision",
                            "operation",
                            "input_hash",
                            "prompt_version",
                            "config_version",
                        ),
                        name="jobs_logical_key",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            revision__gte=1,
                            max_attempts__gte=1,
                            max_attempts__lte=3,
                            attempts__lte=models.F("max_attempts"),
                        ),
                        name="jobs_attempt_bounds",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                status="running",
                                lease_token__isnull=False,
                                lease_until__isnull=False,
                            )
                            | (
                                ~models.Q(status="running")
                                & models.Q(lease_token__isnull=True, lease_until__isnull=True)
                            )
                        ),
                        name="jobs_lease_iff_running",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            status__in=[
                                "queued",
                                "running",
                                "succeeded",
                                "failed",
                                "paused",
                                "canceled",
                                "stale",
                            ]
                        ),
                        name="jobs_known_state",
                    ),
                ],
                "indexes": [
                    models.Index(fields=["status", "dispatch_after"], name="jobs_dispatch_due"),
                    models.Index(fields=["status", "lease_until"], name="jobs_lease_due"),
                    models.Index(fields=["trip", "revision", "status"], name="jobs_trip_progress"),
                ],
            },
        ),
    ]
