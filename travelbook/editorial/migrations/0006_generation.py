import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0005_review_lineage")]

    operations = [
        migrations.CreateModel(
            name="Generation",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("revision", models.PositiveIntegerField()),
                ("corpus_generation", models.PositiveBigIntegerField()),
                ("stage", models.CharField(max_length=16)),
                ("links", models.JSONField(default=dict)),
                ("blocker", models.CharField(blank=True, default="", max_length=64)),
                ("message", models.TextField(blank=True, default="")),
                ("acknowledged_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
                (
                    "snapshot",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="editorial.knowledgesnapshot",
                    ),
                ),
                (
                    "review",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="generation_results",
                        to="editorial.manuscriptreview",
                    ),
                ),
                (
                    "acknowledged_review",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="generation_acknowledgements",
                        to="editorial.manuscriptreview",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["trip", "revision", "corpus_generation"],
                        name="editorial_generation_fence",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            stage__in=(
                                "plan",
                                "writing",
                                "review",
                                "rewrite",
                                "re_review",
                                "ready",
                                "blocked",
                                "stale",
                            )
                        ),
                        name="editorial_generation_stage",
                    ),
                ]
            },
        ),
    ]
