"""The job of L1 for one photo, end to end: what the model is asked for a
photo, what is stored when its answer is accepted (the analysis, the
observations and objects, the evidence with its provenance, the requests),
and that a refused answer, a moved revision or a photo that is gone leave
nothing behind. The record itself is written once, down to a trigger.

The gateway does not exist on this lane yet: ``tests.l1`` stands in for it,
and for the assets service where a test needs the readable photo ids of the
fixtures -- the real road of PR-04 has its own test below, over a real
``Asset`` row and real bytes. No model is called.
"""

import copy
import json
import threading
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone

from tests import handoff
from tests.l1 import (
    MODEL,
    P01,
    P02,
    Gateway,
    Photos,
    Task,
    Upload,
    add_photos,
    case,
    cases,
    codes,
    counts,
    delete_trip,
    for_photo,
    key_of,
    move_on,
    outside,
    png,
)
from tests.test_gateway_completer import L1_TEXT, NOT_JSON, SNAPSHOT
from tests.test_gateway_transport import Scripted, answer
from tests.tools import make_photos
from travelbook.catalog.models import ComponentRequest, Producer
from travelbook.contracts.loader import PROMPT_DIR
from travelbook.contracts.parsing import NotAnObject
from travelbook.core import refs as core_refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import Verdict
from travelbook.core.storage import InvalidKey, LocalStorage
from travelbook.gateway import budget
from travelbook.gateway.completer import make_completer
from travelbook.gateway.interface import Answer, Image
from travelbook.gateway.models import ModelCall
from travelbook.gateway.transport import Usage
from travelbook.jobs import runner
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import analysis, l1, l1_job, overlay
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge.models import Evidence, PhotoAnalysis
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

# Every test here runs the handler (or calls ``accept`` as it does): outside
# a transaction, as the handler demands.
pytestmark = outside

ACCEPTED, FAILED = "accepted", "failed"
DESCRIPTION = "На столе стоит чашка кофе. Рядом видна ложка."


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


@pytest.fixture
def two_photos(world, trip, photos, private_media):
    """The two photos of the example, each with a stored proxy."""
    handoff.context(world, trip)
    return [photos.add(trip, ident, root=private_media) for ident in ("p01", "p02")]


def one_photo(world, trip, photos, private_media, ident="p01"):
    """Let the trip have one photo -- ``p01``, or ``asset:pe01`` written either
    way -- with a stored proxy."""
    bare = ident.removeprefix("asset:")
    world.add("asset", bare, trip)
    return photos.add(trip, bare, root=private_media)


def run(trip, gateway, asset_ref=P01, **job) -> dict:
    return l1_job.make_handler(gateway, model_id=MODEL)(Task(trip, asset_ref, **job))


def mutated(change, base="l1") -> dict:
    response = handoff.example(base)
    change(response)
    return response


def evidence_of(trip) -> dict:
    return {(row.source_ref, row.target_ref): row for row in Evidence.objects.filter(trip=trip)}


# --- What is stored when an answer is accepted ---------------------------------


def test_the_analysis_keeps_a_format_character_of_the_description_as_typed(two_photos, trip):
    """The zero-width joiner of a family emoji is a person's text as typed
    (ADR-0038): the description is stored as it was written, and the request
    the host makes from it holds it too."""
    family = "Стол с чашкой кофе 👨\u200d👩\u200d👧"
    gateway = Gateway(mutated(lambda r: r.__setitem__("description", family)))
    result = run(trip, gateway)

    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    assert kept.description == family
    assert kept.status == ACCEPTED
    asked = trip.component_requests.get(producer=Producer.HOST, type="V01")
    assert asked.description == family


def test_the_analysis_of_the_example_is_applied_with_its_provenance(two_photos, trip):
    gateway = Gateway(handoff.example("l1"))
    result = run(trip, gateway)
    versions = l1.Versions.current(MODEL)
    [asset] = [found for found in two_photos if found["id"] == "p01"]

    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    assert (kept.asset_ref, kept.content_hash, kept.status) == (
        P01,
        asset["content_hash"],
        ACCEPTED,
    )
    assert kept.description == DESCRIPTION
    assert kept.model_call_id == gateway.answers[0].model_call_id
    assert kept.model_id == versions.model_id == MODEL
    assert kept.prompt_version == versions.prompt_version == l1.PROMPT_VERSION
    assert kept.config_version == versions.config_version
    assert kept.input_hash == l1.input_hash(gateway.asked[0])
    assert (kept.revision.number, kept.failure) == (1, None)

    seen = kept.observations.get()
    assert (seen.text, seen.certainty, seen.asset_ref, seen.active) == (
        "Чашка кофе на столе",
        "visible",
        P01,
        True,
    )
    cup = kept.object_candidates.get()
    assert (cup.label, cup.asset_ref, cup.attributes, cup.certainty) == (
        "чашка кофе",
        P01,
        ["чашка"],
        "visible",
    )
    assert (cup.bbox_xmin, cup.bbox_ymin, cup.bbox_xmax, cup.bbox_ymax) == (0.2, 0.25, 0.7, 0.8)

    # Every record the analysis made carries where it came from.
    provenance = {
        "producer": "L1",
        "model_call": str(kept.model_call_id),
        "model_id": MODEL,
        "prompt_version": l1.PROMPT_VERSION,
        "input_hash": kept.input_hash,
    }
    rows = evidence_of(trip)
    assert set(rows) == {(P01, f"observation:{seen.id}"), (P01, f"object:{cup.id}")}
    assert all(row.provenance == provenance for row in rows.values())
    assert rows[P01, f"observation:{seen.id}"].original_text == "Чашка кофе на столе"
    assert rows[P01, f"object:{cup.id}"].original_data == {
        "label": "чашка кофе",
        "bbox_xyxy": [0.2, 0.25, 0.7, 0.8],
        "attributes": ["чашка"],
        "certainty": "visible",
    }

    # The request the model asked for, with its local IDs made canonical.
    asked = trip.component_requests.get(producer=Producer.L1)
    assert (asked.type, asked.role, asked.status, asked.revision.number) == (
        "V03",
        "detail",
        "candidate",
        1,
    )
    assert asked.subject_ref == asked.payload["subject_ref"] == f"object:{cup.id}"
    assert asked.payload["reference_asset_ids"] == [P01]
    assert (asked.scope_ref, asked.source_refs) == (P01, [P01])
    assert asked.description == "Чашка по фото"

    # The request for the photo itself, which the host makes.
    photo = kept.photo_request
    assert photo.pk == trip.component_requests.get(producer=Producer.HOST).pk
    assert (photo.type, photo.role, photo.status, photo.priority) == (
        "V01",
        "collection",
        "candidate",
        "normal",
    )
    assert photo.payload == {"asset_id": P01}
    assert (photo.subject_ref, photo.scope_ref, photo.source_refs) == (P01, P01, [P01])
    assert photo.description == DESCRIPTION and photo.visual_constraints == []

    assert result == {
        "operation": "l1",
        "asset_ref": P01,
        "analysis_id": str(kept.id),
        "reused": False,
        "local_ids": {
            "observation:ob1": f"observation:{seen.id}",
            "object:cup": f"object:{cup.id}",
            "request:r01": f"request:{asked.id}",
        },
    }
    assert DESCRIPTION not in json.dumps(result)  # the job keeps identifiers, no text


def test_what_the_model_is_asked_for_one_photo(two_photos, trip, private_media):
    gateway = Gateway(handoff.example("l1"))
    run(trip, gateway)
    (asked,) = gateway.asked
    # The prompt sent is the two copied files, one after the other, and that is all.
    files = (PROMPT_DIR / "common.md").read_bytes() + (PROMPT_DIR / "l1.md").read_bytes()
    assert asked.system.encode("utf-8") == files
    assert "identify persons by name" in asked.system and "Never infer feelings" in asked.system
    assert (asked.operation, asked.prompt_version, asked.selector) == ("l1", l1.PROMPT_VERSION, P01)
    proxy = LocalStorage(private_media).open(two_photos[0]["proxy_key"])
    with proxy as handle:
        data = handle.read()
    assert len(data) > 100 and asked.images == (Image(data=data, media_type="image/png"),)
    context = json.loads(asked.user)
    assert context["asset_id"] == P01 and context["language"] == "ru"
    assert context["dimensions_px"] == {"width": 640, "height": 480}
    assert context["metadata"] == {}
    assert [entry["type"] for entry in context["allowed_component_types"]] == list(l1.OFFERED_TYPES)
    assert gateway.schemas == ["l1"]


def test_the_proxy_is_what_is_sent_never_the_original(two_photos, trip, private_media):
    [first, _second] = two_photos
    original = LocalStorage(private_media).save(trip.id, "original", png(4000, 3000), "jpg")
    gateway = Gateway(handoff.example("l1"))
    run(trip, gateway)
    (asked,) = gateway.asked
    with LocalStorage(private_media).open(first["proxy_key"]) as handle:
        proxy = handle.read()
    with LocalStorage(private_media).open(original) as handle:
        assert handle.read() not in (proxy, asked.images[0].data)
    assert asked.images == (Image(data=proxy, media_type="image/png"),)
    assert l1_job.proxy_image(trip, first) == asked.images[0]


def test_a_proxy_key_of_another_trip_is_refused_before_anything_is_paid(
    world, trip, photos, private_media
):
    """The key of the proxy must lie under its own trip, as
    ``overlay.read_proxy`` checks of the same key: a key of another trip is
    refused before the storage is opened, and no call is made."""
    asset = one_photo(world, trip, photos, private_media)
    asset["proxy_key"] = key_of(uuid.uuid4(), "proxy", "png")
    gateway = Gateway(handoff.example("l1"))
    with pytest.raises(InvalidKey):
        run(trip, gateway)
    assert gateway.calls == 0
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.failure["exception"] == "InvalidKey"


def test_the_dimensions_sent_are_those_of_the_proxy_not_of_the_photo(
    world, trip, photos, private_media
):
    """A photo larger than the proxy bound is sent shrunk, and the context
    names the picture the model is shown: the proxy as it is. The size the
    asset row keeps is the size of the photo as it was taken, not of what was
    sent -- reporting it would tell the model the wrong picture."""
    handoff.context(world, trip)
    asset = photos.add(
        trip, "p01", root=private_media, data=png(1024, 512), width=4000, height=2000
    )
    gateway = Gateway(handoff.example("l1"))
    run(trip, gateway)
    (asked,) = gateway.asked
    assert json.loads(asked.user)["dimensions_px"] == {"width": 1024, "height": 512}
    with LocalStorage(private_media).open(asset["proxy_key"]) as handle:
        assert asked.images == (Image(data=handle.read(), media_type="image/png"),)


# --- The real road of the assets ----------------------------------------------------


def test_one_photo_end_to_end_through_a_real_asset(trip):
    """The real road, with nothing stood in for the photo: added through the
    services of PR-04 with real bytes, named by the reference of its
    ``Asset`` row, answered for by the application's resolver, its proxy read
    from the private storage by the key of the row -- and accepted into the
    revision the add made."""
    [photo] = add_photos(trip, Upload("wide.jpg", make_photos.fixture("wide.jpg")))
    asset_ref = photo["ref"]
    revision = trips_services.revision_in_force(trip).number
    gateway = Gateway(for_photo(handoff.example("l1"), asset_ref))
    result = run(trip, gateway, asset_ref=asset_ref, revision=revision)

    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    row = trips_services.assets_ready(trip).get(pk=photo["asset_id"])
    assert (kept.asset_ref, kept.status) == (asset_ref, ACCEPTED)
    assert (kept.content_hash, kept.revision.number) == (row.content_hash, revision)
    assert l1_job.proxy_image(trip, row) == gateway.asked[0].images[0]
    (asked,) = gateway.asked
    assert asked.images[0].media_type == "image/jpeg"
    # The context names the proxy as it was sent, shrunk to its bound; the
    # row keeps the size of the photo as it was taken, not of what was sent.
    assert json.loads(asked.user)["dimensions_px"] == {"width": 2048, "height": 512}
    assert (row.width, row.height) == (2400, 600)


def test_the_dimensions_are_read_from_the_header_of_the_proxy():
    """The size is read from the header, and a proxy stored on its side (an
    orientation of 5-8) is named turned, as the model is shown it; the
    picture is not decoded to be measured."""
    plain = l1_job.dimensions(Image(data=png(320, 240), media_type="image/png"))
    assert plain == (320, 240)
    on_its_side = l1_job.dimensions(
        Image(data=make_photos.oriented("JPEG", 6, (200, 100)), media_type="image/jpeg")
    )
    assert on_its_side == (100, 200)


def test_the_second_analysis_has_no_requests_and_still_the_photo_request(two_photos, trip):
    result = run(trip, Gateway(handoff.example("l1_second")), asset_ref=P02)
    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    assert kept.description == "У жаровни стоит продавец. Видна плоская лепёшка."
    assert kept.observations.count() == 1 and kept.object_candidates.count() == 1
    assert not trip.component_requests.filter(producer=Producer.L1).exists()
    assert kept.photo_request.type == "V01"
    assert kept.photo_request.payload == {"asset_id": P02}


def test_an_uncertain_object_that_cannot_be_located_is_kept_as_a_candidate(
    world, trip, photos, private_media
):
    """AC05, PE-01: an object the analysis could not locate is kept, without a
    box and marked uncertain; it is not dropped and no box is made up."""
    one_photo(world, trip, photos, private_media, "asset:pe01")
    result = run(trip, Gateway(case("pe-01.json")), asset_ref="asset:pe01")
    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    spoon = kept.object_candidates.get(label="ложка")
    assert (spoon.bbox_xmin, spoon.bbox_ymin, spoon.bbox_xmax, spoon.bbox_ymax) == (
        None,
        None,
        None,
        None,
    )
    assert (spoon.certainty, spoon.active) == ("uncertain", True)
    assert kept.observations.get(text__startswith="Рядом").certainty == "uncertain"
    assert kept.object_candidates.get(label="чашка").bbox_xmin == 0.3


@pytest.mark.parametrize("found", cases(), ids=lambda found: found["id"])
def test_the_accepted_outputs_of_the_cases_are_stored(world, trip, photos, private_media, found):
    one_photo(world, trip, photos, private_media, found["asset_id"])
    [name] = found["accepted"]
    output = case(name)
    result = run(trip, Gateway(output), asset_ref=found["asset_id"])
    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    assert kept.status == ACCEPTED and kept.description == output["description"]
    assert kept.observations.count() == len(output["observations"])
    assert kept.object_candidates.count() == len(output["objects"])
    asked = trip.component_requests.filter(producer=Producer.L1).order_by("type")
    assert [request.type for request in asked] == [item["type"] for item in output["requests"]]
    assert counts(trip)[5] == 0  # no failure was kept


def test_prose_that_names_a_person_or_a_feeling_is_stored_as_it_was_written(
    world, trip, photos, private_media
):
    """The prose rules of spec/03 (line 13) -- no name, no nationality, no
    relationship, no feeling -- live in the prompt that is sent and in the
    gates G1 and G4; no code judges what a description means (the fixtures
    mark this half of the cases ``semantic: not_run`` for live and human
    review). What the contract and the service validators accept, the host
    stores as it was written: the one structured gate it applies is
    ``identity_known`` on V05."""
    one_photo(world, trip, photos, private_media)
    output = handoff.example("l1")
    output["description"] = "Молодой человек из России радуется: рядом стоит его брат."
    output["observations"][0]["text"] = "Человек выглядит довольным."
    assert l1.output_problems(output, asset_ref=P01) == []
    result = run(trip, Gateway(output))
    kept = PhotoAnalysis.objects.get(pk=result["analysis_id"])
    assert kept.description == "Молодой человек из России радуется: рядом стоит его брат."
    assert kept.observations.get().text == "Человек выглядит довольным."


# --- What is refused, and that nothing is stored then ---------------------------


def inverted(response):
    response["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]


def out_of_range(response):
    response["objects"][0]["bbox_xyxy"] = [0.2, 0.25, 0.7, 1.5]


def another_photo(response):
    response["asset_id"] = P02


def unknown_object(response):
    response["requests"][0]["subject_ref"] = "object:ghost"


def control_character(response):
    response["observations"][0]["text"] = "Чашка\x0b стоит на столе"


REFUSED = [
    pytest.param(mutated(inverted), ("$.objects[0].bbox_xyxy", "bbox"), id="N01-inverted-box"),
    pytest.param(mutated(out_of_range), ("$.objects[0].bbox_xyxy", "bbox"), id="out-of-range-box"),
    pytest.param(mutated(another_photo), ("$.asset_id", "asset"), id="wrong-asset-id"),
    pytest.param(mutated(unknown_object), ("$.requests[0].subject_ref", "ref"), id="unknown-ref"),
    pytest.param(
        mutated(control_character),
        ("$.observations[0].text", "text"),
        id="control-character",
    ),
    pytest.param(
        b'{"asset_id": "asset:p01", "description": "trunc',
        None,
        id="truncated-json",
    ),
    pytest.param(
        b'{"asset_id": "asset:p01", "objects": [{"bbox_xyxy": [NaN, 0, 1, 1]}]}',
        None,
        id="nan-in-json",
    ),
]


@pytest.mark.parametrize(("output", "refused"), REFUSED)
def test_a_refused_output_is_rejected_and_nothing_is_stored(two_photos, trip, output, refused):
    """AC04, AC05: a fake box, a wrong asset ID, invalid JSON or an unknown
    reference fail safely: the whole output is refused, a failure is kept for
    the photo, and no record of the analysis exists."""
    gateway = Gateway(output)
    with pytest.raises((ApiError, NotAnObject)) as caught:
        run(trip, gateway)
    assert gateway.calls == 1
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.description == "" and kept.model_call_id is None
    assert kept.asset_ref == P01 and kept.model_id == MODEL
    assert kept.prompt_version == l1.PROMPT_VERSION
    if refused is None:
        assert isinstance(caught.value, NotAnObject)
        assert kept.failure == {
            "code": "invalid_output",
            "message": "The output is not one JSON object.",
            "problems": [problem.as_json() for problem in caught.value.problems],
        }
    else:
        error = caught.value
        assert (error.code, error.status) == ("invalid_contract", 422)
        assert kept.failure["code"] == "invalid_contract"
        assert refused in codes(kept.failure["problems"])
        assert kept.input_hash == l1.input_hash(gateway.asked[0])
        assert counts(trip) == (0, 0, 0, 0, 0, 1)


def test_a_refused_output_keeps_nothing_of_the_photo(two_photos, trip):
    """The kept failure names where the output was wrong, never the output."""
    with pytest.raises(ApiError):
        run(trip, Gateway(mutated(inverted)))
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    assert kept.failure == {
        "code": "invalid_contract",
        "message": "The output does not satisfy the contract.",
        "problems": [
            {
                "path": "$.objects[0].bbox_xyxy",
                "code": "bbox",
                "message": "xmin must be smaller than xmax (xmin 0.8, xmax 0.1)",
            }
        ],
    }
    assert DESCRIPTION not in json.dumps(kept.failure)


# --- Nothing is paid for a result that could not be written ----------------------


def accept_directly(trip, response, asset_ref=P01):
    """``knowledge.analysis.accept`` as the job calls it, without the job."""
    return analysis.accept(
        trip,
        response,
        asset_ref=asset_ref,
        content_hash="a" * 64,
        model_call_id=uuid.uuid4(),
        model_id=MODEL,
        prompt_version=l1.PROMPT_VERSION,
        config_version=l1.config_version(MODEL),
        input_hash="d" * 64,
    )


def test_the_service_does_not_trust_a_caller_to_have_validated_the_output(world, trip):
    handoff.context(world, trip)
    with pytest.raises(ApiError) as caught:
        accept_directly(trip, mutated(inverted))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert ("$.objects[0].bbox_xyxy", "bbox") in codes(caught.value.details["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_the_service_refuses_a_photo_that_is_not_of_the_trip(world, trip):
    handoff.context(world, trip)
    with pytest.raises(ApiError) as caught:
        accept_directly(trip, handoff.example("l1"), asset_ref="asset:nobody")
    found = {
        (problem["path"], problem["code"]): problem["message"]
        for problem in caught.value.details["problems"]
    }
    assert found["$.asset_id", "ref"] == "asset:nobody is not a record of this trip"
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_a_second_run_for_the_same_photo_and_prompt_version_makes_no_call_and_no_second_record(
    two_photos, trip
):
    """AC04: a duplicate delivery does not create a duplicate accepted output."""
    gateway = Gateway(handoff.example("l1"))
    first = run(trip, gateway)
    before = counts(trip)
    second = run(trip, gateway)
    assert gateway.calls == 1
    assert second["analysis_id"] == first["analysis_id"]
    assert (first["reused"], second["reused"]) == (False, True)
    assert second["local_ids"] == {}
    assert counts(trip) == before == (1, 1, 2, 2, 1, 0)
    assert trip.component_requests.filter(type="V01").count() == 1


def test_an_analysis_of_an_earlier_revision_counts_for_a_later_one(two_photos, trip):
    """A photo that did not change is not analysed again when the trip moves
    on (spec/01): the analysis of the first revision is the one in force."""
    gateway = Gateway(handoff.example("l1"))
    first = run(trip, gateway)
    number = move_on(trip)
    again = run(trip, gateway, revision=number)
    assert gateway.calls == 1 and again["analysis_id"] == first["analysis_id"]
    assert PhotoAnalysis.objects.get(pk=first["analysis_id"]).revision.number == 1


def test_under_new_versions_the_photo_is_analysed_again_and_supersedes_the_earlier_one(
    two_photos, trip, monkeypatch
):
    """A correction is a new record: another prompt version analyses the photo
    again, each generation makes the request for the photo with its own
    description, and the earlier generation stops being in force in the
    transaction that writes the new one. Exactly one generation answers for
    the photo -- the one the versions in force select; the rows of both stay
    (written once)."""
    real_prompt = l1.PROMPT_VERSION
    first = run(trip, Gateway(handoff.example("l1")))
    monkeypatch.setattr(l1, "PROMPT_VERSION", "f" * 64)
    other_description = handoff.example("l1")
    other_description["description"] = "На столе чашка, и рядом лежит ложка."
    second = run(trip, Gateway(other_description))
    assert first["analysis_id"] != second["analysis_id"] and second["reused"] is False
    assert [row.prompt_version for row in PhotoAnalysis.objects.order_by("created_at")] == [
        real_prompt,
        "f" * 64,
    ]
    # Every generation makes the request for the photo itself, carrying the
    # description of its own analysis -- the one in force always has a
    # request that says what its generation saw; the older one is left for
    # the lifecycle to end (PR-19).
    mine = trip.component_requests.filter(type="V01").order_by("created_at")
    assert [request.description for request in mine] == [
        DESCRIPTION,
        "На столе чашка, и рядом лежит ложка.",
    ]
    new = PhotoAnalysis.objects.get(pk=second["analysis_id"])
    assert new.photo_request.description == "На столе чашка, и рядом лежит ложка."
    old = PhotoAnalysis.objects.get(pk=first["analysis_id"])
    assert old.photo_request.description == DESCRIPTION

    # Both generations are on record; only the newer one is in force.
    old = PhotoAnalysis.objects.get(pk=first["analysis_id"])
    new = PhotoAnalysis.objects.get(pk=second["analysis_id"])
    assert [kept.active for kept in old.observations.all()] == [False]
    assert [kept.active for kept in old.object_candidates.all()] == [False]
    assert [kept.active for kept in new.observations.all()] == [True]
    assert [kept.active for kept in new.object_candidates.all()] == [True]
    assert (
        trip.observation_set.count(),
        trip.observation_set.filter(active=True).count(),
    ) == (2, 1)
    superseded = core_refs.resolve(
        trip.id, knowledge_refs.observation_ref(old.observations.get()), revision=1
    )
    assert superseded.verdict is Verdict.INACTIVE
    standing = core_refs.resolve(
        trip.id, knowledge_refs.observation_ref(new.observations.get()), revision=1
    )
    assert standing.verdict is Verdict.RESOLVED and standing.ok

    # What the later roles and the barrier read: the generation the versions
    # select alone.
    in_force = analysis.accepted_in_force(trip, l1.Versions.current(MODEL))
    assert list(in_force) == [P01] and in_force[P01].pk == new.pk
    found = analysis.coverage(trip, l1.Versions.current(MODEL))
    assert [state.status for state in found.states] == [ACCEPTED, "pending"]
    # The reuse key still answers for the photo: another run asks nothing.
    again = run(trip, Gateway())
    assert again["analysis_id"] == str(new.pk) and again["reused"] is True


def test_when_an_earlier_version_comes_back_its_generation_is_in_force_again(
    two_photos, trip, monkeypatch
):
    """Analysed under prompt A, then under prompt B, then A is deployed again:
    every photo now hits the reuse key of A -- and the generation A selected
    comes back into force, its records active, the generation B's out of
    force. Whichever version is back, exactly one generation answers for the
    photo, and no photo but this one is touched."""
    real_prompt = l1.PROMPT_VERSION
    first = run(trip, Gateway(handoff.example("l1")))
    run(trip, Gateway(handoff.example("l1_second")), asset_ref=P02)
    monkeypatch.setattr(l1, "PROMPT_VERSION", "b" * 64)
    second = run(trip, Gateway(handoff.example("l1")))
    monkeypatch.setattr(l1, "PROMPT_VERSION", real_prompt)

    again = run(trip, Gateway())  # any call would fail the test
    assert again["analysis_id"] == first["analysis_id"] and again["reused"] is True

    a1 = PhotoAnalysis.objects.get(pk=first["analysis_id"])
    b1 = PhotoAnalysis.objects.get(pk=second["analysis_id"])
    assert [kept.active for kept in a1.observations.all()] == [True]
    assert [kept.active for kept in a1.object_candidates.all()] == [True]
    assert [kept.active for kept in b1.observations.all()] == [False]
    assert [kept.active for kept in b1.object_candidates.all()] == [False]
    standing = core_refs.resolve(
        trip.id, knowledge_refs.observation_ref(a1.observations.get()), revision=1
    )
    assert standing.verdict is Verdict.RESOLVED and standing.ok
    superseded = core_refs.resolve(
        trip.id, knowledge_refs.observation_ref(b1.observations.get()), revision=1
    )
    assert superseded.verdict is Verdict.INACTIVE
    # What the overlay of the analysis in force draws: its own box.
    assert [candidate.label for candidate in overlay.boxes_of(a1)] == ["чашка кофе"]
    # The photo next to it is untouched by the switch back.
    other = PhotoAnalysis.objects.get(asset_ref=P02)
    assert [kept.active for kept in other.observations.all()] == [True]
    assert [kept.active for kept in other.object_candidates.all()] == [True]


def test_the_database_refuses_a_second_accepted_analysis_for_the_same_photo_and_versions(
    two_photos, trip
):
    run(trip, Gateway(handoff.example("l1")))
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        PhotoAnalysis.objects.create(
            trip=trip,
            revision=kept.revision,
            asset_ref=P01,
            content_hash=kept.content_hash,
            status=ACCEPTED,
            description="Другое",
            model_call_id=uuid.uuid4(),
            model_id=MODEL,
            prompt_version=kept.prompt_version,
            config_version=kept.config_version,
            input_hash="e" * 64,
        )
    assert counts(trip) == (1, 1, 2, 2, 1, 0)


def test_a_result_made_for_a_revision_that_moved_on_is_discarded(
    world, trip, photos, private_media
):
    """The person changed the trip while the model was working: the answer is
    not stored, not even as a failure, and the error says which revision is in
    force."""
    one_photo(world, trip, photos, private_media)

    def edit_meanwhile(prompt):
        move_on(trip)
        return handoff.example("l1")

    gateway = Gateway(edit_meanwhile)
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "conflict",
        409,
        False,
    )
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert gateway.calls == 1  # the call was made; its result is thrown away
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_a_failure_of_a_revision_that_moved_on_is_kept_for_no_revision(
    world, trip, photos, private_media
):
    one_photo(world, trip, photos, private_media)

    def broken_meanwhile(prompt):
        move_on(trip)
        return '{"asset_id": "asset:p01", "description": "Чашка'

    with pytest.raises(NotAnObject):
        run(trip, Gateway(broken_meanwhile))
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_a_job_made_for_a_revision_that_is_not_in_force_makes_no_call(two_photos, trip):
    gateway = Gateway(handoff.example("l1"))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, revision=2)
    assert (caught.value.code, caught.value.details) == (
        "conflict",
        {"revision": 1, "expected_revision": 2},
    )
    assert gateway.calls == 0 and PhotoAnalysis.objects.count() == 0


class MovesRevision(Scripted):
    """A scripted transport that moves the trip on while it serves its
    answer: the revision the job was made for is no longer in force by the
    time the call's repair is prepared."""

    def __init__(self, *script, trip):
        super().__init__(*script)
        self._trip = trip

    def complete(self, request):
        move_on(self._trip)
        return super().complete(request)


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b")
def test_the_l1_call_is_asked_in_the_json_output_format_on_every_attempt(two_photos, trip):
    """(ruling L1 of the live probe of 2026-12-09) The provider answers bare
    JSON only when the request carries the JSON output format; without it the
    answer comes back inside a Markdown fence, the parser refuses it, and
    every paid attempt is spent for nothing. The handler asks the logical call
    inside the gateway's own frame, so the first attempt AND the repair carry
    the format -- it is part of what the logical call is."""
    script = Scripted(answer(NOT_JSON), answer(L1_TEXT, usage=Usage(2270, 500)))
    handler = l1_job.make_handler(make_completer(transport=script))
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P01},
        max_attempts=3,
    )
    result = handler(job)

    assert result["reused"] is False
    assert len(script.requests) == 2  # the call and its one repair
    asked = {"type": "json_object"}
    assert script.requests[0].response_format == asked
    assert script.requests[1].response_format == asked
    assert PhotoAnalysis.objects.get(trip=trip).status == ACCEPTED


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b")
def test_a_redelivery_after_a_crash_between_the_call_and_the_commit_asks_once(
    two_photos, trip, monkeypatch
):
    """(M6 of the live probe of 2026-12-09) The handler checkpoints the
    completer's accepted answer before it commits it. A worker that dies in
    between -- here the writer is made to raise once, past the checkpoint --
    leaves the job running on a lease that runs out; the reconciler queues it
    again and the message reaches a worker: the redelivery commits the kept
    answer. The transport is asked once and only once, and no accepted key is
    left for a person to free with budget_accept."""
    from travelbook.jobs import reconcile
    from travelbook.jobs import registry as job_registry

    script = Scripted(answer(L1_TEXT, usage=Usage(2270, 500)))
    monkeypatch.setattr(
        job_registry, "_handlers", {"l1": l1_job.make_handler(make_completer(transport=script))}
    )
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P01},
        max_attempts=3,
    )

    real_accept = analysis.accept

    def crash(*args, **kwargs):
        raise KeyboardInterrupt  # the worker died between the call and the commit

    monkeypatch.setattr(analysis, "accept", crash)
    with pytest.raises(KeyboardInterrupt):
        runner.execute(str(job.pk))
    assert len(script.requests) == 1
    assert PhotoAnalysis.objects.count() == 0

    # The lease ran out; the reconciler gives the job to a worker again. Here
    # the message is delivered eagerly, in this process.
    monkeypatch.setattr(analysis, "accept", real_accept)
    moment = timezone.now() + timedelta(seconds=settings.JOBS_LEASE_SECONDS + 1)
    assert reconcile.reconcile(now=moment)["requeued"] == 1

    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.attempts) == (Status.SUCCEEDED, 2)
    assert len(script.requests) == 1  # the model was asked once, and only once
    assert PhotoAnalysis.objects.get(trip=trip).status == ACCEPTED


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=MODEL)
@pytest.mark.parametrize(
    "binding",
    ["asset_ref", "input_hash", "model_id", "prompt_version", "config_version"],
)
def test_a_checkpoint_of_another_photo_input_model_prompt_or_config_is_not_kept(trip, binding):
    """(M6) The checkpoint answers for one photo, one input, one model, one
    prompt version and one config version: a recorded answer whose binding
    differs is not kept -- the photo is analysed again. One test per
    binding, so deleting any one comparison turns exactly its test red."""
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P01},
        max_attempts=3,
    )
    versions = l1.Versions.current(None)
    recorded = {
        "asset_ref": P01,
        "input_hash": "a" * 64,
        "model_call_id": "11111111-1111-4111-8111-111111111111",
        "model_id": versions.model_id,
        "prompt_version": versions.prompt_version,
        "config_version": versions.config_version,
        "answer": {"asset_id": P01},
    }
    other = {
        "asset_ref": P02,
        "input_hash": "b" * 64,
        "model_id": "another:model@1",
        "prompt_version": "c" * 64,
        "config_version": "d" * 64,
    }[binding]
    job.result = {l1_job.ANSWER_KEY: {**recorded, binding: other}}
    job.save(update_fields=["result"])
    assert l1_job._checkpointed_answer(job, P01, "a" * 64, versions) is None


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b")
def test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt(two_photos, trip):
    """The ``still_held`` the handler hands the real completer of the gateway
    is the runner's own read, run before every paid attempt -- the repair
    included. The first answer is refused (it analyses p01, the job names
    p02); while the repair is prepared the revision moves on: the repair
    asks nothing -- one request, one row of the call, 409, and nothing kept
    for the photo."""
    transport = MovesRevision(answer(L1_TEXT, usage=Usage(100, 20)), trip=trip)
    handler = l1_job.make_handler(make_completer(transport=transport))
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P02},
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert len(transport.requests) == 1
    assert ModelCall.objects.count() == 1
    assert PhotoAnalysis.objects.count() == 0


def test_a_deleted_trip_takes_no_result(world, trip, photos, private_media):
    one_photo(world, trip, photos, private_media)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    gateway = Gateway(handoff.example("l1"))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert caught.value.status == 409 and gateway.calls == 0
    assert PhotoAnalysis.objects.count() == 0


def test_a_photo_that_is_no_longer_active_is_not_analysed(two_photos, trip, photos):
    photos.remove(trip, two_photos[0])
    gateway = Gateway(handoff.example("l1"))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    # The details say which photo and why: the runner tells a removed photo
    # from one that is not ready yet, and both from a stale revision.
    assert caught.value.details == {"asset_ref": P01, "reason": "removed"}
    assert gateway.calls == 0 and counts(trip) == (0, 0, 0, 0, 0, 0)


def test_a_photo_that_is_not_ready_yet_is_refused_as_waiting_not_removed(trip, monkeypatch):
    """A photo still being normalised (PR-05's in-between state, simulated
    here at the one seam the analysis reads) is not the analysis's to do: the
    handler refuses it before anything is paid, and the 409 says the photo
    waits -- not that it was removed."""
    [photo] = add_photos(trip, Upload("landscape.jpg", make_photos.fixture("landscape.jpg")))
    monkeypatch.setattr(
        trips_services, "assets_ready", lambda trip: trips_services.Asset.objects.none()
    )
    gateway = Gateway()
    revision = trips_services.revision_in_force(trip).number
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, asset_ref=photo["ref"], revision=revision)
    assert gateway.calls == 0
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"asset_ref": photo["ref"], "reason": "not_ready"}
    assert PhotoAnalysis.objects.count() == 0


@pytest.mark.parametrize("payload", [{}, {"asset_ref": "object:cup"}, {"asset_ref": "p01"}])
def test_a_job_that_names_no_photo_is_a_mistake_of_the_caller(two_photos, trip, payload):
    handler = l1_job.make_handler(Gateway(), model_id=MODEL)
    job = SimpleNamespace(id=uuid.uuid4(), trip=trip, revision=1, payload=payload, attempts=1)
    with pytest.raises(ValueError, match="asset_ref"):
        handler(job)
    assert PhotoAnalysis.objects.count() == 0


@override_settings(RUNWARE_MODEL_L1="  ")
def test_without_a_model_configured_the_handlers_are_refused_when_they_are_made(trip):
    """A blank ``RUNWARE_MODEL_L1`` used to be an unhandled ``ValueError`` at
    the first job, with nothing kept to say why -- and a failed attempt could
    not honestly name a model that was never configured. The handler makers
    resolve the setting when they are made, where the runner registers the
    handlers: the deployment is refused at start, before any job."""
    gateway = Gateway()
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L1"):
        l1_job.make_handler(gateway)
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L1"):
        l1_job.make_barrier_handler()
    assert gateway.calls == 0
    assert PhotoAnalysis.objects.count() == 0


def test_a_blank_model_id_is_refused_when_the_maker_is_made(trip):
    """An explicitly blank id is no model: the maker refuses it when it is
    made, so the job is never run, nothing is paid and nothing is kept."""
    [photo] = add_photos(trip, Upload("landscape.jpg", make_photos.fixture("landscape.jpg")))
    gateway = Gateway(for_photo(handoff.example("l1"), photo["ref"]))
    with pytest.raises(ValueError, match="blank"):
        l1_job.make_handler(gateway, model_id="")
    with pytest.raises(ValueError, match="blank"):
        l1_job.make_barrier_handler(model_id="   ")
    assert gateway.calls == 0
    assert PhotoAnalysis.objects.count() == 0


@override_settings(LLM_MODE="offline")
def test_the_handlers_are_registered_at_the_worker_start(monkeypatch):
    """The worker's start registers both makers: with the setting configured,
    both operations have their handler; a blank setting ends the START with
    the ValueError — never a per-job retry of a start-up mistake. This is the
    offline half: the mode is pinned and asserted, and the completer exists
    when the start ends (the live half is resolved at the first job -- the
    tests below)."""
    from django.conf import settings as real_settings

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    assert runtime.mode() == "offline"

    # The start that ran when the application was set up.
    assert job_registry.handler_for("l1") is not None
    assert job_registry.handler_for("l1_barrier") is not None

    # A start of its own, on a cleared registry.
    monkeypatch.setattr(job_registry, "_handlers", {})
    l1_job.register()
    assert sorted(job_registry.registered()) == ["l1", "l1_barrier"]

    monkeypatch.setattr(real_settings, "RUNWARE_MODEL_L1", "")
    monkeypatch.setattr(job_registry, "_handlers", {})
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L1"):
        l1_job.register()
    assert job_registry.registered() == ()


@override_settings(LLM_MODE="live")
def test_in_live_mode_the_start_registers_both_without_asking_for_the_completer(
    monkeypatch,
):
    """Live, the completer of the mode does not exist before PR-07's budget
    guard: ``register`` hands the handlers one that is resolved when the
    first job asks for it. The start itself asks nothing of the gateway, and
    both operations are registered."""
    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    def refuse(*args, **kwargs):
        raise AssertionError("default_completer was called while registering")

    monkeypatch.setattr(runtime, "default_completer", refuse)
    monkeypatch.setattr(job_registry, "_handlers", {})
    l1_job.register()
    assert sorted(job_registry.registered()) == ["l1", "l1_barrier"]


@override_settings(
    LLM_MODE="live", MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b"
)
def test_a_call_the_budget_refuses_pauses_the_job_and_is_no_failure_of_the_photo(
    two_photos, trip, monkeypatch
):
    """(item e of ADR-0037, closed on PR-07's final base) A call the budget
    guard refuses was never made: the guard refuses the reservation before
    the transport is asked, at the known cost of 0. The error goes on to the
    runner, which pauses the job and keeps the gateway's sentence for the
    person -- and the photo keeps no failed analysis row for a call that
    never ran. The runner asks a paused job again only when a person resumes
    it, so the refusal costs no second call."""
    from travelbook.jobs import registry as job_registry

    never_asked = Scripted()  # asked, it would fail loudly: the guard refuses first
    handler = l1_job.make_handler(
        make_completer(
            transport=never_asked,
            guard=budget.BudgetGuard(
                caps=budget.Caps(
                    project_usd=None,  # start-up refuses a live process without one
                    development_usd=None,
                    max_calls=None,
                    max_tokens=None,
                    stage_usd=None,
                )
            ),
        )
    )
    monkeypatch.setattr(job_registry, "_handlers", {"l1": handler})
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P01},
        max_attempts=3,
    )
    assert runner.execute(str(job.pk)) == Status.PAUSED

    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.retryable, row.attempts) == (Status.PAUSED, False, 1)
    assert (row.error, row.error_code, row.finished_at) == ("", "", None)
    assert row.reason == (
        "Live model calls are blocked: no project budget is configured, so the call was not made."
    )
    # No failed analysis row: the refusal is not a failure of the photo.
    assert PhotoAnalysis.objects.filter(trip=trip).count() == 0
    # The refused call is a record, not an attempt: one row, never started,
    # at the known cost of 0 -- and the transport holds no request.
    [call] = ModelCall.objects.all()
    assert (call.status, call.error_category, call.started_at) == ("failed", "budget", None)
    assert call.actual_cost_usd == 0
    assert never_asked.requests == []
    # Nothing asks a paused job again on its own.
    assert runner.execute(str(job.pk)) is None
    assert ModelCall.objects.count() == 1


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b")
def test_a_refusal_that_is_not_a_budget_refusal_still_fails_the_photo(
    two_photos, trip, monkeypatch
):
    """Every other refusal of the gateway is kept as it was: the failed row
    of the photo says why -- the offline adapter without a recorded answer
    here -- and the runner fails the job once, not to be asked again on its
    own."""
    from travelbook.jobs import registry as job_registry

    handler = l1_job.make_handler(make_completer())  # the offline adapter, no fixtures
    monkeypatch.setattr(job_registry, "_handlers", {"l1": handler})
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l1",
        input_hash="0" * 64,
        payload={"asset_ref": P01},
        max_attempts=3,
    )
    assert runner.execute(str(job.pk)) == Status.FAILED

    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.retryable, row.attempts) == (Status.FAILED, False, 1)
    assert row.error_code == "no_fixture"
    [kept] = PhotoAnalysis.objects.filter(trip=trip, status=FAILED)
    assert kept.failure["code"] == "no_fixture"
    [call] = ModelCall.objects.all()
    assert (call.status, call.error_category) == ("failed", "no_fixture")
    assert runner.execute(str(job.pk)) is None  # failed once; nothing asks it again


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b")
def test_a_wait_of_the_gateway_is_no_failure_of_the_photo_and_costs_no_attempt(
    two_photos, trip, monkeypatch
):
    """(V7, checked against the handler) The gateway had no place for the
    call: nothing was written, nothing was asked, nothing was reserved. The
    runner counts a wait, not an attempt, and asks the job again at the wait
    it names -- so the photo keeps no failed analysis row for it, and no row
    of a call exists."""
    from travelbook.gateway import limiter
    from travelbook.jobs import registry as job_registry

    never_asked = Scripted()  # asked, it would fail loudly: no place, no call
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with gate.place("vision", seconds=30):  # the one place of the kind is taken
        handler = l1_job.make_handler(make_completer(transport=never_asked, limiter=gate))
        monkeypatch.setattr(job_registry, "_handlers", {"l1": handler})
        job = Job.objects.create(
            trip=trip,
            revision=1,
            operation="l1",
            input_hash="0" * 64,
            payload={"asset_ref": P01},
            max_attempts=3,
        )
        assert runner.execute(str(job.pk)) == Status.FAILED

        row = Job.objects.get(pk=job.pk)
        # The wait costs no attempt: the count the claim made stands, and the
        # wait is counted on the job.
        assert (row.status, row.attempts, row.waits, row.retryable) == (
            Status.FAILED,
            1,
            1,
            True,
        )
        assert row.error_code == "busy"
        assert PhotoAnalysis.objects.filter(trip=trip).count() == 0
        assert ModelCall.objects.count() == 0
        assert never_asked.requests == []


@override_settings(LLM_MODE="live")
def test_in_live_mode_a_blank_setting_ends_the_start_with_nothing_registered(
    monkeypatch,
):
    """A blank ``RUNWARE_MODEL_L1`` ends the start in live mode too: the
    barrier handler is made first and its maker refuses, so no operation is
    left registered."""
    from django.conf import settings as real_settings

    from travelbook.jobs import registry as job_registry

    monkeypatch.setattr(real_settings, "RUNWARE_MODEL_L1", "")
    monkeypatch.setattr(job_registry, "_handlers", {})
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L1"):
        l1_job.register()
    assert job_registry.registered() == ()


# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_CREDENTIAL = "stand-in-" + "x" * 24

# A live configuration a start accepts: the synthetic snapshot, a model for
# every role, the credential and the caps of a paid mode outside production.
# ``tests.test_gateway_config`` proves the same values pass ``problems``.
LIVE_START = {
    "LLM_MODE": "live",
    "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
    "MODEL_CONFIG_PATH": SNAPSHOT,
    "RUNWARE_BASE_URL": "https://api.runware.ai/v1",
    "RUNWARE_MODEL_L1": "google:gemma@4-31b",
    "RUNWARE_MODEL_L2": "deepseek:v4@flash",
    "RUNWARE_MODEL_L3": "deepseek:v4@flash",
    "RUNWARE_MODEL_L4": "deepseek:v4@flash",
    "RUNWARE_MODEL_L5": "deepseek:v4@flash",
    "RUNWARE_ART_SIMPLE_MODEL": "runware:400@4",
    "RUNWARE_ART_COMPLEX_MODEL": "alibaba:qwen-image@2.1-turbo",
    "PROJECT_BUDGET_USD": Decimal("1.00"),
    "DEV_TOTAL_BUDGET_USD": Decimal("5.00"),
    "DEV_STAGE_BUDGETS_PATH": None,
}


def test_in_live_mode_the_start_refuses_before_any_handler_is_registered(monkeypatch, tmp_path):
    """(K6) Everything the first resolution of a live completer reads -- the
    mode, the credential, the snapshot and its models, the caps the budget
    guard is made with -- the start validates first, at its own gates and in
    this order: ``validate_settings`` (raised by ``travelbook.apps`` before
    any app's ``ready``), ``config.verify`` and ``budget.read_caps`` (raised
    by the gateway's ``ready``). A configuration broken at any of them ends
    the process here, before the knowledge app's ``ready`` ever registers a
    handler: no job of a started process can meet the refusal. The live
    configuration is set with ``monkeypatch`` alone: a setting a test breaks
    with one hand is undone by the same hand, and nothing of it outlives the
    test."""
    from django.apps import apps
    from django.conf import settings as django_settings
    from django.core.exceptions import ImproperlyConfigured

    from travelbook.core.config import validate_settings
    from travelbook.gateway import config as gateway_config

    for name, value in LIVE_START.items():
        monkeypatch.setattr(django_settings, name, value, raising=False)

    travelbook_apps = apps.get_app_config("travelbook")
    gateway_apps = apps.get_app_config("gateway")

    # The credential missing: the first gate refuses the process.
    monkeypatch.setattr(django_settings, "RUNWARE_API_KEY", "")
    with pytest.raises(ImproperlyConfigured, match="RUNWARE_API_KEY"):
        travelbook_apps.ready()

    # The caps unreadable: the first gate passes, the second refuses.
    monkeypatch.setattr(django_settings, "RUNWARE_API_KEY", LIVE_START["RUNWARE_API_KEY"])
    assert validate_settings(django_settings) == []
    monkeypatch.setattr(
        django_settings, "DEV_STAGE_BUDGETS_PATH", str(tmp_path / "nowhere" / "caps.json")
    )
    with pytest.raises(gateway_config.ConfigError, match="DEV_STAGE_BUDGETS_PATH"):
        gateway_apps.ready()

    # The snapshot gone: again the second gate, before any handler exists.
    monkeypatch.setattr(django_settings, "DEV_STAGE_BUDGETS_PATH", None)
    monkeypatch.setattr(django_settings, "MODEL_CONFIG_PATH", tmp_path / "missing" / "models.json")
    with pytest.raises(ImproperlyConfigured, match="MODEL_CONFIG_PATH"):
        gateway_apps.ready()

    # The configuration the gates accepted: the start completes and the two
    # handlers of L1 are the ones registered.
    monkeypatch.setattr(django_settings, "MODEL_CONFIG_PATH", SNAPSHOT)
    gateway_apps.ready()
    from travelbook.jobs import registry as job_registry

    monkeypatch.setattr(job_registry, "_handlers", {})
    l1_job.register()
    assert sorted(job_registry.registered()) == ["l1", "l1_barrier"]


@override_settings(**LIVE_START)
def test_in_live_mode_the_first_resolution_of_a_started_process_raises_nothing(
    monkeypatch,
):
    """(K6, the other half) The completer is resolved when the first job asks
    for it. On a configuration the start accepted, that resolution raises
    nothing: the completer the job gets is the live one of the settings, with
    the budget guard of PR-07 in front of it and a place of the limiter
    around every attempt. No HTTP client is made for the proof -- stand-ins
    stand where the SDK's client would, and nothing is asked of anyone."""
    from travelbook.gateway import transport

    made = []

    class StandInClient:
        def __init__(self, **fields):
            made.append(fields)

    monkeypatch.setattr(transport, "OpenAI", StandInClient)
    monkeypatch.setattr(transport, "DefaultHttpxClient", lambda **fields: object())

    from travelbook.gateway import budget, runtime

    completer = runtime.default_completer()

    assert isinstance(completer.transport, transport.RunwareTransport)
    assert isinstance(completer.guard, budget.BudgetGuard)
    assert completer.limiter is not None
    assert made and made[0]["api_key"] == LIVE_START["RUNWARE_API_KEY"]


class Recording:
    """A completer that writes down what a handler hands it, and answers as
    the gateway would (M1): one JSON object, accepted by nothing here -- the
    validator is the handler's own business."""

    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.calls.append(
            {
                "trip": trip,
                "job": job,
                "schema": schema,
                "validate": validate,
                "still_held": still_held,
            }
        )
        # The answer names the photo the job was made for: the writer refuses
        # an analysis of another photo, as it refuses any other output.
        output = for_photo(handoff.example("l1"), job.payload["asset_ref"])
        return Answer(
            data=output,
            model_call_id=uuid.uuid4(),
            usage={"input_tokens": 1000, "output_tokens": 100},
            cost_usd=None,
        )


@override_settings(
    LLM_MODE="live", MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1="google:gemma@4-31b"
)
def test_in_live_mode_one_job_runs_through_register_and_the_runner(
    two_photos, world, trip, photos, private_media, monkeypatch
):
    """(M1 of the seventh review) The paid path of live mode, end to end: the
    start registers the handlers with a lazy completer, the first job resolves
    ``runtime.default_completer()`` -- stood in for here -- and the handler
    hands it ``trip``, ``job``, ``schema``, ``validate`` and ``still_held``.
    A second job resolves nothing new (what resolved is kept); a resolution
    that raises is not kept, and the next job asks again."""
    from travelbook.gateway import config, runtime
    from travelbook.jobs import registry as job_registry

    recording = Recording()
    resolutions: list[int] = []

    def completer_of_mode():
        resolutions.append(1)
        return recording

    monkeypatch.setattr(runtime, "default_completer", completer_of_mode)
    monkeypatch.setattr(job_registry, "_handlers", {})
    l1_job.register()

    def a_job(asset_ref: str, number: int) -> Job:
        return Job.objects.create(
            trip=trip,
            revision=1,
            operation="l1",
            # One logical call a job: the hash names the input, and a test
            # makes several jobs of one trip -- each names its own.
            input_hash=f"{number:064x}",
            payload={"asset_ref": asset_ref},
            max_attempts=3,
        )

    first = a_job(P01, 1)
    assert runner.execute(str(first.pk)) == Status.SUCCEEDED

    [call] = recording.calls
    assert call["trip"].pk == trip.pk
    assert call["job"].pk == first.pk and call["job"].attempts == 1
    assert call["schema"] == l1.SCHEMA
    assert callable(call["validate"])
    assert callable(call["still_held"])
    # The lease recheck applies only within the admission window. After
    # completion, read the released job to check revision and photo identity
    # without presenting the worker's former lease as a live acquisition.
    call["still_held"](Job.objects.get(pk=call["job"].pk))

    # What resolved once is kept: the second job asks for no new completer.
    second = a_job(P02, 2)
    assert runner.execute(str(second.pk)) == Status.SUCCEEDED
    assert [call["job"].pk for call in recording.calls] == [first.pk, second.pk]
    assert resolutions == [1]

    # A resolution that raises is not kept: the next call of the same lazy
    # completer resolves again. The completer is kept once it resolved, so
    # the raising one is met on a fresh registration -- the start a fresh
    # worker makes.
    monkeypatch.setattr(job_registry, "_handlers", {})
    l1_job.register()
    resolutions.clear()
    broken = [True]

    def broken_then_fixed():
        resolutions.append(1)
        if broken[0]:
            broken[0] = False
            raise config.ConfigError("the resolution is broken for the moment")
        return recording

    monkeypatch.setattr(runtime, "default_completer", broken_then_fixed)
    # A photo of its own, so that the job cannot be answered by what an
    # earlier attempt of another job accepted: the resolution is reached.
    one_photo(world, trip, photos, private_media, "p03")
    failed = a_job("asset:p03", 3)
    assert runner.execute(str(failed.pk)) == Status.FAILED
    assert resolutions == [1]  # the raise was this job's; nothing was kept

    one_photo(world, trip, photos, private_media, "p04")
    again = a_job("asset:p04", 4)
    assert runner.execute(str(again.pk)) == Status.SUCCEEDED
    assert resolutions == [1, 1]  # the next job resolved again, and went through


def test_a_proxy_that_cannot_be_read_is_a_failure_of_the_photo(world, trip, photos, private_media):
    asset = one_photo(world, trip, photos, private_media)
    (private_media / asset["proxy_key"]).unlink()
    gateway = Gateway(handoff.example("l1"))
    with pytest.raises(OSError):
        run(trip, gateway)
    assert gateway.calls == 0
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    assert kept.failure == {
        "code": "unreadable",
        "message": "The photo could not be read for the analysis.",
        "problems": [],
        "exception": "FileNotFoundError",
    }
    assert kept.input_hash == "" and counts(trip) == (0, 0, 0, 0, 0, 1)


def test_the_reason_of_an_unexpected_failure_names_its_class_and_never_its_text(
    world, trip, photos, private_media
):
    one_photo(world, trip, photos, private_media)
    with pytest.raises(RuntimeError):
        run(trip, Gateway(RuntimeError("a secret-key-abc in the message")))
    [kept] = PhotoAnalysis.objects.filter(trip=trip)
    assert kept.failure == {
        "code": "internal_error",
        "message": "The analysis could not be completed.",
        "problems": [],
        "exception": "RuntimeError",
    }
    assert "secret-key" not in json.dumps(kept.failure)


def asked_and_stored(trip, asset, output, asset_ref=P01):
    """What the pre-call validator says, and what ``accept`` then does: the
    422 it refuses with, or the analysis it stores. ``accept`` is called
    directly, so the two verdicts compared are the validator's and the
    writer's own -- never the gateway's echo of the validator."""
    pre = list(l1_job.make_validator(trip, 1, asset_ref)(output))
    try:
        outcome = analysis.accept(
            trip,
            output,
            asset_ref=asset_ref,
            content_hash=asset["content_hash"],
            model_call_id=uuid.uuid4(),
            model_id=MODEL,
            prompt_version=l1.PROMPT_VERSION,
            config_version=l1.config_version(MODEL),
            input_hash="d" * 64,
        )
    except ApiError as failure:
        return pre, failure
    return pre, outcome


@pytest.mark.parametrize("found", cases(), ids=lambda found: found["id"])
def test_the_validator_and_what_accept_stores_agree_for_every_case(
    world, trip, photos, private_media, found
):
    """For every case of the evaluation kit, accepted or refused, the
    pre-call validator and the writer give the same verdict, without one
    branch for each: a disagreement is a call paid for an output that cannot
    be stored, or a repair of one that could have been stored as it was."""
    asset = one_photo(world, trip, photos, private_media, found["asset_id"])
    for name in found["accepted"]:
        pre, outcome = asked_and_stored(trip, asset, case(name), found["asset_id"])
        assert pre == [], (found["id"], name, codes(pre))
        assert outcome.reused is False, (found["id"], name)
    for refused in found["refused"]:
        pre, outcome = asked_and_stored(trip, asset, case(refused["file"]), found["asset_id"])
        assert (refused["path"], refused["code"]) in codes(pre), refused
        assert isinstance(outcome, ApiError) and outcome.status == 422, refused
        assert (refused["path"], refused["code"]) in codes(outcome.details["problems"]), refused


def test_the_parity_holds_where_only_the_second_stage_refuses(world, trip, photos, private_media):
    """A refusal of the validator's second stage -- a request that names a
    request declared after it, which only the progressive declaration of the
    requests can see -- is the writer's refusal too, at the same path: the
    parity of the kit is not made of stage-1 findings alone."""
    asset = one_photo(world, trip, photos, private_media, "asset:pe01")
    output = case("pe-01.json")
    later = copy.deepcopy(output["requests"][0])
    later["local_id"] = "r-cup2"
    output["requests"][0]["subject_ref"] = "request:r-cup2"
    output["requests"].append(later)
    assert l1.output_problems(output, asset_ref="asset:pe01") == []  # the first stage passes

    pre, outcome = asked_and_stored(trip, asset, output, "asset:pe01")
    assert codes(pre) == [("$.requests[0].subject_ref", "ref")], codes(pre)
    assert isinstance(outcome, ApiError) and outcome.status == 422
    assert codes(pre) == codes(outcome.details["problems"])


def test_an_artifact_that_is_the_whole_photo_names_no_object(world, trip, photos, private_media):
    """V12 without an ``object_ref`` is the whole photo (the payload
    contract): the validator accepts it, and what the validator accepts is
    what is stored."""
    asset = one_photo(world, trip, photos, private_media, "asset:pe02")
    output = case("pe-02.json")
    output["requests"][0]["subject_ref"] = "asset:pe02"
    output["requests"][0]["payload"]["object_ref"] = None
    assert l1.output_problems(output, asset_ref="asset:pe02") == []
    pre, outcome = asked_and_stored(trip, asset, output, "asset:pe02")
    assert pre == [] and outcome.reused is False
    assert PhotoAnalysis.objects.get(asset_ref="asset:pe02").status == ACCEPTED


def forward_reference(output):
    """A request that names the request after it: the writer declares a
    request only after its own check, so the reference dangles at the write."""
    later = copy.deepcopy(output["requests"][0])
    later["local_id"] = "r02"
    output["requests"][0]["subject_ref"] = "request:r02"
    output["requests"].append(later)


def nul_in_the_description(output):
    output["description"] += "\u0000"


def nul_in_a_visual_constraint(output):
    output["requests"][0]["visual_constraints"].append("Крупный план\u0000")


def nul_in_a_payload_description(output):
    output["requests"][0]["payload"]["description"] += "\u0000"


@pytest.mark.parametrize(
    ("change", "path", "code"),
    [
        (forward_reference, "$.requests[0].subject_ref", "ref"),
        (nul_in_the_description, "$.description", "text"),
        (nul_in_a_visual_constraint, "$.requests[0].visual_constraints[0]", "text"),
        (nul_in_a_payload_description, "$.requests[0].payload.description", "text"),
    ],
    ids=["forward-request-reference", "nul-in-description", "nul-in-constraint", "nul-in-payload"],
)
def test_what_the_writer_cannot_store_the_validator_refuses_the_same_way(
    world, trip, photos, private_media, change, path, code
):
    """The validator is what the writer does, said before the call: a request
    reference that dangles at the write (the writer declares a request only
    after its own check) and every free text that cannot be stored -- the
    description of the analysis, a visual constraint, the description in a
    payload -- are refused by both sides at the same path, with the same
    code. A disagreement here is a call paid for nothing."""
    asset = one_photo(world, trip, photos, private_media)
    output = handoff.example("l1")
    change(output)
    pre, outcome = asked_and_stored(trip, asset, output)
    assert (path, code) in codes(pre), codes(pre)
    assert isinstance(outcome, ApiError) and outcome.status == 422
    assert (path, code) in codes(outcome.details["problems"]), outcome.details["problems"]


# --- The paid call is made outside a transaction -----------------------------------


def test_a_handler_called_inside_a_transaction_is_refused_before_anything_is_paid(two_photos, trip):
    """The read of the revision in force locks the row of the trip until the
    caller's transaction ends (ADR-0032, item 8); a paid call behind that lock
    would hold the database hostage to the provider (spec/01). The handler
    refuses before it reads the revision, so no lock is taken, no call is
    made and nothing is kept. The transaction is opened here, in the test, so
    that the proof does not rest on which django_db marker wins."""
    gateway = Gateway(handoff.example("l1"))
    with transaction.atomic(), pytest.raises(RuntimeError, match="transaction"):
        run(trip, gateway)
    assert gateway.calls == 0
    assert PhotoAnalysis.objects.count() == 0


# --- Two writers at once ----------------------------------------------------------


def test_a_writer_that_did_not_take_the_lock_keeps_what_the_database_found(
    world, trip, photos, private_media, monkeypatch
):
    """AC04: a redelivery whose read of `again` came before the first writer
    committed -- the advisory lock is what keeps this from happening, and a
    writer that did not take it hits the constraint of the database instead.
    Its own attempt is rolled back with the savepoint; the branch reads again
    and keeps what the first writer stored. The race is staged by letting the
    read before the insert find nothing (as it truly did before the other
    committed) and letting the branch read what is there."""
    one_photo(world, trip, photos, private_media)
    first = accept_directly(trip, handoff.example("l1"))
    reads = []
    real_find = analysis.find_accepted

    def stale_until_the_branch(*args, **kwargs):
        reads.append(1)
        if len(reads) == 1:
            return None  # what the read said before the other writer committed
        return real_find(*args, **kwargs)

    monkeypatch.setattr(analysis, "find_accepted", stale_until_the_branch)
    second = accept_directly(trip, handoff.example("l1"))
    assert len(reads) == 2  # the read before the insert, and the branch's
    assert second.analysis.pk == first.analysis.pk and second.reused is True
    # Nothing of the second attempt stayed: the savepoint took it back.
    assert counts(trip) == (1, 1, 2, 2, 1, 0)


def test_the_branch_of_a_writer_without_the_lock_sets_the_generation_in_force(
    world, trip, photos, private_media, monkeypatch
):
    """The third return of ``accept`` -- the writer that did not take the
    lock -- sets the generation it kept in force, as the reuse path above it
    does. Staged as A, then B (another prompt version), then a writer under A
    whose read is stale and whose insert hits the constraint: the branch
    returns A's generation and its records come back into force, B's go out."""
    real_prompt = l1.PROMPT_VERSION
    one_photo(world, trip, photos, private_media)
    first = accept_directly(trip, handoff.example("l1"))
    monkeypatch.setattr(l1, "PROMPT_VERSION", "b" * 64)
    second = accept_directly(trip, handoff.example("l1"))
    monkeypatch.setattr(l1, "PROMPT_VERSION", real_prompt)

    reads = []
    real_find = analysis.find_accepted

    def stale_until_the_branch(*args, **kwargs):
        reads.append(1)
        if len(reads) == 1:
            return None  # what the read said before the other writer committed
        return real_find(*args, **kwargs)

    monkeypatch.setattr(analysis, "find_accepted", stale_until_the_branch)
    third = accept_directly(trip, handoff.example("l1"))
    assert len(reads) == 2 and third.reused is True

    # The third attempt left nothing of its own: two generations on record,
    # and one request for the photo per generation.
    assert counts(trip) == (2, 2, 4, 4, 2, 0)
    assert trip.component_requests.filter(type="V01").count() == 2

    a1 = PhotoAnalysis.objects.get(pk=first.analysis.pk)
    b1 = PhotoAnalysis.objects.get(pk=second.analysis.pk)
    assert [kept.active for kept in a1.observations.all()] == [True]
    assert [kept.active for kept in a1.object_candidates.all()] == [True]
    assert [kept.active for kept in b1.observations.all()] == [False]
    assert [kept.active for kept in b1.object_candidates.all()] == [False]


def test_two_handlers_for_one_photo_at_the_same_moment_leave_one_analysis(
    world, trip, photos, private_media
):
    """AC04: duplicate delivery, with both workers already back from the
    model. The database lets one analysis in; the other finds it."""
    one_photo(world, trip, photos, private_media)
    both_back = threading.Barrier(2)

    def answer(prompt):
        both_back.wait(timeout=30)
        return handoff.example("l1")

    def attempt(name):
        gateway = Gateway(answer)
        try:
            outcome[name] = run(trip, gateway)
        except Exception as error:  # reported by the assertions below
            outcome[name] = error
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    outcome = {}
    first = threading.Thread(target=attempt, args=("first",))
    second = threading.Thread(target=attempt, args=("second",))
    first.start()
    second.start()
    first.join(60)
    second.join(60)
    assert not first.is_alive() and not second.is_alive()

    [kept, other] = outcome.values()
    assert not isinstance(kept, BaseException), outcome
    assert kept["analysis_id"] == other["analysis_id"]
    assert sorted([kept["reused"], other["reused"]]) == [False, True]
    assert trip.observation_set.count() == 1 and trip.objectcandidate_set.count() == 1
    assert Evidence.objects.filter(trip_id=trip.id).count() == 2
    assert trip.component_requests.count() == 2  # the photo's own request, and the cup
    assert PhotoAnalysis.objects.filter(trip_id=trip.id, status=ACCEPTED).count() == 1


def apply_together(trip, *differences) -> list:
    """``analysis.accept`` for the photo ``p01`` from as many threads as there
    are ``differences``, started together and each already holding the answer
    it stores: what each returned, or the error it raised. A difference holds
    the keyword arguments that set one thread apart from the other."""
    start = threading.Barrier(len(differences))
    outcome = [None] * len(differences)

    def store(index, difference):
        fields = {
            "asset_ref": P01,
            "content_hash": "a" * 64,
            "model_id": MODEL,
            "config_version": l1.config_version(MODEL),
            "input_hash": "d" * 64,
        } | difference
        try:
            start.wait(timeout=30)
            outcome[index] = analysis.accept(
                trip, handoff.example("l1"), model_call_id=uuid.uuid4(), **fields
            )
        except Exception as error:  # reported by the assertions below
            outcome[index] = error
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    workers = [
        threading.Thread(target=store, args=(index, difference))
        for index, difference in enumerate(differences)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
    assert not any(worker.is_alive() for worker in workers)
    return outcome


def test_a_job_delivered_twice_after_the_model_answered_stores_one_output(
    world, trip, photos, private_media
):
    """AC04: a redelivery whose two workers both come back from the model with
    the same answer. The first stores everything once; the second finds that
    analysis and stores nothing at all -- no observation, object, evidence row
    or request of any table."""
    one_photo(world, trip, photos, private_media)

    first, second = apply_together(
        trip, {"prompt_version": l1.PROMPT_VERSION}, {"prompt_version": l1.PROMPT_VERSION}
    )

    assert not isinstance(first, BaseException), (first, second)
    assert not isinstance(second, BaseException), (first, second)
    assert first.analysis.pk == second.analysis.pk
    assert sorted([first.reused, second.reused]) == [False, True]
    # The analysis, one observation, one object, two evidence rows, the photo's
    # request and the request the answer asked for: once, not twice.
    assert counts(trip) == (1, 1, 2, 2, 1, 0)
    assert trip.component_requests.filter(type="V01").count() == 1


def test_two_runs_under_other_versions_at_the_same_moment_give_one_generation_a_request(
    world, trip, photos, private_media
):
    """Runs that do not take each other's place (another prompt version) still
    go one after the other for one photo: each makes its own analysis, and
    each generation its own request for the photo itself."""
    one_photo(world, trip, photos, private_media)

    made = apply_together(trip, {"prompt_version": "b" * 64}, {"prompt_version": "c" * 64})

    assert not any(isinstance(one, BaseException) for one in made), made
    assert [one.reused for one in made] == [False, False]
    assert len({one.analysis.pk for one in made}) == 2
    assert counts(trip) == (2, 2, 4, 4, 2, 0)  # two answers; a request per generation
    assert trip.component_requests.filter(type="V01").count() == 2


# --- The record is written once ----------------------------------------------------


def a_row(trip, revision=None, **changes) -> PhotoAnalysis:
    fields = {
        "trip": trip,
        "revision": revision or trips_services.revision_in_force(trip),
        "asset_ref": P01,
        "content_hash": "a" * 64,
        "status": ACCEPTED,
        "description": "Чашка",
        "model_call_id": uuid.uuid4(),
        "model_id": MODEL,
        "prompt_version": "b" * 64,
        "config_version": "c" * 64,
        "input_hash": "d" * 64,
    }
    return PhotoAnalysis.objects.create(**(fields | changes))


def test_a_photo_analysis_is_written_once_by_the_model(world, trip):
    row = a_row(trip)
    row.description = "Другое"
    with pytest.raises(RuntimeError, match="written once"):
        row.save()
    with pytest.raises(RuntimeError, match="not removed on its own"):
        row.delete()
    with pytest.raises(RuntimeError, match="written once"):
        PhotoAnalysis.objects.filter(pk=row.pk).update(description="Другое")
    with pytest.raises(RuntimeError, match="written once"):
        PhotoAnalysis.objects.bulk_update([row], ["description"])
    assert PhotoAnalysis.objects.get(pk=row.pk).description == "Чашка"


def test_the_database_refuses_to_change_or_remove_a_photo_analysis(world, trip):
    row = a_row(trip)
    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "UPDATE knowledge_photoanalysis SET description = %s WHERE id = %s", ["x", row.pk]
        )
    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("DELETE FROM knowledge_photoanalysis WHERE id = %s", [row.pk])
    assert PhotoAnalysis.objects.get(pk=row.pk).description == "Чашка"


def test_analyses_leave_only_with_a_trip_that_was_deleted(two_photos, trip):
    run(trip, Gateway(handoff.example("l1")))
    assert counts(trip) == (1, 1, 2, 2, 1, 0)
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).delete()  # the trip still exists
    delete_trip(trip)
    assert PhotoAnalysis.objects.count() == 0 and Evidence.objects.count() == 0
    assert ComponentRequest.objects.count() == 0


def test_the_database_refuses_an_analysis_that_is_not_shaped(world, trip):
    good = a_row(trip)
    base = {field.name: getattr(good, field.name) for field in PhotoAnalysis._meta.fields}
    for name in ("id", "created_at"):
        base.pop(name)
    for change in (
        {"status": "done"},
        {"asset_ref": "photo:p01"},
        {"content_hash": "xyz"},
        {"prompt_version": "xyz"},
        {"input_hash": "xyz"},
        {"model_id": ""},
        {"description": ""},
        {"model_call_id": None},
        {"input_hash": None},
        {"input_hash": ""},
        {"failure": {"code": "x"}},
        {"failure": []},
        {"status": FAILED, "failure": None},
        {"status": FAILED, "failure": {"code": "x"}},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            PhotoAnalysis.objects.create(**(base | change))

    # A failed attempt is a row of its own: a reason, no description, and no
    # call or input when nothing was sent.
    failed = a_row(
        trip,
        status=FAILED,
        description="",
        model_call_id=None,
        input_hash="",
        failure={"code": "invalid_output", "message": "…", "problems": []},
    )
    assert (failed.status, failed.failure["code"]) == (FAILED, "invalid_output")
    assert PhotoAnalysis.objects.count() == 2


def test_the_stand_in_of_a_photo_may_be_a_mapping_or_an_object(two_photos, trip, photos):
    """The stand-in's shape, not the product's: the job reads a photo another
    module handed over as a mapping or as an object (``analysis.field``)."""
    photos.by_trip[trip.id] = [SimpleNamespace(**asset) for asset in two_photos]
    run(trip, Gateway(handoff.example("l1")))
    assert PhotoAnalysis.objects.get().status == ACCEPTED


def test_the_stand_in_of_a_photo_may_carry_the_reference_as_its_id(two_photos, trip, photos):
    """The stand-in's shape: an id written as the reference itself is read as
    one (``analysis.asset_ref_of``)."""
    two_photos[0]["id"] = P01
    run(trip, Gateway(handoff.example("l1")))
    assert PhotoAnalysis.objects.get().asset_ref == P01
