"""Revision-scoped thematic snapshot, topics and overlapping memberships."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

from travelbook.core import db


class Migration(migrations.Migration):
    dependencies = [("knowledge", "0004_analysisstart")]
    operations = [
        migrations.CreateModel(
            name="TopicSnapshot",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("model_call_id", models.UUIDField(unique=True)),
                ("corpus_hash", models.CharField(max_length=64)),
                ("input_hash", models.CharField(max_length=64)),
                ("prompt_version", models.CharField(max_length=100)),
                ("config_version", models.CharField(max_length=100)),
                ("asset_refs", models.JSONField()),
                ("analysis_ids", models.JSONField()),
                ("local_refs", models.JSONField()),
                ("relation_ids", models.JSONField()),
                ("request_refs", models.JSONField()),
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
                        fields=("trip", "revision"), name="knowledge_topics_once"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="Topic",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("title", models.CharField(max_length=200)),
                ("summary", models.TextField()),
                ("active", models.BooleanField(default=True)),
                ("position", models.PositiveSmallIntegerField()),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="topics",
                        to="knowledge.topicsnapshot",
                    ),
                ),
            ],
            options={
                "ordering": ["position", "pk"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("snapshot", "position"), name="knowledge_topic_position"
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(title="") & ~models.Q(summary=""),
                        name="knowledge_topic_text",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="TopicMembership",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("member_ref", models.CharField(max_length=112)),
                (
                    "topic",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="members",
                        to="knowledge.topic",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("topic", "member_ref"), name="knowledge_topic_member_once"
                    ),
                    models.CheckConstraint(
                        condition=db.ref_syntax("member_ref", kinds=("asset", "object")),
                        name="knowledge_topic_member_kind",
                    ),
                ]
            },
        ),
    ]
