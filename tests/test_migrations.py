"""Migrations: complete, applied in order, and nothing left to generate."""

import ast
import uuid
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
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


# --- What the migration files say ---------------------------------------------
#
# ``makemigrations --check`` does not read ``initial``: what a migration file
# writes about itself is read here, from the files alone.


def project_migrations() -> list[tuple[str, Path]]:
    """``(app label, path)`` of every migration module of the project's apps,
    ``__init__`` excepted."""
    found = []
    for config in apps.get_app_configs():
        if not config.name.startswith("travelbook"):
            continue
        for path in sorted((Path(config.path) / "migrations").glob("*.py")):
            if path.name != "__init__.py":
                found.append((config.label, path))
    return found


def module_assign(tree: ast.Module, name: str) -> ast.expr | None:
    """The value the file's ``Migration`` class assigns to ``name``, or None:
    ``initial``, ``dependencies`` and the rest are attributes of that class."""
    for node in tree.body:
        if not (isinstance(node, ast.ClassDef) and node.name == "Migration"):
            continue
        for statement in node.body:
            if isinstance(statement, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name for target in statement.targets
            ):
                return statement.value
    return None


def marks_itself_initial(tree: ast.Module) -> bool:
    """Whether the migration module writes that it is initial. The value is
    read as the executor reads it, where everything but ``None`` and ``False``
    marks the migration: ``initial = 1`` as much as ``initial = True``."""
    value = module_assign(tree, "initial")
    return isinstance(value, ast.Constant) and value.value is not None and value.value is not False


def dependency_apps(tree: ast.Module) -> set[str]:
    """The app labels the migration's ``dependencies`` name: each entry is a
    pair ``("app", "0001_name")``, or the argument of a call such as
    ``swappable_dependency`` -- ``settings.AUTH_USER_MODEL`` included, read
    from the settings. What the file alone cannot name is not seen, as the
    architecture test says of its own blind spots."""
    found: set[str] = set()
    dependencies = module_assign(tree, "dependencies")
    if not isinstance(dependencies, ast.List | ast.Tuple):
        return found
    for entry in dependencies.elts:
        if isinstance(entry, ast.Call) and entry.args:
            entry = entry.args[0]
        if isinstance(entry, ast.Attribute) and entry.attr == "AUTH_USER_MODEL":
            found.add(settings.AUTH_USER_MODEL.split(".", 1)[0])
            continue
        try:
            value = ast.literal_eval(entry)
        except ValueError:
            continue
        if isinstance(value, str) and "." in value:
            found.add(value.split(".", 1)[0])
        elif isinstance(value, tuple | list) and value and isinstance(value[0], str):
            found.add(value[0])
    return found


def test_an_explicit_initial_is_true_only_where_no_dependency_names_its_own_app():
    """Under ``--fake-initial`` a migration marked ``initial`` is skipped when
    its tables are there already. A migration that a dependency of its own app
    follows is not the first state of that app: skipping it would leave what
    it applies undone -- the fifth migration of the interview carried the mark
    once (ADR-0040 item 17), and nothing keeps it from coming back. An
    explicit ``initial = True`` appears only where no dependency names the
    migration's own app."""
    marked, problems = [], []
    for app_label, path in project_migrations():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if app_label in dependency_apps(tree):
            if marks_itself_initial(tree):
                problems.append(f"{app_label}:{path.name} marks initial and depends on its own app")
        elif marks_itself_initial(tree):
            marked.append(f"{app_label}:{path.name}")
    assert marked, "no migration is marked initial: the walk found nothing"
    assert problems == []


@pytest.mark.django_db
def test_the_dispatch_migration_goes_forward_and_back():
    """Migration ``interview/0013_dispatch`` is reversible: the tables it
    makes go away when it is reversed and come back when it is applied again,
    and nothing is left to run either way (R13)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass('interview_dispatch') is not null, "
            "to_regclass('interview_invite') is not null"
        )
        assert cursor.fetchone() == (True, True)
    try:
        call_command("migrate", "interview", "0012_extraction", verbosity=0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('interview_dispatch'), to_regclass('interview_invite')"
            )
            assert cursor.fetchone() == (None, None)
    finally:
        call_command("migrate", "interview", verbosity=0)
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []


@pytest.mark.django_db
def test_the_branch_migration_goes_forward_and_back():
    """Migration ``interview/0016`` is reversible on an empty database: the
    constraint it writes stands when it is applied and is replaced by the
    stricter one of ``0015`` when it is reversed, and nothing is left to run
    either way. A rollback of the code therefore leaves ``0016`` in place:
    reversed, the constraint would refuse the failed targeted attempts the
    code writes -- rows stamped as branches that name no plan they departed
    from -- and such rows can neither be removed nor updated while the trip is
    active (the lows round)."""

    def constraint() -> str:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conname = 'interview_plan_branch'"
            )
            return cursor.fetchone()[0]

    assert "failed" in constraint()  # 0016's: a failed targeted attempt is admitted
    try:
        call_command(
            "migrate", "interview", "0015_plan_branched_from_plan_kind_and_more", verbosity=0
        )
        assert "failed" not in constraint()  # 0015's stricter one is back
    finally:
        call_command("migrate", "interview", verbosity=0)
    assert "failed" in constraint()  # and 0016's stands again
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []
