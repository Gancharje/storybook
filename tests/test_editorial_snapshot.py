"""PR-15 batch B: persisted editorial snapshots and the trip's shared writer fence.

Use the real offline interview corpus. The new model is imported only inside
the tests, so its absence is a RED at execution, not a collection error.
"""

import re
from copy import deepcopy
from threading import Event

import pytest
from django.db import DatabaseError, IntegrityError, OperationalError, connection, transaction

from tests.l1 import delete_trip, move_on
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import PROVENANCE
from tests.test_editorial_corpus import assert_coverage, expected_refs, material
from tests.test_interview_kit import Book, new_key
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from travelbook.interview import services as interview
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Memory
from travelbook.trips import services as trips

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def snapshot_api():
    """The proposed persistence interface, deliberately absent at RED."""
    from travelbook.editorial import snapshot
    from travelbook.editorial.models import KnowledgeSnapshot

    return KnowledgeSnapshot, snapshot


def projection(row):
    return {
        "document": row.document,
        "source_index": row.source_index,
        "diagnostics": row.diagnostics,
    }


def stored_memory(row, memory):
    return material(projection(row), f"memory:{memory.pk}")


def reverse_keys(value):
    """Object key order is immaterial; array order is deliberately unchanged."""
    if isinstance(value, dict):
        return {key: reverse_keys(item) for key, item in reversed(list(value.items()))}
    if isinstance(value, list):
        return [reverse_keys(item) for item in value]
    return value


def merge(trip, memory, summary):
    return knowledge.merge_memory(
        trip,
        memory,
        answer_refs=memory.original_answer_refs,
        claims=[],
        topic_refs=[],
        event_asset_ids=[],
        context_asset_ids=[],
        summary=summary,
        provenance_value=PROVENANCE,
    )


def test_frozen_complete_document_and_deterministic_digest(book, monkeypatch):
    model, snapshot = snapshot_api()
    memory = book.remember("A quiet evening.\nLight on the water.")
    trip = book.trip
    expected = snapshot.project(trip)
    first = snapshot.materialize(trip)
    first.refresh_from_db()
    assert first.trip_id == trip.pk
    assert first.revision.number == trip.current_revision
    assert first.version == 1
    assert first.schema_version == snapshot.SCHEMA_VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", first.digest)
    assert projection(first) == expected
    assert_coverage(projection(first), expected_refs(trip))
    assert stored_memory(first, memory)["summary"] == memory.summary

    # A fresh projection and a new instance of the trip, not a cached dict.
    project = snapshot.project

    def reordered(trip):
        return reverse_keys(project(trip))

    monkeypatch.setattr(snapshot, "project", reordered)
    again = snapshot.materialize(type(trip).objects.get(pk=trip.pk))
    assert (again.pk, again.version, again.digest) == (first.pk, 1, first.digest)
    assert snapshot.current(trip).pk == first.pk
    assert model.objects.filter(trip=trip).count() == 1


@pytest.mark.parametrize(
    "field",
    (
        "content_hash",
        "component_registry_version",
        "language",
        "text_capacity_bands",
        "editorial_preferences",
        "schema_version",
        "revision",
    ),
)
def test_digest_covers_each_versioned_input(book, monkeypatch, field):
    model, snapshot = snapshot_api()
    trip = book.trip
    first = snapshot.materialize(trip)
    original = deepcopy(projection(first))
    project = snapshot.project

    # Isolate each input at the projection boundary. Changing registry
    # globally would also change L1/L2 versions, masking an omitted L5 field.
    def changed(trip):
        found = project(trip)
        doc = found["document"]
        if field == "content_hash":
            photo = doc["photo_descriptions"][0]
            replacement = "0" * 64 if photo["content_hash"] != "0" * 64 else "1" * 64
            photo["content_hash"] = replacement
            photo["analysis"]["content_hash"] = replacement
        elif field == "component_registry_version":
            doc[field] = "f" * 64 if doc[field] != "f" * 64 else "e" * 64
        elif field == "language":
            doc[field] = "en" if doc[field] == "ru" else "ru"
        elif field == "text_capacity_bands":
            assert len(doc[field]) > 1
            doc[field] = doc[field][:-1]
        elif field == "editorial_preferences":
            doc[field] = {"voice": "neutral"}
        return found

    if field == "schema_version":
        monkeypatch.setattr(snapshot, "SCHEMA_VERSION", snapshot.SCHEMA_VERSION + 1)
    elif field == "revision":
        move_on(trip)
    else:
        monkeypatch.setattr(snapshot, "project", changed)

    second = snapshot.materialize(trip)
    assert second.pk != first.pk
    assert second.digest != first.digest, field
    assert second.version == first.version + 1
    assert second.revision.number == trip.current_revision
    assert second.schema_version == snapshot.SCHEMA_VERSION
    assert projection(second) == snapshot.project(trip)
    first.refresh_from_db()
    assert projection(first) == original
    assert model.objects.filter(trip=trip).count() == 2


def test_same_revision_memory_merge_and_new_answer_freeze_originals(book):
    model, snapshot = snapshot_api()
    trip = book.trip
    memory = book.remember("The original words.")
    revision = trip.current_revision
    old_summary = memory.summary
    first = snapshot.materialize(trip)
    original = deepcopy(projection(first))
    refs_before = expected_refs(trip)

    merge(trip, memory, "A different summary of the same words.")
    memory.refresh_from_db()
    trip.refresh_from_db()
    assert trip.current_revision == revision
    assert expected_refs(trip) == refs_before
    assert snapshot.current(trip) is None
    second = snapshot.materialize(trip)
    assert second.digest != first.digest
    assert second.version == first.version + 1
    assert stored_memory(second, memory)["summary"] == memory.summary

    receipt = interview.story(trip, text="Another actual answer.", idempotency_key=new_key())
    trip.refresh_from_db()
    assert trip.current_revision == revision
    assert snapshot.current(trip) is None
    third = snapshot.materialize(trip)
    assert third.version == second.version + 1
    assert len({first.digest, second.digest, third.digest}) == 3
    assert material(projection(third), f"answer:{receipt['answer_id']}")["original_text"] == (
        "Another actual answer."
    )
    first.refresh_from_db()
    assert projection(first) == original
    assert stored_memory(first, memory)["summary"] == old_summary
    assert model.objects.filter(trip=trip).count() == 3


def test_a_b_a_allocates_c_never_resurrects_a(book):
    model, snapshot = snapshot_api()
    trip = book.trip
    memory = book.remember("The unchanged original.")
    old_summary = memory.summary
    first = snapshot.materialize(trip)

    merge(trip, memory, "B: changed summary.")
    second = snapshot.materialize(trip)
    merge(trip, memory, old_summary)
    third = snapshot.materialize(trip)

    assert len({first.pk, second.pk, third.pk}) == 3
    assert [first.version, second.version, third.version] == [1, 2, 3]
    assert stored_memory(third, memory)["summary"] == old_summary
    assert snapshot.current(trip).pk == third.pk
    assert snapshot.materialize(trip).pk == third.pk
    assert model.objects.filter(trip=trip).count() == 3


def test_unmaterialized_a_b_a_still_invalidates_a(book):
    model, snapshot = snapshot_api()
    trip = book.trip
    memory = book.remember("The unchanged original.")
    old_summary = memory.summary
    first = snapshot.materialize(trip)

    # No snapshot of B was ever taken. A digest-only equality check is not
    # sufficient; the two committed source changes must fence the old row.
    merge(trip, memory, "B: changed but never materialized.")
    merge(trip, memory, old_summary)
    assert snapshot.current(trip) is None
    second = snapshot.materialize(trip)
    assert second.pk != first.pk
    assert second.version == first.version + 1
    assert stored_memory(second, memory)["summary"] == old_summary
    assert snapshot.current(trip).pk == second.pk
    assert model.objects.filter(trip=trip).count() == 2


def test_database_unique_trip_version_not_global(book):
    model, snapshot = snapshot_api()
    first = snapshot.materialize(book.trip)
    other = Book(trips.create_trip(book.trip.owner, language="ru", consent=True)).begin()
    second = snapshot.materialize(other.trip)
    assert first.version == second.version == 1
    assert first.trip_id != second.trip_id

    # Bypass the model's save method. Use a different digest so a constraint
    # on the digest alone cannot satisfy the uniqueness test.
    values = {
        field.attname: getattr(first, field.attname)
        for field in model._meta.concrete_fields
        if not field.primary_key
    }
    values["digest"] = "0" * 64 if first.digest != "0" * 64 else "1" * 64
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        model.objects.bulk_create([model(**values)])
    cause = caught.value.__cause__
    assert getattr(cause, "sqlstate", getattr(cause, "pgcode", None)) == "23505"
    assert model.objects.filter(trip=book.trip).count() == 1
    assert model.objects.filter(trip=other.trip).count() == 1


def test_database_refuses_snapshot_update_and_allows_project_deletion(book):
    model, snapshot = snapshot_api()
    trip = book.trip
    row = snapshot.materialize(trip)
    original = deepcopy(projection(row))
    digest = row.digest
    table = connection.ops.quote_name(model._meta.db_table)
    pk_column = connection.ops.quote_name(model._meta.pk.column)

    # Raw SQL defeats a Python-only write-once guard.
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {table} SET digest = %s WHERE {pk_column} = %s",
            ["0" * 64 if digest != "0" * 64 else "1" * 64, row.pk],
        )
    row.refresh_from_db()
    assert row.digest == digest
    assert projection(row) == original
    delete_trip(trip)
    assert not model.objects.filter(pk=row.pk).exists()


def assert_trip_locked(trip):
    """Probe from the test connection while a worker holds its transaction."""
    with pytest.raises(OperationalError) as caught, transaction.atomic():
        type(trip).objects.select_for_update(nowait=True).get(pk=trip.pk)
    cause = caught.value.__cause__
    assert getattr(cause, "sqlstate", getattr(cause, "pgcode", None)) == "55P03"


def competing_at_trip_lock(trip, attempt, attempted):
    table = type(trip)._meta.db_table.upper()

    def observe(execute, sql, params, many, context):
        statement = sql.upper()
        if table in statement and "FOR UPDATE" in statement:
            attempted.set()
        return execute(sql, params, many, context)

    with connection.execute_wrapper(observe):
        return attempt()


def race_at_projection(trip, snapshot, monkeypatch, contender):
    """Pause the first projection after its read, before version allocation.

    The competing connection must reach the trip lock while the first
    transaction still owns it. A barrier alone could pass by scheduling luck.
    """
    projected = Event()
    attempted = Event()
    release = Event()
    project = snapshot.project

    def paused(trip):
        found = project(trip)
        if not projected.is_set():
            projected.set()
            assert release.wait(10), "the test did not release the first projection"
        return found

    monkeypatch.setattr(snapshot, "project", paused)

    def materialize():
        return snapshot.materialize(type(trip).objects.get(pk=trip.pk))

    first = in_background(materialize)
    second = None
    try:
        assert projected.wait(10), "the first worker never projected"
        assert_trip_locked(trip)
        second = in_background(lambda: competing_at_trip_lock(trip, contender, attempted))
        assert attempted.wait(10), "the contender never attempted the shared trip lock"
        assert_trip_locked(trip)
    finally:
        release.set()
        first.join(10)
        if second is not None:
            second.join(10)
    assert not first.is_alive()
    assert second is not None and not second.is_alive()
    assert not isinstance(first.outcome, Exception), first.outcome
    assert not isinstance(second.outcome, Exception), second.outcome
    return first.outcome, second.outcome


def test_two_concurrent_materializations_allocate_one_version(book, monkeypatch):
    model, snapshot = snapshot_api()
    trip = book.trip

    def contender():
        return snapshot.materialize(type(trip).objects.get(pk=trip.pk))

    first, second = race_at_projection(trip, snapshot, monkeypatch, contender)
    assert (first.pk, first.version, first.digest) == (second.pk, second.version, second.digest)
    assert first.version == 1
    assert model.objects.filter(trip=trip).count() == 1
    assert snapshot.current(trip).pk == first.pk


def test_competing_memory_writer_waits_and_fences_old_snapshot(book, monkeypatch):
    model, snapshot = snapshot_api()
    trip = book.trip
    memory = book.remember("The writer's original.")
    old_summary = memory.summary
    revision = trip.current_revision
    replacement = "The writer's new summary."

    def contender():
        held = Memory.objects.get(pk=memory.pk)
        fresh_trip = type(trip).objects.get(pk=trip.pk)
        return merge(fresh_trip, held, replacement)

    first, changed = race_at_projection(trip, snapshot, monkeypatch, contender)
    assert changed.pk == memory.pk
    trip.refresh_from_db()
    memory.refresh_from_db()
    assert trip.current_revision == revision
    assert memory.summary == replacement
    first.refresh_from_db()
    assert stored_memory(first, memory)["summary"] == old_summary
    assert snapshot.current(trip) is None
    second = snapshot.materialize(trip)
    assert second.version == first.version + 1
    assert second.digest != first.digest
    assert stored_memory(second, memory)["summary"] == replacement
    assert model.objects.filter(trip=trip).count() == 2
