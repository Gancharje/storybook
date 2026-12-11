import uuid

import django.db.models.deletion
from django.db import migrations, models

# Match the written-once evidence rule. Deletion of a tombstoned project is
# allowed; ordinary deletion and even a raw SQL UPDATE of a snapshot are not.
FUNCTION = """
CREATE FUNCTION travelbook_snapshot_written_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.trips_revision
            WHERE id = NEW.revision_id AND trip_id = NEW.trip_id
        ) THEN
            RAISE EXCEPTION 'snapshot revision must belong to its trip'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'snapshot is written once: an UPDATE is refused'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM public.trips_trip WHERE id = OLD.trip_id AND active) THEN
        RAISE EXCEPTION 'snapshot leaves only with a deleted trip'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN OLD;
END
$$
"""

TRIGGER = """
CREATE TRIGGER editorial_snapshot_written_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_knowledgesnapshot
    FOR EACH ROW EXECUTE FUNCTION travelbook_snapshot_written_once()
"""


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("trips", "0003_corpus_generation"),
    ]

    operations = [
        migrations.CreateModel(
            name="KnowledgeSnapshot",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("version", models.PositiveBigIntegerField()),
                ("schema_version", models.PositiveIntegerField()),
                ("corpus_generation", models.PositiveBigIntegerField()),
                ("digest", models.CharField(max_length=64)),
                ("document", models.JSONField()),
                ("source_index", models.JSONField()),
                ("diagnostics", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
            ],
            options={
                "ordering": ["trip_id", "version"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("trip", "version"), name="editorial_snapshot_version"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(version__gte=1, schema_version__gte=1),
                        name="editorial_snapshot_positive_versions",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(digest__regex=r"^[0-9a-f]{64}$"),
                        name="editorial_snapshot_digest",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Func(
                                models.F("document"),
                                function="check",
                                template="jsonb_typeof(%(expressions)s) IN ('object')",
                                output_field=models.BooleanField(),
                            )
                            & models.Func(
                                models.F("source_index"),
                                function="check",
                                template="jsonb_typeof(%(expressions)s) IN ('object')",
                                output_field=models.BooleanField(),
                            )
                            & models.Func(
                                models.F("diagnostics"),
                                function="check",
                                template="jsonb_typeof(%(expressions)s) IN ('array')",
                                output_field=models.BooleanField(),
                            )
                        ),
                        name="editorial_snapshot_json",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FUNCTION, "DROP FUNCTION IF EXISTS travelbook_snapshot_written_once()"),
        migrations.RunSQL(
            TRIGGER,
            "DROP TRIGGER IF EXISTS editorial_snapshot_written_once ON editorial_knowledgesnapshot",
        ),
    ]
