"""Publication and isolation of structurally accepted writing, entirely offline."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_catalog_lifecycle import (
    finish,
    production_inputs,
    queue,
    request_of,
)
from tests.test_catalog_lifecycle import (
    isolated_evidence_boundary as isolated_evidence_boundary,
)
from tests.test_catalog_reachability import assert_report_only, by_type, read_without_writes
from tests.test_editorial_snapshot import merge
from tests.test_gateway_completer import Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from travelbook.catalog import corpus as catalog_corpus
from travelbook.catalog import lifecycle
from travelbook.catalog import services as catalog
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    LifecycleEvent,
    ProductionRecord,
    Replacement,
)
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.editorial import (
    l5_review,
    l5_review_validation,
    l5_write,
    l5_write_validation,
    manuscripts,
    plans,
    reviews,
    snapshot,
)
from travelbook.editorial.models import EditorialPlan, Manuscript, ManuscriptBlock
from travelbook.gateway import runtime
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
from travelbook.jobs import runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.knowledge import services as knowledge_services
from travelbook.knowledge.models import Memory

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]
WORDS = "<script>alert(1)</script> A recollection."


@pytest.fixture
def writing_job(prepared):
    trip, kept, _ = prepared
    plan_job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(plan_job, identity)
    return trip, kept, plan


def acquisition(trip, plan, identity):
    job = Job.objects.create(
        trip=trip,
        revision=plan.revision,
        operation="l5_write",
        input_hash=jobs.input_hash(identity),
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
        payload=identity,
        max_attempts=3,
    )
    job = runner.claim(job.pk, "writer")
    assert job is not None
    return job


def checkpointed(writing_job, *, ranges=None):
    trip, _, plan = writing_job
    identity = manuscripts.identity_of(
        plan, band_ranges={"short": (1, 2)} if ranges is None else ranges
    )
    job = acquisition(trip, plan, identity)
    pin = l5_write_validation.BandPin.from_json(identity["band_pin"])
    _, existing, prepared = manuscripts.prepare(job, identity)
    assert existing is None and prepared.payment_ready
    spec = plan.document["units"][0]["texts"][0]
    output = {
        "unit_ref": prepared.unit_ref,
        "blocks": [
            {
                "spec_local_id": spec["local_id"],
                "text": WORDS,
                "source_refs": spec["source_refs"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }
    transport = Scripted(answer(json.dumps(output)))
    with l5_write.request_frame():
        result = make_completer(transport=transport, guard=Guard())(
            prepared.prompt,
            trip=trip,
            job=job,
            schema="l5_write",
            validate=lambda data: l5_write_validation.problems(
                plan, prepared.unit_ref, data, band_pin=pin
            ),
        )
    # The raw response returned by the real settlement path is authoritative.
    # Never manufacture or update a ledger digest in the fixture.
    assert result.data == output
    digest = runtime.response_digest(result.data)
    settled = ModelCall.objects.get(pk=result.model_call_id)
    assert settled.response_digest == digest
    manuscripts.checkpoint(job, identity, prepared, result.data, [result.model_call_id])
    _, existing, empty = manuscripts.prepare(job, identity)
    assert existing is None and empty.prompt is None
    manuscripts.checkpoint(job, identity, empty, empty.empty_record["output"], [])
    job.refresh_from_db()
    checkpoints = job.result[manuscripts.CHECKPOINT]
    assert checkpoints[0]["output"] == result.data
    assert checkpoints[0]["response_digest"] == digest
    assert checkpoints[0]["model_call_ids"] == [str(result.model_call_id)]
    assert checkpoints[1]["model_call_ids"] == []
    return job, identity, checkpoints


def settle_review(manuscript, output, *, transport=None):
    prompt, identity = reviews.prepare_request(manuscript)
    job, _ = Job.objects.get_or_create(
        trip=manuscript.trip,
        revision=manuscript.plan.revision,
        operation="l5_review",
        input_hash=jobs.input_hash(identity),
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
        defaults={"payload": identity, "max_attempts": 3},
    )
    job = runner.claim(job.pk, "reviewer")
    assert job is not None
    _, existing, prepared = reviews.prepare(job, identity)
    assert existing is None and prepared == prompt
    script = Scripted(answer(json.dumps(output))) if transport is None else transport
    with l5_review.request_frame():
        result = make_completer(transport=script, guard=Guard())(
            prompt,
            trip=manuscript.trip,
            job=job,
            schema="l5_review",
            still_held=lambda acquisition: reviews.before_attempt(acquisition, identity, prompt),
            validate=lambda data: l5_review_validation.problems(
                manuscript.plan, manuscript.acceptance["units"], data
            ),
        )
    return job, identity, prompt, result


def reviewed(manuscript, output=None):
    if output is None:
        output = {"issues": [], "summary": "Synthetic clear review."}
    job, identity, prompt, result = settle_review(manuscript, output)
    record = reviews.publish(job, identity, prompt, result.data, result.model_call_id)
    # This helper drives the services directly, not the successor loop.
    # Finish the acquisition as the runner would before reviewing a replacement.
    assert runner.finish(job, {"review_id": str(record.pk)}) == "succeeded"
    return record


def test_publication_is_atomic_ordered_and_keeps_raw_response(writing_job):
    trip, _, plan = writing_job
    job, identity, checkpoints = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    assert manuscript.version == 1
    assert manuscript.plan_id == plan.pk
    assert manuscript.identity == identity
    assert manuscript.checkpoints == checkpoints
    assert manuscript.acceptance["acceptance_limit"] == l5_write_validation.ACCEPTANCE_LIMIT
    assert manuscript.acceptance["band_pin"] == identity["band_pin"]
    assert manuscript.acceptance["units"][0]["findings"][0]["code"] == "word_band"
    assert manuscript.acceptance["units"][1]["blocks"] == []
    block = manuscript.blocks.get()
    component = Component.objects.get(pk=block.component_id)
    assert block.position == block.unit.position == 0
    assert block.document["text"] == component.text == WORDS
    assert component.request.producer == "L5"
    assert component.request.scope_ref == f"unit:{block.unit_id}"
    assert component.request.source_refs == checkpoints[0]["output"]["blocks"][0]["source_refs"]
    assert component.request.type == "T07" and component.request.role == "story"
    assert manuscripts.current(trip).pk == manuscript.pk
    assert manuscripts.publish(job, identity).pk == manuscript.pk
    assert Manuscript.objects.count() == 1


def test_publication_does_not_change_snapshot_or_generation(writing_job):
    trip, kept, plan = writing_job
    before = catalog_corpus.expected_refs(trip)
    job, identity, _ = checkpointed(writing_job)
    written = manuscripts.publish(job, identity)
    trip.refresh_from_db()
    assert trip.corpus_generation == kept.corpus_generation
    assert snapshot.materialize(trip).pk == kept.pk
    assert snapshot.current(trip).digest == kept.digest
    assert plans.current(trip).pk == plan.pk
    assert catalog_corpus.expected_refs(trip) == before
    component = Component.objects.get(pk=written.blocks.get().component_id)
    assert component.request.status == "candidate"
    assert component.request.activation is None
    assert ComponentRequest.objects.filter(
        pk=component.request_id, activation__isnull=True
    ).exists()
    assert f"request:{component.request_id}" not in before
    assert f"request:{component.request_id}" not in {
        row["ref"] for row in catalog_corpus.requests(trip)
    }


def test_preview_owner_escape_and_same_revision_staleness(writing_job, client):
    trip, kept, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    written = manuscripts.publish(job, identity)
    component = Component.objects.get(pk=written.blocks.get().component_id)
    url = f"/trips/{trip.pk}/manuscript/"
    historical = f"{url}{written.pk}/"
    assert client.get(url).status_code == 302
    stranger = get_user_model().objects.create_user("other-owner")
    client.force_login(stranger)
    assert client.get(url).status_code == client.get(historical).status_code == 404
    client.force_login(trip.owner)
    page = client.get(url)
    assert page.status_code == 200
    assert b"&lt;script&gt;" in page.content
    assert b"<script>alert(1)</script>" not in page.content
    unit_ref = refs.Ref("unit", str(plan.units.first().pk))
    assert refs.resolve(trip.pk, unit_ref, revision=plan.revision).ok
    memory = Memory.objects.get(pk=plan.document["units"][0]["scope_ref"].split(":")[1])
    merge(trip, memory, "A different summary.")
    trip.refresh_from_db()
    assert trip.current_revision == plan.revision
    assert trip.corpus_generation > kept.corpus_generation
    assert manuscripts.current(trip) is None
    assert not refs.resolve(trip.pk, unit_ref, revision=plan.revision).ok
    assert not refs.resolve(
        trip.pk, refs.Ref("component", str(component.pk)), revision=plan.revision
    ).ok
    assert client.get(url).status_code == 404
    page = client.get(historical)
    assert page.status_code == 200 and b"Historical" in page.content
    assert b"&lt;script&gt;" in page.content
    assert not refs.resolve(uuid4(), unit_ref, revision=plan.revision).ok


def test_partial_publication_rolls_back_but_checkpoint_survives(writing_job, monkeypatch):
    trip, _, _ = writing_job
    job, identity, checkpoints = checkpointed(writing_job)
    count = ComponentRequest.objects.count()
    original = manuscripts._write_blocks

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("synthetic crash")

    monkeypatch.setattr(manuscripts, "_write_blocks", crash)
    with pytest.raises(RuntimeError, match="synthetic crash"):
        manuscripts.publish(job, identity)
    job.refresh_from_db()
    assert job.result[manuscripts.CHECKPOINT] == checkpoints
    assert not Manuscript.objects.exists() and not ManuscriptBlock.objects.exists()
    assert ComponentRequest.objects.count() == count
    assert manuscripts.current(trip) is None
    monkeypatch.setattr(manuscripts, "_write_blocks", original)
    assert manuscripts.publish(job, identity).blocks.count() == 1


def assert_database_refusal(caught, state, constraint):
    cause = caught.value.__cause__
    assert cause.sqlstate == state
    assert cause.diag.constraint_name == constraint


def test_database_refuses_mutation_and_partial_manuscript(writing_job):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    block = manuscript.blocks.get()
    component = Component.objects.get(pk=block.component_id)
    for model, ident, constraint in (
        (Manuscript, manuscript.pk, "editorial_manuscript_once"),
        (ManuscriptBlock, block.pk, "editorial_manuscript_block_once"),
        (Component, component.pk, "editorial_manuscript_component_once"),
        (ComponentRequest, component.request_id, "editorial_manuscript_request_once"),
    ):
        with pytest.raises(DatabaseError) as caught, transaction.atomic():
            model.objects.filter(pk=ident).update(id=uuid4())
        assert_database_refusal(caught, "23001", constraint)
        # Raw DELETE tests the named trigger, not an ORM cascade or FK.
        with pytest.raises(DatabaseError) as caught, transaction.atomic(), connection.cursor() as c:
            c.execute(f"DELETE FROM {model._meta.db_table} WHERE id = %s", [ident])
        assert_database_refusal(caught, "23001", constraint)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        Component.objects.filter(pk=component.pk).update(text="Altered")
    assert_database_refusal(caught, "23001", "editorial_manuscript_component_once")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ComponentRequest.objects.filter(pk=component.request_id).update(role="title")
    assert_database_refusal(caught, "23001", "editorial_manuscript_request_once")

    # New input identity, valid parent, but deliberately no block rows.
    row = new_manuscript_row(manuscript)
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        incomplete = Manuscript.objects.create(**row)
        assert not incomplete.blocks.exists()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS editorial_manuscript_complete IMMEDIATE")
    assert_database_refusal(caught, "23514", "editorial_manuscript_complete")
    assert Manuscript.objects.count() == 1


def new_manuscript_row(manuscript):
    row = Manuscript.objects.values().get(pk=manuscript.pk)
    identity = manuscripts.identity_of(manuscript.plan, band_ranges={"short": (1, 20)})
    pin = l5_write_validation.BandPin.from_json(identity["band_pin"])
    acceptance = l5_write_validation.validate_manuscript(
        manuscript.plan, [cp["output"] for cp in row["checkpoints"]], band_pin=pin
    ).acceptance_record()
    row.update(
        id=uuid4(),
        version=manuscript.version + 1,
        job_id=uuid4(),
        identity=identity,
        input_hash=manuscripts.accepted_input_hash(identity),
        acceptance=acceptance,
    )
    return row


def test_database_identity_and_position_constraints(writing_job):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    # Different valid identity with a duplicate hash isolates the hash constraint.
    row = new_manuscript_row(manuscript)
    row["input_hash"] = manuscript.input_hash
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Manuscript.objects.create(**row)
    assert_database_refusal(caught, "23505", "editorial_manuscript_input")
    # Even lying about the hash cannot evade the independently pinned identity.
    row = Manuscript.objects.values().get(pk=manuscript.pk)
    row.update(id=uuid4(), version=2, job_id=uuid4(), input_hash="f" * 64)
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Manuscript.objects.create(**row)
    assert_database_refusal(caught, "23505", "editorial_manuscript_identity")

    block = ManuscriptBlock.objects.values().get(manuscript=manuscript)
    block.update(id=uuid4(), spec_local_id="other_spec", component_id=uuid4())
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        ManuscriptBlock.objects.create(**block)
    assert_database_refusal(caught, "23505", "editorial_block_position")


@pytest.mark.parametrize(
    ("position_collision", "constraint"),
    [
        (True, "editorial_block_position"),
        (False, "editorial_block_spec"),
    ],
)
def test_block_uniqueness_constraints_independently(writing_job, position_collision, constraint):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    block = ManuscriptBlock.objects.values().get(manuscript=manuscript)
    original_id = block["id"]

    # Use a real, distinct component so neither the one-to-one index nor
    # a foreign key can explain the refusal. Only one block key collides.
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        component = Component.objects.values().get(pk=block["component_id"])
        request = ComponentRequest.objects.values().get(pk=component["request_id"])
        request["id"] = uuid4()
        ComponentRequest.objects.create(**request)
        component.update(id=uuid4(), request_id=request["id"])
        Component.objects.create(**component)
        block.update(id=uuid4(), component_id=component["id"])
        if position_collision:
            block["spec_local_id"] = "other_spec"
        else:
            block["position"] += 1
        # The production trigger can report the same name as the index.
        # Roll back this test-only DDL even if the expected refusal is absent.
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE editorial_manuscriptblock "
                "DISABLE TRIGGER editorial_manuscript_block_once"
            )
        ManuscriptBlock.objects.create(**block)
        pytest.fail("The underlying uniqueness constraint admitted a duplicate.")
    assert_database_refusal(caught, "23505", constraint)

    assert list(manuscript.blocks.values_list("pk", flat=True)) == [original_id]
    assert not Component.objects.filter(pk=component["id"]).exists()
    assert not ComponentRequest.objects.filter(pk=request["id"]).exists()
    # The rollback restored the production trigger, not just the data.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgenabled FROM pg_trigger "
            "WHERE tgrelid = 'editorial_manuscriptblock'::regclass "
            "AND tgname = 'editorial_manuscript_block_once'"
        )
        assert cursor.fetchone() == ("O",)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ManuscriptBlock.objects.filter(pk=original_id).update(position=2)
    assert_database_refusal(caught, "23001", "editorial_manuscript_block_once")


def test_database_raw_response_mismatch(writing_job):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    row = new_manuscript_row(manuscript)
    row["checkpoints"][0]["output"]["blocks"][0]["text"] = "Different raw text."
    row["checkpoints"][0]["response_digest"] = runtime.response_digest(
        row["checkpoints"][0]["output"]
    )
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Manuscript.objects.create(**row)
    assert_database_refusal(caught, "23514", "editorial_manuscript_raw_response")


def test_duplicate_job_reuses_accepted_input_without_payment(writing_job, monkeypatch):
    trip, _, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    first = manuscripts.publish(job, identity)
    # A distinct delivery can have a different admission ceiling, but the
    # actual logical writing input and payment identity remain unchanged.
    original = runtime.text_budget

    def smaller(operation):
        budget = original(operation)
        if operation == "l5_write":
            return replace(budget, context_tokens=budget.context_tokens - 1)
        return budget

    monkeypatch.setattr(runtime, "text_budget", smaller)
    duplicate_identity = manuscripts.identity_of(
        plan, band_pin=l5_write_validation.BandPin.from_json(identity["band_pin"])
    )
    assert duplicate_identity != identity
    duplicate = acquisition(trip, plan, duplicate_identity)
    assert duplicate.pk != job.pk
    assert manuscripts.CHECKPOINT not in duplicate.result
    count = ModelCall.objects.count()
    models = (Manuscript, ManuscriptBlock, Component, ComponentRequest)
    counts = [model.objects.count() for model in models]
    assert manuscripts.reuse(duplicate, duplicate_identity).pk == first.pk
    assert manuscripts.publish(duplicate, duplicate_identity).pk == first.pk
    assert ModelCall.objects.count() == count
    assert counts == [model.objects.count() for model in models]


def test_catalog_lifecycle_is_mutable_but_content_is_not(writing_job):
    trip, _, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    component = Component.objects.get(pk=manuscript.blocks.get().component_id)
    request = component.request
    Component.objects.filter(pk=component.pk).update(review_status="accepted")
    lifecycle.transition(trip, request.pk, "approved", expected_revision=plan.revision)
    component.refresh_from_db()
    request.refresh_from_db()
    assert component.review_status == "accepted" and request.status == "approved"
    assert component.text == WORDS
    ref = refs.Ref("component", str(component.pk))
    assert not refs.resolve(trip.pk, ref, revision=plan.revision).ok
    reviewed(manuscript)
    assert refs.resolve(trip.pk, ref, revision=plan.revision).ok
    Component.objects.filter(pk=component.pk).update(review_status="rejected", active=False)
    assert not refs.resolve(trip.pk, ref, revision=plan.revision).ok
    assert manuscripts.preview(trip.owner, trip.pk)["units"][0]["blocks"] == []
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        Component.objects.filter(pk=component.pk).update(provenance={})
    assert_database_refusal(caught, "23001", "editorial_manuscript_component_once")


def test_write_configuration_staleness_without_corpus_change(writing_job, monkeypatch):
    trip, kept, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    first = manuscripts.publish(job, identity)
    original = runtime.text_budget

    def changed(operation):
        budget = original(operation)
        if operation == "l5_write":
            return replace(budget, output_tokens=budget.output_tokens + 1)
        return budget

    monkeypatch.setattr(runtime, "text_budget", changed)
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    assert manuscripts.current(trip) is None
    component = refs.Ref("component", str(first.blocks.get().component_id))
    assert not refs.resolve(trip.pk, component, revision=plan.revision).ok
    assert manuscripts.preview(trip.owner, trip.pk, first.pk)["current"] is False
    with pytest.raises(ApiError, match="manuscript input"):
        manuscripts.reuse(job, identity)


def test_new_version_only_current_and_upstream_host_text_survives(writing_job, monkeypatch):
    trip, kept, plan = writing_job
    identity = manuscripts.identity_of(plan, band_ranges={"short": (1, 2)})
    job = Job.objects.create(
        trip=trip,
        revision=plan.revision,
        operation="l5_write",
        input_hash=jobs.input_hash(identity),
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
        payload=identity,
        max_attempts=3,
    )
    unit = plan.document["units"][0]
    spec = unit["texts"][0]
    output = {
        "unit_ref": f"unit:{unit['local_id']}",
        "blocks": [
            {
                "spec_local_id": spec["local_id"],
                "text": WORDS,
                "source_refs": spec["source_refs"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }
    transport = Scripted(answer(json.dumps(output)))
    complete = make_completer(transport=transport, guard=Guard())
    with monkeypatch.context() as scripted:
        scripted.setattr(runtime, "default_completer", lambda: complete)
        assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert len(transport.requests) == 1
    first = Manuscript.objects.get(pk=job.result["manuscript_id"], job_id=job.pk)
    other, other_identity, _ = checkpointed(writing_job, ranges={"short": (1, 20)})
    second = manuscripts.publish(other, other_identity)
    assert (first.version, second.version) == (1, 2)
    assert manuscripts.current(trip).pk == second.pk
    old_component = first.blocks.get().component_id
    assert not refs.resolve(
        trip.pk, refs.Ref("component", str(old_component)), revision=plan.revision
    ).ok
    spec = plan.document["units"][0]["texts"][0]
    source = spec["source_refs"][0]
    request = catalog.create_request(
        trip,
        {
            "type": "T07",
            "role": "story",
            "subject_ref": spec["subject_ref"],
            "scope_ref": spec["subject_ref"],
            "source_refs": [source],
            "payload": {"text": "Upstream text.", "source_refs": [source]},
            "description": "Upstream text.",
            "visual_constraints": [],
            "priority": "normal",
        },
        producer="host",
        expected_revision=plan.revision,
    )
    ref = f"request:{request.pk}"
    assert ref in catalog_corpus.expected_refs(trip)
    assert ref in snapshot.project(trip)["source_index"]
    assert snapshot.current(trip) is None
    assert snapshot.materialize(trip).digest != kept.digest
    assert manuscripts.current(trip) is None
    with pytest.raises(ApiError):
        manuscripts.publish(other, other_identity)


def test_populated_manuscript_migration_round_trip(writing_job):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    plan_before = EditorialPlan.objects.values().get(pk=manuscript.plan_id)
    component_id = manuscript.blocks.get().component_id
    try:
        call_command("migrate", "editorial", "0003_editorial_plan", verbosity=0)
        assert EditorialPlan.objects.values().get(pk=manuscript.plan_id) == plan_before
        assert not Component.objects.filter(pk=component_id).exists()
    finally:
        call_command("migrate", "editorial", "0006_generation", verbosity=0)
    assert not Manuscript.objects.exists()
    assert EditorialPlan.objects.values().get(pk=manuscript.plan_id) == plan_before
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []


def test_catalog_operational_transitions_preserve_current_plan(writing_job):
    trip, kept, plan = writing_job
    # The plan selects an upstream visual. JSONField exact None means JSON
    # null, not SQL NULL: unconditional requests are stored with SQL NULL.
    selected = plan.document["units"][1]["visual_request_refs"][0]
    assert selected in {row["ref"] for row in kept.document["available_component_requests"]}
    request = ComponentRequest.objects.get(
        pk=selected.split(":")[1],
        trip=trip,
        status="candidate",
        activation__isnull=True,
        revision__number=plan.revision,
    )
    assert request.activation is None
    revision = plan.revision
    inputs = production_inputs(request)
    inputs["evidence_hashes"] = knowledge_services.materialization_evidence(
        trip, request.pk, inputs["origin"], expected_revision=revision
    )
    lifecycle.transition(trip, request.pk, "approved", expected_revision=revision)
    attempt = lifecycle.transition(
        trip,
        request.pk,
        "queued",
        expected_revision=revision,
        production_inputs=inputs,
    )
    lifecycle.transition(
        trip, request.pk, "failed", expected_revision=revision, attempt_id=attempt.pk
    )
    lifecycle.transition(
        trip,
        request.pk,
        "queued",
        expected_revision=revision,
        production_inputs=inputs,
    )
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=revision)
    assert snapshot.current(trip) is None
    assert plans.current(trip) is None
    lifecycle.reactivate(trip.owner, trip.pk, request.pk, expected_revision=revision)
    restored = snapshot.materialize(trip)
    assert restored.corpus_generation > kept.corpus_generation
    assert restored.pk != kept.pk


def test_catalog_migration_preserves_populated_manuscript_links(
    writing_job, isolated_evidence_boundary
):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    block = manuscript.blocks.get()
    component_id = block.component_id
    request_id = block.component.request_id
    before = (
        Manuscript.objects.values().get(pk=manuscript.pk),
        ManuscriptBlock.objects.values().get(pk=block.pk),
        Component.objects.values().get(pk=component_id),
        ComponentRequest.objects.values().get(pk=request_id),
    )

    def assert_preserved():
        assert before == (
            Manuscript.objects.values().get(pk=manuscript.pk),
            ManuscriptBlock.objects.values().get(pk=block.pk),
            Component.objects.values().get(pk=component_id),
            ComponentRequest.objects.values().get(pk=request_id),
        )

    request = request_of(manuscript.trip)
    component = finish(manuscript.trip, request, queue(manuscript.trip, request))
    lifecycle.transition(
        manuscript.trip, request.pk, "excluded", expected_revision=manuscript.plan.revision
    )
    successor = lifecycle.replace_excluded(
        manuscript.trip.owner,
        manuscript.trip_id,
        request.pk,
        expected_revision=manuscript.plan.revision,
    )
    second = finish(manuscript.trip, successor, queue(manuscript.trip, successor))
    assert Replacement.objects.filter(predecessor=request, successor=successor).exists()
    assert ProductionRecord.objects.filter(component_id__in=[component.pk, second.pk]).count() == 2
    new_content = list(
        Component.objects.filter(pk__in=[component.pk, second.pk]).order_by("pk").values()
    )
    try:
        call_command("migrate", "catalog", "0001_initial", verbosity=0)
        assert_preserved()
        call_command("migrate", "catalog", "0004_lineage_ownership", verbosity=0)
        assert_preserved()
        call_command("migrate", "catalog", "0001_initial", verbosity=0)
        assert_preserved()
    finally:
        call_command("migrate", "catalog", "0004_lineage_ownership", verbosity=0)
    assert_preserved()
    assert not ProductionRecord.objects.exists()
    assert not Replacement.objects.exists()
    assert not LifecycleEvent.objects.exists()
    assert (
        list(Component.objects.filter(pk__in=[component.pk, second.pk]).order_by("pk").values())
        == new_content
    )
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []


def test_catalog_dependency_change_invalidates_actual_snapshot_and_plan(writing_job):
    trip, kept, plan = writing_job
    selected = plan.document["units"][1]["visual_request_refs"][0]
    request = ComponentRequest.objects.get(pk=selected.split(":")[1], trip=trip)
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    missing = f"claim:{uuid4()}"
    ComponentRequest.objects.filter(pk=request.pk).update(dependencies=[missing])
    assert snapshot.current(trip) is None
    assert plans.current(trip) is None
    assert snapshot.project(trip)["source_index"][selected]["status"] == "diagnostic"


@pytest.mark.parametrize("invalidate_before_completion", [False, True])
def test_materialization_keeps_l5_review_gate_and_legacy_distinction(
    writing_job, invalidate_before_completion
):
    trip, kept, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    component = manuscript.blocks.get().component
    request = component.request
    rev = plan.revision
    with pytest.raises(ApiError) as caught:
        knowledge_services.materialization_evidence(trip, request.pk, "text", expected_revision=rev)
    assert caught.value.code == "component_unavailable"
    reviewed(manuscript)
    hashes = knowledge_services.materialization_evidence(
        trip, request.pk, "text", expected_revision=rev
    )
    assert hashes
    assert not ProductionRecord.objects.filter(component=component).exists()
    assert refs.resolve(trip.pk, refs.Ref("component", str(component.pk)), revision=rev).ok
    lifecycle.transition(trip, request.pk, "approved", expected_revision=rev)
    inputs = {
        "origin": "text",
        "production_version": "fixture-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": hashes,
    }
    attempt = lifecycle.transition(
        trip, request.pk, "queued", expected_revision=rev, production_inputs=inputs
    )

    def complete():
        return lifecycle.complete(
            trip,
            request.pk,
            attempt_id=attempt.pk,
            expected_revision=rev,
            data=component.text,
            provenance_value=component.provenance,
            **inputs,
        )

    if not invalidate_before_completion:
        assert complete().pk == component.pk
        request.refresh_from_db()
        assert request.status == "ready"
        assert ProductionRecord.objects.get(component=component).attempt_id == attempt.pk
    Component.objects.filter(pk=component.pk).update(review_status="rejected")
    assert not refs.resolve(trip.pk, refs.Ref("component", str(component.pk)), revision=rev).ok
    with pytest.raises(ApiError) as caught:
        knowledge_services.materialization_evidence(trip, request.pk, "text", expected_revision=rev)
    assert caught.value.code == "component_unavailable"
    if invalidate_before_completion:
        with pytest.raises(ApiError) as caught:
            complete()
        assert caught.value.code == "component_unavailable"
        assert not ProductionRecord.objects.filter(component=component).exists()
        request.refresh_from_db()
        assert request.status == "queued"
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk


def test_reachability_read_preserves_l5_review_and_publication_fences(client, writing_job):
    trip, kept, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    client.force_login(trip.owner)
    # A report between checkpoint and publication cannot consume the paid
    # checkpoint, invalidate the plan, or create a manuscript.
    before = read_without_writes(client, trip)
    assert_report_only(before)
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    manuscript = manuscripts.publish(job, identity)
    component = manuscript.blocks.get().component
    request = component.request
    ref = f"request:{request.pk}"

    def text_route(report):
        return by_type(report)[request.type]["routes"][0]

    pending = read_without_writes(client, trip)
    assert_report_only(pending)
    assert ref not in text_route(pending)["evidence_request_refs"]
    assert any(
        item["request_ref"] == ref
        for item in by_type(pending)[request.type]["missing_evidence"]
    )
    reviewed(manuscript)
    reviewed_report = read_without_writes(client, trip)
    assert_report_only(reviewed_report)
    assert ref in text_route(reviewed_report)["evidence_request_refs"]
    assert by_type(reviewed_report)[request.type]["status"] == "supported"
    assert not ProductionRecord.objects.filter(component=component).exists()
    assert refs.resolve(
        trip.pk, refs.Ref("component", str(component.pk)), revision=plan.revision
    ).ok
    Component.objects.filter(pk=component.pk).update(review_status="rejected")
    rejected = read_without_writes(client, trip, slash="/")
    assert ref not in text_route(rejected)["evidence_request_refs"]
    assert not refs.resolve(
        trip.pk, refs.Ref("component", str(component.pk)), revision=plan.revision
    ).ok
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
