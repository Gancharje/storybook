"""Helpers of the tests of L4 (PR-13); no tests of its own.

The photos, their analyses and the grouping are real (``tests.test_interview_kit``);
the plan is made from the synthetic ``pe-07`` of the handoff and the answers are
given through the interview itself, so that every answer, claim and memory an
extraction reads was written the way the person writes them. The gateway is
stood in for by ``tests.l1.Gateway``, which runs the validators the layer gave
it -- the extraction is validated exactly as ``gateway.complete`` would. No
model is called.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.utils import timezone

from tests.test_interview_kit import (
    P01,
    PROVENANCE,
    TOPIC,
    current,
    first_option,
    new_key,
    option,
    say,
    session_of,
)
from tests.test_interview_kit import (
    Book as Book,
)
from tests.test_interview_kit import (
    services as interview,
)
from travelbook.jobs import models as job_models
from travelbook.jobs import services as jobs
from travelbook.knowledge import l4, l4_job
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Claim, Evidence, Extraction, Memory

# The model the tests say L4 runs under; no model is called.
MODEL = "fixture:l4"

CUE_TEXT = "Помню свет на воде и длинный вечер."
STORY_TEXT = "Мы сидели у воды, пока не стемнело, и продавец предложил самим приготовить блинчик."


@dataclass
class Job:
    """A job as its handler sees it (``jobs.interface.Job``): the answers of
    its boundary in the payload, the revision it was made for, the attempt,
    and the lease the worker holds -- the handler asks for it before it pays,
    and keeps its checkpoints with the job."""

    trip: object
    payload: Mapping = field(default_factory=dict)
    revision: int = 1
    attempts: int = 1
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    result: Mapping = field(default_factory=dict)
    lease_owner: str = ""

    @property
    def pk(self):
        """What the services read off the row the runner claimed."""
        return self.id

    def backed(self, row) -> Job:
        """The job as the worker that claimed ``row`` holds it."""
        self.id = row.id
        self.lease_owner = row.lease_owner
        self.result = dict(row.result or {})
        return self


def run(trip, payload, gateway, *, revision=None, created_at=None, **job) -> dict:
    """The handler of L4 on a job of these answers, against a stand-in of the
    gateway. The job is made for the revision in force, unless the test names
    another one. The stand-in stands in a real row of the jobs table --
    running, with this lane's lease and the attempt's start, as a claimed row
    carries them -- because the handler honours the lease before it pays and
    keeps its checkpoints with the job. ``created_at`` backdates the row: the
    order of two jobs of a trip is the order of the boundaries that made
    them, and the attempt starts then too."""
    made_for = trip.current_revision if revision is None else revision
    versions = l4.Versions.current(MODEL)
    attempts = job.pop("attempts", 1)
    began = created_at if created_at is not None else timezone.now()
    held_until = timezone.now() + timedelta(seconds=3600)
    row, _ = job_models.Job.objects.update_or_create(
        trip=trip,
        revision=made_for,
        operation=l4.OPERATION,
        input_hash=jobs.input_hash(payload),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        defaults={
            "payload": dict(payload),
            "status": "running",
            "lease_owner": "lane-test",
            "lease_expires_at": held_until,
            "started_at": began,
            "attempts": attempts,
            "max_attempts": 4,
            "retryable": False,
            "error": "",
            "error_code": "",
            "reason": "",
            "retry_after": None,
            "finished_at": None,
        },
    )
    if created_at is not None:
        job_models.Job.objects.filter(pk=row.pk).update(created_at=created_at)
    outcome = l4_job.make_handler(gateway, model_id=MODEL)(
        Job(
            trip=trip,
            payload=payload,
            revision=made_for,
            attempts=attempts,
            id=row.id,
            result=dict(row.result or {}),
            lease_owner=row.lease_owner,
            **job,
        )
    )
    # The runner writes the end of an attempt that comes back; the stand-in
    # does the same, so that a finished run does not stand running -- an older
    # job that stands running with a live lease is one a younger defers
    # behind, and only a worker that has it in its hands holds one.
    job_models.Job.objects.filter(pk=row.pk).update(
        status="succeeded",
        finished_at=timezone.now(),
        lease_owner="",
        lease_expires_at=None,
    )
    return outcome


def boundary(book) -> dict:
    """The boundary the interview itself asks for: the state its answer sees,
    with one job enqueued for the answers the trip holds."""
    return l4_job.boundary(book.trip, session_of(book))


def payload_of(book) -> dict:
    """What the newest boundary named: the answers of the trip, references
    only."""
    return jobs.payload_of_latest(book.trip, l4.OPERATION)


def pending_of(book):
    """What a run covers now, read the way the handler reads it."""
    return l4.pending(book.trip, payload_of(book), book.trip.current_revision)


def counts(trip) -> tuple[int, ...]:
    """How many records a trip has: claims, memories, requests of L4,
    extractions applied, extractions failed, evidence rows."""
    return (
        Claim.objects.filter(trip=trip).count(),
        Memory.objects.filter(trip=trip, active=True).count(),
        trip.component_requests.filter(producer=l4.PRODUCER).count(),
        Extraction.objects.filter(trip=trip, status="applied").count(),
        Extraction.objects.filter(trip=trip, status="failed").count(),
        Evidence.objects.filter(trip=trip).count(),
    )


def applied(trip) -> Extraction:
    """The applied extraction of the trip, when it is the only one."""
    return Extraction.objects.get(trip=trip, status="applied")


def failed(trip) -> Extraction:
    """The failed extraction of the trip, when it is the only one."""
    return Extraction.objects.get(trip=trip, status="failed")


def the_claim(trip) -> Claim:
    """The claim the interview itself stored: what the person chose at the
    second stage of ``pe-07`` (its only draft)."""
    return Claim.objects.get(trip=trip, predicate="sensory")


def walk_rest(book) -> None:
    """The words of the fourth stage: the answer that ends the funnel, and
    with it the boundary the extraction is asked at."""
    say(book, text=CUE_TEXT)


def walk(book) -> Book:
    """``pe-07`` answered as a person would: a taste, the spicy dishes, the
    first photo, words of their own. The last stage's words end the funnel:
    that boundary is the extraction's."""
    option(book, "s1_taste")
    option(book, "s2_spicy")
    shown = current(book)
    assert shown["kind"] == "hero"
    say(book, asset_id=shown["photos"][0]["ref"])
    walk_rest(book)
    return book


def walked(book) -> Book:
    """``walk``, and the story of the example told besides."""
    walk(book)
    interview.story(book.trip, text=STORY_TEXT, idempotency_key=new_key())
    return book


def remember(book) -> Memory:
    """A memory of the trip, made from a story the person gave, with no
    photo: what an update later must keep."""
    kept = interview.story(book.trip, text="Долго ждали на вокзале", idempotency_key=new_key())
    return knowledge.record_memory(
        book.trip,
        summary="Дорога домой",
        answer_refs=[f"answer:{kept['answer_id']}"],
        claims=[],
        topic_refs=[book.aliases[TOPIC]],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )


# --- What the model answers ------------------------------------------------------


def action(kind: str = "finish_interview", **given) -> dict:
    """One action as the schema asks it: every member, None where there is
    nothing."""
    return {
        "type": kind,
        "target_ref": None,
        "parent_memory_ref": None,
        "new_goal": None,
        "question": None,
        "reason": "Эпизод сохранён.",
        "replace_unstarted_funnel_ref": None,
    } | given


def claim_entry(
    local_id: str,
    subject: str,
    scope: str,
    predicate: str,
    value: Any,
    *,
    certainty: str = "stated",
    sources: list[str],
    excerpt: str | None = None,
) -> dict:
    """One claim of a response, as the contract of L4 carries it."""
    return {
        "local_id": local_id,
        "subject_ref": subject,
        "scope_ref": scope,
        "predicate": predicate,
        "value": value,
        "certainty": certainty,
        "source_refs": list(sources),
        "exact_excerpt": excerpt,
    }


def memory_entry(
    local_id: str,
    answers: list[str],
    summary: str,
    *,
    existing: str | None = None,
    claim_refs: list[str] | None = None,
    topic_refs: list[str] | None = None,
    events: list[str] | None = None,
    contexts: list[str] | None = None,
    constraints: list[str] | None = None,
    priority: str = "high",
) -> dict:
    """One memory of a response, as the contract of L4 carries it."""
    return {
        "local_id": local_id,
        "existing_ref": existing,
        "original_answer_refs": list(answers),
        "summary": summary,
        "claim_refs": list(claim_refs or ()),
        "topic_refs": list(topic_refs or ()),
        "event_asset_ids": list(events or ()),
        "context_asset_ids": list(contexts or ()),
        "visual_constraints": list(constraints or ()),
        "priority": priority,
    }


def scene_entry(local_id: str, subject: str, memory_ref: str, sources: list[str]) -> dict:
    """The request of the handoff's example -- the scene of an episode that
    says only what was offered, never what happened next."""
    return {
        "local_id": local_id,
        "type": "V08",
        "role": "scene",
        "subject_ref": subject,
        "scope_ref": memory_ref,
        "source_refs": list(sources),
        "description": "Продавец предлагает приготовить блинчик; только предложение",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {
            "memory_ref": memory_ref,
            "description": "Продавец предложил приготовить блинчик, реакция неизвестна",
            "constraints": ["Не изображать последующее действие как факт"],
        },
    }


def response(
    *,
    claims: list = (),
    memories: list = (),
    requests: list = (),
    act: dict | None = None,
    fallbacks: list = (),
) -> dict:
    """One output of L4: the five members the contract asks for, nothing else."""
    return {
        "claims": list(claims),
        "memories": list(memories),
        "requests": list(requests),
        "action": act if act is not None else action(),
        "fallback_actions": list(fallbacks),
    }


__all__ = [
    "CUE_TEXT",
    "MODEL",
    "P01",
    "STORY_TEXT",
    "Book",
    "Job",
    "action",
    "applied",
    "boundary",
    "claim_entry",
    "counts",
    "failed",
    "first_option",
    "memory_entry",
    "payload_of",
    "pending_of",
    "remember",
    "response",
    "run",
    "scene_entry",
    "the_claim",
    "walk",
    "walked",
]
