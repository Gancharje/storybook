"""The layout service of PR-27: the plan in force becomes the book's
layout, once, stored, and nothing is produced for a blocked plan.

The scenes are the written sparse book of the editorial battery: a real
trip, a real plan stored over a real snapshot, both units written through
the writer's road -- so the service reads the same records production
reads. What is pinned here:

* the layout is stored once: a second ask is answered from the row, with
  the manifest and its two hashes intact (one job makes one planning);
* the manifest is the planner's own: the pages, the layouts, the
  omissions, the blocks and the hashes -- and the row's facts are the
  manifest's (page_count, blocked);
* a blocked plan schedules no production: the book of the sparse fixtures
  cannot place the pages its kinds ask for, and no ``produce_component``
  job exists for it (check first, pay second);
* the replan budget is enforced here: a plan numbered past the first plus
  ``settings.L5_MAX_REPLANS`` is refused the layout, and a trip without a
  plan in force is refused before anything is read;
* the operation of the job registry is this service's, and a job delivered
  twice is answered from the row.
"""

import copy
import threading
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction

from tests import handoff, jobs_standin
from tests import test_editorial_written as written
from tests.test_editorial_review import write_the
from travelbook.core.errors import ApiError
from travelbook.editorial import services as editorial
from travelbook.jobs import registry as job_registry
from travelbook.publishing import service
from travelbook.publishing.models import BookPlan

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def written_book(world, trip):
    """The sparse book with both units written through the writer's road."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    return book


def the_opening() -> dict:
    """The book's opening unit as the rich plan of the handoff shapes it: a
    title of the book, cited from the answers the snapshot holds."""
    return {
        "local_id": "opening",
        "kind": "opening",
        "scope_ref": "funnel:trip_context",
        "source_refs": ["answer:a01"],
        "visual_request_refs": [],
        "protected_refs": [],
        "representation_preference": "literary",
        "intent": "Короткое начало без дат, только заданная поездкой рамка",
        "texts": [
            {
                "local_id": "book_title",
                "type": "T10",
                "role": "title",
                "subject_ref": "funnel:trip_context",
                "scope_ref": "funnel:trip_context",
                "source_refs": ["answer:a01"],
                "word_band": "micro",
                "purpose": "Название книги",
            }
        ],
    }


def the_closing() -> dict:
    """The book's closing unit: one quiet line, no output of its own."""
    return {
        "local_id": "closing",
        "kind": "closing",
        "scope_ref": "funnel:trip_context",
        "source_refs": ["answer:a05"],
        "visual_request_refs": [],
        "protected_refs": [],
        "representation_preference": "literary",
        "intent": "Тихое завершение без итогового вывода",
        "texts": [
            {
                "local_id": "closing_line",
                "type": "T10",
                "role": "pull",
                "subject_ref": "funnel:trip_context",
                "scope_ref": "funnel:trip_context",
                "source_refs": ["answer:a05"],
                "word_band": "micro",
                "purpose": "Завершающая фраза",
            }
        ],
    }


def a_layout_plan(hero_id: str, header_id: str) -> dict:
    """The sparse plan with the book's own two units added, first and last,
    and the topic's visual requests named as the catalog rows this fixture
    made: the units the layout needs to place the opening and the closing."""
    plan = copy.deepcopy(written.sparse_plan())
    plan["units"][0]["visual_request_refs"] = [f"request:{hero_id}", f"request:{header_id}"]
    plan["units"] = [the_opening(), *plan["units"], the_closing()]
    return plan


def the_opening_writing() -> dict:
    return {
        "unit_ref": "unit:opening",
        "blocks": [
            {
                "spec_local_id": "book_title",
                "text": "Две недели в городе",
                "source_refs": ["answer:a01"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }


def the_closing_writing() -> dict:
    return {
        "unit_ref": "unit:closing",
        "blocks": [
            {
                "spec_local_id": "closing_line",
                "text": "Блинчик остался в памяти",
                "source_refs": ["answer:a05"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }


def a_hero_request() -> dict:
    """The topic's hero, as the snapshot's own request names it: the photo
    the plan protects, cited from the answer that shows it."""
    return {
        "local_id": "hero",
        "type": "V01",
        "role": "hero",
        "subject_ref": "asset:p01",
        "scope_ref": "topic:food",
        "source_refs": ["answer:a03"],
        "description": "Чашка кофе: фото, выбранное пользователем",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": "asset:p01"},
    }


def a_header_request() -> dict:
    """The topic's header art: a montage of the two photos of the example."""
    return {
        "local_id": "header",
        "type": "V06",
        "role": "header_art",
        "subject_ref": "topic:food",
        "scope_ref": "topic:food",
        "source_refs": ["asset:p01", "asset:p02"],
        "description": "Коллаж из двух исходных фото",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {
            "asset_ids": ["asset:p01", "asset:p02"],
            "topic_ref": "topic:food",
            "description": "Коллаж из двух исходных фото",
        },
    }


@pytest.fixture
def layout_book(world, trip):
    """A written book that can be built: the plan's own opening and closing
    are units of it, and every unit is written through the writer's road.
    The topic's visual requests are rows of the catalog, made as L3 makes
    them, and no components stand behind them: the hero is produced on
    schedule, the header no choice took."""
    from travelbook.catalog import services as catalog

    handoff.context(world, trip)
    hero = catalog.create_request(trip, a_hero_request(), producer="L3")
    header = catalog.create_request(trip, a_header_request(), producer="L3")
    snapshot = written.a_sparse_snapshot()
    for entry in snapshot["available_component_requests"]:
        if entry["request_ref"] == "request:hero":
            entry["request_ref"] = f"request:{hero.id}"
        elif entry["request_ref"] == "request:header":
            entry["request_ref"] = f"request:{header.id}"
    book = written.Book(world, trip, a_layout_plan(hero.id, header.id), snapshot)
    write_the(book, opening=the_opening_writing(), closing=the_closing_writing())
    return book


def test_the_layout_of_a_written_book_is_stored_once(written_book):
    trip = written_book.trip
    row = service.prepare_layout(trip)
    assert BookPlan.objects.count() == 1
    assert row.page_count == len(row.manifest["pages"])
    assert row.manifest["manifest_hash"] == row.manifest_hash
    assert row.input_hash == row.manifest["input_hash"]
    assert len(row.manifest_hash) == 64
    # one plan is laid out once: the second ask is the stored row
    again = service.prepare_layout(trip)
    assert again.pk == row.pk
    assert BookPlan.objects.count() == 1


def test_the_job_delivered_twice_is_answered_from_the_row(written_book):
    trip = written_book.trip
    job = jobs_standin.Job(
        trip, "prepare_layout", {"script": "latin"}, trip.current_revision, key={}
    )
    manifest = service.handle(job)
    assert manifest["input_hash"]
    other = service.handle(job)
    assert other == manifest
    row = BookPlan.objects.get()
    assert row.job_id == job.id


def test_a_blocked_plan_schedules_no_production(written_book):
    """The sparse book cannot place the pages its kinds ask for (its visual
    requests are not records this build can produce from): the plan is
    blocked, the block is recorded in the manifest, and no production is
    scheduled for it -- check first, pay second."""
    trip = written_book.trip
    row = service.prepare_layout(trip)
    assert row.blocked is True
    assert row.manifest["blocks"], "the blocks travel in the manifest"
    from travelbook.jobs.models import Job

    assert not Job.objects.filter(trip_id=trip.pk, operation="produce_component").exists()


def test_the_replan_budget_is_enforced_here(written_book):
    """One global replan per revision: a plan numbered past the first plus
    ``settings.L5_MAX_REPLANS`` gets the conflict, not a silent layout.
    The rows of a plan are written once at the database too (the trigger
    refuses the update a test would need), so the budget's own predicate is
    pinned here and the layout asks it of the plan in force."""
    trip = written_book.trip
    plan = editorial.current_plan(trip)
    assert service.replan_budget_used(plan.number) is False
    assert service.replan_budget_used(settings.L5_MAX_REPLANS + 1) is False
    assert service.replan_budget_used(settings.L5_MAX_REPLANS + 2) is True
    # the layout in force sits inside the budget: the row is made
    assert service.prepare_layout(trip).pk
    assert BookPlan.objects.count() == 1


def test_a_trip_without_a_plan_is_refused_before_anything_is_read(db):
    from travelbook.trips import services as trips_services

    trip = trips_services.create_trip(
        get_user_model().objects.create_user("layout-noplan", password=written.PHRASE),
        language="ru",
        consent=True,
    )
    with pytest.raises(Exception) as caught:
        service.prepare_layout(trip)
    assert "no literary plan in force" in str(caught.value)


def test_the_operation_is_registered_at_start_up():
    """The registry knows the layout: the worker asks for the handler of
    ``prepare_layout`` and gets this service's."""
    assert "prepare_layout" in job_registry.registered()
    assert job_registry.handler_for(service.OPERATION) is service.handle


def test_a_non_blocked_plan_reaches_the_production_door(layout_book):
    """The scheduling of a plan that can be built: every chosen not-ready
    request is approved and enqueued -- one ``produce_component`` job for it
    -- and a visual request no choice took is asked for nothing. The hero of
    the topic is the one not-ready request the layout chose; the header and
    the scene stay unchosen."""
    trip = layout_book.trip
    row = service.prepare_layout(trip)
    assert row.blocked is False, [block["reason"] for block in row.manifest["blocks"]]
    from travelbook.jobs.models import Job

    asked = {
        service._ident_of(order["candidate"]): order["candidate"]
        for order in row.manifest["produce"]
    }
    jobs = Job.objects.filter(trip_id=trip.pk, operation="produce_component")
    assert len(asked) == 1, "the layout chose the hero alone"
    assert {job.payload["request"] for job in jobs} == set(asked)
    assert jobs.count() == len(asked)
    # the requests of the plan no choice took are asked for nothing
    unchosen = {
        ref
        for unit in editorial.ordered_units(editorial.current_plan(trip))
        for ref in unit.visual_request_refs
    } - {f"request:{ident}" for ident in asked}
    assert unchosen, "the plan named visual requests the layout did not choose"
    for ref in unchosen:
        assert not jobs.filter(payload__contains={"request": ref.partition(":")[2]}).exists()
    # the chosen request was taken into the book and scheduled
    from travelbook.catalog.models import ComponentRequest

    hero = ComponentRequest.objects.get(pk=next(iter(asked)))
    assert hero.status == "queued"


def test_a_ready_raster_request_plans_with_the_pixels_of_its_asset(world, trip, layout_book):
    """A ready raster request plans with the component's own pixels: the
    produced file, as the catalog measured it -- here the component's
    geometry is the source's own size, so the candidate plans with it
    whole."""
    import hashlib

    from travelbook.catalog import lifecycle
    from travelbook.catalog.models import Component, ComponentRequest, Origin

    world.add("asset", "p01", trip, width=3000, height=2000)
    hero = ComponentRequest.objects.get(trip=trip, type="V01")
    # The lifecycle takes the request into the book first (candidate ->
    # approved); the component made for it is what makes it ready.
    lifecycle.approve(trip, hero)
    Component.objects.create(
        request=hero,
        type="V01",
        role="hero",
        subject_ref=hero.subject_ref,
        origin=Origin.PHOTO_CROP,
        file_key=f"art/{hero.id}.png",
        content_hash=hashlib.sha256(b"the picture the request stands for").hexdigest(),
        geometry={"width": 3000, "height": 2000},
        provenance={},
        review_status="pending",
    )
    ComponentRequest.objects.filter(pk=hero.pk).update(status="ready")
    units = {u.unit.id: u for u in service.planned_units(editorial.current_plan(trip))}
    topic = next(unit for ident, unit in units.items() if unit.unit.kind == "topic")
    candidate = next(c for c in topic.candidates if c.id == f"request:{hero.id}")
    assert candidate.ready is True
    assert (candidate.width_px, candidate.height_px) == (3000, 2000)


def test_a_ready_raster_candidate_is_sized_by_the_components_own_geometry(world, trip, layout_book):
    """A ready candidate's pixels are its component's own geometry -- the
    produced file, as the catalog measured it, never the source photo's
    size: the crop of a 3000 × 2000 source is 1800 × 1200, and that is
    what the candidate plans with."""
    import hashlib

    from travelbook.catalog import lifecycle
    from travelbook.catalog.models import Component, ComponentRequest, Origin

    world.add("asset", "p01", trip, width=3000, height=2000)
    hero = ComponentRequest.objects.get(trip=trip, type="V01")
    lifecycle.approve(trip, hero)
    Component.objects.create(
        request=hero,
        type="V01",
        role="hero",
        subject_ref=hero.subject_ref,
        origin=Origin.PHOTO_CROP,
        file_key=f"art/{hero.id}.png",
        content_hash=hashlib.sha256(b"the crop the request stands for").hexdigest(),
        geometry={"width": 1800, "height": 1200},
        provenance={},
        review_status="pending",
    )
    ComponentRequest.objects.filter(pk=hero.pk).update(status="ready")
    units = {u.unit.id: u for u in service.planned_units(editorial.current_plan(trip))}
    topic = next(unit for ident, unit in units.items() if unit.unit.kind == "topic")
    candidate = next(c for c in topic.candidates if c.id == f"request:{hero.id}")
    assert candidate.ready is True
    assert (candidate.width_px, candidate.height_px) == (1800, 1200)


def test_the_plan_protects_the_subject_its_requests_are_about(layout_book):
    """The plan's protected references name records (``asset:``, ``memory:``),
    not candidate ids: the layout maps each protected ref onto the candidates
    that carry it -- the ones whose subject it is, or whose own reference is
    named. The topic protects the hero photo, and the hero request is of
    that subject: it is the unit's must-use, exact across the book."""
    from travelbook.catalog.models import ComponentRequest

    trip = layout_book.trip
    plan = editorial.current_plan(trip)
    units = {u.unit.id: u for u in service.planned_units(plan)}
    topic = next(unit for ident, unit in units.items() if unit.unit.kind == "topic")
    hero = ComponentRequest.objects.get(trip=trip, type="V01")
    candidate = next(c for c in topic.candidates if c.id == f"request:{hero.id}")
    assert candidate.protected is True
    assert topic.unit.must_use == (f"request:{hero.id}",)
    assert "asset:p01" in topic.exact_keys


def test_a_protected_ref_no_candidate_carries_blocks_the_plan(world, trip):
    """A plan that protects a record none of the unit's candidates carries
    cannot be built past it: the plan is blocked, the block names the
    reference, and nothing is scheduled for it. The topic protects its
    header request, and the catalog holds no row for it -- the request the
    plan names is dropped from the unit's pool, and the protection stands
    unmet."""
    from travelbook.catalog import services as catalog_services
    from travelbook.jobs.models import Job

    handoff.context(world, trip)
    hero = catalog_services.create_request(trip, a_hero_request(), producer="L3")
    plan = copy.deepcopy(written.sparse_plan())
    plan["units"][0]["visual_request_refs"] = [f"request:{hero.id}", "request:header"]
    plan["units"][0]["protected_refs"] = ["asset:p01", "request:header"]
    snapshot = written.a_sparse_snapshot()
    for entry in snapshot["available_component_requests"]:
        if entry["request_ref"] == "request:hero":
            entry["request_ref"] = f"request:{hero.id}"
    # The user protected the header request too: the plan may name it
    # must-use (the plan contract checks the protections of the snapshot).
    snapshot["protected_refs"] = [*snapshot["protected_refs"], "request:header"]
    book = written.Book(world, trip, plan, snapshot)
    write_the(book)
    row = service.prepare_layout(trip)
    assert row.blocked is True
    blocks = [block for block in row.manifest["blocks"] if block["reason"] == "protected_missing"]
    assert blocks and "request:header" in blocks[0]["detail"]
    assert not Job.objects.filter(trip_id=trip.pk, operation="produce_component").exists()


def test_the_requests_of_the_units_are_read_from_the_catalog(world, trip):
    """The candidates of a unit come from the catalog's rows: a request the
    plan names, present in the catalog, lands in its unit's pool with the
    row's type and role, and is produced (not ready) until a component
    stands behind it."""
    import hashlib

    from travelbook.catalog.models import ComponentRequest
    from travelbook.editorial.models import EditorialPlan, NarrativeUnit
    from travelbook.trips.models import Revision

    digest = hashlib.sha256(b"the snapshot the plan was made from").hexdigest()
    revision = Revision.objects.get(trip=trip, number=trip.current_revision)
    plan = EditorialPlan.objects.create(
        trip=trip,
        revision=revision,
        number=1,
        model_call_id=uuid.uuid4(),
        title="The layout reads the catalog",
        voice="first_person",
        concept="A book whose hero is produced, not ready.",
        exclusions=[],
        input_mode="complete",
        input_hash=digest,
        prompt_version=f"{digest}+{digest}",
        schema_digest=digest,
    )
    asset = f"asset:{uuid.uuid4()}"
    request = ComponentRequest.objects.create(
        trip=trip,
        revision=revision,
        producer="L3",
        type="V01",
        role="hero",
        subject_ref=asset,
        scope_ref=f"topic:{uuid.uuid4()}",
        source_refs=[asset],
        payload={"asset_id": asset},
        description="the request the layout reads",
        visual_constraints=[],
        priority="normal",
        dependencies=[],
        allowed_representation="",
        status="candidate",  # a request is born a candidate (the trigger)
        spec_version="1",
    )
    unit = NarrativeUnit.objects.create(
        plan=plan,
        order=1,
        kind="topic",
        scope_ref=f"topic:{uuid.uuid4()}",
        source_refs=[asset],
        visual_request_refs=[f"request:{request.id}"],
        protected_refs=[],
        representation_preference="auto",
        intent="The hero of the unit, produced on schedule.",
    )
    units = {u.unit.id: u for u in service.planned_units(plan)}
    pool = {candidate.id: candidate for candidate in units[f"unit:{unit.id}"].candidates}
    candidate = pool[f"request:{request.id}"]
    assert (candidate.type, candidate.role) == ("V01", "hero")
    assert candidate.ready is False  # nothing produced it yet


def test_the_units_preference_is_the_manuscripts_representation(layout_book):
    """The L5-authorized form of a unit travels to the matcher: the plan's
    ``representation_preference`` becomes the unit's preference, tried first
    in order (spec/04: the unit's authorized forms; M8), and ``auto`` names
    none -- the ranking is free."""
    plan = editorial.current_plan(layout_book.trip)
    units = {u.unit.id: u for u in service.planned_units(plan)}
    by_kind = {u.unit.kind: u for u in units.values()}
    # The layout book's own units are literary; the sparse topic is
    # documentary, the sparse episode leaves the form to the planner.
    assert by_kind["opening"].unit.preference == ("S04",)
    assert by_kind["topic"].unit.preference == ("S02",)
    assert by_kind["episode"].unit.preference == ()
    assert by_kind["closing"].unit.preference == ("S04",)


def test_an_excluded_request_and_a_switched_off_component_are_neither_pooled_nor_ready(
    world, trip, layout_book
):
    """Only the requests in force are pooled, and only a component in force
    makes a candidate ready: the request the person excluded is no candidate
    of its unit at all, and the candidate whose component was switched off
    plans as producible, never as ready."""
    import hashlib

    from travelbook.catalog import lifecycle
    from travelbook.catalog.models import Component, ComponentRequest, Origin

    world.add("asset", "p01", trip, width=3000, height=2000)
    hero = ComponentRequest.objects.get(trip=trip, type="V01")
    header = ComponentRequest.objects.get(trip=trip, type="V06")
    lifecycle.exclude(trip, header)
    # The hero is made ready, and its component is switched off after: what
    # the review refused is not what the book shows.
    lifecycle.approve(trip, hero)
    component = Component.objects.create(
        request=hero,
        type="V01",
        role="hero",
        subject_ref=hero.subject_ref,
        origin=Origin.PHOTO_CROP,
        file_key=f"art/{hero.id}.png",
        content_hash=hashlib.sha256(b"the picture the request stands for").hexdigest(),
        geometry={"width": 3000, "height": 2000},
        provenance={},
        review_status="pending",
    )
    ComponentRequest.objects.filter(pk=hero.pk).update(status="ready")
    Component.objects.filter(pk=component.pk).update(active=False)
    units = {u.unit.id: u for u in service.planned_units(editorial.current_plan(trip))}
    topic = next(unit for ident, unit in units.items() if unit.unit.kind == "topic")
    assert f"request:{header.id}" not in {c.id for c in topic.candidates}
    hero_candidate = next(c for c in topic.candidates if c.id == f"request:{hero.id}")
    assert hero_candidate.ready is False


def the_capped_revision(trip, max_book_pages: int) -> None:
    """Move ``trip`` to its next revision under a snapshot whose
    ``max_book_pages`` is the given one: the cap of the layout must come
    from the revision's own limits, not from today's settings (M6)."""
    from dataclasses import asdict

    from travelbook.trips import limits as trips_limits
    from travelbook.trips.models import Revision, Trip

    snapshot = asdict(trips_limits.current())
    snapshot["max_book_pages"] = max_book_pages
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(
            trip=trip, number=number, reason=Revision.Reason.CREATED, limits=snapshot
        )
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    trip.refresh_from_db()


def test_the_cap_comes_from_the_revision_not_from_the_settings(world):
    """M6: the layout is capped by the limits the revision was made under
    (``trips.limits_of``), never by whatever the settings say by then: a
    revision made under a small ``max_book_pages`` caps the layout that
    small, however many pages today's setting allows."""
    from travelbook.catalog import services as catalog

    capped = written.another_trip()
    the_capped_revision(capped, 5)
    handoff.context(world, capped)
    hero = catalog.create_request(capped, a_hero_request(), producer="L3")
    header = catalog.create_request(capped, a_header_request(), producer="L3")
    snapshot = written.a_sparse_snapshot()
    for entry in snapshot["available_component_requests"]:
        if entry["request_ref"] == "request:hero":
            entry["request_ref"] = f"request:{hero.id}"
        elif entry["request_ref"] == "request:header":
            entry["request_ref"] = f"request:{header.id}"
    book = written.Book(world, capped, a_layout_plan(hero.id, header.id), snapshot)
    write_the(book, opening=the_opening_writing(), closing=the_closing_writing())
    row = service.prepare_layout(capped)
    assert row.manifest["cap"] == 5, (
        "the cap of the layout is the revision's own limits snapshot, "
        "never the setting that is in force by then"
    )


def test_the_profile_of_the_layout_is_not_the_segmentation_cache(written_book, monkeypatch):
    """M6: the availability of the layout is a deterministic fact of the
    build, not of the machine: the profile the book is planned under is
    this build's own producers, and the local segmentation cache
    (``artwork.capabilities.current`` consults it) is never read while the
    layout is planned."""
    from travelbook.artwork import segmentation

    asks = []
    monkeypatch.setattr(segmentation, "available", lambda: asks.append(1) or True)
    row = service.prepare_layout(written_book.trip)
    assert asks == [], "the layout's profile must not read the machine's cache"


def test_a_job_for_a_revision_that_is_no_longer_in_force_is_refused(world, trip):
    """M5: the handler checks the job's revision FIRST. A job made for the
    revision the trip already left is refused with the conflict -- nothing
    of a late delivery is planned against the plan in force, whether or not
    a row of the trip's new revision could be stored (M5)."""
    the_capped_revision(trip, 80)
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    job = jobs_standin.Job(trip, "prepare_layout", {"script": "latin"}, 1, key={})
    with pytest.raises(ApiError) as caught:
        service.handle(job)
    assert caught.value.status == 409
    assert BookPlan.objects.count() == 0


def test_an_incomplete_manuscript_is_refused_the_layout(world, trip):
    """M5: a layout is refused unless the manuscript in force is complete
    -- every unit with text specs has a write in force, or the conflict is
    named and nothing is planned and nothing is stored."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    book.write(written.the_first(), "u01")
    with pytest.raises(ApiError) as caught:
        service.prepare_layout(trip)
    assert caught.value.status == 409
    assert BookPlan.objects.count() == 0


def test_two_deliveries_of_the_layout_at_once_make_one_row(written_book):
    """M5: a double delivery of the prepare-layout job is one row. The
    delivery that loses the race is answered from the row in force --
    ``IntegrityError`` handled as ``editorial.services.apply_plan`` does --
    never an unhandled collision."""
    trip = written_book.trip
    job = jobs_standin.Job(
        trip, "prepare_layout", {"script": "latin"}, trip.current_revision, key={}
    )
    both_here = threading.Barrier(2)
    outcome = {}

    def deliver(name):
        try:
            both_here.wait(timeout=30)
            outcome[name] = service.handle(job)
        except Exception as error:  # reported by the assertions below
            outcome[name] = repr(error)
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            connection.close()

    first = threading.Thread(target=deliver, args=("first",))
    second = threading.Thread(target=deliver, args=("second",))
    first.start()
    second.start()
    first.join(60)
    second.join(60)
    assert not first.is_alive() and not second.is_alive()

    assert BookPlan.objects.count() == 1, outcome
    manifests = [value for value in outcome.values() if isinstance(value, dict)]
    assert len(manifests) == 2, outcome
    assert manifests[0]["manifest_hash"] == manifests[1]["manifest_hash"]


def test_a_repair_of_the_manuscript_plans_the_layout_again_into_a_new_row(world, trip):
    """M5: the identity of a layout is the manuscript it was built from. A
    repair of the manuscript in force -- a new write superseding the old
    one, the same plan -- plans the layout again into a NEW row: the new
    row names the one it replaces as superseded, the row that is in force
    is the new one, and the old manifest never answers again."""
    book = written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())
    write_the(book)
    first = service.prepare_layout(trip)
    assert len(first.manuscript_ids) == 2  # the two writes in force
    book.write(written.the_second(), "u02")
    second = service.prepare_layout(trip)
    assert second.pk != first.pk
    assert second.supersedes_id == first.pk
    assert second.manuscript_ids != first.manuscript_ids
    in_force = BookPlan.objects.filter(plan=first.plan, superseded_by__isnull=True).first()
    assert in_force == second
