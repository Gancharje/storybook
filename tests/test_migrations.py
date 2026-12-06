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
