"""PR-15: explicit exclusion and protection, without mutating the source."""

from copy import deepcopy

import pytest

from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.editorial import projection, snapshot
from travelbook.gateway.models import ModelCall
from travelbook.interview import session


def material():
    return {
        "photo_descriptions": [
            {"asset_id": "asset:a", "observations": [], "objects": [{"object_ref": "object:a"}]},
            {"asset_id": "asset:b", "observations": [], "objects": []},
        ],
        "topics": [
            {"topic_ref": "topic:a", "asset_ids": ["asset:a"], "object_ids": ["object:a"]},
            {"topic_ref": "topic:b", "asset_ids": ["asset:b"], "object_ids": []},
        ],
        "relations": [
            {
                "relation_id": "rel",
                "left_ref": "topic:a",
                "right_ref": "topic:b",
                "source_refs": ["asset:a", "asset:b"],
            }
        ],
        "raw_answers": [
            {
                "answer_ref": "answer:hero",
                "scope_ref": "topic:a",
                "asset_ref": "asset:a",
                "status": "answered",
                "text": "",
            },
            {
                "answer_ref": "answer:story",
                "scope_ref": "topic:b",
                "asset_ref": None,
                "status": "answered",
                "text": "Private memory in original words.",
            },
        ],
        "claims": [
            {
                "claim_ref": "claim:story",
                "subject_ref": "memory:story",
                "scope_ref": "topic:b",
                "source_refs": ["answer:story"],
                "excerpt": "Private memory in original words.",
            }
        ],
        "memories": [
            {
                "memory_ref": "memory:story",
                "original_answer_refs": ["answer:story"],
                "claim_refs": ["claim:story"],
                "topic_refs": ["topic:b"],
                "event_asset_ids": [],
                "context_asset_ids": [],
                "summary": "Private memory in original words.",
            }
        ],
        "funnels": [{"funnel_ref": "funnel:a", "scope_ref": "topic:a"}],
        "available_component_requests": [
            {
                "request_ref": "request:hero",
                "subject_ref": "asset:a",
                "scope_ref": "topic:a",
                "source_refs": ["answer:hero"],
                "dependencies": [],
                "payload_refs": ["asset:a"],
                "activation": {"answer_ref": "answer:hero"},
            },
            {
                "request_ref": "request:story",
                "subject_ref": "memory:story",
                "scope_ref": "memory:story",
                "source_refs": ["claim:story"],
                "dependencies": [],
                "payload_refs": ["memory:story"],
                "description": "Private memory in original words.",
            },
        ],
        "pending_originals": [],
        "protected_refs": ["asset:a"],
        "excluded_refs": [],
        "trip_context": None,
    }


def test_explicit_hero_withdrawal_keeps_other_photo_and_source_history():
    original = material()
    copy = deepcopy(original)
    result = projection.apply(original, exclude=["asset:a"])
    assert original == copy
    assert result["protected_refs"] == []
    assert {row["asset_id"] for row in result["photo_descriptions"]} == {"asset:b"}
    excluded = {"asset:a", "object:a", "topic:a", "funnel:a", "answer:hero", "request:hero"}
    assert set(result["excluded_refs"]) == excluded
    assert result["omitted_relation_ids"] == ["rel"]
    assert result["source_complete"]
    assert all(result["source_index"][ref]["path"] is None for ref in excluded)
    assert projection.apply(original, exclude=["asset:a"]) == result
    assert snapshot.digest(original) == snapshot.digest(copy)


@pytest.mark.parametrize("target", ["memory:story", "claim:story", "answer:story"])
def test_exclusion_removes_original_and_transitive_candidates(target):
    result = projection.apply(material(), exclude=[target])
    assert result["protected_refs"] == ["asset:a"]
    assert set(result["excluded_refs"]) == {
        "memory:story",
        "claim:story",
        "answer:story",
        "request:story",
    }
    assert "Private memory in original words." not in str(result)
    assert result["source_complete"]


def test_protected_collateral_refused_and_explicit_withdrawal_allowed():
    data = projection.apply(material(), protect=["memory:story"])
    with pytest.raises(ApiError) as error:
        projection.apply(data, exclude=["answer:story"])
    assert error.value.status == 409
    assert error.value.details["protected_refs"] == ["memory:story"]
    result = projection.apply(data, exclude=["memory:story"])
    assert result["protected_refs"] == ["asset:a"]


def test_unrelated_assets_retained_with_explicit_coverage_diagnostic():
    data = material()
    data["topics"][0]["asset_ids"].append("asset:b")
    data["topics"].pop()
    result = projection.apply(data, exclude=["asset:a"])
    assert [row["asset_id"] for row in result["photo_descriptions"]] == ["asset:b"]
    assert {"code": "asset_without_topic", "ref": "asset:b"} in result["diagnostics"]
    assert not result["source_complete"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"exclude": ["answer:foreign"]},
        {"exclude": ["asset:a", "asset:a"]},
        {"exclude": ["asset:a"], "protect": ["asset:a"]},
        {"protect": ["request:hero"]},
        {"exclude": "asset:a"},
    ],
)
def test_malformed_or_foreign_edit_is_refused(kwargs):
    with pytest.raises(ApiError) as error:
        projection.apply(material(), **kwargs)
    assert error.value.status == 400


@pytest.mark.django_db
def test_projection_of_real_snapshot_keeps_originals_and_protected_hero(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    answer(trip, current(trip), option_ids=["mixed"])
    answer(trip, current(trip), option_ids=["spicy"])
    selected = corpus.asset_refs[1]
    answer(trip, current(trip), asset_id=selected)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    topic = topics.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    run_fixture(trip, job, response_for(job, topic, corpus.asset_refs[0]), monkeypatch)
    row = snapshot.capture(trip.owner, trip.pk, revision=1)
    original = deepcopy(row.data)
    calls = ModelCall.objects.count()
    memory = row.data["memories"][0]["memory_ref"]
    excluded_answer = row.data["memories"][0]["original_answer_refs"][0]
    projected = projection.apply(row.data, exclude=[memory])
    assert projected["protected_refs"] == [selected]
    assert excluded_answer in projected["excluded_refs"]
    assert projected["memories"] == []
    assert "Продавец предложил самому приготовить блинчик." not in str(projected)
    row.refresh_from_db()
    assert row.data == original
    assert row.content_hash == snapshot.digest(original)
    assert ModelCall.objects.count() == calls


def test_trip_context_contains_only_explicitly_scoped_evidence():
    scope = "funnel:trip_context"
    original = [
        {"answer_ref": "answer:a", "scope_ref": scope, "status": "answered"},
        {"answer_ref": "answer:b", "scope_ref": scope, "status": "skipped"},
        {"answer_ref": "answer:c", "scope_ref": "topic:b", "status": "answered"},
    ]
    claims = [{"claim_ref": "claim:a", "scope_ref": scope}]
    assert snapshot.trip_context("", original, claims) == {
        "answer_refs": ["answer:a"],
        "claim_refs": ["claim:a"],
    }
    assert snapshot.trip_context("", [], []) is None
