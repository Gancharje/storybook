"""Downstream verification, independent of the semantic Evidence manifest.

Additive, no backfill. Reverse drops downstream proofs and private mask data,
but preserves requests, files, components and existing production history.
Reapplying cannot certify those pr20-local productions: their immutable version
requires the missing proof, so they fail closed and need owner replacement.
"""

import django.db.models.deletion
from django.db import migrations, models

from travelbook.core import db

FORWARD = """
CREATE FUNCTION catalog_verification_insert_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    r public.catalog_componentrequest%ROWTYPE;
    refs jsonb;
BEGIN
    SELECT * INTO r FROM public.catalog_componentrequest
        WHERE id = NEW.request_id FOR UPDATE;
    IF NOT FOUND OR r.revision_id <> NEW.revision_id OR r.status <> 'queued'
        OR NOT EXISTS (
            SELECT 1 FROM public.trips_trip t
            JOIN public.trips_revision v ON v.trip_id = t.id
            WHERE t.id = r.trip_id AND t.active AND v.id = r.revision_id
                AND t.current_revision = v.number
                AND t.corpus_generation = NEW.corpus_generation
        )
        OR NOT EXISTS (
            SELECT 1 FROM public.catalog_lifecycleevent e
            WHERE e.request_id = r.id AND e.after = 'queued'
                AND e.admitted_key = NEW.admitted_key
                AND e.sequence = (
                    SELECT MAX(sequence) FROM public.catalog_lifecycleevent WHERE request_id = r.id
                )
        )
        OR r.type NOT IN ('V01','V02','V06','V07','V10','V12')
        OR (r.type = 'V02') IS DISTINCT FROM (NEW.mask_data IS NOT NULL)
        OR (NEW.mask_data IS NOT NULL AND octet_length(NEW.mask_data) NOT BETWEEN 1 AND 67108864)
        OR (r.type IN ('V02','V06','V10') AND NEW.origin <> 'photo_crop')
    THEN
        RAISE EXCEPTION 'verification requires its own current admitted request'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_verification_owner';
    END IF;
    SELECT jsonb_agg(item->'asset_ref' ORDER BY ord) INTO refs
        FROM jsonb_array_elements(NEW.source_hashes) WITH ORDINALITY AS x(item, ord);
    IF refs IS DISTINCT FROM (
        CASE WHEN r.type = 'V06' THEN r.payload->'asset_ids'
             ELSE jsonb_build_array(r.payload->'asset_id') END
    ) OR EXISTS (
        SELECT 1 FROM jsonb_array_elements(NEW.source_hashes) AS item
        WHERE COALESCE(item->>'original_hash', '') !~ '^[0-9a-f]{64}$'
            OR COALESCE(item->>'proxy_hash', '') !~ '^[0-9a-f]{64}$'
            OR NOT EXISTS (
                SELECT 1 FROM public.trips_asset a WHERE a.trip_id = r.trip_id
                    AND a.active AND a.status = 'ready'
                    AND 'asset:' || a.id::text = item->>'asset_ref'
                    AND a.content_hash = item->>'original_hash'
            )
    ) THEN
        RAISE EXCEPTION 'verification must preserve the admitted original identities'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_verification_sources';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_verification_owner BEFORE INSERT ON catalog_productionverification
    FOR EACH ROW EXECUTE FUNCTION catalog_verification_insert_guard();
CREATE TRIGGER catalog_verification_once BEFORE UPDATE ON catalog_productionverification
    FOR EACH ROW EXECUTE FUNCTION catalog_history_once();

CREATE FUNCTION catalog_verification_delete_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.catalog_componentrequest r JOIN public.trips_trip t ON t.id = r.trip_id
        WHERE r.id = OLD.request_id AND t.active
    ) THEN
        RAISE EXCEPTION 'verification leaves only with a deleted trip'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = 'catalog_verification_once';
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER catalog_verification_delete BEFORE DELETE ON catalog_productionverification
    FOR EACH ROW EXECUTE FUNCTION catalog_verification_delete_guard();

-- New production versions are reserved. A surviving pr20-local production
-- never becomes legacy merely because its downstream proof is unavailable.
CREATE FUNCTION catalog_required_verification_guard() RETURNS trigger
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
CREATE TRIGGER catalog_required_verification BEFORE INSERT ON catalog_productionrecord
    FOR EACH ROW EXECUTE FUNCTION catalog_required_verification_guard();
"""

REVERSE = """
DROP TRIGGER catalog_required_verification ON catalog_productionrecord;
DROP FUNCTION catalog_required_verification_guard();
DROP TRIGGER catalog_verification_delete ON catalog_productionverification;
DROP FUNCTION catalog_verification_delete_guard();
DROP TRIGGER catalog_verification_once ON catalog_productionverification;
DROP TRIGGER catalog_verification_owner ON catalog_productionverification;
DROP FUNCTION catalog_verification_insert_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0004_lineage_ownership"), ("trips", "0004_editorial_revision")]

    operations = [
        migrations.CreateModel(
            name="ProductionVerification",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("corpus_generation", models.PositiveBigIntegerField()),
                ("admitted_key", models.CharField(max_length=64)),
                (
                    "origin",
                    models.CharField(
                        max_length=12,
                        choices=[
                            ("document", "Document"),
                            ("photo_crop", "Crop of a photo"),
                            ("diagram", "Diagram"),
                            ("generated", "Generated"),
                            ("decorative", "Decorative"),
                            ("text", "Text"),
                        ],
                    ),
                ),
                ("request_digest", models.CharField(max_length=64)),
                ("source_hashes", models.JSONField()),
                ("semantic_hash", models.CharField(max_length=64)),
                ("configuration_hash", models.CharField(max_length=64)),
                ("manifest", models.JSONField()),
                ("output_hash", models.CharField(max_length=64)),
                ("verifier_version", models.CharField(max_length=100)),
                ("production_version", models.CharField(max_length=100)),
                ("mask_hash", models.CharField(blank=True, max_length=64)),
                ("mask_data", models.BinaryField(null=True, editable=False)),
                ("verified_at", models.DateTimeField(auto_now_add=True)),
                (
                    "request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="verifications",
                        to="catalog.componentrequest",
                    ),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["request", "admitted_key"], name="catalog_verification_identity"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(admitted_key__regex=r"^[0-9a-f]{64}$")
                        & models.Q(request_digest__regex=r"^[0-9a-f]{64}$")
                        & models.Q(semantic_hash__regex=r"^[0-9a-f]{64}$")
                        & models.Q(configuration_hash__regex=r"^[0-9a-f]{64}$")
                        & models.Q(output_hash__regex=r"^[0-9a-f]{64}$")
                        & models.Q(origin__in=("document", "photo_crop"))
                        & ~models.Q(verifier_version="")
                        & models.Q(production_version__startswith="pr20-local-"),
                        name="catalog_verification_shape",
                    ),
                    models.CheckConstraint(
                        condition=db.json_is("source_hashes", "array")
                        & db.json_is("manifest", "object"),
                        name="catalog_verification_json",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(mask_hash="", mask_data__isnull=True)
                        | models.Q(mask_hash__regex=r"^[0-9a-f]{64}$", mask_data__isnull=False),
                        name="catalog_verification_mask",
                    ),
                ]
            },
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
