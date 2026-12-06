"""PR-13 initial structural PE-10/12 fixtures; no model inference."""

import pytest

from tests.handoff import example, substitute
from tests.test_interview_session import prepared
from travelbook.catalog.models import ComponentRequest
from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import extraction, session
from travelbook.interview.models import Answer
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge.models import Claim, Evidence, Memory


def context():
    return extraction.ExtractionContext(
        originals={"answer:a05": "Продавец предложил самому приготовить блинчик."},
        allowed_refs=frozenset({"answer:a05", "object:vendor", "topic:food", "asset:p02"}),
    )


def test_pe10_no_event_photo_and_exact_original():
    response = example("l4")
    assert not extraction.problems(context(), response)
    response["memories"][0]["event_asset_ids"] = ["asset:p02"]
    response["memories"][0]["context_asset_ids"] = []
    assert any(p.code == "photo" for p in extraction.problems(context(), response))


def test_invented_excerpt_rejected():
    response = example("l4")
    response["claims"][0]["exact_excerpt"] = "Я приготовил блинчик."
    assert any(p.code == "excerpt" for p in extraction.problems(context(), response))


def test_unknown_reference_rejected_even_with_valid_syntax():
    response = example("l4")
    response["claims"][0]["subject_ref"] = "object:unknown"
    assert any(p.code == "ref" for p in extraction.problems(context(), response))


def _original(trip, key, text, scope):
    result = session.story(
        trip.owner, trip.pk, revision=1, key=key, text=text, scope_ref=scope
    )
    return "answer:" + result["answer_id"]


def _fixture_call(trip, response, context, selector):
    request = build_prompt("l4", {"originals": context.originals}, selector=selector)
    job = jobs.enqueue(
        trip,
        revision=1,
        operation="l4",
        input_hash=input_digest(request),
        prompt_version=request.prompt_version,
        config_version="synthetic",
        payload={"selector": selector},
    )
    claimed = jobs.claim(job.pk)
    adapter = FixtureCompleter(trip.pk, {("l4", selector): response})
    answer = adapter(
        request,
        trip=trip,
        job=claimed,
        schema="l4",
        validate=lambda output: extraction.problems(context, output),
    )
    return claimed, answer


@pytest.mark.django_db
def test_canonical_memory_keeps_two_originals_without_reopening(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    topic = snapshot.local_refs["topic:food"]
    photo = corpus.asset_refs[0]
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    original = "Продавец предложил самому приготовить блинчик."
    first = _original(trip, "first", original, topic)
    response = substitute(
        example("l4"),
        {
            "answer:a05": first,
            "object:vendor": "memory:m01",
            "topic:food": topic,
            "asset:p02": photo,
        },
    )
    context = extraction.ExtractionContext(
        {first: original}, frozenset({first, topic, photo})
    )
    job, answer = _fixture_call(trip, response, context, "first")
    assert jobs.complete(
        job.pk,
        job.lease_token,
        PreparedResult(lambda: extraction.accept(job, context, answer)),
    )
    memory = Memory.objects.get()
    assert memory.original_answer_refs == [first]
    assert memory.event_asset_ids == [] and memory.context_asset_ids == [photo]
    assert memory.claims.get().predicate == "offered_to_cook"
    assert ComponentRequest.objects.filter(type="V08").count() == 1
    assert Claim.objects.get().excerpt == original
    prior_ref = "memory:" + str(memory.pk)
    prior_claim = "claim:" + str(memory.claims.get().pk)
    second_text = "Я отказался от предложения."
    second = _original(trip, "second", second_text, topic)
    update = substitute(
        example("l4"),
        {
            "answer:a05": second,
            "object:vendor": "memory:m01",
            "topic:food": topic,
            "asset:p02": photo,
        },
    )
    update["claims"][0].update(predicate="declined_offer", exact_excerpt=second_text)
    update["memories"][0].update(
        existing_ref=prior_ref,
        summary=original + " " + second_text,
        claim_refs=["claim:k01", prior_claim],
    )
    update["requests"] = []
    context = extraction.ExtractionContext(
        {first: original, second: second_text},
        frozenset({first, second, topic, photo, prior_ref, prior_claim}),
    )
    job, answer = _fixture_call(trip, update, context, "second")
    assert jobs.complete(
        job.pk,
        job.lease_token,
        PreparedResult(lambda: extraction.accept(job, context, answer)),
    )
    assert not jobs.complete(
        job.pk,
        job.lease_token,
        PreparedResult(lambda: extraction.accept(job, context, answer)),
    )
    assert Memory.objects.count() == 1
    memory.refresh_from_db()
    assert memory.original_answer_refs == [first, second]
    assert memory.claims.count() == 2
    assert list(
        Evidence.objects.filter(target_ref=prior_ref).order_by("created_at")
        .values_list("original_text", flat=True)
    ) == [original, second_text]
    trip.refresh_from_db()
    assert trip.phase == "interview_closed"
    assert Answer.objects.filter(story_session__isnull=False).count() == 2
    assert session.current(trip.owner, trip.pk, revision=1)["interaction"] is None


@pytest.mark.django_db
def test_bad_excerpt_preserves_original_without_memory(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    topic = snapshot.local_refs["topic:food"]
    original = "Продавец предложил самому приготовить блинчик."
    source = _original(trip, "original", original, topic)
    photo = corpus.asset_refs[0]
    response = substitute(
        example("l4"),
        {
            "answer:a05": source,
            "object:vendor": "memory:m01",
            "topic:food": topic,
            "asset:p02": photo,
        },
    )
    response["claims"][0]["exact_excerpt"] = "Я приготовил блинчик."
    context = extraction.ExtractionContext(
        {source: original}, frozenset({source, topic, photo})
    )
    with pytest.raises(JobFailure, match="invalid_contract"):
        _fixture_call(trip, response, context, "bad")
    assert not Memory.objects.exists()
    assert not Claim.objects.exists()
    assert Answer.objects.get(story_session__isnull=False).text == original
