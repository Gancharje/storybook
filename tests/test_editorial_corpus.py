"""PR-15 batch A: independently enumerated corpus, exact originals and coverage.

The source is the existing offline interview kit and real database records.
The proposed projection is deliberately imported at test execution, so its
absence fails each test rather than preventing collection of the suite.
"""

import json
import uuid

import pytest

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import PROVENANCE
from tests.test_interview_kit import book as book
from tests.test_interview_kit import current, new_key, say
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.catalog import registry
from travelbook.catalog.models import ComponentRequest
from travelbook.interview import services
from travelbook.interview.models import Answer
from travelbook.knowledge import analysis
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import (
    Claim,
    Memory,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    Topic,
)
from travelbook.trips import services as trips
from travelbook.trips.models import Asset

pytestmark = [pytest.mark.django_db, runs_the_handler]

INPUT_FIELDS = {
    "language",
    "trip_context",
    "photo_descriptions",
    "topics",
    "raw_answers",
    "memories",
    "claims",
    "available_component_requests",
    "protected_refs",
    "excluded_refs",
    "text_capacity_bands",
    "editorial_preferences",
}


def project(trip):
    from travelbook.editorial import snapshot

    return snapshot.project(trip)


def expected_refs(trip):
    """Enumerate from the database, not the projection's own output."""
    models = (
        ("asset", Asset),
        ("analysis", PhotoAnalysis),
        ("observation", Observation),
        ("object", ObjectCandidate),
        ("topic", Topic),
        ("answer", Answer),
        ("memory", Memory),
        ("claim", Claim),
        ("request", ComponentRequest),
    )
    return {
        f"{kind}:{ident}"
        for kind, model in models
        for ident in model.objects.filter(trip_id=trip.pk).values_list("pk", flat=True)
    }


def material(found, ref):
    entry = found["source_index"][ref]
    assert entry["status"] == "material", (ref, entry)
    value = found["document"]
    assert entry["path"], ref
    for part in entry["path"]:
        value = value[part]
    if ref.startswith("analysis:"):
        assert value == ref.split(":", 1)[1]
    else:
        assert value["ref"] == ref
    return value


def diagnostic(found, ref, code, *, blocker):
    matches = [
        item for item in found["diagnostics"]
        if item["ref"] == ref and item["code"] == code
    ]
    assert matches, (ref, code, found["diagnostics"])
    for item in matches:
        assert (item["severity"] == "blocker") is blocker
        assert item["message"] and item["remedy"]
    return matches[0]


def assert_coverage(found, expected):
    index = found["source_index"]
    assert expected <= set(index), expected - set(index)
    for ref in expected:
        if index[ref]["status"] == "material":
            material(found, ref)
        else:
            assert index[ref]["status"] == "diagnostic", (ref, index[ref])
            assert any(item["ref"] == ref for item in found["diagnostics"]), ref


def test_complete_corpus_and_source_index_keep_original_material(spicy):
    first_screen = current(spicy)
    first = say(spicy, first_screen, option_ids=["s1_taste"])
    second_screen = current(spicy)
    second = say(spicy, second_screen, option_ids=["s2_spicy"])
    photo_screen = current(spicy)
    hero = photo_screen["photos"][0]["ref"]
    chosen = say(spicy, photo_screen, asset_id=hero)
    words = "Тихий вечер.\nСвет у воды."
    memory = spicy.remember(words)
    answer_ref = memory.original_answer_refs[0]
    trip = spicy.trip

    expected = expected_refs(trip)
    assert {ref.split(":")[0] for ref in expected} >= {
        "asset", "analysis", "observation", "object", "topic", "answer",
        "memory", "claim", "request",
    }
    found = project(trip)
    doc = found["document"]
    assert INPUT_FIELDS <= set(doc)
    assert doc["language"] == trip.language
    assert doc["trip_context"] is None
    diagnostic(found, "funnel:trip_context", "optional_missing", blocker=False)
    assert doc["text_capacity_bands"]
    assert isinstance(doc["editorial_preferences"], dict)
    assert set(doc["component_capabilities"]) == set(registry.entries())
    assert_coverage(found, expected)

    # Active photo descriptions and analyses must be material, not covered
    # only by diagnostics. The same photo belongs to two different topics.
    for ref, row in analysis.accepted_in_force(trip, analysis.versions_in_force()).items():
        photo = material(found, ref)
        assert photo["description"] == row.description
        assert photo["analysis_id"] == str(row.pk)
        assert material(found, f"analysis:{row.pk}") == str(row.pk)
    for topic in Topic.objects.filter(trip=trip, retracted=False):
        projected = material(found, f"topic:{topic.pk}")
        members = {member.asset_ref for member in topic.memberships.filter(object_ref="")}
        assert set(projected["asset_refs"]) == members
    overlapping = spicy.uploads[1]
    assert sum(overlapping in row["asset_refs"] for row in doc["topics"]) == 2

    for receipt, screen, option in (
        (first, first_screen, "s1_taste"),
        (second, second_screen, "s2_spicy"),
    ):
        original = next(row["label"] for row in screen["options"] if row["id"] == option)
        raw = material(found, f"answer:{receipt['answer_id']}")
        assert raw["option_ids"] == [option]
        assert raw["option_labels"] == [original]
        assert raw["original_text"] == original
    assert material(found, answer_ref)["original_text"] == words
    assert material(found, f"answer:{chosen['answer_id']}")["hero_ref"] == hero
    assert hero in doc["protected_refs"]
    projected_memory = material(found, f"memory:{memory.pk}")
    assert projected_memory["summary"] == memory.summary
    assert projected_memory["original_answer_refs"] == [answer_ref]

    claims = Claim.objects.filter(
        trip=trip, source_refs__contains=[f"answer:{second['answer_id']}"]
    )
    assert claims.exists()
    for claim in claims:
        projected = material(found, f"claim:{claim.pk}")
        assert projected["value"] == claim.value
        assert projected["source_refs"] == claim.source_refs
        assert projected["scope_ref"] == claim.scope_ref
        assert projected["excerpt"] == claim.excerpt
    requests = ComponentRequest.objects.filter(
        trip=trip, source_refs__contains=[f"answer:{second['answer_id']}"]
    )
    assert requests.exists()
    for request in requests:
        projected = material(found, f"request:{request.pk}")
        assert projected["payload"] == request.payload
        assert projected["source_refs"] == request.source_refs
        assert projected["scope_ref"] == request.scope_ref


def test_missing_analysis_and_stale_grouping_are_explicit_blockers(book):
    # Upload a third photo without giving it any L1 analysis or regrouping.
    (missing,) = book.add_photos("blocks.png")
    assert not PhotoAnalysis.objects.filter(trip=book.trip, asset_ref=missing).exists()
    expected = expected_refs(book.trip)
    found = project(book.trip)
    assert_coverage(found, expected)
    assert found["source_index"][missing]["status"] == "diagnostic"
    diagnostic(found, missing, "missing_analysis", blocker=True)
    assert missing not in {row["ref"] for row in found["document"]["photo_descriptions"]}
    for topic in Topic.objects.filter(trip=book.trip, retracted=False):
        ref = f"topic:{topic.pk}"
        assert found["source_index"][ref]["status"] == "diagnostic"
        diagnostic(found, ref, "stale_grouping", blocker=True)
    # The other original photos have not lost their valid L1 descriptions.
    for ref in book.uploads[:2]:
        assert material(found, ref)["description"]


def test_historical_records_are_accounted_for_but_not_selectable(book):
    memory = book.remember("Words retained for audit.")
    ref = f"memory:{memory.pk}"
    Memory.objects.filter(pk=memory.pk).update(active=False)
    request = ComponentRequest.objects.filter(trip=book.trip).order_by("pk").first()
    assert request is not None
    request_ref = f"request:{request.pk}"
    ComponentRequest.objects.filter(pk=request.pk).update(status="excluded")
    found = project(book.trip)
    assert_coverage(found, expected_refs(book.trip))
    assert found["source_index"][ref]["status"] == "diagnostic"
    diagnostic(found, ref, "inactive", blocker=False)
    assert found["source_index"][request_ref]["status"] == "diagnostic"
    diagnostic(found, request_ref, "excluded", blocker=False)
    assert ref not in {row["ref"] for row in found["document"]["memories"]}
    assert request_ref not in {
        row["ref"] for row in found["document"]["available_component_requests"]
    }
    assert request_ref in found["document"]["excluded_refs"]
    assert material(found, memory.original_answer_refs[0])["original_text"] == (
        "Words retained for audit."
    )
    assert Memory.objects.filter(pk=memory.pk, active=False).exists()
    assert ComponentRequest.objects.filter(pk=request.pk, status="excluded").exists()


@pytest.mark.parametrize("foreign", (False, True), ids=("dangling", "other-trip"))
def test_unresolved_memory_dependency_is_diagnosed_without_foreign_material(book, foreign):
    memory = book.remember("Local original.")
    other = trips.create_trip(book.trip.owner, language="ru", consent=True)
    words = "A different project's original."
    answer = services.story(other, text=words, idempotency_key=new_key())
    foreign_ref = f"answer:{answer['answer_id']}"
    missing = foreign_ref if foreign else f"answer:{uuid.uuid4()}"
    # Simulate damaged historical linkage, bypassing normal write validation.
    Memory.objects.filter(pk=memory.pk).update(original_answer_refs=[missing])
    found = project(book.trip)
    ref = f"memory:{memory.pk}"
    assert_coverage(found, expected_refs(book.trip))
    assert found["source_index"][ref]["status"] == "diagnostic"
    diagnostic(found, ref, "unresolved_dependency", blocker=True)
    assert ref not in {row["ref"] for row in found["document"]["memories"]}
    assert foreign_ref not in found["source_index"]
    assert words not in json.dumps(found, ensure_ascii=False)


def test_trip_context_contains_only_actual_sourced_material(book):
    words = "I travelled with my sister."
    receipt = services.story(book.trip, text=words, idempotency_key=new_key())
    ref = f"answer:{receipt['answer_id']}"
    claim = knowledge.record_claim(
        book.trip,
        subject_ref="funnel:trip_context",
        scope_ref="funnel:trip_context",
        predicate="company",
        value="sister",
        certainty="stated",
        source_refs=[ref],
        excerpt=words,
        provenance_value=PROVENANCE,
    )
    found = project(book.trip)
    assert_coverage(found, expected_refs(book.trip))
    context = found["document"]["trip_context"]
    assert ref in context["answer_refs"]
    assert f"claim:{claim.pk}" in context["claim_refs"]
    assert material(found, ref)["original_text"] == words
    assert material(found, f"claim:{claim.pk}")["scope_ref"] == "funnel:trip_context"
    assert not any(
        item["ref"] == "funnel:trip_context" and item["code"] == "optional_missing"
        for item in found["diagnostics"]
    )
