import uuid

import django.db.models.deletion
from django.db import migrations, models

# The parent stores the raw checkpoint and canonical acceptance. The rows
# cannot be changed after publication; deferred completeness runs at commit.
FORWARD = """
CREATE FUNCTION travelbook_manuscript_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    p public.editorial_editorialplan%ROWTYPE;
    u jsonb;
    a jsonb;
    c jsonb;
    spec jsonb;
    b jsonb;
    i integer;
    j integer;
    expected_calls integer;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'manuscript is written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.trips_trip WHERE id = OLD.trip_id AND active) THEN
            RAISE EXCEPTION 'manuscript leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
        END IF;
        RETURN OLD;
    END IF;
    PERFORM 1 FROM public.trips_trip WHERE id = NEW.trip_id AND active FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'manuscript needs an active trip' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.version <> (
        SELECT COALESCE(MAX(version), 0) + 1
        FROM public.editorial_manuscript WHERE trip_id = NEW.trip_id
    ) THEN
        RAISE EXCEPTION 'manuscript version must be next' USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO p FROM public.editorial_editorialplan WHERE id = NEW.plan_id;
    IF NOT FOUND OR p.trip_id <> NEW.trip_id
        OR NEW.identity->>'plan_id' IS DISTINCT FROM p.id::text
        OR NEW.identity->>'plan_input_hash' IS DISTINCT FROM p.input_hash
        OR NEW.identity->>'revision' IS DISTINCT FROM p.revision::text
        OR NEW.acceptance->>'structural_status' IS DISTINCT FROM 'accepted'
        OR NEW.acceptance->>'acceptance_limit' IS DISTINCT FROM p.acceptance_limit
        OR jsonb_typeof(NEW.identity->'band_pin') IS DISTINCT FROM 'object'
        OR NEW.acceptance->'band_pin' IS DISTINCT FROM NEW.identity->'band_pin'
        OR jsonb_typeof(NEW.checkpoints) IS DISTINCT FROM 'array'
        OR jsonb_typeof(NEW.acceptance->'units') IS DISTINCT FROM 'array'
        OR jsonb_array_length(NEW.checkpoints) <> jsonb_array_length(p.document->'units')
        OR jsonb_array_length(NEW.acceptance->'units') <> jsonb_array_length(p.document->'units')
    THEN
        RAISE EXCEPTION 'manuscript plan or acceptance pin does not match'
            USING ERRCODE = 'check_violation';
    END IF;
    FOR i IN 0 .. jsonb_array_length(p.document->'units') - 1 LOOP
        u := p.document->'units'->i;
        a := NEW.acceptance->'units'->i;
        c := NEW.checkpoints->i;
        expected_calls := CASE WHEN jsonb_array_length(u->'texts') = 0 THEN 0 ELSE 1 END;
        IF a->>'unit_ref' IS DISTINCT FROM 'unit:' || (u->>'local_id')
            OR c->'output'->>'unit_ref' IS DISTINCT FROM a->>'unit_ref'
            OR a->>'structural_status' IS DISTINCT FROM 'accepted'
            OR a->>'acceptance_limit' IS DISTINCT FROM p.acceptance_limit
            OR a->'band_pin' IS DISTINCT FROM NEW.identity->'band_pin'
            OR jsonb_typeof(a->'blocks') IS DISTINCT FROM 'array'
            OR jsonb_typeof(c->'output'->'blocks') IS DISTINCT FROM 'array'
            OR jsonb_typeof(c->'model_call_ids') IS DISTINCT FROM 'array'
            OR jsonb_array_length(a->'blocks') <> jsonb_array_length(u->'texts')
            OR jsonb_array_length(c->'output'->'blocks') <> jsonb_array_length(u->'texts')
            OR jsonb_array_length(c->'model_call_ids') <> expected_calls
        THEN
            RAISE EXCEPTION 'manuscript must contain every expected unit and spec'
                USING ERRCODE = 'check_violation';
        END IF;
        FOR j IN 0 .. jsonb_array_length(u->'texts') - 1 LOOP
            spec := u->'texts'->j;
            b := a->'blocks'->j;
            IF b->>'spec_local_id' IS DISTINCT FROM spec->>'local_id'
                OR b->>'type' IS DISTINCT FROM spec->>'type'
                OR b->>'role' IS DISTINCT FROM spec->>'role'
                OR b->>'subject_ref' IS DISTINCT FROM spec->>'subject_ref'
                OR b->>'scope_ref' IS DISTINCT FROM spec->>'scope_ref'
                OR b->>'word_band' IS DISTINCT FROM spec->>'word_band'
                OR NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(c->'output'->'blocks') raw
                    WHERE raw = b - ARRAY['type','role','subject_ref','scope_ref','word_band']
                )
            THEN
                RAISE EXCEPTION 'manuscript block does not match spec and raw response'
                    USING ERRCODE = 'check_violation',
                          CONSTRAINT = 'editorial_manuscript_raw_response';
            END IF;
        END LOOP;
    END LOOP;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_manuscript_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_manuscript
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_once();

CREATE FUNCTION travelbook_manuscript_block_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'manuscript block is written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (
            SELECT 1 FROM public.editorial_manuscript m
            JOIN public.trips_trip t ON t.id = m.trip_id WHERE m.id = OLD.manuscript_id AND t.active
        ) THEN
            RAISE EXCEPTION 'manuscript block leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
        END IF;
        RETURN OLD;
    END IF;
    -- Report the positional conflict independently of other block checks.
    IF EXISTS (
        SELECT 1 FROM public.editorial_manuscriptblock b
        WHERE b.manuscript_id = NEW.manuscript_id AND b.unit_id = NEW.unit_id
          AND b.position = NEW.position
    ) THEN
        RAISE EXCEPTION 'manuscript block position already occupied'
            USING ERRCODE = 'unique_violation', CONSTRAINT = 'editorial_block_position';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.editorial_manuscript m
        JOIN public.editorial_editorialunit u ON u.plan_id = m.plan_id
        JOIN public.editorial_editorialplan p ON p.id = m.plan_id
        JOIN public.catalog_component c ON c.id = NEW.component_id
        JOIN public.catalog_componentrequest r ON r.id = c.request_id
        JOIN public.trips_revision rev ON rev.id = r.revision_id
        WHERE m.id = NEW.manuscript_id AND u.id = NEW.unit_id
          AND m.acceptance->'units'->u.position->'blocks'->NEW.position = NEW.document
          AND NEW.document->>'spec_local_id' = NEW.spec_local_id
          AND r.trip_id = m.trip_id AND rev.number = p.revision
          AND r.producer = 'L5' AND r.type = NEW.document->>'type'
          AND r.role = NEW.document->>'role'
          AND r.source_refs = NEW.document->'source_refs'
          AND r.payload->'source_refs' = r.source_refs
          AND r.payload->>'text' = NEW.document->>'text'
          AND c.text = NEW.document->>'text' AND c.type = r.type AND c.role = r.role
          AND c.subject_ref = r.subject_ref AND c.origin = 'text'
          AND r.dependencies = NEW.document->'visual_links'
          AND c.provenance->>'model_call' =
              m.checkpoints->u.position->'model_call_ids'->>0
          AND r.scope_ref = CASE
              WHEN NEW.document->>'scope_ref' LIKE 'unit:%' THEN
                (SELECT 'unit:' || su.id::text FROM public.editorial_editorialunit su
                 WHERE su.plan_id = p.id AND 'unit:' || su.local_id = NEW.document->>'scope_ref')
              ELSE NEW.document->>'scope_ref' END
          AND r.subject_ref = CASE
              WHEN NEW.document->>'subject_ref' LIKE 'unit:%' THEN
                (SELECT 'unit:' || su.id::text FROM public.editorial_editorialunit su
                 WHERE su.plan_id = p.id
                   AND 'unit:' || su.local_id = NEW.document->>'subject_ref')
              ELSE NEW.document->>'subject_ref' END
    ) THEN
        RAISE EXCEPTION 'manuscript block must match accepted position and catalog component'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_manuscript_block_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_manuscriptblock
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_block_once();

CREATE FUNCTION travelbook_manuscript_complete() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.editorial_manuscript WHERE id = NEW.id)
        AND (SELECT COUNT(*) FROM public.editorial_manuscriptblock WHERE manuscript_id = NEW.id)
        <> (SELECT COALESCE(SUM(jsonb_array_length(u->'blocks')), 0)
            FROM jsonb_array_elements(NEW.acceptance->'units') u)
    THEN
        RAISE EXCEPTION 'manuscript must have every expected block'
            USING ERRCODE = 'check_violation', CONSTRAINT = TG_NAME;
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER editorial_manuscript_complete
    AFTER INSERT ON editorial_manuscript DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_complete();

CREATE FUNCTION travelbook_manuscript_catalog_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    linked boolean;
BEGIN
    IF TG_TABLE_NAME = 'catalog_component' THEN
        SELECT EXISTS (
            SELECT 1 FROM public.editorial_manuscriptblock b
            JOIN public.editorial_manuscript m ON m.id = b.manuscript_id
            JOIN public.trips_trip t ON t.id = m.trip_id
            WHERE b.component_id = OLD.id AND t.active
        ) INTO linked;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM public.editorial_manuscriptblock b
            JOIN public.catalog_component c ON c.id = b.component_id
            JOIN public.editorial_manuscript m ON m.id = b.manuscript_id
            JOIN public.trips_trip t ON t.id = m.trip_id
            WHERE c.request_id = OLD.id AND t.active
        ) INTO linked;
    END IF;
    IF linked THEN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'published manuscript catalog content cannot be deleted'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
        END IF;
        -- Allow only lifecycle metadata to change. New columns are immutable
        -- by default; provenance, content, identity and evidence stay frozen.
        IF TG_TABLE_NAME = 'catalog_component' THEN
            IF (to_jsonb(NEW) - ARRAY['review_status','active','updated_at'])
                IS DISTINCT FROM
                (to_jsonb(OLD) - ARRAY['review_status','active','updated_at'])
            THEN
                RAISE EXCEPTION 'published manuscript component content is written once'
                    USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
            END IF;
        ELSE
            IF (to_jsonb(NEW) - ARRAY['status','priority','activation','updated_at'])
                IS DISTINCT FROM
                (to_jsonb(OLD) - ARRAY['status','priority','activation','updated_at'])
            THEN
                RAISE EXCEPTION 'published manuscript request content is written once'
                    USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
            END IF;
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_manuscript_component_once
    BEFORE UPDATE OR DELETE ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_catalog_once();
CREATE TRIGGER editorial_manuscript_request_once
    BEFORE UPDATE OR DELETE ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_catalog_once();
"""

REVERSE = """
DROP TRIGGER editorial_manuscript_request_once ON catalog_componentrequest;
DROP TRIGGER editorial_manuscript_component_once ON catalog_component;
DROP FUNCTION travelbook_manuscript_catalog_once();
DROP TRIGGER editorial_manuscript_complete ON editorial_manuscript;
DROP FUNCTION travelbook_manuscript_complete();
DROP TRIGGER editorial_manuscript_block_once ON editorial_manuscriptblock;
DROP FUNCTION travelbook_manuscript_block_once();
DROP TRIGGER editorial_manuscript_once ON editorial_manuscript;
DROP FUNCTION travelbook_manuscript_once();
WITH blocks AS (
    DELETE FROM editorial_manuscriptblock RETURNING component_id
), components AS (
    DELETE FROM catalog_component WHERE id IN (SELECT component_id FROM blocks)
    RETURNING request_id
)
DELETE FROM catalog_componentrequest WHERE id IN (SELECT request_id FROM components);
SET CONSTRAINTS ALL IMMEDIATE;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0001_initial"),
        ("editorial", "0003_editorial_plan"),
    ]

    operations = [
        migrations.CreateModel(
            name="Manuscript",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("version", models.PositiveBigIntegerField()),
                ("job_id", models.UUIDField(unique=True)),
                ("input_hash", models.CharField(max_length=64)),
                ("identity", models.JSONField()),
                ("checkpoints", models.JSONField()),
                ("acceptance", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="editorial.editorialplan"
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="trips.trip"),
                ),
            ],
            options={
                "ordering": ["trip_id", "version"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=["trip", "version"], name="editorial_manuscript_version"
                    ),
                    models.UniqueConstraint(
                        fields=["trip", "input_hash"], name="editorial_manuscript_input"
                    ),
                    models.UniqueConstraint(
                        models.F("trip"),
                        models.Func(
                            "identity",
                            template="(%(expressions)s - ARRAY['context_tokens','repair_bytes'])",
                            output_field=models.JSONField(),
                        ),
                        name="editorial_manuscript_identity",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$"),
                        name="editorial_manuscript_hash",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(version__gte=1), name="editorial_manuscript_positive"
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="ManuscriptBlock",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("position", models.PositiveIntegerField()),
                ("spec_local_id", models.CharField(max_length=100)),
                ("document", models.JSONField()),
                (
                    "component",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="catalog.component"
                    ),
                ),
                (
                    "manuscript",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="blocks",
                        to="editorial.manuscript",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="editorial.editorialunit"
                    ),
                ),
            ],
            options={
                "ordering": ["unit__position", "position"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=["manuscript", "unit", "position"], name="editorial_block_position"
                    ),
                    models.UniqueConstraint(
                        fields=["manuscript", "spec_local_id"], name="editorial_block_spec"
                    ),
                ],
            },
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
