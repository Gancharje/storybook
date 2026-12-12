"""PR-15 batch A: independently enumerated corpus, exact originals and coverage.

The source is the existing offline interview kit and real database records.
The proposed projection is deliberately imported at test execution, so its
absence fails each test rather than preventing collection of the suite.
"""

import json
import uuid

import pytest

from tests.l1 import move_on
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import PROVENANCE
from tests.test_interview_kit import book as book
from tests.test_interview_kit import current, new_key, say
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.catalog import lifecycle, registry
from travelbook.catalog.models import ComponentRequest
from travelbook.interview import services
from travelbook.interview.models import Answer, Interaction
from travelbook.knowledge import analysis, grouping
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import (
    Claim,
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    Relation,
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


# A diagnostic's severity is part of the contract, not any truthy string.
SEVERITIES = {
    "missing_analysis": "blocker",
    "stale_grouping": "blocker",
    "inactive": "info",
    "superseded": "info",
    "excluded": "info",
    "failed_analysis": "info",
    "failed_request": "info",
    "optional_missing": "info",
    "unresolved_dependency": "blocker",
    "protected_unavailable": "blocker",
    "retired_dependency": "info",
    "unresolved_evidence": "blocker",
    "retired_evidence": "info",
    "unresolved_topic_link": "blocker",
    "retired_topic_link": "info",
}


def source_models():
    return (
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


def expected_refs(trip):
    """Enumerate from the database, not the projection's own output."""
    found = set()
    for kind, model in source_models():
        rows = model.objects.filter(trip_id=trip.pk)
        if kind == "request":
            rows = rows.exclude(producer="L5", type__startswith="T")
        found.update(f"{kind}:{ident}" for ident in rows.values_list("pk", flat=True))
    return found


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
    matches = [item for item in found["diagnostics"] if item["ref"] == ref and item["code"] == code]
    assert matches, (ref, code, found["diagnostics"])
    for item in matches:
        assert item["severity"] == ("blocker" if blocker else "info")
        assert item["severity"] == SEVERITIES[code]
        for field in ("message", "remedy"):
            assert isinstance(item[field], str) and item[field].strip()
    return matches[0]


def selectable_document_refs(document):
    """Enumerate the nine kinds from document rows, never from index paths."""
    refs = []
    for photo in document["photo_descriptions"]:
        refs.append(photo["ref"])
        analysis_ref = f"analysis:{photo['analysis_id']}"
        assert photo["analysis"]["ref"] == analysis_ref
        refs.append(analysis_ref)
        for section in ("observations", "objects"):
            refs.extend(row["ref"] for row in photo[section])
    for section in ("topics", "memories", "claims", "available_component_requests"):
        refs.extend(row["ref"] for row in document[section])
    for answer in document["raw_answers"]:
        assert type(answer["selectable"]) is bool
        if answer["selectable"]:
            refs.append(answer["ref"])
    assert len(refs) == len(set(refs)), "Duplicate selectable document rows"
    return set(refs)


def assert_coverage(found, expected, *, omitted=None):
    """The nine canonical kinds only; analysis IDs are manifest-only.

    Other synthetic identifiers belong in diagnostics, not the source index.
    A fixture can independently name its exact nonmaterial set and codes.
    """
    index = found["source_index"]
    assert set(index) == expected
    for item in found["diagnostics"]:
        diagnostic(
            found,
            item["ref"],
            item["code"],
            blocker=SEVERITIES[item["code"]] == "blocker",
        )
    for ref in expected:
        if index[ref]["status"] == "material":
            material(found, ref)
        else:
            assert index[ref]["status"] == "diagnostic", (ref, index[ref])
            assert any(item["ref"] == ref for item in found["diagnostics"]), ref
    selectable = selectable_document_refs(found["document"])
    assert selectable == {ref for ref, row in index.items() if row["status"] == "material"}
    audit = [row["ref"] for row in found["document"]["raw_answers"] if not row["selectable"]]
    assert len(audit) == len(set(audit))
    for ref in audit:
        assert ref in expected and ref.startswith("answer:")
        assert index[ref]["status"] == "diagnostic"
    if omitted is not None:
        assert selectable == expected - omitted.keys()
        assert {ref for ref, row in index.items() if row["status"] == "diagnostic"} == set(omitted)
        assert {ref for ref, row in index.items() if row["status"] == "material"} == (
            expected - omitted.keys()
        )
        for ref, code in omitted.items():
            diagnostic(found, ref, code, blocker=SEVERITIES[code] == "blocker")


def assert_original_metadata(found, trip):
    """Follow each material path and compare origin against persisted sources."""
    for kind, model in source_models():
        for row in model.objects.filter(trip=trip).select_related("revision"):
            ref = f"{kind}:{row.pk}"
            projected = material(found, ref)
            if kind == "analysis":
                projected = material(found, row.asset_ref)["analysis"]
                assert projected["ref"] == ref
                assert projected["provenance"] == {
                    "producer": "L1",
                    "model_id": row.model_id,
                    "prompt_version": row.prompt_version,
                    "config_version": row.config_version,
                    "input_hash": row.input_hash,
                }
            assert projected["revision"] == row.revision.number, ref
            expected_evidence = [
                {
                    "evidence_id": str(item.pk),
                    "source_ref": item.source_ref,
                    "revision": item.revision.number,
                    "status": item.status,
                    "provenance": item.provenance,
                }
                for item in Evidence.objects.filter(trip=trip, target_ref=ref)
                .select_related("revision")
                .order_by("pk")
            ]
            assert projected["evidence"] == expected_evidence, ref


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

    # The default grouping only names photos. Give it a real object member
    # so a photo-only projection cannot satisfy the membership assertions.
    topic = spicy.topics[0]
    obj = ObjectCandidate.objects.filter(trip=trip, active=True).order_by("pk").first()
    assert obj is not None
    grouping.add_member(trip, topic, asset_ref=obj.asset_ref, object_ref=f"object:{obj.pk}")
    # The current revision is not the originating revision of these records.
    move_on(trip)
    assert memory.revision.number < trip.current_revision

    expected = expected_refs(trip)
    assert {ref.split(":")[0] for ref in expected} >= {
        "asset",
        "analysis",
        "observation",
        "object",
        "topic",
        "answer",
        "memory",
        "claim",
        "request",
    }
    found = project(trip)
    doc = found["document"]
    assert set(doc) >= INPUT_FIELDS
    assert doc["language"] == trip.language
    assert doc["trip_context"] is None
    diagnostic(found, "funnel:trip_context", "optional_missing", blocker=False)
    assert doc["text_capacity_bands"] == ["micro", "short", "medium", "long"]
    # This fixture has no editorial preferences configured.
    assert doc["editorial_preferences"] == {}
    diagnostic(found, "editorial_preferences", "optional_missing", blocker=False)
    capabilities = {entry["id"]: entry for entry in json.loads(registry.DATA.read_bytes())}
    assert len(capabilities) == 39
    assert doc["component_capabilities"] == capabilities
    assert_coverage(found, expected, omitted={})
    assert_original_metadata(found, trip)

    observations = list(Observation.objects.filter(trip=trip, active=True))
    objects = list(ObjectCandidate.objects.filter(trip=trip, active=True))
    assert observations and objects
    for row in observations:
        kept = material(found, f"observation:{row.pk}")
        assert kept["text"] == row.text
        assert kept["certainty"] == row.certainty
        assert kept["asset_ref"] == row.asset_ref
        assert kept["analysis_id"] == str(row.analysis_id)
    for row in objects:
        kept = material(found, f"object:{row.pk}")
        assert kept["label"] == row.label
        assert kept["attributes"] == row.attributes
        assert kept["certainty"] == row.certainty
        assert kept["asset_ref"] == row.asset_ref
        assert kept["analysis_id"] == str(row.analysis_id)
        box = [row.bbox_xmin, row.bbox_ymin, row.bbox_xmax, row.bbox_ymax]
        assert kept["bbox"] == (box if row.bbox_xmin is not None else None)
    assert any(row.attributes for row in objects)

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
        object_members = set(
            topic.memberships.exclude(object_ref="").values_list("object_ref", flat=True)
        )
        assert set(projected["object_refs"]) == object_members
        pairs = set(topic.memberships.values_list("asset_ref", "object_ref"))
        projected_pairs = {
            (item["asset_ref"], item["object_ref"]) for item in projected["memberships"]
        }
        assert projected_pairs == pairs
        assert len(projected["memberships"]) == len(pairs)
        assert projected["provenance"] == {
            "producer": "L2",
            "model_id": topic.grouping.model_id,
            "prompt_version": topic.grouping.prompt_version,
            "config_version": topic.grouping.config_version,
            "input_hash": topic.grouping.input_hash,
            "model_call_ids": topic.grouping.model_call_ids,
        }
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
        # A selected label is exact displayed material, not typed original text.
        assert Answer.objects.get(pk=receipt["answer_id"]).text == ""
        assert raw["original_text"] is None
        stored = Answer.objects.get(pk=receipt["answer_id"])
        assert raw["provenance"] == {
            "producer": "person",
            "input_hash": stored.interaction.digest,
        }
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


@pytest.mark.parametrize("analysed", (False, True), ids=("missing-l1", "complete-l1"))
def test_missing_analysis_and_stale_grouping_are_explicit_blockers(book, analysed):
    # Both cases have stale L2; the second has no missing L1 at all.
    (added,) = book.add_photos("blocks.png")
    if analysed:
        book.analyse([added])
        assert analysis.coverage(book.trip, analysis.versions_in_force()).complete
    else:
        assert not PhotoAnalysis.objects.filter(trip=book.trip, asset_ref=added).exists()
    stale = list(Topic.objects.filter(trip=book.trip, retracted=False))
    assert stale
    omitted = {f"topic:{topic.pk}": "stale_grouping" for topic in stale}
    if not analysed:
        omitted[added] = "missing_analysis"
    found = project(book.trip)
    assert_coverage(found, expected_refs(book.trip), omitted=omitted)
    if analysed:
        assert not any(item["code"] == "missing_analysis" for item in found["diagnostics"])
        assert material(found, added)["description"]
    else:
        assert added not in {row["ref"] for row in found["document"]["photo_descriptions"]}
    assert not found["document"]["topics"]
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
    lifecycle.transition(
        book.trip, request.pk, "excluded", expected_revision=book.trip.current_revision
    )
    found = project(book.trip)
    assert_coverage(
        found, expected_refs(book.trip), omitted={ref: "inactive", request_ref: "excluded"}
    )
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
@pytest.mark.parametrize("kind", ("memory", "claim", "request"))
def test_unresolved_memory_dependency_is_diagnosed_without_foreign_material(book, foreign, kind):
    memory = book.remember("Local original.")
    other = trips.create_trip(book.trip.owner, language="ru", consent=True)
    words = "A different project's original."
    answer = services.story(other, text=words, idempotency_key=new_key())
    foreign_ref = f"answer:{answer['answer_id']}"
    missing = foreign_ref if foreign else f"answer:{uuid.uuid4()}"
    # Each corrupt link bypasses normal validation, leaving the other rows intact.
    if kind == "memory":
        Memory.objects.filter(pk=memory.pk).update(original_answer_refs=[missing])
        ref, section = f"memory:{memory.pk}", "memories"
    elif kind == "claim":
        claim = knowledge.record_claim(
            book.trip,
            subject_ref="funnel:trip_context",
            scope_ref="funnel:trip_context",
            predicate="company",
            value="Local original.",
            certainty="stated",
            source_refs=memory.original_answer_refs,
            provenance_value=PROVENANCE,
        )
        Claim.objects.filter(pk=claim.pk).update(source_refs=[missing])
        ref, section = f"claim:{claim.pk}", "claims"
    else:
        request = ComponentRequest.objects.filter(trip=book.trip).order_by("pk").first()
        assert request is not None
        ComponentRequest.objects.filter(pk=request.pk).update(source_refs=[missing])
        ref, section = f"request:{request.pk}", "available_component_requests"
    found = project(book.trip)
    assert_coverage(found, expected_refs(book.trip), omitted={ref: "unresolved_dependency"})
    assert found["source_index"][ref]["status"] == "diagnostic"
    diagnostic(found, ref, "unresolved_dependency", blocker=True)
    assert ref not in {row["ref"] for row in found["document"][section]}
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
    scope = f"topic:{book.topics[0].pk}"
    unrelated = "The market was quiet."
    other = services.story(book.trip, text=unrelated, topic_ref=scope, idempotency_key=new_key())
    other_ref = f"answer:{other['answer_id']}"
    other_claim = knowledge.record_claim(
        book.trip,
        subject_ref=scope,
        scope_ref=scope,
        predicate="atmosphere",
        value="quiet",
        certainty="stated",
        source_refs=[other_ref],
        excerpt=unrelated,
        provenance_value=PROVENANCE,
    )
    found = project(book.trip)
    assert_coverage(found, expected_refs(book.trip), omitted={})
    context = found["document"]["trip_context"]
    assert context["answer_refs"] == [ref]
    assert context["claim_refs"] == [f"claim:{claim.pk}"]
    assert material(found, other_ref)["original_text"] == unrelated
    assert material(found, f"claim:{other_claim.pk}")["scope_ref"] == scope
    assert material(found, ref)["original_text"] == words
    assert material(found, f"claim:{claim.pk}")["scope_ref"] == "funnel:trip_context"
    assert not any(
        item["ref"] == "funnel:trip_context" and item["code"] == "optional_missing"
        for item in found["diagnostics"]
    )


@pytest.mark.parametrize("kind", ("memory", "answer"))
def test_independent_manifest_refuses_projection_omissions(book, monkeypatch, kind):
    from travelbook.interview import corpus as interview_corpus
    from travelbook.knowledge import corpus as knowledge_corpus

    memory = book.remember("A record that must not disappear.")
    if kind == "memory":
        read = knowledge_corpus.read

        def omit(trip):
            found = read(trip)
            found["rows"] = [row for row in found["rows"] if row["ref"] != f"memory:{memory.pk}"]
            return found

        monkeypatch.setattr(knowledge_corpus, "read", omit)
    else:
        read_answers = interview_corpus.answers

        def omit_answer(trip):
            return [
                row for row in read_answers(trip) if row["ref"] not in memory.original_answer_refs
            ]

        monkeypatch.setattr(interview_corpus, "answers", omit_answer)

    with pytest.raises(RuntimeError, match="complete corpus"):
        project(book.trip)


def test_dropped_evidence_has_diagnostics_and_is_not_selectable(book):
    trip = book.trip
    memory = book.remember("The local original.")
    retired = book.remember("Retired evidence.")
    Memory.objects.filter(pk=retired.pk).update(active=False)
    other = trips.create_trip(trip.owner, language="ru", consent=True)
    words = "Foreign original never to be read here."
    receipt = services.story(other, text=words, idempotency_key=new_key())
    target = f"memory:{memory.pk}"
    foreign = f"answer:{receipt['answer_id']}"
    inactive = f"memory:{retired.pk}"
    for source in (foreign, inactive):
        Evidence.objects.create(
            trip=trip,
            revision=memory.revision,
            source_ref=source,
            target_ref=target,
            original_text="Invalid historical link.",
            provenance=PROVENANCE,
        )

    found = project(trip)
    diagnostic(found, target, "unresolved_evidence", blocker=True)
    diagnostic(found, target, "retired_evidence", blocker=False)
    evidence = material(found, target)["evidence"]
    assert {item["source_ref"] for item in evidence} == set(memory.original_answer_refs)
    assert foreign not in found["source_index"]
    assert words not in json.dumps(found, ensure_ascii=False)


def test_missing_selected_hero_is_reported_and_not_selectable(spicy):
    say(spicy, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    shown = current(spicy)
    interaction = Interaction.objects.get(pk=shown["interaction_id"])
    missing = f"asset:{uuid.uuid4()}"
    answer = Answer.objects.create(
        trip=spicy.trip,
        revision=interaction.revision,
        session=interaction.session,
        interaction=interaction,
        kind="question",
        status="answered",
        option_ids=[],
        hero_ref=missing,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    found = project(spicy.trip)
    diagnostic(found, missing, "protected_unavailable", blocker=True)
    assert missing in found["document"]["protected_refs"]
    answer_ref = f"answer:{answer.pk}"
    assert found["source_index"][answer_ref]["status"] == "diagnostic"
    raw = [row for row in found["document"]["raw_answers"] if row["ref"] == answer_ref]
    assert len(raw) == 1
    assert raw[0]["hero_ref"] == missing
    assert raw[0]["selectable"] is False
    assert answer_ref not in selectable_document_refs(found["document"])


def test_retired_optional_request_and_answer_scope_are_historical(book):
    trip = book.trip
    topic = book.topics[0]
    scope = f"topic:{topic.pk}"
    words = "The words survive the old topic."
    receipt = services.story(trip, text=words, topic_ref=scope, idempotency_key=new_key())
    answer_ref = f"answer:{receipt['answer_id']}"
    request = ComponentRequest.objects.filter(trip=trip, role="collection").first()
    assert request is not None
    ComponentRequest.objects.filter(pk=request.pk).update(scope_ref=scope)
    book.extend("blocks.png")
    book.group(book.topics_by_default())
    topic.refresh_from_db()
    assert topic.retracted

    found = project(trip)
    request_ref = f"request:{request.pk}"
    diagnostic(found, request_ref, "retired_dependency", blocker=False)
    assert found["source_index"][request_ref]["status"] == "diagnostic"
    assert request_ref not in {
        row["ref"] for row in found["document"]["available_component_requests"]
    }
    diagnostic(found, answer_ref, "retired_dependency", blocker=False)
    assert found["source_index"][answer_ref]["status"] == "diagnostic"
    raw = next(row for row in found["document"]["raw_answers"] if row["ref"] == answer_ref)
    assert raw["original_text"] == words
    assert raw["selectable"] is False


def test_unresolved_topic_link_has_diagnostic(book):
    left, right = book.topics
    relation = Relation.objects.create(
        trip=book.trip,
        revision=left.revision,
        grouping=left.grouping,
        kind="context",
        left_ref=f"topic:{left.pk}",
        right_ref=f"topic:{right.pk}",
        source_refs=[f"asset:{uuid.uuid4()}"],
        description="A link without its required source.",
    )
    found = project(book.trip)
    diagnostic(found, f"relation:{relation.pk}", "unresolved_topic_link", blocker=True)
    assert all(
        row["description"] != relation.description for row in found["document"]["topic_links"]
    )


def test_superseded_analysis_and_retracted_claim_and_topics_are_not_selectable(book):
    trip = book.trip
    old_topics = {f"topic:{row.pk}" for row in book.topics}
    assert old_topics
    current_analysis = PhotoAnalysis.objects.filter(trip=trip, status="accepted").first()
    assert current_analysis is not None
    # An accepted attempt under a different configuration is historical,
    # even if it is the most recently inserted attempt.
    old = PhotoAnalysis.objects.create(
        trip=trip,
        revision=current_analysis.revision,
        asset_ref=current_analysis.asset_ref,
        content_hash=current_analysis.content_hash,
        status="accepted",
        description="Historical analysis, never selectable.",
        model_call_id=uuid.uuid4(),
        model_id=current_analysis.model_id,
        prompt_version=current_analysis.prompt_version,
        config_version="a" * 64 if current_analysis.config_version != "a" * 64 else "b" * 64,
        input_hash=current_analysis.input_hash,
    )
    words = "A fact later retracted."
    receipt = services.story(trip, text=words, idempotency_key=new_key())
    answer_ref = f"answer:{receipt['answer_id']}"
    claim = knowledge.record_claim(
        trip,
        subject_ref="funnel:trip_context",
        scope_ref="funnel:trip_context",
        predicate="company",
        value="historical",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    Claim.objects.filter(pk=claim.pk).update(status="retracted")
    book.extend("blocks.png")
    book.group(book.topics_by_default())
    assert old_topics == {
        f"topic:{row.pk}" for row in Topic.objects.filter(trip=trip, retracted=True)
    }
    omitted = {
        **dict.fromkeys(old_topics, "superseded"),
        f"analysis:{old.pk}": "superseded",
        f"claim:{claim.pk}": "inactive",
    }
    found = project(trip)
    assert_coverage(found, expected_refs(trip), omitted=omitted)
    assert old_topics.isdisjoint(row["ref"] for row in found["document"]["topics"])
    assert f"claim:{claim.pk}" not in {row["ref"] for row in found["document"]["claims"]}
    assert material(found, current_analysis.asset_ref)["analysis_id"] == str(current_analysis.pk)
    assert old.description not in json.dumps(found, ensure_ascii=False)
    assert material(found, answer_ref)["original_text"] == words


def test_obsolete_hero_request_does_not_block_protected_photo(spicy):
    from travelbook.editorial import snapshot

    trip = spicy.trip
    say(spicy, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    hero = current(spicy)["photos"][0]["ref"]
    chosen = say(spicy, asset_id=hero)
    assert Answer.objects.get(pk=chosen["answer_id"]).hero_ref == hero
    topic = spicy.topics[0]
    scope = f"topic:{topic.pk}"
    sample = ComponentRequest.objects.get(trip=trip, type="V01", subject_ref=hero)
    obsolete = ComponentRequest.objects.create(
        trip=trip,
        revision=topic.revision,
        producer=sample.producer,
        type=sample.type,
        role="hero",
        subject_ref=hero,
        scope_ref=scope,
        source_refs=[hero],
        payload=sample.payload,
        description=sample.description,
        visual_constraints=sample.visual_constraints,
        priority=sample.priority,
        activation=None,
        dependencies=[],
        status="candidate",
        spec_version=sample.spec_version,
    )
    request_ref = f"request:{obsolete.pk}"
    before = project(trip)
    assert material(before, request_ref)["role"] == "hero"

    spicy.extend("blocks.png")
    spicy.group(spicy.topics_by_default())
    topic.refresh_from_db()
    assert topic.retracted
    frozen = snapshot.materialize(trip)
    found = {
        "document": frozen.document,
        "source_index": frozen.source_index,
        "diagnostics": frozen.diagnostics,
    }
    assert hero in frozen.document["protected_refs"]
    assert material(found, hero)["description"]
    assert material(found, f"request:{sample.pk}")["subject_ref"] == hero
    assert frozen.source_index[request_ref]["status"] == "diagnostic"
    diagnostic(found, request_ref, "retired_dependency", blocker=False)
    assert request_ref not in {
        row["ref"] for row in frozen.document["available_component_requests"]
    }
    assert not [item for item in frozen.diagnostics if item["severity"] == "blocker"]


def test_loss_of_only_supporting_evidence_retires_material_transitively(book):
    trip = book.trip
    source = book.remember("Evidence that will retire.")
    source_ref = f"memory:{source.pk}"
    photo = book.uploads[0]

    def observation_with_support(text, sources):
        # The asset is the location; the separate evidence rows are the
        # actual support. Model an imported historical record directly.
        row = Observation.objects.create(
            trip=trip,
            revision=source.revision,
            asset_ref=photo,
            text=text,
            certainty="visible",
        )
        target = f"observation:{row.pk}"
        for ref in sources:
            Evidence.objects.create(
                trip=trip,
                revision=source.revision,
                source_ref=ref,
                target_ref=target,
                original_text=text,
                provenance=PROVENANCE,
            )
        return target

    only = observation_with_support("Only historical support.", [source_ref])
    dependent = observation_with_support("Indirect historical support.", [only])
    optional = observation_with_support("Independent photo support.", [photo, source_ref])
    before = project(trip)
    for ref in (only, dependent, optional):
        assert material(before, ref)["evidence"]

    Memory.objects.filter(pk=source.pk).update(active=False)
    found = project(trip)
    assert material(found, photo)["description"]
    for ref in (only, dependent):
        assert found["source_index"][ref]["status"] == "diagnostic"
        diagnostic(found, ref, "retired_evidence", blocker=False)
    assert {item["source_ref"] for item in material(found, optional)["evidence"]} == {photo}
    diagnostic(found, optional, "retired_evidence", blocker=False)
    for kept in found["document"]["photo_descriptions"]:
        assert not {only, dependent}.intersection(row["ref"] for row in kept["observations"])
    assert Evidence.objects.filter(trip=trip, target_ref=only).exists()
