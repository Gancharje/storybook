"""The plan of a trip: the only code that writes it.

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
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F

from travelbook.contracts.problems import Problem, refusal
from travelbook.core.errors import unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial.assembly import PlanInput
from travelbook.editorial.models import EditorialPlan, NarrativeText, NarrativeUnit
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


__all__ = [
    "apply_plan",
    "current_plan",
    "make_plan",
    "ordered_units",
    "plan_for_job",
    "plan_in_force",
    "plan_result",
]
