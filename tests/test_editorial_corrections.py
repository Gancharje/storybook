"""PR-15 C: the corrections contract against real, offline corpus records.

The new URL and editorial.models.Correction do not exist at RED. The tests
propose operation_id/revision/invalidation.affected_refs in the receipt and
a Correction row with original/replacement values, actor, time and predecessor.
The route is resolved at execution, even for refusals expected to be 404.
"""

import json
import uuid
from copy import deepcopy
from threading import Event

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.urls import resolve

from tests.l1 import delete_trip, move_on
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import PROVENANCE
from tests.test_api_trips import api, token
from tests.test_editorial_corpus import material
from tests.test_editorial_snapshot import assert_trip_locked, backend_pid, wait_for_blocked
from tests.test_interview_kit import book as book
from tests.test_interview_kit import current, new_key, say
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from tests.test_jobs_support import in_background
from travelbook.catalog.models import ComponentRequest
from travelbook.editorial import snapshot
from travelbook.interview import planning
from travelbook.interview import services as interview
from travelbook.interview.models import Answer
from travelbook.jobs.models import Job
from travelbook.knowledge import grouping
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Claim, Evidence, Memory
from travelbook.trips import services as trips
from travelbook.trips.models import ApiRequest, Asset, Revision

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]

ORIGINAL = "  Мы сидели у воды.\nДо темноты.  "
REPLACEMENT = "Мы сидели у воды до заката."


def operations(trip):
    from travelbook.editorial.models import Correction

    return Correction.objects.filter(trip=trip)


def original_answer(trip, text=ORIGINAL):
    receipt = interview.story(trip, text=text, idempotency_key=new_key())
    return Answer.objects.get(pk=receipt["answer_id"])


def ref(kind, row):
    return f"{kind}:{row.pk}"


def correction(trip, target, field="text", value=REPLACEMENT):
    return {
        "operation": "correct",
        "target_ref": target,
        "expected_revision": trip.current_revision,
        "replacement": {"field": field, "value": value},
    }


def flag(trip, target, operation, value):
    member = {"exclude": "excluded", "protect": "protected"}[operation]
    return {
        "operation": operation,
        "target_ref": target,
        "expected_revision": trip.current_revision,
        member: value,
    }


def send(client, trip, body, *, key=None, csrf=True):
    path = f"/api/v1/trips/{trip.pk}/corrections"
    # A generic route-not-found error must not satisfy a foreign-target test.
    resolve(path)
    headers = {"HTTP_IDEMPOTENCY_KEY": key or new_key()} if key is not False else {}
    if csrf:
        headers["HTTP_X_CSRFTOKEN"] = token(client)
    return client.post(path, data=json.dumps(body), content_type="application/json", **headers)


def refused(response, status, code=None):
    assert response.status_code == status, response.content
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"code", "message", "details", "retryable"}
    assert body["code"] and body["message"]
    assert body["retryable"] is False
    if code is not None:
        assert body["code"] == code
    assert response["Cache-Control"] == "private, no-store"
    return body


def accepted(response):
    assert response.status_code == 200, response.content
    assert response["Content-Type"].startswith("application/json")
    assert response["Cache-Control"] == "private, no-store"
    body = response.json()
    assert uuid.UUID(body["operation_id"])
    assert isinstance(body["revision"], int)
    assert isinstance(body["invalidation"]["affected_refs"], list)
    return body


def apply(trip, body, *, key=None):
    response = send(api(trip.owner), trip, body, key=key)
    receipt = accepted(response)
    trip.refresh_from_db()
    assert receipt["revision"] == trip.current_revision
    return receipt


def state(trip):
    trip.refresh_from_db()
    return (
        trip.current_revision,
        trip.corpus_generation,
        Revision.objects.filter(trip=trip).count(),
        operations(trip).count(),
        ApiRequest.objects.filter(trip=trip).count(),
    )


def test_envelope_auth_csrf_and_key(trip):
    answer = original_answer(trip)
    body = correction(trip, ref("answer", answer))
    owner = api(trip.owner)
    refused(send(api(), trip, body), 401, "unauthenticated")
    refused(send(owner, trip, body, csrf=False), 403, "csrf_failed")
    refused(send(owner, trip, body, key=False), 400, "invalid")
    before = state(trip)
    for malformed in (
        {k: v for k, v in body.items() if k != "operation"},
        {k: v for k, v in body.items() if k != "target_ref"},
        {k: v for k, v in body.items() if k != "expected_revision"},
        {k: v for k, v in body.items() if k != "replacement"},
        body | {"operation": "replace"},
        body | {"expected_revision": True},
        body | {"expected_revision": 0},
        body | {"expected_revision": "1"},
        body | {"target_ref": None},
        body | {"target_ref": 42},
        body | {"target_ref": ["answer:local"]},
        body | {"target_ref": "answer:" + "a" * 101},
        body | {"target_ref": "x" * 113 + ":local"},
        body | {"excluded": True},
        body | {"unknown": "value"},
        body | {"replacement": {"field": "text", "value": REPLACEMENT, "extra": 1}},
        body | {"operation": "exclude", "excluded": True},
        flag(trip, ref("answer", answer), "exclude", "true"),
        flag(trip, ref("answer", answer), "protect", 1),
    ):
        refused(send(owner, trip, malformed), 400, "invalid")
        assert state(trip) == before
    receipt = apply(trip, body)
    assert receipt["revision"] == before[0] + 1
    assert operations(trip).count() == before[3] + 1


def test_receipt_precedes_stop_and_revision(trip):
    answer = original_answer(trip)
    body = correction(trip, ref("answer", answer))
    key = new_key()
    client = api(trip.owner)
    first = send(client, trip, body, key=key)
    receipt = accepted(first)
    assert "Idempotency-Key-Replayed" not in first
    trip.refresh_from_db()
    assert receipt["revision"] == body["expected_revision"] + 1
    assert operations(trip).count() == 1
    interview.stop(trip)
    move_on(trip)
    before = state(trip)
    replay = send(client, trip, body, key=key)
    assert accepted(replay) == receipt
    assert replay["Idempotency-Key-Replayed"] == "true"
    changed = body | {"replacement": {"field": "text", "value": "Different words."}}
    refused(send(client, trip, changed, key=key), 409, "conflict")
    refused(send(client, trip, body), 409, "conflict")
    assert state(trip) == before
    assert ApiRequest.objects.get(trip=trip, key=key).response == receipt


def test_owner_scope_and_invalid_replacements(trip):
    answer = original_answer(trip)
    body = correction(trip, ref("answer", answer))
    client = api(trip.owner)
    other = trips.create_trip(trip.owner, language="ru", consent=True)
    foreign = original_answer(other, "A foreign original.")
    stranger = get_user_model().objects.create_user("other-owner")
    before = state(trip)
    inaccessible = send(client, trip, body | {"target_ref": ref("answer", foreign)})
    missing = send(client, trip, body | {"target_ref": f"answer:{uuid.uuid4()}"})
    assert refused(inaccessible, 404, "not_found") == refused(missing, 404, "not_found")
    refused(send(api(stranger), trip, body), 404, "not_found")
    for field, value in (
        ("text", ""),
        ("text", "   "),
        ("text", "\u0000"),
        ("text", 3),
        ("text", "x" * (trips.limits_of(trip).max_story_chars + 1)),
        ("status", "answered"),
        ("source_refs", []),
        ("provenance", {}),
    ):
        refused(send(client, trip, correction(trip, ref("answer", answer), field, value)), 422)
        assert state(trip) == before
    assert Answer.objects.get(pk=answer.pk).text == ORIGINAL
    assert not operations(other).exists()


def test_append_only_original_predecessor_and_noop(book):
    trip = book.trip
    answer = original_answer(trip)
    target = ref("answer", answer)
    before_answer = Answer.objects.filter(pk=answer.pk).values().get()
    claim = knowledge.record_claim(
        trip,
        subject_ref="funnel:trip_context",
        scope_ref="funnel:trip_context",
        predicate="time",
        value="evening",
        certainty="stated",
        source_refs=[target],
        excerpt=ORIGINAL,
        provenance_value=PROVENANCE,
    )
    before_evidence = list(Evidence.objects.filter(trip=trip).order_by("pk").values())
    answer_count = Answer.objects.filter(trip=trip).count()
    first = apply(trip, correction(trip, target))
    second_text = "У воды было светло."
    second = apply(trip, correction(trip, target, value=second_text))
    rows = operations(trip)
    a = rows.get(pk=first["operation_id"])
    b = rows.get(pk=second["operation_id"])
    assert rows.count() == 2
    assert a.operation == b.operation == "correct"
    assert a.target_ref == b.target_ref == target
    assert a.field == b.field == "text"
    assert a.original == ORIGINAL and a.replacement == REPLACEMENT
    assert b.original == REPLACEMENT and b.replacement == second_text
    assert a.supersedes_id is None and b.supersedes_id == a.pk
    assert a.revision.number == first["revision"]
    assert b.revision.number == second["revision"] == a.revision.number + 1
    assert a.actor_id == b.actor_id == trip.owner_id
    assert a.created_at is not None and b.created_at is not None
    assert (
        a.provenance
        == b.provenance
        == {
            "producer": "person",
            "actor_id": str(trip.owner_id),
        }
    )
    assert Answer.objects.filter(pk=answer.pk).values().get() == before_answer
    assert Answer.objects.filter(trip=trip).count() == answer_count
    evidence_ids = [row["id"] for row in before_evidence]
    assert list(Evidence.objects.filter(pk__in=evidence_ids).order_by("pk").values()) == (
        before_evidence
    )
    claim.refresh_from_db()
    assert claim.excerpt == ORIGINAL

    # Database-level UPDATE must fail, not merely a model save override.
    table = connection.ops.quote_name(a._meta.db_table)
    with (
        pytest.raises(DatabaseError, match="correction is written once") as caught,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(f"UPDATE {table} SET target_ref = %s WHERE id = %s", [target, a.pk])
    assert caught.value.__cause__.sqlstate == "23001"
    # Use the successor: a predecessor's FK could otherwise mask the trigger.
    with (
        pytest.raises(DatabaseError, match="correction leaves only with a deleted trip") as caught,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(f"DELETE FROM {table} WHERE id = %s", [b.pk])
    assert caught.value.__cause__.sqlstate == "23001"
    assert operations(trip).count() == 2

    before = state(trip)
    noop = correction(trip, target, value=second_text)
    key = new_key()
    response = send(api(trip.owner), trip, noop, key=key)
    assert accepted(response)["revision"] == before[0]
    again = send(api(trip.owner), trip, noop, key=key)
    assert accepted(again) == response.json()
    assert again["Idempotency-Key-Replayed"] == "true"
    assert state(trip)[:4] == before[:4]
    assert state(trip)[4] == before[4] + 1
    raw = next(
        row for row in snapshot.project(trip)["document"]["raw_answers"] if row["ref"] == target
    )
    assert raw["original_text"] == ORIGINAL
    delete_trip(trip)
    assert not operations(trip).exists()


def test_choice_correction_does_not_invent_wordless_answers(spicy):
    trip = spicy.trip
    screen = current(spicy)
    receipt = say(spicy, screen, option_ids=["s1_taste"])
    answer = Answer.objects.get(pk=receipt["answer_id"])
    label = next(item["label"] for item in screen["options"] if item["id"] == "s1_taste")
    say(spicy, option_ids=["s2_spicy"])
    hero = current(spicy)["photos"][0]["ref"]
    chosen = say(spicy, asset_id=hero)
    skipped = say(spicy, status="skip")
    count = Answer.objects.filter(trip=trip).count()
    client = api(trip.owner)
    for ident in (chosen["answer_id"], skipped["answer_id"]):
        refused(send(client, trip, correction(trip, f"answer:{ident}")), 422)
    receipt = apply(trip, correction(trip, ref("answer", answer)))
    row = operations(trip).get(pk=receipt["operation_id"])
    assert row.original == label and row.replacement == REPLACEMENT
    answer.refresh_from_db()
    assert answer.text == "" and answer.option_ids == ["s1_taste"]
    assert Answer.objects.filter(trip=trip).count() == count
    raw = next(
        item
        for item in snapshot.project(trip)["document"]["raw_answers"]
        if item["ref"] == ref("answer", answer)
    )
    assert raw["original_text"] is None and raw["option_labels"] == [label]


@pytest.mark.parametrize("kind", ("claim", "memory"))
def test_typed_claim_and_memory_corrections(book, kind):
    trip = book.trip
    memory = book.remember(ORIGINAL)
    claim = knowledge.record_claim(
        trip,
        subject_ref="funnel:trip_context",
        scope_ref="funnel:trip_context",
        predicate="company",
        value="alone",
        certainty="stated",
        source_refs=memory.original_answer_refs,
        provenance_value=PROVENANCE,
    )
    target, field, old, value = (
        (ref("claim", claim), "value", claim.value, ["sister", "friend"])
        if kind == "claim"
        else (ref("memory", memory), "summary", memory.summary, "A corrected memory.")
    )
    invalid_values = ({}, None, ["valid", 4]) if kind == "claim" else (" ", 42, {})
    for invalid in invalid_values:
        refused(send(api(trip.owner), trip, correction(trip, target, field, invalid)), 422)
    first = apply(trip, correction(trip, target, field, value))
    row = operations(trip).get(pk=first["operation_id"])
    assert (row.target_ref, row.field, row.original, row.replacement) == (
        target,
        field,
        old,
        value,
    )
    assert material(snapshot.project(trip), target)[field] == value
    stored = claim if kind == "claim" else memory
    stored.refresh_from_db()
    assert getattr(stored, field) == old


def test_transitive_invalidation_keeps_history_and_l2(book):
    trip = book.trip
    root = original_answer(trip)
    unrelated = original_answer(trip, "Another original, still true.")
    source = ref("answer", root)
    other_source = ref("answer", unrelated)
    scope = ref("topic", book.topics[0])
    claim = knowledge.record_claim(
        trip,
        subject_ref=scope,
        scope_ref=scope,
        predicate="time",
        value="evening",
        certainty="stated",
        source_refs=[source],
        excerpt=ORIGINAL,
        provenance_value=PROVENANCE,
    )
    # The memory cites a DIFFERENT answer but depends on the claim.
    memory = knowledge.record_memory(
        trip,
        summary="A dependent summary.",
        answer_refs=[other_source],
        claims=[claim],
        topic_refs=[scope],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    memory_ref = ref("memory", memory)
    # This request depends only on the memory, not directly on the root or claim.
    sample = ComponentRequest.objects.filter(trip=trip, role="detail").first()
    assert sample is not None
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
        description="A dependent illustration.",
        visual_constraints=[],
        priority="normal",
        activation=None,
        dependencies=[],
        status="candidate",
        spec_version=sample.spec_version,
    )
    dependent = {ref("claim", claim), memory_ref, ref("request", request)}
    old = snapshot.materialize(trip)
    for ident in dependent | {source, other_source}:
        material({"document": old.document, "source_index": old.source_index}, ident)
    original_document = deepcopy(old.document)
    group = grouping.grouping_in_force(trip, grouping.versions_in_force())
    assert group is not None
    revision, generation = trip.current_revision, trip.corpus_generation
    jobs_before = set(Job.objects.filter(trip=trip).values_list("pk", flat=True))
    receipt = apply(trip, correction(trip, source))
    assert trip.current_revision == revision + 1
    assert trip.corpus_generation > generation
    assert dependent <= set(receipt["invalidation"]["affected_refs"])
    assert snapshot.current(trip) is None
    found = snapshot.project(trip)
    for ident in dependent:
        assert found["source_index"][ident]["status"] == "diagnostic"
    assert material(found, other_source)["original_text"] == unrelated.text
    assert grouping.grouping_in_force(trip, grouping.versions_in_force()).pk == group.pk
    assert Claim.objects.filter(pk=claim.pk).exists()
    assert Memory.objects.filter(pk=memory.pk).exists()
    assert ComponentRequest.objects.filter(pk=request.pk).exists()
    assert Answer.objects.get(pk=root.pk).text == ORIGINAL
    assert set(Job.objects.filter(trip=trip).values_list("pk", flat=True)) == jobs_before
    assert not Job.objects.filter(trip=trip, revision=revision, status="queued").exists()
    old.refresh_from_db()
    assert old.document == original_document
    new = snapshot.materialize(trip)
    assert new.version > old.version and new.digest != old.digest


def test_exclusion_and_hero_withdrawal_precedence(spicy):
    trip = spicy.trip
    say(spicy, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    hero = current(spicy)["photos"][0]["ref"]
    chosen = say(spicy, asset_id=hero)
    old_plan = planning.in_force(trip)
    assert old_plan is not None
    # Change the photographic input, then really regroup and replan.
    spicy.extend("blocks.png")
    spicy.group(spicy.topics_by_default())
    new_plan = spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    assert new_plan.pk != old_plan.pk
    assert hero in snapshot.project(trip)["document"]["protected_refs"]
    client = api(trip.owner)
    before = state(trip)
    refused(send(client, trip, flag(trip, hero, "exclude", True)), 409, "conflict")
    assert state(trip) == before

    apply(trip, flag(trip, hero, "protect", False))
    assert hero not in snapshot.project(trip)["document"]["protected_refs"]
    apply(trip, flag(trip, hero, "exclude", True))
    found = snapshot.project(trip)
    assert hero in found["document"]["excluded_refs"]
    assert found["source_index"][hero]["status"] == "diagnostic"
    assert Asset.objects.filter(pk=hero.split(":")[1], active=True).exists()
    assert Answer.objects.get(pk=chosen["answer_id"]).hero_ref == hero
    # Effective photographic input changed, unlike a text correction.
    assert grouping.grouping_in_force(trip, grouping.versions_in_force()) is None
    before = state(trip)
    refused(send(client, trip, flag(trip, hero, "protect", True)), 409, "conflict")
    assert state(trip) == before

    apply(trip, flag(trip, hero, "exclude", False))
    apply(trip, flag(trip, hero, "protect", True))
    found = snapshot.project(trip)
    assert hero in found["document"]["protected_refs"]
    assert hero not in found["document"]["excluded_refs"]

    # A new actual selection overrides the earlier withdrawal, without a
    # separate protect=true command. The new plan has not yet been walked.
    apply(trip, flag(trip, hero, "protect", False))
    assert hero not in snapshot.project(trip)["document"]["protected_refs"]
    spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    say(spicy, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    assert hero in {photo["ref"] for photo in current(spicy)["photos"]}
    later = say(spicy, asset_id=hero)
    assert later["answer_id"] != chosen["answer_id"]
    assert hero in snapshot.project(trip)["document"]["protected_refs"]


def test_context_photo_does_not_create_protection(book):
    trip = book.trip
    funnel = book.fixtured("pe-07.json")["funnels"][0]
    funnel["steps"][2]["variants"][0]["photo_context_only"] = True
    book.plan(funnel, active=["f01"])
    say(book, option_ids=["s1_taste"])
    say(book, option_ids=["s2_spicy"])
    shown = current(book)
    assert shown["kind"] == "context"
    photo = shown["photos"][0]["ref"]
    receipt = say(book, asset_id=photo)
    answer = Answer.objects.get(pk=receipt["answer_id"])
    assert answer.context_ref == photo and answer.hero_ref == ""
    assert photo not in snapshot.project(trip)["document"]["protected_refs"]
    apply(trip, flag(trip, photo, "exclude", True))
    assert photo in snapshot.project(trip)["document"]["excluded_refs"]
    assert Asset.objects.filter(pk=photo.split(":")[1], active=True).exists()


@pytest.mark.parametrize("same_key", (True, False), ids=("replay", "competing-key"))
def test_two_corrections_share_the_trip_lock(trip, same_key):
    answer = original_answer(trip)
    body = correction(trip, ref("answer", answer))
    # Resolve before starting threads, so the missing endpoint is an explicit RED.
    resolve(f"/api/v1/trips/{trip.pk}/corrections")
    before = state(trip)
    key = new_key()
    keys = [key, key if same_key else new_key()]
    attempted = [Event(), Event()]
    receipt_written = Event()
    release = Event()
    pids = {}
    table = type(trip)._meta.db_table.upper()
    receipt_table = ApiRequest._meta.db_table.upper()

    def attempt(number):
        client = api(trip.owner)

        def observe(execute, sql, params, many, context):
            statement = sql.upper()
            # Django's request signals can close the connection used for
            # login or the CSRF GET. Identify the backend of the actual
            # locking statement, not an earlier connection in this thread.
            if table in statement and "FOR UPDATE" in statement and not attempted[number].is_set():
                pids[number] = context["connection"].connection.info.backend_pid
                attempted[number].set()
            result = execute(sql, params, many, context)
            if (
                number == 0
                and statement.lstrip().startswith("INSERT INTO")
                and receipt_table in statement
            ):
                assert context["connection"].connection.info.backend_pid == pids[0]
                assert context["connection"].in_atomic_block
                # Pause after the actual receipt INSERT, before the service
                # commits. All correction writes must still be invisible.
                receipt_written.set()
                assert release.wait(30), "the test did not release the correction writer"
            return result

        with connection.execute_wrapper(observe):
            return send(client, trip, body, key=keys[number])

    threads = []
    try:
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            holder = backend_pid()
            threads.append(in_background(lambda: attempt(0)))
            assert attempted[0].wait(10), "the first correction never reached the trip lock"
            wait_for_blocked(pids[0], holder)
            assert state(trip) == before
        # The first request now owns the lock. Start the second only after
        # the receipt write, so there is exactly one possible blocker. Two
        # simultaneous waiters could instead block one another in the queue.
        assert receipt_written.wait(10), "the correction never wrote its receipt"
        assert_trip_locked(trip)
        threads.append(in_background(lambda: attempt(1)))
        assert attempted[1].wait(10), "the second correction never reached the trip lock"
        wait_for_blocked(pids[1], pids[0])
        assert state(trip) == before
    finally:
        release.set()
        for thread in threads:
            thread.join(10)
    assert len(threads) == 2 and not any(thread.is_alive() for thread in threads)
    outcomes = [thread.outcome for thread in threads]
    assert not any(isinstance(outcome, Exception) for outcome in outcomes), outcomes
    if same_key:
        first, second = [accepted(outcome) for outcome in outcomes]
        assert first == second
        assert sum(outcome.get("Idempotency-Key-Replayed") == "true" for outcome in outcomes) == 1
    else:
        assert sorted(outcome.status_code for outcome in outcomes) == [200, 409]
        loser = next(outcome for outcome in outcomes if outcome.status_code == 409)
        refused(loser, 409, "conflict")
    after = state(trip)
    assert after[0] == before[0] + 1
    assert after[1] > before[1]
    assert after[2:] == tuple(value + 1 for value in before[2:])


@pytest.mark.parametrize("value, first", [("\v\f", "U+000B"), ("\u202e\x00", "U+202E")])
def test_correction_names_first_prohibited_character(trip, value, first):
    answer = original_answer(trip)
    before = state(trip)
    body = correction(trip, ref("answer", answer), value=value)
    refusal = refused(send(api(trip.owner), trip, body), 422, "invalid_input")
    assert first in json.dumps(refusal, ensure_ascii=False)
    assert state(trip) == before


@pytest.mark.parametrize("operation", ("correct", "exclude", "protect"))
@pytest.mark.parametrize("foreign", (False, True), ids=("dangling", "other-trip"))
def test_all_operations_validate_target_dependencies(book, operation, foreign):
    trip = book.trip
    memory = book.remember("An original in this trip.")
    other = trips.create_trip(trip.owner, language="ru", consent=True)
    missing = (
        ref("answer", original_answer(other, "Not of this trip."))
        if foreign
        else f"answer:{uuid.uuid4()}"
    )
    Memory.objects.filter(pk=memory.pk).update(original_answer_refs=[missing])
    target = ref("memory", memory)
    body = (
        correction(trip, target, "summary", "Corrected summary.")
        if operation == "correct"
        else flag(trip, target, operation, True)
    )
    before = state(trip)
    refused(send(api(trip.owner), trip, body), 422)
    assert state(trip) == before
