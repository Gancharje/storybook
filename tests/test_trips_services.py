"""Trips: what a signed-in person may do with their own trips, and nothing else.

The services are where ownership is applied, so they are where it is tested:
a trip that is not the caller's, that was deleted or that does not exist is
one answer, 404, for the owner of another trip as much as for a stranger.
"""

import uuid
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from travelbook.core.errors import ApiError
from travelbook.trips import services
from travelbook.trips.limits import LIMITS_SCHEMA, SETTINGS_NAMES, as_json, current, load
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()


def person(name):
    return User.objects.create_user(name, password=PHRASE)


def refused(function, *args, **kwargs) -> dict:
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    error = caught.value
    assert error.code == "invalid" and error.status == 400
    return error.details


def test_a_new_trip_starts_in_draft_with_its_first_revision():
    maria = person("maria")
    trip = services.create_trip(maria, language="en", name="  Shanghai  ", consent=True)

    assert trip.owner == maria
    assert trip.name == "Shanghai"
    assert (trip.language, trip.phase, trip.stage_status) == ("en", "draft", "ok")
    assert trip.current_revision == 1 and trip.active and trip.deleted_at is None
    assert timezone.now() - trip.consent_at < timedelta(minutes=1)
    assert trip.consent_at.tzinfo is not None

    revision = trip.revisions.get()
    assert (revision.number, revision.reason) == (1, Revision.Reason.CREATED)
    assert revision.limits == as_json(current())


@pytest.mark.parametrize("consent", [False, None, "yes", "true", 1, "True"])
def test_consent_must_be_given_as_the_json_value_true(consent):
    maria = person("maria")
    details = refused(services.create_trip, maria, language="en", consent=consent)
    assert details == {"consent": [services.CONSENT_MESSAGE]}
    assert Trip.objects.count() == 0 and Revision.objects.count() == 0


@pytest.mark.parametrize("language", ["de", "EN", "", None, 7, ["en"]])
def test_the_language_must_be_one_of_the_two_of_the_product(language):
    maria = person("maria")
    assert refused(services.create_trip, maria, language=language, consent=True)["language"]
    assert Trip.objects.count() == 0


@pytest.mark.parametrize(
    "name",
    [
        "x" * 121,
        "line\nbreak",
        "tab\there",
        7,
        ["a"],
        # Passes JSON decoding as an escape, and cannot be stored as UTF-8.
        "x\ud800y",
    ],
)
def test_a_name_must_be_short_and_without_control_characters(name):
    maria = person("maria")
    assert refused(services.create_trip, maria, language="en", name=name, consent=True)["name"]
    assert Trip.objects.count() == 0


def test_a_name_is_optional_and_blank_means_none():
    maria = person("maria")
    for name in ("", "   ", None):
        assert services.create_trip(maria, language="ru", name=name, consent=True).name == ""


def test_the_language_codes_are_the_ones_the_model_knows():
    assert services.LANGUAGE_CODES == ("en", "ru")
    assert services.LANGUAGE_CHOICES == (("en", "English"), ("ru", "Russian"))


def test_without_an_active_account_nothing_is_created():
    assert services.create_trip(person("maria"), language="en", consent=True)
    with pytest.raises(ApiError) as caught:
        services.create_trip(None, language="en", consent=True)
    assert caught.value.status == 401

    sleeper = person("sleeping")
    sleeper.is_active = False
    sleeper.save(update_fields=["is_active"])
    with pytest.raises(ApiError) as caught:
        services.create_trip(sleeper, language="en", consent=True)
    assert caught.value.status == 403
    with pytest.raises(ApiError):
        services.trips_of(None)
    assert Trip.objects.count() == 1


def test_a_trip_is_found_by_its_owner_and_by_nobody_else():
    maria, peter = person("maria"), person("peter")
    trip = services.create_trip(maria, language="en", consent=True)

    assert services.get_trip(maria, trip.id) == trip
    assert services.get_trip(maria, str(trip.id)) == trip
    with pytest.raises(ApiError) as caught:
        services.get_trip(peter, trip.id)
    assert (caught.value.status, caught.value.code) == (404, "not_found")
    # No session is not "not found": the entry point says 401, or 404 where a
    # link must tell nothing.
    with pytest.raises(ApiError) as caught:
        services.get_trip(None, trip.id)
    assert caught.value.status == 401


@pytest.mark.parametrize(
    "trip_id", ["00000000-0000-4000-8000-000000000000", "not-a-uuid", "", None, 7]
)
def test_an_id_that_is_no_trip_of_the_caller_is_not_found(trip_id):
    maria = person("maria")
    with pytest.raises(ApiError) as caught:
        services.get_trip(maria, trip_id)
    assert caught.value.status == 404


def test_a_deleted_trip_is_out_of_every_answer_at_once():
    maria = person("maria")
    trip = services.create_trip(maria, language="en", consent=True)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    with pytest.raises(ApiError):
        services.get_trip(maria, trip.id)
    assert list(services.trips_of(maria)) == []


def test_the_list_holds_the_callers_trips_that_are_not_deleted_newest_first():
    maria, peter = person("maria"), person("peter")
    first = services.create_trip(maria, language="en", name="first", consent=True)
    second = services.create_trip(maria, language="ru", name="second", consent=True)
    third = services.create_trip(maria, language="en", name="third", consent=True)
    services.create_trip(peter, language="en", name="a trip of peter", consent=True)
    day = timedelta(days=1)
    now = timezone.now()
    Trip.objects.filter(pk=first.pk).update(updated_at=now - 3 * day)
    Trip.objects.filter(pk=second.pk).update(updated_at=now - day)
    Trip.objects.filter(pk=third.pk).update(updated_at=now - 2 * day)

    # By the last change: neither the order in which they were made nor its reverse.
    assert [trip.name for trip in services.trips_of(maria)] == ["second", "third", "first"]

    # Deleted: out of the list at once.
    Trip.objects.filter(pk=second.pk).update(active=False, deleted_at=now)
    assert [trip.name for trip in services.trips_of(maria)] == ["third", "first"]


def test_the_list_is_told_its_order_by_the_query_itself():
    """The order is the database's to keep, on the index of the list."""
    query = str(services.trips_of(person("maria")).query)
    assert 'ORDER BY "trips_trip"."updated_at" DESC, "trips_trip"."id" ASC' in query


def test_a_revision_is_written_with_the_trip_and_is_not_changed_afterwards():
    maria = person("maria")
    trip = services.create_trip(maria, language="en", consent=True)

    # The number in force names the revision that was written with it.
    assert trip.revisions.filter(number=trip.current_revision).get() == trip.revisions.get()

    revision = trip.revisions.get()
    revision.reason = "changed"
    with pytest.raises(RuntimeError, match="not changed"):
        revision.save()
    revision.refresh_from_db()
    assert revision.reason == Revision.Reason.CREATED


def test_the_list_costs_one_query_and_the_detail_one(django_assert_num_queries):
    maria = person("maria")
    for name in ("one", "two", "three"):
        services.create_trip(maria, language="en", name=name, consent=True)
    with django_assert_num_queries(1):
        assert len(list(services.trips_of(maria))) == 3
    trip = services.create_trip(maria, language="en", consent=True)
    with django_assert_num_queries(1):
        services.get_trip(maria, trip.id)


def test_the_payload_names_the_trip_and_writes_utc_iso_timestamps():
    maria = person("maria")
    trip = services.create_trip(maria, language="en", name="Shanghai", consent=True)
    payload = services.trip_payload(trip)
    assert payload == {
        "trip_id": str(trip.id),
        "name": "Shanghai",
        "language": "en",
        "phase": "draft",
        "stage_status": "ok",
        "revision": 1,
        "consent_at": payload["consent_at"],
        "created_at": payload["created_at"],
        "updated_at": payload["updated_at"],
    }
    for name in ("consent_at", "created_at", "updated_at"):
        assert payload[name].endswith("Z") and "T" in payload[name]
        assert uuid.UUID(payload["trip_id"]) == trip.id


def test_a_revision_keeps_the_limits_in_force_when_it_was_made():
    maria = person("maria")
    before = services.create_trip(maria, language="en", consent=True)
    with override_settings(MAX_PHOTOS=5, MAX_BOOK_PAGES=7):
        during = services.create_trip(maria, language="en", consent=True)
    after = services.create_trip(maria, language="en", consent=True)

    def limits(trip):
        return trip.revisions.get().limits

    assert limits(before)["max_photos"] == 200
    assert (limits(during)["max_photos"], limits(during)["max_book_pages"]) == (5, 7)
    assert limits(after)["max_photos"] == 200


def test_the_snapshot_names_every_limit_of_a_trip_and_its_schema():
    snapshot = as_json(current())
    assert set(snapshot) == {"schema", *(name.lower() for name in SETTINGS_NAMES)}
    assert snapshot["schema"] == LIMITS_SCHEMA
    assert load(snapshot) == current()
    # The trip limit the owner approved is the one in force.
    assert snapshot["max_photos"] == 200


def test_what_is_not_part_of_a_revision_is_named_here():
    """Every cap the settings know is in the snapshot, or is one of these:
    the attempt and concurrency caps bound how a worker runs a call, and the
    call and token counters bound the whole project. None of them says what a
    trip may contain, so a revision does not inherit them."""
    every_cap = {name for name in dir(settings) if name.startswith("MAX_")}
    assert set(SETTINGS_NAMES) <= every_cap
    assert every_cap - set(SETTINGS_NAMES) == {
        # the art road's own cap sits beside the concurrency one (PR-22)
        "MAX_ART_ATTEMPTS",
        "MAX_ART_CONCURRENCY",
        "MAX_LLM_ATTEMPTS",
        "MAX_LLM_CALLS",
        # Lane A — PR-04
        "MAX_PROJECT_BYTES",
        "MAX_PROJECT_TOKENS",
        "MAX_TEXT_CONCURRENCY",
        "MAX_VISION_CONCURRENCY",
    }


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"schema": 1},
        {**as_json(current()), "schema": 2},
        {**as_json(current()), "max_photos": 0},
        {**as_json(current()), "max_photos": True},
        {**as_json(current()), "max_photos": "200"},
        {**as_json(current()), "extra": 1},
        {name: value for name, value in as_json(current()).items() if name != "max_photos"},
        [as_json(current())],
        None,
    ],
)
def test_a_snapshot_that_is_not_complete_and_positive_is_refused(broken):
    with pytest.raises(ValueError):
        load(broken)


def test_a_limit_that_is_not_a_positive_integer_stops_with_a_readable_name():
    with override_settings(MAX_PHOTOS=0), pytest.raises(ImproperlyConfigured) as caught:
        current()
    assert "MAX_PHOTOS" in str(caught.value)


def test_the_database_refuses_a_trip_that_breaks_its_rules():
    maria = person("maria")
    trip = services.create_trip(maria, language="en", consent=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        # Inactive without the moment of deletion.
        Trip.objects.filter(pk=trip.pk).update(active=False)
    with pytest.raises(IntegrityError), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).update(current_revision=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        # Active and deleted at the same time.
        Trip.objects.filter(pk=trip.pk).update(deleted_at=timezone.now())
    with pytest.raises(IntegrityError), transaction.atomic():
        Revision.objects.create(trip=trip, number=1, reason=Revision.Reason.CREATED, limits={})
    with pytest.raises(IntegrityError), transaction.atomic():
        Revision.objects.create(trip=trip, number=0, reason=Revision.Reason.CREATED, limits={})
    trip.refresh_from_db()
    assert (trip.active, trip.current_revision) == (True, 1)
