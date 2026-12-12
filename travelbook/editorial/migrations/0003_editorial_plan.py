import uuid

import django.db.models.deletion
from django.db import migrations, models

# Both tables are immutable. The unit INSERT must match one entry of the
# accepted document, and a deferred check refuses a partial set at commit.
FORWARD = """
CREATE FUNCTION travelbook_editorial_plan_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'editorial plan is written once' USING ERRCODE = 'restrict_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.trips_trip WHERE id = OLD.trip_id AND active) THEN
            RAISE EXCEPTION 'editorial plan leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.editorial_knowledgesnapshot s
        JOIN public.trips_revision r ON r.id = s.revision_id
        WHERE s.id = NEW.snapshot_id AND s.trip_id = NEW.trip_id
          AND s.version = NEW.snapshot_version AND s.digest = NEW.snapshot_digest
          AND s.corpus_generation = NEW.corpus_generation
          AND s.schema_version = NEW.snapshot_schema_version AND r.number = NEW.revision
    ) THEN
        RAISE EXCEPTION 'editorial plan snapshot pin does not match'
            USING ERRCODE = 'check_violation';
    END IF;
    IF jsonb_typeof(NEW.document->'units') IS DISTINCT FROM 'array'
        OR jsonb_array_length(NEW.document->'units') < 1 THEN
        RAISE EXCEPTION 'editorial plan needs units' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT local_id FROM (
            SELECT u->>'local_id' AS local_id
            FROM jsonb_array_elements(NEW.document->'units') AS u
            UNION ALL
            SELECT t->>'local_id' AS local_id
            FROM jsonb_array_elements(NEW.document->'units') AS u
            CROSS JOIN LATERAL jsonb_array_elements(u->'texts') AS t
        ) ids GROUP BY local_id HAVING COUNT(*) > 1 OR local_id IS NULL
    ) THEN
        RAISE EXCEPTION 'editorial plan local IDs must be unique'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_plan_written_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_editorialplan
    FOR EACH ROW EXECUTE FUNCTION travelbook_editorial_plan_once();

CREATE FUNCTION travelbook_editorial_unit_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'editorial unit is written once' USING ERRCODE = 'restrict_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (
            SELECT 1 FROM public.editorial_editorialplan p
            JOIN public.trips_trip t ON t.id = p.trip_id WHERE p.id = OLD.plan_id AND t.active
        ) THEN
            RAISE EXCEPTION 'editorial unit leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.editorial_editorialplan p WHERE p.id = NEW.plan_id
          AND p.document->'units'->NEW.position = NEW.document
          AND NEW.document->>'local_id' = NEW.local_id
    ) THEN
        RAISE EXCEPTION 'editorial unit must match the accepted position'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_unit_written_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_editorialunit
    FOR EACH ROW EXECUTE FUNCTION travelbook_editorial_unit_once();

CREATE FUNCTION travelbook_editorial_plan_complete() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.editorial_editorialplan WHERE id = NEW.id)
        AND (SELECT COUNT(*) FROM public.editorial_editorialunit WHERE plan_id = NEW.id)
            <> jsonb_array_length(NEW.document->'units') THEN
        RAISE EXCEPTION 'editorial plan must have every unit'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER editorial_plan_complete
    AFTER INSERT ON editorial_editorialplan DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION travelbook_editorial_plan_complete();
"""

REVERSE = """
DROP TRIGGER editorial_plan_complete ON editorial_editorialplan;
DROP FUNCTION travelbook_editorial_plan_complete();
DROP TRIGGER editorial_unit_written_once ON editorial_editorialunit;
DROP FUNCTION travelbook_editorial_unit_once();
DROP TRIGGER editorial_plan_written_once ON editorial_editorialplan;
DROP FUNCTION travelbook_editorial_plan_once();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("editorial", "0002_correction"),
    ]

    operations = [
        migrations.CreateModel(
            name="EditorialPlan",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("snapshot_version", models.PositiveBigIntegerField()),
                ("snapshot_digest", models.CharField(max_length=64)),
                ("corpus_generation", models.PositiveBigIntegerField()),
                ("snapshot_schema_version", models.PositiveIntegerField()),
                ("revision", models.PositiveIntegerField()),
                ("model_id", models.CharField(max_length=128)),
                ("prompt_version", models.CharField(max_length=64)),
                ("schema_digest", models.CharField(max_length=64)),
                ("config_version", models.CharField(max_length=64)),
                ("assembly_version", models.CharField(max_length=64)),
                ("output_tokens", models.PositiveIntegerField()),
                ("response_format", models.JSONField(null=True)),
                ("execution_mode", models.CharField(max_length=7)),
                ("request_digest", models.CharField(max_length=64)),
                ("input_hash", models.CharField(max_length=64, unique=True)),
                ("model_call_ids", models.JSONField()),
                ("structural_status", models.CharField(default="accepted", max_length=8)),
                ("acceptance_limit", models.TextField()),
                ("document", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="editorial.knowledgesnapshot",
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(structural_status="accepted"),
                        name="editorial_plan_structural",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            snapshot_version__gte=1,
                            snapshot_schema_version__gte=1,
                            revision__gte=1,
                            output_tokens__gte=1,
                        ),
                        name="editorial_plan_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(execution_mode__in=("offline", "live")),
                        name="editorial_plan_execution_mode",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            snapshot_digest__regex=r"^[0-9a-f]{64}$",
                            prompt_version__regex=r"^[0-9a-f]{64}$",
                            schema_digest__regex=r"^[0-9a-f]{64}$",
                            config_version__regex=r"^[0-9a-f]{64}$",
                            request_digest__regex=r"^[0-9a-f]{64}$",
                            input_hash__regex=r"^[0-9a-f]{64}$",
                        ),
                        name="editorial_plan_hashes",
                    ),
                    models.CheckConstraint(
                        condition=models.Func(
                            models.F("document"),
                            function="check",
                            template="jsonb_typeof(%(expressions)s) IN ('object')",
                            output_field=models.BooleanField(),
                        )
                        & models.Func(
                            models.F("model_call_ids"),
                            function="check",
                            template="jsonb_typeof(%(expressions)s) IN ('array')",
                            output_field=models.BooleanField(),
                        )
                        & models.Func(
                            models.F("model_call_ids"),
                            function="check",
                            template="jsonb_array_length(%(expressions)s) >= 1",
                            output_field=models.BooleanField(),
                        ),
                        name="editorial_plan_json",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="EditorialUnit",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("position", models.PositiveIntegerField()),
                ("local_id", models.CharField(max_length=100)),
                ("document", models.JSONField()),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="units",
                        to="editorial.editorialplan",
                    ),
                ),
            ],
            options={
                "ordering": ["position"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=["plan", "position"], name="editorial_unit_position"
                    ),
                    models.UniqueConstraint(
                        fields=["plan", "local_id"], name="editorial_unit_local_id"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(local_id__regex=r"^[A-Za-z0-9_-]{1,100}$"),
                        name="editorial_unit_id",
                    ),
                    models.CheckConstraint(
                        condition=models.Func(
                            models.F("document"),
                            function="check",
                            template="jsonb_typeof(%(expressions)s) IN ('object')",
                            output_field=models.BooleanField(),
                        ),
                        name="editorial_unit_json",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
