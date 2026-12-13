"""Freeze linked request ownership and allow honest legacy queue exclusion.

No rows or historical admission records are rewritten. Legacy queued rows
without events can be excluded, then explicitly reactivated by the owner.
The regular transition matrix and the ready-attempt fence remain unchanged.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION catalog_request_ownership_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.trip_id, NEW.revision_id) IS DISTINCT FROM (OLD.trip_id, OLD.revision_id)
        AND (
            EXISTS (
                SELECT 1 FROM public.catalog_lifecycleevent WHERE request_id = OLD.id
            )
            OR EXISTS (
                SELECT 1 FROM public.catalog_replacement
                WHERE predecessor_id = OLD.id OR successor_id = OLD.id
            )
        )
    THEN
        RAISE EXCEPTION 'catalog history fixes the trip and revision'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = 'catalog_request_ownership';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER catalog_request_ownership BEFORE UPDATE ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION catalog_request_ownership_guard();

CREATE OR REPLACE FUNCTION catalog_event_chain_guard() RETURNS trigger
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
        OR (NEW.before = 'queued' AND NOT (
            -- The first recorded event may exclude an untracked legacy queue.
            -- It asserts neither a production attempt nor its failure.
            (previous.id IS NULL AND NEW.after = 'excluded' AND NEW.attempt_id IS NULL)
            OR (previous.id IS NOT NULL AND previous.after = 'queued'
                AND NEW.attempt_id IS NOT DISTINCT FROM previous.id)
        ))
        OR (NEW.before <> 'queued' AND NEW.attempt_id IS NOT NULL)
    THEN
        RAISE EXCEPTION 'invalid lifecycle event chain'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'catalog_event_chain';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION catalog_replacement_guard() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql AS $$
BEGIN
    -- Serialize lineage insertion with ownership updates to either endpoint.
    PERFORM id FROM public.catalog_componentrequest
        WHERE id IN (NEW.predecessor_id, NEW.successor_id)
        ORDER BY id FOR UPDATE;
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
"""

REVERSE = """
CREATE OR REPLACE FUNCTION catalog_replacement_guard() RETURNS trigger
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

CREATE OR REPLACE FUNCTION catalog_event_chain_guard() RETURNS trigger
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

DROP TRIGGER catalog_request_ownership ON catalog_componentrequest;
DROP FUNCTION catalog_request_ownership_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_lifecycle_integrity")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
