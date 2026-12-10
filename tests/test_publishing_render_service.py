"""The finalize and render services of PR-28: the gate between the
production and the render, and the book that comes through it.

The scenes are real rows over the lane database: a trip, its revision, an
editorial plan, the layout row the planner's manifest made, and the text
components of the placed candidates -- so the services read the same
records production reads. What is pinned here:

* ``finalize_plan`` is the gate: a plan with no layout row, a blocked
  plan, a plan with a component missing, a plan whose production is still
  owed -- all are named conflicts; a whole plan is finalized ONCE, and a
  second ask (or a job delivered twice) is answered from the row;
* ``render`` needs the finalized row: an unfinalized plan is a conflict;
  the book it makes is stored -- the PDF in the private storage under its
  hash, the thumbnail of EVERY page, and the render's manifest, which is
  the plan manifest EXTENDED (never duplicated) with the pages, their
  sizes, the files and the hashes;
* the render is of the current revision only: a plan of another revision
  is a conflict, and a render before ``finalize_plan`` is a conflict;
* the determinism of the flow: two renders of one finalized plan make two
  draft rows whose PDF bytes are the same (the renderer's own
  determinism), and a job delivered twice is answered from its row;
* the registry knows the two operations (``finalize_plan``, ``render``),
  and their handlers run the services.
"""

import hashlib
import io
import re
import uuid

import pytest

from tests import jobs_standin
from tests.test_templates_matcher import SAMPLE_TEXTS, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.catalog.models import Component, ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.editorial.models import EditorialPlan
from travelbook.jobs import registry as job_registry
from travelbook.publishing import library, matcher, planner, service
from travelbook.publishing.models import BookPlan, BookRender
from travelbook.trips.models import Revision

pytestmark = pytest.mark.django_db

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))


def _pool(unit_id: str, template_ids) -> tuple:
    """Ready candidates with request-shaped ids (``request:<uuid>``), one
    pool per template, deduplicated -- what a caller of ``planned_units``
    would hold for a written book."""
    seen: set[str] = set()
    pool = []
    for template_id in template_ids:
        for candidate in pool_for(library.template(template_id)):
            if candidate.id in seen:
                continue
            seen.add(candidate.id)
            pool.append(
                matcher.Candidate(
                    id=f"request:{uuid.uuid4()}",
                    type=candidate.type,
                    role=candidate.role,
                    ready=True,
                    text=candidate.text,
                    width_px=candidate.width_px,
                    height_px=candidate.height_px,
                )
            )
    return tuple(pool)


def _png_bytes(width: int = 2000, height: int = 1400) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (120, 140, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


def _units() -> tuple[planner.PlannedUnit, ...]:
    return (
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=_pool("unit:opening", ("P01",)),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=_pool("unit:story", ("S04",)),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:topic", kind="topic"),
            candidates=_pool("unit:topic", ("A01",)),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=_pool("unit:closing", ("P02",)),
        ),
    )


def _components_for(trip, revision, placed: set[str], facts: dict):
    """A component behind every placed candidate: a text component for a
    text type, a real PNG in the private storage for a raster -- the
    records the services read."""
    storage = LocalStorage(settings_private())
    for candidate_id in sorted(placed):
        component_type, role = facts[candidate_id]
        request = ComponentRequest.objects.create(
            id=uuid.UUID(candidate_id.split(":", 1)[1]),
            trip=trip,
            revision=revision,
            producer="L5",
            type=component_type,
            role=role,
            subject_ref=f"memory:{uuid.uuid4()}",
            scope_ref=f"topic:{uuid.uuid4()}",
            source_refs=[],
            payload={},
            description="the component the layout placed",
            visual_constraints=[],
            priority="normal",
            dependencies=[],
            allowed_representation="",
            status="candidate",  # a request is born a candidate (the trigger)
            spec_version="1",
        )
        if library.slot_kind(component_type) == "raster":
            payload = _png_bytes()
            Component.objects.create(
                request=request,
                type=component_type,
                role=role,
                subject_ref=request.subject_ref,
                origin="photo_crop",
                file_key=storage.save(trip.pk, "art", payload, "png"),
                geometry={"target": [2000, 1400]},
                content_hash=hashlib.sha256(payload).hexdigest(),
                provenance={},
                source_refs=[],
                review_status="accepted",
            )
        else:
            text = SAMPLE_TEXTS[component_type]
            Component.objects.create(
                request=request,
                type=component_type,
                role=role,
                subject_ref=request.subject_ref,
                origin="text",
                text=text,
                content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                provenance={},
                source_refs=[],
                review_status="accepted",
            )


@pytest.fixture
def finished_book(trip):
    """A trip whose revision holds: the editorial plan, the layout row of a
    whole planned book, and a component behind every placed candidate."""
    return finished_world(trip, complete=True)


def finished_world(trip, *, complete: bool):
    """The rows of a finished book: the plan, the layout row, the
    components. With ``complete`` False, one placed candidate keeps no
    component -- the shape a production that never finished takes."""
    revision = Revision.objects.get(trip=trip, number=trip.current_revision)
    digest = hashlib.sha256(b"the snapshot the plan was made from").hexdigest()
    plan = EditorialPlan.objects.create(
        trip=trip,
        revision=revision,
        number=1,
        model_call_id=uuid.uuid4(),
        title="The render service's book",
        voice="first_person",
        concept="A book whose every placed candidate has its component.",
        exclusions=[],
        input_mode="complete",
        input_hash=digest,
        prompt_version=f"{digest}+{digest}",
        schema_digest=digest,
    )
    units = _units()
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    manifest = book.as_manifest()
    placed = {
        placement["candidate"]
        for layout in manifest["layouts"]
        for placement in layout["placements"]
    }
    facts = {
        candidate.id: (candidate.type, candidate.role)
        for unit in units
        for candidate in unit.candidates
    }
    wanted = placed if complete else placed - {max(placed)}
    _components_for(trip, revision, wanted, facts)
    row = BookPlan.objects.create(
        trip=trip,
        revision=revision,
        plan=plan,
        page_count=book.page_count,
        blocked=False,
        input_hash=book.input_hash,
        manifest_hash=manifest["manifest_hash"],
        manifest=manifest,
    )
    return trip, row


# -- the gate ----------------------------------------------------------------


def test_the_gate_finalizes_a_whole_plan_once(finished_book):
    trip, row = finished_book
    finalized = service.finalize_plan(trip)
    assert finalized.pk == row.pk
    assert finalized.finalized_at is not None
    again = service.finalize_plan(trip)
    assert again.pk == row.pk
    assert BookPlan.objects.count() == 1


def test_the_gate_refuses_a_plan_without_a_layout(trip):
    revision = Revision.objects.get(trip=trip, number=trip.current_revision)
    digest = hashlib.sha256(b"a plan with no layout").hexdigest()
    EditorialPlan.objects.create(
        trip=trip,
        revision=revision,
        number=1,
        model_call_id=uuid.uuid4(),
        title="No layout",
        voice="first_person",
        concept="A plan prepare_layout never ran for.",
        exclusions=[],
        input_mode="complete",
        input_hash=digest,
        prompt_version=f"{digest}+{digest}",
        schema_digest=digest,
    )
    with pytest.raises(ApiError) as caught:
        service.finalize_plan(trip)
    assert caught.value.status == 409
    assert "prepare_layout" in caught.value.message


def test_the_gate_refuses_a_missing_component(trip, db):
    _trip, _row = finished_world(trip, complete=False)
    with pytest.raises(ApiError) as caught:
        service.finalize_plan(trip)
    assert caught.value.status == 409
    assert "component" in caught.value.message


def test_the_gate_refuses_a_production_still_owed(finished_book):
    from travelbook.jobs.models import Job

    trip, _row = finished_book
    Job.objects.create(
        trip=trip,
        operation="produce_component",
        payload={"request": "one"},
        input_hash=hashlib.sha256(b"one").hexdigest(),
        revision=trip.current_revision,
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        service.finalize_plan(trip)
    assert caught.value.status == 409
    assert "production" in caught.value.message


def test_the_gate_runs_for_the_current_revision_only(finished_book):
    """A new revision leaves the old plan behind: the plan in force is read
    of the revision in force, so a revision that moved refuses the gate --
    there is no plan of the new revision to finish (and the service's own
    revision comparison stands behind the race, named apart)."""
    from travelbook.trips.models import Revision

    trip, _row = finished_book
    Revision.objects.create(
        trip=trip,
        number=trip.current_revision + 1,
        reason=Revision.Reason.ASSETS_ADDED,
        limits={"photos": 200},
    )
    trip.current_revision += 1
    trip.save(update_fields=["current_revision"])
    with pytest.raises(ApiError) as caught:
        service.finalize_plan(trip)
    assert caught.value.status == 422
    assert "plan in force" in caught.value.message


def test_the_job_delivered_twice_is_answered_from_the_row(finished_book):
    trip, row = finished_book
    job = jobs_standin.Job(trip, "finalize_plan", {}, trip.current_revision, key={})
    first = service.finalize_handle(job)
    second = service.finalize_handle(job)
    assert first == second
    row.refresh_from_db()
    assert row.finalized_at is not None


# -- the render --------------------------------------------------------------


def test_the_render_needs_the_finalized_row(finished_book):
    trip, _row = finished_book
    with pytest.raises(ApiError) as caught:
        service.render_trip(trip)
    assert caught.value.status == 409
    assert "finalize" in caught.value.message


def test_the_render_stores_the_book_with_thumbnails_and_manifest(finished_book):
    trip, row = finished_book
    service.finalize_plan(trip)
    rendered = service.render_trip(trip)
    assert rendered.page_count == row.page_count
    assert rendered.language == trip.language
    assert len(rendered.thumbnails) == rendered.page_count
    storage = LocalStorage(settings_private())
    with storage.open(rendered.pdf_key) as handle:
        stored = handle.read()
    assert hashlib.sha256(stored).hexdigest() == rendered.pdf_sha256
    for key in rendered.thumbnails:
        with storage.open(key) as handle:
            assert handle.read(8) == b"\x89PNG\r\n\x1a\n"  # every page has its PNG
    manifest = rendered.manifest
    assert manifest["plan"]["manifest_hash"] == row.manifest_hash  # extended, never duplicated
    assert manifest["render"]["version"] == "1"
    assert manifest["render"]["input_hash"] == row.input_hash
    assert len(manifest["render"]["pages"]) == rendered.page_count
    assert manifest["render"]["files"]["pdf"] == rendered.pdf_key
    assert manifest["render"]["files"]["thumbnails"] == rendered.thumbnails
    assert manifest["render"]["hashes"]["pdf"] == rendered.pdf_sha256
    assert manifest["manifest_hash"] == rendered.manifest_hash


def settings_private():
    from django.conf import settings

    return settings.MEDIA_ROOT_PRIVATE


def test_two_renders_of_one_plan_make_two_drafts_of_the_same_bytes(finished_book):
    trip, _row = finished_book
    service.finalize_plan(trip)
    first = service.render_trip(trip)
    second = service.render_trip(trip)
    assert first.pk != second.pk  # a past draft stays what it was
    storage = LocalStorage(settings_private())
    with storage.open(first.pdf_key) as a, storage.open(second.pdf_key) as b:
        assert a.read() == b.read()  # the renderer's determinism, through storage


def test_the_render_job_delivered_twice_is_answered_from_its_row(finished_book):
    trip, _row = finished_book
    service.finalize_plan(trip)
    job = jobs_standin.Job(trip, "render", {}, trip.current_revision, key={})
    first = service.render_handle(job)
    second = service.render_handle(job)
    assert first == second
    assert BookRender.objects.count() == 1


def test_the_registry_knows_the_two_operations():
    assert "finalize_plan" in job_registry.registered()
    assert "render" in job_registry.registered()
    assert job_registry.handler_for(service.FINALIZE_OPERATION) is service.finalize_handle
    assert job_registry.handler_for(service.RENDER_OPERATION) is service.render_handle


# -- the stored vectors reach the interpreter (F1) ----------------------------


def _map_document(width_mm: float, height_mm: float) -> bytes:
    """A project drawing of the given geometry, one labelled card."""
    document = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm:g}mm" '
        f'height="{height_mm:g}mm" viewBox="0 0 {width_mm:g} {height_mm:g}">'
        f'<rect x="1" y="1" width="{max(width_mm - 2, 1):g}" '
        f'height="{max(height_mm - 2, 1):g}" fill="#f7f4ee" '
        'stroke="#32302c" stroke-width="0.4"/>'
        f'<text x="{width_mm / 2:g}" y="{height_mm / 2:g}" '
        'font-family="Lato, Noto Serif, sans-serif" font-size="6" '
        'text-anchor="middle" fill="#32302c">proben</text></svg>'
    )
    return document.encode("utf-8")


def _stored_pdf(rendered) -> bytes:
    storage = LocalStorage(settings_private())
    with storage.open(rendered.pdf_key) as handle:
        return handle.read()


def map_world(trip, *, suffix: str):
    """A finalized world whose topic unit is the schematic map (M01): the
    placed V11 carries a stored file of ``suffix`` -- the svg the writer
    made, or the pdf the catalog allows a vector to arrive in."""
    from reportlab.pdfgen.canvas import Canvas

    revision = Revision.objects.get(trip=trip, number=trip.current_revision)
    digest = hashlib.sha256(b"the map book").hexdigest()
    plan = EditorialPlan.objects.create(
        trip=trip,
        revision=revision,
        number=1,
        model_call_id=uuid.uuid4(),
        title="The map book",
        voice="first_person",
        concept="A book whose map is a stored vector.",
        exclusions=[],
        input_mode="complete",
        input_hash=digest,
        prompt_version=f"{digest}+{digest}",
        schema_digest=digest,
    )
    units = (
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=_pool("unit:opening", ("P01",)),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:map", kind="topic", preference=("M01",)),
            candidates=_pool("unit:map", ("M01",)),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=_pool("unit:closing", ("P02",)),
        ),
    )
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    manifest = book.as_manifest()
    row = BookPlan.objects.create(
        trip=trip,
        revision=revision,
        plan=plan,
        page_count=book.page_count,
        blocked=False,
        input_hash=book.input_hash,
        manifest_hash=manifest["manifest_hash"],
        manifest=manifest,
    )
    facts = {
        candidate.id: (candidate.type, candidate.role)
        for unit in units
        for candidate in unit.candidates
    }
    placed = {
        placement["candidate"]
        for layout in manifest["layouts"]
        for placement in layout["placements"]
    }
    vector_id = next(
        placement["candidate"]
        for layout in manifest["layouts"]
        if layout["template"] == "M01"
        for placement in layout["placements"]
        if library.template(layout["template"]).find_slot(placement["slot"]).is_vector
    )
    storage = LocalStorage(settings_private())
    for candidate_id in sorted(placed):
        component_type, role = facts[candidate_id]
        request = ComponentRequest.objects.create(
            id=uuid.UUID(candidate_id.split(":", 1)[1]),
            trip=trip,
            revision=revision,
            producer="L5",
            type=component_type,
            role=role,
            subject_ref=f"memory:{uuid.uuid4()}",
            scope_ref=f"topic:{uuid.uuid4()}",
            source_refs=[],
            payload={},
            description="the component the layout placed",
            visual_constraints=[],
            priority="normal",
            dependencies=[],
            allowed_representation="",
            status="candidate",
            spec_version="1",
        )
        if candidate_id == vector_id:
            if suffix == "svg":
                slot = library.template("M01").find_slot("map")
                payload = _map_document(slot.rect.w, slot.rect.h)
            else:
                buffer = io.BytesIO()
                Canvas(buffer, pagesize=(120 * (72.0 / 25.4), 92 * (72.0 / 25.4))).save()
                payload = buffer.getvalue()  # a real pdf document
            origin = "diagram"
        elif library.slot_kind(component_type) == "raster":
            payload = _png_bytes()
            origin = "photo_crop"
        else:
            payload = None
            origin = "text"
        fields = {
            "request": request,
            "type": component_type,
            "role": role,
            "subject_ref": request.subject_ref,
            "origin": origin,
            "content_hash": hashlib.sha256(
                payload or SAMPLE_TEXTS[component_type].encode()
            ).hexdigest(),
            "provenance": {},
            "source_refs": [],
            "review_status": "accepted",
        }
        if payload is None:
            Component.objects.create(text=SAMPLE_TEXTS[component_type], **fields)
        else:
            Component.objects.create(
                file_key=storage.save(
                    trip.pk,
                    "art",
                    payload,
                    suffix if candidate_id == vector_id else "png",
                ),
                geometry={} if candidate_id == vector_id else {"target": [2000, 1400]},
                **fields,
            )
    return trip, row, vector_id


def test_the_stored_svg_of_a_map_draws_vector_operators(trip):
    """A V11 component stored as .svg through the service draws on its page
    as vectors -- the interpreter's drawing, no raster XObject standing for
    it (F1c, F1d)."""
    from pypdf import PdfReader

    trip, _row, _vector = map_world(trip, suffix="svg")
    service.finalize_plan(trip)
    rendered = service.render_trip(trip)
    map_index = next(
        page["index"] for page in rendered.manifest["render"]["pages"] if page["template"] == "M01"
    )
    reader = PdfReader(io.BytesIO(_stored_pdf(rendered)))
    page = reader.pages[map_index]
    xobjects = page.get("/Resources", {}).get("/XObject") or {}
    images = [
        name for name, ref in xobjects.items() if ref.get_object().get("/Subtype") == "/Image"
    ]
    assert images == [], images  # no raster stands for the map
    data = page.get_contents().get_data().decode("latin-1")
    assert re.search(r"(?m)^\S", data) and ("re" in data or "\nm\n" in data or " c\n" in data)
    assert "proben" in (page.extract_text() or "")  # the drawing's text, drawn as text


def test_a_vector_component_stored_as_pdf_is_refused_by_name(trip):
    """The pdf a vector may arrive in is refused by name at the service:
    no page draws one, and nothing partial is stored (F1c, F7 -- the
    refusal reaches the caller as the ApiError that carries its code)."""
    trip, _row, _vector = map_world(trip, suffix="pdf")
    service.finalize_plan(trip)
    with pytest.raises(ApiError) as caught:
        service.render_trip(trip)
    assert caught.value.status == 422
    assert caught.value.code == "component_format"
    assert caught.value.retryable is False
    assert BookRender.objects.count() == 0
