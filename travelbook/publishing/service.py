"""The layout service: the plan in force becomes the book's layout, once --
and, once it is whole and its components stand behind it, the book's PDF.

``prepare_layout`` reads the editorial plan in force, assembles the planner's
units from the records that exist -- the visual requests of the catalog
(``catalog.ComponentRequest`` rows of this revision), the written texts of
the manuscript (ready components), the protected references of the plan --
runs the pure planner (``travelbook.publishing.planner``) and stores the
manifest (``publishing.BookPlan``). One editorial plan is laid out once: a
redelivered job, or a second ask, is answered from the stored row without
planning again.

What is produced is decided here and only here: for every placement the
chosen layout asks for and no component fills, the production of the
component is scheduled through the artwork's own door
(``artwork.production.schedule``), at the target pixels the slot's rect and
its ``min_dpi`` give. A blocked plan schedules nothing: a layout no output
can satisfy is a fact before a paid call, not after (check first, pay
second). A blocked plan is what a bounded L5 replan repairs -- and the
budget of the replans is enforced here: the specification allows one global
replan per revision (``settings.L5_MAX_REPLANS``), so a plan numbered past
the first plus the replans is refused the layout, with the conflict named,
not silently replanned again.

``finalize_plan`` (PR-28) is the gate between the production and the
render: the plan in force must have its layout row, the row must not be
blocked, every placement's component must exist, and no production job may
still be queued or running -- then the row is finalized, once (a second
ask, or a job delivered twice, is answered from the row). ``render``
(PR-28) turns the finalized row into the book: it rebuilds the chosen
layout from the manifest (the manifest is what the layout decided, kept as
the renderer reads it -- never a re-plan), decodes the components, runs the
preflight (``travelbook.publishing.preflight``) whose named refusals stand
between the plan and the bytes, renders deterministically
(``travelbook.publishing.render``), writes the PDF and the thumbnail of
every page into the private storage, and stores the ``BookRender`` row with
the render's manifest -- the plan manifest it rendered from, extended, never
duplicated. A stale revision, an unfinalized plan: named conflicts. A
render-time refusal -- a preflight finding, the interpreter's, a stored file
that cannot be decoded -- reaches the caller and the runner as the ApiError
that carries its code (422, never retried; F7), and nothing partial is
stored.

The unit's candidates that the layout leaves out are recorded in the
manifest's omissions -- an omitted optional item is a recorded fact, never
a silent loss (spec/01: "record omissions + reasons").

The script of the book (``latin`` or ``cyrillic``, the calibration
``capacity`` measures with) travels in the job's payload: the caller that
knows the language of the trip names it; the default is ``latin``. The
language plumbing of the flow is the integration round's to wire.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from PIL import Image

from travelbook.artwork import capabilities
from travelbook.catalog import services as catalog
from travelbook.core import refs as core_refs
from travelbook.core.errors import UNPROCESSABLE, ApiError, conflict
from travelbook.core.refs import Ref
from travelbook.core.storage import LocalStorage, parse_key
from travelbook.editorial import services as editorial
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import Job
from travelbook.publishing import matcher, planner, preflight, svgdraw
from travelbook.publishing import render as renderer
from travelbook.publishing.models import BookPlan, BookRender

OPERATION = "prepare_layout"
FINALIZE_OPERATION = "finalize_plan"
RENDER_OPERATION = "render"

# The width of a page's thumbnail, in pixels (one thumbnail per page,
# AC21; small on purpose -- the sheet of them is the review's tool).
THUMBNAIL_WIDTH_PX = 180

# The priority of a request, as the matcher sorts it (higher first).
_PRIORITY = {"high": 2, "normal": 1, "low": 0}


def planned_units(plan, *, script: str = "latin") -> tuple[planner.PlannedUnit, ...]:
    """The planner's units of one editorial plan, in the plan's own order.

    The candidates of a unit are the visual requests its plan names (the
    catalog's rows of this revision; a request the catalog does not have is
    simply no candidate -- its absence is a fact of the records, and the
    unit plans from what exists) and the written texts of the manuscript
    (ready components). A candidate the plan protects is marked protected:
    tried first everywhere it fits, exact across the book.
    """
    ordered = editorial.ordered_units(plan)
    requests = {
        str(row.id): row for row in catalog.requests_of_revision(plan.trip_id, plan.revision_id)
    }
    components = {
        row.request_id: row
        for row in catalog.components_of_revision(plan.trip_id, plan.revision_id)
    }
    written = editorial.written_blocks(plan)
    planned: list[planner.PlannedUnit] = []
    for unit in ordered:
        story = unit.scope_ref if unit.scope_ref.startswith("memory:") else None
        candidates = []
        for ref_text in unit.visual_request_refs:
            row = requests.get(_ident_of(ref_text))
            if row is None:
                continue
            component = components.get(row.id)
            ready = component is not None
            width = height = None
            if ready and _is_raster(row.type):
                width, height = _pixel_size(row)
                if width is None or height is None:
                    # A raster whose source size nothing can say is planned
                    # as producible, never as ready with a guessed size.
                    ready = False
                    component = None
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
                    protected=ref_text in unit.protected_refs,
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
                    protected=f"component:{component.id}" in unit.protected_refs,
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
                ),
                candidates=tuple(candidates),
                exact=frozenset(must_use),
            )
        )
    return tuple(planned)


def _ident_of(ref_text: str) -> str:
    try:
        return Ref.parse(ref_text).id
    except ValueError:
        return ref_text.partition(":")[2]


def _is_raster(component_type: str) -> bool:
    from travelbook.publishing import library

    return library.slot_kind(component_type) == "raster"


def _pixel_size(request) -> tuple[int | None, int | None]:
    """The pixels a ready raster's source has: the oriented proxy of the
    photo the request names (``asset`` records carry width and height)."""
    for value in (request.subject_ref, *request.payload.get("asset_ids", ())):
        try:
            ref = Ref.parse(value)
        except ValueError:
            continue
        if ref.kind != "asset":
            continue
        outcome = core_refs.resolve(request.trip_id, ref)
        record = outcome.record if outcome.ok else None
        width, height = getattr(record, "width", None), getattr(record, "height", None)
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
) -> BookPlan:
    """The layout of the plan in force, stored once. The row is made before
    any production is scheduled: the manifest is the record of what was
    chosen, and the jobs go out at its commit."""
    plan = editorial.current_plan(trip)
    if plan is None:
        raise ApiError(
            "invalid_input",
            "The trip has no literary plan in force; the layout cannot be planned.",
            422,
            retryable=False,
        )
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
    earlier = BookPlan.objects.filter(plan=plan).first()
    if earlier is not None:
        return earlier
    units = planned_units(plan, script=script)
    book = planner.plan_book(
        units,
        cap=cap if cap is not None else settings.MAX_BOOK_PAGES,
        profile=capabilities.current(),
        even_pages=even_pages,
    )
    manifest = book.as_manifest()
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
    )
    if not book.blocked:
        _schedule_produce(trip, plan, book)
    return row


def _schedule_produce(trip, plan, book: planner.BookPlan) -> None:
    """The production of every not-ready placement, through the artwork's
    own door. The requests are read again by id: the manifest names what
    was chosen, the catalog holds the rows."""
    from travelbook.artwork import production

    rows = {str(row.id): row for row in catalog.requests_of_revision(trip.pk, plan.revision_id)}
    for order in book.produce:
        row = rows.get(_ident_of(order.candidate_id))
        if row is None:
            continue
        production.schedule(trip, row, (order.width_px, order.height_px))


def handle(job: Job) -> dict[str, Any]:
    """The handler of the ``prepare_layout`` operation: one job lays out one
    plan. A job delivered twice is answered from the stored row (its
    manifest), without planning again."""
    payload = job.payload if isinstance(job.payload, Mapping) else {}
    script = payload.get("script") or "latin"
    row = prepare_layout(job.trip, script=script, job_id=job.id)
    return row.manifest


# ---------------------------------------------------------------------------
# The plan in force, rebuilt from its record, and the book it becomes


@dataclasses.dataclass(frozen=True, slots=True)
class StoredPlacement:
    """One placement as the manifest recorded it: the slot, the template
    page it sits on, the candidate that fills it and the fill's own metrics
    (the window a spread shows, the ``cover`` cut the matcher proved)."""

    slot_id: str
    page: int
    candidate_id: str
    ready: bool
    window: tuple[float, float, float, float] | None
    cut: tuple[float, float] | None
    ppi: float | None


def _stored_placement(record: Mapping) -> StoredPlacement:
    window = record.get("window")
    cut = record.get("cut")
    return StoredPlacement(
        slot_id=record["slot"],
        page=int(record["page"]),
        candidate_id=record["candidate"],
        ready=bool(record.get("ready")),
        window=tuple(float(value) for value in window) if window else None,
        cut=tuple(float(value) for value in cut) if cut else None,
        ppi=float(record["ppi"]) if record.get("ppi") is not None else None,
    )


class StoredPlan:
    """The chosen layout, rebuilt from the row's manifest -- what the layout
    decided, kept as the renderer reads it. Not a re-plan: the manifest is
    the record, and the renderer reads the record."""

    def __init__(self, manifest: Mapping):
        self.input_hash = manifest["input_hash"]
        self.cap = int(manifest["cap"])
        self.blocked = bool(manifest["blocked"])
        self.page_count = int(manifest["page_count"])
        self.pages = [
            _StoredPage(
                index=int(page["index"]),
                template_id=page["template"],
                variant_id=page["variant"],
                unit_id=page["unit"],
                role=page["role"],
            )
            for page in manifest["pages"]
        ]
        self.layouts = [
            _StoredLayout(
                unit_id=layout["unit"],
                template_id=layout["template"],
                variant_id=layout["variant"],
                page_index=int(layout["page_index"]),
                placements=tuple(_stored_placement(record) for record in layout["placements"]),
            )
            for layout in manifest["layouts"]
        ]


class _StoredPage:
    """One physical page of the stored plan."""

    def __init__(self, *, index, template_id, variant_id, unit_id, role):
        self.index = index
        self.template_id = template_id
        self.variant_id = variant_id
        self.unit_id = unit_id
        self.role = role


class _StoredLayout:
    """One unit's layout of the stored plan."""

    def __init__(self, *, unit_id, template_id, variant_id, page_index, placements):
        self.unit_id = unit_id
        self.template_id = template_id
        self.variant_id = variant_id
        self.page_index = page_index
        self.page_count = 1 + max((placement.page for placement in placements), default=0)
        self.placements = placements


# ``StoredPlacement`` is a plain record of the manifest's own fields.


def plan_from_manifest(manifest: Mapping) -> StoredPlan:
    """The stored plan of one manifest; the render and the preflight walk
    it exactly as they would walk a fresh one."""
    return StoredPlan(manifest)


def _hash_of(payload) -> str:
    """The SHA-256 of the canonical JSON of a payload: keys sorted, UTF-8,
    no spaces (the planner's own discipline, on the render's manifest)."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


# -- finalize ----------------------------------------------------------------


def _row_for(trip, *, operation: str) -> tuple[object, BookPlan]:
    """The editorial plan in force and its layout row, or the named
    conflict: the plan must exist, be of the revision in force, and have
    its layout (the current revision only, the way ``prepare_layout``
    checks it)."""
    plan = editorial.current_plan(trip)
    if plan is None:
        raise ApiError(
            "invalid_input",
            "The trip has no literary plan in force; the book cannot be finished.",
            422,
            retryable=False,
        )
    revision_number = trip.current_revision
    if plan.revision.number != revision_number:
        raise conflict(
            "The plan in force was made for another revision than the one in force.",
            {"revision": revision_number, "plan_revision": plan.revision.number},
        )
    row = BookPlan.objects.filter(plan=plan).first()
    if row is None:
        raise conflict(
            f"The plan in force has no layout; prepare_layout runs before {operation}.",
            {"operation": operation},
        )
    return plan, row


@transaction.atomic
def finalize_plan(trip, *, job_id=None) -> BookPlan:
    """The gate between the production and the render: the layout row of the
    plan in force, whole, every placement's component standing behind it and
    no production still owed, is finalized -- once. A second ask, or a job
    delivered twice, is answered from the row."""
    _plan, row = _row_for(trip, operation=FINALIZE_OPERATION)
    if row.finalized_at is not None:
        return row  # one plan is finalized once
    if row.blocked:
        raise conflict(
            "The plan in force is blocked; the book cannot be finished until a replan repairs it.",
            {"blocks": row.manifest.get("blocks", [])},
        )
    stored = StoredPlan(row.manifest)
    missing = _components_missing(trip, stored, row.revision_id)
    if missing:
        raise conflict(
            "A placed component is not there; the production must finish before "
            "the book is finalized.",
            {"candidate": missing[0], "missing": len(missing)},
        )
    pending = _production_pending(trip)
    if pending:
        raise conflict(
            "A production job of this revision is still owed; the book is finalized when none is.",
            {"pending": pending},
        )
    updated = BookPlan.objects.filter(pk=row.pk, finalized_at__isnull=True).update(
        finalized_at=timezone.now()
    )
    if not updated:  # pragma: no cover - a concurrent finalize won the row
        row.refresh_from_db(fields=["finalized_at"])
    row.refresh_from_db(fields=["finalized_at"])
    return row


def _components_missing(trip, stored: StoredPlan, revision_id) -> list[str]:
    """The placed candidates no component stands behind, in walk order."""
    rows = catalog.components_of_revision(trip.pk, revision_id)
    by_request = {str(row.request_id): row for row in rows}
    by_id = {str(row.pk): row for row in rows}
    missing: list[str] = []
    for layout in stored.layouts:
        for placement in layout.placements:
            candidate = placement.candidate_id
            ident = _ident_of(candidate)
            if candidate.startswith("component:"):
                found = by_id.get(ident)
            else:
                found = by_request.get(ident)
            if found is None and candidate not in missing:
                missing.append(candidate)
    return missing


def _production_pending(trip) -> int:
    """How many production jobs of the revision in force still stand
    (queued or running): the book is finalized when none is. The jobs are
    read through the jobs' own door (``jobs.services.jobs_of``), never
    through their models."""
    return sum(
        1
        for row in jobs.jobs_of(trip)
        if row["operation"] == "produce_component" and row["status"] in ("queued", "running")
    )


def finalize_handle(job: Job) -> dict[str, Any]:
    """The handler of the ``finalize_plan`` operation: one job finalizes one
    plan. A job delivered twice is answered from the row."""
    row = finalize_plan(job.trip, job_id=job.id)
    return {
        "finalized_at": row.finalized_at.isoformat() if row.finalized_at else None,
        "manifest_hash": row.manifest_hash,
        "page_count": row.page_count,
    }


# -- render ------------------------------------------------------------------


def _fills_for(trip, stored: StoredPlan, revision_id) -> dict[str, renderer.Fill]:
    """Every placed candidate's content, decoded: a text component's text,
    a raster's picture opened from the private storage (a produced
    component's own ``geometry.fit`` honoured over the slot's, ADR-0049), a
    vector's SVG document. A candidate nothing stands behind is no fill:
    the preflight names it."""
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    rows = catalog.components_of_revision(trip.pk, revision_id)
    by_request = {str(row.request_id): row for row in rows}
    by_id = {str(row.pk): row for row in rows}
    fills: dict[str, renderer.Fill] = {}
    for layout in stored.layouts:
        for placement in layout.placements:
            candidate = placement.candidate_id
            if candidate in fills:
                continue
            ident = _ident_of(candidate)
            component = (
                by_id.get(ident) if candidate.startswith("component:") else by_request.get(ident)
            )
            if component is None:
                continue
            fills[candidate] = _decode(component, storage)
    return fills


def _decode(component, storage: LocalStorage) -> renderer.Fill:
    """One component as the renderer's fill, by what the file is. A ``pdf``
    is a form the catalog allows a vector type to be registered in, but no
    page draws one: the interpreter takes the writer's own svg, and a
    component that arrived as a document is refused by name here (F1c),
    with the component's id in the sentence. A stored file that cannot be
    decoded is refused under its own code, ``component_decode``, with the
    component's id (F7)."""
    if component.file_key:
        _trip, _category, _stem, suffix = parse_key(component.file_key)
        if suffix == "svg":
            with storage.open(component.file_key) as handle:
                return renderer.Fill(kind="vector", svg=handle.read().decode("utf-8"))
        if suffix == "pdf":
            raise renderer.RenderRefusal(
                "component_format",
                0,
                None,
                f"the component {component.pk!s} is stored as a pdf document; "
                "the renderer draws a vector component from its svg",
            )
        try:
            with storage.open(component.file_key) as handle:
                image = Image.open(handle)
                image.load()
        except OSError as error:
            raise renderer.RenderRefusal(
                "component_decode",
                0,
                None,
                f"the stored file of the component {component.pk!s} cannot be "
                f"decoded as an image ({type(error).__name__})",
            ) from error
        geometry = component.geometry if isinstance(component.geometry, dict) else {}
        fit = geometry.get("fit")
        return renderer.Fill(
            kind="raster", image=image, fit=fit if fit in ("contain", "cover") else None
        )
    return renderer.Fill(kind="text", text=component.text)


def _thumbnails(storage: LocalStorage, trip_id, pdf: bytes) -> list[str]:
    """One PNG per page, page index first (AC21: the thumbnail count is the
    page count; the sheet of them is the review's tool)."""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    keys: list[str] = []
    try:
        for page in document:
            width_pt, _height_pt = page.get_size()
            scale = THUMBNAIL_WIDTH_PX / width_pt
            picture = page.render(scale=scale).to_pil()
            buffer = io.BytesIO()
            picture.save(buffer, format="PNG", optimize=True)
            keys.append(storage.save(trip_id, "thumbnail", buffer.getvalue(), "png"))
    finally:
        document.close()
    return keys


def render_trip(trip, *, language: str | None = None, job_id=None) -> BookRender:
    """The book of the finalized plan: preflight, render, storage, and the
    row with the render's manifest. Nothing partial is stored: a refusal
    (a stale revision, an unfinalized plan, a named preflight finding)
    leaves no row and no file of this render behind -- files of a failed
    attempt are swept by the cleanup, as ADR-0049 records for a produced
    file of an unknown outcome."""
    _plan, row = _row_for(trip, operation=RENDER_OPERATION)
    if job_id is not None:
        earlier = BookRender.objects.filter(job_id=job_id).first()
        if earlier is not None:
            return earlier  # one job renders once
    if row.finalized_at is None:
        raise conflict(
            "The plan in force is not finalized; finalize_plan runs before the render.",
            {"operation": RENDER_OPERATION},
        )
    book_language = language or getattr(trip, "language", None) or "en"
    stored = StoredPlan(row.manifest)
    try:
        fills = _fills_for(trip, stored, row.revision_id)
        findings = preflight.check(stored, fills=fills, language=book_language)
        preflight.refuse(findings)
        result = renderer.render_book(stored, fills=fills, language=book_language)
        preflight.refuse(preflight.check_result(result, stored))
    except (renderer.RenderRefusal, svgdraw.SvgRefused) as refused:
        # F7: every render-time refusal -- a preflight finding, the
        # interpreter's, a stored file that cannot be decoded -- reaches the
        # runner as the ApiError that carries its code; a job ends with the
        # code in its failure, and is never retried (the runner maps 422
        # exactly so).
        raise ApiError(refused.code, str(refused), UNPROCESSABLE, retryable=False) from refused
    manifest = result.as_manifest(plan_manifest=row.manifest)
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    pdf_key = storage.save(trip.pk, "pdf", result.pdf, "pdf")
    thumbnails = _thumbnails(storage, trip.pk, result.pdf)
    manifest["render"]["warnings"] = [
        finding.as_json() for finding in findings if finding.severity == preflight.WARNING
    ]
    manifest["render"]["files"] = {"pdf": pdf_key, "thumbnails": thumbnails}
    manifest["render"]["hashes"] = {"pdf": _hash_of_bytes(result.pdf)}
    manifest["manifest_hash"] = _hash_of(manifest)
    return BookRender.objects.create(
        trip=trip,
        revision=row.revision,
        book_plan=row,
        job_id=job_id,
        language=book_language,
        page_count=len(result.pages),
        pdf_key=pdf_key,
        pdf_sha256=manifest["render"]["hashes"]["pdf"],
        thumbnails=thumbnails,
        manifest=manifest,
        manifest_hash=manifest["manifest_hash"],
    )


def _hash_of_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def render_handle(job: Job) -> dict[str, Any]:
    """The handler of the ``render`` operation: one job renders one
    finalized plan. A job delivered twice is answered from the row."""
    payload = job.payload if isinstance(job.payload, Mapping) else {}
    row = render_trip(job.trip, language=payload.get("language"), job_id=job.id)
    return row.manifest


__all__ = [
    "FINALIZE_OPERATION",
    "OPERATION",
    "RENDER_OPERATION",
    "finalize_handle",
    "finalize_plan",
    "handle",
    "plan_from_manifest",
    "planned_units",
    "prepare_layout",
    "render_handle",
    "render_trip",
    "replan_budget_used",
]
