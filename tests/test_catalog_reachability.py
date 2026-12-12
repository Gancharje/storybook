"""The catalog report describes reachability, not template evaluation or production."""

import json
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests import handoff
from tests.l1 import Upload, add_photos, for_photo, png
from tests.test_gateway_completer import SNAPSHOT, Guard
from tests.test_gateway_transport import Scripted, answer
from tests.test_jobs_support import in_background
from travelbook.catalog import capabilities, registry
from travelbook.catalog.models import ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.gateway import budget
from travelbook.gateway.completer import make_completer
from travelbook.gateway.transport import TransportError
from travelbook.jobs import services as jobs
from travelbook.jobs import tasks
from travelbook.knowledge import l1_job

pytestmark = pytest.mark.django_db(transaction=True)


def url(trip):
    return f"/api/v1/trips/{trip.pk}/catalog/reachability"


def read_without_writes(client, trip, *, slash=""):
    """Check all concrete model counts AND reject mutating SQL on the read."""
    models = [model for model in apps.get_models() if model._meta.managed]
    before = {model._meta.label: model._base_manager.count() for model in models}
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url(trip) + slash)
    assert response.status_code == 200, response.content
    assert response.headers["Cache-Control"] == "private, no-store"
    assert not [
        query["sql"]
        for query in queries
        if query["sql"].lstrip().split()[0].upper()
        in {
            "INSERT",
            "UPDATE",
            "DELETE",
            "TRUNCATE",
            "ALTER",
            "CREATE",
            "DROP",
            "MERGE",
        }
    ]
    assert {model._meta.label: model._base_manager.count() for model in models} == before
    return response.json()


def by_type(report):
    return {entry["type"]: entry for entry in report["types"]}


def assert_report_only(report):
    assert report["evaluated"] is False

    def inspect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                assert not any(
                    word in key.lower()
                    for word in (
                        "ready",
                        "readiness",
                        "template_match",
                        "layout_fit",
                        "template_fit",
                    )
                )
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)
        elif isinstance(value, str):
            assert value not in ("ready", "matched", "fits")

    inspect(report)


def test_all_39_types_report_metadata_without_evaluation_or_writes(client, trip):
    client.force_login(trip.owner)
    report = read_without_writes(client, trip)
    assert report == read_without_writes(client, trip, slash="/")
    assert report["trip_id"] == str(trip.pk)
    assert report["revision"] == trip.current_revision
    assert report["registry_digest"] == registry.digest()
    assert report["capability_version"] == capabilities.CAPABILITY_VERSION
    assert_report_only(report)
    types = by_type(report)
    assert len(report["types"]) == len(types) == 39
    assert set(types) == set(registry.entries())
    for kind, entry in types.items():
        meta = capabilities.entries()[kind]
        assert entry["conditions"]["required_fields"] == list(meta.required_fields)
        assert entry["conditions"]["optional_fields"] == list(meta.optional_fields)
        assert entry["conditions"]["template_owned"] is meta.template_owned
        assert entry["conditions"]["required_evidence"] == registry.get(kind).required_evidence
        assert [(route["origin"], route["mode"]) for route in entry["routes"]] == list(meta.routes)
        assert [route["configured"] for route in entry["routes"]] == [
            mode in capabilities.DEFAULT_MODES for _, mode in meta.routes
        ]
        assert all(not route["evidence_present"] for route in entry["routes"])
        assert entry["missing_evidence"]
        assert entry["status"] == ("conditional" if kind.startswith("T") else "unavailable")
    assert report["photos"] == []


@pytest.mark.parametrize("slash", ["", "/"])
def test_owner_only_reachability_and_read_only_methods(client, trip, slash):
    target = url(trip) + slash
    denied = client.get(target)
    assert denied.status_code == 401 and denied.json()["code"] == "unauthenticated"
    stranger = get_user_model().objects.create_user("other-reader")
    client.force_login(stranger)
    denied = client.get(target)
    assert denied.status_code == 404 and denied.json()["code"] == "not_found"
    client.force_login(trip.owner)
    absent = client.get(target.replace(str(trip.pk), str(uuid4())))
    assert absent.status_code == 404 and absent.json() == denied.json()
    assert client.post(target).status_code == 405
    assert client.get(target).status_code == 200


def test_photo_admission_and_analysis_states_are_distinct(client, trip, settings, monkeypatch):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L1 = "google:gemma@4-31b"
    monkeypatch.setattr(tasks, "deliver", lambda ident: True)
    added = add_photos(
        trip,
        *[
            Upload(f"synthetic-{index}.png", png(color=(10 * index, 20, 30)))
            for index in range(1, 5)
        ],
    )
    trip.refresh_from_db()
    accepted, refused, unknown, underway = [row["ref"] for row in added]

    def allocate(ref):
        job, made = jobs.enqueue(trip, operation="l1", payload={"asset_ref": ref})
        assert made
        return job

    def handler(script, guard=None):
        return l1_job.make_handler(make_completer(transport=script, guard=guard or Guard()))

    def good(ref):
        return answer(json.dumps(for_photo(handoff.example("l1"), ref)))

    assert handler(Scripted(good(accepted)))(allocate(accepted))["asset_ref"] == accepted
    with pytest.raises(ApiError, match="refused"):
        handler(Scripted(TransportError("refused")))(allocate(refused))
    guard = budget.BudgetGuard(
        caps=budget.Caps(
            project_usd=Decimal("1"),
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )
    with pytest.raises(ApiError) as caught:
        handler(Scripted(TransportError("timeout")), guard)(allocate(unknown))
    assert caught.value.code == "outcome_unknown"
    waiting_job = allocate(underway)
    entered, release = Event(), Event()

    class Held(Scripted):
        def complete(self, request):
            entered.set()
            assert release.wait(20)
            return super().complete(request)

    script = Held(good(underway))
    client.force_login(trip.owner)
    thread = in_background(lambda: handler(script)(waiting_job))
    try:
        assert entered.wait(10)
        report = read_without_writes(client, trip)
        assert_report_only(report)
        photos = {row["asset_ref"]: row for row in report["photos"]}
        assert set(photos) == {accepted, refused, unknown, underway}
        assert photos[accepted]["analysis_status"] == "accepted"
        assert photos[accepted]["admission_blocks"] == []
        assert photos[refused]["admission_blocks"] == ["provider_refused"]
        assert photos[unknown]["admission_blocks"] == ["outcome_unknown"]
        assert photos[underway]["admission_blocks"] == ["attempt_underway"]
        assert all(
            photos[ref]["analysis_status"] != "accepted" for ref in (refused, unknown, underway)
        )
        v01 = by_type(report)["V01"]
        assert v01["status"] == "unavailable"  # Photo production mode is not installed.
        original = next(route for route in v01["routes"] if route["origin"] == "document")
        assert original["evidence_present"] is True
        assert original["configured"] is False
        assert ComponentRequest.objects.filter(trip=trip, type="V01", subject_ref=accepted).exists()
        # The report cannot change reservations, publish content or start another call.
        assert script.requests == []
    finally:
        release.set()
        thread.join(20)
    assert not thread.is_alive()
    assert thread.outcome["asset_ref"] == underway
