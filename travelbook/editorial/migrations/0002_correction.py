import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

FUNCTION = """
CREATE FUNCTION travelbook_correction_written_once() RETURNS trigger
SET search_path = pg_catalog, public
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'correction is written once'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.trips_trip WHERE id = OLD.trip_id AND active) THEN
            RAISE EXCEPTION 'correction leaves only with a deleted trip'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.trips_trip t
        JOIN public.trips_revision r ON r.trip_id = t.id
        WHERE t.id = NEW.trip_id AND t.owner_id = NEW.actor_id AND t.active
            AND r.id = NEW.revision_id AND r.number = t.current_revision
    ) THEN
        RAISE EXCEPTION 'correction owner and revision must belong to its trip'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.editorial_correction c
        JOIN public.trips_revision earlier ON earlier.id = c.revision_id
        JOIN public.trips_revision later ON later.id = NEW.revision_id
        WHERE c.id = NEW.supersedes_id AND c.trip_id = NEW.trip_id
            AND c.target_ref = NEW.target_ref AND c.operation = NEW.operation
            AND c.field = NEW.field AND earlier.number < later.number
    ) THEN
        RAISE EXCEPTION 'correction predecessor must be earlier and of the same target'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

TRIGGER = """
CREATE TRIGGER editorial_correction_written_once
    BEFORE INSERT OR UPDATE OR DELETE ON editorial_correction
    FOR EACH ROW EXECUTE FUNCTION travelbook_correction_written_once()
"""


class Migration(migrations.Migration):
    dependencies = [
        ("editorial", "0001_knowledge_snapshot"),
        ("trips", "0004_editorial_revision"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Correction",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("operation", models.CharField(max_length=7)),
                ("target_ref", models.CharField(max_length=112)),
                ("field", models.CharField(max_length=9)),
                ("original", models.JSONField()),
                ("replacement", models.JSONField()),
                ("provenance", models.JSONField()),
                ("affected_refs", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL
                    ),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.revision"
                    ),
                ),
                (
                    "supersedes",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="superseded_by",
                        to="editorial.correction",
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="trips.trip"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("trip", "revision"), name="editorial_correction_once"
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(operation="correct", field__in=("text", "value", "summary"))
                            | models.Q(operation="exclude", field="excluded")
                            | models.Q(operation="protect", field="protected")
                        ),
                        name="editorial_correction_operation",
                    ),
                ],
                "indexes": [
                    models.Index(
                        fields=["trip", "target_ref", "operation"],
                        name="editorial_correction_target",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FUNCTION, "DROP FUNCTION IF EXISTS travelbook_correction_written_once()"),
        migrations.RunSQL(
            TRIGGER,
            "DROP TRIGGER IF EXISTS editorial_correction_written_once ON editorial_correction",
        ),
    ]
