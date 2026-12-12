"""The explicitly consented generation flow, recovered by the job reconciler.

One flow per revision/corpus fence. The snapshot, plan job and receipt are
committed together. Subsequent allocations and links share the trip lock.
No model transport, rendering, or implicit approval belongs in this module.
"""

from copy import deepcopy
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone

from travelbook.core.errors import ApiError, conflict, invalid, unprocessable
from travelbook.editorial import l5_review, lineage, manuscripts, plans, reviews, snapshot
from travelbook.editorial.models import Generation, Manuscript, RewriteAllowance
from travelbook.interview import corpus as interview_corpus
from travelbook.interview import services as interview
from travelbook.jobs import registry
from travelbook.jobs import services as jobs
from travelbook.trips import corpus
from travelbook.trips import services as trips

STAGES = ("plan", "writing", "review", "rewrite", "re_review")
OPERATIONS = {
    "plan": "l5_plan",
    "writing": "l5_write",
    "review": "l5_review",
    "rewrite": "l5_write",
    "re_review": "l5_review",
}
TERMINAL = ("ready", "blocked", "stale")
BOUNDARY = "boundary:"
SUPERSEDED = (
    "The generation execution identity changed: a newer manuscript superseded it. "
    "Change the source material before generating again."
)


def _revision(data):
    number = data.get("expected_revision")
    if type(number) is not int or number < 1:
        raise invalid("Supply the expected revision as a positive integer.")
    return number


def _receipt(user, trip_id, key, name, data, change):
    # Authorization before examining receipt identity; receipt before mutable
    # state, consent, revision, closure or eligibility checks.
    trips.get_trip(user, trip_id)
    key = trips.idempotency_key(key)
    try:
        body_hash = jobs.input_hash(data)
    except (ValueError, TypeError, RecursionError):
        raise invalid("Send a valid JSON command.") from None
    fingerprint = trips.request_fingerprint(name, str(trip_id), body_hash)
    return trips.answer_request(user, trip_id, key, fingerprint, change)


def _for_fence(trip, revision, marker):
    return Generation.objects.filter(trip=trip, revision=revision, corpus_generation=marker).first()


def _guard(flow):
    kept = flow.snapshot
    if kept.trip_id != flow.trip_id or kept.revision.number != flow.revision:
        raise conflict("The generation snapshot identity changed.")
    return snapshot.publication_guard(
        flow.trip,
        snapshot_id=kept.pk,
        version=kept.version,
        digest=kept.digest,
        expected_revision=flow.revision,
        expected_corpus_generation=flow.corpus_generation,
    )


def _pending_protection(trip, kept):
    protected = set(kept.document["protected_refs"])
    for memory in kept.document["memories"]:
        if memory["ref"] in protected:
            protected.update(memory["original_answer_refs"])
    pending = interview_corpus.pending_protected(trip, protected)
    if pending:
        raise unprocessable(
            "protected_extraction_pending",
            "Complete extraction of the protected story before generating.",
            {"source_refs": pending},
        )


def _job_ids(flow):
    return [flow.links[stage] for stage in STAGES if stage in flow.links]


def _started(flow):
    return trips.Answer(
        202,
        {
            "trip_id": str(flow.trip_id),
            "generation_id": str(flow.pk),
            "revision": flow.revision,
            "corpus_generation": flow.corpus_generation,
            "job_id": flow.links.get(flow.stage),
            "job_ids": _job_ids(flow),
            "stage": flow.stage,
            "state": "boundary_retry" if _boundary_failed(flow) else flow.stage,
        },
    )


def _boundary_failed(flow):
    return flow.stage in STAGES and flow.blocker.startswith(BOUNDARY)


def _superseded(flow, row=None):
    """Distinguish immutable publication history from reversible admission failures.

    Called under the trip lock. Compare persisted versions, not current(),
    which may temporarily refuse a draft. The review's own durable rewrite
    successor is legitimate even if it publishes before its predecessor ends.
    """
    drafts = Manuscript.objects.filter(trip=flow.trip, plan__snapshot_id=flow.snapshot_id)
    if flow.stage in ("writing", "rewrite", "review", "re_review"):
        if row is None:
            row = _stage_job(flow)
        if flow.stage in ("writing", "rewrite"):
            pinned = drafts.filter(input_hash=manuscripts.accepted_input_hash(row.payload)).first()
        else:
            pinned = drafts.filter(pk=row.payload["manuscript_id"]).first()
    elif flow.review_id is not None:
        pinned = drafts.filter(pk=flow.review.manuscript_id).first()
    else:
        return False
    if pinned is None:
        return False
    latest = drafts.order_by("-version").first()
    if latest.version <= pinned.version:
        return False
    if flow.stage == "review" and reviews.TRANSITION in row.result:
        allowance = RewriteAllowance.objects.filter(
            generation=pinned, review__job_id=row.pk
        ).first()
        if allowance is not None:
            # This exception is only for the exact allocated replacement;
            # normal transition recovery still authenticates the link and calls.
            return latest.input_hash != manuscripts.accepted_input_hash(
                allowance.writing_identity
            )
    return True


def _require_existing_flow(flow):
    """Refuse an obsolete execution rather than silently allocate another lineage."""
    if flow.stage == "stale" or _superseded(flow):
        raise conflict(SUPERSEDED)
    if (
        flow.review_id is not None
        and flow.stage in ("ready", "blocked")
        and _current_review(flow) is None
    ):
        raise conflict("The generation execution identity changed; review the current draft.")
    if flow.stage in STAGES and not _boundary_failed(flow):
        row = _stage_job(flow, locked=True)
        if row.status == "stale":
            raise conflict("The generation execution identity changed; retry the pinned stage.")
        if flow.stage == "plan" and plans.identity_of(flow.snapshot) != row.payload:
            raise conflict("The generation execution identity changed.")


def start(user, trip_id, data, *, idempotency_key):
    def once(trip):
        if set(data) - {"expected_revision", "generate", "consent", "close_interview"}:
            raise invalid("Unknown generation command field.")
        expected = _revision(data)
        if data.get("generate") is not True or data.get("consent") is not True:
            raise invalid("Explicit generation and consent are required.")
        close = data.get("close_interview", False)
        if type(close) is not bool:
            raise invalid("Say whether to close the interview.")
        revision = trips.revision_in_force(trip, expected_revision=expected)
        state = interview.state(trip)
        if not (state["finished"] or state["stopped"]):
            if not close:
                raise conflict("Close the interview explicitly before generation.")
            interview.stop(trip, expected_revision=revision.number)
        marker = corpus.generation(trip)
        flow = _for_fence(trip, revision.number, marker)
        if flow is not None:
            with _guard(flow):
                _require_existing_flow(flow)
                if _boundary_failed(flow):
                    advance(flow.pk, retry_boundary=True)
                    flow.refresh_from_db()
                return _started(flow)
        kept = snapshot.materialize(
            trip, expected_revision=revision.number, expected_corpus_generation=marker
        )
        _pending_protection(trip, kept)
        identity = plans.identity_of(kept)
        plan_job, _ = jobs.enqueue(
            trip,
            operation="l5_plan",
            payload=identity,
            revision=revision.number,
            prompt_version=identity["prompt_version"],
            config_version=identity["config_version"],
        )
        flow = Generation.objects.create(
            trip=trip,
            revision=revision.number,
            corpus_generation=marker,
            snapshot=kept,
            stage="plan",
            links={"plan": str(plan_job.pk)},
        )
        trips.begin_generation(trip)
        return _started(flow)

    return _receipt(user, trip_id, idempotency_key, "generate", data, once)


def _stage_job(flow, *, locked=False):
    row = jobs.inspect_job(flow.trip, flow.links[flow.stage], locked=locked)
    if (
        row.revision != flow.revision
        or row.operation != OPERATIONS[flow.stage]
        or row.input_hash != jobs.input_hash(row.payload)
        or row.payload.get("revision") != flow.revision
        or row.prompt_version != row.payload.get("prompt_version")
        or row.config_version != row.payload.get("config_version")
    ):
        raise conflict("The generation stage identity changed.")
    return row


def _move(flow, stage, *, successor=None, review=None, blocker="", message=""):
    """Keep the successor link and new state in the allocating transaction."""
    if successor is not None:
        if stage not in STAGES or successor.operation != OPERATIONS[stage]:
            raise conflict("The generation successor does not match the stage.")
        ident = str(successor.pk)
        if stage in flow.links and flow.links[stage] != ident:
            raise conflict("The generation successor changed.")
        flow.links = {**flow.links, stage: ident}
    flow.stage = stage
    flow.review = review
    flow.blocker = blocker
    flow.message = message
    # A previous review acknowledgement can never move to another version.
    if review is None or flow.acknowledged_review_id != review.pk:
        flow.acknowledged_review = None
        flow.acknowledged_at = None
    flow.save()


def _plan_completed(flow, row):
    plan = plans._find(flow.trip, row.payload)
    if (
        plan is None
        or plan.snapshot_id != flow.snapshot_id
        or row.result.get("plan_id") != str(plan.pk)
    ):
        raise conflict("The generation plan was not accepted for this snapshot.")
    with plans.consumption_guard(flow.trip, plan.pk):
        plans._validated(row, flow.snapshot, plan.document, plan.model_call_ids)
        successor, _ = manuscripts.enqueue(flow.trip, plan_id=plan.pk)
        _move(flow, "writing", successor=successor)


def _written(flow, row):
    written = Manuscript.objects.filter(
        trip=flow.trip, input_hash=manuscripts.accepted_input_hash(row.payload)
    ).first()
    if (
        written is None
        or written.plan.snapshot_id != flow.snapshot_id
        or str(written.plan_id) != row.payload["plan_id"]
        or row.result.get("manuscript_id") != str(written.pk)
        or manuscripts.accepted_identity(written.identity)
        != manuscripts.accepted_identity(row.payload)
    ):
        raise conflict("The generation manuscript was not accepted for this plan.")
    # Terminal job results replace their prefixes. Authenticate the immutable
    # accepted prefix and the exact successful calls, not the terminal result.
    history = SimpleNamespace(
        pk=written.job_id, result={manuscripts.CHECKPOINT: written.checkpoints}
    )
    checkpoints, acceptance = manuscripts._validated(written.plan, history, written.identity)
    if checkpoints != written.checkpoints or acceptance != written.acceptance:
        raise conflict("The generation manuscript provenance changed.")
    return written


def _writing_completed(flow, row):
    written = _written(flow, row)
    if flow.stage == "writing":
        with manuscripts.consumption_guard(flow.trip, written.pk):
            successor, _ = reviews.enqueue(flow.trip, manuscript_id=written.pk)
            _move(flow, "review", successor=successor)
        return
    # The replacement handler already allocated its successor and kept the
    # link. This recovery can run before the predecessor's terminal result.
    if "rewrite" not in written.identity or written.job_id != row.pk:
        raise conflict("The replacement is not bound to the generation rewrite.")
    lineage.allowance_of(written.plan, written.identity)
    if row.status != "succeeded":
        reviews._authenticate_replacement(row, row.payload, written)
    prompt = l5_review.build_prompt(written, check_fit=False)
    successor = reviews._successor(
        flow.trip, l5_review.OPERATION, reviews.identity_of(written, prompt=prompt)
    )
    reused = row.result.get("reused")
    if type(reused) is not bool:
        raise conflict("The replacement transition is malformed.")
    expected = {
        **reviews._writing_result(written, reused=reused),
        "state": "reviewing",
        "review_job_id": str(successor.pk),
    }
    reviews._check_transition(row, reviews._transition_result(row, expected, successor))
    _move(flow, "re_review", successor=successor)


def _review_completed(flow, row, *, retry_boundary=False):
    written = Manuscript.objects.filter(trip=flow.trip, pk=row.payload["manuscript_id"]).first()
    if written is None or written.plan.snapshot_id != flow.snapshot_id:
        raise conflict("The generation review names a different manuscript.")
    accepted = reviews._find(written, row.payload)
    if accepted is None or accepted.job_id != row.pk:
        raise conflict("The generation review was not authenticated.")
    if row.status != "succeeded":
        record = reviews._recover(written, row, row.payload)
        if (
            record["output"] != accepted.output
            or record["model_call_ids"] != [str(accepted.model_call_id)]
            or record["acceptance"] != accepted.acceptance
            or record["admission"] != accepted.admission
        ):
            raise conflict("The predecessor review checkpoint changed.")
    base = reviews._review_result(written, accepted)
    if any(row.result.get(key) != value for key, value in base.items()):
        raise conflict("The generation review result changed.")
    state = row.result.get("state")
    if state == "rewriting":
        if flow.stage != "review" or not accepted.acceptance["blocked"]:
            raise conflict("The generation rewrite exceeds its allowance.")
        allowance = RewriteAllowance.objects.filter(generation=written, review=accepted).first()
        if allowance is None:
            raise conflict("The generation rewrite allowance is missing.")
        lineage.allowance_of(written.plan, allowance.writing_identity)
        successor = reviews._successor(flow.trip, "l5_write", allowance.writing_identity)
        expected = {**base, "state": "rewriting", "rewrite_job_id": str(successor.pk)}
        reviews._check_transition(row, reviews._transition_result(row, expected, successor))
        _move(flow, "rewrite", successor=successor)
    elif state == "review_clear" and not accepted.acceptance["blocked"]:
        with manuscripts.consumption_guard(flow.trip, written.pk):
            current = reviews.current(written)
            if current is None or current.pk != accepted.pk:
                raise conflict("The clear review is no longer current.")
            _move(flow, "ready", review=accepted)
    elif state == "blocked" and accepted.acceptance["blocked"]:
        reason = row.result.get("blocker") or "critical_review"
        if reason == "no_fit" and flow.stage == "review":
            if retry_boundary:
                # The review is already accepted. Resume only its unpaid
                # allocation, using the same immutable review and round.
                with manuscripts.consumption_guard(flow.trip, written.pk):
                    successor, _ = manuscripts.enqueue_rewrite(flow.trip, review_id=accepted.pk)
                    _move(flow, "rewrite", successor=successor)
            else:
                _move(
                    flow,
                    flow.stage,
                    review=accepted,
                    blocker=BOUNDARY + reason,
                    message=(
                        "The replacement review cannot fit. "
                        "Retry allocation after capacity is restored."
                    ),
                )
        else:
            _move(
                flow,
                "blocked",
                review=accepted,
                blocker=reason,
                message="Critical findings remain. Correct the material before generating again.",
            )
    else:
        raise conflict("The generation review transition is inconsistent.")


@transaction.atomic
def advance(generation_id, *, retry_boundary=False):
    """Advance one boundary, or wait without allocating work.

    Read the job under the trip lock. Cancellation, budget pause, failure and
    retry preserve the same stage and all earlier work. A committed D link
    may be followed even if its predecessor's terminal write was lost.
    """
    seed = Generation.objects.select_related("trip").filter(pk=generation_id).first()
    if seed is None or not seed.trip.active:
        return
    # A tombstone or deletion can win between the initial scan and this
    # lock. Isolate that race in a savepoint; do not abort the other flows.
    try:
        with transaction.atomic():
            trips.revision_in_force(seed.trip)
    except ApiError as error:
        if error.status == 409:
            return
        raise
    flow = Generation.objects.select_for_update().filter(pk=seed.pk).first()
    if flow is None or flow.stage in TERMINAL:
        return
    try:
        with transaction.atomic(), _guard(flow):
            row = _stage_job(flow, locked=True)
            if _superseded(flow, row):
                _move(flow, "stale", review=flow.review, blocker="superseded", message=SUPERSEDED)
                return
            if _boundary_failed(flow) and not retry_boundary:
                # Observe supersession even while waiting for explicit retry.
                flow.save(update_fields=["updated_at"])
                return
            linked = flow.stage in ("review", "rewrite") and reviews.TRANSITION in row.result
            if row.status != "succeeded" and not linked:
                flow.save(update_fields=["updated_at"])
                return
            if flow.stage == "plan":
                _plan_completed(flow, row)
            elif flow.stage in ("writing", "rewrite"):
                _writing_completed(flow, row)
            else:
                _review_completed(flow, row, retry_boundary=retry_boundary)
    except ApiError as error:
        # Allocation and the attempted state transition were rolled back.
        # Never silently create a fresh generation for a stale input.
        flow.refresh_from_db()
        if error.status in (409, 429) or error.code == "no_fit":
            # Keep the completed predecessor and its link. A retry rechecks
            # every fence, never restarts the job or resets the round.
            _move(
                flow,
                flow.stage,
                review=flow.review,
                blocker=BOUNDARY + error.code,
                message=error.message,
            )
        elif error.status == 422:
            _move(flow, "blocked", review=flow.review, blocker=error.code, message=error.message)
        else:
            raise


def reconcile(*, batch=200):
    """Bounded, fair periodic recovery; neither GET nor receipt replay advances work."""
    pending = list(
        Generation.objects.filter(stage__in=STAGES, trip__active=True)
        .order_by("updated_at", "pk")
        .values_list("pk", flat=True)[:batch]
    )
    for pk in pending:
        advance(pk)


def register():
    registry.register_reconciler("manuscript_generation", reconcile)


def _current_flow(trip):
    revision = trips.revision_in_force(trip)
    marker = corpus.generation(trip)
    return _for_fence(trip, revision.number, marker)


def _current_review(flow):
    if flow is None or flow.review_id is None:
        return None
    written = flow.review.manuscript
    accepted = reviews.current(written)
    if accepted is not None and accepted.pk == flow.review_id:
        return accepted
    return None


def _warnings(review):
    if review is None:
        return []
    return [
        {
            "code": finding["code"],
            "blocking": finding["blocking"],
            "message": finding["explanation"],
            "suggestion": finding.get("suggestion"),
            "source_refs": finding.get("source_refs", []),
            "unit_ref": finding.get("unit_ref"),
        }
        for field in ("issues", "deterministic_findings", "inherited_blockers")
        for finding in review.acceptance.get(field, [])
    ]


def _preview(flow):
    written = manuscripts.current(flow.trip)
    if written is None or written.plan.snapshot_id != flow.snapshot_id:
        return None, None
    units, lifecycle_eligible = manuscripts.preview_units(written)
    # Authenticated findings remain visible when a lifecycle rejection
    # invalidates downstream eligibility; these are not a current clearance.
    review = lineage.current_review(written)
    return {
        "manuscript_id": str(written.pk),
        "version": written.version,
        "review_id": str(review.pk) if review is not None else None,
        "title": written.plan.document["title"],
        "units": units,
        "acceptance_limit": written.acceptance["acceptance_limit"],
        "lifecycle_eligible": lifecycle_eligible,
        "review_clear": (
            lifecycle_eligible and review is not None and not review.acceptance["blocked"]
        ),
    }, review


@transaction.atomic
def publication(user, trip_id):
    """Owner-only status and preview; no materialization, job creation or writes."""
    trip = trips.get_trip(user, trip_id)
    flow = _current_flow(trip)
    state = "not_started"
    if flow is None:
        if Generation.objects.filter(trip=trip).exists():
            state = "stale"
    else:
        state = "boundary_retry" if _boundary_failed(flow) else flow.stage
    body = {
        "trip_id": str(trip.pk),
        "revision": trip.current_revision,
        "state": state,
        "can_generate": flow is None,
        "stage": None,
        "generation_id": None,
        "job": None,
        "job_ids": [],
        "preview": None,
        "warnings": [],
        "message": "",
        "acknowledged": False,
        "manuscript_ready": False,
        "pdf_status": "not_started",
        "pdf_approved": False,
        "ordered_pages": [],
        "omissions": [],
        "generation_profile": {
            "rewrite_round_limit": 1,
            "logical_call_attempt_limit": 2,
            "layout": None,
            "print": None,
        },
    }
    if flow is None:
        return body
    body.update(
        generation_id=str(flow.pk),
        stage=flow.stage,
        job_ids=_job_ids(flow),
        message=flow.message,
        blocker=flow.blocker.removeprefix(BOUNDARY) or None,
    )
    try:
        with _guard(flow):
            superseded = flow.blocker == "superseded" or _superseded(flow)
            preview, review = _preview(flow)
            body["preview"] = preview
            body["warnings"] = _warnings(review)
            if preview is not None:
                body["omissions"] = deepcopy(
                    Manuscript.objects.get(pk=preview["manuscript_id"]).plan.document["exclusions"]
                )
            if superseded:
                body.update(state="stale", blocker="superseded", message=SUPERSEDED)
            elif flow.stage in STAGES:
                job = _stage_job(flow)
                body["job"] = jobs.job_payload(job)
                if not _boundary_failed(flow) and job.status in (
                    "paused",
                    "failed",
                    "canceled",
                    "stale",
                ):
                    body["state"] = job.status
                    body["message"] = job.reason or job.error
            elif flow.stage == "ready":
                accepted = _current_review(flow)
                if accepted is None or accepted.acceptance["blocked"]:
                    body.update(
                        state="stale", message="The reviewed manuscript is no longer current."
                    )
                else:
                    body["manuscript_ready"] = True
                    body["acknowledged"] = flow.acknowledged_review_id == accepted.pk
    except ApiError:
        body.update(state="stale", preview=None, warnings=[], acknowledged=False)
    return body


def acknowledge(user, trip_id, data, *, idempotency_key):
    def once(trip):
        if set(data) != {"expected_revision", "manuscript_id", "review_id", "acknowledge"}:
            raise invalid("Name the exact reviewed manuscript and acknowledge its warnings.")
        if data["acknowledge"] is not True:
            raise invalid("Explicit acknowledgement is required.")
        revision = trips.revision_in_force(trip, expected_revision=_revision(data))
        flow = _for_fence(trip, revision.number, corpus.generation(trip))
        if flow is None or flow.stage != "ready":
            raise conflict("There is no current reviewed manuscript to acknowledge.")
        with _guard(flow):
            accepted = _current_review(flow)
            if (
                accepted is None
                or accepted.acceptance["blocked"]
                or str(accepted.pk) != data["review_id"]
                or str(accepted.manuscript_id) != data["manuscript_id"]
            ):
                raise conflict("The reviewed manuscript changed; read its warnings again.")
            if flow.acknowledged_review_id != accepted.pk:
                flow.acknowledged_review = accepted
                flow.acknowledged_at = timezone.now()
                flow.save(update_fields=["acknowledged_review", "acknowledged_at", "updated_at"])
            return trips.Answer(
                200,
                {
                    "generation_id": str(flow.pk),
                    "manuscript_id": str(accepted.manuscript_id),
                    "review_id": str(accepted.pk),
                    "acknowledged": True,
                    "pdf_approved": False,
                },
            )

    return _receipt(user, trip_id, idempotency_key, "manuscript_acknowledge", data, once)


def job_command(user, trip_id, data, *, idempotency_key):
    """The UI acts only on its current job, never restarts the entire flow."""

    def once(trip):
        trips.revision_in_force(trip, expected_revision=_revision(data))
        flow = _current_flow(trip)
        if flow is None or flow.stage not in STAGES:
            raise conflict("There is no current generation job to change.")
        with _guard(flow):
            job = _stage_job(flow, locked=True)
            if _superseded(flow, job):
                raise conflict(SUPERSEDED)
            if str(job.pk) != data.get("job_id"):
                raise conflict("The generation stage changed; refresh its progress.")
            action = data.get("action")
            if action == "retry_boundary":
                if not _boundary_failed(flow):
                    raise conflict("The allocation boundary is no longer waiting for retry.")
                advance(flow.pk, retry_boundary=True)
                flow.refresh_from_db()
                return _started(flow)
            if _boundary_failed(flow):
                raise conflict("Retry the allocation boundary, not the completed job.")
            if reviews.TRANSITION in job.result:
                raise conflict("The generation stage changed; refresh its progress.")
            if action == "retry":
                changed = jobs.retry(trip, job.pk)
            elif action == "resume":
                changed = jobs.resume(trip, job.pk)
            elif action == "cancel":
                changed = jobs.cancel(trip, job.pk)
            else:
                raise invalid("Unknown generation job command.")
            return trips.Answer(202, {"job": jobs.job_payload(changed)})

    return _receipt(user, trip_id, idempotency_key, "generation_job", data, once)
