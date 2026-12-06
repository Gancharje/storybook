"""Durable L2 flow with real DB writes, explicit fixtures and zero network."""

import json

import pytest

from tests.handoff import example, substitute
from tests.test_thematic import output, topic
from tests.test_visual_analysis import photo_ref, setup_photos
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure
from travelbook.jobs.models import Job, State
from travelbook.knowledge import grouping, thematic, visual
from travelbook.knowledge.models import GroupingPart, GroupingRun, TopicSnapshot

pytestmark = pytest.mark.django_db


def l1_finished(trip, monkeypatch, *, verbose=False):
    photos = setup_photos(trip, 4)
    fixtures = {}
    for photo in photos:
        ref = photo_ref(photo)
        response = substitute(example("l1"), {"asset:p01": ref})
        if verbose:
            response["observations"] = [
                {
                    "local_id": f"obs{i}",
                    "text": "Visible fixture detail " * 34,
                    "certainty": "visible",
                }
                for i in range(12)
            ]
        fixtures["l1", ref] = response
    adapter = FixtureCompleter(trip.pk, fixtures)

    def handler(job):
        return visual.prepare(job, completer=adapter)

    monkeypatch.setattr(jobs, "_dispatch", lambda _id: None)
    monkeypatch.setitem(jobs._HANDLERS, "l1", handler)
    run = visual.start(trip.owner, trip.pk, revision=1, key="start")
    for job_id in run["job_ids"]:
        jobs.run(job_id)
    barrier = Job.objects.get(operation="barrier_l1")
    jobs.run(barrier.pk)
    jobs.run(barrier.pk)
    trip.refresh_from_db()
    assert trip.phase == "grouping"
    plan = Job.objects.get(operation="l2")
    assert plan.payload == {"mode": "plan"}
    return plan, thematic.assemble(trip, revision=1)


def run_with_fixtures(job_id, trip, fixtures, monkeypatch):
    adapter = FixtureCompleter(trip.pk, fixtures)

    def handler(job):
        return grouping.prepare(job, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l2", handler)
    jobs.run(job_id)


def test_global_path_and_duplicate_delivery(trip, monkeypatch):
    plan, corpus = l1_finished(trip, monkeypatch)
    jobs.run(plan.pk)
    jobs.run(plan.pk)
    run = GroupingRun.objects.get()
    assert len(run.manifest) == 1
    assert run.final_job_id is not None
    assert TopicSnapshot.objects.count() == 0
    response = output(topic("all", corpus.asset_refs))
    run_with_fixtures(run.final_job_id, trip, {("l2", "global"): response}, monkeypatch)
    jobs.run(run.final_job_id)
    trip.refresh_from_db()
    assert trip.phase == "planning_interview"
    snapshot = TopicSnapshot.objects.get()
    assert snapshot.corpus_hash == corpus.digest
    assert thematic.public_topics(trip)["coverage"]["ready"]
    assert ModelCall.objects.filter(operation="l2").count() == 1
    assert not GroupingPart.objects.exists()
    assert Job.objects.filter(operation="l3").count() == 1


def test_default_offline_worker_pauses_without_synthetic_output(trip, monkeypatch):
    plan, _ = l1_finished(trip, monkeypatch)
    jobs.run(plan.pk)
    run = GroupingRun.objects.get()
    jobs.run(run.final_job_id)
    row = Job.objects.get(pk=run.final_job_id)
    assert row.status == State.PAUSED and row.retryable
    assert not ModelCall.objects.filter(operation="l2").exists()
    assert not TopicSnapshot.objects.exists()


def chunked(trip, monkeypatch):
    plan, corpus = l1_finished(trip, monkeypatch, verbose=True)
    full = thematic.context_size(thematic.request_for(corpus))
    limit = full * 2 // 3
    monkeypatch.setattr(grouping, "grouping_context_limit", lambda _config: limit)
    jobs.run(plan.pk)
    run = GroupingRun.objects.get()
    assert len(run.manifest) > 1
    parts = thematic.partition(corpus, max_bytes=limit)
    fixtures = {
        ("l2", f"chunk-{index}"): output(topic("local", part.asset_refs))
        for index, part in enumerate(parts)
    }
    fixtures["l2", "reconcile"] = output(
        topic("all", corpus.asset_refs[:-1]), topic("rare", corpus.asset_refs[-1:])
    )
    thematic.reconciliation_request(
        corpus,
        parts,
        [fixtures["l2", f"chunk-{index}"] for index in range(len(parts))],
        max_bytes=limit,
    )
    return run, corpus, fixtures


def test_chunk_failure_blocks_reconcile_and_retry_preserves_other_results(
    trip, client, monkeypatch
):
    run, corpus, fixtures = chunked(trip, monkeypatch)
    adapter = FixtureCompleter(trip.pk, fixtures)
    calls = []

    def handler(job):
        if job.payload.get("index") == 0 and job.attempts == 1:
            raise JobFailure("not_dispatched", safe_to_retry=True)

        def complete(request, **kwargs):
            calls.append(request.selector)
            if request.selector == "reconcile":
                body = json.loads(request.user)
                assert [p["asset_id"] for p in body["photos"]] == list(corpus.asset_refs)
            return adapter(request, **kwargs)

        return grouping.prepare(job, completer=complete)

    monkeypatch.setitem(jobs._HANDLERS, "l2", handler)
    for entry in run.manifest:
        jobs.run(entry["job_id"])
    run.refresh_from_db()
    assert run.final_job_id is None
    assert GroupingPart.objects.count() == len(run.manifest) - 1
    assert not TopicSnapshot.objects.exists()
    client.force_login(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/retry"
    response = client.post(
        url,
        {"expected_revision": 1, "job_id": run.manifest[0]["job_id"]},
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY="retry-l2",
    )
    assert response.status_code == 202
    jobs.run(run.manifest[0]["job_id"])
    jobs.run(run.manifest[0]["job_id"])
    run.refresh_from_db()
    assert run.final_job_id is not None
    assert GroupingPart.objects.count() == len(run.manifest)
    assert not TopicSnapshot.objects.exists()
    jobs.run(run.final_job_id)
    jobs.run(run.final_job_id)
    trip.refresh_from_db()
    assert trip.phase == "planning_interview"
    assert TopicSnapshot.objects.get().topics.count() == 2
    assert thematic.public_topics(trip)["coverage"]["covered"] == len(corpus.asset_refs)
    assert len(calls) == len(run.manifest) + 1
    assert len(set(calls)) == len(calls)


def test_bad_final_response_never_publishes_partial_topics(trip, monkeypatch):
    run, corpus, fixtures = chunked(trip, monkeypatch)
    fixtures["l2", "reconcile"] = output(topic("incomplete", corpus.asset_refs[:-1]))
    for entry in run.manifest:
        run_with_fixtures(entry["job_id"], trip, fixtures, monkeypatch)
    run.refresh_from_db()
    assert run.final_job_id is not None
    run_with_fixtures(run.final_job_id, trip, fixtures, monkeypatch)
    trip.refresh_from_db()
    final = Job.objects.get(pk=run.final_job_id)
    assert final.status == State.FAILED and final.error_code == "invalid_contract"
    assert trip.phase == "grouping"
    assert not TopicSnapshot.objects.exists()
    assert GroupingPart.objects.count() == len(run.manifest)


def test_changed_bound_rejected_before_provider(trip, monkeypatch):
    plan, _ = l1_finished(trip, monkeypatch)
    jobs.run(plan.pk)
    run = GroupingRun.objects.get()
    monkeypatch.setattr(grouping, "grouping_context_limit", lambda _config: run.max_bytes + 1)
    run_with_fixtures(run.final_job_id, trip, {}, monkeypatch)
    final = Job.objects.get(pk=run.final_job_id)
    assert final.status == State.FAILED
    assert final.error_code == "invalid_contract"
    assert not ModelCall.objects.filter(operation="l2").exists()
