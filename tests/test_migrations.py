"""Migrations: complete, applied in order, and nothing left to generate."""

import uuid

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor

from travelbook.interview.models import Plan
from travelbook.trips import services as trips_services

# The triggers of migration 0002 of the interview, by name.
PLAN_TABLES_WRITTEN_ONCE = (
    "plan_written_once",
    "funnel_written_once",
    "stage_written_once",
    "variant_written_once",
)


@pytest.mark.django_db
def test_models_have_no_missing_migration():
    # Raises ``SystemExit(1)`` when a model change has no migration. The
    # command also compares the migration history with the database.
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


@pytest.mark.django_db
def test_the_database_is_postgresql_and_fully_migrated():
    assert connection.vendor == "postgresql"
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    assert plan == [], plan


@pytest.mark.django_db
def test_the_first_account_migration_creates_the_user_table():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass('accounts_user'), to_regclass(%s)",
            ["auth_user"],
        )
        own, default = cursor.fetchone()
    assert own is not None
    # The stock ``auth_user`` table must not exist: it would mean the wrong model.
    assert default is None


@pytest.mark.django_db
def test_the_tables_of_a_plan_are_written_once_in_the_database():
    """Migration 0002 of the interview gives the four tables of a plan --
    the plan, its funnels, its stages and its question variants -- the
    written-once trigger: the model refuses a change, and the database
    repeats it for every other path (an UPDATE is refused, and a DELETE
    unless the trip of the row was deleted)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgrelid::regclass::text FROM pg_trigger "
            "WHERE tgname = ANY(%s) AND NOT tgisinternal",
            [list(PLAN_TABLES_WRITTEN_ONCE)],
        )
        found = sorted(row[0] for row in cursor.fetchall())
    assert found == [
        "interview_funnel",
        "interview_plan",
        "interview_questionvariant",
        "interview_stage",
    ]


@pytest.mark.django_db(transaction=True)
def test_the_reverse_of_the_replacement_migration_refuses_rather_than_loses(trip):
    """The reverse of ``0004_plan_replacement`` is Django's own: on an empty
    table it unapplies to ``0003_plan_compaction`` and applies again. When
    two accepted plans of one identity stand (replacements 0 and 1), the
    four-field accepted uniqueness the reverse brings back is violated: it
    raises ``IntegrityError`` and rolls back whole, and nothing of the rows
    or of the migration state is lost."""
    # On an empty table the reverse is sound: there and back again.
    call_command("migrate", "interview", "0003", verbosity=0)
    call_command("migrate", "interview", verbosity=0)
    # One identity, two accepted plans: the first plan and its replacement.
    revision = trips_services.revision_in_force(trip)
    identity = {
        "input_hash": "a" * 64,
        "model_id": "fixture:l3",
        "prompt_version": "b" * 64,
        "config_version": "c" * 64,
    }
    first = Plan.objects.create(
        trip=trip,
        revision=revision,
        status="accepted",
        model_call_ids=[str(uuid.uuid4())],
        **identity,
    )
    second = Plan.objects.create(
        trip=trip,
        revision=revision,
        status="accepted",
        replacement=1,
        supersedes=first,
        model_call_ids=[str(uuid.uuid4())],
        **identity,
    )

    with pytest.raises(IntegrityError):
        call_command("migrate", "interview", "0003", verbosity=0)

    # Nothing is lost: the reverse rolled back whole, the leaf applies again,
    # and the rows are as they were written.
    call_command("migrate", "interview", verbosity=0)
    [kept_first, kept_second] = (
        Plan.objects.filter(trip=trip, status="accepted")
        .order_by("replacement")
        .only("id", "replacement", "supersedes")
    )
    assert (kept_first.pk, kept_second.pk) == (first.pk, second.pk)
    assert (kept_second.replacement, kept_second.supersedes_id) == (1, first.pk)
