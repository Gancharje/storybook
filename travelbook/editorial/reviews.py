"""Durable review checkpoints and publication under the draft/acquisition fences."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from uuid import UUID

from django.db import transaction

from travelbook.core.errors import THROTTLED, ApiError, conflict, unprocessable
from travelbook.editorial import l5_review, lineage, manuscripts, plans
from travelbook.editorial.lineage import content_digest as content_digest
from travelbook.editorial.lineage import identity_of as identity_of
from travelbook.editorial.models import Manuscript, ManuscriptReview, RewriteAllowance
from travelbook.gateway import runtime
from travelbook.jobs import services as jobs

CHECKPOINT = "l5_review_answer"
PENDING = "l5_review_pending"
TRANSITION = "l5_successor_transition"
ADMISSION_FIELDS = ("context_tokens", "repair_bytes")


def current(manuscript):
    """Return the latest authenticated review of this exact manuscript version."""
    try:
        with manuscripts.consumption_guard(manuscript.trip, manuscript.pk) as active:
            return lineage.current_review(active)
    except ApiError:
        return None


def prepare_request(manuscript):
    """Assemble a prospective request only from a lifecycle-eligible draft."""
    with manuscripts.consumption_guard(manuscript.trip, manuscript.pk) as active:
        prompt = l5_review.build_prompt(active)
        return prompt, identity_of(active, prompt=prompt)


def _identity(identity):
    return {key: value for key, value in identity.items() if key not in ADMISSION_FIELDS}


@transaction.atomic
def enqueue(trip, *, manuscript_id):
    """Find the original logical job before applying today's admission limits."""
    with manuscripts.consumption_guard(trip, manuscript_id) as active:
        prompt = l5_review.build_prompt(active, check_fit=False)
        identity = identity_of(active, prompt=prompt)
        existing = jobs.first_equivalent(
            trip, l5_review.OPERATION, identity, ignored_fields=ADMISSION_FIELDS
        )
        if existing is not None:
            return existing, False
        runtime.verify_text_request(prompt, response_format=l5_review.REQUEST_FORMAT)
        return jobs.enqueue(
            trip,
            operation=l5_review.OPERATION,
            payload=identity,
            revision=identity["revision"],
            prompt_version=identity["prompt_version"],
            config_version=identity["config_version"],
        )


@contextmanager
def _fences(job, identity):
    with (
        manuscripts.consumption_guard(job.trip, identity["manuscript_id"]) as manuscript,
        jobs.lease_fence(job) as row,
    ):
        if (
            row.operation != l5_review.OPERATION
            or row.payload != identity
            or row.input_hash != jobs.input_hash(identity)
            or row.revision != identity["revision"]
            or row.prompt_version != identity["prompt_version"]
            or row.config_version != identity["config_version"]
        ):
            raise conflict("The job does not name this manuscript review.")
        expected = l5_review.build_prompt(manuscript, check_fit=False)
        if identity_of(manuscript, prompt=expected) != _identity(identity):
            raise conflict("The review request identity changed.")
        yield manuscript, row


def _serial(job, row):
    authority = jobs.first_equivalent(
        job.trip, l5_review.OPERATION, _identity(row.payload), ignored_fields=ADMISSION_FIELDS
    )
    if (authority is not None and authority.pk != row.pk) or jobs.running_before(
        job.trip, l5_review.OPERATION, row.pk
    ):
        raise ApiError(
            "busy",
            "An earlier literary review job on this trip owns unfinished work.",
            THROTTLED,
            {"retry_after_seconds": 1.0},
            retryable=True,
            job_id=str(row.pk),
        )


def _find(manuscript, identity):
    record = ManuscriptReview.objects.filter(
        manuscript=manuscript, input_hash=jobs.input_hash(_identity(identity))
    ).first()
    if record is not None:
        if record.identity != _identity(identity):
            raise conflict("The accepted review identity changed.")
        return lineage.authenticate(record)
    return None


def _pending(identity):
    return {
        "identity": _identity(identity),
        "request_fingerprint": identity["request_fingerprint"],
    }


def _bad_checkpoint(message):
    return unprocessable("invalid_review_checkpoint", message)


def _check_pending(row, identity):
    if row.result.get(PENDING) != _pending(identity):
        raise _bad_checkpoint("The review request was not pinned before payment.")


def _record(manuscript, row, identity, prompt, output, ids):
    limits = prompt.text_budget
    if limits is None:
        raise _bad_checkpoint("The review admission limits are missing.")
    historical = replace(
        runtime.text_budget(l5_review.OPERATION),
        context_tokens=limits.context_tokens,
        repair_bytes=limits.repair_bytes,
    )
    expected = l5_review.build_prompt(manuscript, budget=historical)
    if expected != prompt or identity_of(manuscript, prompt=expected) != _identity(identity):
        raise _bad_checkpoint("The review request identity changed.")
    if not isinstance(ids, (list, tuple)) or len(ids) != 1:
        raise _bad_checkpoint("Supply one successful review call identity.")
    try:
        calls = [str(UUID(str(ids[0])))]
    except (ValueError, TypeError, AttributeError):
        raise _bad_checkpoint("The review call identity is invalid.") from None
    acceptance = lineage.acceptance_of(manuscript, output)
    digest = runtime.response_digest(output)
    with l5_review.request_frame():
        runtime.require_successful_calls(
            row.pk,
            expected,
            schema=l5_review.SCHEMA,
            model_call_ids=calls,
            response_hash=digest,
            historical=True,
        )
    return {
        "identity": _identity(identity),
        "request_fingerprint": identity["request_fingerprint"],
        "admission": {
            "context_tokens": limits.context_tokens,
            "repair_bytes": limits.repair_bytes,
        },
        "output": deepcopy(output),
        "response_digest": digest,
        "model_call_ids": calls,
        "acceptance": acceptance,
    }


def _recover(manuscript, row, identity):
    _check_pending(row, identity)
    answer = row.result.get(CHECKPOINT)
    if not isinstance(answer, dict):
        raise _bad_checkpoint("The job has no checkpointed review.")
    admission = answer.get("admission")
    if not isinstance(admission, dict) or set(admission) != set(ADMISSION_FIELDS):
        raise _bad_checkpoint("The review checkpoint admission limits are missing.")
    try:
        budget = replace(runtime.text_budget(l5_review.OPERATION), **admission)
    except (TypeError, ValueError):
        raise _bad_checkpoint("The review checkpoint admission limits are invalid.") from None
    prompt = l5_review.build_prompt(manuscript, budget=budget)
    record = _record(
        manuscript, row, identity, prompt, answer.get("output"), answer.get("model_call_ids")
    )
    if answer.get("response_digest") != record["response_digest"]:
        raise unprocessable("invalid_response_digest", "The checkpoint review digest changed.")
    if answer != record:
        raise _bad_checkpoint("The checkpointed review or its provenance changed.")
    return record


@transaction.atomic(durable=True)
def prepare(job, identity):
    """Authenticate accepted history first, then preflight the complete unpaid request."""
    with _fences(job, identity) as (manuscript, row):
        _serial(job, row)
        existing = _find(manuscript, identity)
        if existing is not None:
            return manuscript, existing, None
        if CHECKPOINT in row.result:
            _recover(manuscript, row, identity)
            return manuscript, None, None
        if PENDING in row.result:
            _check_pending(row, identity)
        prompt = l5_review.build_prompt(manuscript)
        if PENDING not in row.result:
            jobs.checkpoint(job, {PENDING: _pending(identity)})
        return manuscript, None, prompt


def before_attempt(job, identity, prompt):
    """Recheck the whole draft at both gateway admission fences."""
    with _fences(job, identity) as (manuscript, row):
        _serial(job, row)
        if _find(manuscript, identity) is not None or CHECKPOINT in row.result:
            raise conflict("A review is already kept for this input.")
        _check_pending(row, identity)
        expected = l5_review.build_prompt(manuscript, budget=prompt.text_budget)
        if expected != prompt or identity_of(manuscript, prompt=expected) != _identity(identity):
            raise conflict("The review request identity changed.")
        runtime.verify_text_request(prompt, response_format=l5_review.REQUEST_FORMAT)
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")


@transaction.atomic(durable=True)
def checkpoint(job, identity, prompt, output, model_call_ids):
    """Commit a settled response before attempting final publication."""
    with _fences(job, identity) as (manuscript, row):
        _serial(job, row)
        _check_pending(row, identity)
        record = _record(manuscript, row, identity, prompt, output, model_call_ids)
        if CHECKPOINT in row.result:
            if _recover(manuscript, row, identity) != record:
                raise _bad_checkpoint("This job already holds a different review.")
            return
        if _find(manuscript, identity) is not None:
            raise conflict("A review is already kept for this input.")
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")
        jobs.checkpoint(job, {CHECKPOINT: record})


@transaction.atomic(durable=True)
def apply_checkpoint(job, identity):
    """Re-read the authoritative checkpoint; no caller-supplied answer is trusted."""
    with _fences(job, identity) as (manuscript, row):
        existing = _find(manuscript, identity)
        if existing is not None:
            return existing
        _serial(job, row)
        record = _recover(manuscript, row, identity)
        kept = ManuscriptReview.objects.create(
            manuscript=manuscript,
            job_id=row.pk,
            identity=record["identity"],
            input_hash=jobs.input_hash(record["identity"]),
            admission=record["admission"],
            model_call_id=record["model_call_ids"][0],
            response_digest=record["response_digest"],
            output=record["output"],
            acceptance=record["acceptance"],
        )
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")
        return kept


def publish(job, identity, prompt, output, model_call_id):
    """Explicit settlement service; both independently committed fences apply."""
    checkpoint(job, identity, prompt, output, [model_call_id])
    return apply_checkpoint(job, identity)


def _blocker_keys(acceptance):
    return {
        (
            finding["code"],
            finding.get("unit_ref"),
            finding.get("text_spec_local_id"),
            frozenset(finding.get("source_refs", ())),
        )
        for field in ("issues", "deterministic_findings", "inherited_blockers")
        for finding in acceptance.get(field, ())
        if finding["blocking"]
    }


def _review_result(manuscript, review):
    return {
        "operation": l5_review.OPERATION,
        "manuscript_id": str(manuscript.pk),
        "review_id": str(review.pk),
        "structural_status": review.acceptance["structural_status"],
        "acceptance_limit": review.acceptance["acceptance_limit"],
        "human_approval": False,
    }


def _transition_result(row, result, successor):
    return {
        **result,
        TRANSITION: {
            "predecessor_id": str(row.pk),
            "predecessor_input_hash": row.input_hash,
            "successor_id": str(successor.pk),
            "successor_input_hash": successor.input_hash,
        },
    }


def _keep_transition(job, row, result, successor):
    kept = _transition_result(row, result, successor)
    jobs.checkpoint(job, kept)
    if not jobs.lease_is_ours(job):
        raise conflict("The predecessor acquisition is no longer held.")
    return kept


def _check_transition(row, expected):
    if any(row.result.get(key) != value for key, value in expected.items()):
        raise _bad_checkpoint("The durable successor transition changed.")
    return expected


def _successor(trip, operation, identity):
    successor = jobs.first_equivalent(
        trip, operation, identity, ignored_fields=ADMISSION_FIELDS
    )
    if successor is None or (
        successor.input_hash != jobs.input_hash(successor.payload)
        or successor.prompt_version != identity["prompt_version"]
        or successor.config_version != identity["config_version"]
    ):
        raise _bad_checkpoint("The durable successor job is missing or changed.")
    return successor


def recover_transition(job, identity):
    """Recover a committed review-to-rewrite link without requiring its parent current.

    No scheduling or paid work occurs on this path. Authenticate the kept
    review, the original checkpoint, the spent allowance and the successor's
    exact logical input under the trip and acquisition locks.
    """
    with jobs.lease_fence(job) as row:
        if TRANSITION not in row.result:
            return None
        if row.operation != l5_review.OPERATION or row.payload != identity or (
            row.input_hash != jobs.input_hash(identity)
        ):
            raise _bad_checkpoint("The predecessor review identity changed.")
        manuscript = Manuscript.objects.filter(
            trip=job.trip, pk=identity["manuscript_id"]
        ).first()
        if manuscript is None:
            raise _bad_checkpoint("The reviewed manuscript is missing.")
        with plans.consumption_guard(job.trip, manuscript.plan_id):
            accepted = _find(manuscript, identity)
            if accepted is None or accepted.job_id != row.pk or not accepted.acceptance["blocked"]:
                raise _bad_checkpoint("The predecessor review is not authenticated.")
            record = _recover(manuscript, row, identity)
            if (
                record["output"] != accepted.output
                or record["model_call_ids"] != [str(accepted.model_call_id)]
                or record["acceptance"] != accepted.acceptance
                or record["admission"] != accepted.admission
            ):
                raise _bad_checkpoint("The predecessor checkpoint differs from its review.")
            allowance = RewriteAllowance.objects.filter(
                review=accepted, generation=manuscript
            ).first()
            if allowance is None:
                raise _bad_checkpoint("The successor rewrite allowance is missing.")
            lineage.allowance_of(manuscript.plan, allowance.writing_identity)
            successor = _successor(job.trip, "l5_write", allowance.writing_identity)
            result = {
                **_review_result(manuscript, accepted),
                "state": "rewriting",
                "rewrite_job_id": str(successor.pk),
            }
            expected = _check_transition(row, _transition_result(row, result, successor))
            if not jobs.lease_is_ours(job):
                raise conflict("The predecessor acquisition is no longer held.")
            return expected


def _writing_result(manuscript, *, reused):
    return {
        "operation": "l5_write",
        "manuscript_id": str(manuscript.pk),
        "reused": reused,
        "structural_status": manuscript.acceptance["structural_status"],
        "acceptance_limit": manuscript.acceptance["acceptance_limit"],
    }


def _authenticate_replacement(row, identity, manuscript):
    if (
        row.operation != "l5_write"
        or row.payload != identity
        or row.input_hash != jobs.input_hash(identity)
        or row.prompt_version != identity["prompt_version"]
        or row.config_version != identity["config_version"]
        or manuscript.job_id != row.pk
        or manuscript.identity != identity
        or manuscript.input_hash != manuscripts.accepted_input_hash(identity)
        or "rewrite" not in identity
    ):
        raise _bad_checkpoint("The predecessor writing identity changed.")
    lineage.allowance_of(manuscript.plan, identity)
    checkpoints, acceptance = manuscripts._validated(manuscript.plan, row, identity)
    if checkpoints != manuscript.checkpoints or acceptance != manuscript.acceptance:
        raise _bad_checkpoint("The replacement differs from its authenticated checkpoints.")


@transaction.atomic(durable=True)
def schedule_replacement_review(job, identity, manuscript, *, reused):
    """Hold the writing acquisition through successor enqueue and its link commit."""
    with (
        manuscripts.consumption_guard(job.trip, manuscript.pk) as active,
        jobs.lease_fence(job) as row,
    ):
        _authenticate_replacement(row, identity, active)
        successor, _ = enqueue(job.trip, manuscript_id=active.pk)
        result = {
            **_writing_result(active, reused=reused),
            "state": "reviewing",
            "review_job_id": str(successor.pk),
        }
        return _keep_transition(job, row, result, successor)


def recover_replacement_transition(job, identity):
    """Replay a committed replacement-to-review link, never enqueue again."""
    with jobs.lease_fence(job) as row:
        if TRANSITION not in row.result:
            return None
        manuscript = Manuscript.objects.filter(
            trip=job.trip, job_id=row.pk
        ).first()
        if manuscript is None:
            raise _bad_checkpoint("The published replacement is missing.")
        with plans.consumption_guard(job.trip, manuscript.plan_id):
            _authenticate_replacement(row, identity, manuscript)
            prompt = l5_review.build_prompt(manuscript, check_fit=False)
            successor = _successor(
                job.trip, l5_review.OPERATION, identity_of(manuscript, prompt=prompt)
            )
            reused = row.result.get("reused")
            if type(reused) is not bool:
                raise _bad_checkpoint("The replacement transition is malformed.")
            result = {
                **_writing_result(manuscript, reused=reused),
                "state": "reviewing",
                "review_job_id": str(successor.pk),
            }
            expected = _check_transition(row, _transition_result(row, result, successor))
            if not jobs.lease_is_ours(job):
                raise conflict("The predecessor acquisition is no longer held.")
            return expected


def advance(job, identity, review):
    """Advance the bounded loop, keeping accepted review records on every exit.

    No PDF approval or human acknowledgement is implied. A replacement is
    always reviewed afresh, even when its text did not change.
    """
    with _fences(job, identity) as (manuscript, row):
        _serial(job, row)
        accepted = _find(manuscript, identity)
        if accepted is None or accepted.pk != review.pk:
            raise conflict("The review no longer matches the accepted record.")
        result = _review_result(manuscript, accepted)
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")
        if not accepted.acceptance["blocked"]:
            return {**result, "state": "review_clear"}
        if "rewrite" in manuscript.identity:
            allowance = lineage.allowance_of(manuscript.plan, manuscript.identity)
            parent = allowance.review.manuscript
            unchanged = content_digest(parent) == content_digest(manuscript)
            blocker = "unchanged_content" if unchanged else "rewrite_exhausted"
            repeated = _blocker_keys(allowance.review.acceptance) & _blocker_keys(
                accepted.acceptance
            )
            if not unchanged and (repeated or accepted.acceptance.get("inherited_blockers")):
                blocker = "unresolved_issues"
            return {**result, "state": "blocked", "blocker": blocker}
        try:
            rewrite, _ = manuscripts.enqueue_rewrite(manuscript.trip, review_id=review.pk)
        except ApiError as error:
            if error.code not in ("no_fit", "rewrite_exhausted"):
                raise
            return {**result, "state": "blocked", "blocker": error.code}
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")
        result.update(state="rewriting", rewrite_job_id=str(rewrite.pk))
        return _keep_transition(job, row, result, rewrite)
