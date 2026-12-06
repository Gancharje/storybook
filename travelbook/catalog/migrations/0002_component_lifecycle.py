from django.db import migrations, models

# The status of a request follows one table, and a request is ``ready`` only
# once its component exists. The services are where a move is refused with a
# message (``catalog.lifecycle``); the database repeats it for every other
# path. The table here is the one of ``catalog.lifecycle.TRANSITIONS``; a test
# compares the two, move by move.

FUNCTION = """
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

TRIGGER = """
CREATE TRIGGER request_status
    BEFORE UPDATE OF status ON catalog_componentrequest
    FOR EACH ROW EXECUTE FUNCTION travelbook_request_status()
"""

DROP_TRIGGER = "DROP TRIGGER IF EXISTS request_status ON catalog_componentrequest"
DROP_FUNCTION = "DROP FUNCTION IF EXISTS travelbook_request_status()"


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0001_initial"),
        ("trips", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="component",
            name="cache_key",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="component",
            name="production_version",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="component",
            name="source_refs",
            field=models.JSONField(default=list),
        ),
        migrations.AddField(
            model_name="componentrequest",
            name="cache_key",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "origin__in",
                        ["document", "photo_crop", "diagram", "generated", "decorative", "text"],
                    )
                ),
                name="catalog_component_origin",
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Func(
                    models.F("source_refs"),
                    function="check",
                    output_field=models.BooleanField(),
                    template="jsonb_typeof(%(expressions)s) IN ('array')",
                ),
                name="catalog_component_sources",
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("cache_key", ""), ("cache_key__regex", "^[0-9a-f]{64}$"), _connector="OR"
                ),
                name="catalog_component_cache_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("production_version", ""),
                    ("production_version__regex", "[a-z][a-z0-9_]{0,23}@[0-9][0-9A-Za-z.-]{0,14}"),
                    _connector="OR",
                ),
                name="catalog_component_production",
            ),
        ),
        migrations.AddConstraint(
            model_name="componentrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("cache_key", ""), ("cache_key__regex", "^[0-9a-f]{64}$"), _connector="OR"
                ),
                name="catalog_request_cache_key",
            ),
        ),
        migrations.RunSQL(FUNCTION, DROP_FUNCTION),
        migrations.RunSQL(TRIGGER, DROP_TRIGGER),
    ]
