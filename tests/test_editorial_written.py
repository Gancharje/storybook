"""The manuscript of a trip as it is stored, superseded, refused and read,
and the job that writes it.

The plan, the snapshot and the writing outputs are the synthetic ones of
``test_editorial_write.py`` and the handoff's own example: nobody's memories,
and not the output of a live model. The photos, answers, topics and visual
requests of the snapshot exist through the resolvers a test registers; a
memory, a claim and the object of a claim are made as real records. The
handler runs through the runner's own entry (``tasks.run``, PR-05) on a real
row of the jobs app; the completer is a stand-in, as it is in every test of
a layer -- the gateway (PR-06) is real and is never called live here; and
the builder of the snapshot is still an argument of the handler, for PR-15
does not exist yet.
"""

import hashlib
import json
import threading
import uuid
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models import RestrictedError
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests import handoff
from tests import test_jobs_support as support
from tests.test_editorial_write_input import (
    PROMPTS,
    brief_of_fixture,
    fixture,
    mutated,
    story_admits,
)
from travelbook.catalog import services as catalog
from travelbook.catalog.models import Component, ComponentRequest, Origin
from travelbook.contracts.problems import refusal
from travelbook.contracts.quotes import normalize
from travelbook.core import refs as core_refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Target, Verdict
from travelbook.editorial import manuscript, services, write_handlers, writing
from travelbook.editorial.assembly import build_input
from travelbook.editorial.models import (
    EditorialPlan,
    Manuscript,
    ManuscriptBlock,
    NarrativeText,
    NarrativeUnit,
)
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.write_handlers import write_handler
from travelbook.editorial.writing import _NEXT_SEPARATOR as SEPARATOR
from travelbook.editorial.writing import build_write_input, prompt_version
from travelbook.gateway.interface import Answer
from travelbook.jobs import runner as jobs_runner
from travelbook.jobs import services as jobs_services
from travelbook.jobs import tasks
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips_services
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

CALL = uuid.UUID("6b2c7d1e-8f4a-4e3b-9c2d-1a0b9e8f7a02")
PHRASE = "a passphrase chosen for a test account"
L1 = {"producer": "L1"}
L4 = {"producer": "L4"}
TITLE = "Не только еда"
STORY = "Запомнилось предложение продавца: мне предложили самому приготовить блинчик."
NOTE = "Не все блюда пришлись по вкусу: некоторые показались слишком острыми."


def codes(problems) -> list[tuple[str, str]]:
    """``(place, code)`` of each problem, as a validator read it or as an
    error tells it."""
    return [
        (problem["path"], problem["code"])
        if isinstance(problem, dict)
        else (problem.path, problem.code)
        for problem in problems
    ]


def the_first() -> dict:
    return handoff.example("l5_write_first")


def the_second() -> dict:
    return handoff.example("l5_write")


def sparse_plan() -> dict:
    return handoff.example("l5_plan")


def a_sparse_snapshot() -> dict:
    """The sparse snapshot, with its short story band made to admit the eight
    words of the story of the handoff."""
    return story_admits(8)


# --- The world of a test ------------------------------------------------------------


def let_exist(world, trip, snapshot: dict) -> dict:
    """Let what a snapshot supplies exist for a trip, as far as a test can
    make it. Photos, answers, topics and visual requests exist through the
    resolvers of the test; a memory, a claim and the object of a claim are
    made as real records, because their kinds have real resolvers. Returns the
    aliases: the readable ID of a record with a model and the ID it received."""
    aliases = {}
    for photo in snapshot["photo_descriptions"]:
        world.add("asset", photo["asset_ref"].partition(":")[2], trip)
        # The objects a photo shows are records of the knowledge: the
        # snapshot names them, and an owner answers for the kind.
        for label in photo.get("object_refs", []):
            made = knowledge.record_object(
                trip,
                asset_ref=photo["asset_ref"],
                label=f"Объект примера: {label.partition(':')[2]}",
                bbox=None,
                attributes=[],
                certainty="visible",
                provenance_value=L1,
            )
            aliases[label] = f"object:{made.id}"
        for seen in photo.get("observations", []):
            made = knowledge.record_observation(
                trip,
                asset_ref=photo["asset_ref"],
                text=seen["text"],
                certainty=seen["certainty"],
                provenance_value=L1,
            )
            aliases[seen["observation_ref"]] = f"observation:{made.id}"
    # The answers of the context of the trip and those of the interview.
    for answer in [*snapshot["trip_context"], *snapshot["raw_answers"]]:
        world.add("answer", answer["answer_ref"].partition(":")[2], trip, text=answer.get("text"))
    for topic in snapshot["topics"]:
        world.add("topic", topic["topic_ref"].partition(":")[2], trip)
    # The visual requests are the catalog's in production; here the resolver
    # the world installed answers for them, from the targets this loop fills
    # (the ``registry`` fixture puts the owner back when the test ends).
    for request in snapshot["available_component_requests"]:
        ident = request["request_ref"].partition(":")[2]
        world.targets[("request", trip.id, ident)] = Target(
            SimpleNamespace(ref=request["request_ref"], trip=trip), 1, True
        )
    for memory in snapshot["memories"]:
        made = knowledge.record_memory(
            trip,
            summary=memory["summary"],
            answer_refs=memory["answer_refs"],
            claims=[],
            topic_refs=memory["topic_refs"],
            event_asset_ids=memory["event_asset_refs"],
            context_asset_ids=memory["context_asset_refs"],
            visual_constraints=[],
            priority="normal",
            provenance_value=L4,
            original_text=world.original_text,
        )
        aliases[memory["memory_ref"]] = f"memory:{made.id}"
    for claim in snapshot["claims"]:
        photo = next(
            item
            for item in snapshot["photo_descriptions"]
            if claim["subject_ref"] in item.get("object_refs", [])
        )
        candidate = knowledge.record_object(
            trip,
            asset_ref=photo["asset_ref"],
            label="Объект примера",
            bbox=None,
            attributes=[],
            certainty="visible",
            provenance_value=L1,
        )
        made = knowledge.record_claim(
            trip,
            subject_ref=f"object:{candidate.id}",
            scope_ref=aliases.get(claim["scope_ref"], claim["scope_ref"]),
            predicate=claim["predicate"],
            value=claim["value"],
            certainty="stated",
            source_refs=claim["source_refs"],
            provenance_value=L4,
            original_text=world.original_text,
        )
        aliases[claim["claim_ref"]] = f"claim:{made.id}"
    return aliases


class Book:
    """A trip with a plan stored over a snapshot whose records exist."""

    def __init__(self, world, trip, plan: dict, snapshot: dict):
        self.trip = trip
        self.revision = trip.current_revision
        self.aliases = let_exist(world, trip, snapshot)
        self.snapshot = handoff.substitute(snapshot, self.aliases)
        self.plan_output = handoff.substitute(plan, self.aliases)
        # The snapshot is stamped with what it was built for, as the handler
        # of the plan stamps its: a view built for another trip or revision
        # is refused by the services.
        self.source_of_the_plan = build_input(
            Snapshot(self.snapshot, trip_id=trip.pk, revision=self.revision)
        )
        self.plan = services.apply_plan(
            trip,
            self.plan_output,
            source=self.source_of_the_plan,
            model_call_id=uuid.uuid4(),
            expected_revision=self.revision,
        )
        self.units = services.ordered_units(self.plan)
        self.units_as = {
            unit["local_id"]: str(unit_ref(self.units[index]))
            for index, unit in enumerate(self.plan_output["units"])
        }

    def unit(self, local_id: str) -> NarrativeUnit:
        return self.units[list(self.units_as).index(local_id)]

    def source_of(self, local_id: str, *, written_before=()) -> object:
        return build_write_input(
            manuscript.brief_of(
                self.plan,
                self.unit(local_id),
                units=self.units,
                written_before=written_before,
            ),
            # Stamped, as the handler of the writing stamps its: the store
            # refuses a view built for another trip or revision.
            Snapshot(self.snapshot, trip_id=self.trip.pk, revision=self.revision),
        )

    def output(self, writing: dict, local_id: str) -> dict:
        """A writing output of a fixture for one unit of this book, with the
        references the records received."""
        return handoff.substitute(
            writing, self.aliases | {"unit:" + local_id: self.units_as[local_id]}
        )

    def write(self, writing: dict, local_id: str, *, call=None, expected_revision=None):
        return manuscript.apply_write(
            self.trip,
            self.output(writing, local_id),
            source=self.source_of(local_id),
            model_call_id=call or uuid.uuid4(),
            expected_revision=self.revision if expected_revision is None else expected_revision,
        )


@pytest.fixture
def sparse_book(world, trip) -> Book:
    return Book(world, trip, sparse_plan(), a_sparse_snapshot())


@pytest.fixture
def rich_book(world, trip) -> Book:
    return Book(world, trip, fixture("rich_plan"), fixture("rich_snapshot"))


def another_trip():
    return trips_services.create_trip(
        get_user_model().objects.create_user("someone", password=PHRASE),
        language="ru",
        consent=True,
    )


def next_revision(trip) -> int:
    """Move a trip to its next revision, as the services of PR-05 will."""
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(trip=trip, number=number, reason=Revision.Reason.CREATED, limits={})
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    return trips_services.revision_in_force(trip).number


def everything_stored(trip) -> tuple:
    """How many requests, components, manuscripts and blocks a trip has."""
    return (
        ComponentRequest.objects.filter(trip=trip).count(),
        Component.objects.filter(request__trip=trip).count(),
        Manuscript.objects.filter(unit__plan__trip=trip).count(),
        ManuscriptBlock.objects.filter(manuscript__unit__plan__trip=trip).count(),
    )


NOTHING = (0, 0, 0, 0)
BOTH_UNITS = (4, 4, 2, 4)
ONE_UNIT = (2, 2, 1, 2)


def rows_of(written: Manuscript) -> tuple:
    """Everything stored of a write, as it is now."""
    blocks = ManuscriptBlock.objects.filter(manuscript=written).values_list(
        "order", "spec_id", "component_id", "exact_quote", "visual_links"
    )
    texts = Component.objects.filter(manuscript_blocks__manuscript=written).values_list(
        "text", "content_hash"
    )
    return (
        written.number,
        written.model_call_id,
        written.input_hash,
        written.supersedes_id,
        list(blocks),
        sorted(texts),
    )


def stand_in_job(trip, payload=None) -> Job:
    """The job as the runner's ``claim`` hands it to its handler: a row of
    the jobs app, running, leased by the worker of this test. The fence of a
    paid job -- the lease before the call and before the write, the
    checkpoint between them -- holds against this row, as it holds in the
    runner. The row is claimed by hand: no operation of the registry stands
    behind it, and nothing runs it. The name is one of a kind, for a test
    that stands more than one job of a trip up: the logical key of a row
    holds the operation, and one trip takes each key once."""
    return Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation=f"test_write.{uuid.uuid4().hex[:12]}",
        payload={} if payload is None else dict(payload),
        input_hash=jobs_services.input_hash({} if payload is None else payload),
        max_attempts=settings.JOBS_MAX_ATTEMPTS,
        status=Status.RUNNING,
        attempts=1,
        lease_owner="test-worker",
        lease_expires_at=timezone.now() + timedelta(seconds=300),
        started_at=timezone.now(),
    )


class Completer:
    """A stand-in for the gateway's ``complete``. Each call stands for one
    call of the model: it answers a unit with the writings given for it, one
    per attempt, and returns the first that passes the validator the layer
    gave it -- after at most one repair, as the gateway does; when the second
    attempt is wrong too, the call fails. The ``selector`` of the prompt says
    which unit is asked for."""

    def __init__(self, writings: dict[str, list[dict]]):
        self.writings = {selector: list(outputs) for selector, outputs in writings.items()}
        self.asked = []  # the prompts, in the order they were asked
        self.given = []  # (trip, job, schema, validate) of each call
        self.refused = []  # (unit, attempt, problems) of each attempt that was wrong

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.asked.append(prompt)
        self.given.append((trip, job, schema, validate))
        outputs = self.writings.get(prompt.selector)
        assert outputs, f"no writing stands in for {prompt.selector}"
        problems = []
        for attempt, output in enumerate(outputs[:2]):
            problems = list(validate(output))
            if not problems:
                return Answer(data=output, model_call_id=uuid.uuid4(), usage={}, cost_usd=None)
            self.refused.append((prompt.selector, attempt, problems))
        raise refusal(problems, message="The text does not satisfy the contract.")


def sparse_writings(book: Book, **others: dict) -> dict:
    """Both units of the sparse book, written as the handoff wrote them; a
    unit named in ``others`` is written as given instead."""
    return {
        book.units_as["u01"]: [book.output(the_first(), "u01")],
        book.units_as["u02"]: [book.output(the_second(), "u02")],
    } | {
        book.units_as[local_id]: [book.output(output, local_id)]
        for local_id, output in others.items()
    }


class Fenced(Completer):
    """The plain stand-in, run the way the gateway runs it (PR-06): it runs
    ``still_held`` before every attempt of the call, the repair included,
    and a raise of it is the end of the call -- nothing is asked and nothing
    is paid after it. ``between`` runs between two attempts: the wall-clock
    time in which a cancel lands, or the trip moves. ``attempted`` holds the
    selector of every attempt that was made, the repairs included; an
    attempt still_held refused is no attempt."""

    def __init__(self, writings, between=None):
        super().__init__(writings)
        self.between = between or (lambda: None)
        self.attempted = []  # the selector of each attempt, in their order

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.asked.append(prompt)
        self.given.append((trip, job, schema, validate))
        outputs = self.writings.get(prompt.selector)
        assert outputs, f"no writing stands in for {prompt.selector}"
        problems = []
        for attempt, output in enumerate(outputs[:2]):
            if still_held is not None:
                still_held(job)
            self.attempted.append(prompt.selector)
            problems = list(validate(output))
            if not problems:
                return Answer(data=output, model_call_id=uuid.uuid4(), usage={}, cost_usd=None)
            self.refused.append((prompt.selector, attempt, problems))
            self.between()
        raise refusal(problems, message="The text does not satisfy the contract.")


# --- Stored --------------------------------------------------------------------------


def test_a_write_is_stored_with_its_text_components(sparse_book):
    book = sparse_book
    first, second = book.units
    written = book.write(the_second(), "u02", call=CALL)
    source = book.source_of("u02")

    assert (written.number, written.supersedes, written.unit, written.model_call_id) == (
        1,
        None,
        second,
        CALL,
    )
    assert (
        written.input_hash,
        written.prompt_version,
        written.schema_digest,
    ) == (source.input_hash, prompt_version(), source.schema_digest)
    # The prompt version recorded is the one the writer reads now: the hash
    # of ``common.md``, and the hash of the writing's role text -- the copied
    # version of the handoff, the neutral separator and its next version
    # hashed together.
    recorded = handoff.baseline()
    role = hashlib.sha256(
        (PROMPTS / "l5_write.md").read_bytes()
        + SEPARATOR.encode("utf-8")
        + (PROMPTS / "next" / "l5_write.v2.md").read_bytes()
    ).hexdigest()
    assert written.prompt_version == f"{recorded['prompts/runtime/common.md']}+{role}"

    title, story = list(written.blocks.all())
    assert [
        (row.order, row.spec.local_id, row.spec.type, row.spec.role) for row in (title, story)
    ] == [
        (0, "title2", "T10", "title"),
        (1, "story", "T07", "story"),
    ]
    assert [row.component.text for row in (title, story)] == [TITLE, STORY]
    assert [(row.exact_quote, row.visual_links) for row in (title, story)] == [
        (False, []),
        (False, []),
    ]
    assert title.spec.unit == story.spec.unit == second

    component = story.component
    assert (component.type, component.role, component.origin) == ("T07", "story", Origin.TEXT)
    assert (component.review_status, component.active, component.file_key) == ("pending", True, "")
    assert component.content_hash == hashlib.sha256(STORY.encode("utf-8")).hexdigest()
    assert component.content_hash == catalog.hash_text(STORY)
    request = component.request
    memory = book.aliases["memory:m01"]
    assert (request.producer, request.type, request.role) == ("L5", "T07", "story")
    assert (request.subject_ref, request.scope_ref, request.source_refs) == (
        memory,
        memory,
        ["answer:a05"],
    )
    assert request.payload == {"text": STORY, "source_refs": ["answer:a05"]}
    assert request.description == "Короткое воспоминание"
    assert (
        request.visual_constraints,
        request.dependencies,
        request.priority,
        request.status,
        request.spec_version,
    ) == ([], [], "normal", "candidate", "v1")
    assert request.revision.number == 1 and request.trip == book.trip
    assert request.component == component
    assert component.provenance == {
        "producer": "L5",
        "model_call": str(CALL),
        "input_hash": source.input_hash,
        "prompt_version": source.prompt_version,
    }
    # Every text spec of the unit is filled exactly once, and nothing else was made.
    assert {row.spec.local_id for row in written.blocks.all()} == {"title2", "story"}
    assert set(second.texts.values_list("local_id", flat=True)) == {"title2", "story"}
    assert everything_stored(book.trip) == ONE_UNIT
    assert manuscript.manuscript_of(second) == written
    assert manuscript.manuscript_of(first) is None


def test_a_text_of_a_topic_is_bound_to_what_the_plan_said_of_it(sparse_book):
    book = sparse_book
    first = book.unit("u01")
    written = book.write(the_first(), "u01")
    title, note = list(written.blocks.all())
    assert [(row.component.type, row.component.role) for row in (title, note)] == [
        ("T01", "title"),
        ("T05", "impression"),
    ]
    assert (title.component.request.subject_ref, title.component.request.scope_ref) == (
        "topic:food",
        "topic:food",
    )
    assert title.component.request.source_refs == ["asset:p01", "asset:p02"]
    assert (note.component.text, note.component.request.source_refs) == (
        NOTE,
        ["answer:a01", "answer:a02"],
    )
    assert note.component.request.description == "Личная оценка"
    assert first.texts.get(local_id="note").blocks.count() == 1


def test_the_text_is_stored_as_the_model_wrote_it(sparse_book):
    """Nothing is stripped, cut or rewritten on the way to the component."""
    text = "  Запомнилось предложение продавца:\nмне предложили самому приготовить блинчик…  "
    output = the_second()
    output["blocks"][1]["text"] = text
    written = sparse_book.write(output, "u02")
    component = written.blocks.all()[1].component
    assert component.text == text
    assert component.request.payload["text"] == text
    assert component.content_hash == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_blocks_are_stored_in_the_order_of_the_text_specs(sparse_book):
    output = the_second()
    output["blocks"].reverse()
    written = sparse_book.write(output, "u02")
    assert [(row.order, row.spec.local_id, row.component.text) for row in written.blocks.all()] == [
        (0, "title2", TITLE),
        (1, "story", STORY),
    ]


def test_visual_links_are_kept_with_the_block_and_are_no_dependency(sparse_book):
    """A visual a unit may link -- its request, or what the request puts on
    the page, its subject -- is kept with the block, and is no dependency of
    production."""
    output = the_first()
    output["blocks"][0]["visual_links"] = ["request:hero", "asset:p01"]
    written = sparse_book.write(output, "u01")
    title, note = list(written.blocks.all())
    assert (title.visual_links, title.exact_quote) == (["request:hero", "asset:p01"], False)
    assert (note.visual_links, note.exact_quote) == ([], False)
    assert title.component.request.dependencies == []


def test_a_verified_exact_quote_keeps_its_place_in_the_original(sparse_book):
    """L7: the input of a quote is an answer and an exact range. A block that
    is a verified exact quote stores where its text lies in the original it
    was compared with, so that a later reader can compare the two from the
    stored rows. A block that is no exact quote stores no place."""
    book = sparse_book
    quote = the_second()
    passage = "Продавец предложил самому приготовить блинчик."
    quote["blocks"][1].update(text=passage, exact_quote=True)
    written = book.write(quote, "u02", call=CALL)
    title, story = list(written.blocks.all())
    original = next(
        answer["text"]
        for answer in a_sparse_snapshot()["raw_answers"]
        if answer["answer_ref"] == "answer:a05"
    )
    said = normalize(original)
    assert (story.exact_quote, story.quote_start, story.quote_end) == (
        True,
        said.find(normalize(passage)),
        said.find(normalize(passage)) + len(normalize(passage)),
    )
    # From the stored rows alone: the block names its text (the component's)
    # and its place, and the two agree with the original.
    assert said[story.quote_start : story.quote_end] == normalize(story.component.text)
    assert (title.exact_quote, title.quote_start, title.quote_end) == (False, None, None)


def test_the_database_refuses_a_quote_out_of_place(sparse_book):
    """An exact quote is stored with its place in the original, and the place
    runs forwards: the text of a verified quote is never empty. A block that
    is no exact quote carries no place at all."""
    book = sparse_book
    written = book.write(the_second(), "u02")
    title, story = list(written.blocks.all())
    for changes in (
        {
            "order": 5,
            "spec": story.spec,
            "component": story.component,
            "exact_quote": True,  # an exact quote without its place
        },
        {
            "order": 5,
            "spec": title.spec,
            "component": title.component,
            "exact_quote": True,
            "quote_start": 5,
            "quote_end": 2,  # a place that runs backwards
        },
        {
            "order": 5,
            "spec": title.spec,
            "component": title.component,
            "exact_quote": True,
            "quote_start": 3,
            "quote_end": 3,  # an empty passage is no verified quote
        },
        {
            "order": 5,
            "spec": story.spec,
            "component": story.component,
            "exact_quote": False,
            "quote_start": 5,
            "quote_end": 2,
        },
        {
            "order": 5,
            "spec": story.spec,
            "component": story.component,
            "exact_quote": False,
            "quote_start": 5,
            "quote_end": 9,  # no exact quote, no place
        },
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            ManuscriptBlock.objects.create(manuscript=written, visual_links=[], **changes)
    assert written.blocks.count() == 2


def test_brief_of_reads_the_rows_of_the_plan(sparse_book):
    """The brief the services build from the stored plan is the brief of the
    plan as a test holds it, with the references the records received."""
    book = sparse_book
    brief = manuscript.brief_of(book.plan, book.unit("u02"), units=book.units)
    units_as = {local_id: ref.partition(":")[2] for local_id, ref in book.units_as.items()}
    assert brief == brief_of_fixture(
        handoff.substitute(sparse_plan(), book.aliases), "u02", units_as=units_as
    )
    assert str(brief.ref) == book.units_as["u02"]
    assert brief.previous is not None and brief.following is None


# --- Superseded ------------------------------------------------------------------------


def test_a_later_write_of_a_unit_supersedes_the_earlier_one_and_changes_nothing(sparse_book):
    book = sparse_book
    first = book.write(the_second(), "u02")
    before = rows_of(first)
    changed = the_second()
    changed["blocks"][0]["text"] = "Другое название"
    second = book.write(changed, "u02")

    assert (second.number, second.supersedes) == (2, first)
    assert second.blocks.all()[0].component.text == "Другое название"
    assert rows_of(first) == before
    assert first.superseded_by.get() == second
    assert manuscript.manuscript_of(book.unit("u02")) == second
    assert set(manuscript.manuscripts_in_force(book.plan)) == {book.unit("u02").pk}
    assert everything_stored(book.trip) == BOTH_UNITS  # four texts, two of them superseded


def test_the_write_of_another_unit_is_not_superseded(sparse_book):
    book = sparse_book
    first_unit = book.write(the_first(), "u01")
    second_unit = book.write(the_second(), "u02")
    again = book.write(the_second(), "u02")
    assert (first_unit.number, first_unit.supersedes) == (1, None)
    assert (second_unit.number, again.number, again.supersedes) == (1, 2, second_unit)
    assert manuscript.manuscripts_in_force(book.plan) == {
        book.unit("u01").pk: first_unit,
        book.unit("u02").pk: again,
    }


def test_a_replayed_call_of_a_superseded_write_is_refused(sparse_book):
    """A call id delivered again after a later write superseded its
    manuscript is answered with 409: a replayed call never hands back a write
    that is not in force, and the write in force stays the later one."""
    book = sparse_book
    first_call = uuid.uuid4()
    first = book.write(the_second(), "u02", call=first_call)
    changed = the_second()
    changed["blocks"][0]["text"] = "Другое название"
    second = book.write(changed, "u02", call=uuid.uuid4())
    assert second.supersedes == first
    with pytest.raises(ApiError) as caught:
        book.write(the_second(), "u02", call=first_call)
    error = caught.value
    assert (error.code, error.status) == ("conflict", 409)
    assert error.message == manuscript.SUPERSEDED_CALL
    assert error.details == {"manuscript_id": str(first.id)}
    assert manuscript.manuscript_of(book.unit("u02")) == second
    assert everything_stored(book.trip) == BOTH_UNITS  # the replay stored nothing


# --- Refused -----------------------------------------------------------------------------


def test_a_write_made_for_an_earlier_revision_is_refused_and_stores_nothing(sparse_book):
    book = sparse_book
    assert next_revision(book.trip) == 2
    with pytest.raises(ApiError) as caught:
        book.write(the_second(), "u02", call=CALL, expected_revision=1)
    error = caught.value
    assert (error.code, error.status, error.details) == (
        "conflict",
        409,
        {"revision": 2, "expected_revision": 1},
    )
    assert everything_stored(book.trip) == NOTHING

    # The book carries the revision it was made in, and passes it as its
    # expectation: refused the same way, and the snapshot it sends is stamped
    # for the revision that has passed. (The plan that was replaced is
    # refused in its own test below.)
    with pytest.raises(ApiError) as caught:
        book.write(the_second(), "u02", call=CALL)
    assert (caught.value.code, caught.value.status, caught.value.details) == (
        "conflict",
        409,
        {"revision": 2, "expected_revision": 1},
    )
    assert everything_stored(book.trip) == NOTHING


def test_a_write_whose_snapshot_is_stamped_for_another_trip_or_names_nothing_is_refused(
    sparse_book,
):
    """The snapshot names what it was built for. One made for another trip
    is refused when it is read: its records are not of this trip. One that
    names nothing at all is not stamped for anything, and the store refuses
    it before anything is written, as the plan's store refuses an unstamped
    snapshot. Nothing is stored in either case."""
    book = sparse_book
    other = another_trip()
    with pytest.raises(ApiError) as caught:
        Snapshot(book.snapshot, trip_id=other.pk, revision=book.revision)
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["code"] == "ref"

    source = build_write_input(
        manuscript.brief_of(book.plan, book.unit("u02"), units=book.units),
        Snapshot(book.snapshot),
    )
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(
            book.trip,
            book.output(the_second(), "u02"),
            source=source,
            model_call_id=CALL,
            expected_revision=book.revision,
        )
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.message == manuscript.UNSTAMPED_MESSAGE
    assert error.details["snapshot"] == {"trip_id": None, "revision": None}
    assert everything_stored(book.trip) == everything_stored(other) == NOTHING


def test_a_write_whose_snapshot_is_stamped_for_another_revision_is_refused(sparse_book):
    """A view stamped for a revision that is not the one in force is refused
    (422): the input this write was made from is not the input of this
    trip."""
    book = sparse_book
    assert next_revision(book.trip) == 2  # the book was made for revision 1
    source = build_write_input(
        manuscript.brief_of(book.plan, book.unit("u02"), units=book.units),
        Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.revision),
    )
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(
            book.trip,
            book.output(the_second(), "u02"),
            source=source,
            model_call_id=CALL,
        )
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.message == manuscript.STAMPED_MESSAGE
    assert error.details["snapshot"]["revision"] == 1
    assert error.details["expected"]["revision"] == 2
    assert everything_stored(book.trip) == NOTHING


def test_a_write_for_a_plan_that_was_replaced_is_refused(sparse_book):
    book = sparse_book
    replan = services.apply_plan(
        book.trip,
        book.plan_output,
        source=book.source_of_the_plan,
        model_call_id=uuid.uuid4(),
        expected_revision=book.revision,
    )
    assert (replan.number, replan.supersedes) == (2, book.plan)
    with pytest.raises(ApiError) as caught:
        book.write(the_second(), "u02")
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"plan_id": str(book.plan.id)}
    assert everything_stored(book.trip) == NOTHING

    # The same output for the unit of the plan in force is stored.
    units = services.ordered_units(replan)
    output = handoff.substitute(the_second(), book.aliases | {"unit:u02": str(unit_ref(units[1]))})
    written = manuscript.apply_write(
        book.trip,
        output,
        source=build_write_input(
            manuscript.brief_of(replan, units[1], units=units),
            Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.revision),
        ),
        model_call_id=CALL,
    )
    assert (written.unit, written.number) == (units[1], 1)


def test_a_write_for_a_unit_of_another_trip_is_refused(world, sparse_book):
    """The unit an output names must be a unit of the trip of the store: an
    input that names the unit of another trip's plan is 409, and nothing is
    stored on either side. (A snapshot stamped for another trip is refused
    earlier still, when it is read -- its own test.)"""
    book = sparse_book
    other = another_trip()
    other_book = Book(world, other, sparse_plan(), a_sparse_snapshot())
    ref = Ref.parse(other_book.units_as["u02"])
    source = build_write_input(
        replace(manuscript.brief_of(book.plan, book.unit("u02"), units=book.units), ref=ref),
        Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.revision),
    )
    output = handoff.substitute(the_second(), book.aliases | {"unit:u02": str(ref)})
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(book.trip, output, source=source, model_call_id=CALL)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert everything_stored(book.trip) == everything_stored(other) == NOTHING


def test_a_write_for_what_is_no_record_of_any_trip_is_refused(sparse_book):
    """An input built by hand, with the local ID of the plan where a stored
    unit has the reference it received."""
    book = sparse_book
    brief = manuscript.brief_of(book.plan, book.unit("u02"), units=book.units)
    source = build_write_input(
        replace(brief, ref=Ref.parse("unit:u02")),
        Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.revision),
    )
    output = handoff.substitute(the_second(), book.aliases | {"unit:u02": "unit:u02"})
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(book.trip, output, source=source, model_call_id=CALL)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert Manuscript.objects.count() == Component.objects.count() == 0


def test_a_write_the_validators_refuse_stores_nothing(sparse_book):
    """The service is the gate: it checks the writing again, whatever the
    gateway is said to have accepted (N09)."""
    book = sparse_book
    paraphrase = the_second()
    paraphrase["blocks"][1].update(
        # Eleven words, so that the band is not what refuses it: the words are not the person's.
        text="Продавец предложил, чтобы я приготовил блинчик своими руками, а не он",
        exact_quote=True,
    )
    with pytest.raises(ApiError) as caught:
        book.write(paraphrase, "u02", call=CALL)
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422)
    assert codes(error.details["problems"]) == [("$.blocks[1].text", "quote")]
    assert everything_stored(book.trip) == NOTHING


def test_a_write_the_catalog_refuses_stores_nothing(world, sparse_book):
    """An answer the plan cites that is no longer in force: the catalog
    refuses the second block, and the first is not left behind on its own."""
    book = sparse_book
    source = book.source_of("u01")
    world.add("answer", "a01", book.trip, text="Смешанные впечатления", active=False)
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(
            book.trip, book.output(the_first(), "u01"), source=source, model_call_id=CALL
        )
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422)
    # The catalog checks the sources of the item and those of its payload.
    assert codes(error.details["problems"]) == [
        ("$.blocks[1].source_refs[0]", "ref"),
        ("$.blocks[1].payload.source_refs[0]", "ref"),
    ]
    assert error.details["problems"][0]["message"] == "answer:a01 is no longer in force"
    assert everything_stored(book.trip) == NOTHING


def test_a_quoted_passage_nobody_said_is_refused_before_anything_is_stored(sparse_book):
    """QUOTE_NOT_SAID, with exact_quote=false: quotation marks say "these are
    somebody's words", so a passage in quotes is checked as one whatever the
    block says of itself. The service refuses the writing (422
    ``invalid_contract``), naming the passage: the gateway's single repair
    follows, and nothing is stored."""
    book = sparse_book
    invented = the_second()
    invented["blocks"][1]["text"] = "Запомнилось предложение продавца: «блинчик был самым вкусным»."
    with pytest.raises(ApiError) as caught:
        book.write(invented, "u02", call=CALL)
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422)
    assert codes(error.details["problems"]) == [("$.blocks[1].text", "quote")]
    assert "блинчик был самым вкусным" in error.details["problems"][0]["message"]
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_title_in_quotes_is_refused_with_the_sentence_of_the_prompt(rich_book):
    """The writer's road: the model writes the title of the book inside «…».
    The write is refused with the sentence the prompt carries -- a title, a
    name or a sign is written without quotation marks -- and the single
    repair without the marks is stored."""
    book = rich_book
    writes = fixture("rich_writes")["writes"]
    quoted = dict(writes["opening"])
    quoted["blocks"] = [
        dict(writes["opening"]["blocks"][0], text="«Кофе, рынок и один неверный поворот»")
    ]
    completer = Completer(
        {
            book.units_as["opening"]: [
                book.output(quoted, "opening"),
                book.output(writes["opening"], "opening"),
            ]
        }
    )
    result = write_handler(completer, lambda *_: book.snapshot)(
        stand_in_job(book.trip, {"unit_ref": book.units_as["opening"]})
    )
    ((selector, attempt, problems),) = completer.refused
    assert (selector, attempt) == (book.units_as["opening"], 0)
    assert [(problem.path, problem.code) for problem in problems] == [("$.blocks[0].text", "quote")]
    assert "a title, a name or a sign is written without quotation marks" in problems[0].message
    stored = manuscript.manuscript_of(book.unit("opening"))
    assert stored.blocks.all()[0].component.text == writes["opening"]["blocks"][0]["text"]
    assert everything_stored(book.trip) == (1, 1, 1, 1)  # one spec, written once
    assert [entry["number"] for entry in result["manuscript"]] == [1]


@pytest.mark.django_db(transaction=True)
def test_a_number_in_quotes_is_not_a_quotation(sparse_book):
    """One threshold, at the write: a run without a letter is no quotation,
    and a number the model puts in quotes is kept as it was written."""
    book = sparse_book
    numbered = the_second()
    numbered["blocks"][1]["text"] = "Запомнился «2024» и больше ничего."
    assert everything_stored(book.trip) == NOTHING
    book.write(numbered, "u02", call=CALL)
    stored = manuscript.manuscript_of(book.unit("u02"))
    assert stored.blocks.all()[1].component.text == "Запомнился «2024» и больше ничего."
    assert everything_stored(book.trip) == ONE_UNIT


def test_an_input_that_was_not_built_from_the_text_specs_of_the_unit_is_refused(sparse_book):
    """The text components are bound to the text specs as the plan stored
    them: an input that speaks of other specs makes nothing."""
    book = sparse_book
    brief = manuscript.brief_of(book.plan, book.unit("u02"), units=book.units)
    renamed = replace(brief, texts=(replace(brief.texts[0], local_id="heading"), brief.texts[1]))
    source = build_write_input(
        renamed, Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.revision)
    )
    output = book.output(the_second(), "u02")
    output["blocks"][0]["spec_local_id"] = "heading"
    assert source.problems(output) == []
    with pytest.raises(ValueError, match="not built from the text specs"):
        manuscript.apply_write(book.trip, output, source=source, model_call_id=CALL)
    assert everything_stored(book.trip) == NOTHING


def test_an_input_built_for_another_unit_is_refused(sparse_book):
    book = sparse_book
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(
            book.trip,
            book.output(the_second(), "u02"),
            source=book.source_of("u01"),
            model_call_id=CALL,
        )
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert codes(caught.value.details["problems"]) == [("$.unit_ref", "unit")]
    assert everything_stored(book.trip) == NOTHING


# --- One call, one manuscript ---------------------------------------------------------------


def test_one_model_call_makes_one_manuscript(sparse_book):
    book = sparse_book
    first = book.write(the_second(), "u02", call=CALL)
    assert book.write(the_second(), "u02", call=CALL) == first
    assert everything_stored(book.trip) == ONE_UNIT
    # A call belongs to one trip and one unit: anything else is not this delivery.
    with pytest.raises(ValueError, match="another trip or unit"):
        manuscript.apply_write(
            another_trip(),
            book.output(the_second(), "u02"),
            source=book.source_of("u02"),
            model_call_id=CALL,
        )
    with pytest.raises(ValueError, match="another trip or unit"):
        manuscript.apply_write(
            book.trip,
            book.output(the_first(), "u01"),
            source=book.source_of("u01"),
            model_call_id=CALL,
        )


def test_a_call_replayed_for_a_moved_input_is_a_conflict(sparse_book):
    """N6: the snapshot of the trip moved on since the call was answered -- the
    input this delivery would send is not the input the call was made for.
    The replay is answered 409 ``conflict``, which the runner classes as
    final, and nothing is stored."""
    book = sparse_book
    book.write(the_second(), "u02", call=CALL)
    moved = mutated(book.snapshot, lambda s: s["raw_answers"][4].update(text="Другое."))
    source = build_write_input(
        manuscript.brief_of(book.plan, book.unit("u02"), units=book.units),
        Snapshot(moved, trip_id=book.trip.pk, revision=book.revision),
    )
    with pytest.raises(ApiError) as caught:
        manuscript.apply_write(
            book.trip,
            book.output(the_second(), "u02"),
            source=source,
            model_call_id=CALL,
        )
    error = caught.value
    assert (error.code, error.status) == ("conflict", 409)
    assert error.message == manuscript.DRIFTED_CALL
    assert everything_stored(book.trip) == ONE_UNIT
    assert manuscript.manuscript_of(book.unit("u02")).model_call_id == CALL


def in_two_threads(work: dict) -> dict:
    """Run each of ``work`` (``name -> function``) in its own thread, started
    together; what each returned, or the text of what it raised."""
    both_here = threading.Barrier(len(work))
    outcome = {}

    def run(name, function):
        try:
            both_here.wait(timeout=30)
            outcome[name] = function()
        except Exception as error:  # reported by the assertions of the test
            outcome[name] = repr(error)
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            connection.close()

    threads = [
        threading.Thread(target=run, args=(name, function)) for name, function in work.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert all(not thread.is_alive() for thread in threads)
    return outcome


@pytest.mark.django_db(transaction=True)
def test_two_deliveries_of_one_model_call_at_the_same_moment_make_one_manuscript(sparse_book):
    """Redelivery under a race: the unique call makes one manuscript, and the
    delivery that lost the race gets that manuscript back."""
    book = sparse_book
    source = book.source_of("u02")
    output = book.output(the_second(), "u02")

    def deliver():
        return manuscript.apply_write(book.trip, output, source=source, model_call_id=CALL)

    outcome = in_two_threads({"first": deliver, "second": deliver})
    assert everything_stored(book.trip) == ONE_UNIT, outcome
    written = [value for value in outcome.values() if isinstance(value, Manuscript)]
    assert len(written) == 2 and written[0].pk == written[1].pk, outcome


@pytest.mark.django_db(transaction=True)
def test_two_writes_of_one_unit_at_the_same_moment_form_a_line(sparse_book):
    """Two different calls for one unit, stored at the same moment: the row
    of the trip takes them in turn, and the writes are numbered one after the
    other -- no loser, and no number twice."""
    book = sparse_book
    source = book.source_of("u02")

    def write(number: int):
        output = book.output(the_second(), "u02")
        output["blocks"][0]["text"] = f"Название {number}"
        return manuscript.apply_write(book.trip, output, source=source, model_call_id=uuid.uuid4())

    outcome = in_two_threads({"a": lambda: write(1), "b": lambda: write(2)})
    assert all(isinstance(value, Manuscript) for value in outcome.values()), outcome
    assert everything_stored(book.trip) == BOTH_UNITS, outcome
    first, second = Manuscript.objects.filter(unit=book.unit("u02")).order_by("number")
    assert (first.number, second.number, second.supersedes) == (1, 2, first)
    assert {first.blocks.all()[0].component.text, second.blocks.all()[0].component.text} == {
        "Название 1",
        "Название 2",
    }


# --- Written once -----------------------------------------------------------------------------


def test_a_manuscript_is_written_once(sparse_book):
    written = sparse_book.write(the_second(), "u02")
    block = written.blocks.all()[0]
    for row in (written, block):
        with pytest.raises(RuntimeError, match="written once"):
            row.save()
        with pytest.raises(RuntimeError, match="not removed on its own"):
            row.delete()
    for model in (Manuscript, ManuscriptBlock):
        with pytest.raises(RuntimeError, match="written once"):
            model.objects.update(number=9)
        with pytest.raises(RuntimeError, match="not removed on its own"):
            model.objects.all().delete()
    assert written.blocks.count() == 2


def test_the_rows_of_a_manuscript_leave_with_a_deleted_trip(world, sparse_book):
    """Both units, one of them written twice: a trip deleted by its owner
    takes every manuscript, every block and the text components with it."""
    book = sparse_book
    book.write(the_first(), "u01")
    book.write(the_second(), "u02")
    later = the_second()
    later["blocks"][0]["text"] = "Еда и улицы"
    book.write(later, "u02")
    # Every write makes its own text requests and components: three writes.
    assert everything_stored(book.trip) == (6, 6, 3, 6)
    assert Manuscript.objects.filter(supersedes__isnull=False).count() == 1
    Trip.objects.filter(pk=book.trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=book.trip.pk).delete()
    assert everything_stored(book.trip) == NOTHING
    assert not Manuscript.objects.filter(supersedes__isnull=False).exists()
    assert not Trip.objects.filter(pk=book.trip.pk).exists()


def test_a_component_a_manuscript_cites_is_not_deleted_on_its_own(sparse_book):
    """The text of a manuscript in force belongs to the catalog; the catalog
    does not remove it while a manuscript cites it."""
    book = sparse_book
    written = book.write(the_second(), "u02")
    component = written.blocks.all()[0].component
    with pytest.raises(RestrictedError):
        component.delete()
    with pytest.raises(RestrictedError):
        Component.objects.filter(pk=component.pk).delete()
    with pytest.raises(RestrictedError):
        component.request.delete()
    with pytest.raises(RestrictedError):
        Component.objects.filter(request__trip=book.trip).delete()
    assert Component.objects.filter(pk=component.pk).exists()
    assert manuscript.manuscript_of(book.unit("u02")) == written
    assert everything_stored(book.trip) == ONE_UNIT


def fields_of(written: Manuscript, **changes) -> dict:
    """What a second write of the same unit needs to be stored, legally."""
    return {
        "unit": written.unit,
        "number": written.number + 5,
        "model_call_id": uuid.uuid4(),
        "input_hash": "0" * 64,
        "prompt_version": f"{'0' * 64}+{'1' * 64}",
        "schema_digest": "2" * 64,
    } | changes


@pytest.mark.parametrize(
    "changes",
    [
        {"number": 0},
        {"input_hash": "not-a-hash"},
        {"prompt_version": "v1"},
        {"schema_digest": "x"},
    ],
)
def test_the_database_refuses_a_manuscript_that_breaks_its_rules(sparse_book, changes):
    written = sparse_book.write(the_second(), "u02")
    with pytest.raises(IntegrityError), transaction.atomic():
        Manuscript.objects.create(**fields_of(written, **changes))
    assert Manuscript.objects.count() == 1


def test_the_database_refuses_two_writes_of_one_number_one_call_or_one_predecessor(sparse_book):
    book = sparse_book
    first = book.write(the_second(), "u02", call=CALL)
    second = book.write(the_second(), "u02")
    for row in (
        fields_of(first, number=1),
        fields_of(first, model_call_id=CALL),
        fields_of(first, supersedes=first),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            Manuscript.objects.create(**row)
    assert Manuscript.objects.count() == 2 and second.supersedes == first


def test_the_database_refuses_a_block_out_of_place_or_a_spec_filled_twice(sparse_book):
    book = sparse_book
    written = book.write(the_second(), "u02")
    title, story = list(written.blocks.all())
    spare = book.write(the_first(), "u01").blocks.all()[1]
    for changes in (
        {"order": 1, "spec": story.spec, "component": story.component},  # the place of another
        {"order": 5, "spec": title.spec, "component": spare.component},  # the spec of another
        # The third row is a spec of another unit, with a place of its own:
        # what fires here is the links check alone. That a block's spec
        # belongs to its manuscript's unit is the service's rule (next test).
        {"order": 5, "spec": spare.spec, "component": spare.component, "visual_links": "a:p"},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            ManuscriptBlock.objects.create(manuscript=written, exact_quote=False, **changes)
    assert written.blocks.count() == 2


def test_a_block_fills_a_text_spec_of_its_own_unit(sparse_book):
    """A block of one unit's manuscript never fills the spec of another unit.
    What refuses the pairing, where: on the paths of today the writing's
    validator refuses first (``unknown_spec``), and the service guard behind
    it answers 422 ``invalid_input`` for a pairing that would reach the
    blocks. The database takes such a row in this PR: no constraint is
    possible without remaking the plan's models, and the trigger is PR-16's
    to add."""
    book = sparse_book
    written = book.write(the_second(), "u02")
    spare = book.write(the_first(), "u01").blocks.all()[1]  # the note of unit u01
    assert spare.spec.unit != written.unit
    with pytest.raises(ApiError) as caught:
        manuscript.tied_specs({spare.spec.local_id: spare.spec}, written.unit)
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.message == manuscript.SPEC_OF_ANOTHER_UNIT
    assert error.details == {
        "unit_ref": str(unit_ref(written.unit)),
        "text_specs": [spare.spec.local_id],
    }
    # The specs of the unit itself are tied as they were.
    own = {spec.local_id: spec for spec in written.unit.texts.all()}
    assert manuscript.tied_specs(own, written.unit) == own
    # Through the service, the pairing cannot even reach a block: the
    # validator refuses a spec the unit does not have.
    foreign = the_second()
    foreign["blocks"][1]["spec_local_id"] = spare.spec.local_id
    with pytest.raises(ApiError) as reached:
        book.write(foreign, "u02", call=uuid.uuid4())
    assert (reached.value.code, reached.value.status) == ("invalid_contract", 422)
    assert everything_stored(book.trip) == BOTH_UNITS  # the foreign write stored nothing
    assert written.blocks.count() == 2


# --- Reading the manuscript ----------------------------------------------------------------------


def test_the_view_shows_the_text_in_the_order_of_the_units(sparse_book):
    book = sparse_book
    trip = book.trip
    first_unit, second_unit = book.units

    def unit_of(row, **changes) -> dict:
        return {
            "unit_ref": str(unit_ref(row)),
            "order": row.order,
            "kind": row.kind,
            "scope_ref": row.scope_ref,
            "text_specs": [spec.local_id for spec in row.texts.all()],
            "written": False,
            "manuscript_id": None,
            "number": None,
            "blocks": [],
        } | changes

    the_plan = {
        "id": str(book.plan.id),
        "number": 1,
        "title": "Вкусы и маленькие встречи",
        "motif": None,
        "voice": "first_person",
        "concept": "Тематическая миниатюра без вымышленного сквозного сюжета.",
    }
    assert manuscript.manuscript_view(trip) == {
        "revision": 1,
        "plan": the_plan,
        "complete": False,
        "units": [unit_of(first_unit), unit_of(second_unit)],
    }

    first = book.write(the_first(), "u01")
    view = manuscript.manuscript_view(trip)
    assert view["complete"] is False
    assert [unit["written"] for unit in view["units"]] == [True, False]
    assert view["units"][0]["manuscript_id"] == str(first.id)
    assert view["units"][0]["number"] == 1  # the version of the text of the unit
    title, note = view["units"][0]["blocks"]
    assert (title["order"], title["spec_local_id"], title["type"], title["role"]) == (
        0,
        "title",
        "T01",
        "title",
    )
    assert title["text"] == "Вкусы путешествия"
    assert (title["source_refs"], title["exact_quote"], title["visual_links"]) == (
        ["asset:p01", "asset:p02"],
        False,
        [],
    )
    assert title["component_ref"] == f"component:{first.blocks.all()[0].component_id}"
    assert (note["text"], note["role"]) == (NOTE, "impression")

    book.write(the_second(), "u02")
    view = manuscript.manuscript_view(trip)
    assert view["complete"] is True
    assert [block["text"] for unit in view["units"] for block in unit["blocks"]] == [
        "Вкусы путешествия",
        NOTE,
        TITLE,
        STORY,
    ]
    assert manuscript.manuscript_payload(trip) == {"trip_id": str(trip.id)} | view

    # A later write of a unit is the one shown.
    changed = the_second()
    changed["blocks"][0]["text"] = "Другое название"
    later = book.write(changed, "u02")
    view = manuscript.manuscript_view(trip)
    assert (view["units"][1]["number"], view["units"][1]["manuscript_id"]) == (2, str(later.id))
    assert view["units"][1]["blocks"][0]["text"] == "Другое название"
    assert view["complete"] is True


def test_the_number_of_the_write_is_the_version_of_the_text(sparse_book):
    """The version of the text of a unit is the number of its write in force:
    1 for the first write, 2 for the one that supersedes it, and unchanged
    when the same call is delivered again. No plan row is ever changed by a
    write: the whole row is the same before and after a whole book is
    written."""
    book = sparse_book
    plan_row = dict(EditorialPlan.objects.filter(pk=book.plan.pk).values().get())
    assert book.write(the_first(), "u01").number == 1
    assert book.write(the_second(), "u02").number == 1
    later = the_second()
    later["blocks"][0]["text"] = "Другое название"
    second = book.write(later, "u02", call=uuid.uuid4())
    assert (second.number, second.supersedes.number) == (2, 1)
    # The same call delivered again makes the same manuscript: no new version.
    again_call = uuid.uuid4()
    first_again = book.write(the_first(), "u01", call=again_call)
    assert first_again.number == 2
    assert book.write(the_first(), "u01", call=again_call) == first_again
    assert manuscript.manuscript_of(book.unit("u02")).number == 2
    assert (
        dict(EditorialPlan.objects.filter(pk=book.plan.pk).values().get()) == plan_row
    )  # the rows of the plan: untouched
    assert everything_stored(book.trip) == (8, 8, 4, 8)


def test_no_write_ever_updates_a_row_of_the_plan(sparse_book):
    """The plan is written once, as before: the query set refuses every
    update, a version counter included."""
    book = sparse_book
    book.write(the_second(), "u02")
    for change in ({"text_version": 7}, {"title": "Другое"}):
        with pytest.raises(RuntimeError, match="written once"):
            EditorialPlan.objects.filter(pk=book.plan.pk).update(**change)
    with pytest.raises(RuntimeError, match="written once"):
        NarrativeText.objects.update(order=9)
    assert everything_stored(book.trip) == ONE_UNIT


def test_a_trip_without_a_plan_has_no_manuscript(trip):
    assert manuscript.manuscript_view(trip) == {
        "revision": 1,
        "plan": None,
        "complete": False,
        "units": [],
    }


def test_the_view_follows_the_plan_in_force(sparse_book):
    book = sparse_book
    book.write(the_first(), "u01")
    replan = services.apply_plan(
        book.trip,
        book.plan_output,
        source=book.source_of_the_plan,
        model_call_id=uuid.uuid4(),
        expected_revision=book.revision,
    )
    view = manuscript.manuscript_view(book.trip)
    assert (view["plan"]["id"], view["plan"]["number"], view["complete"]) == (
        str(replan.id),
        2,
        False,
    )
    assert [unit["written"] for unit in view["units"]] == [False, False]
    assert view["units"][0]["unit_ref"] == str(unit_ref(services.ordered_units(replan)[0]))


def test_reading_the_manuscript_asks_the_database_a_bounded_number_of_times(sparse_book):
    book = sparse_book
    book.write(the_first(), "u01")
    book.write(the_second(), "u02")
    book.write(the_second(), "u02")
    with CaptureQueriesContext(connection) as captured:
        view = manuscript.manuscript_view(book.trip)
    assert view["complete"] and len(view["units"]) == 2
    # PR-16's plan in force is read for the revision read from the trip's
    # row: one query more than the plan alone.
    assert len(captured) <= 9, [query["sql"][:80] for query in captured.captured_queries]


def test_uncited_protected_names_the_source_no_text_cites(world, trip):
    snapshot = a_sparse_snapshot()
    snapshot["protected_refs"].append("answer:a04")
    plan = sparse_plan()
    for unit in plan["units"]:
        unit["source_refs"].append("answer:a04")
    book = Book(world, trip, plan, snapshot)
    assert manuscript.uncited_protected(book.plan, book.snapshot) == [Ref("answer", "a04")]
    book.write(the_first(), "u01")
    assert manuscript.uncited_protected(book.plan, book.snapshot) == [Ref("answer", "a04")]
    citing = the_second()
    citing["blocks"][1]["source_refs"] = ["answer:a05", "answer:a04"]
    book.write(citing, "u02")
    assert manuscript.uncited_protected(book.plan, book.snapshot) == []
    # What the fixture protects is a photo and a memory: carried in other ways.
    plain = Book(world, another_trip(), sparse_plan(), a_sparse_snapshot())
    assert manuscript.uncited_protected(plain.plan, plain.snapshot) == []


# --- The handler ----------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_handler_asks_the_model_for_each_unit_in_the_order_of_the_plan(sparse_book):
    book = sparse_book
    completer = Completer(sparse_writings(book))
    asked_for = []

    def build(trip_asked, revision):
        asked_for.append((trip_asked, revision))
        return book.snapshot

    job = stand_in_job(book.trip)
    result = write_handler(completer, build)(job)

    assert asked_for == [(book.trip, 1)]
    (first, second) = completer.asked
    assert first == book.source_of("u01").prompt()
    # The second unit was shown what the first was written to be.
    data = json.loads(second.user)
    assert [unit["unit_ref"] for unit in data["written_before"]] == [book.units_as["u01"]]
    assert data["written_before"][0]["texts"][0]["text"] == "Вкусы путешествия"
    assert (first.selector, second.selector) == (book.units_as["u01"], book.units_as["u02"])
    assert (first.operation, first.prompt_version) == ("l5_write", prompt_version())
    assert manuscript.manuscript_view(book.trip)["complete"] is True
    assert result == manuscript.manuscript_result(
        book.plan, book.units, manuscript.manuscripts_in_force(book.plan)
    )
    assert [entry["unit_ref"] for entry in result["manuscript"]] == list(book.units_as.values())
    assert (result["plan_id"], result["revision"], result["prompt_version"]) == (
        str(book.plan.id),
        1,
        prompt_version(),
    )
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_the_handler_passes_the_trip_the_job_the_schema_and_its_validator(sparse_book):
    book = sparse_book
    completer = Completer(sparse_writings(book))
    job = stand_in_job(book.trip)
    write_handler(completer, lambda *_: book.snapshot)(job)
    assert [
        (trip, asked_job, schema) for trip, asked_job, schema, _validate in completer.given
    ] == [(book.trip, job, "l5_write")] * 2
    for prompt, (_trip, _job, _schema, validate) in zip(
        completer.asked, completer.given, strict=True
    ):
        # The validator is the one of the input that was sent.
        assert validate.__self__.user == prompt.user
        assert validate == validate.__self__.problems


@pytest.mark.django_db(transaction=True)
def test_a_job_delivered_again_asks_nothing(sparse_book):
    book = sparse_book
    completer = Completer(sparse_writings(book))
    handle = write_handler(completer, lambda *_: book.snapshot)
    job = stand_in_job(book.trip)
    assert handle(job) == handle(job)
    assert len(completer.asked) == 2
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_a_job_retried_after_a_failure_asks_only_for_what_is_missing(sparse_book):
    book = sparse_book
    unfinished = the_second()
    del unfinished["blocks"][1]  # a text spec nobody fills: refused, and not repaired
    first = Completer(sparse_writings(book, u02=unfinished))
    with pytest.raises(ApiError) as caught:
        write_handler(first, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert everything_stored(book.trip) == ONE_UNIT  # the first unit is stored
    assert [prompt.selector for prompt in first.asked] == list(book.units_as.values())

    again = Completer(sparse_writings(book))
    result = write_handler(again, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert [prompt.selector for prompt in again.asked] == [book.units_as["u02"]]
    assert manuscript.manuscript_view(book.trip)["complete"] is True
    assert len(result["manuscript"]) == 2


@pytest.mark.django_db(transaction=True)
def test_the_repair_is_the_completers_and_nothing_is_asked_a_third_time(sparse_book):
    """The module asks the completer once per unit. The single repair of an
    invalid output is the completer's, fed by the problems of the validator it
    was given."""
    book = sparse_book
    too_long = the_second()
    too_long["blocks"][1]["text"] = " ".join(["слово"] * 100)
    writings = sparse_writings(book)
    writings[book.units_as["u02"]] = [
        book.output(too_long, "u02"),
        book.output(the_second(), "u02"),
    ]
    completer = Completer(writings)
    write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert len(completer.asked) == 2  # one call of the completer per unit
    # The first attempt of the second unit was wrong once, and repaired once.
    assert [
        (selector, attempt, codes(problems)) for selector, attempt, problems in completer.refused
    ] == [(book.units_as["u02"], 0, [("$.blocks[1].text", "word_band")])]
    assert manuscript.manuscript_view(book.trip)["complete"] is True
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_what_is_still_wrong_after_the_one_repair_fails_the_job_and_stores_nothing(sparse_book):
    book = sparse_book
    too_long = the_second()
    too_long["blocks"][1]["text"] = " ".join(["слово"] * 100)
    still_wrong = the_second()
    still_wrong["blocks"][1]["text"] = " ".join(["слово"] * 200)
    writings = sparse_writings(book)
    writings[book.units_as["u02"]] = [
        book.output(too_long, "u02"),
        book.output(still_wrong, "u02"),
    ]
    completer = Completer(writings)
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert codes(caught.value.details["problems"]) == [("$.blocks[1].text", "word_band")]
    assert caught.value.details["problems"][0]["message"] == (
        "the text has 200 words; the short band of a T07 story text is 8 to 40 words, "
        "and a text within 3 words of it is accepted"
    )
    # Two attempts of the second unit, both wrong: one repair, and no third ask.
    assert len(completer.asked) == 2
    assert [
        (selector, attempt, codes(problems)) for selector, attempt, problems in completer.refused
    ] == [
        (book.units_as["u02"], 0, [("$.blocks[1].text", "word_band")]),
        (book.units_as["u02"], 1, [("$.blocks[1].text", "word_band")]),
    ]
    assert everything_stored(book.trip) == ONE_UNIT


def test_the_handler_refuses_to_run_inside_a_transaction(sparse_book):
    """The runner holds no transaction around a handler (PR-05): a paid call
    inside one would hold the row of the trip across the call. The handler
    refuses itself before anything is asked of the model."""
    book = sparse_book
    completer = Completer(sparse_writings(book))
    with pytest.raises(RuntimeError, match="outside a transaction"), transaction.atomic():
        write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert completer.asked == []


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_trip_without_a_plan_before_the_model_is_asked(trip):
    completer = Completer({})
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: a_sparse_snapshot())(stand_in_job(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details == {"revision": 1}
    assert completer.asked == []


@pytest.mark.django_db(transaction=True)
def test_a_plan_over_the_cap_of_one_job_is_refused_before_any_call(sparse_book, settings):
    """One job writes a bounded number of units. A plan with more units that
    have a text than the cap allows is refused before the model is asked: it
    is written one unit, or one range of units, per job."""
    book = sparse_book
    settings.WRITE_UNITS_PER_JOB = 1
    completer = Completer(sparse_writings(book))
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {"units": 2, "cap": 1}
    assert "one unit, or one range of units, per job" in error.message
    assert completer.asked == []
    assert everything_stored(book.trip) == NOTHING
    # A job that names one unit is within the cap, and is written.
    completer = Completer(sparse_writings(book))
    write_handler(completer, lambda *_: book.snapshot)(
        stand_in_job(book.trip, {"unit_ref": book.units_as["u01"]})
    )
    assert [prompt.selector for prompt in completer.asked] == [book.units_as["u01"]]
    assert everything_stored(book.trip) == ONE_UNIT


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_snapshot_before_the_model_is_asked(sparse_book):
    completer = Completer(sparse_writings(sparse_book))
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: {"language": "ru"})(stand_in_job(sparse_book.trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert completer.asked == []


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_to_store_a_write_made_for_an_earlier_revision(sparse_book):
    book = sparse_book
    completer = Completer(sparse_writings(book))
    job = stand_in_job(book.trip)
    assert next_revision(book.trip) == 2  # the trip moved on after the job was made
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: book.snapshot)(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    # Checked before the first unit was asked: nothing was paid for a job
    # that cannot be stored.
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert completer.asked == []
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_trip_that_was_deleted_before_the_model_is_asked(sparse_book):
    """The trip was removed while its job was queued: the handler reads the
    trip in force first, as the plan handler reads it, and a trip that was
    deleted or removed is 409 ``conflict`` before the plan is read -- nothing
    is asked of the model, and nothing is stored."""
    book = sparse_book
    completer = Completer(sparse_writings(book))
    Trip.objects.filter(pk=book.trip.pk).update(active=False, deleted_at=timezone.now())
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.message == "The trip was deleted."
    assert caught.value.details is None
    assert completer.asked == []
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_unit_that_makes_no_input_fails_the_job_before_the_first_call(rich_book):
    """The pre-flight: every unit of the job proves it can make an input
    before the first paid call. Here the third unit's capacity band names no
    word range: the job fails for it while the two units before it would have
    been written, and nothing is paid for a book that cannot be finished."""
    book = rich_book
    snapshot = mutated(book.snapshot, lambda s: s["text_capacity_bands"]["story"]["short"].clear())
    completer = Completer({})  # no writing stands in: the model is never asked
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: snapshot)(stand_in_job(book.trip))
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details["unit_ref"] == book.units_as["turn"]
    assert error.details["text_spec"] == "turn_story"
    assert completer.asked == []
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_trip_that_moves_between_two_units_is_not_paid_for_the_next_one(sparse_book, monkeypatch):
    """The revision in force and the plan in force are checked again before
    every unit is paid for, not once for the job. Both units of the plan are
    written by this one delivery: once the first unit is stored, the trip
    moves on. The check at the top of the loop stops the job before the
    second unit is asked -- one call of the model, the one unit it stored,
    and nothing more paid for a book that cannot be finished."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_write_unit = write_handlers.write_unit
    stored = []

    def moves_once_the_first_unit_is_stored(trip, source, complete, **kwargs):
        written = real_write_unit(trip, source, complete, **kwargs)
        stored.append(str(source.ref))
        if len(stored) == 1:
            next_revision(trip)  # the trip moves once the first unit is stored
        return written

    monkeypatch.setattr(write_handlers, "write_unit", moves_once_the_first_unit_is_stored)
    with pytest.raises(ApiError) as caught:
        write_handler(inner, lambda *_: book.snapshot)(stand_in_job(book.trip))
    error = caught.value
    assert (error.code, error.status) == ("conflict", 409)
    assert error.details == {"revision": 2, "expected_revision": 1}
    assert [prompt.selector for prompt in inner.asked] == [book.units_as["u01"]]
    assert everything_stored(book.trip) == ONE_UNIT  # what was stored stays stored


@pytest.mark.django_db(transaction=True)
def test_a_plan_that_is_replaced_between_two_units_is_not_paid_for_the_next_one(
    sparse_book, monkeypatch
):
    """The plan in force is checked again before every unit is paid for.
    Both units of the plan are written by this one delivery: once the first
    unit is stored, the plan is replaced. The check at the top of the loop
    stops the job before the second unit is asked -- one call of the model,
    and the one unit it stored."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_write_unit = write_handlers.write_unit
    stored = []

    def replaces_once_the_first_unit_is_stored(trip, source, complete, **kwargs):
        written = real_write_unit(trip, source, complete, **kwargs)
        stored.append(str(source.ref))
        if len(stored) == 1:
            services.apply_plan(
                trip,
                book.plan_output,
                source=book.source_of_the_plan,
                model_call_id=uuid.uuid4(),
                expected_revision=book.revision,
            )
        return written

    monkeypatch.setattr(write_handlers, "write_unit", replaces_once_the_first_unit_is_stored)
    with pytest.raises(ApiError) as caught:
        write_handler(inner, lambda *_: book.snapshot)(stand_in_job(book.trip))
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"plan_id": str(book.plan.id)}
    assert [prompt.selector for prompt in inner.asked] == [book.units_as["u01"]]
    assert everything_stored(book.trip) == ONE_UNIT


@pytest.mark.django_db(transaction=True)
def test_the_handler_names_one_unit_when_the_job_does(sparse_book):
    book = sparse_book
    completer = Completer(sparse_writings(book))
    handle = write_handler(completer, lambda *_: book.snapshot)
    handle(stand_in_job(book.trip, {"unit_ref": book.units_as["u02"]}))
    assert [prompt.selector for prompt in completer.asked] == [book.units_as["u02"]]
    assert manuscript.manuscript_view(book.trip)["complete"] is False

    unknown = Completer(sparse_writings(book))
    with pytest.raises(ApiError) as caught:
        write_handler(unknown, lambda *_: book.snapshot)(
            stand_in_job(book.trip, {"unit_ref": "unit:nowhere"})
        )
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details == {"unit_ref": "unit:nowhere"}
    assert unknown.asked == []


@pytest.mark.django_db(transaction=True)
def test_the_handler_writes_a_whole_book_and_shows_each_unit_what_came_before(rich_book):
    book = rich_book
    writes = fixture("rich_writes")["writes"]
    completer = Completer(
        {
            book.units_as[local_id]: [book.output(output, local_id)]
            for local_id, output in writes.items()
        }
    )
    result = write_handler(completer, lambda *_: book.snapshot)(stand_in_job(book.trip))

    order = [book.units_as[local_id] for local_id in writes]
    assert [prompt.selector for prompt in completer.asked] == order
    for index, prompt in enumerate(completer.asked):
        written = json.loads(prompt.user)["written_before"]
        assert [unit["unit_ref"] for unit in written] == order[:index]
    view = manuscript.manuscript_view(book.trip)
    assert view["complete"] is True
    assert [unit["kind"] for unit in view["units"]] == [
        "opening",
        "topic",
        "episode",
        "topic",
        "episode",
        "closing",
    ]
    assert sum(len(unit["blocks"]) for unit in view["units"]) == 10
    assert view["units"][4]["blocks"][1]["text"] == writes["vendor"]["blocks"][1]["text"]
    assert (result["revision"], len(result["manuscript"])) == (1, 6)
    assert everything_stored(book.trip) == (10, 10, 6, 10)
    # A text scoped to its unit names the unit it became, and the caption of
    # the chosen photo is about that visual.
    intro = book.unit("food").texts.get(local_id="food_intro")
    assert intro.blocks.all()[0].component.request.scope_ref == book.units_as["food"]
    caption = book.unit("streets").texts.get(local_id="hero_caption")
    written = caption.blocks.all()[0]
    assert (written.component.request.subject_ref, written.visual_links) == (
        "request:hero_streets",
        ["request:hero_streets"],
    )


@pytest.mark.django_db(transaction=True)
def test_a_unit_without_a_text_is_not_asked_for(world, trip):
    plan = sparse_plan()
    plan["units"].append(
        {
            "local_id": "u03",
            "kind": "topic",
            "scope_ref": "topic:food",
            "source_refs": ["asset:p02"],
            "visual_request_refs": [],
            "protected_refs": [],
            "representation_preference": "auto",
            "intent": "Только фотографии, без текста",
            "texts": [],
        }
    )
    book = Book(world, trip, plan, a_sparse_snapshot())
    completer = Completer(sparse_writings(book))
    result = write_handler(completer, lambda *_: book.snapshot)(stand_in_job(trip))
    assert len(completer.asked) == 2
    view = manuscript.manuscript_view(trip)
    assert (view["complete"], view["units"][2]["text_specs"], view["units"][2]["written"]) == (
        True,
        [],
        False,
    )
    assert [entry["unit_ref"] for entry in result["manuscript"]] == list(book.units_as.values())[:2]


@pytest.mark.django_db(transaction=True)
def test_a_protected_source_no_unit_can_cite_fails_the_job_before_the_first_call(world, trip):
    """A source the user protected that no unit this job may cite would be
    lost whatever the model writes: the job is refused before anything is
    paid for. A plan whose own snapshot names such a source is refused when
    it is made; here the snapshot of the revision moved on since then (a
    correction rebuilt it), and the handler refuses on the one it is given.
    When the units may cite a protected source and none did, the job still
    fails ``missing_protected`` after the book is written -- the test below."""
    book = Book(world, trip, sparse_plan(), a_sparse_snapshot())
    moved = mutated(book.snapshot, lambda s: s["protected_refs"].append("answer:a03"))
    completer = Completer({})  # no writing stands in: the model is never asked
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: moved)(stand_in_job(trip))
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {"not_citable": ["answer:a03"]}
    assert completer.asked == []
    assert everything_stored(trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_the_handler_fails_loudly_when_a_protected_source_is_cited_by_no_text(world, trip):
    """A protected answer that two units cite in the plan, and no block cites:
    each unit passes on its own, and the job fails once the book is written.
    What was written stays stored: the omission is not silent. Delivered
    again, the job asks for nothing it already wrote, and fails the same way."""
    snapshot = a_sparse_snapshot()
    snapshot["protected_refs"].append("answer:a04")
    plan = sparse_plan()
    for unit in plan["units"]:
        unit["source_refs"].append("answer:a04")
    book = Book(world, trip, plan, snapshot)
    first = Completer(sparse_writings(book))
    with pytest.raises(ApiError) as caught:
        write_handler(first, lambda *_: book.snapshot)(stand_in_job(trip))
    error = caught.value
    assert (error.code, error.status, error.details) == (
        "missing_protected",
        422,
        {"missing": ["answer:a04"]},
    )
    assert len(first.asked) == 2
    assert everything_stored(trip) == BOTH_UNITS  # written, and not taken back

    again = Completer(sparse_writings(book))
    with pytest.raises(ApiError) as caught:
        write_handler(again, lambda *_: book.snapshot)(stand_in_job(trip))
    assert (caught.value.code, caught.value.details) == (
        "missing_protected",
        {"missing": ["answer:a04"]},
    )
    assert again.asked == []
    assert everything_stored(trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_a_protected_source_cited_by_one_written_unit_lets_the_job_through(world, trip):
    """The other way round: one unit is written on its own, and the job that
    writes the rest of the book finds the protected answer cited."""
    snapshot = a_sparse_snapshot()
    snapshot["protected_refs"].append("answer:a04")
    plan = sparse_plan()
    for unit in plan["units"]:
        unit["source_refs"].append("answer:a04")
    book = Book(world, trip, plan, snapshot)
    citing = the_second()
    citing["blocks"][1]["source_refs"] = ["answer:a05", "answer:a04"]
    alone = write_handler(
        Completer({book.units_as["u01"]: [book.output(the_first(), "u01")]}),
        lambda *_: book.snapshot,
    )
    alone(stand_in_job(trip, {"unit_ref": book.units_as["u01"]}))
    completer = Completer(sparse_writings(book, u02=citing))
    result = write_handler(completer, lambda *_: book.snapshot)(stand_in_job(trip))
    assert [prompt.selector for prompt in completer.asked] == [book.units_as["u02"]]
    assert manuscript.uncited_protected(book.plan, book.snapshot) == []
    assert manuscript.manuscript_view(trip)["complete"] is True
    assert len(result["manuscript"]) == 2


@pytest.mark.django_db(transaction=True)
def test_the_handler_sends_each_unit_within_the_bound_it_is_given(sparse_book):
    book = sparse_book
    source = book.source_of("u01")
    completer = Completer(sparse_writings(book))
    with pytest.raises(ApiError) as caught:
        write_handler(completer, lambda *_: book.snapshot, budget=len(source.user) - 1)(
            stand_in_job(book.trip)
        )
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["characters"] == len(source.user)
    assert completer.asked == []


def test_the_unit_of_a_write_is_answered_for_by_its_resolver(sparse_book):
    book = sparse_book
    written = book.write(the_second(), "u02")
    asked = core_refs.resolve(book.trip.id, unit_ref(written.unit), revision=1)
    assert asked.verdict is Verdict.RESOLVED and asked.record == written.unit
    stranger = Ref("unit", str(uuid.uuid4()))
    assert core_refs.resolve(book.trip.id, stranger, revision=1).verdict is Verdict.DANGLING


# --- The fence of a paid job, as the runner (PR-05) runs it -------------------------

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module.
broker, handlers = support.broker, support.handlers


@pytest.mark.django_db(transaction=True)
def test_the_call_of_a_unit_is_kept_with_the_job_before_anything_is_written(
    sparse_book, broker, handlers, monkeypatch
):
    """The answer a paid call gave is kept with the job (the checkpoint)
    before the write: a worker that dies between a call and its write leaves
    the row of the job carrying what each call gave, so the redelivery is
    answered from the checkpoint, not from the model."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_apply_write = manuscript.apply_write
    written = []

    def dies_before_the_write_of_the_second_unit(trip, response, **kwargs):
        if len(written) == 1:
            # The first unit is stored; the second call was paid: here the
            # worker dies, before its write commits.
            raise RuntimeError("the worker died between the call and the write")
        out = real_apply_write(trip, response, **kwargs)
        written.append(1)
        return out

    monkeypatch.setattr(manuscript, "apply_write", dies_before_the_write_of_the_second_unit)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    # What each paid call gave stayed with the job, under the ref of its unit.
    for unit in book.units_as.values():
        assert f"unit_answer:{unit}" in row.result, (unit, row.result.keys())


@pytest.mark.django_db(transaction=True)
def test_a_crash_between_the_call_and_the_write_asks_once(
    sparse_book, broker, handlers, monkeypatch
):
    """A worker that dies between the call and the write is asked again; the
    redelivery reads what the checkpoint kept and stores it, and the model is
    asked for each unit once across both attempts -- one paid call for one
    stored effect."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_apply_write = manuscript.apply_write
    crashed = []

    def crashes_once(trip, response, **kwargs):
        if not crashed:
            crashed.append(1)
            raise RuntimeError("the worker died between the call and the write")
        return real_apply_write(trip, response, **kwargs)

    monkeypatch.setattr(manuscript, "apply_write", crashes_once)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    asked_after_the_first_attempt = [prompt.selector for prompt in inner.asked]
    assert asked_after_the_first_attempt == [book.units_as["u01"]]
    # The retry, as a person asks a failed job to run again: the service
    # queues the row, the fields of the failed attempt cleared, the
    # checkpoint of the first attempt kept.
    jobs_services.retry(book.trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    # One call per unit across both attempts: the redelivery paid for nothing
    # a second time -- the first unit is answered from the checkpoint.
    assert [prompt.selector for prompt in inner.asked] == [
        book.units_as["u01"],
        book.units_as["u02"],
    ]
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_a_kept_answer_under_another_version_of_the_prompt_is_not_kept(
    sparse_book, broker, handlers, monkeypatch
):
    """A kept answer is kept only under the version of the prompt it was
    made under: the deploy changes the writer's words between the attempt
    that kept the call and the retry, and the unit is asked again -- the
    old answer is not applied under a version it never saw."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_apply_write = manuscript.apply_write
    crashed = []

    def crashes_once(trip, response, **kwargs):
        if not crashed:
            crashed.append(1)
            # The deploy lands here: the writer's words have a next version.
            # A version is two SHA-256 hashes joined by a plus (the shape the
            # store keeps); the words themselves are not what is compared.
            next_version = "a" * 64 + "+" + "b" * 64
            monkeypatch.setattr(writing, "prompt_version", lambda: next_version)
            raise RuntimeError("the worker died between the call and the write")
        return real_apply_write(trip, response, **kwargs)

    monkeypatch.setattr(manuscript, "apply_write", crashes_once)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    jobs_services.retry(book.trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    # The unit whose version moved was asked again; the other was not.
    assert [prompt.selector for prompt in inner.asked] == [
        book.units_as["u01"],
        book.units_as["u01"],
        book.units_as["u02"],
    ]
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_a_kept_answer_of_a_moved_input_is_not_kept(sparse_book, broker, handlers, monkeypatch):
    """A kept answer is kept only for the input it was made for: the input
    moves between the attempt that kept the call and the retry -- an answer
    of the trip was edited -- and the unit is asked again, from the input it
    has now. No refusal dead-ends the job: every retry of a kept answer of
    another input would fail the same way."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_apply_write = manuscript.apply_write
    crashed = []

    def crashes_once(trip, response, **kwargs):
        if not crashed:
            crashed.append(1)
            # The person edits an answer of the trip: the input of the unit
            # moves under the kept call.
            book.snapshot["raw_answers"][0]["text"] = (
                "Смешанные впечатления: часть блюд понравилась."
            )
            raise RuntimeError("the worker died between the call and the write")
        return real_apply_write(trip, response, **kwargs)

    monkeypatch.setattr(manuscript, "apply_write", crashes_once)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    jobs_services.retry(book.trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    # The unit whose input moved was asked again; the other was not.
    assert [prompt.selector for prompt in inner.asked] == [
        book.units_as["u01"],
        book.units_as["u01"],
        book.units_as["u02"],
    ]
    assert everything_stored(book.trip) == BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_an_invalid_writing_fails_once_and_is_not_asked_again(sparse_book, broker, handlers):
    """An output the validators refuse even after the one repair ends the job
    as a plain failure that is not asked again: asking would give the same
    answer (422 is final for the runner)."""
    book = sparse_book
    wrong = mutated(the_first(), lambda s: s["blocks"][0].update({"text": "     "}))
    inner = Completer({ref: [wrong] for ref in book.units_as.values()})
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.FAILED, False)
    assert row.error_code == "invalid_contract"
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_conflict_between_two_units_ends_the_job_stale(
    sparse_book, broker, handlers, monkeypatch
):
    """The trip moves once the first unit of a delivery is stored: the check
    at the loop refuses the next unit with 409, and the runner ends the job
    STALE -- what was stored stays, nothing more is paid, and the job is not
    asked again on its own."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_write_unit = write_handlers.write_unit
    stored = []

    def moves_once_the_first_unit_is_stored(trip, source, complete, **kwargs):
        written = real_write_unit(trip, source, complete, **kwargs)
        stored.append(str(source.ref))
        if len(stored) == 1:
            next_revision(trip)
        return written

    monkeypatch.setattr(write_handlers, "write_unit", moves_once_the_first_unit_is_stored)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.STALE
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.STALE, False)
    assert [prompt.selector for prompt in inner.asked] == [book.units_as["u01"]]
    assert everything_stored(book.trip) == ONE_UNIT


@pytest.mark.django_db(transaction=True)
def test_a_revision_move_before_the_repair_is_not_paid(sparse_book, broker, handlers):
    """The fence the gateway runs before every attempt of the call holds for
    the repair too: the trip moves between the refused attempt and the
    repair, and the repair is not paid. The lease alone still held there --
    so ``still_held`` checks the revision with it, as the read the handler
    makes before every unit."""
    book = sparse_book
    wrong = mutated(the_first(), lambda s: s["blocks"][0].update({"text": "     "}))
    ref = book.units_as["u01"]
    inner = Fenced(
        {ref: [wrong, book.output(the_first(), "u01")]},
        between=lambda: next_revision(book.trip),
    )
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.STALE
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.STALE, False)
    # One attempt was paid: the refused one. The repair never ran.
    assert inner.attempted == [ref]
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_cancel_between_units_leaves_the_second_unit_unasked(
    sparse_book, broker, handlers, monkeypatch
):
    """The lease is ours before every call: the job is canceled once the
    first unit of a delivery is stored, and the second unit is not asked --
    nothing more is paid for a job the person stopped."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_write_unit = write_handlers.write_unit
    stored = []

    def cancel_once_the_first_unit_is_stored(trip, source, complete, **kwargs):
        written = real_write_unit(trip, source, complete, **kwargs)
        stored.append(str(source.ref))
        if len(stored) == 1:
            jobs_services.cancel(book.trip, job.pk)
        return written

    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    monkeypatch.setattr(write_handlers, "write_unit", cancel_once_the_first_unit_is_stored)
    # The person ends the job; the worker that holds no lease any more
    # changes nothing of the row (``FENCED``), and the cancel stands in it.
    assert tasks.run(str(job.pk)) == jobs_runner.FENCED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.CANCELED, False)
    assert [prompt.selector for prompt in inner.asked] == [book.units_as["u01"]]
    assert everything_stored(book.trip) == ONE_UNIT


@pytest.mark.django_db(transaction=True)
def test_a_cancel_before_the_repair_leaves_it_unpaid(sparse_book, broker, handlers):
    """The gateway runs the fence before every attempt of the call, the
    repair included (``still_held``): the job is canceled between the
    refused attempt and the repair, and the repair is not paid -- one
    refused attempt is all the model saw of the unit."""
    book = sparse_book
    wrong = mutated(the_first(), lambda s: s["blocks"][0].update({"text": "     "}))
    ref = book.units_as["u01"]
    canceled = []

    def cancel_once():
        if not canceled:
            canceled.append(1)
            jobs_services.cancel(book.trip, job.pk)

    inner = Fenced({ref: [wrong, book.output(the_first(), "u01")]}, between=cancel_once)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == jobs_runner.FENCED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.CANCELED, False)
    assert inner.attempted == [ref]
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_lease_lost_between_the_checkpoint_and_the_write_stores_nothing(
    sparse_book, broker, handlers, monkeypatch
):
    """The lease is ours once more after the checkpoint, before the write: a
    cancel landing between the two stores nothing. What the checkpoint kept
    stays (it was written while the lease was ours); the write it was kept
    for never happens."""
    book = sparse_book
    inner = Completer(sparse_writings(book))
    real_checkpoint = jobs_services.checkpoint
    canceled = []

    def cancel_after_the_checkpoint(job, data):
        real_checkpoint(job, data)
        if not canceled:
            canceled.append(1)
            jobs_services.cancel(book.trip, job.pk)

    monkeypatch.setattr(jobs_services, "checkpoint", cancel_after_the_checkpoint)
    operation = handlers(write_handler(inner, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == jobs_runner.FENCED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.CANCELED, False)
    assert f"unit_answer:{book.units_as['u01']}" in row.result
    assert everything_stored(book.trip) == NOTHING


@pytest.mark.django_db(transaction=True)
def test_a_budget_refusal_pauses_the_writing_job(sparse_book, broker, handlers):
    """The guard of PR-07 refuses the call before it is made: the runner
    pauses the job -- no attempt was paid, so nothing is a failure of the
    writing -- and keeps the reason for the person."""
    book = sparse_book

    def out_of_budget(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        raise ApiError(
            "budget_exhausted",
            "The budget has no room for this model call, so it was not made.",
            429,
            {"pause": True, "cap": "PROJECT_BUDGET_USD", "cause": "no_room"},
            retryable=False,
        )

    operation = handlers(write_handler(out_of_budget, lambda *_: book.snapshot))
    job = support.queued(book.trip, operation)
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.PAUSED, False)
    assert (row.error, row.error_code) == ("", "")
    assert "budget" in row.reason
    assert everything_stored(book.trip) == NOTHING
