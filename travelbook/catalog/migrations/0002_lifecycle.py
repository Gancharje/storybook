"""Keep legacy catalog/manuscript rows untouched; add immutable production history."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

STATES = [
    ("candidate", "Candidate"),
    ("approved", "Approved"),
    ("queued", "Queued"),
    ("ready", "Ready"),
    ("failed", "Failed"),
    ("excluded", "Excluded"),
]

FORWARD = """
CREATE FUNCTION catalog_history_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'catalog history is written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER catalog_event_once BEFORE UPDATE ON catalog_lifecycleevent
    FOR EACH ROW EXECUTE FUNCTION catalog_history_once();
CREATE TRIGGER catalog_replacement_once BEFORE UPDATE ON catalog_replacement
    FOR EACH ROW EXECUTE FUNCTION catalog_history_once();
CREATE TRIGGER catalog_production_once BEFORE UPDATE ON catalog_productionrecord
    FOR EACH ROW EXECUTE FUNCTION catalog_history_once();

CREATE FUNCTION catalog_validated_content_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - ARRAY['review_status','active','updated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['review_status','active','updated_at'])
    THEN
        RAISE EXCEPTION 'component content is written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    RETURN NEW;
END
$$;
-- Sort after the existing manuscript trigger, whose contract is unchanged.
CREATE TRIGGER zz_catalog_component_once BEFORE UPDATE ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION catalog_validated_content_once();

CREATE FUNCTION catalog_managed_request() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    e public.catalog_lifecycleevent%ROWTYPE;
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.catalog_productionrecord p
        JOIN public.catalog_component c ON c.id = p.component_id
        WHERE c.request_id = OLD.id
    ) AND (to_jsonb(NEW) - ARRAY['status','updated_at'])
          IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status','updated_at'])
    THEN
        RAISE EXCEPTION 'validated request inputs are written once'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        SELECT * INTO e FROM public.catalog_lifecycleevent
            WHERE request_id = OLD.id ORDER BY sequence DESC LIMIT 1;
        IF FOUND AND (e.before IS DISTINCT FROM OLD.status OR e.after IS DISTINCT FROM NEW.status)
        THEN
            RAISE EXCEPTION 'managed request status requires a lifecycle event'
                USING ERRCODE = 'check_violation', CONSTRAINT = TG_NAME;
        END IF;
        IF NEW.status = 'ready' AND NOT EXISTS (
            SELECT 1 FROM public.catalog_productionrecord p
            JOIN public.catalog_component c ON c.id = p.component_id
            WHERE c.request_id = OLD.id AND c.active AND c.review_status <> 'rejected'
        ) THEN
            RAISE EXCEPTION 'ready requires validated actual content'
                USING ERRCODE = 'check_violation', CONSTRAINT = TG_NAME;
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER zz_catalog_managed_request BEFORE UPDATE ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION catalog_managed_request();
"""

REVERSE = """
DROP TRIGGER zz_catalog_managed_request ON catalog_componentrequest;
DROP FUNCTION catalog_managed_request();
DROP TRIGGER zz_catalog_component_once ON catalog_component;
DROP FUNCTION catalog_validated_content_once();
DROP TRIGGER catalog_production_once ON catalog_productionrecord;
DROP TRIGGER catalog_replacement_once ON catalog_replacement;
DROP TRIGGER catalog_event_once ON catalog_lifecycleevent;
DROP FUNCTION catalog_history_once();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="LifecycleEvent",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("before", models.CharField(choices=STATES, max_length=12)),
                ("after", models.CharField(choices=STATES, max_length=12)),
                ("sequence", models.PositiveIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "attempt",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        to="catalog.lifecycleevent",
                    ),
                ),
                (
                    "request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="events",
                        to="catalog.componentrequest",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["request", "sequence"], name="catalog_event_sequence"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            before__in=[value for value, label in STATES],
                            after__in=[value for value, label in STATES],
                        ),
                        name="catalog_event_states",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Replacement",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "predecessor",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="replacement",
                        to="catalog.componentrequest",
                    ),
                ),
                (
                    "successor",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="replaces",
                        to="catalog.componentrequest",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=~models.Q(predecessor=models.F("successor")),
                        name="catalog_distinct_replacement",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="ProductionRecord",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("cache_key", models.CharField(db_index=True, max_length=64)),
                ("production_version", models.CharField(max_length=100)),
                ("configuration_hash", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "attempt",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="catalog.lifecycleevent"
                    ),
                ),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="productions",
                        to="catalog.component",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(cache_key__regex=r"^[0-9a-f]{64}$")
                        & models.Q(configuration_hash__regex=r"^[0-9a-f]{64}$")
                        & ~models.Q(production_version=""),
                        name="catalog_production_identity",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
