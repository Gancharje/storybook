"""Migrations: complete, applied in order, and nothing left to generate."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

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
