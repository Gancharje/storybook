"""PE-13/14/15: source-scoped global L5 plan (offline synthetic fixtures)."""

import json
from copy import deepcopy

import pytest

from tests.test_editorial_corrections import edit, ready
from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.editorial import literary, literary_context, snapshot
from travelbook.editorial.models import LiteraryPlan
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import session
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge import thematic

pytestmark = pytest.mark.django_db


def plan_for(data):
    """Authored fixture: explicit selection and reasons, not runtime semantics."""
    hero = next(row for row in data["available_component_requests"] if row["role"] == "hero")
    asset = hero["subject_ref"]
    memory = data["memories"][0]
    ref = memory["memory_ref"]
    original = memory["original_answer_refs"][0]
    units = [
        {
            "local_id": "story",
            "kind": "episode",
            "scope_ref": ref,
            "source_refs": [ref, original],
            "visual_request_refs": [],
            "protected_refs": [ref],
            "representation_preference": "literary",
            "intent": "A remembered encounter, without claiming a documentary photo.",
            "texts": [
                {
                    "local_id": "story_text",
                    "type": "T07",
                    "role": "story",
                    "subject_ref": ref,
                    "scope_ref": ref,
                    "source_refs": [original],
                    "word_band": "short",
                    "purpose": "Tell the supplied story.",
                }
            ],
        },
        {
            "local_id": "chosen_frame",
            "kind": "topic",
            "scope_ref": hero["scope_ref"],
            "source_refs": [asset],
            "visual_request_refs": [hero["request_ref"]],
            "protected_refs": [asset],
            "representation_preference": "documentary",
            "intent": "Keep the exact chosen frame.",
            "texts": [],
        },
    ]
    used = {ref, asset, hero["request_ref"]}
    return {
        "title": "Small encounters",
        "motif": None,
        "voice": "neutral",
        "concept": "An observation notebook, without invented chronology.",
        "units": units,
        "exclusions": [
            {"ref": value, "reason": "Not selected for this synthetic notebook."}
            for value in sorted(literary._candidates(data) - used)
        ],
    }


def rich(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    answer(trip, current(trip), option_ids=["mixed"])
    answer(trip, current(trip), option_ids=["spicy"])
    answer(trip, current(trip), asset_id=corpus.asset_refs[1])
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    topic = topics.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    run_fixture(trip, job, response_for(job, topic, corpus.asset_refs[0]), monkeypatch)
    base = snapshot.capture(trip.owner, trip.pk, revision=1)
    memory = base.data["memories"][0]["memory_ref"]
    preview = edit(trip, protect=[memory])
    edit(trip, protect=[memory], preview_hash=preview["preview_hash"], key="protect-memory")
    return snapshot.require_ready(trip.owner, trip.pk, revision=2)


def run_plan(trip, source, output, monkeypatch):
    receipt = literary.enqueue(trip.owner, trip.pk, revision=source.revision.number)
    assert literary.enqueue(trip.owner, trip.pk, revision=source.revision.number) == receipt
    job = Job.objects.get(pk=receipt["job_id"])
    fixture = FixtureCompleter(trip.pk, {("l5_plan", "global"): output})

    def adapter(prompt, **kwargs):
        context = json.loads(prompt.user)
        if context.get("context_encoding") == "compact-v1":
            context = literary_context.expand(context)
        assert context["photo_descriptions"] == source.data["photo_descriptions"]
        assert context["raw_answers"] == source.data["raw_answers"]
        assert context["source_corpus_refs"] == source.data["source_corpus_refs"]
        return fixture(prompt, **kwargs)

    def handler(row):
        return literary.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l5_plan", handler)
    jobs.run(job.pk)
    job.refresh_from_db()
    return job


def test_pe13_protected_story_without_photo_and_hero_order(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    output = plan_for(source.data)
    assert not literary.problems(source.data, output)
    job = run_plan(trip, source, output, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    plan = literary.current(trip.owner, trip.pk, revision=2)
    assert plan.source_id == source.pk
    assert plan.data == output
    assert [row["local_id"] for row in plan.data["units"]] == ["story", "chosen_frame"]
    assert plan.data["motif"] is None
    assert plan.data["units"][0]["visual_request_refs"] == []
    assert set(plan.unit_refs) == {"unit:story", "unit:chosen_frame"}
    assert len(set(plan.unit_refs.values())) == 2
    calls = ModelCall.objects.count()
    jobs.run(job.pk)
    assert ModelCall.objects.count() == calls and LiteraryPlan.objects.count() == 1


@pytest.mark.parametrize(
    "damage", ["hero", "story", "template", "coordinates", "invented", "band", "omission"]
)
def test_refuse_invalid_plan(trip, monkeypatch, damage):
    source = rich(trip, monkeypatch)
    output = plan_for(source.data)
    if damage == "hero":
        output["units"][1]["visual_request_refs"] = []
    elif damage == "story":
        output["units"][0]["texts"] = []
    elif damage == "template":
        output["units"][0]["template_id"] = "S01"
    elif damage == "coordinates":
        output["units"][0]["coordinates"] = [0, 0]
    elif damage == "invented":
        output["units"][0]["source_refs"].append("claim:invented")
    elif damage == "band":
        output["units"][0]["texts"][0]["word_band"] = "micro"
        output["units"][0]["texts"][0]["type"] = "T01"
    else:
        output["exclusions"].pop()
    assert literary.problems(source.data, output)


def test_pe14_sparse_null_motif_and_explicit_excluded_candidate(trip, monkeypatch):
    source = ready(trip, monkeypatch)
    asset = source.data["photo_descriptions"][0]["asset_id"]
    topic = source.data["topics"][0]["topic_ref"]
    output = {
        "title": "Notes",
        "motif": None,
        "voice": "neutral",
        "concept": "A restrained thematic notebook.",
        "units": [
            {
                "local_id": "observation",
                "kind": "topic",
                "scope_ref": topic,
                "source_refs": [asset],
                "visual_request_refs": [],
                "protected_refs": [],
                "representation_preference": "auto",
                "intent": "Keep one visible detail.",
                "texts": [],
            }
        ],
        "exclusions": [
            {"ref": ref, "reason": "Not selected."}
            for ref in sorted(literary._candidates(source.data) - {asset})
        ],
    }
    assert not literary.problems(source.data, output)
    invalid = deepcopy(output)
    invalid["units"][0]["visual_request_refs"] = ["request:invented"]
    assert literary.problems(source.data, invalid)


def test_changed_source_refuses_old_plan_after_model_call(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    output = plan_for(source.data)
    receipt = literary.enqueue(trip.owner, trip.pk, revision=2)
    job = jobs.claim(receipt["job_id"])
    fixture = FixtureCompleter(trip.pk, {("l5_plan", "global"): output})
    result = literary.prepare(job, completer=fixture)
    # New protected original changes revision while old result is in flight.
    memory = source.data["memories"][0]["original_answer_refs"][0]
    preview = edit(trip, revision=2, protect=[memory])
    edit(trip, revision=2, protect=[memory], preview_hash=preview["preview_hash"], key="new")
    assert not jobs.complete(job.pk, job.lease_token, result)
    assert not LiteraryPlan.objects.exists()
    with pytest.raises(ApiError):
        literary.current(trip.owner, trip.pk, revision=2)


def test_compact_job_binds_exact_encoding_and_preserves_every_original(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    full = literary.request_for(source.data)
    compact = literary.request_for(source.data, mode="compact-v1")
    assert literary_context.expand(json.loads(compact.user)) == json.loads(full.user)
    limit = thematic.context_size(compact)
    assert limit < thematic.context_size(full)
    monkeypatch.setattr(literary, "text_context_limit", lambda *_args: limit)
    job = run_plan(trip, source, plan_for(source.data), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.payload["context_encoding"] == "compact-v1"
    assert literary.current(trip.owner, trip.pk, revision=2).source_id == source.pk


def test_context_overflow_refused_before_any_model_call_or_job(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    calls = ModelCall.objects.count()
    count = Job.objects.count()
    monkeypatch.setattr(literary, "text_context_limit", lambda *_args: 100)
    with pytest.raises(ApiError) as refused:
        literary.enqueue(trip.owner, trip.pk, revision=source.revision.number)
    assert refused.value.status == 409
    assert refused.value.details["code"] == "literary_context_too_large"
    assert ModelCall.objects.count() == calls and Job.objects.count() == count


def test_complete_200_photo_compact_manifest(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    data = deepcopy(source.data)
    photos = []
    for index in range(200):
        photo = {
            "asset_id": f"asset:p{index:03d}",
            "description": ("A synthetic description, not an actual observation. " * 7).strip(),
            "observations": [
                {
                    "observation_ref": f"observation:p{index:03d}",
                    "text": "The original observation, including uncertain OCR.",
                    "certainty": "uncertain",
                }
            ],
            "objects": [
                {
                    "object_ref": f"object:p{index:03d}",
                    "label": "Synthetic object",
                    "bbox_xyxy": None,
                    "attributes": {"note": "Unknown location"},
                    "certainty": "uncertain",
                }
            ],
        }
        photos.append(photo)
    # This is an encoding stress fixture, not a fabricated accepted snapshot.
    data["photo_descriptions"] = photos
    data["source_corpus_refs"] = [row["asset_id"] for row in photos]
    snapshot.reindex(data)
    full = literary.request_for(data)
    compact = literary.request_for(data, mode="compact-v1")
    restored = literary_context.expand(json.loads(compact.user))
    assert restored == json.loads(full.user)
    assert restored["photo_descriptions"] == photos
    assert set(data["source_corpus_refs"]) <= set(restored["source_manifest"])
    assert len(restored["source_corpus_refs"]) == 200
    assert thematic.context_size(compact) < thematic.context_size(full)
    mode, selected = literary.bounded_request(data, max_bytes=thematic.context_size(compact))
    assert mode == "compact-v1" and selected == compact
    with pytest.raises(thematic.ContextLimit):
        literary.bounded_request(data, max_bytes=thematic.context_size(compact) - 1)


def test_compact_retains_unknown_future_photo_fields(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    data = deepcopy(source.data)
    data["photo_descriptions"][0]["future_field"] = {"unknown": "Keep this too."}
    packed = json.loads(literary.request_for(data, mode="compact-v1").user)
    restored = literary_context.expand(packed)
    assert restored == json.loads(literary.request_for(data).user)
