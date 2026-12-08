# Completed by hand: the triggers are not something Django makes.

from django.db import migrations

# The funnels of a plan are written once, as a plan is (0005): the model
# refuses to change a row, and the database repeats it for every other path.
# Which funnel a plan holds is never edited afterwards -- a new plan writes
# its own -- so an UPDATE is always refused, and a DELETE unless the trip of
# the row was deleted or no longer exists. The function is the one of 0002:
# it reads the trip of the row.

TRIGGERS = (
    ("funnel_written_once", "knowledge_funnel"),
    ("stage_written_once", "knowledge_stage"),
    ("variant_written_once", "knowledge_variant"),
)


def trigger(name: str, table: str) -> tuple[str, str]:
    """The SQL that creates the trigger of ``table``, and what removes it."""
    return (
        f"CREATE TRIGGER {name}\n"
        f"    BEFORE UPDATE OR DELETE ON {table}\n"
        "    FOR EACH ROW EXECUTE FUNCTION travelbook_evidence_written_once()",
        f"DROP TRIGGER IF EXISTS {name} ON {table}",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0005_plan_funnels"),
    ]

    operations = [migrations.RunSQL(*trigger(name, table)) for name, table in TRIGGERS]
