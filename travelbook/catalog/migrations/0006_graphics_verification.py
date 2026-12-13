"""Type-specific SVG verification. Retain the PR-20 photographic guard unchanged.

Reverse removes only PR-21 verification rows; immutable production history and
files survive, but the reserved local-* versions still require proofs under 0005.
"""

from django.db import migrations, models

FORWARD = """
DROP TRIGGER catalog_verification_owner ON catalog_productionverification;
CREATE TRIGGER catalog_verification_owner BEFORE INSERT ON catalog_productionverification
    FOR EACH ROW WHEN (NEW.production_version NOT LIKE 'local-pr21-svg-%')
    EXECUTE FUNCTION catalog_verification_insert_guard();

CREATE FUNCTION catalog_graphics_verification_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    r public.catalog_componentrequest%ROWTYPE;
    graphic jsonb;
    facts jsonb;
    refs jsonb;
    evidence jsonb;
    anchor jsonb;
BEGIN
    SELECT * INTO r FROM public.catalog_componentrequest WHERE id = NEW.request_id FOR UPDATE;
    IF NOT FOUND OR r.revision_id <> NEW.revision_id OR r.status <> 'queued'
        OR NOT EXISTS (
            SELECT 1 FROM public.trips_trip t
            JOIN public.trips_revision v ON v.trip_id = t.id
            WHERE t.id = r.trip_id AND t.active AND v.id = r.revision_id
                AND t.current_revision = v.number AND t.corpus_generation = NEW.corpus_generation
        )
        OR NOT EXISTS (
            SELECT 1 FROM public.catalog_lifecycleevent e WHERE e.request_id = r.id
                AND e.after = 'queued' AND e.admitted_key = NEW.admitted_key
                AND e.sequence = (
                    SELECT MAX(sequence) FROM public.catalog_lifecycleevent WHERE request_id = r.id
                )
        )
        OR r.type NOT IN ('I01','I02','I03','I05','I06','I07','I08','I09','V11')
        OR NEW.origin <> 'diagram' OR NEW.mask_data IS NOT NULL OR NEW.mask_hash <> ''
    THEN
        RAISE EXCEPTION 'graphic requires its current admitted request'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_owner';
    END IF;
    graphic := NEW.manifest->'graphic';
    facts := graphic->'renderer_options'->'facts';
    evidence := graphic->'evidence_hashes';
    IF NEW.manifest->>'type' IS DISTINCT FROM r.type
        OR NEW.manifest->'payload' IS DISTINCT FROM r.payload
        OR graphic->>'type' IS DISTINCT FROM r.type
        OR graphic->>'version' IS DISTINCT FROM NEW.production_version
        OR graphic->>'configuration_hash' IS DISTINCT FROM NEW.configuration_hash
        OR graphic->>'output_hash' IS DISTINCT FROM NEW.output_hash
        OR graphic->'request_binding'->>'request_id' IS DISTINCT FROM r.id::text
        OR graphic->'request_binding'->>'trip_id' IS DISTINCT FROM r.trip_id::text
        OR graphic->'request_binding'->>'revision' IS DISTINCT FROM (
            SELECT number::text FROM public.trips_revision WHERE id = r.revision_id
        )
        OR NEW.manifest->'sources' IS DISTINCT FROM NEW.source_hashes
        OR jsonb_typeof(evidence) IS DISTINCT FROM 'object'
        OR evidence = '{}'::jsonb
        OR EXISTS (SELECT 1 FROM jsonb_each_text(evidence) AS h
                   WHERE h.value !~ '^[0-9a-f]{64}$' OR h.value IS NULL)
        OR jsonb_typeof(graphic->'geometry') IS DISTINCT FROM 'object'
    THEN
        RAISE EXCEPTION 'graphic verification binding differs'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_binding';
    END IF;
    IF r.type IN ('I01','I02','I03','I05') AND NOT EXISTS (
        SELECT 1 FROM public.knowledge_claim c WHERE c.trip_id = r.trip_id
            AND 'claim:' || c.id::text = r.payload->>'claim_ref'
            AND evidence ? (r.payload->>'claim_ref')
    ) THEN
        RAISE EXCEPTION 'graphic claim binding differs'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_binding';
    END IF;
    IF r.type IN ('I07','I08','I09') AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(
            CASE WHEN r.type = 'I08' THEN r.payload->'steps' ELSE r.payload->'items' END
        ) AS item WHERE NOT EXISTS (
            SELECT 1 FROM public.knowledge_claim c WHERE c.trip_id = r.trip_id
                AND 'claim:' || c.id::text = item->>'claim_ref'
                AND evidence ? (item->>'claim_ref')
        )
    ) THEN
        RAISE EXCEPTION 'graphic item binding differs'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_binding';
    END IF;
    IF r.type = 'V11' AND (
        facts->>'supported' IS DISTINCT FROM 'true'
        OR COALESCE(jsonb_array_length(r.payload->'edges'), 0) NOT BETWEEN 1 AND 24
        OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(r.payload->'nodes') AS node
            CROSS JOIN LATERAL jsonb_array_elements_text(node->'source_refs') AS ref
            WHERE NOT evidence ? ref
        )
        OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(r.payload->'edges') AS edge
            CROSS JOIN LATERAL jsonb_array_elements_text(edge->'source_refs') AS ref
            WHERE NOT evidence ? ref
        )
    ) THEN
        RAISE EXCEPTION 'schematic relation binding differs'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_binding';
    END IF;
    IF r.type = 'I05' THEN
        anchor := facts->'anchor';
        IF anchor->>'subject_ref' IS DISTINCT FROM r.subject_ref
            OR anchor->>'scope_ref' IS DISTINCT FROM r.scope_ref
            OR NOT EXISTS (
                SELECT 1 FROM public.catalog_component c
                JOIN public.catalog_componentrequest p ON p.id = c.request_id
                JOIN public.catalog_productionrecord h ON h.component_id = c.id
                JOIN public.catalog_productionverification v ON v.request_id = p.id
                    AND v.admitted_key = h.cache_key
                WHERE p.trip_id = r.trip_id AND p.revision_id = r.revision_id
                    AND p.status = 'ready' AND c.active AND c.review_status <> 'rejected'
                    AND p.type IN ('V01','V07','V10')
                    AND 'component:' || c.id::text = anchor->>'component_ref'
                    AND c.content_hash = anchor->>'content_hash'
                    AND h.cache_key = anchor->>'cache_key'
                    AND h.production_version LIKE 'pr20-local-%'
                    AND evidence ? (anchor->>'component_ref')
            )
        THEN
            RAISE EXCEPTION 'displayed anchor binding differs'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_binding';
        END IF;
    END IF;
    IF r.type = 'I06' THEN
        SELECT jsonb_agg(item->'asset_ref' ORDER BY ord) INTO refs
            FROM jsonb_array_elements(NEW.source_hashes) WITH ORDINALITY AS x(item, ord);
        IF refs IS DISTINCT FROM r.payload->'asset_ids'
            OR facts->'sources' IS DISTINCT FROM NEW.source_hashes
            OR jsonb_array_length(NEW.source_hashes) NOT BETWEEN 1 AND 12
            OR jsonb_typeof(facts->'swatches') IS DISTINCT FROM 'array'
            OR jsonb_array_length(facts->'swatches') IS DISTINCT FROM (r.payload->>'count')::int
            OR EXISTS (
                SELECT 1 FROM jsonb_array_elements(NEW.source_hashes) AS item
                WHERE COALESCE(item->>'original_hash', '') !~ '^[0-9a-f]{64}$'
                    OR COALESCE(item->>'proxy_hash', '') !~ '^[0-9a-f]{64}$'
                    OR NOT evidence ? (item->>'asset_ref')
                    OR NOT EXISTS (
                        SELECT 1 FROM public.trips_asset a WHERE a.trip_id = r.trip_id
                            AND a.active AND a.status = 'ready'
                            AND 'asset:' || a.id::text = item->>'asset_ref'
                            AND a.content_hash = item->>'original_hash'
                    )
            )
        THEN
            RAISE EXCEPTION 'palette original binding differs'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_sources';
        END IF;
    ELSIF NEW.source_hashes <> '[]'::jsonb THEN
        RAISE EXCEPTION 'non-palette graphic has no photographic sources'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_graphics_sources';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_graphics_owner BEFORE INSERT ON catalog_productionverification
    FOR EACH ROW WHEN (NEW.production_version LIKE 'local-pr21-svg-%')
    EXECUTE FUNCTION catalog_graphics_verification_guard();

CREATE OR REPLACE FUNCTION catalog_required_verification_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.production_version LIKE 'local-pr21-svg-%' AND NOT EXISTS (
        SELECT 1 FROM public.catalog_component c
        WHERE c.id = NEW.component_id AND c.origin = 'diagram'
            AND c.type IN ('I01','I02','I03','I05','I06','I07','I08','I09','V11')
            AND c.file_key LIKE '%.svg'
    ) THEN
        RAISE EXCEPTION 'graphics production requires its SVG representation'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_required_verification';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.catalog_component c WHERE c.id = NEW.component_id
            AND c.file_key LIKE '%.svg'
    ) AND NEW.production_version NOT LIKE 'local-pr21-svg-%' THEN
        RAISE EXCEPTION 'SVG production requires the reserved version'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_required_verification';
    END IF;
    IF (NEW.production_version LIKE 'pr20-local-%' OR NEW.production_version LIKE 'local-%' OR EXISTS (
        SELECT 1 FROM public.catalog_productionverification v
        JOIN public.catalog_component c ON c.request_id = v.request_id
        WHERE c.id = NEW.component_id AND v.admitted_key = NEW.cache_key
    )) AND NOT EXISTS (
        SELECT 1 FROM public.catalog_productionverification v
        JOIN public.catalog_component c ON c.request_id = v.request_id
        WHERE c.id = NEW.component_id AND v.admitted_key = NEW.cache_key
            AND v.production_version = NEW.production_version
            AND v.configuration_hash = NEW.configuration_hash
            AND v.origin = c.origin AND v.output_hash = c.content_hash
    ) THEN
        RAISE EXCEPTION 'local production requires its downstream verification'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_required_verification';
    END IF;
    RETURN NEW;
END
$$;

"""

REVERSE = """
-- Only this migration's proofs are removed. A transactional, narrowly scoped
-- trigger suspension is necessary because even active-trip proofs are immutable.
ALTER TABLE catalog_productionverification DISABLE TRIGGER catalog_verification_delete;
DELETE FROM catalog_productionverification WHERE production_version LIKE 'local-pr21-svg-%';
ALTER TABLE catalog_productionverification ENABLE TRIGGER catalog_verification_delete;
DROP TRIGGER catalog_graphics_owner ON catalog_productionverification;
DROP FUNCTION catalog_graphics_verification_guard();
DROP TRIGGER catalog_verification_owner ON catalog_productionverification;
CREATE TRIGGER catalog_verification_owner BEFORE INSERT ON catalog_productionverification
    FOR EACH ROW EXECUTE FUNCTION catalog_verification_insert_guard();
CREATE OR REPLACE FUNCTION catalog_required_verification_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.production_version LIKE 'pr20-local-%' OR NEW.production_version LIKE 'local-%' OR EXISTS (
        SELECT 1 FROM public.catalog_productionverification v
        JOIN public.catalog_component c ON c.request_id = v.request_id
        WHERE c.id = NEW.component_id AND v.admitted_key = NEW.cache_key
    )) AND NOT EXISTS (
        SELECT 1 FROM public.catalog_productionverification v
        JOIN public.catalog_component c ON c.request_id = v.request_id
        WHERE c.id = NEW.component_id AND v.admitted_key = NEW.cache_key
            AND v.production_version = NEW.production_version
            AND v.configuration_hash = NEW.configuration_hash
            AND v.origin = c.origin AND v.output_hash = c.content_hash
    ) THEN
        RAISE EXCEPTION 'local production requires its downstream verification'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_required_verification';
    END IF;
    RETURN NEW;
END
$$;

"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0005_production_verification")]

    operations = [
        migrations.RemoveConstraint(
            model_name="productionverification", name="catalog_verification_shape"
        ),
        migrations.AddConstraint(
            model_name="productionverification",
            constraint=models.CheckConstraint(
                condition=models.Q(admitted_key__regex=r"^[0-9a-f]{64}$")
                & models.Q(request_digest__regex=r"^[0-9a-f]{64}$")
                & models.Q(semantic_hash__regex=r"^[0-9a-f]{64}$")
                & models.Q(configuration_hash__regex=r"^[0-9a-f]{64}$")
                & models.Q(output_hash__regex=r"^[0-9a-f]{64}$")
                & ~models.Q(verifier_version="")
                & (
                    models.Q(
                        origin__in=("document", "photo_crop"),
                        production_version__startswith="pr20-local-",
                    )
                    | models.Q(
                        origin="diagram",
                        production_version__startswith="local-pr21-svg-",
                        mask_hash="",
                        mask_data__isnull=True,
                    )
                ),
                name="catalog_verification_shape",
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
