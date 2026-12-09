"""The flow of a generation: plan, write, review -- and nothing more than once.

Three handlers, one per operation of the job runner (PR-05). Each takes the
completer of the gateway and the builder of the snapshot of a revision as
arguments, as the handlers of the plan and of the writing do (PR-16, PR-17),
and each is registered with the job registry where that registry exists
(``register_handlers``). A handler reads the trip, the revision and the
payload of its job, asks the model through the completer and stores through
the services of this module, with the revision in force.

* ``l5_plan`` makes the plan in force for the revision of the job and enqueues
  one ``l5_write`` for every unit that has a text and no write yet.
* ``l5_write`` writes one unit. The step that ends a round -- the write that
  completes the manuscript, or the last repair of it -- asks for the review;
  a delivery of the review before its round is over ends stale, and the step
  that ends the waiting asks again through the runner's retry.
* ``l5_review`` runs the review (``reviewing``) and follows it:

  - a unit with a critical or a major issue and repairs left is written
    again: one repair job for it, whose payload carries the issues. The
    writer gets them as facts to observe (``writing``), never as text to
    repeat. A minor issue stays what it is, a warning for the human gate.
  - a protected source that no unit can cite with a repair is cured only by a
    new plan: with replans left, a new ``l5_plan`` is enqueued for the same
    revision, and its plan supersedes the earlier one.
  - otherwise, when a critical issue remains that no bounded step can cure,
    the text stands blocked -- on a fault the code proved, or on the remarks
    of the model alone, which the owner acknowledges to approve -- and the
    job ends done, never failed: a blocked text is a state, not a broken
    step.

The bounds are the settings ``L5_MAX_REPAIRS_PER_UNIT`` and ``L5_MAX_REPLANS``
(spec/01: at most one repair round per unit and one global replan per
revision, configurable), and what was used of them is read from the rows: a
manuscript that names a review is a repair, a plan that supersedes another is
a replan.

A job delivered again asks nothing twice. The plan and the write of one model
call are made once (PR-16, PR-17), one text is reviewed once, and every job
this flow enqueues is keyed by what it is about: the same step enqueued twice
is one job. A job is also done when its effect is there: a unit that has its
text is not asked for again, whatever the text of the units before it is now.

One unit whose repair fails does not block the others: each repair is a job
of its own, and the round's review is asked for when every repair of the
round has its text. A missing text or protected content does block.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.conf import settings

from travelbook.core.clock import iso
from travelbook.core.errors import ApiError, conflict, unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial.assembly import INPUT_CHAR_BUDGET as PLAN_CHAR_BUDGET
from travelbook.editorial.assembly import PlanInput, build_input
from travelbook.editorial.handlers import SnapshotSource
from travelbook.editorial.manuscript import (
    PLANNED,
    PROTECTED_MESSAGE,
    apply_write,
    brief_of,
    manuscript_result,
    manuscripts_in_force,
    with_blocks,
    written_before,
)
from travelbook.editorial.models import EditorialPlan, Manuscript, NarrativeUnit, Review
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.reviewing import (
    CITE_SUGGESTION,
    CODE,
    CRITICAL,
    MISSING_PROTECTED,
    PROOF_PROTECTED,
    REWRITE_CODES,
    build_review_input,
    latest_review,
    review_manuscript,
    review_of_words,
    review_result,
    text_hash,
)
from travelbook.editorial.services import current_plan, make_plan, ordered_units, plan_result
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.writing import (
    INPUT_CHAR_BUDGET,
    SCHEMA,
    build_write_input,
    citable_of,
)
from travelbook.gateway.interface import Completer
from travelbook.jobs.interface import Handler, Job
from travelbook.trips import services as trips

PLAN = "l5_plan"
WRITE = "l5_write"
REVIEW = "l5_review"
OPERATIONS = (PLAN, WRITE, REVIEW)

NO_PLAN = "The trip has no literary plan in the revision of this job."
NO_UNIT = "The job names no unit of the plan in force that has a text to write."
# The marker of a blocked text in what a decision says; the state of the
# manuscript carries the rest (``services.manuscript_state``).
BLOCKED = "review_blocked"
# A review delivered before its round is over ends stale: a delivery whose
# hour has not come. The step that ends the waiting -- the write that
# completes the manuscript, the repair that ends the round -- asks for the
# review again: under the same key while the words are still the ones the
# review read, under the key of the round's own review once a repair has
# moved them (a repair that changes what the text cites is one of those).
# Nothing is asked of the model before its time.
WAITING_MESSAGE = (
    "The review waits for the text of its round to be complete; the step that "
    "completes it asks for the review again."
)
NOTHING_TO_RETRY = "The flow of this trip has no failed step to try again."
NOTHING_TO_RESUME = "The flow of this trip has no step the runner holds for you."

# The settings that bound the flow, and the values of the specification.
REPAIRS_SETTING = "L5_MAX_REPAIRS_PER_UNIT"
REPLANS_SETTING = "L5_MAX_REPLANS"
SPEC_REPAIRS_PER_UNIT = 1
SPEC_REPLANS = 1
# What a rewrite is asked for: a critical or a major issue. A minor one
# leaves the text ready, a warning for the human gate.
REPAIR_SEVERITIES = ("critical", "major")
# The failures no retry can cure (until the rebase, where the runner's own
# ``retryable`` decides): the input was refused for what it is, and with the
# input unchanged it would be refused again. A refused output of the model
# is the person's to ask for: the attempt of a logical call is numbered per
# run, so the retry makes a new paid call.
UNRETRYABLE = ("invalid_input",)

# What the job runner reports of the status of a job (PR-05): the values of
# ``travelbook.jobs.models.Status`` on main.
QUEUED, RUNNING, SUCCEEDED, FAILED, PAUSED, CANCELED, STALE = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "paused",
    "canceled",
    "stale",
)
ACTIVE = (QUEUED, RUNNING)
# A stale job is a step that was superseded (the revision or the plan moved
# on), which every flow has; only a cancelled one says the flow was stopped.
STOPPED = (CANCELED,)


def jobs():
    """The services of the job runner (PR-05). Read when they are used and not
    when this module is imported: a test puts a stand-in in their place."""
    from travelbook.jobs import services

    return services


# --- The bounds and what was used of them ------------------------------------------------


def _limit(name: str, default: int) -> int:
    value = getattr(settings, name, None)
    return default if value is None else int(value)


def repair_limit() -> int:
    """How many times a unit may be written again after a review."""
    return _limit(REPAIRS_SETTING, SPEC_REPAIRS_PER_UNIT)


def replan_limit() -> int:
    """How many times a revision may get a new plan after a review."""
    return _limit(REPLANS_SETTING, SPEC_REPLANS)


def repairs_of(units) -> list[tuple[UUID, int]]:
    """``(id of the unit, number of the review it answers)`` for every repair
    of these units, read from the rows in one question."""
    rows = Manuscript.objects.filter(unit__in=units, answers__isnull=False).values_list(
        "unit_id", "answers__number"
    )
    return list(rows)


def count_repairs(rows, *, before: Review | None = None) -> dict[UUID, int]:
    """``{id of the unit: the repairs it had}`` of the rows ``repairs_of`` read.

    ``before`` counts the repairs made before that review -- the ones the
    reviews earlier than it asked for. A review decides with those, so its
    decision read again after its own repairs were made is the decision it
    made: which unit carries a protected source does not move from one unit
    to the next while the round is being written.
    """
    counted: dict[UUID, int] = {}
    for unit_id, number in rows:
        if before is None or number < before.number:
            counted[unit_id] = counted.get(unit_id, 0) + 1
    return counted


def repairs_used(units, *, before: Review | None = None) -> dict[UUID, int]:
    """The same, asked of the rows: ``{id of the unit: the repairs it had}``."""
    return count_repairs(repairs_of(units), before=before)


def replans_used(trip, revision: int) -> int:
    """The plans a revision had beyond its first, counted from the rows."""
    return EditorialPlan.objects.filter(
        trip_id=trip.pk, revision__number=revision, supersedes__isnull=False
    ).count()


# --- What follows a review -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Repair:
    """One unit to write again: the issues of the review it answers, and the
    protected sources this write has to cite."""

    unit: NarrativeUnit
    issues: tuple[dict, ...]
    must_cite: tuple[Ref, ...] = ()


@dataclass(frozen=True, slots=True)
class Decision:
    """What the flow does with a review. ``blocked`` marks a text that no
    bounded step can cure: the job ends done -- a blocked text is a state the
    page and the approval answer for, not a broken step -- and
    ``blocked_proven`` says whether the block rests on a fault the code
    proved (an approval cannot overturn it), or on the remarks of the model
    alone."""

    repairs: tuple[Repair, ...] = ()
    replan: bool = False
    blocked: str | None = None
    blocked_proven: bool = False
    blocked_issues: tuple[dict, ...] = ()


def _missing_issues(issues: list[dict], refs) -> list[dict]:
    """The issues the code made about the protected sources named."""
    wanted = {str(ref) for ref in refs}
    return [
        issue
        for issue in issues
        if issue.get("origin") == CODE and wanted & set(issue.get("source_refs") or ())
    ]


def _uncited_issue(ref: Ref) -> dict:
    """What the code says of a protected source no text cites, in the shape an
    issue of a review carries it: the review may not have carried the remark
    itself (it read the text before a repair dropped the citation), and what
    the code sees now is what the decision names."""
    return {
        "origin": CODE,
        "code": MISSING_PROTECTED,
        "severity": CRITICAL,
        "unit_ref": None,
        "text_spec_local_id": None,
        "source_refs": [str(ref)],
        "explanation": PROTECTED_MESSAGE,
        "suggestion": CITE_SUGGESTION,
        "proven": True,
        "proof": PROOF_PROTECTED,
    }


def decide(
    plan: EditorialPlan,
    review: Review,
    *,
    units,
    repairs: Mapping[UUID, int],
    replans: int,
    repair_limit: int,
    replan_limit: int,
    missing: list | None = None,
    in_force: Mapping | None = None,
) -> Decision:
    """What follows a review, from its issues and what was used of the bounds.

    A unit with a critical or a major issue is written again while it has
    repairs left; the repair carries every issue of that unit. A minor one
    stays what it is, a warning for the human gate. A protected source no
    text cites goes to the first unit in the order of the plan that can cite
    it and has a repair left, and that write has to cite it. Such a source
    that no unit can cite is cured only by a new plan. What is left when
    nothing can be done blocks the text while it is critical -- on a fault
    the code proved, or on the remarks of the model alone -- and a warning
    for the human gate while it is not.

    ``missing`` is what no text cites now (the review's own list, or the refs
    read again from the text in force): a source a repair has since cited is
    not missing any more, whatever the review's record says, and the words of
    the text being the same does not keep the repair from counting.

    ``in_force`` is the text in force, when the caller has it read: a unit
    whose write answers this review has spent its repair of this round on it,
    and has no room for a second one -- the job that would carry it exists
    already, and nothing would run.
    """
    uncited = list(review.missing) if missing is None else [str(ref) for ref in missing]
    # A remark that a protected source is missing stands only for what is
    # still uncited; what a repair has since cited is cured.
    issues = [
        issue
        for issue in review.issues
        if issue.get("code") != MISSING_PROTECTED
        or bool(set(issue.get("source_refs") or ()) & set(uncited))
        or (not issue.get("source_refs") and bool(uncited))
    ]
    mine: dict[str, list[dict]] = {}
    for issue in issues:
        if issue.get("unit_ref"):
            mine.setdefault(str(issue["unit_ref"]), []).append(issue)
    ordered = list(units)
    can_cite = {unit.pk: citable_of(brief_of(plan, unit, units=ordered)) for unit in ordered}
    chosen: dict[UUID, dict] = {}

    def has_room(unit) -> bool:
        answered = (
            in_force is not None
            and unit.pk in in_force
            and in_force[unit.pk].answers_id == review.id
        )
        if answered:
            return False  # its write answers this review: no second repair of the same one
        return unit.pk in chosen or repairs.get(unit.pk, 0) < repair_limit

    uncited_protected = []
    for ref in uncited:
        wanted = Ref.parse(ref)
        found = next(
            (unit for unit in ordered if wanted in can_cite[unit.pk] and has_room(unit)), None
        )
        if found is None:
            uncited_protected.append(wanted)
        else:
            chosen.setdefault(found.pk, {"unit": found, "carry": []})["carry"].append(wanted)
    for unit in ordered:
        own = mine.get(str(unit_ref(unit)), [])
        if unit.pk not in chosen:
            if not has_room(unit) or not any(
                issue["code"] in REWRITE_CODES and issue.get("severity") in REPAIR_SEVERITIES
                for issue in own
            ):
                continue  # no room for a repair of this review, or nothing a rewrite cures
            chosen[unit.pk] = {"unit": unit, "carry": []}
        chosen[unit.pk]["issues"] = [*own, *_missing_issues(issues, chosen[unit.pk]["carry"])]
    if uncited_protected:
        if replans < replan_limit:
            return Decision(replan=True)
        named = _missing_issues(issues, uncited_protected)
        remarked = {ref for issue in named for ref in issue.get("source_refs") or ()}
        return Decision(
            blocked=MISSING_PROTECTED,
            # A source the user protected and no text cites is a fact the code
            # checked: the block it makes is proven.
            blocked_proven=True,
            blocked_issues=tuple(named)
            + tuple(_uncited_issue(ref) for ref in uncited_protected if str(ref) not in remarked),
        )
    repairs_out = tuple(
        Repair(entry["unit"], tuple(entry["issues"]), tuple(entry["carry"]))
        for entry in sorted(chosen.values(), key=lambda entry: entry["unit"].order)
    )
    if repairs_out:
        return Decision(repairs=repairs_out)
    left = tuple(issue for issue in issues if issue.get("severity") == CRITICAL)
    if left:
        # A critical remark the code checked and found true is a proven fault;
        # remarks the code could not check stay the word of the model alone.
        proven = any(issue.get("origin") == CODE or issue.get("proven") for issue in left)
        return Decision(blocked=BLOCKED, blocked_proven=proven, blocked_issues=left)
    return Decision()


# --- The handlers ------------------------------------------------------------------------------


def _revision_in_force(job: Job):
    """The revision of the job is the one in force, or 409 before anything is
    asked of the model: a job of an earlier revision ends stale and costs
    nothing."""
    return trips.revision_in_force(job.trip, expected_revision=job.revision)


def _payload(job: Job) -> Mapping:
    return job.payload if isinstance(job.payload, Mapping) else {}


def _plan_in_force(job: Job) -> EditorialPlan:
    plan = current_plan(job.trip, revision=job.revision)
    if plan is None:
        raise unprocessable("invalid_input", NO_PLAN, {"revision": job.revision})
    return plan


def _enqueue(trip, operation: str, payload: Mapping, revision: int):
    job, _created = jobs().enqueue(trip, operation=operation, payload=payload, revision=revision)
    return job


def _is_complete(units, in_force: Mapping) -> bool:
    return all(unit.pk in in_force for unit in units if unit.texts.all())


def _enqueue_review(trip, plan: EditorialPlan, *, answered: Review | None, in_force: Mapping):
    """The review of the round, keyed by the plan and by what has been
    reviewed already. The step that ends a round asks for it -- the write
    that completes the manuscript, the last repair of a round -- and a
    repair opens the round after the review it answers. A first write asks
    for the review of the text as it stands: the review that already read
    these very words is that one -- the job it was asked under is keyed by
    what had been reviewed before it -- and words no review has seen open a
    new round.

    The runner answers the job that exists as it is, whatever state it is
    in, and only its retry makes it run again: when the answer is the job an
    earlier, raced delivery left stale, the round is over now and the review
    it waited for is asked for with that retry."""
    last = latest_review(plan)
    if answered is not None:
        after: int = answered.number
    elif last is None:
        after = 0
    elif last.manuscript_hash == text_hash(plan, in_force):
        after = last.number - 1  # the review of these very words is the one in force
    else:
        after = last.number
    job = _enqueue(trip, REVIEW, {"plan_id": str(plan.id), "after": after}, plan.revision.number)
    if job.status == STALE:
        try:
            jobs().retry(job.trip, job.id)
        except ApiError:
            # Another step's retry won the race -- or the revision moved and
            # the runner refuses the retry of a job it no longer reports (its
            # ``jobs_of`` is the jobs of the revision in force). The ask goes
            # with the job as the runner holds it now, or as the enqueue
            # answered it, when no row reports it any more.
            row = next((row for row in jobs().jobs_of(trip) if row["id"] == str(job.id)), None)
            if row is not None:
                job.status = row["status"]
    return job


def _still_missing(review: Review, in_force: Mapping) -> list[str]:
    """What the review named missing that no text cites now: a repair has
    cured what it cites, whatever the review's record says."""
    cited = {
        Ref.parse(ref)
        for row in in_force.values()
        for block in row.blocks.all()
        for ref in block.component.request.source_refs
    }
    return [ref for ref in review.missing if Ref.parse(ref) not in cited]


def _round_pending(trip, plan: EditorialPlan, answered, units, in_force: Mapping) -> bool:
    """Whether the round the text now completes still waits for a repair of
    its own: the review is asked for by the step that ends the round -- the
    last repair of it, or the write that completes the manuscript -- and
    never while one of the repairs the review asked for has no text yet."""
    last = answered if answered is not None else review_of_words(plan, in_force)
    if last is None:
        return False
    earlier = decide(
        plan,
        last,
        units=units,
        repairs=repairs_used(units, before=last),
        replans=replans_used(trip, plan.revision.number),
        repair_limit=repair_limit(),
        replan_limit=replan_limit(),
        missing=_still_missing(last, in_force),
        in_force=in_force,
    )
    return bool(pending_repairs(earlier, last, in_force))


def _plan_already_made(job: Job, source: PlanInput) -> EditorialPlan | None:
    """The plan this job's input already produced, when it did -- found before
    the completer is asked: a job that runs again after its effect was stored
    pays for no second plan and spends no replan. A first plan is the plan of
    this revision with the same input and no predecessor; a replan is the
    plan that superseded the plan of the review the job names."""
    named = _payload(job).get("replan_of")
    if named is None:
        return EditorialPlan.objects.filter(
            trip_id=job.trip.pk,
            revision__number=job.revision,
            input_hash=source.input_hash,
            supersedes__isnull=True,
        ).first()
    review = Review.objects.filter(pk=named).select_related("plan").first()
    if review is None:
        return None
    return EditorialPlan.objects.filter(supersedes_id=review.plan_id).first()


def plan_flow_handler(
    complete: Completer, build_snapshot: SnapshotSource, *, input_budget: int = PLAN_CHAR_BUDGET
) -> Handler:
    """The handler of the plan job of the flow. The plan is the one of PR-16,
    made in the revision of the job; what this adds is the writing of it.

    A snapshot no plan can be made from raises 422 ``invalid_input`` before
    anything is asked of the model. Delivered again, the plan is the one this
    input already made (``_plan_already_made``), and only the writes still
    missing are enqueued: nothing that was written fails or is paid again.
    """

    def handle(job: Job) -> Mapping[str, Any]:
        _revision_in_force(job)
        # The snapshot is stamped with what it was built for, as the plan
        # handler of PR-17 stamps its: the store refuses a view built for
        # another trip or revision, or one that names nothing at all.
        source = build_input(
            Snapshot(
                build_snapshot(job.trip, job.revision),
                trip_id=job.trip.pk,
                revision=job.revision,
            ),
            budget=input_budget,
        )
        plan = _plan_already_made(job, source) or make_plan(
            job.trip, source, complete, job=job, expected_revision=job.revision
        )
        in_force = manuscripts_in_force(plan)
        writes = [
            _enqueue(job.trip, WRITE, {"unit_ref": str(unit_ref(unit))}, plan.revision.number)
            for unit in ordered_units(plan)
            if unit.texts.all() and unit.pk not in in_force
        ]
        return plan_result(plan) | {
            "replan_of": _payload(job).get("replan_of"),
            "writes": [str(queued.id) for queued in writes],
        }

    return handle


def _unit_named(plan: EditorialPlan, named) -> NarrativeUnit:
    """The unit of the plan in force the job names, if it has a text."""
    if named is not None:
        for unit in ordered_units(plan):
            if str(unit_ref(unit)) == named and unit.texts.all():
                return unit
    raise unprocessable("invalid_input", NO_UNIT, {"unit_ref": named})


def _review_answered(plan: EditorialPlan, named) -> Review | None:
    """The review a repair answers: a review of this plan, or None for a first
    write. A review of another plan is not this job's to answer (409)."""
    if named is None:
        return None
    try:
        review = Review.objects.get(pk=named, plan=plan)
    except (Review.DoesNotExist, ValueError, TypeError):
        raise conflict(PLANNED, {"plan_id": str(plan.id)}) from None
    return review


def unit_flow_handler(
    complete: Completer, build_snapshot: SnapshotSource, *, budget: int = INPUT_CHAR_BUDGET
) -> Handler:
    """The handler that writes one unit of the plan in force.

    The payload names the unit (``unit_ref``). A repair also names the review
    it answers (``repair_of``) and carries its issues (``issues``) and the
    protected sources the write has to cite (``must_cite``). The job is done
    when a write of this unit answers the review it is for -- none, for a
    first write -- and then nothing is asked: the write in force may already
    be a later one (a repair made since), and writing again would pay twice
    and sweep that repair away. When the last unit of the plan gets its text,
    the review is enqueued.
    """

    def handle(job: Job) -> Mapping[str, Any]:
        _revision_in_force(job)
        plan = _plan_in_force(job)
        payload = _payload(job)
        unit = _unit_named(plan, payload.get("unit_ref"))
        review = _review_answered(plan, payload.get("repair_of"))
        units = ordered_units(plan)
        in_force = manuscripts_in_force(plan)
        stored = in_force.get(unit.pk)
        if not Manuscript.objects.filter(unit=unit, answers=review).exists():
            # Stamped as PR-17 stamps the writes: the store refuses a view
            # built for another trip or revision.
            snapshot = Snapshot(
                build_snapshot(job.trip, job.revision),
                trip_id=job.trip.pk,
                revision=job.revision,
            )
            source = build_write_input(
                brief_of(
                    plan,
                    unit,
                    units=units,
                    written_before=written_before(units, unit, in_force),
                ),
                snapshot,
                budget=budget,
                issues=payload.get("issues") or (),
                must_cite=[Ref.parse(ref) for ref in payload.get("must_cite") or ()],
            )
            answer = complete(
                source.prompt(),
                trip=job.trip,
                job=job,
                schema=SCHEMA,
                validate=source.problems,
            )
            stored = in_force[unit.pk] = with_blocks(
                apply_write(
                    job.trip,
                    answer.data,
                    source=source,
                    model_call_id=answer.model_call_id,
                    expected_revision=job.revision,
                    answers=review,
                )
            )
            # The round's end is decided on what the rows hold NOW, after
            # this write: another worker may have finished its own repair
            # while this one was with the model, and the view read before the
            # call knew nothing of it.
            in_force = manuscripts_in_force(plan)
            stored = in_force[unit.pk]
        result = manuscript_result(plan, [unit], {unit.pk: stored}) | {
            "repair": review is not None,
            "complete": _is_complete(units, in_force),
        }
        if result["complete"] and not _round_pending(job.trip, plan, review, units, in_force):
            result["review_job_id"] = str(
                _enqueue_review(job.trip, plan, answered=review, in_force=in_force).id
            )
        return result

    return handle


def pending_repairs(decision: Decision, review: Review, in_force: Mapping) -> list[str]:
    """The repairs a review decided that have no text yet: the round is not
    over while one of them is still queued, running or failed. The repair
    that wrote the words its review had already read stores a write that
    answers it -- the words are no new text, and the round's review is the
    review of those words, asked for once."""
    return [
        str(unit_ref(repair.unit))
        for repair in decision.repairs
        if (written := in_force.get(repair.unit.pk)) is None or written.answers_id != review.id
    ]


def review_flow_handler(
    complete: Completer, build_snapshot: SnapshotSource, *, budget: int = INPUT_CHAR_BUDGET
) -> Handler:
    """The handler of the review job: the review of ``reviewing``, and what
    follows it.

    The review runs only when every unit has its text and every repair of the
    previous round has its text; until then the delivery ends stale and asks
    nothing -- the step that ends the waiting asks for the review again:
    under the same key while the words are the ones the review read, under
    the key of the round's own review when a repair has moved them, and the
    fresh job runs then. A text that was reviewed already is not reviewed
    again: the decision is made again from that review, with its repairs
    made. When no bounded step can cure what the review found, the job fails
    with 422 and the issues named.
    """

    def handle(job: Job) -> Mapping[str, Any]:
        _revision_in_force(job)
        plan = _plan_in_force(job)
        named = _payload(job).get("plan_id")
        if named is not None and str(plan.id) != named:
            raise conflict(PLANNED, {"plan_id": str(plan.id)})
        units = ordered_units(plan)
        in_force = manuscripts_in_force(plan)
        if not _is_complete(units, in_force):
            raise conflict(WAITING_MESSAGE)  # the write that completes asks again
        last = latest_review(plan)
        bounds = {
            "units": units,
            "replans": replans_used(job.trip, job.revision),
            "repair_limit": repair_limit(),
            "replan_limit": replan_limit(),
        }
        if last is not None:
            # What the last review decided, read again from the rows: the same
            # decision it made, whatever its own repairs did since.
            earlier = decide(
                plan,
                last,
                repairs=repairs_used(units, before=last),
                missing=_still_missing(last, in_force),
                in_force=in_force,
                **bounds,
            )
            pending = pending_repairs(earlier, last, in_force)
            if pending:
                raise conflict(WAITING_MESSAGE)  # the repair that ends the round asks again
        snapshot = build_snapshot(job.trip, job.revision)
        source = build_review_input(plan, snapshot, in_force=in_force, budget=budget)
        # The review of the words in force, when there is one -- the newest
        # that read them, whatever later rounds read after it: a text that
        # returns to earlier words is the text that review read, and is not
        # asked for again.
        reviewed = (
            Review.objects.filter(plan=plan, manuscript_hash=source.manuscript_hash)
            .order_by("-created_at", "-number")
            .first()
        )
        if reviewed is not None:
            # These very words were reviewed: nothing is asked again. Its
            # repairs have their text (the check above passed), and its
            # decision read with them made is the one that stands: what it
            # could not cure, the text keeps. What no text cites is read
            # again from this very text: a repair that cites what it must
            # does not change the words -- the hash of words and citations
            # it does change, and the round asked its own review for that --
            # so these words may be the ones an earlier review read, and
            # that review is what stands here. What it cured is cured.
            review = reviewed
            decision = decide(
                plan,
                review,
                repairs=repairs_used(units),
                missing=source.uncited,
                in_force=in_force,
                **bounds,
            )
        else:
            review = review_manuscript(
                job.trip, source, complete, job=job, expected_revision=job.revision
            )
            decision = decide(
                plan,
                review,
                repairs=repairs_used(units, before=review),
                missing=source.uncited,
                in_force=in_force,
                **bounds,
            )
        return _follow(job.trip, plan, review, decision)

    return handle


def _follow(trip, plan: EditorialPlan, review: Review, decision: Decision) -> dict[str, Any]:
    """Do what the decision says: enqueue the repairs or the replan, or end
    the review with the text blocked. A blocked text ends the job done --
    never failed: the review is kept, the text stands as it was read, and it
    is the state that says what the owner can and cannot do about it."""
    result = review_result(review)
    if decision.replan:
        queued = _enqueue(trip, PLAN, {"replan_of": str(review.id)}, plan.revision.number)
        return result | {"state": "replanning", "plan_job_id": str(queued.id)}
    repairs = []
    for repair in decision.repairs:
        queued = _enqueue(
            trip,
            WRITE,
            {
                "unit_ref": str(unit_ref(repair.unit)),
                "repair_of": str(review.id),
                "issues": list(repair.issues),
                "must_cite": [str(ref) for ref in repair.must_cite],
            },
            plan.revision.number,
        )
        repairs.append(str(queued.id))
    if repairs:
        return result | {"state": "repairing", "repair_jobs": repairs}
    if decision.blocked is not None:
        return result | {
            "state": "blocked",
            "proven": decision.blocked_proven,
            "issues": list(decision.blocked_issues),
        }
    return result | {"state": "ready"}


def register_handlers(complete: Completer, build_snapshot: SnapshotSource, registry=None) -> None:
    """Register the three handlers with the registry of the jobs (PR-05). Who
    runs the workers calls this once, with the gateway's completer and the
    snapshot builder of PR-15; nothing else registers an L5 operation."""
    if registry is None:
        from travelbook.jobs import registry as module

        registry = module
    registry.register(PLAN, plan_flow_handler(complete, build_snapshot))
    registry.register(WRITE, unit_flow_handler(complete, build_snapshot))
    registry.register(REVIEW, review_flow_handler(complete, build_snapshot))


# --- What the jobs of a revision say -----------------------------------------------------


def _deciding_failure(trip, failed: list[Mapping], latest: Mapping[str, Mapping]) -> Mapping | None:
    """The failed job that still decides the state of the flow, from what the
    runner reports of this layer's steps and from the rows.

    The newest job of each logical step decides: of the plan and of the
    review, a failure decides while it is the newest job of its step. Of the
    writes, the newest failure made after the plan in force decides while the
    round it belongs to still waits -- a unit of the plan with no text, or a
    repair the review still has none for. A failure of an earlier round -- a
    write of a plan a later plan replaced -- decides nothing: the state the
    rows hold now stands.
    """
    if not failed:
        return None
    plan = current_plan(trip)
    waiting = False
    plan_moment = ""
    if plan is not None:
        units = ordered_units(plan)
        in_force = manuscripts_in_force(plan)
        missing = any(unit.texts.all() and unit.pk not in in_force for unit in units)
        last = latest_review(plan)
        pending = []
        if last is not None:
            decision = decide(
                plan,
                last,
                units=units,
                repairs=repairs_used(units, before=last),
                replans=replans_used(trip, plan.revision.number),
                repair_limit=repair_limit(),
                replan_limit=replan_limit(),
                missing=_still_missing(last, in_force),
                in_force=in_force,
            )
            pending = pending_repairs(decision, last, in_force)
        waiting = missing or bool(pending)
        plan_moment = iso(plan.created_at)
    for row in failed:  # newest first, as the runner reports them
        operation = row.get("operation")
        if operation == WRITE:
            if waiting and (row.get("created_at") or "") > plan_moment:
                return row
        elif (latest.get(operation) or {}).get("id") == row.get("id"):
            return row
    return None


def _retryable(code: str | None) -> bool:
    """Whether trying the failed step again can change something: not for a
    refusal that says what the input was (with the input unchanged, it would
    be refused again). A refused output of the model is the person's to ask
    again: the attempt of a logical call is numbered per run, so the retry
    makes a new paid call."""
    return code not in UNRETRYABLE


def flow_status(trip, *, revision: int | None = None) -> dict[str, Any]:
    """Where the flow of a revision stands, from what the job runner reports
    of the revision in force -- its own shape, and nothing else. The jobs of
    another operation on the same trip are not this layer's: only this
    flow's steps decide. ``failed`` names the step that failed and what it
    said, for the one action that helps: trying that step again -- and
    ``retryable`` says whether trying it again can change something.
    ``paused`` names the step the runner holds for the person, with the
    reason it kept for them, while nothing else of the flow runs."""
    reported = jobs().progress(trip)
    # The ask is narrowed to this layer's steps here, in the reading of the
    # rows: the runner's ``jobs_of`` takes no filter by operation -- the ask
    # for one stands recorded for the sync of PR-05 (U7) -- so a page view
    # reads the jobs of the trip and keeps this layer's.
    rows = [
        row
        for row in jobs().jobs_of(trip)
        if row.get("operation") in OPERATIONS
        and (revision is None or row.get("revision") == revision)
    ]
    # The running rows carry no revision on main: what runs now runs for the
    # revision in force, so they are kept whatever revision is asked of.
    running = [row for row in reported.get("running") or [] if row.get("operation") in OPERATIONS]
    failed_rows = [
        row
        for row in reported.get("failed") or []
        if row.get("operation") in OPERATIONS
        and (revision is None or row.get("revision") == revision)
    ]
    latest = {
        operation: row
        for operation, row in (reported.get("latest") or {}).items()
        if operation in OPERATIONS and (revision is None or row.get("revision") == revision)
    }
    queued = sum(1 for row in rows if row.get("status") == QUEUED)
    failed = _deciding_failure(trip, failed_rows, latest)
    paused = next((row for row in rows if row.get("status") == PAUSED), None)
    if failed is not None:
        state = FAILED
    elif running or queued:
        state = RUNNING
    elif not rows:
        state = "idle"
    elif any(row.get("status") == CANCELED for row in rows):
        state = "stopped"
    elif paused is not None:
        # A state of its own: the runner holds the step for the person, with
        # the reason it kept for them -- the budget's word, not the flow's.
        state = PAUSED
    else:
        state = "done"
    # What the queued step is, the runner does not list: it is read from the
    # newest job of each operation, in the order of the flow. A step the
    # runner holds for a person is named as well: that is the one whose
    # action -- the resume of the runner -- waits for them.
    step = running[0].get("operation") if running else None
    if step is None and queued:
        step = next(
            (
                operation
                for operation in OPERATIONS
                if (latest.get(operation) or {}).get("status") == QUEUED
            ),
            None,
        )
    if step is None:
        step = next(
            (
                operation
                for operation in OPERATIONS
                if (latest.get(operation) or {}).get("status") == PAUSED
            ),
            None,
        )
    return {
        "status": state,
        "step": step,
        "pending": len(running) + queued,
        "failed": None
        if failed is None
        else {
            "job_id": failed["id"],
            "operation": failed.get("operation"),
            "attempts": failed.get("attempts"),
            "error": failed.get("error"),
            "error_code": failed.get("error_code"),
            "retryable": _retryable(failed.get("error_code")),
        },
        # The step the runner holds for the person, with the reason it kept
        # for them: the one thing the resume of the runner moves.
        "paused": None
        if paused is None
        else {
            "job_id": paused["id"],
            "operation": paused.get("operation"),
            "reason": paused.get("reason"),
        },
    }


def retry_failed(trip, *, revision: int | None = None) -> dict[str, Any]:
    """Try the failed step of a revision again, through the retry of the job
    runner -- by the trip and the id of the job, as the runner names it:
    never a blind restart, and nothing when nothing failed or when the
    failure is one no retry can cure (409)."""
    state = flow_status(trip, revision=revision)
    failed = state["failed"]
    if failed is None or not failed["retryable"]:
        raise conflict(NOTHING_TO_RETRY, {"reason": "nothing_to_retry"})
    jobs().retry(trip, failed["job_id"])
    return {"job_id": failed["job_id"], "operation": failed["operation"]}


def resume_paused(trip, *, revision: int | None = None) -> dict[str, Any]:
    """Move the step the runner holds for the person, through the resume of
    the job runner -- by the trip and the id of the job, as the runner names
    it: the held step runs again, and nothing else of the flow is touched.
    409 when nothing is held, with the reason named."""
    state = flow_status(trip, revision=revision)
    paused = state["paused"]
    if paused is None:
        raise conflict(NOTHING_TO_RESUME, {"reason": "nothing_to_resume"})
    jobs().resume(trip, paused["job_id"])
    return {"job_id": paused["job_id"], "operation": paused["operation"]}


__all__ = [
    "ACTIVE",
    "BLOCKED",
    "NOTHING_TO_RESUME",
    "NOTHING_TO_RETRY",
    "OPERATIONS",
    "PLAN",
    "REPAIRS_SETTING",
    "REPAIR_SEVERITIES",
    "REPLANS_SETTING",
    "REVIEW",
    "STOPPED",
    "UNRETRYABLE",
    "WRITE",
    "Decision",
    "Repair",
    "count_repairs",
    "decide",
    "flow_status",
    "jobs",
    "pending_repairs",
    "plan_flow_handler",
    "register_handlers",
    "repair_limit",
    "repairs_of",
    "repairs_used",
    "replan_limit",
    "replans_used",
    "resume_paused",
    "retry_failed",
    "review_flow_handler",
    "unit_flow_handler",
]
