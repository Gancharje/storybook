"""L2 structural fixtures and real PostgreSQL persistence, no provider calls."""

import json

import pytest

from tests.handoff import example, substitute
from tests.test_visual_analysis import photo_ref, setup_photos
from travelbook.catalog.models import ComponentRequest
from travelbook.core.refs import Ref, resolve
from travelbook.gateway.services import FixtureCompleter
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure
from travelbook.knowledge import thematic, visual
from travelbook.knowledge.models import Relation, TopicMembership, TopicSnapshot

pytestmark = pytest.mark.django_db


def corpus_of(count, *, detail=""):
    return thematic.Corpus(
        "en",
        tuple(
            {
                "asset_id": f"asset:p{i}",
                "description": f"Photo {i}",
                "observations": [
                    {
                        "observation_ref": f"observation:o{i}",
                        "text": detail or "Visible detail",
                        "certainty": "visible",
                    }
                ],
                "objects": [
                    {
                        "object_ref": f"object:o{i}",
                        "label": "Shape",
                        "bbox_xyxy": None,
                        "attributes": [],
                        "certainty": "uncertain",
                    }
                ],
            }
            for i in range(count)
        ),
        tuple(f"analysis-{i}" for i in range(count)),
    )


def topic(local_id, assets, objects=()):
    return {
        "local_id": local_id,
        "title": "Synthetic " + local_id,
        "summary": "Fixture theme, not a factual event.",
        "asset_ids": list(assets),
        "object_ids": list(objects),
    }


def output(*topics, relations=(), requests=()):
    return {"topics": list(topics), "relations": list(relations), "requests": list(requests)}


def test_pe04_overlaps_allowed_and_union_exact():
    corpus = corpus_of(3)
    response = output(
        topic("food", ["asset:p0", "asset:p1"], ["object:o0"]),
        topic("street", ["asset:p0", "asset:p1", "asset:p2"]),
    )
    assert not thematic.problems(corpus, response)
    response["topics"][1]["asset_ids"].remove("asset:p2")
    assert any(p.code == "coverage" for p in thematic.problems(corpus, response))


def test_pe05_singleton_and_out_of_scope_object():
    corpus = corpus_of(2)
    response = output(
        topic("only", ["asset:p0"], ["object:o0"]),
        topic("other", ["asset:p1"], ["object:o1"]),
    )
    assert not thematic.problems(corpus, response)
    response["topics"][0]["object_ids"] = ["object:o1"]
    assert any(p.code == "scope" for p in thematic.problems(corpus, response))


def test_pe06_complete_chunk_manifest_and_reconciliation():
    corpus = corpus_of(200, detail="Visible " * 120)
    full_size = thematic.context_size(thematic.request_for(corpus))
    limit = full_size // 2
    parts = thematic.partition(corpus, max_bytes=limit)
    assert len(parts) > 1
    assert tuple(ref for part in parts for ref in part.asset_refs) == corpus.asset_refs
    responses = [output(topic("same_local", part.asset_refs)) for part in parts]
    request = thematic.reconciliation_request(corpus, parts, responses, max_bytes=limit)
    data = json.loads(request.user)
    assert [row["asset_id"] for row in data["photos"]] == list(corpus.asset_refs)
    assert data["photos"][-1]["asset_id"] == "asset:p199"
    assert len(data["chunk_reconciliation"]) == len(parts)
    assert "asset:p199" in data["chunk_reconciliation"][-1]["asset_ids"]
    assert thematic.context_size(request) <= limit
    final = output(topic("large", corpus.asset_refs[:-1]), topic("rare", ["asset:p199"]))
    assert not thematic.problems(corpus, final)
    final["topics"].pop()
    assert any(p.code == "coverage" for p in thematic.problems(corpus, final))
    with pytest.raises(thematic.ContextLimit, match="missing_chunk_response"):
        thematic.reconciliation_request(corpus, parts, responses[:-1], max_bytes=limit)
    with pytest.raises(thematic.ContextLimit, match="reconciliation_exceeds_context"):
        thematic.reconciliation_request(corpus, parts, responses, max_bytes=10)


@pytest.mark.parametrize("count", [18, 200])
def test_exact_corpus_no_unseen_or_duplicate_asset(count):
    corpus = corpus_of(count)
    response = output(topic("all", corpus.asset_refs))
    assert not thematic.problems(corpus, response)
    response["topics"][0]["asset_ids"][-1] = "asset:invented"
    assert thematic.problems(corpus, response)
    with pytest.raises(thematic.ContextLimit, match="single_photo_exceeds_context"):
        thematic.partition(corpus, max_bytes=10)


def test_relation_and_v06_sources_must_belong_to_members():
    corpus = corpus_of(3)
    response = substitute(
        example("l2"), {"asset:p01": "asset:p0", "asset:p02": "asset:p1", "object:cup": "object:o0"}
    )
    response["topics"].append(topic("other", ["asset:p2"]))
    relation = {
        "left_ref": "topic:food",
        "right_ref": "topic:other",
        "kind": "contrast",
        "source_refs": ["asset:p0", "asset:p2"],
        "description": "Fixture contrast",
    }
    response["relations"].append(relation)
    assert not thematic.problems(corpus, response)
    relation["source_refs"] = ["asset:p0"]
    assert thematic.problems(corpus, response)
    relation["source_refs"] = ["asset:p0", "asset:p2"]
    response["requests"][0]["payload"]["asset_ids"] = ["asset:p2"]
    assert thematic.problems(corpus, response)


def test_real_accepted_corpus_and_topic_snapshot(trip, client, monkeypatch, django_user_model):
    photos = setup_photos(trip, 2)
    monkeypatch.setattr(jobs, "_dispatch", lambda _id: None)
    with pytest.raises(JobFailure, match="invalid_contract"):
        thematic.assemble(trip, revision=1)
    fixture = FixtureCompleter(
        trip.pk,
        {
            ("l1", photo_ref(photo)): substitute(example("l1"), {"asset:p01": photo_ref(photo)})
            for photo in photos
        },
    )
    for job in visual.enqueue_all(trip, revision=1, config_version="synthetic"):
        claimed = jobs.claim(job.pk)
        prepared = visual.prepare(claimed, completer=fixture)
        assert jobs.complete(job.pk, claimed.lease_token, prepared)
    client.force_login(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/topics"
    assert client.get(url).status_code == 409
    corpus = thematic.assemble(trip, revision=1)
    assert set(corpus.asset_refs) == {photo_ref(photo) for photo in photos}
    assert len(corpus.analysis_ids) == 2
    first, second = corpus.asset_refs
    first_object = corpus.photos[0]["objects"][0]["object_ref"]
    response = substitute(
        example("l2"),
        {"asset:p01": first, "asset:p02": second, "object:cup": first_object},
    )
    response["topics"].append(topic("singleton", [first], [first_object]))
    response["relations"].append(
        {
            "left_ref": "topic:food",
            "right_ref": "topic:singleton",
            "kind": "detail_of",
            "source_refs": [first],
            "description": "Fixture relation",
        }
    )
    request = thematic.request_for(corpus)
    job = jobs.enqueue(
        trip,
        revision=1,
        operation="l2",
        input_hash=corpus.digest,
        prompt_version=request.prompt_version,
        config_version="synthetic",
        payload={"mode": "global"},
    )
    claimed = jobs.claim(job.pk)
    fixture = FixtureCompleter(trip.pk, {("l2", "global"): response})
    answer = fixture(
        request,
        trip=trip,
        job=claimed,
        schema="l2",
        validate=lambda data: thematic.problems(corpus, data),
    )
    snapshot = thematic.accept(trip, revision=1, corpus=corpus, answer=answer, job=claimed)
    assert snapshot.corpus_hash == corpus.digest
    assert snapshot.analysis_ids == list(corpus.analysis_ids)
    assert snapshot.topics.count() == 2
    assert TopicMembership.objects.filter(member_ref=first).count() == 2
    assert TopicMembership.objects.filter(member_ref=first_object).count() == 2
    relation = Relation.objects.get()
    assert relation.left_ref == snapshot.local_refs["topic:food"]
    assert relation.right_ref == snapshot.local_refs["topic:singleton"]
    assert ComponentRequest.objects.get(type="V06").scope_ref == relation.left_ref
    assert TopicSnapshot.objects.count() == 1
    assert (
        thematic.accept(trip, revision=1, corpus=corpus, answer=answer, job=claimed).pk
        == snapshot.pk
    )
    ref = Ref.parse(relation.left_ref)
    assert resolve(trip.pk, ref, revision=1).ok
    client.force_login(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/topics"
    result = client.get(url)
    assert result.status_code == 200 and result["Cache-Control"] == "private, no-store"
    assert result.json()["coverage"] == {"total": 2, "covered": 2, "ready": True}
    assert len(result.json()["topics"]) == 2
    page = client.get(f"/trips/{trip.pk}/")
    assert page.status_code == 200 and b"Thematic groups" in page.content
    assert b"Synthetic singleton" in page.content
    assert b"1 / 1 photos shown" in page.content
    stranger = django_user_model.objects.create_user("other")
    client.force_login(stranger)
    assert client.get(url).status_code == 404
