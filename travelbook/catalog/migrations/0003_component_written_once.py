from django.db import migrations, models

# A component is written once: what it was made from, what it holds and what
# named it are never changed -- what the review made of it and that it was
# switched off are (``catalog.services.review``, ``catalog.lifecycle.exclude``;
# the model refuses the rest, the database repeats it for every other path).
# A row leaves only with a deleted trip, as a photo does; a row that is being
# made is written whole by its INSERT, which the trigger does not look at --
# nothing on a fresh row can be contradicted by an older one. And a request
# is born a candidate: the table of statuses has no first move but the
# host's own (the INSERT the trigger of ``0002`` did not see). A lookup by
# the resolved inputs and one by what a component was made from are indexed.
#
# Reversing this migration re-creates what ``0002`` made: the request trigger
# and its function are replaced here, so their reverse is ``0002``'s own SQL,
# taken from that file as it was written -- a migration is a snapshot and
# reads no module of today.

FUNCTION = """
CREATE OR REPLACE FUNCTION travelbook_component_written_once() RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    deleted boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT NOT t.active INTO deleted FROM trips_trip t
        WHERE t.id = (SELECT c.trip_id FROM catalog_componentrequest c
                      WHERE c.id = OLD.request_id);
        IF deleted IS NOT DISTINCT FROM FALSE THEN
            RAISE EXCEPTION 'a component leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF (NEW.request_id, NEW.type, NEW.role, NEW.subject_ref, NEW.origin, NEW.text,
        NEW.file_key, NEW.geometry, NEW.generator, NEW.content_hash, NEW.provenance,
        NEW.source_refs, NEW.cache_key, NEW.production_version, NEW.created_at)
       IS DISTINCT FROM
       (OLD.request_id, OLD.type, OLD.role, OLD.subject_ref, OLD.origin, OLD.text,
        OLD.file_key, OLD.geometry, OLD.generator, OLD.content_hash, OLD.provenance,
        OLD.source_refs, OLD.cache_key, OLD.production_version, OLD.created_at) THEN
        RAISE EXCEPTION 'a component is written once: the review and the switching off change, nothing else'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$
"""

TRIGGER = """
CREATE TRIGGER component_written_once
    BEFORE UPDATE OR DELETE ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION travelbook_component_written_once()
"""

DROP_TRIGGER = "DROP TRIGGER IF EXISTS component_written_once ON catalog_component"
DROP_FUNCTION = "DROP FUNCTION IF EXISTS travelbook_component_written_once()"

# The table of statuses, with the first move added: a request that is born
# into a later state was never stored by the host. The moves are the ones of
# ``catalog.lifecycle.TRANSITIONS``; a test compares the two.
REQUEST_FUNCTION = """
CREATE OR REPLACE FUNCTION travelbook_request_status() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status IS DISTINCT FROM 'candidate' THEN
            RAISE EXCEPTION 'a request is born a candidate'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
        RETURN NEW;
    END IF;
    IF NOT (
           (OLD.status = 'candidate' AND NEW.status IN ('approved', 'excluded'))
        OR (OLD.status = 'approved' AND NEW.status IN ('queued', 'ready', 'excluded'))
        OR (OLD.status = 'queued' AND NEW.status IN ('ready', 'failed', 'excluded'))
        OR (OLD.status = 'failed' AND NEW.status IN ('queued', 'excluded'))
        OR (OLD.status = 'ready' AND NEW.status = 'excluded')
    ) THEN
        RAISE EXCEPTION 'a request does not move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status = 'ready'
       AND NOT EXISTS (SELECT 1 FROM catalog_component c WHERE c.request_id = NEW.id) THEN
        RAISE EXCEPTION 'a request is ready only once its component exists'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$$
"""

REQUEST_TRIGGER = """
DROP TRIGGER IF EXISTS request_status ON catalog_componentrequest;
CREATE TRIGGER request_status
    BEFORE INSERT OR UPDATE OF status ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION travelbook_request_status()
"""

# ``0002``'s own trigger and function, as that migration wrote them: what an
# unapply of this migration leaves behind.
REQUEST_FUNCTION_OF_0002 = """
CREATE OR REPLACE FUNCTION travelbook_request_status() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
        RETURN NEW;
    END IF;
    IF NOT (
           (OLD.status = 'candidate' AND NEW.status IN ('approved', 'ready', 'excluded'))
        OR (OLD.status = 'approved' AND NEW.status IN ('queued', 'ready', 'excluded'))
        OR (OLD.status = 'queued' AND NEW.status IN ('ready', 'failed', 'excluded'))
        OR (OLD.status = 'failed' AND NEW.status IN ('queued', 'excluded'))
        OR (OLD.status = 'ready' AND NEW.status = 'excluded')
    ) THEN
        RAISE EXCEPTION 'a request does not move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status = 'ready'
       AND NOT EXISTS (SELECT 1 FROM catalog_component c WHERE c.request_id = NEW.id) THEN
        RAISE EXCEPTION 'a request is ready only once its component exists'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$$
"""

REQUEST_TRIGGER_OF_0002 = """
DROP TRIGGER IF EXISTS request_status ON catalog_componentrequest;
CREATE TRIGGER request_status
    BEFORE UPDATE OF status ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION travelbook_request_status()
"""

DROP_REQUEST_TRIGGER = "DROP TRIGGER IF EXISTS request_status ON catalog_componentrequest"

GIN = "CREATE INDEX catalog_component_source_refs ON catalog_component USING gin (source_refs)"
DROP_GIN = "DROP INDEX IF EXISTS catalog_component_source_refs"


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0002_component_lifecycle"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="component",
            index=models.Index(fields=["cache_key"], name="catalog_component_cache"),
        ),
        migrations.RunSQL(GIN, DROP_GIN),
        migrations.RunSQL(FUNCTION, DROP_FUNCTION),
        migrations.RunSQL(TRIGGER, DROP_TRIGGER),
        migrations.RunSQL(REQUEST_FUNCTION, REQUEST_FUNCTION_OF_0002),
        migrations.RunSQL(REQUEST_TRIGGER, REQUEST_TRIGGER_OF_0002),
    ]
