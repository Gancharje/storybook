"""Generation orchestration, HTTP ownership and version-bound acknowledgement."""

import json
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_api_trips import api, token
from tests.test_editorial_corrections import apply, flag, original_answer, ref
from tests.test_gateway_completer import Scripted
from tests.test_interview_kit import Book
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_runner import WorkerDied, reply, scripted_handler
from tests.test_l5_plan_runner import no_broker as no_broker
from tests.test_l5_review_validation import issue, response
from travelbook.catalog.models import Component
from travelbook.core.errors import ApiError
from travelbook.editorial import generation, l5_review, manuscripts, reviews
from travelbook.editorial.models import Generation, KnowledgeSnapshot, Manuscript, RewriteAllowance
from travelbook.gateway import runtime
from travelbook.gateway.models import ModelCall
from travelbook.interview import services as interview
from travelbook.jobs import reconcile, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def command(trip, **changes):
    return {
        "expected_revision": trip.current_revision,
        "generate": True,
        "consent": True,
        "close_interview": True,
        **changes,
    }


def start(trip, *, key=None, **changes):
    return generation.start(
        trip.owner, trip.pk, command(trip, **changes), idempotency_key=key or str(uuid4())
    )


def send(client, trip, suffix, body, *, key=None, csrf=True):
    headers = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
    if csrf:
        headers["HTTP_X_CSRFTOKEN"] = token(client)
    return client.post(
        f"/api/v1/trips/{trip.pk}/{suffix}",
        data=json.dumps(body),
        content_type="application/json",
        **headers,
    )


def publication(trip):
    return generation.publication(trip.owner, trip.pk)


def output_for(document):
    unit = document["units"][0]
    spec = unit["texts"][0]
    return {
        "unit_ref": f"unit:{unit['local_id']}",
        "blocks": [
            {
                "spec_local_id": spec["local_id"],
                "text": "A remembered wait.",
                "source_refs": spec["source_refs"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }


def test_generation_receipt_first_and_concurrent_keys(prepared):
    trip, _, _ = prepared
    key = str(uuid4())
    body = command(trip)

    def call():
        return generation.start(trip.owner, trip.pk, body, idempotency_key=str(uuid4())).body

    workers = [in_background(call), in_background(call)]
    for worker in workers:
        worker.join(10)
        assert not worker.is_alive() and isinstance(worker.outcome, dict)
    assert workers[0].outcome["generation_id"] == workers[1].outcome["generation_id"]
    assert Generation.objects.count() == 1
    assert Job.objects.filter(operation="l5_plan").count() == 1
    first = generation.start(trip.owner, trip.pk, body, idempotency_key=key)
    with transaction.atomic():
        type(trip).objects.select_for_update().get(pk=trip.pk)
        trip_corpus.changed(trip)
    replay = generation.start(trip.owner, trip.pk, body, idempotency_key=key)
    assert replay.replayed and replay.body == first.body
    with pytest.raises(ApiError) as caught:
        generation.start(trip.owner, trip.pk, {**body, "consent": False}, idempotency_key=key)
    assert caught.value.status == 409
    assert publication(trip)["state"] == "stale"
    assert Generation.objects.count() == 1


def test_generation_consent_closure_and_pending_protection_are_atomic(book):
    trip = book.trip
    with pytest.raises(ApiError):
        start(trip, consent=False)
    with pytest.raises(ApiError) as caught:
        start(trip, close_interview=False)
    assert caught.value.status == 409
    answer = original_answer(trip, "A protected story still awaiting extraction.")
    apply(trip, flag(trip, ref("answer", answer), "protect", True))
    before = KnowledgeSnapshot.objects.count()
    with pytest.raises(ApiError) as caught:
        start(trip)
    assert caught.value.code == "protected_extraction_pending"
    assert KnowledgeSnapshot.objects.count() == before
    assert not Generation.objects.exists()
    assert not Job.objects.filter(operation="l5_plan").exists()
    assert not interview.state(trip)["stopped"]


@pytest.mark.parametrize("slash", ["", "/"])
def test_generation_api_owner_csrf_and_read_only(prepared, slash):
    trip, _, _ = prepared
    owner = api(trip.owner)
    other = api(get_user_model().objects.create_user("other"))
    uri = f"/api/v1/trips/{trip.pk}/publication{slash}"
    assert other.get(uri).status_code == 404
    assert send(other, trip, "generate" + slash, command(trip)).status_code == 404
    assert send(owner, trip, "generate" + slash, command(trip), csrf=False).status_code == 403
    before = owner.get(uri)
    assert before.status_code == 200 and before.json()["state"] == "not_started"
    assert not Generation.objects.exists()
    result = send(owner, trip, "generate" + slash, command(trip))
    assert result.status_code == 202 and not result.has_header("Location")
    stored = list(Generation.objects.values())
    count = Job.objects.count()
    for _ in range(2):
        shown = owner.get(uri)
        assert shown.status_code == 200
        assert shown["Cache-Control"] == "private, no-store"
        assert shown.json()["state"] == "plan"
        assert shown.json()["ordered_pages"] == []
        assert shown.json()["pdf_status"] == "not_started"
    assert list(Generation.objects.values()) == stored
    assert Job.objects.count() == count
    assert not ModelCall.objects.filter(operation__startswith="l5").exists()


def test_generation_recovers_every_successor_boundary(prepared, monkeypatch):
    trip, _, planned = prepared
    first = output_for(planned)
    replacement = deepcopy(first)
    replacement["blocks"][0]["text"] = "A grounded recollection."
    findings = response(
        issue(
            "unsupported_fact",
            unit=first["unit_ref"],
            spec=first["blocks"][0]["spec_local_id"],
        )
    )
    script = Scripted(
        reply(planned), reply(first), reply(findings), reply(replacement), reply(response())
    )
    scripted_handler(monkeypatch, script)
    start(trip)
    flow = Generation.objects.get()
    move = generation._move

    def die(*args, **kwargs):
        move(*args, **kwargs)
        raise WorkerDied

    for stage, successor in (
        ("plan", "writing"),
        ("writing", "review"),
        ("review", "rewrite"),
        ("rewrite", "re_review"),
        ("re_review", "ready"),
    ):
        flow.refresh_from_db()
        assert flow.stage == stage
        job_id = flow.links[stage]
        # Pause, cancel and retry each exact stage, without resetting lineage.
        jobs.pause(trip, job_id, "Synthetic budget pause")
        generation.advance(flow.pk)
        assert publication(trip)["state"] == "paused"
        jobs.resume(trip, job_id)
        jobs.cancel(trip, job_id)
        generation.advance(flow.pk)
        assert publication(trip)["state"] == "canceled"
        jobs.retry(trip, job_id)
        flow.refresh_from_db()
        assert flow.stage == stage and flow.links[stage] == job_id
        assert runner.execute(job_id) == "succeeded"
        before = Job.objects.count()
        with monkeypatch.context() as crashing:
            crashing.setattr(generation, "_move", die)
            with pytest.raises(WorkerDied):
                generation.advance(flow.pk)
        flow.refresh_from_db()
        assert flow.stage == stage and Job.objects.count() == before
        # The periodic job reconciler (not a GET or another generate receipt)
        # recovers the committed predecessor and queues/reuses its successor.
        reconcile.reconcile()
        flow.refresh_from_db()
        assert flow.stage == successor
        reconcile.reconcile()
        flow.refresh_from_db()
        assert flow.stage == successor
    assert len(script.requests) == 5
    assert Manuscript.objects.count() == 2
    assert RewriteAllowance.objects.count() == 1
    shown = publication(trip)
    assert shown["state"] == "ready" and shown["preview"]["version"] == 2
    assert not shown["acknowledged"] and not shown["pdf_approved"]
    assert shown["ordered_pages"] == []
    receipt = start(trip)
    assert receipt.body["generation_id"] == str(flow.pk)
    assert RewriteAllowance.objects.count() == 1


def test_generation_pause_cancel_and_retry_do_not_restart_plan(prepared):
    trip, _, _ = prepared
    start(trip)
    flow = Generation.objects.get()
    pk = flow.links["plan"]
    jobs.pause(trip, pk, "Synthetic budget pause")
    reconcile.reconcile()
    assert publication(trip)["state"] == "paused"
    start(trip)
    assert Job.objects.filter(operation="l5_plan").count() == 1
    jobs.resume(trip, pk)
    jobs.cancel(trip, pk)
    reconcile.reconcile()
    assert publication(trip)["state"] == "canceled"
    jobs.retry(trip, pk)
    assert publication(trip)["state"] == "plan"
    assert Generation.objects.get().links == {"plan": pk}


def test_acknowledgement_is_bound_to_clear_review_and_never_pdf_approval(prepared, monkeypatch):
    trip, _, planned = prepared
    first = output_for(planned)
    scripted_handler(monkeypatch, Scripted(reply(planned), reply(first), reply(response())))
    start(trip)
    for stage in ("plan", "writing", "review"):
        flow = Generation.objects.get()
        assert flow.stage == stage
        assert runner.execute(flow.links[stage]) == "succeeded"
        generation.advance(flow.pk)
    state = publication(trip)
    assert state["state"] == "ready"
    data = {
        "expected_revision": trip.current_revision,
        "manuscript_id": state["preview"]["manuscript_id"],
        "review_id": state["preview"]["review_id"],
        "acknowledge": True,
    }
    client = api(trip.owner)
    wrong = {**data, "review_id": str(uuid4())}
    assert send(client, trip, "publication/acknowledge", wrong).status_code == 409
    assert not publication(trip)["acknowledged"]
    key = str(uuid4())
    answer = send(client, trip, "publication/acknowledge/", data, key=key)
    assert answer.status_code == 200
    assert publication(trip)["acknowledged"] and not publication(trip)["pdf_approved"]
    # A legitimate distinct writing configuration can publish a replacement
    # without changing the source revision. Do not copy the old acknowledgement.
    old = Manuscript.objects.get(pk=data["manuscript_id"])
    changed, made = manuscripts.enqueue(trip, plan_id=old.plan_id, band_ranges={"short": (1, 2)})
    assert made
    scripted_handler(monkeypatch, Scripted(reply(first)))
    assert runner.execute(changed.pk) == "succeeded"
    replacement = manuscripts.current(trip)
    assert replacement.pk != old.pk and replacement.version == old.version + 1
    assert publication(trip)["state"] == "stale"
    before = Job.objects.count()
    with pytest.raises(ApiError, match="execution identity") as caught:
        start(trip)
    assert caught.value.status == 409
    assert Job.objects.count() == before
    assert Generation.objects.count() == 1
    assert publication(trip)["state"] == "stale"
    assert not publication(trip)["acknowledged"]
    assert send(client, trip, "publication/acknowledge", data).status_code == 409
    with transaction.atomic():
        type(trip).objects.select_for_update().get(pk=trip.pk)
        trip_corpus.changed(trip)
    assert not publication(trip)["acknowledged"]
    assert send(client, trip, "publication/acknowledge", data).status_code == 409
    assert send(client, trip, "publication/acknowledge", data, key=key).json() == answer.json()


def test_generation_ui_escaped_owner_only(prepared, monkeypatch):
    trip, _, planned = prepared
    planned = deepcopy(planned)
    planned["title"] = "<script>synthetic title</script>"
    scripted_handler(
        monkeypatch, Scripted(reply(planned), reply(output_for(planned)), reply(response()))
    )
    start(trip)
    for stage in ("plan", "writing", "review"):
        flow = Generation.objects.get()
        assert runner.execute(flow.links[stage]) == "succeeded"
        generation.advance(flow.pk)
    path = f"/trips/{trip.pk}/generate/"
    client = api(trip.owner)
    page = client.get(path)
    assert page.status_code == 200
    assert b"&lt;script&gt;synthetic title&lt;/script&gt;" in page.content
    assert b"<script>synthetic title</script>" not in page.content
    assert b'name="review_id"' in page.content
    other = api(get_user_model().objects.create_user("other"))
    assert other.get(path).status_code == 404


def test_populated_generation_migration_reversal(prepared):
    trip, _, _ = prepared
    start(trip)
    before = list(KnowledgeSnapshot.objects.values())
    try:
        call_command("migrate", "editorial", "0005_review_lineage", verbosity=0)
        assert list(KnowledgeSnapshot.objects.values()) == before
    finally:
        call_command("migrate", "editorial", "0006_generation", verbosity=0)
    assert list(KnowledgeSnapshot.objects.values()) == before
    assert not Generation.objects.exists()


def test_generation_snapshot_and_plan_allocation_rollback_together(prepared, monkeypatch):
    trip, _, _ = prepared
    count = KnowledgeSnapshot.objects.count()
    key = str(uuid4())
    original = generation._started

    def die(flow):
        assert Generation.objects.filter(pk=flow.pk).exists()
        assert Job.objects.filter(pk=flow.links["plan"]).exists()
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(generation, "_started", die)
        with pytest.raises(WorkerDied):
            start(trip, key=key)
    assert KnowledgeSnapshot.objects.count() == count
    assert not Generation.objects.exists()
    assert not Job.objects.filter(operation="l5_plan").exists()
    assert not interview.state(trip)["stopped"]
    assert generation._started is original
    assert start(trip, key=key).status == 202
    assert Generation.objects.count() == 1


def test_generation_recovers_committed_link_without_terminal_predecessor(prepared, monkeypatch):
    trip, _, planned = prepared
    first = output_for(planned)
    findings = response(
        issue("unsupported_fact", unit=first["unit_ref"], spec=first["blocks"][0]["spec_local_id"])
    )
    corrected = deepcopy(first)
    corrected["blocks"][0]["text"] = "A grounded replacement."
    script = Scripted(reply(planned), reply(first), reply(findings), reply(corrected))
    scripted_handler(monkeypatch, script)
    start(trip)
    for stage in ("plan", "writing"):
        flow = Generation.objects.get()
        assert runner.execute(flow.links[stage]) == "succeeded"
        generation.advance(flow.pk)
    flow.refresh_from_db()
    predecessor = flow.links["review"]
    advance = reviews.advance

    def die(*args, **kwargs):
        result = advance(*args, **kwargs)
        assert runner.execute(result["rewrite_job_id"]) == "succeeded"
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(reviews, "advance", die)
        with pytest.raises(WorkerDied):
            runner.execute(predecessor)
    assert Job.objects.get(pk=predecessor).status == "running"
    assert Manuscript.objects.count() == 2
    generation.advance(flow.pk)
    flow.refresh_from_db()
    assert flow.stage == "rewrite"
    generation.advance(flow.pk)
    flow.refresh_from_db()
    assert flow.stage == "re_review"
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 4


def _run_through_writing(prepared, monkeypatch, reviewed_output=None):
    trip, _, planned = prepared
    first = output_for(planned)
    script = Scripted(reply(planned), reply(first), reply(reviewed_output or response()))
    scripted_handler(monkeypatch, script)
    start(trip)
    flow = Generation.objects.get(trip=trip)
    for stage in ("plan", "writing"):
        flow.refresh_from_db()
        assert flow.stage == stage
        assert runner.execute(flow.links[stage]) == "succeeded"
        if stage == "plan":
            generation.advance(flow.pk)
    return trip, flow, script


@pytest.mark.parametrize("failure", ["capacity", "lifecycle"])
def test_generation_retries_exact_successor_boundary(prepared, monkeypatch, failure):
    trip, flow, script = _run_through_writing(prepared, monkeypatch)
    written = manuscripts.current(trip)
    component = written.blocks.get().component
    before = dict(flow.links)
    paid = ModelCall.objects.filter(operation__startswith="l5").count()
    marker = trip_corpus.generation(trip)
    original = runtime.text_budget
    with monkeypatch.context() as limited:
        if failure == "capacity":
            limited.setattr(
                runtime,
                "text_budget",
                lambda op: (
                    replace(original(op), context_tokens=1) if op == "l5_review" else original(op)
                ),
            )
        else:
            Component.objects.filter(pk=component.pk).update(active=False)
        generation.advance(flow.pk)
        flow.refresh_from_db()
        assert flow.stage == "writing" and flow.links == before
        assert publication(trip)["state"] == "boundary_retry"
        assert publication(trip)["blocker"] == ("no_fit" if failure == "capacity" else "conflict")
        reconcile.reconcile()
        assert Job.objects.filter(operation="l5_review").count() == 0
    if failure == "lifecycle":
        Component.objects.filter(pk=component.pk).update(active=True)
    assert trip_corpus.generation(trip) == marker
    key = str(uuid4())
    resumed = start(trip, key=key)
    assert resumed.body["stage"] == "review"
    flow.refresh_from_db()
    assert flow.pk == Generation.objects.get().pk
    assert {stage: flow.links[stage] for stage in before} == before
    replay = start(trip, key=key)
    assert replay.replayed and replay.body == resumed.body
    assert Job.objects.filter(operation="l5_review").count() == 1
    assert ModelCall.objects.filter(operation__startswith="l5").count() == paid
    assert runner.execute(flow.links["review"]) == "succeeded"
    generation.advance(flow.pk)
    assert publication(trip)["state"] == "ready"
    assert Manuscript.objects.count() == 1 and len(script.requests) == 3


def test_generation_retries_review_capacity_without_rebuying_accepted_review(prepared, monkeypatch):
    trip, _, planned = prepared
    first = output_for(planned)
    findings = response(
        issue("unsupported_fact", unit=first["unit_ref"], spec=first["blocks"][0]["spec_local_id"])
    )
    trip, flow, script = _run_through_writing(prepared, monkeypatch, findings)
    generation.advance(flow.pk)
    flow.refresh_from_db()
    parent = manuscripts.current(trip)
    original = runtime.text_budget
    size = runtime.check_text_request(
        l5_review.build_prompt(parent), response_format=l5_review.REQUEST_FORMAT
    )
    with monkeypatch.context() as limited:
        limited.setattr(
            runtime,
            "text_budget",
            lambda op: (
                replace(original(op), context_tokens=size + 1024)
                if op == "l5_review"
                else original(op)
            ),
        )
        assert runner.execute(flow.links["review"]) == "succeeded"
        generation.advance(flow.pk)
        assert publication(trip)["state"] == "boundary_retry"
    accepted = parent.reviews.get()
    assert accepted.acceptance["blocked"]
    assert not RewriteAllowance.objects.exists()
    corrected = deepcopy(first)
    corrected["blocks"][0]["text"] = "A grounded replacement."
    tail = Scripted(reply(corrected), reply(response()))
    scripted_handler(monkeypatch, tail)
    receipt = start(trip)
    assert receipt.body["stage"] == "rewrite"
    flow.refresh_from_db()
    assert RewriteAllowance.objects.get().review_id == accepted.pk
    assert start(trip).body["job_id"] == flow.links["rewrite"]
    assert len(script.requests) == 3
    for stage in ("rewrite", "re_review"):
        flow.refresh_from_db()
        assert runner.execute(flow.links[stage]) == "succeeded"
        generation.advance(flow.pk)
    assert publication(trip)["state"] == "ready"
    assert len(tail.requests) == 2
    assert RewriteAllowance.objects.count() == 1
    assert parent.reviews.count() == 1


def test_generation_reconciliation_survives_concurrent_deletion(prepared, monkeypatch):
    trip, _, _ = prepared
    start(trip)
    disappearing = Generation.objects.get(trip=trip)
    other = trips.create_trip(trip.owner, language="en", consent=True)
    Book(other).begin()
    start(other)
    surviving = Generation.objects.get(trip=other)
    original = trips.revision_in_force
    deleted = []

    def lock(candidate, **kwargs):
        if candidate.pk == trip.pk and not deleted:

            def delete():
                type(trip).objects.filter(pk=trip.pk).update(
                    active=False, deleted_at=timezone.now()
                )

            worker = in_background(delete)
            worker.join(10)
            assert not worker.is_alive() and worker.outcome is None
            deleted.append(True)
        return original(candidate, **kwargs)

    monkeypatch.setattr(trips, "revision_in_force", lock)
    generation.reconcile()
    assert deleted == [True]
    assert Generation.objects.get(pk=disappearing.pk).stage == "plan"
    surviving.refresh_from_db()
    assert surviving.updated_at > surviving.created_at
    assert surviving.stage == "plan"


def test_generation_preview_filters_lifecycle_and_retains_review_warnings(prepared, monkeypatch):
    trip, _, planned = prepared
    first = output_for(planned)
    findings = response(
        issue("voice", unit=first["unit_ref"], spec=first["blocks"][0]["spec_local_id"])
    )
    trip, flow, _ = _run_through_writing(prepared, monkeypatch, findings)
    generation.advance(flow.pk)
    flow.refresh_from_db()
    assert runner.execute(flow.links["review"]) == "succeeded"
    generation.advance(flow.pk)
    before = publication(trip)
    assert before["state"] == "ready" and before["warnings"]
    draft = manuscripts.current(trip)
    block = draft.blocks.get()
    Component.objects.filter(pk=block.component_id).update(review_status="rejected")
    after = publication(trip)
    assert after["state"] == "stale"
    assert not after["manuscript_ready"] and not after["acknowledged"]
    assert not after["preview"]["lifecycle_eligible"]
    assert not after["preview"]["review_clear"]
    assert all(not unit["blocks"] for unit in after["preview"]["units"])
    assert after["warnings"] == before["warnings"]
    client = api(trip.owner)
    ordinary = client.get(f"/trips/{trip.pk}/generate/")
    assert ordinary.status_code == 200 and b"A remembered wait." not in ordinary.content
    history = client.get(f"/trips/{trip.pk}/manuscript/{draft.pk}/")
    assert history.status_code == 200 and b"Historical" in history.content
    assert b"A remembered wait." in history.content


@pytest.mark.parametrize("slash", ["", "/"])
def test_acknowledgement_independent_owner_and_csrf(prepared, monkeypatch, slash):
    trip, flow, _ = _run_through_writing(prepared, monkeypatch)
    generation.advance(flow.pk)
    flow.refresh_from_db()
    assert runner.execute(flow.links["review"]) == "succeeded"
    generation.advance(flow.pk)
    ready = publication(trip)
    assert ready["state"] == "ready"
    data = {
        "expected_revision": trip.current_revision,
        "manuscript_id": ready["preview"]["manuscript_id"],
        "review_id": ready["preview"]["review_id"],
        "acknowledge": True,
    }
    owner = api(trip.owner)
    other = api(get_user_model().objects.create_user("other"))
    uri = "publication/acknowledge" + slash
    assert send(other, trip, uri, data).status_code == 404
    assert send(owner, trip, uri, data, csrf=False).status_code == 403
    assert not publication(trip)["acknowledged"]
    assert send(owner, trip, uri, data).status_code == 200
    assert publication(trip)["acknowledged"]


@pytest.mark.parametrize("already_waiting", [False, True])
def test_writing_boundary_supersession_is_terminal_until_material_changes(
    prepared, monkeypatch, already_waiting
):
    trip, flow, _ = _run_through_writing(prepared, monkeypatch)
    original = manuscripts.current(trip)
    marker = trip_corpus.generation(trip)
    links = dict(flow.links)
    if already_waiting:
        budget = runtime.text_budget
        with monkeypatch.context() as limited:
            limited.setattr(
                runtime,
                "text_budget",
                lambda op: (
                    replace(budget(op), context_tokens=1) if op == "l5_review" else budget(op)
                ),
            )
            generation.advance(flow.pk)
        assert publication(trip)["state"] == "boundary_retry"

    alternate, made = manuscripts.enqueue(
        trip, plan_id=original.plan_id, band_ranges={"short": (1, 2)}
    )
    assert made
    script = Scripted(reply(output_for(prepared[2])))
    scripted_handler(monkeypatch, script)
    assert runner.execute(alternate.pk) == "succeeded"
    replacement = manuscripts.current(trip)
    assert replacement.pk != original.pk
    assert replacement.plan.snapshot_id == flow.snapshot_id
    assert trip_corpus.generation(trip) == marker

    # Read-only status must not advertise a retry even before reconciliation.
    before = list(Generation.objects.values())
    assert publication(trip)["state"] == "stale"
    assert list(Generation.objects.values()) == before
    client = api(trip.owner)
    page = client.get(f"/trips/{trip.pk}/generate/")
    assert page.status_code == 200
    assert b'name="action" value="generate"' not in page.content
    assert b'value="retry_boundary"' not in page.content
    count = Job.objects.count()
    with pytest.raises(ApiError, match="execution identity"):
        start(trip)
    with pytest.raises(ApiError, match="execution identity"):
        generation.job_command(
            trip.owner,
            trip.pk,
            {
                "expected_revision": trip.current_revision,
                "action": "retry_boundary",
                "job_id": links["writing"],
            },
            idempotency_key=str(uuid4()),
        )
    assert Job.objects.count() == count

    generation.reconcile()
    flow.refresh_from_db()
    assert flow.stage == "stale" and flow.blocker == "superseded"
    assert flow.links == links
    count = Job.objects.count()
    for _ in range(2):
        with pytest.raises(ApiError, match="execution identity") as caught:
            start(trip)
        assert caught.value.status == 409
    assert Job.objects.count() == count
    assert not Job.objects.filter(operation="l5_review").exists()
    assert RewriteAllowance.objects.count() == 0
    assert len(script.requests) == 1

    with transaction.atomic():
        type(trip).objects.select_for_update().get(pk=trip.pk)
        trip_corpus.changed(trip)
    trip.refresh_from_db()
    receipt = start(trip)
    assert receipt.body["generation_id"] != str(flow.pk)
    fresh = Generation.objects.get(pk=receipt.body["generation_id"])
    assert fresh.corpus_generation != marker and fresh.stage == "plan"
    flow.refresh_from_db()
    assert flow.stage == "stale" and flow.links == links
    assert Generation.objects.count() == 2
    assert Job.objects.count() == count + 1
    assert len(script.requests) == 1
