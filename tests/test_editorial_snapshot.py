"""The complete snapshot a plan of L5 is built from (PR-15):
``editorial.snapshot`` -- what the corpus of a trip hands over, what it names
besides, and what it refuses to put in front of a model.

The trip is real (``tests.test_interview_kit``): its photos uploaded,
analysed and grouped by the real jobs of L1 and L2, its plan applied from the
synthetic fixtures of the handoff, its answers given through the interview
itself, its claim and its memory written the way L3 and L4 write them. The
request rows are the tests' own stand-ins for the producers (PR-19 owns their
lifecycle). The trip context is never shown by the interview on this lane
(the test that splits its answers writes the display rows by hand, as the
later pull request that shows it will store them). No model is called.
"""

import hashlib
import json
import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests import l4 as mine
from tests.l3 import PROVENANCE
from tests.test_interview_kit import Book, new_key
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import services as interview
from travelbook.catalog.models import ComponentRequest, RequestStatus
from travelbook.core import storage
from travelbook.core.errors import ApiError
from travelbook.editorial import snapshot
from travelbook.interview.models import Answer, Interaction, Session
from travelbook.knowledge import analysis, corrections
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import (
    Funnel,
    Memory,
    ObjectCandidate,
    PhotoAnalysis,
    Plan,
    Stage,
    Variant,
)
from travelbook.trips import services as trips
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

KEY = "a" * 64
PHRASE = "a passphrase chosen for a test account"


@pytest.fixture
def book(trip):
    """The trip of the kit, with the plan of ``pe-07`` in force."""
    planned = Book(trip).begin()
    planned.plan(planned.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return planned


@pytest.fixture
def fresh(trip):
    """The trip of the kit with no plan yet: what the tests apply is the first
    plan, and is written as the model answered it."""
    return Book(trip).begin()


@pytest.fixture
def walked(book):
    """The trip of ``pe-07``, answered as a person would, and with the memory
    the example keeps: real photos, real answers, a real claim, a real
    memory."""
    mine.walk(book)
    mine.remember(book)
    return book


def story_of(book, text="Мы писали друг другу каждый вечер") -> str:
    kept = interview.story(book.trip, text=text, idempotency_key=new_key())
    return f"answer:{kept['answer_id']}"


def memory_of(book, answer_ref: str, **given) -> Memory:
    memory = knowledge.record_memory(
        book.trip,
        summary=given.pop("summary", "Дорога домой"),
        answer_refs=[answer_ref],
        claims=[],
        topic_refs=[book.aliases["topic:food"]],
        event_asset_ids=given.pop("event_asset_ids", []),
        context_asset_ids=given.pop("context_asset_ids", []),
        visual_constraints=given.pop("visual_constraints", []),
        priority="normal",
        provenance_value=PROVENANCE,
    )
    book.aliases.setdefault("memory:m01", str(knowledge_refs.memory_ref(memory)))
    return memory


def correct(book_or_trip, target_ref: str, text="На самом деле мы уехали утром") -> dict:
    return corrections.create(
        getattr(book_or_trip, "trip", book_or_trip),
        action="correct",
        target_ref=target_ref,
        text=text,
        idempotency_key=new_key(),
        request_hash=KEY,
    )


def request_of(trip, *, subject_ref, scope_ref, source_refs, status="candidate"):
    """A request as a producer stands it (PR-19 owns the lifecycle; here the
    test writes the rows the snapshot must tell apart)."""
    return ComponentRequest.objects.create(
        trip=trip,
        revision=trip.revisions.get(number=trip.current_revision),
        producer="L4",
        type="V08",
        role="scene",
        subject_ref=subject_ref,
        scope_ref=scope_ref,
        source_refs=source_refs,
        payload={"description": "Сцена вокзала"},
        visual_constraints=[],
        dependencies=[],
        allowed_representation="",
        status=status,
        spec_version="1.0",
        priority="normal",
        description="Вокзал ночью",
    )


def raw_row(built, ref: str) -> dict:
    return next(row for row in built.document["raw_answers"] if row["id"] == ref)


# --- The corpus as a whole --------------------------------------------------------


def test_the_corpus_of_a_walked_trip_is_whole(walked):
    book = walked
    memory = Memory.objects.get(trip=book.trip)
    knowledge.merge_memory(  # the photos of the episode: one event, one context (SN13)
        book.trip,
        memory,
        answer_refs=memory.original_answer_refs,
        claims=[],
        topic_refs=list(memory.topic_refs),
        event_asset_ids=[book.uploads[0]],
        context_asset_ids=[book.uploads[1]],
        provenance_value=PROVENANCE,
    )
    built = snapshot.build(book.trip)
    document = built.document
    assert document["trip_id"] == str(book.trip.id)
    assert document["revision"] == book.trip.current_revision
    assert document["language"] == "ru"
    assert document["document_version"] == snapshot.DOCUMENT_VERSION
    assert len(document["input_hash"]) == 64

    assets = {f"asset:{row.id}" for row in trips.assets_ready(book.trip)}
    assert {row["asset_id"] for row in document["photo_descriptions"]} == assets
    held = {row["asset_id"]: row for row in document["photo_descriptions"]}
    descriptions = analysis.accepted_in_force(book.trip, analysis.versions_in_force())
    for ref, row in held.items():
        assert row["description"] == (descriptions[ref].description if ref in descriptions else "")

    stored = list(Answer.objects.filter(trip=book.trip).order_by("created_at", "pk"))
    rows = document["raw_answers"]
    assert [row["id"] for row in rows] == [f"answer:{row.id}" for row in stored]
    for row, record in zip(rows, stored, strict=True):
        assert row["text"] == record.original()
        assert row["kind"] == record.kind and row["status"] == record.status
    assert document["trip_context"] == []

    counts = document["coverage"]["counts"]
    assert counts["assets"] == len(assets)
    assert counts["answers"] == len(stored)
    assert counts["topics"] == len(document["topics"])
    assert document["coverage"]["diagnostics"] == []

    memory = Memory.objects.get(trip=book.trip)
    row = document["memories"][0]
    assert row["id"] == str(knowledge_refs.memory_ref(memory))
    assert row["summary"] == "Дорога домой"
    # The photos of the episode, as the memory keeps them (SN13).
    assert row["event_asset_refs"] == [book.uploads[0]]
    assert row["context_asset_refs"] == [book.uploads[1]]
    assert row["original_answer_refs"] == memory.original_answer_refs  # the store's index (SN10)
    assert row["original_answer_refs"]

    claim = mine.the_claim(book.trip)
    claim_id = str(knowledge_refs.claim_ref(claim))
    claim_row = next(row for row in document["claims"] if row["id"] == claim_id)
    assert claim_row["predicate"] == "sensory"
    assert claim_row["status"] == "user_confirmed"
    assert claim_row["source_refs"] == claim.source_refs  # the store's index (SN10)
    assert claim_row["source_refs"]

    topic_row = document["topics"][0]
    assert topic_row["photos"]  # the photos of the topic, as the grouping put them


def test_the_same_corpus_builds_the_same_document(walked):
    first = snapshot.build(walked.trip)
    second = snapshot.build(walked.trip)
    assert first.document == second.document
    assert first.hash == second.hash


def test_a_snapshot_is_built_for_the_revision_the_trip_stands_in(book):
    with pytest.raises(ApiError) as caught:
        snapshot.build(book.trip, revision=1)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)


def test_a_stale_instance_of_the_trip_builds_nothing(book):
    """The builder trusts no instance it is given: one that the store left
    behind is 409, so that no stamp of an old revision rides on a corpus of a
    newer one (SN7)."""
    from travelbook.trips.models import Trip

    held = Trip.objects.get(pk=book.trip.pk)
    corrections.create(  # the store moves on: the trip's next revision
        book.trip,
        action="protect",
        target_ref=book.uploads[0],
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    with pytest.raises(ApiError) as caught:
        snapshot.build(held)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)


def test_a_deleted_trip_builds_nothing(book):
    """A trip that is gone is 409, like one that moved on (SN7)."""
    from django.utils import timezone as django_timezone

    from travelbook.trips.models import Trip

    Trip.objects.filter(pk=book.trip.pk).update(active=False, deleted_at=django_timezone.now())
    with pytest.raises(ApiError) as caught:
        snapshot.build(book.trip)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)


@pytest.mark.django_db(transaction=True)
def test_a_write_that_takes_the_trips_row_waits_for_the_build(monkeypatch):
    """The builder reads one corpus: the row of the trip is locked for the
    whole build, so a write that takes the row waits until the build is done
    (Q7). The reads are isolated -- nothing between them can move the trip."""
    import threading

    from django.contrib.auth import get_user_model
    from django.db import OperationalError, transaction

    from travelbook.interview import reading as interview_reading
    from travelbook.trips.models import Trip

    maria = get_user_model().objects.create_user("builder", password=PHRASE)
    trip = trips.create_trip(maria, language="ru", consent=True)
    inside = threading.Event()
    release = threading.Event()
    real_answers = interview_reading.answers_of

    def gated(other_trip):
        inside.set()
        release.wait(timeout=30)
        return real_answers(other_trip)

    monkeypatch.setattr(interview_reading, "answers_of", gated)
    built = {}

    def work():
        try:
            built["document"] = snapshot.build(trip)
        finally:
            connection.close()  # the thread holds a connection of its own

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert inside.wait(30), "the build never reached its reads"
        # A write that takes the row of the trip waits: the build holds the
        # lock while it reads. The timeout stands for this transaction alone
        # (SET LOCAL): the connection of the session keeps none for the tests
        # that run after this one (L4).
        waited = False
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout TO '300ms'")
                Trip.objects.select_for_update().get(pk=trip.pk)
        except OperationalError:
            waited = True
        assert waited, "the write did not wait for the build"
    finally:
        release.set()
        worker.join(60)
    assert not worker.is_alive()
    assert "document" in built
    with transaction.atomic():  # free once the build is done
        Trip.objects.select_for_update().get(pk=trip.pk)


# --- What the person's commands change ----------------------------------------------


def test_the_original_is_kept_and_the_correction_rides_alongside(walked):
    book = walked
    before = snapshot.build(book.trip)
    cue = next(
        f"answer:{row.id}" for row in Answer.objects.filter(trip=book.trip, text=mine.CUE_TEXT)
    )
    built = snapshot.build(book.trip)
    assert raw_row(built, cue)["text"] == mine.CUE_TEXT
    assert raw_row(built, cue)["correction"] is None

    correct(book, cue, "Свет на воде был другим")
    after = snapshot.build(book.trip)
    assert after.hash != before.hash  # the corpus changed, and the stamp says so
    row = raw_row(after, cue)
    assert row["text"] == mine.CUE_TEXT  # the original, exactly as it was stored
    assert row["correction"]["text"] == "Свет на воде был другим"
    assert row["correction"]["action"] == "correct"


def test_a_hero_is_protected_until_the_person_withdraws_it(walked):
    book = walked
    hero = next(row.hero_ref for row in Answer.objects.filter(trip=book.trip) if row.hero_ref)
    built = snapshot.build(book.trip)
    assert hero in built.document["protected_refs"]

    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=hero,
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    assert hero not in snapshot.build(book.trip).document["protected_refs"]

    memory = Memory.objects.get(trip=book.trip)
    ref = str(knowledge_refs.memory_ref(memory))
    corrections.create(
        book.trip,
        action="protect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    assert ref in snapshot.build(book.trip).document["protected_refs"]

    corrections.create(
        book.trip,
        action="exclude",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    document = snapshot.build(book.trip).document
    assert ref in document["excluded_refs"]
    assert ref not in document["protected_refs"]  # an exclusion stands over a protection
    assert ref in {row["id"] for row in document["memories"]}  # excluded, not erased


def test_a_hero_chosen_after_the_withdrawal_of_it_stands_protected(book):
    """The person's later word wins (SN12, SN13): a photo whose protection was
    withdrawn is a hero again when the person chooses it after the withdrawal
    (AC13)."""
    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=book.uploads[0],
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    mine.walk(book)  # the choosing comes after the withdrawal
    hero = next(row.hero_ref for row in Answer.objects.filter(trip=book.trip) if row.hero_ref)
    assert hero == book.uploads[0]  # the funnel shows the first photo first
    assert hero in snapshot.build(book.trip).document["protected_refs"]


def test_what_a_command_took_out_of_force_is_named(walked):
    """A memory the command took out of force is named with its reason (Q2):
    what the command was -- its action and its target."""
    book = walked
    memory = Memory.objects.get(trip=book.trip)
    ref = str(knowledge_refs.memory_ref(memory))
    answer_ref = memory.original_answer_refs[0]
    correct(book, answer_ref)
    document = snapshot.build(book.trip).document
    assert ref not in {row["id"] for row in document["memories"]}
    named = {"code": "out_of_force", "ref": ref, "detail": f"correct {answer_ref}"}
    assert named in document["coverage"]["diagnostics"]


def test_what_the_commands_say_is_read_for_the_revision_of_the_trip(walked):
    book = walked
    built = snapshot.build(book.trip)
    again = snapshot.build(book.trip, revision=book.trip.current_revision)
    assert again.document == built.document


# --- Whose corpus it is ----------------------------------------------------------------


def test_the_snapshot_of_one_trip_holds_nothing_of_another(trip):
    mine_trip = Book(trip).begin()
    answer_ref = story_of(mine_trip, "Чужая история")
    memory_of(mine_trip, answer_ref, summary="Чужая дорога")
    other = Book(trips.create_trip(trip.owner, language="ru", consent=True)).begin()
    other_story = story_of(other, "Своя история")

    built = snapshot.build(other.trip)
    text = json.dumps(built.document, ensure_ascii=False)
    assert built.document["trip_id"] == str(other.trip.id)
    assert answer_ref not in text
    assert "Чужая дорога" not in text
    assert other_story in text
    assert {row["id"] for row in built.document["raw_answers"]} == {other_story}


def test_a_photo_without_an_accepted_analysis_is_named(book):
    added = book.add_photos("blocks.png")  # added, and not analysed
    document = snapshot.build(book.trip).document
    row = next(row for row in document["photo_descriptions"] if row["asset_id"] == added[0])
    assert row["description"] == ""
    assert {"code": "unanalyzed", "ref": added[0], "detail": None} in document["coverage"][
        "diagnostics"
    ]


def test_an_excluded_claim_is_in_excluded_refs_and_named_by_no_diagnostic(fresh):
    """A claim the person excluded stands in the corpus and stands out of the
    book: it is named among the excluded references, like a memory is, and no
    diagnostic says of it what is not true (SN1)."""
    book = fresh
    answer_ref = story_of(book)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    ref = str(knowledge_refs.claim_ref(claim))
    corrections.create(
        book.trip,
        action="exclude",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    document = snapshot.build(book.trip).document
    assert ref in document["excluded_refs"]
    assert document["coverage"]["diagnostics"] == []
    assert ref in {row["id"] for row in document["claims"]}


# --- What is sent, and what is not ---------------------------------------------------


def test_no_private_shape_reaches_the_model_and_own_words_are_exempt(fresh):
    book = fresh
    key = storage.new_key(book.trip.id, "original", "jpg")
    answer_ref = story_of(book, "Мы делились снимками по https://пример.рф каждый вечер")
    memory = memory_of(
        book,
        answer_ref,
        summary=f"Один файл остался: {key}",
        visual_constraints=[f"кадр тот же: {key}"],
    )
    held = analysis.accepted_in_force(book.trip, analysis.versions_in_force())
    first_analysis = next(iter(held.values()))
    ObjectCandidate.objects.create(
        trip=book.trip,
        revision=book.trip.revisions.get(number=book.trip.current_revision),
        asset_ref=book.uploads[0],
        label="подробнее на https://files.example.com/street",
        attributes=[],
        certainty="visible",
        analysis=first_analysis,
    )
    built = snapshot.build(book.trip)
    document = built.document
    text = json.dumps(document, ensure_ascii=False)
    assert key not in text  # the grammar of the private storage, nowhere
    assert "files.example.com" not in text
    memory_row = document["memories"][0]
    assert memory_row["summary"] == ""
    assert memory_row["visual_constraints"] == [""]
    photo_row = next(
        row for row in document["photo_descriptions"] if row["asset_id"] == book.uploads[0]
    )
    emptied = [row for row in photo_row["objects"] if row["label"] == ""]
    assert len(emptied) == 1  # the label that carried the address, and no other
    own = next(row for row in document["raw_answers"] if row["id"] == answer_ref)
    assert own["text"] == "Мы делились снимками по https://пример.рф каждый вечер"
    codes = {(item["code"], item["ref"]) for item in document["coverage"]["diagnostics"]}
    assert ("storage_key", str(knowledge_refs.memory_ref(memory))) in codes
    assert ("address", emptied[0]["id"]) in codes


def test_an_address_is_named_in_the_shapes_the_web_writes_it(fresh):
    """A bare host, a mailbox, and an address glued to a word of the person's
    language are addresses all the same; the name of a file of the trip is
    not (SN11)."""
    book = fresh
    answer_ref = story_of(book, "Мы жили у моря и писали друг другу.")
    memory = memory_of(
        book,
        answer_ref,
        summary="Пример: пример.рф и сайтhttps://files.example.com/photo, снимок.jpeg",
        visual_constraints=["писали на info@example.com"],
    )
    built = snapshot.build(book.trip)
    row = built.document["memories"][0]
    assert row["summary"] == ""  # the host, the glued address: emptied
    assert row["visual_constraints"] == [""]  # the mailbox: emptied
    ref = str(knowledge_refs.memory_ref(memory))
    codes = {
        (item["code"], item["ref"], item["detail"])
        for item in built.document["coverage"]["diagnostics"]
    }
    assert ("address", ref, "summary") in codes
    assert ("address", ref, "visual_constraints[0]") in codes


def test_a_private_shape_inside_an_object_is_walked_item_by_item():
    """An object in a scanned field keeps its shape, and every text in it is
    scanned: an object is never passed as it is (SN11)."""
    key = storage.new_key(uuid.uuid4(), "original", "jpg")
    placed = snapshot._Placed([])
    carried = placed.scan({"город": key, "свет": "тихий"}, "memory:1", "payload")
    assert carried == {"город": "", "свет": "тихий"}
    assert placed.items == [{"code": "storage_key", "ref": "memory:1", "detail": "payload.город"}]


def test_an_address_is_emptied_in_every_shape_alone():
    """Each address shape alone empties the text and is named (Q10): a URL, a
    host the web names itself, a bare host, a Cyrillic host, a mailbox, a URL
    glued to a word of the person's language, and a port, a path or a query
    after a dotted name."""
    placed = snapshot._Placed([])
    shapes = (
        "https://files.example.com/street",
        "www.example.com",
        "files.example.com",
        "пример.рф",
        "info@example.com",
        "сайтhttps://files.example.com/photo",
        "files.example.com:8080",
        "files.example.com/path?q=1",
    )
    for shape in shapes:
        assert placed.scan(shape, "memory:1", "summary") == "", shape
    assert placed.items == [
        {"code": "address", "ref": "memory:1", "detail": "summary"} for _ in shapes
    ]


def test_a_file_a_title_a_number_and_a_name_are_no_address():
    """A file name, a name with a title before the dot, a number, and a name
    whose last label begins with the capital are no address (Q10): the text
    passes as it was written."""
    placed = snapshot._Placed([])
    kept = ("config.py", "Node.js", "Mr.Smith", "1.2.3", "и т.д.", "видео.mp4", "St.Gallen")
    for text in kept:
        assert placed.scan(text, "memory:1", "summary") == text, text
    assert placed.items == []


def test_a_key_in_a_dict_key_is_emptied():
    """A key of the private storage that rides as the key of a dict is emptied
    and named, like a value is (Q10) -- named by the place it rode in on, and
    never by itself: the key must not reach the model through the diagnostic
    (W4)."""
    key = storage.new_key(uuid.uuid4(), "original", "jpg")
    placed = snapshot._Placed([])
    carried = placed.scan({"город": {key: "тихий"}}, "memory:1", "payload")
    assert carried == {"город": {"": "тихий"}}
    assert placed.items == [
        {"code": "storage_key", "ref": "memory:1", "detail": "payload.город[key 0]"}
    ]


def test_the_key_shape_is_the_storages_own():
    """The scanner's grammar of a key is the storage's own (SN11): every key
    the storage makes, of every category and every form, is found by it."""
    owner = uuid.uuid4()
    for category in sorted(storage.CATEGORIES):
        for suffix in sorted(storage.SUFFIX_TYPES):
            key = storage.new_key(owner, category, suffix)
            storage.parse_key(key)  # the storage holds the key to be its own
            assert snapshot._KEY_SHAPE.search(key) is not None, key


def test_a_label_of_a_choice_is_scanned_like_the_plans_text(book):
    """A choice without typed words carries the labels the plan showed: the
    plan's text, scanned like every other text. The exemption from the scan is
    the person's own words alone (SN4)."""
    key = storage.new_key(book.trip.id, "original", "jpg")
    plan = Plan.objects.filter(trip=book.trip, status="accepted").order_by("-created_at").first()
    funnel = Funnel.objects.create(
        trip=book.trip,
        revision=book.trip.revisions.get(number=book.trip.current_revision),
        plan=plan,
        local_id="choice",
        scope_kind="topic",
        scope_ref=book.aliases["topic:food"],
        title="О еде",
        information_goal="Что ели",
        position=1,
    )
    stage = Stage.objects.create(
        trip=book.trip, revision=funnel.revision, funnel=funnel, stage=1, question=""
    )
    variant = Variant.objects.create(
        trip=book.trip,
        revision=funnel.revision,
        funnel=funnel,
        stage=stage,
        position=0,
        local_id="choice_v1",
        guard_option_ids=[],
        kind="single",
        question="Где ели?",
        options=[{"id": "opt1", "label": f"Дома: {key}", "status": "answered"}],
        photo_ids=[],
        photo_context_only=False,
        next_stage=None,
    )
    prompt = Interaction.objects.create(
        session=Session.objects.create(trip=book.trip),
        trip=book.trip,
        revision=funnel.revision,
        funnel=funnel,
        stage=stage,
        variant=variant,
        question_version=1,
        digest="c" * 64,
        shown={"options": [{"id": "opt1", "label": f"Дома: {key}"}]},
        pending=False,
    )
    answer = Answer.objects.create(
        session=prompt.session,
        trip=book.trip,
        revision=funnel.revision,
        interaction=prompt,
        kind="question",
        status="answered",
        option_ids=["opt1"],
        hero_ref="",
        text="",
        topic_ref="",
        memory_ref="",
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    built = snapshot.build(book.trip)
    row = raw_row(built, f"answer:{answer.id}")
    assert row["text"] == ""  # the label carried a key: emptied
    assert {
        "code": "storage_key",
        "ref": f"answer:{answer.id}",
        "detail": "text",
    } in built.document["coverage"]["diagnostics"]


# --- What can still be chosen --------------------------------------------------------


def test_only_requests_that_can_still_be_chosen_are_included(fresh):
    book = fresh
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    chosen = request_of(
        book.trip,
        subject_ref=str(knowledge_refs.memory_ref(memory)),
        scope_ref=book.aliases["topic:food"],
        source_refs=[answer_ref],
        status=RequestStatus.CANDIDATE,
    )
    approved = request_of(
        book.trip,
        subject_ref=book.uploads[0],
        scope_ref=book.aliases["topic:food"],
        source_refs=[answer_ref],
        status=RequestStatus.APPROVED,
    )
    produced = request_of(
        book.trip,
        subject_ref=book.uploads[1],
        scope_ref=book.aliases["topic:street"],
        source_refs=[book.uploads[1]],
        status=RequestStatus.QUEUED,
    )
    document = snapshot.build(book.trip).document
    ids = {row["id"] for row in document["available_component_requests"]}
    # The grouping made its own requests for the photos (L2); they can still
    # be chosen, and stand beside the ones the test wrote.
    assert str(knowledge.ref_of(chosen)) in ids
    assert str(knowledge.ref_of(approved)) in ids
    assert str(knowledge.ref_of(produced)) not in ids
    assert {
        "code": "not_selectable",
        "ref": str(knowledge.ref_of(produced)),
        "detail": "queued",
    } in document["coverage"]["diagnostics"]


# --- The trip context ----------------------------------------------------------------


def displayed_context(book, text):
    """The display of the trip context, written as the display that shows it
    will store it (the interview of this lane shows the displayed funnels
    alone): a funnel under the reserved scope, one stage, one prompt, and the
    answer the person gave it."""
    plan = Plan.objects.filter(trip=book.trip, status="accepted").order_by("-created_at").first()
    context = Funnel.objects.create(
        trip=book.trip,
        revision=book.trip.revisions.get(number=book.trip.current_revision),
        plan=plan,
        local_id="ctx",
        scope_kind="trip",
        scope_ref="funnel:trip_context",
        title="О поездке",
        information_goal="Каким было начало",
        position=0,
    )
    stage = Stage.objects.create(
        trip=book.trip, revision=context.revision, funnel=context, stage=1, question=""
    )
    variant = Variant.objects.create(
        trip=book.trip,
        revision=context.revision,
        funnel=context,
        stage=stage,
        position=0,
        local_id="ctx_v1",
        guard_option_ids=[],
        kind="cue",
        question="Одной фразой о самой дороге?",
        options=[],
        photo_ids=[],
        photo_context_only=False,
        next_stage=None,
    )
    prompt = Interaction.objects.create(
        session=Session.objects.get(trip=book.trip),
        trip=book.trip,
        revision=context.revision,
        funnel=context,
        stage=stage,
        variant=variant,
        question_version=1,
        digest="b" * 64,
        shown={"options": []},
        pending=False,
    )
    return Answer.objects.create(
        session=prompt.session,
        trip=book.trip,
        revision=context.revision,
        interaction=prompt,
        kind="question",
        status="answered",
        option_ids=[],
        hero_ref="",
        text=text,
        topic_ref="",
        memory_ref="",
        idempotency_key=new_key(),
        request_hash=KEY,
    )


def test_answers_of_the_trip_context_stand_apart(walked):
    book = walked
    displayed_context(book, "Дорога была тихой")
    document = snapshot.build(book.trip).document
    assert [row["text"] for row in document["trip_context"]] == ["Дорога была тихой"]
    assert all(row["funnel"] == "ctx" for row in document["trip_context"])
    assert "Дорога была тихой" not in [row["text"] for row in document["raw_answers"]]


def test_a_corrected_claim_that_later_left_force_is_named(book):
    """A claim the person corrected that later left the corpus stands in no
    section, and is named among the diagnostics: every id of the corpus is in
    the document or named by one (SN13)."""
    answer_ref = story_of(book)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    ref = str(knowledge_refs.claim_ref(claim))
    correct(book, ref, text="Не кислое, а горькое")
    claim.status = "retracted"  # the claim leaves force after the correction
    claim.save()
    document = snapshot.build(book.trip).document
    assert ref not in {row["id"] for row in document["claims"]}
    assert {"code": "not_active", "ref": ref, "detail": "corrected"} in document["coverage"][
        "diagnostics"
    ]


# --- What it costs -------------------------------------------------------------------


def test_the_queries_do_not_grow_with_the_photos(trip):
    """The corpus of two hundred photos is read per kind, once for the kind:
    the count of queries is bounded, whatever the photos number. Every kind
    the corpus holds is grown here, photos included (SN13)."""
    book = Book(trip).begin()
    answer_ref = story_of(book)
    memory_of(book, answer_ref)
    mine.remember(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[other_ref],
        provenance_value=PROVENANCE,
    )
    memory_of(
        book,
        other_ref,
        summary="Уличные обеды",
        event_asset_ids=[book.uploads[0]],
        context_asset_ids=[book.uploads[1]],
    )
    request_of(
        book.trip,
        subject_ref=book.uploads[0],
        scope_ref=book.aliases["topic:food"],
        source_refs=[other_ref],
        status=RequestStatus.CANDIDATE,
    )
    request_of(
        book.trip,
        subject_ref=book.uploads[1],
        scope_ref=book.aliases["topic:street"],
        source_refs=[book.uploads[1]],
        status=RequestStatus.QUEUED,
    )
    corrections.create(  # a command of the person among the corpus
        book.trip,
        action="protect",
        target_ref=book.uploads[0],
        idempotency_key=new_key(),
        request_hash=KEY,
    )
    versions = analysis.versions_in_force()
    revision = book.trip.revisions.get(number=book.trip.current_revision)
    more = []
    for index in range(198):
        more.append(
            Asset(
                trip=book.trip,
                revision=revision,
                ordinal=len(book.uploads) + 1 + index,
                name=f"photo-{index}.jpg",
                status="ready",
                active=True,
                original_key=storage.new_key(book.trip.id, "original", "jpg"),
                proxy_key=storage.new_key(book.trip.id, "proxy", "jpg"),
                thumbnail_key=storage.new_key(book.trip.id, "thumbnail", "jpg"),
                width=10,
                height=10,
                byte_size=100,
                content_hash=hashlib.sha256(f"photo-{index}".encode()).hexdigest(),
                format="jpeg",
            )
        )
    made = Asset.objects.bulk_create(more)
    PhotoAnalysis.objects.bulk_create(
        PhotoAnalysis(
            trip=book.trip,
            revision=revision,
            asset_ref=f"asset:{row.id}",
            content_hash=row.content_hash,
            status="accepted",
            description=f"Снимок {row.name}",
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            input_hash=KEY,
            model_call_id=uuid.uuid4(),
        )
        for row in made
    )
    with CaptureQueriesContext(connection) as found:
        snapshot.build(book.trip)
    assert len(made) == 198
    # Measured: 13 — one per kind (the row of the trip read again (SN7), the
    # photos, the analyses, the observations, the objects, the topics with
    # their members, the answers, the claims, the memories with their claims,
    # the requests, the commands), whatever the photos number. One more is
    # allowed before this fails.
    assert len(found.captured_queries) <= 14, [q["sql"][:60] for q in found.captured_queries]


# --- What L5 may ask for ---------------------------------------------------------------


def test_the_capabilities_are_the_contract_of_the_plan():
    assert snapshot.capacity_bands() == ("micro", "short", "medium", "long")
    found = snapshot.capabilities()
    assert found["text_types"] == tuple(f"T{number:02d}" for number in range(1, 11))
    assert "hero" in found["text_roles"]
    assert set(found["unit_kinds"]) == {"opening", "topic", "episode", "episode_group", "closing"}


def test_the_document_carries_the_capabilities(fresh):
    document = snapshot.build(fresh.trip).document
    assert document["component_capabilities"] == {
        name: list(roles) for name, roles in snapshot.capabilities().items()
    }
    # The bands of capacity at the top level, where the contract of the
    # snapshot names them (spec/03; SN5) -- and there alone (Q13): the
    # capabilities do not repeat them.
    assert document["text_capacity_bands"] == list(snapshot.capacity_bands())
    assert set(snapshot.capabilities()) == {"unit_kinds", "text_types", "text_roles"}
