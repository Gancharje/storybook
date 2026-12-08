"""Stand-ins for what PR-18 is written against and what this worktree does not
hold yet.

* The job services and the registry of PR-05: the same names over an
  in-memory list, with the rules the contract fixes -- one logical key is one
  job; a handler's 409 ends its job as stale; a job that finishes after the
  revision moved ends stale and drops its result. ``Queue.run`` and
  ``Queue.drain`` do what the runner does, so that a test drives a flow
  through the registered handlers and nowhere else.
* The request record of the trips of PR-04: the names the editorial flow
  reaches (``editorial.idempotency``) over an in-memory table -- the same key
  and the same content give the kept answer, the same key and other content
  is 409.
* The ``complete`` of the gateway (``Scripted``): answers scripted per
  operation and selector, one per call in order. A job that asks for the same
  selector again gets the answer it already had, as the gateway replays a
  stored answer for a job delivered twice (PR-06).

Nothing here is the output of a live model: a test feeds fixtures.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import uuid
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace

from travelbook.contracts.problems import refusal
from travelbook.core import errors

QUEUED, RUNNING, DONE, FAILED, STALE, CANCELLED = (
    "queued",
    "running",
    "done",
    "failed",
    "stale",
    "cancelled",
)

KEY_MESSAGE = (
    "Send an Idempotency-Key header with 1 to 128 characters: no spaces and no control characters."
)
KEY_USED_MESSAGE = "This Idempotency-Key was used for another request."
EXPECTED_REVISION_MESSAGE = "expected_revision is the number of a revision: a whole number from 1."


class Job:
    """One job: what its handler sees (``id``, ``trip``, ``revision``,
    ``payload``, ``attempts``, ``result``) and what the runner keeps of it."""

    def __init__(self, trip, operation, payload, revision, key):
        self.id = uuid.uuid4()
        self.operation = operation
        self.revision = revision
        self.payload = {} if payload is None else dict(payload)
        self.key = key
        self.trip = trip
        self.attempts = 0
        self.result = None
        self.status = QUEUED
        self.error = None

    @property
    def trip_id(self):
        return self.trip.id

    def report(self) -> dict:
        return {
            "id": str(self.id),
            "operation": self.operation,
            "revision": self.revision,
            "status": self.status,
            "attempts": self.attempts,
            "error": self.error,
            "payload": dict(self.payload),
            "result": None if self.result is None else dict(self.result),
        }

    def __repr__(self) -> str:  # pragma: no cover - what a failure prints
        return f"<Job {self.operation} {self.status} rev {self.revision} {self.payload}>"


class Queue:
    """The job services and the registry over one in-memory list."""

    def __init__(self):
        self.jobs: list[Job] = []
        self.handlers: dict = {}
        self.retried: list[uuid.UUID] = []

    # --- the registry ---------------------------------------------------------------

    def register(self, operation, handler) -> None:
        self.handlers[operation] = handler

    def handler_for(self, operation):
        return self.handlers[operation]

    # --- the services ----------------------------------------------------------------

    @staticmethod
    def logical_key(trip, operation, payload, revision, prompt_version, config_version) -> tuple:
        """What makes two enqueues one job: the trip, the operation, the
        revision and what the job is about."""
        return (
            trip.id,
            operation,
            revision,
            json.dumps(
                {} if payload is None else payload, sort_keys=True, ensure_ascii=False, default=str
            ),
            prompt_version,
            config_version,
        )

    def _find(self, wanted) -> Job:
        if isinstance(wanted, Job):
            return wanted
        ident = uuid.UUID(str(wanted))
        return next(job for job in self.jobs if job.id == ident)

    def enqueue(
        self,
        trip,
        *,
        operation,
        payload=None,
        revision=None,
        prompt_version="",
        config_version="",
        run_after=None,
    ):
        revision = trip.current_revision if revision is None else revision
        key = self.logical_key(trip, operation, payload, revision, prompt_version, config_version)
        # A job that exists is answered as it is, whatever its state -- ended
        # or not -- as the runner answers it: only its retry makes it run
        # again.
        found = next((job for job in self.jobs if job.key == key), None)
        if found is not None:
            return found, False
        job = Job(trip, operation, payload, revision, key)
        self.jobs.append(job)
        return job, True

    def checkpoint(self, job, data) -> None:
        self._find(job).result = data

    def progress(self, trip) -> dict:
        return {"jobs": [job.report() for job in self.jobs if job.trip_id == trip.id]}

    def retry(self, trip, job_id) -> Job:
        """Make the failed job run again -- a failed one, a cancelled one and
        a stale one of the revision in force, as the runner allows; the
        attempts are kept and nothing else is restarted."""
        found = self._find(job_id)
        if found.status in (QUEUED, RUNNING, DONE):
            raise errors.conflict("Only a step that ended can be tried again.")
        if found.trip_id != trip.id or found.revision != trip.current_revision:
            raise errors.conflict("The job was made for another revision of the trip.")
        found.status, found.error = QUEUED, None
        self.retried.append(found.id)
        return found

    def cancel(self, job) -> None:
        found = self._find(job)
        if found.status in (QUEUED, RUNNING):
            found.status = CANCELLED

    def cancel_all(self, trip) -> None:
        for job in self.jobs:
            if job.trip_id == trip.id:
                self.cancel(job)

    def revision_advanced(self, trip, revision: int) -> None:
        """The trip moved to ``revision``: what was still to run for an earlier
        one is stale from now on."""
        for job in self.jobs:
            if (
                job.trip_id == trip.id
                and job.revision < revision
                and job.status
                in (
                    QUEUED,
                    RUNNING,
                )
            ):
                job.status = STALE

    # --- what the runner does --------------------------------------------------------

    def run(self, job) -> Job:
        """Run one job as the runner does: the trip is read again, the handler
        is called, and what it answers is kept unless the revision moved or
        the handler said 409 -- then the job is stale and keeps nothing. Any
        other refusal of the handler fails the job with what it said."""
        found = self._find(job)
        found.attempts += 1
        found.status = RUNNING
        found.trip = type(found.trip).objects.get(pk=found.trip_id)
        try:
            result = self.handlers[found.operation](found)
        except errors.ApiError as error:
            if error.status == errors.CONFLICT:
                found.status, found.result, found.error = STALE, None, None
            else:
                found.status, found.error = FAILED, error.payload()
            return found
        if found.status == STALE:  # the revision moved while it ran
            found.result = None
            return found
        found.result, found.status = dict(result), DONE
        return found

    def drain(self, limit: int = 200) -> int:
        """Run every queued job, in the order they were made, until none is
        left: returns how many ran."""
        ran = 0
        while (job := next((job for job in self.jobs if job.status == QUEUED), None)) is not None:
            assert ran < limit, "the flow does not come to an end"
            self.run(job)
            ran += 1
        return ran

    def of(self, trip, operation=None) -> list[Job]:
        return [
            job
            for job in self.jobs
            if job.trip_id == trip.id and (operation is None or job.operation == operation)
        ]


@dataclass(frozen=True)
class Answer:
    """What a request that changes a trip is answered with, as PR-04 keeps it."""

    status: int
    body: dict
    replayed: bool = False


class Requests:
    """The request record of the trips (PR-04) over an in-memory table: the
    names ``editorial.idempotency`` reaches, with the rules of the record."""

    def __init__(self):
        self.rows: dict[tuple, dict] = {}

    def _idempotency_key(self, value) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,128}", value) is None:
            raise errors.invalid(KEY_MESSAGE, {"Idempotency-Key": [KEY_MESSAGE]})
        return value

    def _expected_revision(self, value) -> int | None:
        if value is None or value == "":
            return None
        text = str(value)
        if not re.fullmatch(r"[0-9]{1,5}", text) or int(text) < 1:
            raise errors.invalid(
                EXPECTED_REVISION_MESSAGE, {"expected_revision": [EXPECTED_REVISION_MESSAGE]}
            )
        return int(text)

    def _fingerprint(self, *parts) -> str:
        text = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("ascii")).hexdigest()

    def _answered(self, user, trip, key: str):
        row = self.rows.get((user.pk, trip.pk, key))
        return None if row is None else SimpleNamespace(**row)

    def _replayed(self, earlier, fingerprint: str) -> Answer:
        if earlier.fingerprint != fingerprint:
            raise errors.conflict(KEY_USED_MESSAGE, {"Idempotency-Key": [KEY_USED_MESSAGE]})
        return Answer(earlier.status, earlier.response, replayed=True)

    def _remember(self, user, trip, key: str, fingerprint: str, answer: Answer) -> None:
        self.rows[(user.pk, trip.pk, key)] = {
            "fingerprint": fingerprint,
            "status": answer.status,
            "response": answer.body,
        }

    Answer = Answer


class Scripted:
    """The ``complete`` of the gateway, for a flow. Answers are fed per
    ``(operation, selector)`` and are used one per call, in order. A job that
    asks for the same selector again gets the answer it already had."""

    REFUSAL = "The output does not satisfy the contract."

    def __init__(self, answers=None):
        self.answers: dict[tuple[str, str], list] = {
            key: list(outputs) for key, outputs in (answers or {}).items()
        }
        self.asked: list[tuple[str, str]] = []  # (operation, selector) of each model call
        self.prompts: list = []  # the prompt of each model call
        self.calls: dict[tuple, object] = {}
        self.on_call = None  # a test may set it: called with (prompt, job) before the answer
        self.refused: list = []

    def feed(self, operation: str, selector: str, *outputs: dict) -> None:
        """Stand in the next answers of one kind of call."""
        self.answers.setdefault((operation, selector), []).extend(outputs)

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None):
        key = (job.id if job is not None else None, prompt.operation, prompt.selector)
        if key in self.calls:
            return self.calls[key]
        outputs = self.answers.get((prompt.operation, prompt.selector))
        assert outputs, f"nothing stands in for {prompt.operation} {prompt.selector}"
        output = outputs.pop(0)
        if isinstance(output, BaseException):  # a call that fails, as a call can
            self.asked.append((prompt.operation, prompt.selector))
            raise output
        problems = list(validate(output))
        if problems:
            self.refused.append((prompt.operation, prompt.selector, problems))
            raise refusal(problems, message=self.REFUSAL)
        if self.on_call is not None:
            self.on_call(prompt, job)
        answer = SimpleNamespace(data=output, model_call_id=uuid.uuid4())
        self.asked.append((prompt.operation, prompt.selector))
        self.prompts.append(prompt)
        self.calls[key] = answer
        return answer


def install(monkeypatch) -> SimpleNamespace:
    """Put the stand-ins where production reads PR-05 and PR-04, for one
    test: the two job modules under their names in ``sys.modules`` and on the
    jobs package, the request record as the helpers of the trips service."""
    import travelbook.jobs as jobs_package
    from travelbook.trips import services as trips_services

    queue = Queue()
    services = ModuleType("travelbook.jobs.services")
    for name in (
        "enqueue",
        "checkpoint",
        "progress",
        "retry",
        "cancel",
        "cancel_all",
        "revision_advanced",
    ):
        setattr(services, name, getattr(queue, name))
    registry = ModuleType("travelbook.jobs.registry")
    registry.register, registry.handler_for = queue.register, queue.handler_for
    monkeypatch.setitem(sys.modules, "travelbook.jobs.services", services)
    monkeypatch.setitem(sys.modules, "travelbook.jobs.registry", registry)
    monkeypatch.setattr(jobs_package, "services", services, raising=False)
    monkeypatch.setattr(jobs_package, "registry", registry, raising=False)

    requests = Requests()
    for name in (
        "_idempotency_key",
        "_expected_revision",
        "_fingerprint",
        "_answered",
        "_replayed",
        "_remember",
    ):
        monkeypatch.setattr(trips_services, name, getattr(requests, name), raising=False)
    monkeypatch.setattr(trips_services, "Answer", Answer, raising=False)
    return SimpleNamespace(jobs=services, registry=registry, requests=requests, queue=queue)


__all__ = [
    "CANCELLED",
    "DONE",
    "FAILED",
    "QUEUED",
    "RUNNING",
    "STALE",
    "Answer",
    "Job",
    "Queue",
    "Requests",
    "Scripted",
    "install",
]
