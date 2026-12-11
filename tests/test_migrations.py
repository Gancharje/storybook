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
from django.utils import timezone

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
    either way. The populated rollback, including failed targeted plans,
    is checked separately below."""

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


def migration_state(target):
    """Use the historical models, including jobs and trips, not the live ones."""
    executor = MigrationExecutor(connection)
    nodes = [node for node in executor.loader.graph.leaf_nodes() if node[0] != "interview"]
    return executor.loader.project_state([*nodes, ("interview", target)]).apps


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("with_branch", (False, True), ids=("main-data", "pr14-data"))
def test_populated_interview_migrations_preserve_0012_records(trip, with_branch):
    before_name = "0012_extraction"
    latest_name = "0017_dispatch_replaced_funnel"
    revision = trips_services.revision_in_force(trip)
    call_command("migrate", "interview", before_name, verbosity=0)
    try:
        old = migration_state(before_name)
        plan_model = old.get_model("interview", "Plan")
        session_model = old.get_model("interview", "Session")
        answer_model = old.get_model("interview", "Answer")
        extraction_model = old.get_model("interview", "Extraction")
        funnel_model = old.get_model("interview", "Funnel")
        job_model = old.get_model("jobs", "Job")
        scope = {"trip_id": trip.pk, "revision_id": revision.pk}
        identity = {
            "model_id": "fixture:l3",
            "prompt_version": "b" * 64,
            "config_version": "c" * 64,
            "model_call_ids": [str(uuid.uuid4())],
        }
        root = plan_model.objects.create(
            **scope,
            **identity,
            status="accepted",
            input_hash="a" * 64,
            active_order=["root"],
        )
        root_funnel = funnel_model.objects.create(
            **scope,
            plan_id=root.pk,
            local_id="root",
            scope_kind="topic",
            scope_ref="topic:fixture",
            title="A root",
            information_goal="What happened?",
            position=0,
        )
        session = session_model.objects.create(
            trip_id=trip.pk,
            plan_id=root.pk,
            status="open",
            funnel_id=root_funnel.pk,
            stage=1,
            steps_displayed=1,
            steps_reserved=3,
            funnels_started=1,
        )
        answer = answer_model.objects.create(
            **scope,
            session_id=session.pk,
            kind="story",
            status="answered",
            option_ids=[],
            text="A story that was there before PR-14.",
            idempotency_key="old-story",
            request_hash="d" * 64,
        )
        extraction = extraction_model.objects.create(
            **scope,
            **identity,
            status="applied",
            input_hash="e" * 64,
            answer_refs=[f"answer:{answer.pk}"],
            action={"type": "create_funnel"},
        )
        job = job_model.objects.create(
            trip_id=trip.pk,
            revision=revision.number,
            operation="l3",
            input_hash="f" * 64,
            max_attempts=4,
            payload={"fixture": "old"},
        )
        kept = [
            (old.get_model("trips", "Trip"), trip.pk),
            (old.get_model("trips", "Revision"), revision.pk),
            (plan_model, root.pk),
            (funnel_model, root_funnel.pk),
            (session_model, session.pk),
            (answer_model, answer.pk),
            (extraction_model, extraction.pk),
            (job_model, job.pk),
        ]

        def values():
            return [model.objects.values().get(pk=pk) for model, pk in kept]

        before = values()
        call_command("migrate", "interview", verbosity=0)
        new = migration_state(latest_name)
        new_plan = new.get_model("interview", "Plan")
        new_session = new.get_model("interview", "Session")
        new_answer = new.get_model("interview", "Answer")
        assert values() == before
        assert new_session.objects.get(pk=session.pk).stop_generation == 0
        stamped = new_answer.objects.get(pk=answer.pk)
        assert (stamped.stop_generation, stamped.given_while_stopped) == (0, False)
        assert new_plan.objects.get(pk=root.pk).kind == "root"

        if with_branch:
            branch = new_plan.objects.create(
                **scope,
                **identity,
                status="accepted",
                input_hash="1" * 64,
                kind="branch",
                branched_from_id=root.pk,
                active_order=["branch"],
            )
            failed = new_plan.objects.create(
                **scope,
                **identity,
                status="failed",
                input_hash="2" * 64,
                kind="branch",
                branched_from=None,
                failure={"code": "invalid_contract"},
            )
            funnel = new.get_model("interview", "Funnel").objects.create(
                **scope,
                plan_id=branch.pk,
                local_id="branch",
                scope_kind="memory",
                scope_ref="memory:fixture",
                title="A branch",
                information_goal="What else?",
                position=0,
            )
            stage = new.get_model("interview", "Stage").objects.create(
                **scope,
                funnel_id=funnel.pk,
                stage=1,
                question="What else?",
            )
            variant = new.get_model("interview", "QuestionVariant").objects.create(
                **scope,
                funnel_id=funnel.pk,
                stage_id=stage.pk,
                position=0,
                local_id="cue",
                guard_option_ids=[],
                kind="cue",
                question="What else?",
                options=[],
                photo_ids=[],
                photo_context_only=False,
            )
            prompt = new.get_model("interview", "Interaction").objects.create(
                **scope,
                session_id=session.pk,
                funnel_id=funnel.pk,
                stage_id=stage.pk,
                variant_id=variant.pk,
                question_version=1,
                digest="3" * 64,
                shown={"question": "What else?"},
                pending=False,
            )
            branch_answer = new_answer.objects.create(
                **scope,
                session_id=session.pk,
                interaction_id=prompt.pk,
                kind="question",
                status="answered",
                option_ids=[],
                text="New branch words.",
                idempotency_key="branch-words",
                request_hash="4" * 64,
            )
            dispatch = new.get_model("interview", "Dispatch").objects.create(
                **scope,
                session_id=session.pk,
                extraction_id=extraction.pk,
                kind="create_funnel",
                position=0,
                action={"type": "create_funnel"},
                state="done",
                funnel_id=funnel.pk,
                replaced_funnel_id=root_funnel.pk,
            )

        call_command("migrate", "interview", before_name, verbosity=0)
        assert values() == before
        assert plan_model.objects.filter(trip_id=trip.pk).count() == 1
        assert answer_model.objects.filter(trip_id=trip.pk).count() == 1
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('interview_dispatch')")
            assert cursor.fetchone() == (None,)
        call_command("migrate", "interview", verbosity=0)
        assert values() == before
        assert new_session.objects.get(pk=session.pk).stop_generation == 0
        assert new_answer.objects.get(pk=answer.pk).stop_generation == 0
        if with_branch:
            for model, pk in (
                (new_plan, branch.pk),
                (new_plan, failed.pk),
                (new.get_model("interview", "Funnel"), funnel.pk),
                (new.get_model("interview", "Stage"), stage.pk),
                (new.get_model("interview", "QuestionVariant"), variant.pk),
                (new.get_model("interview", "Interaction"), prompt.pk),
                (new_answer, branch_answer.pk),
                (new.get_model("interview", "Dispatch"), dispatch.pk),
            ):
                assert not model.objects.filter(pk=pk).exists()
    finally:
        call_command("migrate", "interview", verbosity=0)
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []


@pytest.mark.django_db(transaction=True)
def test_historical_stop_evidence_keeps_generation_zero_per_contract(trip):
    """Pin 0017's documented contract: zero defaults, no historical backfill.

    Data populated by PR-14 before 0017 is unsupported; this fixture checks
    that the migration does not infer a generation from old stop evidence.
    """
    predecessor = "0016_remove_plan_interview_plan_branch_and_more"
    revision = trips_services.revision_in_force(trip)
    stopped_at = timezone.now()
    call_command("migrate", "interview", predecessor, verbosity=0)
    try:
        old = migration_state(predecessor)
        session = old.get_model("interview", "Session").objects.create(
            trip_id=trip.pk, status="stopped", stopped_at=stopped_at
        )
        answer = old.get_model("interview", "Answer").objects.create(
            trip_id=trip.pk,
            revision_id=revision.pk,
            session_id=session.pk,
            kind="story",
            status="answered",
            option_ids=[],
            text="Words given during the first stop.",
            given_while_stopped=True,
            idempotency_key="historical-stop-story",
            request_hash="d" * 64,
        )
        call_command("migrate", "interview", verbosity=0)
        new = migration_state("0017_dispatch_replaced_funnel")
        kept_session = new.get_model("interview", "Session").objects.get(pk=session.pk)
        kept_answer = new.get_model("interview", "Answer").objects.get(pk=answer.pk)
        assert (kept_session.status, kept_session.stopped_at) == ("stopped", stopped_at)
        assert kept_answer.given_while_stopped is True
        assert kept_answer.text == answer.text
        assert (kept_session.stop_generation, kept_answer.stop_generation) == (0, 0)
    finally:
        call_command("migrate", "interview", verbosity=0)
