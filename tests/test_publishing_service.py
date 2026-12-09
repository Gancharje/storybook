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

import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model

from tests import jobs_standin
from tests import test_editorial_written as written
from tests.test_editorial_review import write_the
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
