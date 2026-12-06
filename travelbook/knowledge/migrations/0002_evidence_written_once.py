from django.db import migrations

# The evidence table is written once. The model refuses to change a row and
# the query set refuses an update; the database repeats it for every other
# path: an ``UPDATE`` is always refused, and a ``DELETE`` unless the trip of
# the row was deleted or no longer exists. A correction is a new row.

FUNCTION = """
CREATE OR REPLACE FUNCTION travelbook_evidence_written_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql
AS $$
DECLARE
    deleted boolean;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'evidence is written once: an UPDATE is refused'
            USING ERRCODE = 'restrict_violation';
    END IF;
    SELECT NOT t.active INTO deleted FROM public.trips_trip t WHERE t.id = OLD.trip_id;
    IF deleted IS NOT DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'evidence leaves only with a deleted trip'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN OLD;
END
$$
"""

TRIGGER = """
CREATE TRIGGER evidence_written_once
    BEFORE UPDATE OR DELETE ON knowledge_evidence
    FOR EACH ROW EXECUTE FUNCTION travelbook_evidence_written_once()
"""

DROP_TRIGGER = "DROP TRIGGER IF EXISTS evidence_written_once ON knowledge_evidence"
DROP_FUNCTION = "DROP FUNCTION IF EXISTS travelbook_evidence_written_once()"


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(FUNCTION, DROP_FUNCTION),
        migrations.RunSQL(TRIGGER, DROP_TRIGGER),
    ]
