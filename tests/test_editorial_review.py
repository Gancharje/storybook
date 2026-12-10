"""The review of L5: the input it is given, what it refuses, what the code
proves, and how a review is stored.

The books are those of ``test_editorial_written.py``: the plan and the
writings of the handoff's own synthetic example, never the output of a live
model and nobody's memories. The review answers are the handoff's own
``l5_review.json`` (a review that finds nothing) and hand-made issues.
"""

import hashlib
import json
import re
import uuid

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from tests import handoff
from tests import jobs_standin as stands
from tests import test_editorial_written as written
from travelbook.contracts import loader
from travelbook.contracts.loader import prompt
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref
from travelbook.editorial import manuscript, reviewing, services, writing
from travelbook.editorial.models import Approval, Manuscript, Review
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.write_handlers import write_handler
from travelbook.editorial.write_validation import write_problems
from travelbook.jobs import services as jobs_services
from travelbook.jobs.models import Job, Status
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db(transaction=True)

CLEAN = handoff.example("l5_review")
A04, A05 = Ref("answer", "a04"), Ref("answer", "a05")
QUOTE_NOT_SAID = "Она вспомнила, как продавец сказал: «Приготовьте блинчик сами!» и рассмеялся."
QUOTE_SAID = "Продавец предложил: «самому приготовить блинчик», и это запомнилось надолго."
ORIGINAL = "Продавец предложил самому приготовить блинчик."  # the answer:a05 of the snapshot


def issue(
    code,
    unit="u02",
    spec="story",
    severity="critical",
    sources=(),
    explanation="Этого нет в рассказе путешественника.",
    suggestion="Убери это место или замени его тем, что рассказано.",
) -> dict:
    found = {
        "unit_ref": "unit:" + unit,
        "text_spec_local_id": spec,
        "code": code,
        "severity": severity,
        "source_refs": list(sources),
        "explanation": explanation,
        "suggestion": suggestion,
    }
    return found


def review(*issues, summary="Проверка всей рукописи.") -> dict:
    return {"issues": list(issues), "summary": summary}


def for_the(book, response: dict) -> dict:
    """A review fixture with the units of ``book`` named by the references
    they received."""
    return handoff.substitute(
        response, {"unit:" + key: value for key, value in book.units_as.items()}
    )


def write_the(book, *, one_by_one=False, **others: dict) -> None:
    """Both units of ``book`` as the handoff wrote them; a unit named in
    ``others`` as given instead. ``one_by_one`` writes each unit by its own
    job, as the flow of PR-18 does, and leaves a protected source no text
    cites to the review."""
    completer = written.Completer(written.sparse_writings(book, **others))
    build = lambda *_: book.snapshot  # noqa: E731 - a stand-in snapshot builder
    if not one_by_one:
        write_handler(completer, build)(written.stand_in_job(book.trip))
        return
    for ref in book.units_as.values():
        write_handler(completer, build)(written.stand_in_job(book.trip, {"unit_ref": ref}))


def hand_said(where, text: str, *, unit: str = "u02", block: int = 1) -> None:
    """One block's words, put into the stored row by hand: the writer refuses
    an invented quotation at the write (its check of the quoted passages), and
    the review must still see one when a stored row holds it. The unit is
    written as the handoff wrote it, and then the words of the block are
    replaced; nothing else of the row moves -- the sources it cites stay the
    ones it stored. ``where`` is the book of the fixtures or what a flow holds
    (its ``trip`` and its plan in force)."""
    if hasattr(where, "unit"):
        unit_row, trip = where.unit(unit), where.trip
    else:
        trip = where.trip
        unit_row = services.ordered_units(services.current_plan(trip))[int(unit[1:]) - 1]
    stored = Manuscript.objects.get(unit=unit_row, superseded_by__isnull=True)
    row = stored.blocks.get(order=block)
    row.component.text = text
    row.component.save(update_fields=["text"])


def a_review(answer: dict):
    return stands.Scripted({("l5_review", "global"): [answer]})


# --- The fence of a paid review ----------------------------------------------------------------


def test_a_review_call_is_kept_with_the_job_before_anything_is_stored(world, trip):
    """The fence of a paid call holds here as it holds in the writing
    (PR-17): what the call gave is kept with the job before anything is
    stored, and the gateway is handed the runner's own read (``still_held``)
    to run before every attempt of the call."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    job = written.stand_in_job(book.trip)
    model = a_review(CLEAN)
    reviewing.review_manuscript(book.trip, source, model, job=job)
    kept = Job.objects.get(pk=job.pk).result["review_answer"]
    assert kept["input_hash"] == source.input_hash
    assert str(Review.objects.get().model_call_id) == kept["model_call_id"]
    assert model.still_held == [jobs_services.lease_is_ours]


def test_a_redelivered_review_reads_the_checkpoint_and_asks_once(world, trip, monkeypatch):
    """A worker that dies between the call and the store never pays twice:
    the redelivery applies what the checkpoint kept and stores it, and the
    model is asked once."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    job = written.stand_in_job(book.trip)
    model = a_review(CLEAN)

    def the_worker_died(*_args, **_kwargs):
        raise RuntimeError("the worker stopped here")

    with monkeypatch.context() as context:
        context.setattr(reviewing, "apply_review", the_worker_died)
        with pytest.raises(RuntimeError):
            reviewing.review_manuscript(book.trip, source, model, job=job)
    assert Review.objects.count() == 0
    kept = Job.objects.get(pk=job.pk).result["review_answer"]
    found = reviewing.review_manuscript(book.trip, source, model, job=job)
    assert Review.objects.count() == 1
    assert found.model_call_id == uuid.UUID(kept["model_call_id"])
    assert len(model.asked) == 1  # the redelivery asked once: the checkpoint answered


def test_a_review_whose_lease_was_lost_is_refused_before_the_model_is_asked(world, trip):
    """The lease is ours before the call: a job the runner took back --
    paused or canceled -- refuses here, before anything is paid, and nothing
    is stored."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    job = written.stand_in_job(book.trip)
    Job.objects.filter(pk=job.pk).update(
        status=Status.CANCELED,
        finished_at=timezone.now(),
        lease_owner="",
        lease_expires_at=None,
    )
    model = a_review(CLEAN)
    with pytest.raises(ApiError) as caught:
        reviewing.review_manuscript(book.trip, source, model, job=job)
    assert (caught.value.status, caught.value.code) == (409, "conflict")
    assert model.asked == [] and Review.objects.count() == 0


# --- The input of the review ---------------------------------------------------------------


def test_the_review_input_holds_the_originals_the_text_cites(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    data = json.loads(source.user)

    assert [unit["unit_ref"] for unit in data["manuscript"]] == list(book.units_as.values())
    texts = [text["text"] for unit in data["manuscript"] for text in unit["texts"]]
    first, second = written.the_first(), written.the_second()
    assert texts == [block["text"] for output in (first, second) for block in output["blocks"]]
    # The original of the answer the note and the story cite, as the snapshot
    # has it -- the record itself, not a summary of it.
    record = next(
        answer
        for answer in [*book.snapshot["trip_context"], *book.snapshot["raw_answers"]]
        if answer["answer_ref"] == "answer:a05"
    )
    assert record in data["evidence"]["answers"]
    assert source.originals[A05] == record["text"]
    assert data["plan"]["title"] == book.plan.title and data["plan"]["voice"] == book.plan.voice
    assert [unit["intent"] for unit in data["plan"]["units"]] == [
        unit.intent for unit in book.units
    ]
    assert data["protected_refs"] == book.snapshot["protected_refs"]
    assert data["excluded_refs"] == sorted(book.snapshot["excluded_refs"])
    assert set(data) == {
        "language",
        "plan",
        "manuscript",
        "evidence",
        "protected_refs",
        "excluded_refs",
    }
    assert "written_before" not in data and "must_cite" not in data  # nothing of the writer
    assert source.uncited == ()  # the fixture protects a photo and a memory, carried otherwise

    asked = source.prompt()
    assert (asked.operation, asked.selector) == ("l5_review", "global")
    assert asked.prompt_version == reviewing.prompt_version()
    assert asked.system.startswith(prompt("common")[0] + "\n\n" + prompt("l5_review")[0] + "\n\n")
    assert "Output schema (urn:travelbook:l5_review:v1):" in asked.system
    assert "unsupported_fact" in asked.system and "critical" in asked.system
    assert asked.system.endswith(f"Prompt version: {asked.prompt_version}")
    assert "You are" not in asked.user


def test_the_writer_next_version_never_reaches_the_review():
    """The next version of the writing (``l5_write.v2.md``, ``prompt_next``)
    is the writer's: nothing of it -- text, hash or separator -- reaches the
    review's message. The review carries its own next version, its identity
    covers it, and the version stays two SHA-256 hashes joined by a ``+`` --
    the shape the CHECK of the record demands (``editorial.models``)."""
    version = reviewing.prompt_version()
    assert re.fullmatch(r"[0-9a-f]{64}\+[0-9a-f]{64}", version)
    following = loader.prompt_next("l5_write")
    assert following is not None  # the lane carries the writer's next version
    system = reviewing.system_text()
    assert following[0] not in system and following[1] not in system
    # The review's own next version is part of the message, and its identity
    # is hashed over the copied text, the separator and the next version.
    own = loader.prompt_next("l5_review")
    assert own is not None and own[1] == loader.next_versions()["l5_review.v2.md"]
    assert own[0] in system
    copied = prompt("l5_review")[0]
    role = hashlib.sha256((copied + writing.NEXT_SEPARATOR + own[0]).encode("utf-8")).hexdigest()
    assert version == f"{prompt('common')[1]}+{role}"
    assert system.startswith(
        prompt("common")[0] + "\n\n" + copied + "\n\n" + writing.NEXT_SEPARATOR + own[0]
    )


def test_an_input_that_does_not_fit_the_bound_is_refused_whole(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    with pytest.raises(ApiError) as caught:
        reviewing.build_review_input(book.plan, book.snapshot, budget=len(source.user) - 1)
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    # It says what does not fit, and never blames the contract for an input
    # of this size; nothing is cut and nothing is batched.
    assert error.message == reviewing.TOO_LARGE_MESSAGE
    assert "contract" not in error.message
    assert error.details == {"characters": len(source.user), "bound": len(source.user) - 1}


# --- Reading a review: what is refused and what is proven ------------------------------------


def test_a_clean_review_is_stored_as_the_model_gave_it_and_proves_nothing(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    model = a_review(CLEAN)
    found = reviewing.review_manuscript(
        book.trip, source, model, job=written.stand_in_job(book.trip)
    )
    assert Review.objects.count() == 1
    assert (found.number, found.issues, found.missing) == (1, [], [])
    assert found.summary == CLEAN["summary"]
    assert (found.input_hash, found.prompt_version, found.manuscript_hash) == (
        source.input_hash,
        reviewing.prompt_version(),
        source.manuscript_hash,
    )
    assert found.model_call_id == model.calls[next(iter(model.calls))].model_call_id
    assert (len(model.asked), model.asked[0]) == (1, ("l5_review", "global"))


def test_each_issue_is_stored_with_its_code_severity_unit_evidence_and_suggestion(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    said = review(
        issue("repetition", severity="minor"),
        issue("generic_filler", unit="u01", spec="note", severity="major", sources=["answer:a05"]),
        issue("voice", unit="u01", spec=None, severity="minor"),
    )
    found = reviewing.review_manuscript(
        book.trip, source, a_review(for_the(book, said)), job=written.stand_in_job(book.trip)
    )
    first, second, third = found.issues
    assert [
        (row["code"], row["severity"], row["proven"], row["proof"]) for row in found.issues
    ] == [
        ("repetition", "minor", False, None),
        ("generic_filler", "major", False, None),
        ("voice", "minor", False, None),
    ]
    assert (first["unit_ref"], first["text_spec_local_id"], first["origin"]) == (
        book.units_as["u02"],
        "story",
        "model",
    )
    assert (second["source_refs"], second["explanation"], second["suggestion"]) == (
        ["answer:a05"],
        said["issues"][1]["explanation"],
        said["issues"][1]["suggestion"],
    )
    assert (third["unit_ref"], third["text_spec_local_id"]) == (book.units_as["u01"], None)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda said: said["issues"][0].update(unit_ref="unit:nowhere"), "unit"),
        (lambda said: said["issues"][0].update(text_spec_local_id="nowhere"), "spec"),
        (lambda said: said["issues"][0].update(code="mood"), "value"),
        (lambda said: said["issues"][0].update(source_refs=["answer:nowhere"]), "source"),
    ],
)
def test_a_review_naming_what_does_not_exist_is_refused_and_nothing_is_stored(
    world, trip, change, code
):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    said = for_the(book, review(issue("unsupported_fact")))
    change(said)
    with pytest.raises(ApiError) as caught:
        reviewing.review_manuscript(
            book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
        )
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422)
    assert code in {problem["code"] for problem in error.details["problems"]}
    assert Review.objects.count() == 0


def test_a_unit_of_another_plan_of_the_trip_is_not_a_unit_of_the_plan_in_force(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    # A replan: the plan the input was built from is no longer in force.
    later = services.apply_plan(
        trip,
        book.plan_output,
        source=book.source_of_the_plan,
        model_call_id=uuid.uuid4(),
        expected_revision=trip.current_revision,
    )
    assert later.number == 2 and book.plan.superseded_by.exists()
    source = reviewing.build_review_input(book.plan, book.snapshot)
    with pytest.raises(ApiError) as caught:
        reviewing.review_manuscript(
            trip, source, a_review(for_the(book, review())), job=written.stand_in_job(trip)
        )
    assert (caught.value.status, caught.value.details) == (409, {"plan_id": str(book.plan.id)})
    assert Review.objects.count() == 0
    # The unit of the replaced plan is a reference the plan in force does not know.
    stranger = written.Book(
        world, written.another_trip(), written.sparse_plan(), written.a_sparse_snapshot()
    )
    said = for_the(book, review(issue("unsupported_fact")))
    problems, _read = reviewing.read_review(
        said, reviewing.build_review_input(stranger.plan, stranger.snapshot)
    )
    assert [(problem.code, problem.path) for problem in problems] == [
        ("unit", "$.issues[0].unit_ref")
    ]


def test_the_same_issue_reported_twice_is_refused(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    said = for_the(book, review(issue("repetition"), issue("repetition")))
    problems, _read = reviewing.read_review(said, source)
    assert [(problem.code, problem.path) for problem in problems] == [("duplicate", "$.issues[1]")]


def test_a_review_holding_a_control_character_or_a_bidi_control_is_refused(world, trip):
    """The words of a review are stored as they came: a character the records
    cannot keep as it was typed, and one that could reorder the text on the
    screen, refuse the review whole, and nothing of it is stored. Every other
    format character is kept as typed, with the line breaks a record keeps."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    said = for_the(book, review(issue("repetition", explanation="Этого нет \x00 в рассказе.")))
    with pytest.raises(ApiError) as caught:
        reviewing.review_manuscript(
            book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
        )
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422)
    assert [(problem["path"], problem["code"]) for problem in error.details["problems"]] == [
        ("$.issues[0].explanation", "text")
    ]
    assert "U+0000" in error.details["problems"][0]["message"]
    assert Review.objects.count() == 0
    # A bidi control would reorder what a person reads.
    said = for_the(book, review(summary="Проверка всей \u202e рукописи."))
    with pytest.raises(ApiError) as caught:
        reviewing.review_manuscript(
            book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
        )
    assert [(problem["path"], problem["code"]) for problem in caught.value.details["problems"]] == [
        ("$.summary", "text")
    ]
    assert "U+202E" in caught.value.details["problems"][0]["message"]
    assert Review.objects.count() == 0
    # What the records keep, they keep as it was typed: the return of a
    # multi-line remark, the joiner of a family emoji, the soft hyphen.
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"  # the joiner holds it together
    said = "Этого нет в рассказе путешественника.\rОн говорил иначе " + family
    kept = for_the(
        book,
        review(
            issue(
                "repetition",
                explanation=said,
                suggestion="Убери это место\u00ad, или замени его тем, что рассказано.",
            )
        ),
    )
    found = reviewing.review_manuscript(
        book.trip, source, a_review(kept), job=written.stand_in_job(book.trip)
    )
    [only] = found.issues
    assert only["explanation"] == said
    assert only["suggestion"] == "Убери это место\u00ad, или замени его тем, что рассказано."
    assert Review.objects.count() == 1


@pytest.mark.parametrize(
    ("text", "proven"),
    [
        (QUOTE_NOT_SAID, True),  # words in quotation marks that are in no answer
        (QUOTE_SAID, False),  # the words in quotation marks are the person's own
        (  # a joiner inside the words is no letter: the words are the person's own
            QUOTE_SAID.replace("приготовить", "приго\u00adтовить"),
            False,
        ),
    ],
)
def test_an_invented_quote_is_proven_when_the_quote_is_not_in_the_original(
    world, trip, text, proven
):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    hand_said(book, text)  # the row as a hand made it: the writer refuses these words
    source = reviewing.build_review_input(book.plan, book.snapshot)
    assert source.originals[A05] == ORIGINAL
    said = for_the(book, review(issue("invented_quote", sources=["answer:a05"])))
    found = reviewing.review_manuscript(
        book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
    )
    [model_found] = [row for row in found.issues if row["origin"] == "model"]
    assert (model_found["proven"], model_found["proof"]) == (
        proven,
        reviewing.PROOF_QUOTED if proven else None,
    )
    if proven:
        # The code says so on its own, whatever the reviewer said.
        [code_found] = [row for row in found.issues if row["origin"] == "code"]
        assert (code_found["code"], code_found["proven"], code_found["proof"]) == (
            "invented_quote",
            True,
            reviewing.PROOF_QUOTED,
        )
    else:
        # The words are the traveller's own: the code finds nothing.
        assert [row for row in found.issues if row["origin"] == "code"] == []
    # Named for the whole unit, the same quote is found in the same way.
    said = for_the(book, review(issue("invented_quote", spec=None)))
    problems, read = reviewing.read_review(said, source)
    assert problems == [] and reviewing.prove(read.issues[0], source).proven is proven


def test_a_quote_of_an_answer_another_unit_cites_is_no_invention(world, trip):
    """The words of an answer another unit cites are no invention: what the
    code compares a quotation with is every original the manuscript cites,
    not only the answers the quoting text names."""
    plan = written.sparse_plan()
    for unit in plan["units"]:
        if unit["local_id"] == "u01":
            unit["source_refs"].append("answer:a05")
        else:
            unit["source_refs"].append("answer:a01")
    book = written.Book(world, trip, plan, written.a_sparse_snapshot())
    first = written.the_first()
    first["blocks"][-1]["source_refs"] = [*first["blocks"][-1]["source_refs"], "answer:a05"]
    story = written.the_second()
    story["blocks"][0]["source_refs"] = ["answer:a01"]  # the quoting text cites a05 not
    story["blocks"][1]["source_refs"] = ["answer:a01"]
    write_the(book, u01=first, u02=story)
    # The words of a05, in the row of a text that cites a01 only: the writer
    # refuses such words at the write, so the row is the hand's.
    hand_said(book, QUOTE_SAID)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    assert A05 in source.originals  # the manuscript cites it, by the first unit
    said = for_the(book, review(issue("invented_quote")))
    found = reviewing.review_manuscript(
        book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
    )
    [model_found] = [row for row in found.issues if row["origin"] == "model"]
    assert (model_found["proven"], model_found["proof"]) == (False, None)
    # The code says so on its own: the words are in an answer it compares with.
    assert [row for row in found.issues if row["origin"] == "code"] == []


def test_an_invented_quote_nobody_can_compare_is_the_reviewers_remark(world, trip):
    """A quote the text marks as exact is word for word in a cited answer (the
    writer's own check); the reviewer who calls it invented is not proven
    right by the code."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    said = for_the(book, review(issue("invented_quote", unit="u01", spec="note")))
    [only] = reviewing.review_manuscript(
        book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
    ).issues
    assert (only["proven"], only["proof"]) == (False, None)


def protected(world, trip, *, citing: bool):
    """A book over a snapshot that protects an answer both units may cite. No
    text cites it, or the story of the second unit does."""
    snapshot = written.a_sparse_snapshot()
    snapshot["protected_refs"].append("answer:a04")
    plan = written.sparse_plan()
    for unit in plan["units"]:
        unit["source_refs"].append("answer:a04")
    book = written.Book(world, trip, plan, snapshot)
    second = written.the_second()
    if citing:
        second["blocks"][1]["source_refs"] = ["answer:a05", "answer:a04"]
    write_the(book, u02=second, one_by_one=True)
    return book


def test_missing_protected_is_proven_when_a_protected_source_is_cited_by_no_text(world, trip):
    book = protected(world, trip, citing=False)
    # The model found nothing; the code found what it must.
    found = reviewing.review_manuscript(
        book.trip,
        reviewing.build_review_input(book.plan, book.snapshot),
        a_review(for_the(book, CLEAN)),
        job=written.stand_in_job(book.trip),
    )
    [only] = found.issues
    assert (only["origin"], only["code"], only["proven"], only["proof"]) == (
        "code",
        "missing_protected",
        True,
        reviewing.PROOF_PROTECTED,
    )
    assert (only["unit_ref"], only["source_refs"], found.missing) == (
        None,
        ["answer:a04"],
        ["answer:a04"],
    )
    # What the model says of the same source is proven by the same fact.
    said = for_the(book, review(issue("missing_protected", sources=["answer:a04"])))
    source = reviewing.build_review_input(book.plan, book.snapshot)
    problems, read = reviewing.read_review(said, source)
    assert problems == []
    [model, code] = [*read.issues, *reviewing.code_issues(source)]
    assert reviewing.prove(model, source).proven is True and code.proven is True


def test_missing_protected_is_only_a_remark_when_the_source_is_cited(world, trip):
    book = protected(world, trip, citing=True)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    assert source.uncited == () and reviewing.code_issues(source) == []
    said = for_the(book, review(issue("missing_protected", sources=["answer:a04"])))
    found = reviewing.review_manuscript(
        book.trip, source, a_review(said), job=written.stand_in_job(book.trip)
    )
    [only] = found.issues
    assert (only["origin"], only["proven"], found.missing) == ("model", False, [])


def test_a_manuscript_the_writer_stored_has_no_code_origin_quotation_issue(world, trip):
    """One threshold, the writer's and the review's: a text whose quoted runs
    are the traveller's own words -- a one-word name among them -- passes the
    writer and is quoted by no issue of the code; the H1 test holds the other
    end, a run that is in no answer. And a title set in quotation marks,
    written by the writer's road, is refused at the write or named by the
    review: were the writer to store it and the code to say nothing, the
    construction this test stands on would be gone."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    story = written.the_second()
    story["blocks"][1]["text"] = (
        "Продавец предложил: «самому приготовить блинчик», и запомнился «Продавец»."
    )
    write_the(book, u02=story)
    assert book.write(story, "u02") is not None  # the writer stored it
    found = reviewing.review_manuscript(
        book.trip,
        reviewing.build_review_input(book.plan, book.snapshot),
        a_review(for_the(book, CLEAN)),
        job=written.stand_in_job(book.trip),
    )
    assert [row for row in found.issues if row["code"] == "invented_quote"] == []
    assert found.issues == []
    # T6: the construction can fail. A title whose words are in no answer,
    # sent through the writer's road: refused there, or named by the review.
    titled = written.the_second()
    titled["blocks"][0]["text"] = "Не только еда: «Совсем другие слова»"
    try:
        stored = book.write(titled, "u02")
    except ApiError as refused:
        assert (refused.code, refused.status) == ("invalid_contract", 422)
        return  # the writer's road refused it at the write
    assert stored is not None  # the writer stored it: the review names it
    named = reviewing.review_manuscript(
        book.trip,
        reviewing.build_review_input(book.plan, book.snapshot),
        a_review(for_the(book, CLEAN)),
        job=written.stand_in_job(book.trip),
    )
    quoted = [row for row in named.issues if row["code"] == "invented_quote"]
    assert quoted, "the writer stored a title in quotation marks and no issue names it"


def test_a_quotation_compared_with_the_answers_of_its_unit(world, trip):
    """A block that names no answer of its own is compared all the same, with
    the answers its unit cites -- and what the code finds there is marked for
    the human gate: proven, where it is."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    # The title's words, in the stored row: the writer refuses a quotation of
    # words its block does not cite, so the row is the hand's. The story cites
    # a05 (with an original); the title names none -- its own run is weighed
    # against the answers of its unit, a05 included.
    hand_said(book, "«Приготовьте блинчик сами!» — так и было.", unit="u02", block=0)
    found = reviewing.review_manuscript(
        book.trip,
        reviewing.build_review_input(book.plan, book.snapshot),
        a_review(for_the(book, CLEAN)),
        job=written.stand_in_job(book.trip),
    )
    [only] = found.issues
    assert (only["origin"], only["code"], only["proven"]) == ("code", "invented_quote", True)
    assert (only["unit_ref"], only["text_spec_local_id"]) == (book.units_as["u02"], "title2")


def test_quoted_runs_are_what_a_text_sets_in_quotation_marks():
    runs = reviewing.quoted_runs
    assert runs('Он сказал: «Приготовьте сами». Книга «Мастер». "two words here"') == [
        "Приготовьте сами",
        "Мастер",
        "two words here",
    ]
    assert runs(f"„Drei Worte{chr(0x201D)} und {chr(0x201C)}four words here{chr(0x201D)}") == [
        "Drei Worte",
        "four words here",
    ]
    assert runs("don't stop; 12 30") == []  # apostrophes quote nothing; digits quote nothing
    assert runs("«Один»") == ["Один"]  # one word with a letter is a quotation


# --- Storing a review ------------------------------------------------------------------------


def test_one_text_is_reviewed_once_and_a_stale_review_stores_nothing(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    first = reviewing.apply_review(
        trip, for_the(book, CLEAN), source=source, model_call_id=uuid.uuid4()
    )
    again = reviewing.apply_review(
        trip, for_the(book, CLEAN), source=source, model_call_id=uuid.uuid4()
    )
    assert again == first and Review.objects.count() == 1

    # The second unit was written again since the input was built.
    later = written.the_second()
    later["blocks"][0]["text"] = "Еда и улицы"
    book.write(later, "u02")
    with pytest.raises(ApiError) as caught:
        reviewing.apply_review(
            trip, for_the(book, CLEAN), source=source, model_call_id=uuid.uuid4()
        )
    assert caught.value.status == 409
    assert Review.objects.count() == 1

    # Another revision: nothing of the earlier revision is reviewed again.
    stale = reviewing.build_review_input(book.plan, book.snapshot)
    assert written.next_revision(book.trip) == 2
    with pytest.raises(ApiError) as caught:
        reviewing.apply_review(trip, for_the(book, CLEAN), source=stale, model_call_id=uuid.uuid4())
    assert (caught.value.status, caught.value.details) == (409, {"revision": 2})
    assert Review.objects.count() == 1


def test_a_review_is_written_once(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    found = reviewing.review_manuscript(
        book.trip, source, a_review(CLEAN), job=written.stand_in_job(book.trip)
    )
    with pytest.raises(RuntimeError):
        Review.objects.update(summary="changed")
    with pytest.raises(RuntimeError):
        found.summary = "changed"
        found.save()
    with pytest.raises(RuntimeError):
        Review.objects.delete()
    assert Review.objects.get(pk=found.pk).summary == CLEAN["summary"]
    # The rules the database keeps.
    fields = {
        "plan": book.plan,
        "number": 1,
        "model_call_id": uuid.uuid4(),
        "input_hash": source.input_hash,
        "prompt_version": source.prompt_version,
        "schema_digest": source.schema_digest,
        "manuscript_hash": source.manuscript_hash,
        "summary": "Синтетический тест.",
        "issues": [],
        "missing": [],
    }
    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(**{**fields, "number": 0})
    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(**fields)  # the same text, reviewed twice
    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(
            **{**fields, "manuscript_hash": "0" * 64, "model_call_id": uuid.uuid4(), "summary": ""}
        )


def test_a_review_is_keyed_on_the_words_and_the_citations_never_on_the_rows(world, trip):
    """R2: the same words and citations are one text, whatever row keeps them.
    The story is written again as a repair -- new rows, from another input,
    with the very same words and citations -- and the review asked of the text
    as it was built first is answered by the kept review: no 409 for rows that
    moved, and no second call of the model."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    source = reviewing.build_review_input(book.plan, book.snapshot)
    found = reviewing.review_manuscript(
        book.trip, source, a_review(for_the(book, CLEAN)), job=written.stand_in_job(book.trip)
    )
    # The same words, written again from another input (a repair's): new rows.
    said = issue("repetition", severity="minor", suggestion="Ещё раз то же самое другими словами")
    brief = manuscript.brief_of(book.plan, book.unit("u02"), units=book.units)
    repair = writing.build_write_input(
        brief,
        Snapshot(book.snapshot, trip_id=book.trip.pk, revision=book.trip.current_revision),
        issues=[said],
    )
    completer = written.Completer(
        {book.units_as["u02"]: [book.output(written.the_second(), "u02")]}
    )
    manuscript.write_unit(
        book.trip,
        repair,
        completer,
        job=written.stand_in_job(book.trip),
        expected_revision=book.trip.current_revision,
    )
    now = reviewing.manuscripts_in_force(book.plan)
    assert {row.pk for row in now.values()} != {row.pk for row in source.manuscripts}
    again = reviewing.review_manuscript(
        book.trip, source, a_review(for_the(book, CLEAN)), job=written.stand_in_job(book.trip)
    )
    assert again.pk == found.pk  # the kept review, asked for nothing a second time
    assert Review.objects.count() == 1


def test_the_rows_of_a_review_and_an_approval_leave_with_a_deleted_trip(world, trip):
    """A trip deleted by its owner takes its review and the approval of its
    text with it: the approval points at the review, and both go."""
    book = protected(world, trip, citing=False)
    found = reviewing.review_manuscript(
        book.trip,
        reviewing.build_review_input(book.plan, book.snapshot),
        a_review(for_the(book, CLEAN)),
        job=written.stand_in_job(book.trip),
    )
    approval = Approval.objects.create(
        trip=trip,
        revision=trip.revisions.get(number=1),
        user=trip.owner,
        review=found,
        input_hash=found.manuscript_hash,
    )
    assert (approval.review, approval.input_hash) == (found, found.manuscript_hash)
    with pytest.raises(IntegrityError), transaction.atomic():
        Approval.objects.create(  # one revision is approved once
            trip=trip,
            revision=approval.revision,
            user=trip.owner,
            review=found,
            input_hash=found.manuscript_hash,
        )
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert Review.objects.count() == 0 and Approval.objects.count() == 0
    assert Manuscript.objects.count() == 0
    assert Review.objects.count() == 0 and Manuscript.objects.count() == 0


# --- The input of a repair ---------------------------------------------------------------------


def test_a_repair_is_told_the_issues_and_is_never_allowed_to_repeat_them(world, trip):
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    plain = book.source_of("u02")
    said = issue(
        "repetition",
        severity="minor",
        suggestion="Не повторяй одни и те же мысли в двух частях книги подряд",
    )
    brief = manuscript.brief_of(book.plan, book.unit("u02"), units=book.units)
    source = writing.build_write_input(brief, book.snapshot, issues=[said], must_cite=[A05])
    data = json.loads(source.user)
    assert data["review_issues"] == [{name: said[name] for name in writing.ISSUE_FIELDS}]
    assert "answer:a05" in data["must_cite"] and A05 in source.sole
    # A first write has no such data, and so is not the same input.
    assert "review_issues" not in json.loads(plain.user) and plain.issues == ()
    assert plain.input_hash != source.input_hash

    repeats = book.output(written.the_second(), "u02")
    repeats["blocks"][1]["text"] = "Не повторяй одни и те же мысли в двух частях книги подряд"
    assert ("$.blocks[1].text", "repeats_issue") in written.codes(write_problems(repeats, source))
    kept = book.output(written.the_second(), "u02")
    assert "repeats_issue" not in {
        code for _path, code in written.codes(write_problems(kept, source))
    }
    # A source a write must cite is evidence the unit may cite, or it is a mistake.
    assert A05 in writing.citable_of(brief) and A04 not in writing.citable_of(brief)
    with pytest.raises(ValueError):
        writing.build_write_input(brief, book.snapshot, must_cite=[A04])
