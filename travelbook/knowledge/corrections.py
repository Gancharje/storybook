"""The commands of the person over what the trip holds: correct, exclude,
protect, and the withdrawal of a protection (PR-15; spec/02
``POST /trips/{id}/corrections``).

Every command is a new row (``knowledge.models.Correction``), written once, in
the revision the command made: the service brings the trip to its next revision
first (spec/01 -- a change of the source is a new revision), so everything
built on the trip before is built for a revision that no longer stands, and
what was queued for the one that was can no longer publish. The words of a
correction are kept on their own row; what the person said before is never
rewritten, and the original stays exactly as it was stored.

What a command takes out of force is named, not guessed:

* the component requests that cited the record -- in ``source_refs``, or as the
  subject or the scope -- stand ``excluded`` from then on, as far as they could
  still be chosen (a candidate or an approved one);
* the plans of the interview that cited it -- a funnel about it, or a member of
  a variant's drafts or photo choices that names it -- are what ``plans_using``
  answers and what the answer of the command lists: they are in force for a
  corpus that no longer stands (``knowledge.planning`` answers None for them,
  the barrier of the interview names the cause ``corrected``, and nothing
  reuses them), and planning the interview again is the interview's (PR-11);
* a corrected or excluded answer takes the memories it was made from out of
  force (their spoken basis changed, or is barred from the book). Every other
  record keeps its force: a corrected memory is a memory with a correction, an
  excluded memory is a memory the book may not use -- both stay in the corpus
  of the snapshot, the one with its correction carried alongside, the other
  named among the excluded references.

The state a record stands in is read by folding the rows of its reference in
the order they were written (``state``): the last protection or withdrawal
wins, an exclusion has no way back, and the newest correction is the one the
snapshot carries. The person's own selections -- the photo chosen as a hero --
reach the reader as they are read from the interview: a hero is protected
unless the person withdrew the protection (AC13), and an explicit exclusion of
the person stands over both.

The caller holds the transaction and the lock of the trip (the endpoint goes
through ``trips.answer_request``, so a command sent again is answered with what
it answered first and stores nothing twice). No model is called here, and no
job is enqueued: nothing of this module is paid.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Q

from django.db import transaction

from travelbook.catalog import services as catalog
from travelbook.contracts.checks import members
from travelbook.core.errors import conflict, invalid, not_found, unprocessable
from travelbook.core.refs import Ref, Verdict, resolve
from travelbook.core.refs import reason as ref_reason
from travelbook.jobs import services as jobs
from travelbook.knowledge import l4
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge_services
from travelbook.knowledge.models import Correction, Funnel, Memory, Plan, Variant
from travelbook.knowledge.upstream import named, unstorable
from travelbook.trips import services as trips

# What each command may name (spec/02: a referenced fact, answer or memory; a
# photo for an exclusion or a protection; a story is an answer or a memory).
ACTIONS: dict[str, tuple[str, ...]] = {
    Correction.Action.CORRECT: ("answer", "claim", "memory"),
    Correction.Action.EXCLUDE: ("asset", "answer", "claim", "memory"),
    Correction.Action.PROTECT: ("asset", "answer", "memory"),
    Correction.Action.UNPROTECT: ("asset", "answer", "memory"),
}

ACTION_LIST = ", ".join(ACTIONS)
CORRECT, EXCLUDE, PROTECT, UNPROTECT = (
    Correction.Action.CORRECT,
    Correction.Action.EXCLUDE,
    Correction.Action.PROTECT,
    Correction.Action.UNPROTECT,
)

EMPTY_TEXT = "A correction carries the words it corrects with."
NOT_WORDS = (
    "Only a correction carries words; an exclusion, a protection and a withdrawal say nothing."
)
TOO_LONG = "The correction is longer than the trip lets a story be ({} characters)."
UNSTORABLE = "The correction holds a character the records cannot keep as it was typed."
NOT_IN_FORCE = "The record is no longer in force."


@dataclass(frozen=True, slots=True)
class State:
    """What the commands of the person say now, folded. ``corrected`` maps a
    reference to the newest correction of it. What is in force besides -- an
    excluded record that a later change took out of force, a hero whose photo
    was removed -- is the reader's to intersect (``editorial.snapshot``)."""

    protected: frozenset[str]
    withdrawn: frozenset[str]
    excluded: frozenset[str]
    corrected: dict[str, Correction]


def _ref(text: object) -> Ref:
    """The reference the command names, or 400. A string that is no reference
    is not a command of this route."""
    try:
        return Ref.parse(text)
    except ValueError as error:
        raise invalid(str(error), {"target_ref": [str(error)]}) from None


def _check_command(trip, action: object, ref: Ref, text: object) -> None:
    """What a command must satisfy before anything is read from the store."""
    kinds = ACTIONS.get(action) if isinstance(action, str) else None
    if kinds is None:
        raise invalid(
            f"action is one of: {ACTION_LIST}.", {"action": [f"action is one of: {ACTION_LIST}."]}
        )
    if ref.kind not in kinds:
        raise invalid(
            f"{action} names a record of one of: {', '.join(kinds)}.",
            {"target_ref": [f"{action} names a record of one of: {', '.join(kinds)}."]},
        )
    if action == CORRECT:
        if not isinstance(text, str) or not text.strip():
            raise unprocessable("invalid_input", EMPTY_TEXT, {"text": [EMPTY_TEXT]})
        limit = trips.limits_of(trip).max_story_chars
        if len(text) > limit:
            raise unprocessable(
                "invalid_input", TOO_LONG.format(limit), {"text": [TOO_LONG.format(limit)]}
            )
        if (character := unstorable(text)) is not None:
            raise unprocessable(
                "invalid_input", UNSTORABLE, {"text": [f"{UNSTORABLE} ({named(character)})"]}
            )
    elif text not in ("", None):
        raise invalid(NOT_WORDS, {"text": [NOT_WORDS]})


def _check_target(trip, ref: Ref, revision: int) -> object:
    """The record of this trip the command names, in force. A record of another
    trip, as every record the trip does not hold, is 404: the caller is not
    told what exists. One that a change took out of force is 409."""
    outcome = resolve(trip.id, ref, revision=revision)
    if outcome.verdict is Verdict.DANGLING:
        raise not_found()
    if outcome.verdict is not Verdict.RESOLVED:
        raise conflict(NOT_IN_FORCE, {"target_ref": [ref_reason(outcome)]})
    return outcome.record


def create(
    trip,
    *,
    action: str,
    target_ref: str,
    text: str = "",
    idempotency_key: str,
    request_hash: str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """One command of the person, in one transaction of its own: the trip to
    its next revision, the row written once, and what the command took out of
    force named in the answer. ``jobs`` names the queued extractions the
    command took stale (the revision moved, so their result would not be
    kept); the route asks the boundary of the interview again for the answers
    they covered (SN3, AC23). The receipt is what the endpoint keeps for the
    day the command is sent again."""
    with transaction.atomic():
        # The extractions that wait for a worker are taken stale by the
        # revision this command is about to make; they are named before, so
        # that the answer says what the command ended (SN3).
        waiting = jobs.waiting_of(trip, l4.OPERATION)
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        ref = _ref(target_ref)
        _check_command(trip, action, ref, text)
        _check_target(trip, ref, revision.number)
        made = trips.advance_revision(trip, trips.REASON_CORRECTED)
        row = Correction.objects.create(
            trip=trip,
            revision=made,
            action=action,
            target_ref=str(ref),
            text=text if action == CORRECT else "",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        return {
            "correction_id": str(row.id),
            "action": action,
            "target_ref": str(ref),
            "revision": made.number,
            "invalidated": _invalidate(trip, action, ref),
            "jobs": [str(job.id) for job in waiting],
        }


def _invalidate(trip, action: str, ref: Ref) -> dict[str, list[str]]:
    """What the command took out of force, named: the requests that cited its
    record stand excluded from then on; the plans that cited it are listed; a
    corrected or excluded answer takes the memories made from it out of force.
    Nothing of what the command cites is erased: a request keeps its row, a
    plan keeps its rows, a memory keeps its row and its evidence."""
    taken: dict[str, list[str]] = {"requests": [], "memories": [], "plans": []}
    named_ref = str(ref)
    for asked in _requests_using(trip, named_ref):
        asked.status = catalog.EXCLUDED
        asked.save(update_fields=["status", "updated_at"])
        taken["requests"].append(str(knowledge_services.ref_of(asked)))
    if action in (CORRECT, EXCLUDE) and ref.kind == "answer":
        for memory in _memories_citing(trip, named_ref):
            memory.active = False
            memory.save(update_fields=["active", "updated_at"])
            taken["memories"].append(str(knowledge_refs.memory_ref(memory)))
    taken["plans"] = [str(plan.id) for plan in plans_using(trip, [named_ref])]
    return taken


def _requests_using(trip, ref: str) -> list:
    """The requests of the trip that cite ``ref`` -- in ``source_refs``, or as
    the subject or the scope -- and may still be chosen: a candidate or an
    approved one. One queued, ready, failed or excluded already is not taken
    again. PostgreSQL holds the citation in the JSON array (``@>``). Reached
    through the trip, as the plan reads them (``knowledge.planning``)."""
    return list(
        trip.component_requests.filter(trip_id=trip.id)
        .filter(Q(source_refs__contains=[ref]) | Q(subject_ref=ref) | Q(scope_ref=ref))
        .filter(status__in=catalog.SELECTABLE)
        .order_by("created_at", "pk")
    )


def _memories_citing(trip, ref: str) -> list[Memory]:
    """The memories of the trip in force that were made from the answer
    ``ref``."""
    return list(
        Memory.objects.filter(
            trip_id=trip.id, active=True, original_answer_refs__contains=[ref]
        ).order_by("created_at", "pk")
    )


def plans_using(trip, cited: Iterable[str]) -> list[Plan]:
    """The accepted plans of the interview that cite any of ``cited``: a funnel
    about one of them, or a member of a variant's drafts or photo choices that
    names one. Deterministic: the order the plans were made in."""
    wanted = {item for item in cited if isinstance(item, str)}
    if not wanted:
        return []
    plans = list(
        Plan.objects.filter(trip_id=trip.id, status=Plan.Status.ACCEPTED).order_by(
            "created_at", "pk"
        )
    )
    if not plans:
        return []
    hits: set[int] = set()
    funnels = list(Funnel.objects.filter(plan__in=plans).only("id", "plan_id", "scope_ref"))
    plan_of_funnel = {funnel.id: funnel.plan_id for funnel in funnels}
    for funnel in funnels:
        if funnel.scope_ref in wanted:
            hits.add(funnel.plan_id)
    for variant in Variant.objects.filter(funnel__plan__in=plans):
        document = {
            "options": variant.options,
            "guard_option_ids": variant.guard_option_ids,
            "photo_ids": variant.photo_ids,
        }
        if any(
            isinstance(value, str) and value in wanted
            for _key, value, _where, _container, _draft in members(document)
        ):
            plan_id = plan_of_funnel.get(variant.funnel_id)
            if plan_id is not None:
                hits.add(plan_id)
    return [plan for plan in plans if plan.id in hits]


def state(trip) -> State:
    """What the commands of the person say now: the rows of the trip folded in
    the order they were written. Reads only."""
    protected: set[str] = set()
    withdrawn: set[str] = set()
    excluded: set[str] = set()
    corrected: dict[str, Correction] = {}
    for row in Correction.objects.filter(trip_id=trip.id).order_by("created_at", "pk"):
        ref = row.target_ref
        if row.action == PROTECT:
            protected.add(ref)
            withdrawn.discard(ref)
        elif row.action == UNPROTECT:
            protected.discard(ref)
            withdrawn.add(ref)
        elif row.action == EXCLUDE:
            excluded.add(ref)
        else:
            corrected[ref] = row
    return State(frozenset(protected), frozenset(withdrawn), frozenset(excluded), corrected)


def invalidated_plans(trip) -> list[Plan]:
    """The accepted plans of the trip that cite a record one of the person's
    commands named: in force for a corpus that no longer stands."""
    return plans_using(
        trip, Correction.objects.filter(trip_id=trip.id).values_list("target_ref", flat=True)
    )


__all__ = [
    "ACTIONS",
    "State",
    "create",
    "invalidated_plans",
    "plans_using",
    "state",
]
