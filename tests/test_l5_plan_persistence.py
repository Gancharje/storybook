"""Batch C: persisted structural acceptance, not literary verification."""

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, OperationalError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tests.l1 import delete_trip
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_editorial_corrections import ref
from tests.test_gateway_completer import SNAPSHOT, Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_plan_validation import text_spec, unit
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_validation, plans, snapshot
from travelbook.editorial.models import EditorialPlan, EditorialUnit, KnowledgeSnapshot
from travelbook.gateway import runtime
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
from travelbook.jobs import clock, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.trips import corpus as trip_corpus

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.fixture
def prepared(book, settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L5 = "deepseek:v4@flash"
    memory = book.remember("A synthetic recollection of waiting.")
    memory_ref = ref("memory", memory)
    answer_ref = memory.original_answer_refs[0]
    kept = snapshot.materialize(book.trip)
    photo = book.uploads[0]
    visual = next(
        row["ref"]
        for row in kept.document["available_component_requests"]
        if row["type"] == "V01" and row["subject_ref"] == photo
    )
    output = {
        "title": "Waiting",
        "motif": None,
        "voice": "neutral",
        "concept": "A story and a photograph.",
        "units": [
            unit(
                "z_story",
                "episode",
                memory_ref,
                [memory_ref, answer_ref],
                [text_spec("story", "T07", "story", memory_ref, "unit:z_story", [answer_ref])],
            ),
            unit(
                "a_photo",
                "topic",
                ref("topic", book.topics[0]),
                [photo],
                [],
                visuals=[visual],
            ),
        ],
        "exclusions": [],
    }
    assert l5_validation.problems(kept, output) == []
    return book.trip, kept, output


def acquisition(trip, identity, *, token="worker-one"):
    job = Job.objects.create(
        trip=trip,
        revision=identity["revision"],
        operation="l5_plan",
        input_hash=jobs.input_hash(identity),
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
        payload=identity,
        max_attempts=3,
    )
    claimed = runner.claim(job.pk, token)
    assert claimed is not None
    return claimed


def answered(prepared, *, repair=False):
    trip, kept, output = prepared
    identity = plans.identity_of(kept)
    job = acquisition(trip, identity)
    script = [answer(json.dumps(output))]
    if repair:
        script.insert(0, answer("not JSON"))
    with plans.request_frame():
        result = make_completer(transport=Scripted(*script), guard=Guard())(
            plans.build_request(kept),
            trip=trip,
            job=job,
            schema="l5_plan",
            validate=lambda output: l5_validation.problems(kept, output),
        )
    return job, identity, [str(result.model_call_id)]


def ready(prepared):
    job, identity, calls = answered(prepared)
    plans.checkpoint(job, identity, prepared[2], calls)
    return job, identity, calls


def test_plan_checkpoint_and_atomic_ordered_structural_acceptance(prepared):
    trip, kept, output = prepared
    job, identity, calls = ready(prepared)
    assert not EditorialPlan.objects.exists()
    job.refresh_from_db()
    assert job.result[plans.CHECKPOINT] == {
        "identity": identity,
        "output": output,
        "model_call_ids": calls,
        "response_digest": runtime.response_digest(output),
    }
    plan = plans.apply_checkpoint(job, identity)
    assert plan.snapshot_id == kept.pk
    assert plan.trip_id == trip.pk
    assert plan.input_hash == jobs.input_hash(identity)
    assert plan.identity == identity
    assert plan.model_call_ids == calls
    assert plan.structural_status == "accepted"
    assert plan.acceptance_limit == l5_validation.ACCEPTANCE_LIMIT
    assert plan.document == output
    assert list(plan.units.values_list("position", "local_id", "document")) == [
        (i, row["local_id"], row) for i, row in enumerate(output["units"])
    ]
    assert plans.current(trip).pk == plan.pk


def test_duplicate_accepted_identity_reuses_without_payment(prepared):
    trip, kept, output = prepared
    identity = plans.identity_of(kept)
    job = acquisition(trip, identity)
    events = []
    scripted = Scripted(answer(json.dumps(output)), events=events)
    with plans.request_frame():
        result = make_completer(transport=scripted, guard=Guard(events))(
            plans.build_request(kept),
            trip=trip,
            job=job,
            schema="l5_plan",
            validate=lambda output: l5_validation.problems(kept, output),
        )
    plans.checkpoint(job, identity, result.data, [result.model_call_id])
    count = ModelCall.objects.count()
    before = list(events)
    first = plans.apply_checkpoint(job, identity)
    assert plans.reuse(job, identity).pk == first.pk
    assert plans.apply_checkpoint(job, identity).pk == first.pk
    assert EditorialPlan.objects.count() == 1
    assert EditorialUnit.objects.count() == 2
    assert ModelCall.objects.count() == count
    assert len(scripted.requests) == 1
    assert events == before
    assert first.model_call_ids == [str(result.model_call_id)]
    assert plans.current(trip).pk == first.pk
    row = EditorialPlan.objects.values().get(pk=first.pk)
    row["id"] = uuid4()
    with pytest.raises(IntegrityError), transaction.atomic():
        EditorialPlan.objects.create(**row)


@pytest.mark.parametrize(
    "position,local_id,constraint",
    (
        (0, "other", "editorial_unit_position"),
        (2, "z_story", "editorial_unit_local_id"),
    ),
)
def test_unit_uniqueness_constraints_independently(prepared, position, local_id, constraint):
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    document = deepcopy(plan.units.first().document)
    document["local_id"] = local_id
    # Isolate the unique indexes from the position/content trigger. The
    # failing transaction also rolls back the test-only trigger disable.
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE editorial_editorialunit DISABLE TRIGGER editorial_unit_written_once"
            )
        EditorialUnit.objects.create(
            plan=plan, position=position, local_id=local_id, document=document
        )
    assert caught.value.__cause__.sqlstate == "23505"
    assert caught.value.__cause__.diag.constraint_name == constraint
    assert plan.units.count() == 2
    # The production trigger still rejects an append outside the document.
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        EditorialUnit.objects.create(plan=plan, position=2, local_id="other", document=document)
    assert caught.value.__cause__.sqlstate == "23514"
    assert "match the accepted position" in str(caught.value)


def test_database_plan_and_units_are_written_once_and_leave_with_trip(prepared):
    trip, _, _ = prepared
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    for model, pk in ((EditorialPlan, plan.pk), (EditorialUnit, plan.units.first().pk)):
        for action in ("UPDATE", "DELETE"):
            table = model._meta.db_table
            sql = (
                f"UPDATE {table} SET id = id WHERE id = %s"
                if action == "UPDATE"
                else f"DELETE FROM {table} WHERE id = %s"
            )
            with (
                pytest.raises(DatabaseError) as caught,
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(sql, [pk])
            assert caught.value.__cause__.sqlstate == "23001"
    delete_trip(trip)
    assert not EditorialPlan.objects.filter(pk=plan.pk).exists()
    assert not EditorialUnit.objects.filter(plan_id=plan.pk).exists()


def test_plan_and_units_roll_back_together_but_checkpoint_survives(prepared, monkeypatch):
    job, identity, _ = ready(prepared)
    original = deepcopy(job.result)

    def fail(_rows):
        raise RuntimeError("synthetic unit write failure")

    monkeypatch.setattr(plans, "_write_units", fail)
    with pytest.raises(RuntimeError, match="synthetic unit"):
        plans.apply_checkpoint(job, identity)
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()
    job.refresh_from_db()
    assert job.result == original


@pytest.mark.parametrize("changed", ("generation", "configuration", "prompt", "schema", "model"))
def test_historical_plan_stays_readable_but_is_not_current(prepared, monkeypatch, changed):
    trip, _, output = prepared
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    if changed == "generation":
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            trip_corpus.changed(trip)
    else:
        original = runtime.text_budget
        if changed in ("configuration", "model"):
            field = "config_version" if changed == "configuration" else "model"
            value = "f" * 64 if changed == "configuration" else "fixture:other"
            monkeypatch.setattr(
                runtime,
                "text_budget",
                lambda operation: replace(original(operation), **{field: value}),
            )
        elif changed == "prompt":
            monkeypatch.setattr(plans.l5_plan, "system_prompt", lambda: "Changed prompt")
        else:
            monkeypatch.setattr(plans.loader, "digest", lambda _name: "f" * 64)
    assert plans.current(trip) is None
    with pytest.raises(ApiError) as caught, plans.consumption_guard(trip, plan.pk):
        pytest.fail("A stale plan reached downstream work.")
    assert caught.value.status == 409
    plan.refresh_from_db()
    assert plan.document == output
    assert plan.units.count() == 2


@pytest.mark.parametrize("damage", ("lease", "generation", "identity", "output", "missing"))
def test_checkpoint_application_revalidates_both_fences_and_output(prepared, damage):
    trip, _, _ = prepared
    job, identity, _ = ready(prepared)
    if damage == "lease":
        Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    elif damage == "generation":
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            trip_corpus.changed(trip)
    else:
        stored = deepcopy(job.result)
        if damage == "identity":
            stored[plans.CHECKPOINT]["identity"]["config_version"] = "f" * 64
        elif damage == "output":
            stored[plans.CHECKPOINT]["output"]["units"][0]["source_refs"] = ["answer:invented"]
        else:
            stored.clear()
        Job.objects.filter(pk=job.pk).update(result=stored)
    with pytest.raises(ApiError):
        plans.apply_checkpoint(job, identity)
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()


def test_checkpoint_is_validated_before_it_is_kept(prepared):
    job, identity, calls = answered(prepared)
    output = deepcopy(prepared[2])
    output["units"][0]["source_refs"] = ["answer:invented"]
    with pytest.raises(ApiError) as caught:
        plans.checkpoint(job, identity, output, calls)
    assert caught.value.code == "invalid_contract"
    job.refresh_from_db()
    assert not job.result
    assert not EditorialPlan.objects.exists()


def test_populated_editorial_migration_round_trip(prepared):
    _, kept, _ = prepared
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    previous = KnowledgeSnapshot.objects.values().get(pk=kept.pk)
    assert plan.units.count() == 2
    try:
        call_command("migrate", "editorial", "0002_correction", verbosity=0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('editorial_editorialplan'), "
                "to_regclass('editorial_editorialunit')"
            )
            assert cursor.fetchone() == (None, None)
        assert KnowledgeSnapshot.objects.values().get(pk=kept.pk) == previous
    finally:
        call_command("migrate", "editorial", verbosity=0)
    assert KnowledgeSnapshot.objects.values().get(pk=kept.pk) == previous
    assert not EditorialPlan.objects.exists() and not EditorialUnit.objects.exists()
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []


def test_database_refuses_partial_units(prepared):
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    row = EditorialPlan.objects.values().get(pk=plan.pk)
    row["id"] = uuid4()
    row["input_hash"] = "e" * 64
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        EditorialPlan.objects.create(**row)
    assert caught.value.__cause__.sqlstate == "23514"
    assert "every unit" in str(caught.value)
    assert EditorialPlan.objects.count() == 1


def test_database_refuses_cross_namespace_collision(prepared):
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)
    row = EditorialPlan.objects.values().get(pk=plan.pk)
    row["id"] = uuid4()
    row["input_hash"] = "e" * 64
    row["document"]["units"][0]["texts"][0]["local_id"] = "a_photo"
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        EditorialPlan.objects.create(**row)
    assert caught.value.__cause__.sqlstate == "23514"
    assert "local IDs" in str(caught.value)
    assert EditorialPlan.objects.count() == 1


def test_publication_holds_both_locks_during_validation_and_unit_write(prepared, monkeypatch):
    trip, _, _ = prepared
    job, identity, _ = ready(prepared)
    validate = l5_validation.problems
    write = plans._write_units
    observed = []

    def probe():
        for model, ident in ((type(trip), trip.pk), (Job, job.pk)):
            with pytest.raises(OperationalError) as caught, transaction.atomic():
                model.objects.select_for_update(nowait=True).get(pk=ident)
            assert caught.value.__cause__.sqlstate == "55P03"
        return True

    def assert_both_locked(where):
        thread = in_background(probe)
        thread.join(10)
        assert not thread.is_alive() and thread.outcome is True
        observed.append(where)

    def validate_locked(kept, output):
        assert_both_locked("validation")
        return validate(kept, output)

    def write_locked(rows):
        assert_both_locked("units")
        write(rows)

    monkeypatch.setattr(l5_validation, "problems", validate_locked)
    monkeypatch.setattr(plans, "_write_units", write_locked)
    plan = plans.apply_checkpoint(job, identity)
    assert observed == ["validation", "units"]
    assert plan.units.count() == 2


@pytest.mark.parametrize("stage", ("checkpoint", "application"))
@pytest.mark.parametrize(
    "damage", ("missing", "foreign", "operation", "fingerprint", "failed", "model", "version")
)
def test_gateway_provenance_is_required_at_both_boundaries(prepared, stage, damage):
    job, identity, calls = answered(prepared)
    output = prepared[2]
    if stage == "application":
        plans.checkpoint(job, identity, output, calls)
    if damage == "missing":
        calls = [*calls, str(uuid4())]
    elif damage == "foreign":
        other = Job.objects.create(
            trip=job.trip,
            revision=job.revision,
            operation=job.operation,
            input_hash="e" * 64,
            max_attempts=1,
        )
        ModelCall.objects.filter(pk=calls[0]).update(job=other)
    else:
        changes = {
            "operation": {"operation": "l5_review"},
            "fingerprint": {"request_fingerprint": "f" * 64},
            "failed": {
                "status": "failed",
                "error_category": "invalid_output",
                "response_digest": "",
            },
            "model": {"model": "fixture:other"},
            "version": {"config_version": "f" * 64},
        }[damage]
        ModelCall.objects.filter(pk=calls[0]).update(**changes)
    if stage == "application":
        result = deepcopy(job.result)
        result[plans.CHECKPOINT]["model_call_ids"] = calls
        Job.objects.filter(pk=job.pk).update(result=result)
    with pytest.raises(ApiError) as caught:
        if stage == "checkpoint":
            plans.checkpoint(job, identity, output, calls)
        else:
            plans.apply_checkpoint(job, identity)
    assert caught.value.code == "invalid_call_provenance"
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()
    job.refresh_from_db()
    if stage == "checkpoint":
        assert not job.result
    else:
        assert job.result[plans.CHECKPOINT]["model_call_ids"] == calls


def test_only_successful_repair_call_can_back_the_plan(prepared):
    job, identity, calls = answered(prepared, repair=True)
    failed = ModelCall.objects.get(job=job, status="failed")
    successful = ModelCall.objects.get(job=job, status="succeeded")
    assert calls == [str(successful.pk)]
    assert failed.request_fingerprint == successful.request_fingerprint
    with pytest.raises(ApiError) as caught:
        plans.checkpoint(job, identity, prepared[2], [str(failed.pk), *calls])
    assert caught.value.code == "invalid_call_provenance"
    plans.checkpoint(job, identity, prepared[2], calls)
    assert plans.apply_checkpoint(job, identity).model_call_ids == calls


def test_lease_expiring_during_unit_write_rolls_back_publication(prepared, monkeypatch):
    job, identity, _ = ready(prepared)
    original = deepcopy(job.result)
    write = plans._write_units
    now = clock.now
    expired = job.lease_expires_at + timedelta(seconds=1)

    def expire_during_write(rows):
        write(rows)
        assert EditorialPlan.objects.count() == 1
        assert EditorialUnit.objects.count() == 2
        assert jobs.lease_is_ours(job)
        monkeypatch.setattr(clock, "now", lambda: expired)

    monkeypatch.setattr(plans, "_write_units", expire_during_write)
    with pytest.raises(ApiError, match="acquisition"):
        plans.apply_checkpoint(job, identity)
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()
    job.refresh_from_db()
    assert job.result == original
    monkeypatch.setattr(clock, "now", now)


@pytest.mark.parametrize("changed", ("response_format", "execution_mode", "output_tokens"))
def test_execution_identity_changes_make_plan_historical(prepared, monkeypatch, changed):
    trip, kept, output = prepared
    job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(job, identity)

    def assert_historical():
        changed_identity = plans.identity_of(kept)
        assert {key for key in identity if identity[key] != changed_identity[key]} == {changed}
        assert plans.current(trip) is None
        with pytest.raises(ApiError) as caught, plans.consumption_guard(trip, plan.pk):
            pytest.fail("Changed execution identity was accepted.")
        assert caught.value.status == 409
        plan.refresh_from_db()
        assert plan.document == output
        assert plan.units.count() == 2

    if changed == "response_format":
        monkeypatch.setattr(plans, "REQUEST_FORMAT", None)
        assert_historical()
    elif changed == "execution_mode":
        monkeypatch.setattr(runtime, "mode", lambda: "live")
        assert_historical()
    else:
        original = runtime.text_budget

        def changed_budget(operation):
            limits = original(operation)
            return replace(limits, output_tokens=limits.output_tokens + 1)

        monkeypatch.setattr(runtime, "text_budget", changed_budget)
        assert_historical()


@pytest.mark.parametrize("stage", ("checkpoint", "application", "both_fields"))
def test_structurally_valid_substitution_is_not_the_gateway_answer(prepared, stage):
    job, identity, calls = answered(prepared)
    _, kept, output = prepared
    digest = hashlib.sha256(
        json.dumps(
            output, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()
    assert ModelCall.objects.get(pk=calls[0]).response_digest == digest
    substitute = deepcopy(output)
    substitute["title"] = "A different but valid title"
    assert l5_validation.problems(kept, substitute) == []
    if stage != "checkpoint":
        plans.checkpoint(job, identity, output, calls)
        stored = deepcopy(job.result)
        stored[plans.CHECKPOINT]["output"] = substitute
        if stage == "both_fields":
            stored[plans.CHECKPOINT]["response_digest"] = runtime.response_digest(substitute)
        Job.objects.filter(pk=job.pk).update(result=stored)
    with pytest.raises(ApiError) as caught:
        if stage == "checkpoint":
            plans.checkpoint(job, identity, substitute, calls)
        else:
            plans.apply_checkpoint(job, identity)
    assert caught.value.code == "invalid_response_digest"
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()


def test_response_digest_is_canonical_not_dependent_on_object_key_order(prepared):
    job, identity, calls = answered(prepared)
    reversed_keys = dict(reversed(list(prepared[2].items())))
    plans.checkpoint(job, identity, reversed_keys, calls)
    assert plans.apply_checkpoint(job, identity).document == prepared[2]


def test_response_digest_migration_round_trip_preserves_call_metadata(prepared):
    job, _, calls = answered(prepared)
    # Compare only the metadata that existed at the down-leg target, plus
    # the digest under test. Later gateway columns do not exist on 0002.
    old = MigrationExecutor(connection).loader.project_state([("gateway", "0002_budget")])
    historical_call = old.apps.get_model("gateway", "ModelCall")
    fields = [field.attname for field in historical_call._meta.concrete_fields]
    stored = ModelCall.objects.values(*fields, "response_digest").get(pk=calls[0])
    assert stored.pop("response_digest") == runtime.response_digest(prepared[2])
    try:
        call_command("migrate", "gateway", "0002_budget", verbosity=0)
        # Read the old fields explicitly: the old table has no digest column.
        assert ModelCall.objects.values(*stored.keys()).get(pk=calls[0]) == stored
        assert Job.objects.filter(pk=job.pk).exists()
    finally:
        # Restore the current gateway head, not just the digest migration.
        call_command("migrate", "gateway", verbosity=0)
    assert ModelCall.objects.values(*stored.keys()).get(pk=calls[0]) == stored
    assert ModelCall.objects.get(pk=calls[0]).response_digest == ""
