"""Publication and isolation of structurally accepted writing, entirely offline."""

import json
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_editorial_snapshot import merge
from tests.test_gateway_completer import Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from travelbook.catalog import corpus as catalog_corpus
from travelbook.catalog import services as catalog
from travelbook.catalog.models import Component, ComponentRequest
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_write, l5_write_validation, manuscripts, plans, snapshot
from travelbook.editorial.models import EditorialPlan, Manuscript, ManuscriptBlock
from travelbook.gateway import runtime
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
from travelbook.jobs import runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.knowledge.models import Memory

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]
WORDS = "<script>alert(1)</script> A recollection."


@pytest.fixture
def writing_job(prepared):
    trip, kept, _ = prepared
    plan_job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(plan_job, identity)
    return trip, kept, plan


def checkpointed(writing_job, *, ranges=None):
    trip, _, plan = writing_job
    identity = manuscripts.identity_of(
        plan, band_ranges={"short": (1, 2)} if ranges is None else ranges
    )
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
    pin = l5_write_validation.BandPin.from_json(identity["band_pin"])
    prepared = l5_write.preflight(plan, band_pin=pin)
    spec = plan.document["units"][0]["texts"][0]
    output = {
        "unit_ref": prepared[0].unit_ref,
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
            prepared[0].prompt,
            trip=trip,
            job=job,
            schema="l5_write",
            validate=lambda data: l5_write_validation.problems(
                plan, prepared[0].unit_ref, data, band_pin=pin
            ),
        )
    # The raw response returned by the real settlement path is authoritative.
    # Never manufacture or update a ledger digest in the fixture.
    assert result.data == output
    digest = runtime.response_digest(result.data)
    settled = ModelCall.objects.get(pk=result.model_call_id)
    assert settled.response_digest == digest
    checkpoints = [
        {
            "output": result.data,
            "model_call_ids": [str(result.model_call_id)],
            "response_digest": digest,
        },
        {
            "output": prepared[1].empty_record["output"],
            "model_call_ids": [],
            "response_digest": runtime.response_digest(prepared[1].empty_record["output"]),
        },
    ]
    jobs.checkpoint(job, {manuscripts.CHECKPOINT: checkpoints})
    return job, identity, checkpoints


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


def test_database_refuses_mutation_and_partial_manuscript(writing_job):
    job, identity, _ = checkpointed(writing_job)
    manuscript = manuscripts.publish(job, identity)
    for model in (Manuscript, ManuscriptBlock):
        with pytest.raises(DatabaseError), transaction.atomic():
            model.objects.update(id=uuid4())
    component = Component.objects.get(pk=manuscript.blocks.get().component_id)
    with pytest.raises(DatabaseError), transaction.atomic():
        Component.objects.filter(pk=component.pk).update(text="Altered")
    with pytest.raises(DatabaseError), transaction.atomic():
        ComponentRequest.objects.filter(pk=component.request_id).update(role="title")
    row = Manuscript.objects.values().get(pk=manuscript.pk)
    row.update(id=uuid4(), version=2, job_id=uuid4())
    with pytest.raises(IntegrityError), transaction.atomic():
        Manuscript.objects.create(**row)
    assert Manuscript.objects.count() == 1


def test_new_version_only_current_and_upstream_host_text_survives(writing_job):
    trip, kept, plan = writing_job
    job, identity, _ = checkpointed(writing_job)
    first = manuscripts.publish(job, identity)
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
        call_command("migrate", "editorial", "0004_manuscript", verbosity=0)
    assert not Manuscript.objects.exists()
    assert EditorialPlan.objects.values().get(pk=manuscript.plan_id) == plan_before
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []
