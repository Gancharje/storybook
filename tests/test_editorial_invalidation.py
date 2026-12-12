"""PR-15 D: discarded evidence identity, selective invalidation and late workers.

The late-worker interface is proposed here: materialize accepts optional
expected_revision and expected_corpus_generation; require_current checks a
pinned snapshot ID, version and digest for downstream use/publication.
No L5 call or publication implementation is needed to exercise that guard.
"""

import uuid
from copy import deepcopy

import pytest

from tests.l2 import cover, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l3 import PROVENANCE
from tests.test_editorial_corpus import (
    expected_refs,
    material,
    selectable_document_refs,
    source_models,
)
from tests.test_editorial_corrections import apply, correction, flag, original_answer, ref
from tests.test_editorial_snapshot import assert_trip_locked, merge, projection
from tests.test_interview_kit import book as book
from tests.test_interview_kit import counts, current, say, session_of
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from tests.test_jobs_support import in_background
from travelbook.catalog.models import ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.editorial import snapshot
from travelbook.editorial.models import KnowledgeSnapshot
from travelbook.interview import planning
from travelbook.jobs.models import Job
from travelbook.knowledge import analysis, corpus, grouping
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import (
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    TopicMembership,
)

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.mark.parametrize("field", ("provenance", "status"))
@pytest.mark.parametrize("orphan", (False, True), ids=("retired-target", "missing-target"))
def test_digest_includes_discarded_evidence(book, monkeypatch, field, orphan):
    trip = book.trip
    memory = book.remember("A historical original.")
    Memory.objects.filter(pk=memory.pk).update(active=False)
    target = f"claim:{uuid.uuid4()}" if orphan else ref("memory", memory)
    edge = Evidence.objects.create(
        trip=trip,
        revision=memory.revision,
        source_ref=memory.original_answer_refs[0],
        target_ref=target,
        original_text="Historical evidence only.",
        provenance=PROVENANCE,
        status="recorded",
    )
    old = snapshot.materialize(trip)
    before = deepcopy(projection(old))
    generation = old.corpus_generation
    revision = old.revision_id
    if orphan:
        assert target not in old.source_index
        assert any(
            item["ref"] == f"evidence:{edge.pk}" and item["code"] == "unresolved_evidence"
            for item in old.diagnostics
        )
    else:
        assert old.source_index[target]["status"] == "diagnostic"
        assert any(item["ref"] == target and item["code"] == "inactive" for item in old.diagnostics)
    # The edge must not be selectable, regardless of its metadata.
    for ident in selectable_document_refs(old.document):
        if not ident.startswith("analysis:"):
            assert all(
                item["evidence_id"] != str(edge.pk) for item in material(before, ident)["evidence"]
            )

    # Evidence is write-once in the database. Simulate an alternative stored
    # state at the owning reader's ORM boundary, without disabling its trigger,
    # inserting a new ID, or touching the trip revision or generation.
    read_rows = corpus._rows
    replacement = (
        {**edge.provenance, "input_hash": "1" * 64} if field == "provenance" else "verified"
    )
    assert getattr(edge, field) != replacement

    def changed_rows(model, owner):
        rows = read_rows(model, owner)
        if model is not Evidence:
            return rows
        evidence = list(rows)
        for row in evidence:
            if row.pk == edge.pk:
                setattr(row, field, replacement)
        return evidence

    monkeypatch.setattr(corpus, "_rows", changed_rows)
    found = snapshot.project(trip)
    assert found["source_index"] == before["source_index"]
    assert found["diagnostics"] == before["diagnostics"]
    for ident in selectable_document_refs(old.document):
        assert material(found, ident) == material(before, ident)

    new = snapshot.materialize(trip)
    assert new.revision_id == revision
    assert new.corpus_generation == generation
    assert new.digest != old.digest, (target, field)
    assert new.version == old.version + 1 and new.pk != old.pk
    assert projection(new) == found
    assert snapshot.current(trip).pk == new.pk
    assert snapshot.materialize(trip).pk == new.pk
    old.refresh_from_db()
    assert projection(old) == before
    assert KnowledgeSnapshot.objects.filter(trip=trip).count() == 2


def branch(trip, topic, sample, words):
    """Two independent evidence chains sharing only unchanged photographic input."""
    answer = original_answer(trip, words)
    answer_ref = ref("answer", answer)
    scope = ref("topic", topic)
    claim = knowledge.record_claim(
        trip,
        subject_ref=scope,
        scope_ref=scope,
        predicate="time",
        value=words,
        certainty="stated",
        source_refs=[answer_ref],
        excerpt=words,
        provenance_value=PROVENANCE,
    )
    memory = knowledge.record_memory(
        trip,
        summary=words,
        answer_refs=[answer_ref],
        claims=[claim],
        topic_refs=[scope],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    memory_ref = ref("memory", memory)
    request = ComponentRequest.objects.create(
        trip=trip,
        revision=memory.revision,
        producer="L4",
        type=sample.type,
        role=sample.role,
        subject_ref=sample.subject_ref,
        scope_ref=memory_ref,
        source_refs=[memory_ref],
        payload=sample.payload,
        description=words,
        visual_constraints=[],
        priority="normal",
        activation=None,
        dependencies=[],
        status="candidate",
        spec_version=sample.spec_version,
    )
    return answer_ref, {ref("claim", claim), memory_ref, ref("request", request)}


def test_correction_preserves_every_unaffected_record_and_counter(spicy):
    trip = spicy.trip
    say(spicy, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    hero = current(spicy)["photos"][0]["ref"]
    say(spicy, asset_id=hero)
    sample = ComponentRequest.objects.filter(trip=trip, role="detail").first()
    assert sample is not None
    root, retired = branch(trip, spicy.topics[0], sample, "An account to correct.")
    other, independent = branch(trip, spicy.topics[1], sample, "An independent account.")
    assert not retired & independent
    old = snapshot.materialize(trip)
    before = deepcopy(projection(old))
    all_refs = expected_refs(trip)
    selectable = selectable_document_refs(old.document)
    assert selectable == all_refs
    assert selectable >= ({root, other, hero} | retired | independent)
    unaffected = all_refs - retired - {root}
    assert unaffected
    kept = {ident: deepcopy(material(before, ident)) for ident in unaffected}

    def persisted():
        return {
            f"{kind}:{row['id']}": row
            for kind, model in source_models()
            for row in model.objects.filter(trip=trip).values()
            if f"{kind}:{row['id']}" in unaffected
        }

    original_rows = persisted()
    assert set(original_rows) == unaffected
    membership = list(TopicMembership.objects.filter(trip=trip).order_by("pk").values())
    assert membership
    counters = counts(trip)
    session = session_of(spicy)
    session_before = type(session).objects.filter(pk=session.pk).values().get()
    group = grouping.grouping_in_force(trip, grouping.versions_in_force())
    plan = planning.in_force(trip)
    assert group is not None and plan is not None
    jobs_before = set(Job.objects.filter(trip=trip).values_list("pk", flat=True))

    receipt = apply(trip, correction(trip, root, value="The corrected account."))
    assert set(receipt["invalidation"]["affected_refs"]) == retired | {root}
    assert snapshot.current(trip) is None
    new = snapshot.materialize(trip)
    after = projection(new)
    assert new.version == old.version + 1 and new.digest != old.digest
    assert new.revision.number == old.revision.number + 1
    assert new.corpus_generation > old.corpus_generation
    assert expected_refs(trip) == all_refs
    assert selectable_document_refs(new.document) == all_refs - retired
    assert persisted() == original_rows
    for ident, value in kept.items():
        assert material(after, ident) == value, ident
    for ident in retired:
        assert new.source_index[ident]["status"] == "diagnostic"
    assert material(after, root)["original_text"] == "An account to correct."
    assert material(after, root)["corrected_text"] == "The corrected account."
    for field in (
        "knowledge_versions",
        "component_registry_version",
        "contract_version",
        "protected_refs",
        "topic_links",
    ):
        assert new.document[field] == old.document[field], field
    assert list(TopicMembership.objects.filter(trip=trip).order_by("pk").values()) == membership
    assert counts(trip) == counters
    assert type(session).objects.filter(pk=session.pk).values().get() == session_before
    assert grouping.grouping_in_force(trip, grouping.versions_in_force()).pk == group.pk
    assert planning.in_force(trip).pk == plan.pk
    assert set(Job.objects.filter(trip=trip).values_list("pk", flat=True)) == jobs_before
    old.refresh_from_db()
    assert projection(old) == before


def assert_conflict(call):
    with pytest.raises(ApiError) as caught:
        call()
    error = caught.value
    assert (error.status, error.code, error.retryable) == (409, "conflict", False)


def change_source(trip, memory, cause):
    if cause == "revision":
        apply(trip, correction(trip, memory.original_answer_refs[0]))
    else:
        merge(trip, memory, "New summary in the same revision.")
    trip.refresh_from_db()


@pytest.mark.parametrize("cause", ("revision", "generation", "revision-only"))
def test_late_materialization_refuses_old_fence_without_writes(book, cause):
    trip = book.trip
    memory = book.remember("The worker's original input.")
    trip.refresh_from_db()
    old_revision, old_generation = trip.current_revision, trip.corpus_generation
    change_source(trip, memory, "revision" if cause == "revision-only" else cause)
    assert trip.corpus_generation > old_generation
    assert (trip.current_revision != old_revision) is (cause != "generation")
    if cause == "revision-only":
        old_generation = trip.corpus_generation
    # No snapshot was written at all before the delayed worker returned.
    assert not KnowledgeSnapshot.objects.filter(trip=trip).exists()
    fresh_trip = type(trip).objects.get(pk=trip.pk)
    assert_conflict(
        lambda: snapshot.materialize(
            fresh_trip,
            expected_revision=old_revision,
            expected_corpus_generation=old_generation,
        )
    )
    assert not KnowledgeSnapshot.objects.filter(trip=trip).exists()
    assert snapshot.current(trip) is None
    kept = snapshot.materialize(
        fresh_trip,
        expected_revision=trip.current_revision,
        expected_corpus_generation=trip.corpus_generation,
    )
    assert kept.version == 1
    assert kept.revision.number == trip.current_revision
    assert kept.corpus_generation == trip.corpus_generation


def pin(row):
    return {"snapshot_id": row.pk, "version": row.version, "digest": row.digest}


@pytest.mark.parametrize("cause", ("revision", "generation"))
def test_late_publication_refuses_stale_snapshot_even_after_new_version(book, cause):
    trip = book.trip
    memory = book.remember("The worker's frozen input.")
    old = snapshot.materialize(trip)
    original = deepcopy(projection(old))
    # Positive control: the same guard accepts the exact current pin.
    assert snapshot.require_current(trip, **pin(old)).pk == old.pk
    for wrong in (
        {"snapshot_id": uuid.uuid4()},
        {"version": old.version + 1},
        {"digest": "0" * 64 if old.digest != "0" * 64 else "1" * 64},
    ):
        assert_conflict(lambda wrong=wrong: snapshot.require_current(trip, **(pin(old) | wrong)))
    change_source(trip, memory, cause)
    assert snapshot.current(trip) is None
    assert_conflict(lambda: snapshot.require_current(trip, **pin(old)))
    assert KnowledgeSnapshot.objects.filter(trip=trip).count() == 1
    new = snapshot.materialize(trip)
    assert new.version == old.version + 1
    assert snapshot.require_current(trip, **pin(new)).pk == new.pk
    assert_conflict(lambda: snapshot.require_current(trip, **pin(old)))
    assert KnowledgeSnapshot.objects.filter(trip=trip).count() == 2
    old.refresh_from_db()
    assert projection(old) == original


def test_superseded_evidence_cannot_support_current_material(book):
    trip = book.trip
    memory = book.remember("The replacement support.")
    photo = book.uploads[0]
    target = Observation.objects.create(
        trip=trip,
        revision=memory.revision,
        asset_ref=photo,
        text="A historical observation.",
        certainty="visible",
    )
    target_ref = ref("observation", target)
    old = Evidence.objects.create(
        trip=trip,
        revision=memory.revision,
        source_ref=photo,
        target_ref=target_ref,
        original_text=target.text,
        provenance=PROVENANCE,
        status="verified",
    )
    replacement = Evidence.objects.create(
        trip=trip,
        revision=memory.revision,
        source_ref=ref("memory", memory),
        target_ref=target_ref,
        original_text=target.text,
        provenance=PROVENANCE,
        status="recorded",
        supersedes=old,
    )
    before = snapshot.project(trip)
    assert {item["evidence_id"] for item in material(before, target_ref)["evidence"]} == {
        str(replacement.pk)
    }
    assert any(
        item["code"] == "retired_evidence" and item.get("evidence_id") == str(old.pk)
        for item in before["diagnostics"]
    )
    Memory.objects.filter(pk=memory.pk).update(active=False)
    after = snapshot.project(trip)
    assert target_ref not in selectable_document_refs(after["document"])
    assert after["source_index"][target_ref]["status"] == "diagnostic"
    assert Evidence.objects.filter(pk__in=[old.pk, replacement.pk]).count() == 2


def test_unavailable_accepted_analysis_cannot_be_embedded(book, monkeypatch):
    trip = book.trip
    photo = book.uploads[0]
    read = corpus.read
    accepted = read(trip)["accepted"][photo]
    analysis_ref = f"analysis:{accepted}"

    def unavailable(trip):
        found = read(trip)
        # Isolate a refused analysis at the owning reader's eligibility
        # boundary; L1's accepted ID remains unchanged.
        row = next(row for row in found["rows"] if row["ref"] == analysis_ref)
        row["_issue"] = "unresolved_dependency"
        return found

    monkeypatch.setattr(corpus, "read", unavailable)
    found = snapshot.project(trip)
    assert found["source_index"][analysis_ref]["status"] == "diagnostic"
    assert found["source_index"][photo]["status"] == "diagnostic"
    assert not {photo, analysis_ref} & selectable_document_refs(found["document"])
    assert any(
        item["ref"] == analysis_ref and item["severity"] == "blocker"
        for item in found["diagnostics"]
    )


def test_publication_guard_owns_trip_until_the_write_ends(book):
    trip = book.trip
    old = snapshot.materialize(trip)
    # No outer transaction supplied by the caller.
    with snapshot.publication_guard(trip, **pin(old)) as held:
        assert held.pk == old.pk
        contender = in_background(lambda: assert_trip_locked(trip))
        contender.join(10)
        assert not contender.is_alive() and contender.outcome is None
    answer = original_answer(trip)
    apply(trip, correction(trip, ref("answer", answer)))
    with pytest.raises(ApiError, match="snapshot"), snapshot.publication_guard(trip, **pin(old)):
        pytest.fail("stale publication reached the writer")
    assert KnowledgeSnapshot.objects.filter(trip=trip).count() == 1


def test_l2_coverage_validation_and_reuse_use_effective_photos(book):
    trip = book.trip
    versions = grouping.versions_in_force()
    original = grouping.grouping_in_force(trip, versions)
    assert original is not None
    (excluded,) = book.add_photos("blocks.png")
    assert not analysis.coverage(trip, analysis.versions_in_force()).complete
    apply(trip, flag(trip, excluded, "exclude", True))
    assert grouping.grouping_in_force(trip, versions).pk == original.pk
    assert grouping.overview(trip, versions)["photos"] == {
        "total": 2,
        "analysed": 2,
        "covered": 2,
    }
    assert grouping.overview(trip, versions)["state"] == "current"
    detail = ObjectCandidate.objects.filter(trip=trip, active=True).first()
    assert detail is not None
    apply(trip, flag(trip, ref("object", detail), "exclude", True))
    assert grouping.grouping_in_force(trip, versions) is None
    assert grouping.overview(trip, versions)["state"] == "stale"
    effective = book.uploads[:2]

    def group(output):
        return grouping.apply(
            trip,
            output,
            model_call_ids=[uuid.uuid4()],
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )

    invalid = cover(effective)
    invalid["topics"][0]["object_ids"] = [ref("object", detail)]
    with pytest.raises(ApiError) as caught:
        group(invalid)
    assert caught.value.status == 422
    new = group(cover(effective))
    assert not new.reused and new.grouping.pk != original.pk
    assert group(cover(effective)).reused
    assert grouping.grouping_in_force(trip, versions).pk == new.grouping.pk
    assert grouping.overview(trip, versions)["photos"] == {
        "total": 2,
        "analysed": 2,
        "covered": 2,
    }
    assert grouping.overview(trip, versions)["state"] == "current"
