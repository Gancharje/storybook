"""PR-15 case I: full source manifest at 20/200 IDs, offline structural stress.

L1 accepted rows are seeded intentionally; L2/L3 use the real validators,
queue and synthetic fixture adapter. This is not a live inference benchmark.
"""

from uuid import uuid4

import pytest

from tests.handoff import example, substitute
from tests.test_editorial_corrections import edit
from tests.test_grouping_flow import run_with_fixtures
from tests.test_interview_session import answer, current
from tests.test_thematic import output, topic
from tests.test_visual_analysis import photo_ref, setup_photos
from travelbook.core.errors import ApiError
from travelbook.editorial import snapshot
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import planner, session
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge import grouping, thematic, visual
from travelbook.knowledge.models import GroupingRun, PhotoAnalysis, TopicSnapshot
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("count", [20, 200])
def test_complete_editorial_corpus_with_overlapping_topics_and_hero(trip, monkeypatch, count):
    photos = setup_photos(trip, count)
    stamp = trips.seal_for_analysis(trip, revision=1)
    PhotoAnalysis.objects.bulk_create(
        [
            PhotoAnalysis(
                trip=trip,
                revision=stamp,
                asset_ref=photo_ref(photo),
                description=f"Synthetic description {index}",
                model_call_id=uuid4(),
                input_hash="a" * 64,
                local_refs={},
                request_refs=[],
            )
            for index, photo in enumerate(photos)
        ]
    )
    assert visual.coverage(trip, revision=1)["ready"]
    corpus = thematic.assemble(trip, revision=1)
    refs = corpus.asset_refs
    assert len(refs) == count
    trips.advance_after_analysis(trip, revision=1)
    monkeypatch.setattr(jobs, "_dispatch", lambda _id: None)
    plan_job = grouping.schedule(trip, revision=1, config_version="offline-fixture-v1")
    jobs.run(plan_job.pk)
    grouping_run = GroupingRun.objects.get()
    assert len(grouping_run.manifest) == 1
    response = output(
        topic("food", refs[:-1]),
        topic("overlap", refs[:2]),
        topic("singleton", refs[-1:]),
    )
    run_with_fixtures(grouping_run.final_job_id, trip, {("l2", "global"): response}, monkeypatch)
    accepted_topics = TopicSnapshot.objects.get()
    proposal = substitute(
        example("l3"),
        {
            "topic:food": accepted_topics.local_refs["topic:food"],
            "asset:p01": refs[0],
            "asset:p02": refs[1],
        },
    )
    fixture = FixtureCompleter(trip.pk, {("l3", "initial"): proposal})

    def handler(job):
        return planner.prepare(job, completer=fixture)

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    job = Job.objects.get(operation="l3")
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED, job.error_code
    answer(trip, current(trip), option_ids=["mixed"])
    answer(trip, current(trip), option_ids=["spicy"])
    hero = refs[1]
    answer(trip, current(trip), asset_id=hero)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")

    calls = ModelCall.objects.count()
    full = snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert full.data["source_corpus_refs"] == list(refs)
    assert {row["asset_id"] for row in full.data["photo_descriptions"]} == set(refs)
    assert {ref for row in full.data["topics"] for ref in row["asset_ids"]} == set(refs)
    assert len(full.data["topics"]) == 3
    assert full.data["protected_refs"] == [hero]
    assert all(full.data["source_index"][ref]["state"] == "available" for ref in refs)
    assert snapshot.digest(full.data) == full.content_hash

    # A missing accepted description must fail before generating another snapshot.
    last = PhotoAnalysis.objects.get(asset_ref=refs[-1])
    last_id = last.pk
    last.delete()
    with pytest.raises(ApiError) as incomplete:
        snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert incomplete.value.details["missing_asset_refs"] == [refs[-1]]
    last.pk = last_id
    last.save(force_insert=True)
    assert snapshot.require_ready(trip.owner, trip.pk, revision=1).pk == full.pk

    # Explicit exclusion of the independent singleton must not remove any
    # other photo or disturb the protected hero and its original answer.
    removed = refs[-1]
    preview = edit(trip, exclude=[removed])
    edit(trip, exclude=[removed], preview_hash=preview["preview_hash"], key="exclude-last")
    projected = snapshot.require_ready(trip.owner, trip.pk, revision=2)
    assert projected.data["source_corpus_refs"] == list(refs)
    assert {row["asset_id"] for row in projected.data["photo_descriptions"]} == set(refs[:-1])
    assert projected.data["source_index"][removed]["state"] == "excluded"
    assert projected.data["protected_refs"] == [hero]
    assert snapshot.read_ref(projected.data, hero)["asset_id"] == hero
    assert projected.data["raw_answers"] == full.data["raw_answers"]
    full.refresh_from_db()
    assert full.data["source_index"][removed]["state"] == "available"
    assert ModelCall.objects.count() == calls == 2
