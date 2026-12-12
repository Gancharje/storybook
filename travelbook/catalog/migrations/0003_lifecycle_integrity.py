"""Enforce catalog admission and append-only history without rewriting old rows.

0003 is additive: queued legacy events have no admission pin and cannot publish.
Reversing 0003 discards admission pins; reversing 0002 then discards validation
and replacement lineage. Neither can be reconstructed from a surviving file
or the old status. After reapplying, such content is legacy, not validated.
"""

from django.db import migrations, models

# Frozen migration state, independent of future registry changes.
COMPONENT_TYPES = (
    *(f"V{i:02}" for i in range(1, 13)),
    *(f"I{i:02}" for i in range(1, 10)),
    *(f"T{i:02}" for i in range(1, 11)),
    *(f"D{i:02}" for i in range(1, 9)),
)
TYPE_ORIGIN = (
    models.Q(type__in=("V01", "V07", "V12"), origin__in=("document", "photo_crop"))
    | models.Q(type__in=("V02", "V10"), origin="photo_crop")
    | models.Q(type__in=("V03", "V04", "V05", "V08", "V09"), origin="generated")
    | models.Q(type="V06", origin__in=("photo_crop", "generated"))
    | models.Q(type__in=("V11", *(f"I{i:02}" for i in range(1, 10))), origin="diagram")
    | models.Q(type__in=tuple(f"T{i:02}" for i in range(1, 11)), origin="text")
    | models.Q(type__in=tuple(f"D{i:02}" for i in range(1, 9)), origin="decorative")
)

FORWARD = """
CREATE FUNCTION catalog_initial_state_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status <> 'candidate' THEN
        RAISE EXCEPTION 'a new request starts as candidate'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_initial_state';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_initial_state BEFORE INSERT ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION catalog_initial_state_guard();

CREATE FUNCTION catalog_event_chain_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    r public.catalog_componentrequest%ROWTYPE;
    previous public.catalog_lifecycleevent%ROWTYPE;
BEGIN
    SELECT * INTO r FROM public.catalog_componentrequest WHERE id = NEW.request_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'event requires a request'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_event_chain';
    END IF;
    SELECT * INTO previous FROM public.catalog_lifecycleevent
        WHERE request_id = r.id ORDER BY sequence DESC LIMIT 1;
    IF NEW.before IS DISTINCT FROM r.status
        OR NEW.sequence <> COALESCE(previous.sequence, 0) + 1
        OR (previous.id IS NOT NULL AND previous.after IS DISTINCT FROM NEW.before)
        OR (NEW.before, NEW.after) NOT IN (
            ('candidate','approved'), ('candidate','excluded'),
            ('approved','queued'), ('approved','excluded'),
            ('queued','ready'), ('queued','failed'), ('queued','excluded'),
            ('ready','excluded'), ('failed','queued'), ('failed','excluded'),
            ('excluded','candidate')
        )
        OR (NEW.after = 'queued' AND (
            NEW.admitted_key IS NULL OR NEW.admitted_key !~ '^[0-9a-f]{64}$'
        ))
        OR (NEW.after <> 'queued' AND NEW.admitted_key IS NOT NULL)
        OR (NEW.before = 'queued' AND (
            previous.id IS NULL OR previous.after <> 'queued'
            OR NEW.attempt_id IS DISTINCT FROM previous.id
        ))
        OR (NEW.before <> 'queued' AND NEW.attempt_id IS NOT NULL)
    THEN
        RAISE EXCEPTION 'invalid lifecycle event chain'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_event_chain';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_event_chain BEFORE INSERT ON catalog_lifecycleevent
    FOR EACH ROW EXECUTE FUNCTION catalog_event_chain_guard();

CREATE FUNCTION catalog_status_chain_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    e public.catalog_lifecycleevent%ROWTYPE;
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        SELECT * INTO e FROM public.catalog_lifecycleevent
            WHERE request_id = OLD.id ORDER BY sequence DESC LIMIT 1;
        IF NOT FOUND OR e.before IS DISTINCT FROM OLD.status
                     OR e.after IS DISTINCT FROM NEW.status
        THEN
            RAISE EXCEPTION 'status requires the matching lifecycle event'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_status_chain';
        END IF;
        IF NEW.status = 'ready' AND NOT EXISTS (
            SELECT 1 FROM public.catalog_productionrecord p
            JOIN public.catalog_component c ON c.id = p.component_id
            WHERE c.request_id = OLD.id AND c.active AND c.review_status <> 'rejected'
                AND p.attempt_id = e.attempt_id
        ) THEN
            RAISE EXCEPTION 'ready requires the current validated attempt'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_ready_attempt';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_status_chain BEFORE UPDATE ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION catalog_status_chain_guard();

-- A standalone INSERT of an event cannot leave the request at another status.
-- Deferred so the service may insert event then update status in one transaction.
CREATE FUNCTION catalog_event_applied_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.catalog_componentrequest r
        JOIN LATERAL (
            SELECT after FROM public.catalog_lifecycleevent
            WHERE request_id = r.id ORDER BY sequence DESC LIMIT 1
        ) latest ON true
        WHERE r.id = NEW.request_id AND r.status IS DISTINCT FROM latest.after
    ) THEN
        RAISE EXCEPTION 'lifecycle event was not applied'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_event_applied';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER catalog_event_applied AFTER INSERT ON catalog_lifecycleevent
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION catalog_event_applied_guard();

CREATE FUNCTION catalog_production_attempt_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.catalog_component c
        JOIN public.catalog_componentrequest r ON r.id = c.request_id
        JOIN public.catalog_lifecycleevent e ON e.request_id = r.id
        WHERE c.id = NEW.component_id AND e.id = NEW.attempt_id
            AND r.status = 'queued' AND e.after = 'queued'
            AND e.admitted_key = NEW.cache_key
            AND e.sequence = (
                SELECT MAX(sequence) FROM public.catalog_lifecycleevent WHERE request_id = r.id
            )
            AND c.type = r.type AND c.role = r.role AND c.subject_ref = r.subject_ref
    ) THEN
        RAISE EXCEPTION 'production must belong to its admitted request attempt'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_production_attempt';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_production_attempt BEFORE INSERT ON catalog_productionrecord
    FOR EACH ROW EXECUTE FUNCTION catalog_production_attempt_guard();

CREATE FUNCTION catalog_replacement_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.catalog_componentrequest p
        JOIN public.catalog_componentrequest s
            ON s.trip_id = p.trip_id AND s.revision_id = p.revision_id
        WHERE p.id = NEW.predecessor_id AND s.id = NEW.successor_id
            AND p.status = 'excluded' AND s.status = 'candidate'
            AND EXISTS (SELECT 1 FROM public.catalog_component WHERE request_id = p.id)
    ) THEN
        RAISE EXCEPTION 'replacement must preserve trip and revision'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_replacement_owner';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_replacement_owner BEFORE INSERT ON catalog_replacement
    FOR EACH ROW EXECUTE FUNCTION catalog_replacement_guard();

CREATE FUNCTION catalog_history_delete_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
DECLARE
    target uuid;
    refusal text;
BEGIN
    IF TG_TABLE_NAME = 'catalog_lifecycleevent' THEN
        target := OLD.request_id;
        refusal := 'catalog_event_once';
    ELSIF TG_TABLE_NAME = 'catalog_replacement' THEN
        target := OLD.predecessor_id;
        refusal := 'catalog_replacement_once';
    ELSE
        SELECT request_id INTO target FROM public.catalog_component WHERE id = OLD.component_id;
        refusal := 'catalog_production_once';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.catalog_componentrequest r
        JOIN public.trips_trip t ON t.id = r.trip_id
        WHERE r.id = target AND t.active
    ) THEN
        RAISE EXCEPTION 'catalog history leaves only with a deleted trip'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = refusal;
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER catalog_event_delete BEFORE DELETE ON catalog_lifecycleevent
    FOR EACH ROW EXECUTE FUNCTION catalog_history_delete_guard();
CREATE TRIGGER catalog_replacement_delete BEFORE DELETE ON catalog_replacement
    FOR EACH ROW EXECUTE FUNCTION catalog_history_delete_guard();
CREATE TRIGGER catalog_production_delete BEFORE DELETE ON catalog_productionrecord
    FOR EACH ROW EXECUTE FUNCTION catalog_history_delete_guard();

-- Prevent deleting the parent first to evade the history guard, even when
-- foreign keys are deferred. The inactive-trip cleanup path remains valid.
CREATE FUNCTION catalog_history_parent_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'catalog_component' THEN
        IF EXISTS (
            SELECT 1 FROM public.catalog_productionrecord p
            JOIN public.catalog_componentrequest r ON r.id = OLD.request_id
            JOIN public.trips_trip t ON t.id = r.trip_id
            WHERE p.component_id = OLD.id AND t.active
        ) THEN
            RAISE EXCEPTION 'validated content leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
        END IF;
    ELSIF EXISTS (
        SELECT 1 FROM public.trips_trip t WHERE t.id = OLD.trip_id AND t.active
    ) AND (
        EXISTS (SELECT 1 FROM public.catalog_lifecycleevent WHERE request_id = OLD.id)
        OR EXISTS (
            SELECT 1 FROM public.catalog_replacement
            WHERE predecessor_id = OLD.id OR successor_id = OLD.id
        )
    ) THEN
        RAISE EXCEPTION 'managed request leaves only with a deleted trip'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = TG_NAME;
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER zz_catalog_request_delete BEFORE DELETE ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION catalog_history_parent_guard();
CREATE TRIGGER zz_catalog_component_delete BEFORE DELETE ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION catalog_history_parent_guard();
"""

REVERSE = """
DROP TRIGGER zz_catalog_component_delete ON catalog_component;
DROP TRIGGER zz_catalog_request_delete ON catalog_componentrequest;
DROP FUNCTION catalog_history_parent_guard();
DROP TRIGGER catalog_production_delete ON catalog_productionrecord;
DROP TRIGGER catalog_replacement_delete ON catalog_replacement;
DROP TRIGGER catalog_event_delete ON catalog_lifecycleevent;
DROP FUNCTION catalog_history_delete_guard();
DROP TRIGGER catalog_replacement_owner ON catalog_replacement;
DROP FUNCTION catalog_replacement_guard();
DROP TRIGGER catalog_production_attempt ON catalog_productionrecord;
DROP FUNCTION catalog_production_attempt_guard();
DROP TRIGGER catalog_event_applied ON catalog_lifecycleevent;
DROP FUNCTION catalog_event_applied_guard();
DROP TRIGGER catalog_status_chain ON catalog_componentrequest;
DROP FUNCTION catalog_status_chain_guard();
DROP TRIGGER catalog_event_chain ON catalog_lifecycleevent;
DROP FUNCTION catalog_event_chain_guard();
DROP TRIGGER catalog_initial_state ON catalog_componentrequest;
DROP FUNCTION catalog_initial_state_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_lifecycle")]

    operations = [
        migrations.AddField(
            model_name="lifecycleevent",
            name="admitted_key",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name="componentrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(type__in=COMPONENT_TYPES), name="catalog_request_exact_type"
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=TYPE_ORIGIN, name="catalog_component_type_origin"
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
