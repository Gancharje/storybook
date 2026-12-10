"""The layout service: the plan in force becomes the book's layout, once.

``prepare_layout`` reads the editorial plan in force, assembles the planner's
units from the records that exist -- the visual requests of the catalog
(``catalog.ComponentRequest`` rows of this revision), the written texts of
the manuscript (ready components), the protected references of the plan --
runs the pure planner (``travelbook.publishing.planner``) and stores the
manifest (``publishing.BookPlan``). One editorial plan and one manuscript
in force are laid out once: a redelivered job, or a second ask on the same
manuscript, is answered from the stored row without planning again; a
repair of the manuscript plans a new row, the one it supersedes named.

What is produced is decided here and only here: for every placement the
chosen layout asks for and no component fills, the production of the
component is asked for through the artwork's own door -- the request is
approved (the plan in force is the authority the lifecycle gives L5) and
``artwork.production.enqueue`` schedules it, at the target pixels the
slot's rect and its ``min_dpi`` give. A blocked plan schedules nothing: a
layout no output can satisfy is a fact before a paid call, not after
(check first, pay second). An order the door refuses is a block of the
plan, recorded, never an exception -- and nothing is scheduled while one
order is refused. A blocked plan is what a bounded L5 replan repairs -- and
the budget of the replans is enforced here: the specification allows one
global replan per revision (``settings.L5_MAX_REPLANS``), so a plan
numbered past the first plus the replans is refused the layout, with the
conflict named, not silently replanned again.

The unit's candidates that the layout leaves out are recorded in the
manifest's omissions -- an omitted optional item is a recorded fact, never
a silent loss (spec/01: "record omissions + reasons").

The script of the book (``latin`` or ``cyrillic``, the calibration
``capacity`` measures with) travels in the job's payload: the caller that
knows the language of the trip names it; the default is ``latin``. The
language plumbing of the flow is the integration round's to wire.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction

from travelbook.artwork import capabilities
from travelbook.catalog import lifecycle
from travelbook.catalog import refs as catalog_refs
from travelbook.catalog import services as catalog
from travelbook.core.errors import ApiError, conflict
from travelbook.core.refs import Ref
from travelbook.editorial import manuscript, services as editorial
from travelbook.jobs.interface import Job
from travelbook.trips import services as trips
from travelbook.publishing import matcher, planner
from travelbook.publishing.models import BookPlan

OPERATION = "prepare_layout"

# The priority of a request, as the matcher sorts it (higher first).
_PRIORITY = {"high": 2, "normal": 1, "low": 0}

# A unit's L5-authorized form (``NarrativeUnit.representation_preference``,
# ``editorial.models.Representation``) and the templates that realize it:
# the golden pages of spec/04 name each form (S02 the documentary, S03 the
# scene, S04 the literary page, S05 the comic, M01 the map, the collection
# pages and the artifact page of the library), and the matcher's
# ``Unit.preference`` tries them first, in order. ``auto`` names none: the
# ranking is free.
_REPRESENTATION_TEMPLATES = {
    "documentary": ("S02",),
    "scene": ("S03",),
    "comic": ("S05",),
    "literary": ("S04",),
    "collection": ("C01", "C02"),
    "map": ("M01",),
    "artifact": ("D01P",),
}


def planned_units(plan, *, script: str = "latin") -> tuple[planner.PlannedUnit, ...]:
    """The planner's units of one editorial plan, in the plan's own order.

    The candidates of a unit are the visual requests its plan names (the
    catalog's rows of this revision; a request the catalog does not have is
    simply no candidate -- its absence is a fact of the records, and the
    unit plans from what exists) and the written texts of the manuscript
    (ready components). A candidate the plan protects is marked protected:
    tried first everywhere it fits, exact across the book. The plan's
    protected references name records (``asset:``, ``memory:``, ``claim:``,
    ``request:``, ``component:``), not candidate ids: a candidate carries a
    protected reference when the record it is about is the one the plan
    protects, or when its own reference is named. A protected reference no
    candidate carries is the caller's block (``_unmet_protection``).
    """
    ordered = editorial.ordered_units(plan)
    # Only the requests in force are pooled: a request the person excluded
    # is no candidate of any unit (the catalog's own answer, ``catalog.refs``).
    requests = {}
    for row in catalog.requests_of_revision(plan.trip_id, plan.revision_id):
        target = catalog_refs.request(plan.trip_id, str(row.pk))
        if target is not None and target.active:
            requests[str(row.id)] = row
    written = editorial.written_blocks(plan)
    planned: list[planner.PlannedUnit] = []
    for unit in ordered:
        story = unit.scope_ref if unit.scope_ref.startswith("memory:") else None
        candidates = []
        for ref_text in unit.visual_request_refs:
            row = requests.get(_ident_of(ref_text))
            if row is None:
                continue
            # A candidate is ready only when a component in force stands
            # behind its request: not switched off, not refused by the
            # review, its request not excluded (``catalog.lifecycle``).
            ready = lifecycle.component_in_force(row)
            width = height = None
            if ready and _is_raster(row.type):
                width, height = _pixel_size(row)
                if width is None or height is None:
                    # A raster whose source size nothing can say is planned
                    # as producible, never as ready with a guessed size.
                    ready = False
            candidates.append(
                matcher.Candidate(
                    id=ref_text,
                    type=row.type,
                    role=row.role,
                    subject=row.subject_ref,
                    scope=row.scope_ref,
                    story=story,
                    ready=ready,
                    priority=_PRIORITY.get(row.priority, 1),
                    protected=_carries_protection(unit, ref_text, row.subject_ref),
                    width_px=width,
                    height_px=height,
                )
            )
        for component, request in written.get(str(unit.id), ()):
            candidates.append(
                matcher.Candidate(
                    id=f"component:{component.id}",
                    type=component.type,
                    role=component.role,
                    subject=request.subject_ref,
                    scope=request.scope_ref,
                    story=story,
                    ready=True,
                    text=component.text,
                    protected=_carries_protection(
                        unit, f"component:{component.id}", request.subject_ref
                    ),
                )
            )
        must_use = tuple(candidate.id for candidate in candidates if candidate.protected)
        planned.append(
            planner.PlannedUnit(
                unit=matcher.Unit(
                    id=f"unit:{unit.id}",
                    kind=unit.kind,
                    script=script,
                    must_use=must_use,
                    preference=_REPRESENTATION_TEMPLATES.get(
                        unit.representation_preference, ()
                    ),
                ),
                candidates=tuple(candidates),
                exact=frozenset(must_use),
            )
        )
    return tuple(planned)


def _carries_protection(unit, *refs: str | None) -> bool:
    """Whether the plan protects what this candidate is: its own reference
    (a protected request or component), or the record it is about -- the
    subject the plan's protected references name."""
    return any(ref is not None and ref in unit.protected_refs for ref in refs)


def _unmet_protection(plan, units: tuple[planner.PlannedUnit, ...]) -> tuple[planner.Block, ...]:
    """The plan's protected references that no candidate of their unit
    carries: the plan protects a record the layout has no candidate for --
    a request the catalog does not hold, a record nothing written or asked
    for is about. The book cannot be built past a protection unmet, and the
    block names the reference the replan has to answer for."""
    blocks: list[planner.Block] = []
    for unit, planned in zip(editorial.ordered_units(plan), units, strict=False):
        carried = {candidate.id for candidate in planned.candidates} | {
            candidate.subject for candidate in planned.candidates if candidate.subject
        }
        for ref in unit.protected_refs:
            if ref not in carried:
                blocks.append(
                    planner.Block(
                        f"unit:{unit.id}",
                        "protected_missing",
                        f"{ref} is protected, and no candidate of the unit carries it",
                    )
                )
    return tuple(blocks)


def _ident_of(ref_text: str) -> str:
    try:
        return Ref.parse(ref_text).id
    except ValueError:
        return ref_text.partition(":")[2]


def _is_raster(component_type: str) -> bool:
    from travelbook.publishing import library

    return library.slot_kind(component_type) == "raster"


def _pixel_size(request) -> tuple[int | None, int | None]:
    """The pixels of a ready raster's component, as the catalog measured
    the produced file: its own geometry (``component.geometry`` carries the
    ``width`` and ``height`` of the file, a crop smaller than the source it
    was cut from), never the source photo's."""
    component = lifecycle.component_of(request)
    if component is None:
        return (None, None)
    geometry = component.geometry or {}
    width, height = geometry.get("width"), geometry.get("height")
    if type(width) is int and type(height) is int and min(width, height) >= 1:
        return width, height
    return (None, None)


def replan_budget_used(plan_number: int) -> bool:
    """Whether a plan numbered ``plan_number`` is past the revision's
    replan budget: the first plan plus ``settings.L5_MAX_REPLANS`` (spec/01,
    "Editorial and production": one global replan per revision)."""
    return plan_number > settings.L5_MAX_REPLANS + 1


@transaction.atomic
def prepare_layout(
    trip,
    *,
    script: str = "latin",
    cap: int | None = None,
    even_pages: bool = True,
    job_id=None,
    profile: capabilities.Profile | None = None,
) -> BookPlan:
    """The layout of the plan and the manuscript in force, stored once.
    The production of the not-ready placements is asked for in the same
    transaction, before the row is written: the manifest records what was
    chosen and what the door refused, and the jobs go out at the commit
    that made them.

    The revision is read from the database (never from a stale instance of
    the caller), and the layout is refused while the manuscript in force is
    not complete: nothing is laid out that does not show the whole book
    that was written. A layout is the fact of the manuscript it was built
    from -- ``manuscript_ids`` names the writes in force, in the order of
    the plan -- and the row answers exactly while the manuscript in force
    is the one it was built for: a repair of the manuscript plans again
    into a new row, the row that was in force so far superseded.

    The cap of the book is the revision's own limit -- the snapshot the
    revision was made under (``trips.limits_of``), never whatever the
    settings say by then -- and the availability profile is a determinant
    of the build (its own producers, ``capabilities.LOCAL``), never the
    machine's cache of the moment: the layout is a fact of the revision it
    is stored for, not of the host it was planned on."""
    plan = editorial.current_plan(trip)
    if plan is None:
        raise ApiError(
            "invalid_input",
            "The trip has no literary plan in force; the layout cannot be planned.",
            422,
            retryable=False,
        )
    trip.refresh_from_db()
    revision_number = trip.current_revision
    if plan.revision.number != revision_number:
        raise conflict(
            "The plan in force was made for another revision than the one in force.",
            {"revision": revision_number, "plan_revision": plan.revision.number},
        )
    if replan_budget_used(plan.number):
        # One global replan per revision (spec/01, "Editorial and
        # production"); the budget of the flow is enforced here, where a
        # replan would otherwise be silent.
        raise conflict(
            "The replan budget of the revision is used up; the layout is not planned again.",
            {"plan_number": plan.number, "max_replans": settings.L5_MAX_REPLANS},
        )
    manuscript_view = manuscript.manuscript_view_of(trip, plan)
    if not manuscript_view["complete"]:
        # Nothing is laid out that the manuscript in force does not stand
        # for: every unit with text specs has a write in force, or the
        # layout is refused with the conflict named (M5).
        raise conflict(
            "The manuscript in force is not complete; the layout cannot be planned.",
            {"revision": revision_number},
        )
    manuscript_ids = [
        entry["manuscript_id"]
        for entry in manuscript_view["units"]
        if entry["manuscript_id"] is not None
    ]
    in_force_row = BookPlan.objects.filter(plan=plan, superseded_by__isnull=True).first()
    if in_force_row is not None and in_force_row.manuscript_ids == manuscript_ids:
        return in_force_row
    units = planned_units(plan, script=script)
    book = planner.plan_book(
        units,
        cap=cap if cap is not None else trips.limits_of(trip).max_book_pages,
        profile=profile if profile is not None else capabilities.Profile(capabilities.LOCAL),
        even_pages=even_pages,
    )
    missing = _unmet_protection(plan, units)
    if missing:
        book = replace(book, blocks=(*book.blocks, *missing))
    if not book.blocked:
        refusals = _schedule_produce(trip, plan, book)
        if refusals:
            book = replace(book, blocks=(*book.blocks, *refusals))
    manifest = book.as_manifest()
    try:
        # The row is written in its own atomic block: when the insert
        # collides, the collision rolls back to this block's savepoint and
        # the transaction of the caller stays usable for the answer below.
        with transaction.atomic():
            row = BookPlan.objects.create(
                trip=trip,
                revision=plan.revision,
                plan=plan,
                job_id=job_id,
                page_count=book.page_count,
                blocked=book.blocked,
                input_hash=book.input_hash,
                manifest_hash=manifest["manifest_hash"],
                manifest=manifest,
                manuscript_ids=manuscript_ids,
                supersedes=in_force_row,
            )
        return row
    except IntegrityError:
        # Two deliveries of one prepare-layout job raced: one of them
        # stored the row, and the delivery that lost the race is answered
        # from the row in force, whatever its input says now -- the pattern
        # of ``editorial.services.apply_plan``. If no row answers, the
        # collision is something else, and it is raised.
        earlier = BookPlan.objects.filter(plan=plan, superseded_by__isnull=True).first()
        if earlier is not None:
            return earlier
        raise


def _schedule_produce(trip, plan, book: planner.BookPlan) -> tuple[planner.Block, ...]:
    """The production of every not-ready placement, through the artwork's
    own door. The requests are read again by id: the manifest names what
    was chosen, the catalog holds the rows. Every order is approved first
    (the plan in force is the authority the lifecycle gives L5) and enqueued
    then; while one order is refused, nothing is scheduled -- a blocked plan
    schedules nothing, and the refusal is the block the replan repairs."""
    from travelbook.artwork import production
    from travelbook.catalog import lifecycle

    rows = {str(row.id): row for row in catalog.requests_of_revision(trip.pk, plan.revision_id)}
    blocks: list[planner.Block] = []
    for order in book.produce:
        row = rows.get(_ident_of(order.candidate_id))
        if row is None:
            blocks.append(
                planner.Block(
                    order.unit_id,
                    "produce_refused",
                    f"{order.candidate_id} is no request of this revision",
                )
            )
            continue
        try:
            lifecycle.approve(trip, row)
        except ApiError as refused:
            blocks.append(
                planner.Block(order.unit_id, "produce_refused", f"request {row.id}: {refused.code}")
            )
    if blocks:
        return tuple(blocks)
    for order in book.produce:
        row = rows[_ident_of(order.candidate_id)]
        try:
            production.enqueue(trip, row, (order.width_px, order.height_px))
        except ApiError as refused:
            # The request is approved and stays approved: a later layout asks
            # again. The plan carries the refusal as its block.
            blocks.append(
                planner.Block(order.unit_id, "produce_refused", f"request {row.id}: {refused.code}")
            )
    return tuple(blocks)


def handle(job: Job) -> dict[str, Any]:
    """The handler of the ``prepare_layout`` operation: one job lays out one
    plan for the revision the job was made in. The revision of the job is
    checked FIRST against the revision in force -- the trip is locked and
    refreshed, and a late delivery of a job of an older revision is refused
    with the conflict, whether or not a row of that revision is stored --
    and a job delivered twice is answered from the stored row (its
    manifest), without planning again."""
    trips.revision_in_force(job.trip, expected_revision=job.revision)
    payload = job.payload if isinstance(job.payload, Mapping) else {}
    script = payload.get("script") or "latin"
    row = prepare_layout(job.trip, script=script, job_id=job.id)
    return row.manifest


__all__ = ["OPERATION", "handle", "planned_units", "prepare_layout", "replan_budget_used"]
