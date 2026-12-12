import uuid

import django.db.models.deletion
from django.db import migrations, models

FORWARD = """
CREATE FUNCTION travelbook_review_lineage_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    parent public.editorial_manuscript%ROWTYPE;
    reviewed public.editorial_manuscriptreview%ROWTYPE;
    target uuid;
BEGIN
    IF TG_TABLE_NAME = 'editorial_manuscriptreview' THEN
        IF TG_OP = 'INSERT' THEN target := NEW.manuscript_id;
        ELSE target := OLD.manuscript_id; END IF;
    ELSE
        IF TG_OP = 'INSERT' THEN target := NEW.generation_id;
        ELSE target := OLD.generation_id; END IF;
    END IF;
    SELECT * INTO parent FROM public.editorial_manuscript WHERE id = target;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'review lineage is written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.trips_trip WHERE id = parent.trip_id AND active) THEN
            RAISE EXCEPTION 'review lineage leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
        END IF;
        RETURN OLD;
    END IF;
    PERFORM 1 FROM public.trips_trip WHERE id = parent.trip_id AND active FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'review lineage needs an active trip' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'editorial_manuscriptreview' THEN
        IF NEW.identity->>'manuscript_id' IS DISTINCT FROM parent.id::text
            OR NEW.identity->>'manuscript_input_hash' IS DISTINCT FROM parent.input_hash
            OR NEW.identity->>'manuscript_version' IS DISTINCT FROM parent.version::text
            OR NEW.identity->>'plan_id' IS DISTINCT FROM parent.plan_id::text
            OR NEW.acceptance->>'structural_status' IS DISTINCT FROM 'accepted'
            OR jsonb_typeof(NEW.acceptance->'blocked') IS DISTINCT FROM 'boolean'
            OR NEW.acceptance->'human_approval' IS DISTINCT FROM 'false'::jsonb
            OR jsonb_typeof(NEW.output) IS DISTINCT FROM 'object'
            OR jsonb_typeof(NEW.admission) IS DISTINCT FROM 'object'
        THEN
            RAISE EXCEPTION 'review does not match manuscript'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT * INTO reviewed FROM public.editorial_manuscriptreview WHERE id = NEW.review_id;
        IF NOT FOUND OR reviewed.manuscript_id <> parent.id
            OR parent.identity ? 'rewrite'
            OR reviewed.acceptance->'blocked' IS DISTINCT FROM 'true'::jsonb
            OR NEW.writing_identity->'rewrite'->>'allowance_id' IS DISTINCT FROM NEW.id::text
            OR NEW.writing_identity->'rewrite'->>'generation_id' IS DISTINCT FROM parent.id::text
            OR NEW.writing_identity->'rewrite'->>'review_id' IS DISTINCT FROM reviewed.id::text
            OR NEW.writing_identity->>'plan_id' IS DISTINCT FROM parent.plan_id::text
        THEN
            RAISE EXCEPTION 'rewrite allowance does not match blocked generation root'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_review_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_manuscriptreview
    FOR EACH ROW EXECUTE FUNCTION travelbook_review_lineage_once();
CREATE TRIGGER editorial_rewrite_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_rewriteallowance
    FOR EACH ROW EXECUTE FUNCTION travelbook_review_lineage_once();

CREATE FUNCTION travelbook_manuscript_rewrite_pin() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.identity ? 'rewrite' THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.editorial_rewriteallowance a
            JOIN public.editorial_manuscript p ON p.id = a.generation_id
            JOIN public.editorial_manuscriptreview r ON r.id = a.review_id
            WHERE a.id::text = NEW.identity->'rewrite'->>'allowance_id'
              AND p.trip_id = NEW.trip_id AND p.plan_id = NEW.plan_id
              AND p.version + 1 = NEW.version
              AND r.manuscript_id = p.id
              AND a.writing_identity = NEW.identity - ARRAY['context_tokens','repair_bytes']
        ) THEN
            RAISE EXCEPTION 'replacement must consume its pinned rewrite allowance'
                USING ERRCODE = 'check_violation', CONSTRAINT = TG_NAME;
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER editorial_manuscript_rewrite_pin
    BEFORE INSERT ON editorial_manuscript
    FOR EACH ROW EXECUTE FUNCTION travelbook_manuscript_rewrite_pin();
"""

REVERSE = """
DROP TRIGGER editorial_manuscript_rewrite_pin ON editorial_manuscript;
DROP FUNCTION travelbook_manuscript_rewrite_pin();
DROP TRIGGER editorial_rewrite_once ON editorial_rewriteallowance;
DROP TRIGGER editorial_review_once ON editorial_manuscriptreview;
DROP FUNCTION travelbook_review_lineage_once();
"""


class Migration(migrations.Migration):
    dependencies = [("editorial", "0004_manuscript")]

    operations = [
        migrations.CreateModel(
            name="ManuscriptReview",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("job_id", models.UUIDField(unique=True)),
                ("identity", models.JSONField()),
                ("input_hash", models.CharField(max_length=64)),
                ("admission", models.JSONField()),
                ("model_call_id", models.UUIDField(unique=True)),
                ("response_digest", models.CharField(max_length=64)),
                ("output", models.JSONField()),
                ("acceptance", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "manuscript",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="reviews",
                        to="editorial.manuscript",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["manuscript", "input_hash"], name="editorial_review_input"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            input_hash__regex=r"^[0-9a-f]{64}$",
                            response_digest__regex=r"^[0-9a-f]{64}$",
                        ),
                        name="editorial_review_hashes",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="RewriteAllowance",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("round", models.PositiveIntegerField(default=1)),
                ("writing_identity", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "generation",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rewrite_allowances",
                        to="editorial.manuscript",
                    ),
                ),
                (
                    "review",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="editorial.manuscriptreview",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["generation", "round"], name="editorial_rewrite_round"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(round=1), name="editorial_rewrite_one"
                    ),
                ]
            },
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
