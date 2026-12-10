"""The catalog's own services over the rows it owns (PR-15, SN8): what can
still be chosen, and the status a command of the person leaves behind.

The rows are written as the tests' own stand-ins for the producers (PR-19 owns
their lifecycle): a request of each status, on the trip and on another's. No
model is called.
"""

import pytest

from travelbook.catalog import services as catalog
from travelbook.catalog.models import ComponentRequest, RequestStatus

pytestmark = pytest.mark.django_db


def request_of(trip, status: str, description: str = "Сцена вокзала") -> ComponentRequest:
    """A request as a producer stands it (the store accepts it through the
    services of ``knowledge`` in production; here the rows are written by
    hand)."""
    return ComponentRequest.objects.create(
        trip=trip,
        revision=trip.revisions.get(number=trip.current_revision),
        producer="L4",
        type="V08",
        role="scene",
        subject_ref="memory:00000000-0000-0000-0000-000000000001",
        scope_ref="topic:00000000-0000-0000-0000-000000000002",
        source_refs=["answer:1"],
        payload={"description": description},
        visual_constraints=[],
        dependencies=[],
        allowed_representation="",
        status=status,
        spec_version="1.0",
        priority="normal",
        description=description,
    )


def test_the_selectable_requests_of_a_trip_are_the_ones_that_can_be_chosen(trip):
    """A candidate and an approved one are selectable; a queued one and an
    excluded one are not, whatever their age. Read as a set (F9): rows that
    share their moment stand in the store's own order, whose tiebreak is the
    id, and which of them came first is not what the test says."""
    candidate = request_of(trip, RequestStatus.CANDIDATE)
    approved = request_of(trip, RequestStatus.APPROVED)
    request_of(trip, RequestStatus.QUEUED)
    excluded = request_of(trip, RequestStatus.EXCLUDED)
    found = catalog.selectable(trip)
    assert {row.pk for row in found} == {candidate.pk, approved.pk}
    assert excluded.pk not in {row.pk for row in found}


def test_the_requests_of_one_trip_hold_nothing_of_another(trip):
    """A request of another trip is neither read nor written here."""
    from travelbook.trips import services as trips

    theirs = trips.create_trip(trip.owner, language="ru", consent=True)
    other = request_of(theirs, RequestStatus.CANDIDATE)
    own = request_of(trip, RequestStatus.CANDIDATE)
    assert [row.pk for row in catalog.requests_of(trip)] == [own.pk]
    assert [row.pk for row in catalog.selectable(trip)] == [own.pk]
    assert catalog.exclude(trip, [other, own]) == 1
    other.refresh_from_db()
    own.refresh_from_db()
    assert other.status == RequestStatus.CANDIDATE  # another trip's row is untouched
    assert own.status == RequestStatus.EXCLUDED


def test_an_exclusion_takes_only_the_rows_that_could_still_be_chosen(trip):
    """A candidate and an approved one are excluded; a queued one and a row
    already excluded stay as they were, and nothing else on the trip moves."""
    candidate = request_of(trip, RequestStatus.CANDIDATE)
    approved = request_of(trip, RequestStatus.APPROVED)
    queued = request_of(trip, RequestStatus.QUEUED)
    already = request_of(trip, RequestStatus.EXCLUDED)
    written = catalog.exclude(trip, [candidate, approved, queued, already])
    candidate.refresh_from_db()
    approved.refresh_from_db()
    queued.refresh_from_db()
    already.refresh_from_db()
    assert written == 2
    assert candidate.status == RequestStatus.EXCLUDED
    assert approved.status == RequestStatus.EXCLUDED
    assert queued.status == RequestStatus.QUEUED
    assert already.status == RequestStatus.EXCLUDED


def test_an_exclusion_of_nothing_writes_nothing(trip):
    request_of(trip, RequestStatus.CANDIDATE)
    assert catalog.exclude(trip, []) == 0
    assert len(catalog.selectable(trip)) == 1


def test_citing_excluded_reads_each_place_alone_and_nothing_else(trip):
    """``citing_excluded`` is the public read of the requests a command
    excluded that name one of the given records (N4): the ref is matched in
    each of its three places alone -- as the subject, as the scope, among the
    sources -- and nothing else: a request of another trip and a request that
    can still be chosen are not matched."""
    from travelbook.trips import services as trips

    target = "memory:00000000-0000-0000-0000-0000000000aa"
    other = "memory:00000000-0000-0000-0000-0000000000bb"
    as_subject = request_of(trip, RequestStatus.EXCLUDED)
    ComponentRequest.objects.filter(pk=as_subject.pk).update(
        subject_ref=target, scope_ref=other, source_refs=[]
    )
    as_scope = request_of(trip, RequestStatus.EXCLUDED)
    ComponentRequest.objects.filter(pk=as_scope.pk).update(
        subject_ref=other, scope_ref=target, source_refs=[]
    )
    as_source = request_of(trip, RequestStatus.EXCLUDED)
    ComponentRequest.objects.filter(pk=as_source.pk).update(
        subject_ref=other,
        scope_ref="topic:00000000-0000-0000-0000-0000000000cc",
        source_refs=[target],
    )
    selectable = request_of(trip, RequestStatus.CANDIDATE)
    ComponentRequest.objects.filter(pk=selectable.pk).update(
        subject_ref=target, scope_ref=other, source_refs=[]
    )
    theirs = trips.create_trip(trip.owner, language="ru", consent=True)
    foreign = request_of(theirs, RequestStatus.EXCLUDED)
    ComponentRequest.objects.filter(pk=foreign.pk).update(
        subject_ref=target, scope_ref=other, source_refs=[]
    )
    found = catalog.citing_excluded(trip, [target])
    assert {row.pk for row in found} == {as_subject.pk, as_scope.pk, as_source.pk}
