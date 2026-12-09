"""The plan of a trip and its generation: the only code that writes them.

``apply_plan`` stores a plan the validators accepted, in the revision in
force: a result that was made for another revision gets 409 and nothing is
stored. A later plan supersedes an earlier one and changes nothing of it: the
units of the earlier plan stay, and stop being in force. Every reference to a
unit of the plan itself is replaced here by the reference the unit received.

``make_plan`` is what one job of the plan does: it asks the model through the
completer the gateway provides, and stores what came back. The caller is
responsible for the right to the trip: a job reaches it through its trip. One
job makes one plan: a job delivered twice is answered from the database,
without a second call and without a second stored plan.

The generation of a trip (PR-18) is asked for by its owner alone:
``generate`` is the explicit Generate, ``manuscript_state`` what a person or
a client reads of the manuscript and of its flow, and ``approve`` the human
gate. A review of the model is never that approval.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F

from travelbook.contracts.problems import Problem, refusal
from travelbook.core.clock import iso
from travelbook.core.errors import CONFLICT, ApiError, invalid, not_found, unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial import idempotency
from travelbook.editorial.assembly import PlanInput
from travelbook.editorial.models import Approval, EditorialPlan, NarrativeText, NarrativeUnit
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.snapshot import MESSAGE as SNAPSHOT_MESSAGE
from travelbook.editorial.snapshot import thaw
from travelbook.editorial.validation import MESSAGE, SCHEMA, read_plan
from travelbook.gateway.interface import Completer
from travelbook.trips import services as trips


def _again(earlier: EditorialPlan, trip, source: PlanInput) -> EditorialPlan:
    """The plan this job or this model call already made: a redelivery is one
    plan. A plan belongs to one trip and one input; anything else is refused
    with the path it is named by (422 ``invalid_contract``)."""
    if (
        earlier.trip_id != trip.pk
        or earlier.input_hash != source.input_hash
        or earlier.prompt_version != source.prompt_version
    ):
        raise refusal(
            [
                Problem(
                    "$.model_call_id",
                    "call",
                    "this model call already made a plan for another trip or input",
                )
            ],
            message=MESSAGE,
        )
    return earlier


def plan_for_job(job_id) -> EditorialPlan | None:
    """The plan a job already made, if it made one: one job, one plan, one
    paid call. A delivered job is answered from here before anything is
    built and before the model is asked."""
    return EditorialPlan.objects.filter(job_id=job_id).first()


def _rows(plan: EditorialPlan, read, canonical: Mapping[str, Ref]) -> tuple[list, list]:
    """The units of the plan in its order, and their text specs. A unit is
    known by the reference ``canonical`` gave it."""
    rows: list[NarrativeUnit] = []
    texts: list[NarrativeText] = []
    for unit in read.units:
        rows.append(
            NarrativeUnit(
                id=canonical[unit.local_id].id,
                plan=plan,
                order=len(rows),
                kind=unit.kind,
                scope_ref=str(unit.scope),
                source_refs=[str(ref) for ref in unit.sources],
                visual_request_refs=[str(ref) for ref in unit.visuals],
                protected_refs=[str(ref) for ref in unit.must],
                representation_preference=unit.representation,
                intent=unit.intent,
            )
        )
        for order, spec in enumerate(unit.texts):
            texts.append(
                NarrativeText(
                    unit=rows[-1],
                    order=order,
                    local_id=spec.local_id,
                    type=spec.type,
                    role=spec.role,
                    subject_ref=str(spec.subject),
                    scope_ref=str(spec.scope),
                    source_refs=[str(ref) for ref in spec.sources],
                    word_band=spec.word_band,
                    purpose=spec.purpose,
                )
            )
    return rows, texts


def _checked_stamp(source: PlanInput, trip, expected_revision: int) -> None:
    """The stamp of the snapshot, checked: a snapshot that names another trip
    than the plan is made for, or that names nothing at all, is refused (422
    ``invalid_input``). The error says which revision is named; it names no
    trip id -- the caller knows the trip it asked for."""
    view = source.snapshot
    if view.trip_id is None or view.revision is None:
        raise unprocessable(
            "invalid_input",
            f"{SNAPSHOT_MESSAGE} This one names no trip or no revision.",
            {"revision": None, "expected_revision": expected_revision},
        )
    if view.trip_id != trip.pk or view.revision != expected_revision:
        raise unprocessable(
            "invalid_input",
            "The snapshot was not built for the trip and revision of this plan.",
            {"revision": view.revision, "expected_revision": expected_revision},
        )


def apply_plan(
    trip,
    response: Mapping,
    *,
    source: PlanInput,
    model_call_id,
    expected_revision: int,
    job_id=None,
) -> EditorialPlan:
    """Store the plan ``response`` in the revision ``expected_revision``.

    The revision is required: nothing is stored in whatever revision happens
    to be in force. The plan is checked again here, against the snapshot it
    was made from: nothing is stored that the validators refuse (422
    ``invalid_contract``). A result made for another revision, or a deleted
    trip, gets 409 and nothing is stored. One job makes one plan, and one
    model call makes one plan: a redelivery of either returns the plan that
    was stored, whatever the input of the redelivery was.

    Reading the plan is pure work over the response and the snapshot; it runs
    before any transaction and under no lock. The transaction holds the guard
    lookups, the check of the revision and the writes, and nothing else.
    """
    _checked_stamp(source, trip, expected_revision)
    plain = thaw(response)
    units = plain.get("units") if isinstance(plain, Mapping) else None
    canonical = {
        unit["local_id"]: Ref("unit", str(uuid.uuid4()))
        for unit in units or []
        if isinstance(unit, Mapping) and isinstance(unit.get("local_id"), str)
    }
    problems, read = read_plan(response, source.snapshot, canonical=canonical)
    if problems:
        raise refusal(problems, message=MESSAGE)
    try:
        with transaction.atomic():
            earlier = None
            if job_id is not None:
                # One job makes one plan: a redelivery of the job is answered
                # from the database, whatever its input says now.
                earlier = plan_for_job(job_id)
            if earlier is None:
                earlier = EditorialPlan.objects.filter(model_call_id=model_call_id).first()
                if earlier is not None:
                    earlier = _again(earlier, trip, source)
            if earlier is not None and earlier.trip_id != trip.pk:
                raise refusal(
                    [
                        Problem(
                            "$.job_id",
                            "call",
                            "this job already made a plan for another trip",
                        )
                    ],
                    message=MESSAGE,
                )
            if earlier is not None:
                return earlier
            revision = trips.revision_in_force(trip, expected_revision=expected_revision)
            # The plans of the revision form a line; the last one is locked
            # while the next is appended to it.
            latest = (
                EditorialPlan.objects.select_for_update()
                .filter(trip_id=trip.pk, revision=revision)
                .order_by("-number")
                .first()
            )
            plan = EditorialPlan.objects.create(
                trip=trip,
                revision=revision,
                number=1 if latest is None else latest.number + 1,
                job_id=job_id,
                model_call_id=model_call_id,
                title=read.title,
                motif=read.motif or "",
                voice=read.voice,
                concept=read.concept,
                exclusions=[
                    {"ref": str(exclusion.ref), "reason": exclusion.reason}
                    for exclusion in read.exclusions
                ],
                input_mode=source.input_mode,
                compaction=source.compaction,
                input_hash=source.input_hash,
                prompt_version=source.prompt_version,
                schema_digest=source.schema_digest,
                supersedes=latest,
            )
            rows, texts = _rows(plan, read, canonical)
            NarrativeUnit.objects.bulk_create(rows)
            NarrativeText.objects.bulk_create(texts)
            return plan
    except IntegrityError:
        # Two deliveries of one job, or of one call, raced: one of them
        # stored the plan, and the one that lost the race returns it. The
        # job answers whatever its input says now; the call is compared.
        earlier = plan_for_job(job_id) if job_id is not None else None
        if earlier is not None and earlier.trip_id == trip.pk:
            return earlier
        earlier = EditorialPlan.objects.filter(model_call_id=model_call_id).first()
        if earlier is None:
            raise
        return _again(earlier, trip, source)


def make_plan(
    trip,
    source: PlanInput,
    complete: Completer,
    *,
    job=None,
    expected_revision: int,
    keep=None,
    still_held=None,
) -> EditorialPlan:
    """Ask the model for the plan of a snapshot and store it. The stamp of
    the snapshot is checked before anything is asked: a snapshot that names
    another trip than the plan is made for, or that names nothing at all, is
    refused without a call. The completer is the gateway's: it returns only
    an answer that satisfied the schema and the validator of the plan, after
    at most one repair, and raises otherwise. ``still_held`` is the runner's
    read the gateway runs before every attempt of the call. ``keep`` is what
    stores a paid answer with the job before the write (the checkpoint of the
    handler); the id of the job is stored with the plan, under the trip lock
    of its transaction, so that a redelivery of the job never calls again."""
    _checked_stamp(source, trip, expected_revision)
    answer = complete(
        source.prompt(),
        trip=trip,
        job=job,
        schema=SCHEMA,
        validate=source.problems,
        still_held=still_held,
    )
    if keep is not None and job is not None:
        keep(answer)
    return apply_plan(
        trip,
        answer.data,
        source=source,
        model_call_id=answer.model_call_id,
        expected_revision=expected_revision,
        job_id=job.id if job is not None else None,
    )


def current_plan(trip, *, revision: int | None = None) -> EditorialPlan | None:
    """The plan no later plan supersedes: in the revision in force, or in the
    one named. One query, no lock -- a read takes nothing. The trip must be
    there and active, and its plan must be of the revision in force, read
    from the database and not from the instance; a trip that was deleted
    answers None: its plans are history, and a read of what is gone is 404
    by the rule of inaccessible objects, never 409."""
    plans = EditorialPlan.objects.select_related("revision").filter(
        trip_id=trip.pk, trip__active=True
    )
    if revision is None:
        plans = plans.annotate(in_force=F("trip__current_revision")).filter(
            revision__number=F("in_force")
        )
    else:
        plans = plans.filter(revision__number=revision)
    return plans.order_by("-number").first()


def ordered_units(plan: EditorialPlan) -> list[NarrativeUnit]:
    """The units of a plan in the order the model fixed, each with its text
    specs in theirs. Nothing sorts them after that."""
    return list(plan.units.prefetch_related("texts"))


def plan_in_force(plan: EditorialPlan, *, revision: int) -> bool:
    """Whether ``plan`` is still the plan in force of its trip in
    ``revision``: it is a plan of that revision, and the plan no later plan
    supersedes there is this one. One predicate for every place that has to
    know it again after a while -- the loop of the writing and the store of a
    write. A read without a lock of its own; the caller confirms the trip and
    its revision in force besides (``trips.services.revision_in_force``)."""
    if plan.revision.number != revision:
        return False
    current = current_plan(plan.trip, revision=revision)
    return current is not None and current.pk == plan.pk


def plan_result(plan: EditorialPlan) -> dict[str, Any]:
    """What a job of the plan keeps as its result: the plan, and its units in
    their order with the text specs the writing of L5 will name."""
    return {
        "plan_id": str(plan.id),
        "revision": plan.revision.number,
        "number": plan.number,
        "units": [
            {
                "unit_ref": str(unit_ref(unit)),
                "kind": unit.kind,
                "scope_ref": unit.scope_ref,
                "text_specs": [spec.local_id for spec in unit.texts.all()],
            }
            for unit in ordered_units(plan)
        ],
        "input_hash": plan.input_hash,
        "prompt_version": plan.prompt_version,
    }


# --- The generation of a trip (PR-18) ------------------------------------------------------

GENERATE = "generate"
APPROVE = "approve"
PLAN_OPERATION = "l5_plan"
ACCEPTED = 202
# The phases of a trip (spec/01) from which its text is written: those after
# the interview is closed. The interview is closed by the service of the trips
# that owns the move (PR-11), when there is one.
INTERVIEWING = "interviewing"
AFTER_THE_INTERVIEW = ("interview_closed", "editing", "producing", "rendered", "approved")

CLOSE_INTERVIEW_MESSAGE = "close_interview is true or false."
INTERVIEW_OPEN_MESSAGE = "The interview of this trip is not closed. Close it to write the text."
NOT_READY_MESSAGE = "The text of this trip is not ready to be approved."
APPROVED_MESSAGE = "The text of this revision was approved already."
BLOCKED_MESSAGE = (
    "A critical fault that the check proved blocks this text: it cannot be approved. "
    "A correction -- a new revision -- is the way."
)
CRITICAL_MESSAGE = (
    "Name the review in force and exactly its open critical remarks to approve this text."
)
ACK_MESSAGE = (
    "acknowledge_review is the id of the review in force and acknowledge_issues is the list "
    "of the ids of its open critical remarks."
)


def _acknowledged_review(value) -> str | None:
    """The id of the review the caller names, as text; None when they name
    none."""
    if value is None or value == "":
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise invalid(ACK_MESSAGE, {"acknowledge_review": [ACK_MESSAGE]}) from None


def _acknowledged_issues(value) -> list[int]:
    """The ids of the issues the caller names, as their places in the review:
    a whole number of one digit or more, nothing else -- no sign, no decimal
    point, no other shape a number might wear."""
    if value is None:
        return []
    if isinstance(value, (str, int)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise invalid(ACK_MESSAGE, {"acknowledge_issues": [ACK_MESSAGE]}) from None
    ids = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, str)):
            raise invalid(ACK_MESSAGE, {"acknowledge_issues": [ACK_MESSAGE]}) from None
        text = str(item)
        if not re.fullmatch(r"[0-9]{1,9}", text):
            raise invalid(ACK_MESSAGE, {"acknowledge_issues": [ACK_MESSAGE]}) from None
        ids.append(int(text))
    return sorted(set(ids))


def _open_remarks(review, missing=()) -> list[int]:
    """The places in the review of the critical remarks of the model that the
    code did not check: what an approval of a text blocked on them must name.
    A remark that a protected source is missing stands only for what no text
    cites now: what a repair has since cited -- or what the text cited and
    the reviewer missed -- is cured, and no approval names it. ``missing`` is
    what is still uncited, as the state reads it. Read with the codes of
    ``reviewing``, as they are stored."""
    from travelbook.editorial import reviewing

    if review is None:
        return []
    still = {str(ref) for ref in missing}
    return [
        index
        for index, issue in enumerate(review.issues)
        if issue.get("severity") == reviewing.CRITICAL
        and issue.get("origin") != reviewing.CODE
        and not issue.get("proven")
        and not (
            issue.get("code") == reviewing.MISSING_PROTECTED
            and bool(issue.get("source_refs"))
            and not set(issue.get("source_refs") or ()) & still
        )
    ]


def _flow():
    """The flow, the manuscript and the review. Imported when they are used
    and not when this module is imported: all three read the plan, and write
    it, through this module."""
    from travelbook.editorial import flow, manuscript, reviewing

    return flow, manuscript, reviewing


def _close_interview(trip) -> None:
    """Close the interview of a trip that is still in it. The move belongs to
    the trips (``interviewing -> interview_closed``, PR-11): the service that
    makes it is called where it exists, and until then nothing here changes
    the phase of a trip."""
    close = getattr(trips, "close_interview", None)
    if close is not None:
        close(trip)


def generate(
    trip, *, close_interview, idempotency_key, expected_revision: int | None = None
) -> dict[str, Any]:
    """The explicit Generate of the owner of a trip (spec/02): the flow of L5
    starts for the revision in force.

    The revision must be the one in force (409). A trip is written from a
    closed interview: with ``close_interview`` the interview is closed first
    while the trip is still in it, as far as the trips let that be done; a
    trip that is not past its interview is refused (409 ``interview_open``)
    and changed by nothing. What starts is one job, the plan of the revision;
    the units and the review follow it (``flow``). Sent again for the same
    revision it is the same job (202): nothing starts twice. A request sent
    again under its key gets the answer that was kept.
    """
    flow, _manuscript, _reviewing = _flow()
    if close_interview is not None and not isinstance(close_interview, bool):
        raise invalid(CLOSE_INTERVIEW_MESSAGE, {"close_interview": [CLOSE_INTERVIEW_MESSAGE]})
    user = trip.owner
    key = idempotency.key_of(idempotency_key)
    expected = idempotency.revision_of(expected_revision)
    fingerprint = idempotency.fingerprint_of(GENERATE, bool(close_interview), expected)
    with transaction.atomic():
        # The row of the trip is locked first: the replay and what follows are
        # one, so that a request sent again while its first delivery is still
        # running waits here instead of racing it to the record.
        revision = trips.revision_in_force(trip, expected_revision=expected)
        earlier = idempotency.answered(user, trip, key)
        if earlier is not None:
            return idempotency.replayed(earlier, fingerprint)[1]
        trip.refresh_from_db(fields=["phase"])
        if close_interview and trip.phase == INTERVIEWING:
            _close_interview(trip)
            trip.refresh_from_db(fields=["phase"])
        if trip.phase not in AFTER_THE_INTERVIEW:
            raise ApiError(
                "interview_open",
                INTERVIEW_OPEN_MESSAGE,
                CONFLICT,
                {"revision": revision.number, "phase": trip.phase},
            )
        job, _created = flow.jobs().enqueue(
            trip, operation=PLAN_OPERATION, payload=None, revision=revision.number
        )
        answer = {"job_id": str(job.id), "revision": revision.number, "phase": trip.phase}
        idempotency.remember(user, trip, key, fingerprint, ACCEPTED, answer)
    return answer


def manuscript_state(trip) -> dict[str, Any]:
    """The manuscript of a trip in the revision in force, as a person and a
    client read it: the text in the order of the plan (``manuscript_view``),
    and what stands around it.

    * ``review``: the last review of the plan in force and its issues -- each
      the finding of the model or of the code, marked ``proven`` where the
      code checked it against the originals.
    * ``rounds``: the repairs each unit had against the limit, and the
      replans of the revision against theirs.
    * ``flow``: what the jobs of the revision say -- what runs, what is
      still to come, the step that failed and what it said.
    * ``ready``: the text is complete, every protected source is cited, no
      critical issue is open, and nothing is still to be done about it.
    * ``blocked``: when the review ended with a critical issue that no
      bounded step could cure, and the text in force is the one it read:
      ``proven`` says whether the fault is one the code checked (an approval
      cannot overturn it), or the remarks of the model alone -- which an
      approval can carry, named and acknowledged.
    * ``approval``: the approval of the owner, when they gave it. It is read
      from its own row and from nowhere else: a review is never an approval.
      ``current`` says whether the text in force is the one that was
      approved; an approval says nothing of a text that replaced it.

    Read only.
    """
    flow, manuscript, reviewing = _flow()
    plan = current_plan(trip)
    loaded: dict = {}
    state = manuscript.manuscript_view_of(trip, plan, loaded=loaded) | {
        "trip_id": str(trip.id),
        "phase": trip.phase,
        "status": "empty",
        "review": None,
        "ready": False,
        "blocked": None,
        "rounds": {
            "repairs": {"limit": flow.repair_limit(), "units": {}},
            "replans": {"used": 0, "limit": flow.replan_limit()},
        },
        "flow": None,
        "approval": None,
    }
    state["flow"] = reported = flow.flow_status(trip)
    approval = (
        Approval.objects.filter(trip_id=trip.pk, revision__number=state["revision"])
        .order_by("-approved_at")
        .first()
    )
    if plan is not None:
        units = loaded["units"]
        in_force = loaded["in_force"]
        if approval is not None:
            # ``approved`` is said of this text only while the text in force
            # is the one the approval named (the hash it kept of it).
            approved_current = reviewing.text_hash(plan, in_force) == approval.input_hash
            state["approval"] = {
                "revision": approval.revision.number,
                "approved_at": iso(approval.approved_at),
                "user_id": str(approval.user_id),
                "current": approved_current,
            }
        # Every repair of the plan, read once: what was used, and what the
        # last review may decide with.
        rows = flow.repairs_of(units)
        repairs = flow.count_repairs(rows)
        state["rounds"]["repairs"]["units"] = {
            str(unit_ref(unit)): repairs.get(unit.pk, 0) for unit in units
        }
        # The plans of a revision are numbered without a gap and the one in
        # force is the last: those before it are the replans.
        state["rounds"]["replans"]["used"] = plan.number - 1
        # The review in force is the review of the words in force: a text
        # that returned to earlier words is the text an earlier review read,
        # and what that review decided -- its repairs made -- is what stands.
        review = reviewing.review_of_words(plan, in_force)
        settled = False
        if review is not None:
            # What the user protected and no text cites now, read from the
            # writes in force against the review of those words: what a
            # repair has since cited is cured, and what an earlier revision's
            # reviews found missing stays in the revision that found it.
            cited = {
                Ref.parse(ref)
                for row in in_force.values()
                for block in row.blocks.all()
                for ref in block.component.request.source_refs
            }
            still_missing = sorted(ref for ref in review.missing if Ref.parse(ref) not in cited)
            # The review as it stands now, in one pass: every issue, with its
            # place in the review and whether a repair has cured it -- what
            # was cured stays visible and labelled -- and, from that one
            # list, the critical remarks of the model the code did not check:
            # what an approval of a blocked text must name, exactly.
            issues = []
            for index, issue in enumerate(review.issues):
                cured = (
                    issue.get("code") == reviewing.MISSING_PROTECTED
                    and bool(issue.get("source_refs"))
                    and not set(issue.get("source_refs") or ()) & set(still_missing)
                )
                row = dict(issue, id=index, cured=cured)
                issues.append(row)
            # What is open is one list, the gate's and the page's: the same
            # places, named by the same filter (``_open_remarks``), with the
            # cured rows left out.
            remarks = [issues[index] for index in _open_remarks(review, missing=still_missing)]
            decision = flow.decide(
                plan,
                review,
                units=units,
                repairs=flow.count_repairs(rows, before=review),
                missing=still_missing,
                in_force=in_force,
                replans=state["rounds"]["replans"]["used"],
                repair_limit=flow.repair_limit(),
                replan_limit=flow.replan_limit(),
            )
            if reviewing.text_hash(plan, in_force) == review.manuscript_hash:
                # The text in force is the very text the review read: the same
                # text is not reviewed again, and what its decision cannot
                # cure, the text keeps -- decided with every repair made, as
                # the review job that finds these very words decides (a text
                # back to earlier words included, whatever review its repairs
                # answered). The rows prove the rest: what it blocks, and
                # whether the code checked the fault or the word is the
                # model's alone.
                decision = flow.decide(
                    plan,
                    review,
                    units=units,
                    repairs=flow.count_repairs(rows),
                    missing=still_missing,
                    in_force=in_force,
                    replans=state["rounds"]["replans"]["used"],
                    repair_limit=flow.repair_limit(),
                    replan_limit=flow.replan_limit(),
                )
                settled = not decision.repairs and not decision.replan and decision.blocked is None
            elif decision.repairs and flow.pending_repairs(decision, review, in_force):
                settled = False  # the round is writing itself out
            else:
                settled = False  # the text changed since: a further review is to come
            state["review"] = {
                "id": str(review.id),
                "number": review.number,
                "created_at": iso(review.created_at),
                "summary": review.summary,
                # The review as it stands now: what a repair has cured is
                # cured and labelled, and the row keeps what the review said
                # when it ran.
                "issues": issues,
                "missing_protected": still_missing,
                # The critical remarks of the model the code did not check,
                # from that one list, each with its place in the review: what
                # an approval of a text blocked on them must name, exactly.
                "remarks": remarks,
            }
            if decision.blocked is not None:
                # What the second decision cannot cure, the text keeps: the
                # state names it -- proven where the code checked the fault
                # against the originals, the word of the model where it did
                # not -- and the issues it rests on.
                state["blocked"] = {
                    "proven": decision.blocked_proven,
                    "issues": list(decision.blocked_issues),
                    "review_id": str(review.id),
                }
        state["ready"] = bool(state["complete"] and settled)
    if approval is not None and state["approval"]["current"]:
        state["status"] = "approved"
    elif reported["status"] in ("failed", "running", "paused"):
        # The runner's own word for what holds the flow: a step that failed,
        # a step that runs, and -- a state of its own since the paused job --
        # the step the runner holds for the person.
        state["status"] = reported["status"]
    elif state["blocked"] is not None:
        state["status"] = "blocked"
    elif state["ready"]:
        state["status"] = "ready"  # a fact of the rows: a job cancelled around it undoes nothing
    elif plan is None:
        state["status"] = "empty"
    else:
        state["status"] = "stopped" if reported["status"] == "stopped" else "waiting"
    return state


def approve(
    trip,
    *,
    user,
    idempotency_key,
    expected_revision: int | None = None,
    acknowledge_review=None,
    acknowledge_issues=None,
) -> dict[str, Any]:
    """The human gate: the owner approves the text of the revision in force.

    Only a text that is ready is approved (409 ``not_ready``): complete, with
    every protected source cited and no critical issue open. A text blocked
    on critical remarks the code could not check is approved only when the
    caller names the review in force and exactly its open critical remarks
    (409 ``critical_unacknowledged``): the acknowledgement is kept on the
    approval, and it is a record of what the owner read, never a proof of the
    text. A text blocked on a fault the code proved is not approved at all
    (409 ``blocked``), whatever is named: a correction -- a new revision --
    is the way. What is kept is who approved which text of which revision and
    when (``Approval``): the hash of the text, read from the review it follows
    and never from a review alone. One revision is approved once (409
    ``already_approved``); another revision of the trip is approved on its
    own. ``user`` is the person the request came from: anyone but the owner
    of the trip finds nothing here (404). A request sent again under its key
    is read under the lock of the trip and gets the answer that was kept.
    """
    flow, _manuscript, reviewing = _flow()
    key = idempotency.key_of(idempotency_key)
    expected = idempotency.revision_of(expected_revision)
    ack_review = _acknowledged_review(acknowledge_review)
    ack_issues = _acknowledged_issues(acknowledge_issues)
    fingerprint = idempotency.fingerprint_of(APPROVE, expected, ack_review, tuple(ack_issues))
    try:
        with transaction.atomic():
            # The row of the trip is locked first: the replay, the owner and
            # what follows are one, so that a request sent again while its
            # first delivery is still running waits here instead of racing it.
            revision = trips.revision_in_force(trip, expected_revision=expected)
            if user is None or trip.owner_id != user.pk:
                raise not_found()
            earlier = idempotency.answered(user, trip, key)
            if earlier is not None:
                return idempotency.replayed(earlier, fingerprint)[1]
            approved = Approval.objects.filter(trip_id=trip.pk, revision=revision).first()
            if approved is not None:
                raise ApiError(
                    "already_approved",
                    APPROVED_MESSAGE,
                    CONFLICT,
                    {"revision": approved.revision.number},
                )
            plan = current_plan(trip)
            state = manuscript_state(trip)
            # The gate answers for the words in force: it follows the review
            # of those words -- the state's own pick -- and binds that hash.
            review = reviewing.review_of_words(plan, flow.manuscripts_in_force(plan))
            blocked = state.get("blocked")
            if blocked is not None and blocked["proven"]:
                # A fault the code proved is not the owner's to acknowledge
                # away: the block stands, and a correction is the way.
                raise ApiError(
                    "blocked",
                    BLOCKED_MESSAGE,
                    CONFLICT,
                    {
                        "revision": revision.number,
                        "review_id": str(review.id) if review is not None else None,
                        "issues": blocked["issues"],
                    },
                )
            # The gate of the human decision: the text stands ready, or it
            # stands blocked on the word of the model alone (an acknowledged
            # block). Nothing else of the flow is approved.
            if state["status"] not in ("ready", "blocked"):
                raise ApiError(
                    "not_ready",
                    NOT_READY_MESSAGE,
                    CONFLICT,
                    {
                        "revision": revision.number,
                        "complete": state["complete"],
                        "reviewed": state["review"] is not None,
                        "missing_protected": (state["review"] or {}).get("missing_protected", []),
                        "status": state["status"],
                    },
                )
            # The gate names the same places the page does: the remarks are
            # one list, the state's own -- what a repair has cured (or what
            # the words of the text answer) is no place to acknowledge.
            open_ids = [row["id"] for row in (state.get("review") or {}).get("remarks", [])]
            if open_ids:
                if ack_review != str(review.id) or ack_issues != sorted(open_ids):
                    raise ApiError(
                        "critical_unacknowledged",
                        CRITICAL_MESSAGE,
                        CONFLICT,
                        {
                            "revision": revision.number,
                            "acknowledge_review": str(review.id),
                            "acknowledge_issues": sorted(open_ids),
                        },
                    )
            elif ack_review is not None or ack_issues:
                # There is nothing to acknowledge: both inputs stay absent.
                raise ApiError(
                    "critical_unacknowledged",
                    CRITICAL_MESSAGE,
                    CONFLICT,
                    {"revision": revision.number},
                )
            approval = Approval.objects.create(
                trip=trip,
                revision=revision,
                user=user,
                review=review,
                acknowledged_review=review if open_ids else None,
                # The records keep the places as they are written elsewhere:
                # texts.
                acknowledged_issues=[str(place) for place in ack_issues] if open_ids else [],
                input_hash=review.manuscript_hash,
            )
            answer = {
                "trip_id": str(trip.id),
                "revision": revision.number,
                "review_id": str(review.id),
                "approved_at": iso(approval.approved_at),
            }
            idempotency.remember(user, trip, key, fingerprint, 200, answer)
    except IntegrityError:
        # Two approvals of one revision raced: one of them was kept.
        raise ApiError("already_approved", APPROVED_MESSAGE, CONFLICT) from None
    return answer


def retry_failed(trip, *, expected_revision: int | None = None) -> dict[str, Any]:
    """Try the step of the flow that failed again, for the revision in force
    (409 when that is not the revision the caller saw). It goes through the
    retry of the job runner: the step that failed is the step that runs
    again, and the plan, the units and the reviews that were made stay. A
    blind restart is never what this does.
    """
    flow, _manuscript, _reviewing = _flow()
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    return flow.retry_failed(trip, revision=revision.number)


def resume_paused(trip, *, expected_revision: int | None = None) -> dict[str, Any]:
    """Move the step of the flow that the runner holds for the person, for
    the revision in force (409 when that is not the revision the caller
    saw). It goes through the resume of the job runner: the held step runs
    again, and nothing else of the flow is touched."""
    flow, _manuscript, _reviewing = _flow()
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    return flow.resume_paused(trip, revision=revision.number)


__all__ = [
    "apply_plan",
    "approve",
    "current_plan",
    "generate",
    "make_plan",
    "manuscript_state",
    "ordered_units",
    "plan_for_job",
    "plan_in_force",
    "plan_result",
    "resume_paused",
    "retry_failed",
]
