"""The lifecycle of a request where it needs the evidence and the capabilities.

``catalog.lifecycle`` moves a request and guards the move with what the records
of the trip can say; it reads no knowledge record and knows no capability.
This module adds the two, in the order the planner uses them:

* ``materialize`` reads a request against its records again -- the payload as
  the records give it -- and writes the cache key of the request;
* ``availability`` says whether a request can be made here and now, flag by
  flag, and whether a component that was made can be used;
* ``_schedule``, ``fail`` and ``retry`` move a request through its
  production: approved → queued → ready, or failed and back to queued. The
  scheduling is the ask's own move (``production.enqueue``), private: no
  public door leaves a request queued without the job that makes it.

Every function names the trip and writes with the revision in force: a
result made for another revision gets 409 and nothing is stored. The caller
is responsible for the right to the trip.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from travelbook.artwork import capabilities, reachability
from travelbook.artwork import materialize as reading
from travelbook.catalog import lifecycle, rules
from travelbook.contracts.problems import MAX_REPORTED, Problem
from travelbook.core.errors import ApiError, conflict
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.catalog.models import ComponentRequest
    from travelbook.trips.models import Trip


@dataclass(frozen=True, slots=True)
class Materialized:
    """A request read against its records, at the revision in force."""

    request: ComponentRequest
    # The payload as the records give it.
    resolved: dict
    # ``{reference: what its record says}``, for the records that could be read.
    records: dict
    # What the request is made from: the kinds a person may correct or exclude.
    sources: tuple[str, ...]
    cache_key: str
    # The request was made for an earlier revision.
    stale: bool
    # A reference is out of force, or the contract, the type or the role no longer holds.
    evidence: tuple[Problem, ...]
    # What the records say differs from what the request says.
    payload: tuple[Problem, ...]
    # What it depends on is not there for it.
    dependencies: tuple[Problem, ...]
    # A draft that still waits for its option.
    waiting: tuple[Problem, ...]

    @property
    def problems(self) -> tuple[Problem, ...]:
        return (*self.evidence, *self.payload, *self.dependencies, *self.waiting)

    @property
    def inputs_ok(self) -> bool:
        """The request is current and nothing is wrong with what it rests on."""
        return not self.stale and not self.problems


@dataclass(frozen=True, slots=True)
class Availability:
    """Whether a request can be made here and now, and why not.

    Each flag says one thing that must hold. ``inputs_ok`` is what the
    evidence says whatever the status; ``producible`` adds a way of making
    the type and a status that has not been made yet; ``ready`` is a
    component in force, with a producer of this build behind it.
    ``fallbacks`` come from the registry: what may take the type's place.
    Whether a book may go without the type at all is not said here: that is
    the chosen variant's business (PR-23, PR-25; ADR-0048), and the evidence
    decides what is asked for (ADR-0015).
    """

    status: str
    fallbacks: tuple[str, ...]
    # The baseline way of making the type (``catalog.rules``).
    production: str
    cache_key: str
    # Made for the revision in force.
    current: bool
    # Every reference exists and is in force, and the contract still holds.
    evidence: bool
    # What the records say equals what the request says.
    payload: bool
    # Everything it depends on exists and is active.
    dependencies: bool
    # A draft no longer waits for its option.
    activated: bool
    # A way of making the type has a producer in the profile.
    capability: bool
    # The component of the request exists and is in force.
    component: bool
    problems: tuple[Problem, ...]

    @property
    def inputs_ok(self) -> bool:
        return (
            self.current and self.evidence and self.payload and self.dependencies and self.activated
        )

    @property
    def producible(self) -> bool:
        return (
            self.inputs_ok
            and self.capability
            and self.status in (lifecycle.CANDIDATE, lifecycle.APPROVED)
        )

    @property
    def ready(self) -> bool:
        """A component in force, with a producer of this build behind it."""
        return (
            self.inputs_ok and self.capability and self.component and self.status == lifecycle.READY
        )

    def as_json(self) -> dict:
        """The availability as the API and the page may show it."""
        return {
            "status": self.status,
            "producible": self.producible,
            "ready": self.ready,
            "fallbacks": list(self.fallbacks),
            "production": self.production,
            "flags": {
                "current": self.current,
                "evidence": self.evidence,
                "payload": self.payload,
                "dependencies": self.dependencies,
                "activated": self.activated,
                "capability": self.capability,
                "component": self.component,
            },
            "problems": [problem.as_json() for problem in self.problems],
        }


def materialize(
    trip: Trip, request: ComponentRequest, *, expected_revision: int | None = None
) -> Materialized:
    """Read a request against its records, in the revision in force, and
    write the cache key of the resolved inputs on the request.

    Nothing is refused: what is wrong is in the result, under the flag it
    belongs to. A request of an earlier revision is ``stale`` and keeps the
    key it had. A request of another trip is a mistake of the caller: nothing
    of one trip is written on the record of another.
    """
    if request.trip_id != trip.id:
        raise ValueError("the request is not a request of this trip")
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        evidence = lifecycle.in_force_problems(trip.id, revision.number, request)
        found = reading.resolve(trip.id, revision.number, request, {p.path for p in evidence})
        dependencies = lifecycle.dependency_problems(trip.id, revision.number, request.dependencies)
        waiting = lifecycle.waiting_problems(request)
        key = reading.input_key(request, found.records)
        stale = request.revision_id != revision.pk
        if not stale and request.cache_key != key:
            lifecycle.remember_inputs(request, key)
        return Materialized(
            request=request,
            resolved=found.resolved,
            records=found.records,
            sources=tuple(lifecycle.source_links(request)),
            cache_key=key,
            stale=stale,
            evidence=tuple(evidence),
            payload=found.problems,
            dependencies=tuple(dependencies),
            waiting=tuple(waiting),
        )


def availability(
    trip: Trip,
    request: ComponentRequest,
    *,
    profile: capabilities.Profile | None = None,
    expected_revision: int | None = None,
) -> Availability:
    """Whether a request can be made here and now, or its component used.

    ``profile`` is the ways of making a component that have a producer; the
    one of this build is used when none is given. After the revision check
    the trip's requests are reconciled: a request whose production job ended
    outside the handler does not wait for it (ADR-0049, item 4). A read that
    names a revision the trip has left is refused before it settles
    anything.
    """
    # At call time: production reads this module, so a module-level import
    # would be circular.
    from travelbook.artwork import production

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    production.reconcile(trip)
    found = profile if profile is not None else capabilities.current()
    made = materialize(trip, request, expected_revision=revision.number)
    rule = rules.rule(request.type)
    if rule is None:
        raise ValueError(f"{request.type!r} is not a type of the registry")
    return Availability(
        status=request.status,
        fallbacks=rule.fallbacks,
        production=rule.production,
        cache_key=made.cache_key,
        current=not made.stale,
        evidence=not made.evidence,
        payload=not made.payload,
        dependencies=not made.dependencies,
        activated=not made.waiting,
        capability=found.can(rule.production),
        component=lifecycle.component_in_force(request),
        problems=made.problems,
    )


def _reasons(found: Availability, request: ComponentRequest) -> list[Problem]:
    """What keeps a request from being made, for the refusal that says so:
    its problems, and a missing way of making its type."""
    reasons = list(found.problems)
    if not found.capability:
        reasons.append(
            Problem(
                "$.type",
                "capability",
                f"{request.type} is made by {found.production}, which has no producer here",
            )
        )
    return reasons


def _refused_to_make(found: Availability, request: ComponentRequest) -> ApiError:
    """The 409 that says why a request cannot be made: its problems, and a
    missing way of making its type."""
    return conflict(
        "The request cannot be made here and now.",
        {
            "status": found.status,
            "problems": [problem.as_json() for problem in _reasons(found, request)[:MAX_REPORTED]],
        },
    )


def _schedule(
    trip: Trip,
    request: ComponentRequest,
    *,
    profile: capabilities.Profile | None = None,
    expected_revision: int | None = None,
) -> ComponentRequest:
    """approved → queued, for a request that can be made here and now -- the
    ask's own move (``production.enqueue``), and no door of its own: no
    caller may leave a request queued without the job that makes it, so the
    ask alone schedules, making the job with the move in its transaction.
    What cannot be made, or rests on something out of force, is refused with
    409 and the availability says why; it is neither queued nor made. The
    payload as the records give it and the capability are said again under
    the lock, about the row as the database holds it: ``producible`` is
    nobody's word but this build's."""
    found = profile if profile is not None else capabilities.current()
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = lifecycle.locked(trip, request, revision)
        if current.status == lifecycle.QUEUED:
            return current
        said = availability(trip, current, profile=found)
        if not said.producible:
            raise _refused_to_make(said, current)
        queued = lifecycle.schedule(trip, current, expected_revision=expected_revision)
        request.status = queued.status
        return queued


def fail(trip: Trip, request: ComponentRequest) -> ComponentRequest:
    """queued → failed: the production of the request failed."""
    return lifecycle.fail(trip, request)


def _retry(
    trip: Trip,
    request: ComponentRequest,
    *,
    profile: capabilities.Profile | None = None,
    expected_revision: int | None = None,
) -> ComponentRequest:
    """failed → queued, for what can be made here and now, said again under
    the lock as ``_schedule`` says it. The move is the door back in's own
    (``production.retry``): no public door of this module moves a request to
    queued without the job that makes it."""
    found = profile if profile is not None else capabilities.current()
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = lifecycle.locked(trip, request, revision)
        if current.status == lifecycle.QUEUED:
            return current
        said = availability(trip, current, profile=found)
        if not (said.inputs_ok and said.capability):
            raise _refused_to_make(said, current)
        retried = lifecycle.retry(trip, current, expected_revision=expected_revision)
        request.status = retried.status
        return retried


def reachability_report(evaluations) -> dict:
    """The reachability report of the catalog, from the slot-coverage rows
    the caller hands in (``travelbook.publishing.slot_coverage`` evaluates
    them; ``artwork`` imports no publishing module) -- wrapped by
    ``artwork.reachability``."""
    return reachability.report(evaluations)


__all__ = [
    "Availability",
    "Materialized",
    "availability",
    "fail",
    "materialize",
    "reachability_report",
]
