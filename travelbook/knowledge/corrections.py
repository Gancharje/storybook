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

What a command takes out of force is named, not guessed: the set is closed
once, in the store (``knowledge.services.invalidate``, SN6) -- the memories
first, then what cites them:

* a corrected or excluded answer takes the memories it was made from out of
  force (their spoken basis changed, or is barred from the book), and a
  corrected claim takes the memories holding it; a claim the person had
  stated loses that confirmation when everything it was confirmed on is out
  of force in the trip (L3 -- each command kept it alive while something it
  stood on stood), and the memories holding it follow;
* the component requests that cited the corrected or excluded record -- in
  ``source_refs``, or as the subject or the scope --, and the requests that
  hold a memory taken out of force as their subject or among their sources,
  stand ``excluded`` from then on, as far as they could still be chosen (a
  candidate or an approved one). A protection and its withdrawal take nothing
  out of force;
* the plans of the interview that cite anything out of force -- a funnel
  about it, or a member of a variant's drafts or photo choices that names it,
  a request the closure stood ``excluded`` included (the request itself joins
  the list, F2); a memory the closure took out of force through the demotion
  chain names the plans that cite it all the same (W1) --: the answer of a
  command lists the plans that cite what THAT command took out of force (F6),
  and ``invalidated_plans`` reads, once per trip (W3), the plans that cite
  anything any command has taken out of force: they are in force for a corpus
  that no longer stands (``knowledge.planning`` answers None for them, the
  barrier of the interview names the cause ``corrected``, and nothing reuses
  them), and planning the interview again is the interview's (PR-11).

What a correction names rides on its own row, and the readers of the trip
honor it: an answer a ``correct`` or an ``exclude`` names is covered
(``knowledge.l4.pending`` does not send the words the person overruled, and
does not pay for what the person barred from the book -- W2, F1), and what an
``exclude`` names stands out of the contexts the layers are given (W2): the
excluded memory, claim and photo stand in no context of L4 and in no input of
L3 -- the photo a standing memory keeps among its own event and context
photos included (L3: the context reads the photos the book may use, the row
keeps its own) --, an excluded memory is no scope of a branch, and no reader
extends a memory the person excluded (L1: the store refuses it as the
validator does).

Every other record keeps its force: a corrected memory is a memory with a
correction, an excluded memory is a memory the book may not use -- both stay
in the corpus of the snapshot, the one with its correction carried alongside,
the other named among the excluded references.

The state a record stands in is read by folding the rows of its reference by
the revision each command made (``state``, SN12 -- a wall clock may step
back, the revision a command made cannot): the last protection or withdrawal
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

from django.db import transaction

from travelbook.core.errors import conflict, invalid, not_found, unprocessable
from travelbook.core.refs import Ref, Verdict, resolve
from travelbook.core.refs import reason as ref_reason
from travelbook.jobs import services as jobs
from travelbook.knowledge import services as knowledge_services
from travelbook.knowledge.models import Correction, Plan
from travelbook.knowledge.upstream import named, unstorable
from travelbook.trips import services as trips

# What each command may name (spec/02: a referenced fact -- a claim --, an
# answer or a memory; the photo of an exclusion, a protection or a withdrawal
# is the card's own addition, not the spec's).
ACTIONS: dict[str, tuple[str, ...]] = {
    Correction.Action.CORRECT: ("answer", "claim", "memory"),
    Correction.Action.EXCLUDE: ("asset", "answer", "claim", "memory"),
    Correction.Action.PROTECT: ("asset", "answer", "claim", "memory"),
    Correction.Action.UNPROTECT: ("asset", "answer", "claim", "memory"),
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
    reference to the newest correction of it. ``withdrawn_at`` names, for a
    reference whose protection stands withdrawn, the number of the revision
    the withdrawal was made in: a hero chosen after it wins over it, for the
    person's later word is the one that stands (SN12, SN13). What is in force
    besides -- an excluded record that a later change took out of force, a
    hero whose photo was removed -- is the reader's to intersect
    (``editorial.snapshot``)."""

    protected: frozenset[str]
    withdrawn: frozenset[str]
    excluded: frozenset[str]
    corrected: dict[str, Correction]
    withdrawn_at: dict[str, int]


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
    force named in the answer. ``jobs`` names every live job the command takes
    stale -- queued, paused, running, or waiting to be asked again, of every
    layer (the revision moved, so their result would not be kept); the route
    asks the boundary of the interview again for the answers the extraction
    covered (SN3, Q5, AC23). The receipt is what the endpoint keeps for the
    day the command is sent again."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        # The live jobs the revision this command is about to make takes stale
        # are named under the lock of the trip, after the revision in force is
        # taken: a job asked for in between is named too, and a command that
        # is refused names nothing (SN3, Q5). Only the interview's boundary is
        # asked again for them (the route, through ``boundary_again``).
        waiting = jobs.waiting_of(trip)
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
            "invalidated": knowledge_services.invalidate(trip, row),
            "jobs": [str(job.id) for job in waiting],
        }


def plans_using(trip, cited: Iterable[str]) -> list[Plan]:
    """The accepted plans of the interview that cite any of ``cited``: a funnel
    about one of them, or a member of a variant's drafts or photo choices that
    names one. Deterministic: the order the plans were made in. The read is
    the store's (``knowledge.services.plans_citing``)."""
    return knowledge_services.plans_citing(trip, cited)


def state(trip) -> State:
    """What the commands of the person say now: the rows of the trip folded by
    the revision each command made (SN12) -- the wall clock of a row may step
    back, the revision it made cannot. The last protection or withdrawal wins,
    an exclusion has no way back, and the newest correction is the one the
    snapshot carries. Reads only."""
    protected: set[str] = set()
    withdrawn: set[str] = set()
    excluded: set[str] = set()
    corrected: dict[str, Correction] = {}
    withdrawn_at: dict[str, int] = {}
    rows = (
        Correction.objects.filter(trip_id=trip.id)
        .select_related("revision")
        .order_by("revision__number", "pk")
    )
    for row in rows:
        ref = row.target_ref
        if row.action == PROTECT:
            protected.add(ref)
            withdrawn.discard(ref)
            withdrawn_at.pop(ref, None)
        elif row.action == UNPROTECT:
            protected.discard(ref)
            withdrawn.add(ref)
            withdrawn_at[ref] = row.revision.number
        elif row.action == EXCLUDE:
            excluded.add(ref)
        else:
            corrected[ref] = row
    return State(
        frozenset(protected), frozenset(withdrawn), frozenset(excluded), corrected, withdrawn_at
    )


def invalidated_plans(trip) -> list[Plan]:
    """The accepted plans of the trip that a command of the person named (Q1):
    a plan is named when it cites the record a command named, or a memory made
    from a corrected or excluded answer, or a memory holding a corrected claim,
    or a memory the closure of a command took out of force (W1), or a request
    the closure stood excluded -- the request itself joins the list (F2).
    What the commands name is the store's one read for the trip
    (``knowledge.services.named_refs_of_trip``, W3), once per trip, whatever
    the command rows number -- the one read ``knowledge.planning`` makes. The
    receipt of a command names its own reach instead, per command (F6): the
    plans that cite what THAT command took out of force. A protection and its
    withdrawal name nothing out of force."""
    return plans_using(trip, knowledge_services.named_refs_of_trip(trip))


__all__ = [
    "ACTIONS",
    "State",
    "create",
    "invalidated_plans",
    "plans_using",
    "state",
]
