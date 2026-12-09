"""Stand-ins for what PR-18 is written against and what this worktree does not
hold yet.

* The job services and the registry of PR-05: the same names over an
  in-memory list, with the rules the runner of main fixes --
  ``travelbook.jobs.services`` and ``travelbook.jobs.runner``: one logical
  key is one job, and a job that exists is answered as it is, whatever its
  state, until its retry makes it run again; a handler's 409 ends its job as
  stale; a job that finishes after the revision moved ends stale and drops
  its result; a failed attempt carries a message, a code and whether the
  runner would ask it again on its own (a refused output is not asked again
  on its own, and is still the person's to retry); ``progress`` reports what
  main's reports -- the counts, the running, the failed newest first, the
  newest job of each operation -- and nothing of payloads or results.
  ``Queue.run`` and ``Queue.drain`` do what the runner does, so that a test
  drives a flow through the registered handlers and nowhere else.
* The request record of the trips of PR-04: the names the editorial flow
  reaches (``editorial.idempotency``) over an in-memory table -- the same key
  and the same content give the kept answer, the same key and other content
  is 409.
* The ``complete`` of the gateway (``Scripted``): answers scripted per
  operation and selector, one per call in order. A job that asks for the
  same selector again gets the answer it already had, as the gateway replays
  a stored answer for a job delivered twice (PR-06); a call that was refused
  or failed is made again when the job is retried, as PR-06 numbers the
  attempts of a logical call per run.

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

from django.utils import timezone

from travelbook.contracts.problems import refusal
from travelbook.core import errors
from travelbook.core.clock import iso

# The values of ``travelbook.jobs.models.Status`` on main, as the report of a
# job spells them.
QUEUED, RUNNING, SUCCEEDED, FAILED, PAUSED, CANCELED, STALE = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "paused",
    "canceled",
    "stale",
)
STATUSES = (QUEUED, RUNNING, SUCCEEDED, FAILED, PAUSED, CANCELED, STALE)
# The jobs a person or the gateway can still act on, and the ones its retry
# may make to run again (``travelbook.jobs.services``).
OPEN = (QUEUED, RUNNING, FAILED, PAUSED)
TO_RETRY = (FAILED, CANCELED, STALE)
MAX_ATTEMPTS = 3

KEY_MESSAGE = (
    "Send an Idempotency-Key header with 1 to 128 characters: no spaces and no control characters."
)
KEY_USED_MESSAGE = "This Idempotency-Key was used for another request."
EXPECTED_REVISION_MESSAGE = "expected_revision is the number of a revision: a whole number from 1."

# The order the rows were made in, as the pk of the database is: the ids are
# uuids, and their sort is no order of creation.
_MADE = 0


class Job:
    """One job: what its handler sees (``id``, ``trip``, ``revision``,
    ``payload``, ``attempts``, ``result``) and what the runner keeps of it."""

    def __init__(self, trip, operation, payload, revision, key):
        global _MADE
        _MADE += 1
        self.seq = _MADE
        self.id = uuid.uuid4()
        self.operation = operation
        self.revision = revision
        self.payload = {} if payload is None else dict(payload)
        self.key = key
        self.trip = trip
        self.attempts = 0
        self.max_attempts = MAX_ATTEMPTS
        self.result = None
        self.status = QUEUED
        self.error = None  # what the handler refused with, as the API carries it
        self.error_code = ""
        self.retryable = False
        self.reason = ""  # what a pause keeps for the person
        self.created_at = iso(timezone.now())
        self.started_at = None
        self.finished_at = None

    @property
    def trip_id(self):
        return self.trip.id

    def report(self) -> dict:
        """One job as the runner of main shows it
        (``travelbook.jobs.services.FIELDS``): what the API and the page
        show, and nothing of the payload or of what a paid call kept."""
        failed = isinstance(self.error, dict)
        return {
            "id": str(self.id),
            "operation": self.operation,
            "revision": self.revision,
            "status": self.status,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "retryable": self.retryable,
            "retry_after": None,
            "run_after": None,
            "error": self.error.get("message", "") if failed else "",
            "error_code": self.error.get("code", "") if failed else self.error_code,
            "reason": self.reason,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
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

    def lease_is_ours(self, job) -> None:
        """409 when this worker no longer holds the job (main's fence read):
        a handler runs it before the work that cannot be taken back -- a
        paid call, a write."""
        found = self._find(job)
        if found.status != RUNNING:
            raise errors.conflict("The job is no longer held by this worker.")

    def progress(self, trip) -> dict:
        """Where the jobs of the revision in force are, as the runner of main
        reports it: how many are in each status, the ones running, the ones
        failed -- newest first -- and the newest job of each operation."""
        revision = trip.current_revision
        rows = [
            dict(job.report(), seq=job.seq)
            for job in self.jobs
            if job.trip_id == trip.id and job.revision == revision
        ]
        counts = dict.fromkeys(STATUSES, 0)
        for row in rows:
            counts[row["status"]] += 1
        running = [
            {
                "id": row["id"],
                "operation": row["operation"],
                "attempts": row["attempts"],
                "started_at": row["started_at"],
            }
            # ``started_at``, ``pk`` (main's ``progress``).
            for row in sorted(
                (row for row in rows if row["status"] == RUNNING),
                key=lambda row: (row["started_at"] or "", row["seq"]),
            )
        ]
        # ``-finished_at``, ``pk`` (main's ``progress``): newest finished
        # first, and rows that ended together in the order they were made.
        failed = sorted(
            (row for row in rows if row["status"] == FAILED),
            key=lambda row: row["seq"],
        )
        failed.sort(key=lambda row: row["finished_at"] or "", reverse=True)
        latest = {}
        for row in sorted(rows, key=lambda row: (row["created_at"], row["seq"])):
            latest[row["operation"]] = row
        return {
            "revision": revision,
            "counts": counts,
            "running": running,
            "failed": failed,
            "latest": latest,
        }

    def jobs_of(self, trip, operation=None) -> list[dict]:
        """The jobs of the revision in force of the trip, newest first, as
        the runner of main shows them. ``operation`` narrows the question to
        one operation, or to a tuple of them -- the filter by operation that
        the real services of PR-05 are asked for at the rebase."""
        revision = trip.current_revision
        rows = [
            job.report()
            for job in self.jobs
            if job.trip_id == trip.id
            and job.revision == revision
            and (operation is None or job.operation in operation)
        ]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]), reverse=True)

    def retry(self, trip, job_id) -> Job:
        """Make the failed job run again -- a failed one, a cancelled one and
        a stale one of the revision in force, as the runner allows; the
        attempts are kept, and nothing else is restarted. A job that is not
        the trip's, or is no job, is 404 (main's ``_locked``); a paused one is
        409 (it is resumed), one that cannot be retried or was made for a
        revision the trip left is 409 too."""
        found = next((job for job in self.jobs if str(job.id) == str(job_id)), None)
        if found is None or found.trip_id != trip.id:
            raise errors.not_found()
        if found.status == PAUSED:
            raise errors.conflict("The job is paused; resume it instead.")
        if found.status not in TO_RETRY:
            raise errors.conflict("This job cannot be retried now.")
        if found.revision != trip.current_revision:
            raise errors.conflict("The job was made for another revision of the trip.")
        found.status, found.error, found.error_code = QUEUED, None, ""
        found.retryable, found.finished_at = False, None
        self.retried.append(found.id)
        return found

    def resume(self, trip, job_id) -> Job:
        """Queue the paused job again, as the runner of main does: what the
        pause kept is cleared, and the job waits for its message as any
        queued one does. A job that is not the trip's, or is no job, is 404
        (main's ``_locked``); a paused one of a revision the trip left is
        409, and so is one that is not paused at all."""
        found = next((job for job in self.jobs if str(job.id) == str(job_id)), None)
        if found is None or found.trip_id != trip.id:
            raise errors.not_found()
        if found.status != PAUSED:
            raise errors.conflict("This job is not paused; there is nothing to resume.")
        if found.revision != trip.current_revision:
            raise errors.conflict("The job was made for another revision of the trip.")
        found.status = QUEUED
        found.error, found.error_code, found.reason = None, "", ""
        found.retryable, found.finished_at = False, None
        return found

    def cancel(self, job) -> None:
        found = self._find(job)
        if found.status in OPEN:
            found.status = CANCELED
            found.finished_at = iso(timezone.now())

    def cancel_all(self, trip) -> None:
        for job in self.jobs:
            if job.trip_id == trip.id and job.status in OPEN:
                self.cancel(job)

    def revision_advanced(self, trip, revision: int) -> None:
        """The trip moved to ``revision``: what was still to run for an earlier
        one is stale from now on -- a job queued or paused, and a failed one
        that waited to be asked again. A job that is running is not touched
        (main's ``revision_advanced``): it ends stale when it finishes, by the
        fence of the runner."""
        for job in self.jobs:
            if job.trip_id != trip.id or job.revision >= revision:
                continue
            if job.status in (QUEUED, PAUSED) or (job.status == FAILED and job.retryable):
                job.status = STALE
                job.finished_at = iso(timezone.now())

    # --- what the runner does --------------------------------------------------------

    def run(self, job) -> Job:
        """Run one job as the runner does: the trip is read again, the handler
        is called, and what it answers is kept by the fence of the runner --
        the trip is read again at the end, and a job whose trip moved on, was
        deleted, or is no longer the running row (cancel), writes nothing: it
        ends stale, or is left as it is. The handler's 409 ends the job stale
        and keeps nothing. A refusal of the handler fails the job with what it
        said: a refused output (422) and an error that says so are not asked
        again on their own, and everything else waits for another attempt --
        the runner's own (``drain``) while the attempts last."""
        found = self._find(job)
        found.attempts += 1
        found.status = RUNNING
        found.started_at = iso(timezone.now())
        found.finished_at = None
        found.trip = type(found.trip).objects.get(pk=found.trip_id)
        now = iso(timezone.now())
        refused = None
        try:
            result = self.handlers[found.operation](found)
        except errors.ApiError as error:
            result, refused = None, error
        if found.status != RUNNING:  # fenced: it is no longer the running row
            return found
        fresh = type(found.trip).objects.get(pk=found.trip_id)
        if not fresh.active or fresh.current_revision != found.revision:
            found.status, found.result, found.error, found.error_code = STALE, None, "", ""
            found.retryable, found.finished_at = False, now
            return found
        if refused is not None:
            if refused.status == errors.CONFLICT:
                found.status, found.result, found.error, found.error_code = STALE, None, "", ""
            else:
                found.status = FAILED
                found.error = refused.payload()
                found.error_code = refused.code
                found.retryable = refused.status != errors.UNPROCESSABLE and refused.retryable
            found.finished_at = now
            return found
        found.result, found.status = dict(result), SUCCEEDED
        found.retryable, found.finished_at = False, now
        return found

    def drain(self, limit: int = 200) -> int:
        """Run every queued job, in the order they were made, and ask every
        failed attempt again that the runner asks on its own -- a retryable
        failure whose attempts are not used up -- until none is left: returns
        how many ran. A refused output is not asked again on its own; it is
        the person's to retry."""
        ran = 0
        while (
            job := next(
                (
                    job
                    for job in self.jobs
                    if job.status == QUEUED
                    or (job.status == FAILED and job.retryable and job.attempts < job.max_attempts)
                ),
                None,
            )
        ) is not None:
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
    ``(operation, selector)`` and are used one per call, in order. Within one
    run of a job, a call that asks for the same selector again gets the
    answer that run already had; every other run of the same job -- a retry
    as much as a redelivery -- is asked and answered anew, for PR-06 numbers
    the attempts of a logical call per run and a run stores its answer for
    itself alone. What was refused or failed left nothing stored in any
    case."""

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
        self.still_held: list = []  # what the gateway was handed as the runner's fence read

    def feed(self, operation: str, selector: str, *outputs: dict) -> None:
        """Stand in the next answers of one kind of call."""
        self.answers.setdefault((operation, selector), []).extend(outputs)

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.still_held.append(still_held)
        # The replay is per run: the attempts of a logical call are numbered
        # per run (PR-06), so a second run of the same job is a second call.
        key = (
            job.id if job is not None else None,
            job.attempts if job is not None else None,
            prompt.operation,
            prompt.selector,
        )
        if key in self.calls:
            return self.calls[key]
        outputs = self.answers.get((prompt.operation, prompt.selector))
        assert outputs, f"nothing stands in for {prompt.operation} {prompt.selector}"
        output = outputs.pop(0)
        # A refused output is an ask all the same: the call was made, and the
        # attempt of a logical call is numbered per run (PR-06), so the retry
        # of the job is answered anew.
        self.asked.append((prompt.operation, prompt.selector))
        if isinstance(output, BaseException):  # a call that fails, as a call can
            raise output
        problems = list(validate(output))
        if problems:
            self.refused.append((prompt.operation, prompt.selector, problems))
            raise refusal(problems, message=self.REFUSAL)
        if self.on_call is not None:
            self.on_call(prompt, job)
        answer = SimpleNamespace(data=output, model_call_id=uuid.uuid4())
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
        "lease_is_ours",
        "progress",
        "jobs_of",
        "retry",
        "resume",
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
    "CANCELED",
    "FAILED",
    "OPEN",
    "PAUSED",
    "QUEUED",
    "RUNNING",
    "STALE",
    "STATUSES",
    "SUCCEEDED",
    "TO_RETRY",
    "Answer",
    "Job",
    "Queue",
    "Requests",
    "Scripted",
    "install",
]
