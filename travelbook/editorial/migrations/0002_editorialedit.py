"""Historical input/output receipt for revisioned source edits."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("editorial", "0001_knowledgesnapshot"),
        ("trips", "0003_editorial_revision"),
    ]
    operations = [
        migrations.CreateModel(
            name="EditorialEdit",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("key", models.CharField(max_length=100)),
                ("body_hash", models.CharField(max_length=64)),
                ("changes", models.JSONField()),
                ("response", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
                (
                    "source",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="outgoing_edits",
                        to="editorial.knowledgesnapshot",
                    ),
                ),
                (
                    "result",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="incoming_edit",
                        to="editorial.knowledgesnapshot",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("trip", "key"), name="editorial_edit_key"),
                    models.CheckConstraint(
                        condition=models.Q(body_hash__regex=r"^[0-9a-f]{64}$"),
                        name="editorial_edit_hash",
                    ),
                ],
            },
        ),
    ]
