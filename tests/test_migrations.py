"""Migrations: complete, applied in order, and nothing left to generate."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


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


def _approval_constraints() -> set:
    with connection.cursor() as cursor:
        return set(connection.introspection.get_constraints(cursor, "editorial_approval"))


@pytest.mark.django_db
def test_0003_unapplies_and_applies_again():
    """The review and approval migration goes back and comes again: what it
    added is dropped and rebuilt -- the acknowledgement's constraint of the
    approval among them -- and the database stands fully migrated at the
    end. The way back is a JOINT step: publishing's first migration depends
    on editorial 0003 (PR-27), so rolling editorial back rolls publishing
    back with it, and what comes again is the whole graph, editorial and
    its dependents alike."""
    call_command("migrate", "editorial", "0002_manuscript", verbosity=0)
    try:
        assert "editorial_approval_acknowledgement" not in _approval_constraints()
    finally:
        # Whatever the backward step did, the database ends at the head:
        # every app forward, the dependents of editorial 0003 included.
        call_command("migrate", verbosity=0)
    assert "editorial_approval_acknowledgement" in _approval_constraints()
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []
