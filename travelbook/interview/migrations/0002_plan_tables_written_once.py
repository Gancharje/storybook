# Completed by hand: the function and the triggers are not something Django
# makes.

from django.db import migrations

# The tables of a plan are written once, as a plan is: the model refuses to
# change a row, and the database repeats it for every other path. Which
# funnels a plan holds is never edited afterwards -- a new plan writes its
# own -- so an UPDATE is always refused, and a DELETE unless the trip of the
# row was deleted or no longer exists. A correction is a new row. The
# function is the one of the evidence tables (``knowledge`` migration
# ``0002``), written here for the four tables of this app -- the plan and
# its funnels, stages and question variants -- with its own search path; the
# message it raises is the repository's written-once message.

FUNCTION = """
CREATE OR REPLACE FUNCTION travelbook_plan_written_once() RETURNS trigger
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

TRIGGERS = (
    ("plan_written_once", "interview_plan"),
    ("funnel_written_once", "interview_funnel"),
    ("stage_written_once", "interview_stage"),
    ("variant_written_once", "interview_questionvariant"),
)


def trigger(name: str, table: str) -> str:
    return (
        f"CREATE TRIGGER {name}\n"
        f"    BEFORE UPDATE OR DELETE ON {table}\n"
        f"    FOR EACH ROW EXECUTE FUNCTION travelbook_plan_written_once()"
    )


def drop_trigger(name: str, table: str) -> str:
    return f"DROP TRIGGER IF EXISTS {name} ON {table}"


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0001_plan_funnels"),
    ]

    operations = [
        migrations.RunSQL(FUNCTION, "DROP FUNCTION IF EXISTS travelbook_plan_written_once()"),
        *[
            migrations.RunSQL(trigger(name, table), drop_trigger(name, table))
            for name, table in TRIGGERS
        ],
    ]
