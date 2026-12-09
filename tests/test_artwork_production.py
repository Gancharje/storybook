"""Making the file of a request: what a job does, from the records to a
registered component.

The pure work is tested on its own (``test_artwork_photos``,
``test_artwork_cutout``). Here the records are real -- the photos are
``trips.Asset`` rows that the upload service of PR-04 made from synthetic
files, and so are the requests, the objects that were located in a photo and
the moves of the lifecycle. Nothing of a photo is invented: a test hands
bytes to the service the product hands them to, and reads the photo back
through its own reference.

What the tests come back to:

* the hero is the exact photo the request names: it is opened by the key of
  its own record and its bytes must have the hash the record names -- a
  look-alike is refused, never substituted;
* a subject that must be protected is not cut, at the level of a request;
* a component is what the catalog measured, registered with its origin, its
  producer, its geometry and its provenance, and the original is untouched;
* a job makes its request ready or fails it, and a stale job leaves nothing --
  no component and no file in the storage.
"""

import io
import uuid
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.utils import timezone
from PIL import Image

from tests.test_catalog import (
    another_trip,
    codes,
    conflict,
    item,
    next_revision,
    refused,
)
from tests.tools import photos as P
from travelbook.artwork import capabilities, images, production, segmentation
from travelbook.artwork import services as artwork
from travelbook.catalog import lifecycle, rules
from travelbook.catalog import services as catalog
from travelbook.catalog.models import Component, ComponentRequest, Origin
from travelbook.core.errors import ApiError
from travelbook.core.errors import conflict as refuse_state
from travelbook.core.refs import Ref
from travelbook.core.storage import LocalStorage
from travelbook.gateway import runtime as gateway_runtime
from travelbook.gateway.models import ModelCall
from travelbook.jobs import registry as job_registry
from travelbook.jobs import runner as job_runner
from travelbook.jobs import services as job_services
from travelbook.jobs.models import Job
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import ObjectCandidate
from travelbook.trips import services as trip_services
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

L1 = {"producer": "L1"}
# The cup of the example: where the green block of the synthetic photo is.
CUP = [0.40, 0.30, 0.62, 0.72]
ROLES = {
    "V01": "hero",
    "V02": "detail",
    "V06": "header_art",
    "V07": "scene",
    "V10": "detail",
    "V12": "artifact",
}


def root() -> Path:
    return Path(settings.MEDIA_ROOT_PRIVATE)


def stored() -> list[str]:
    """Every file of the private storage of the test."""
    if not root().exists():
        return []
    return sorted(
        path.relative_to(root()).as_posix() for path in root().rglob("*") if path.is_file()
    )


def read(key: str) -> bytes:
    with LocalStorage(root()).open(key) as handle:
        return handle.read()


class Upload:
    """An uploaded file as the upload service of PR-04 reads it."""

    def __init__(self, name, data):
        self.name, self.size, self._data = name, len(data), data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def add_photos(trip, *files, suffix="jpg") -> list[str]:
    """The photos of a trip as the product stores them: the bytes handed to
    the upload service of PR-04, the rows and the files it writes, and the
    references it answers for. Every upload of a batch is one revision of the
    trip, so a test uploads before it asks for anything of the photos."""
    root().mkdir(parents=True, exist_ok=True)
    answer = trip_services.add_assets(
        trip.owner,
        trip.id,
        [Upload(f"photo-{number}.{suffix}", data) for number, data in enumerate(files)],
        idempotency_key=str(uuid.uuid4()),
    )
    assert answer.status == 201 and not answer.body["rejected"]
    return [photo["ref"] for photo in answer.body["accepted"]]


def asset_row(trip, ref: str) -> Asset:
    """The row of a photo of the trip, as the upload service wrote it."""
    return Asset.objects.get(trip=trip, pk=Ref.parse(ref).id)


def located(trip, ref: str, label: str, box: list) -> str:
    found = knowledge.record_object(
        trip,
        asset_ref=ref,
        label=label,
        bbox=box,
        attributes=[label],
        certainty="visible",
        provenance_value=L1,
    )
    return str(knowledge_refs.object_ref(found))


def ask(trip, r: dict, component_type: str, *, role=None, asset=None, subject=None, **changes):
    """A request with a correct payload, stored through every check. It is
    about the photo named, or -- V06 -- about the topic; ``subject`` is what
    else it is about (what a file must keep). The photo named is its source,
    as the request item on the wire carries it."""
    asset = asset or r["p01"]
    payload = {
        "V01": {"asset_id": asset},
        "V02": {"asset_id": asset, "object_ref": r["cup"]},
        "V07": {"asset_id": asset},
        "V10": {"asset_id": asset, "object_ref": r["cup"]},
        "V12": {"asset_id": asset, "object_ref": r["cup"]},
        "V06": {
            "topic_ref": r["food"],
            "asset_ids": [asset, r["p02"]],
            "description": "Коллаж",
        },
    }[component_type]
    about = r["food"] if component_type == "V06" else asset
    sources = changes.pop("source_refs", [asset, r["p02"]] if component_type == "V06" else [asset])
    return knowledge.create_request(
        trip,
        item(
            component_type,
            role or ROLES[component_type],
            payload,
            subject_ref=subject or about,
            scope_ref=about,
            source_refs=sources,
            **changes,
        ),
        producer="host",
    )


def queued(trip, request: ComponentRequest) -> ComponentRequest:
    """candidate → approved → queued, as the planner and the schedule leave it."""
    lifecycle.approve(trip, request)
    return artwork._schedule(trip, request)


def job_of(trip, request: ComponentRequest, target=(900, 600)) -> SimpleNamespace:
    """A stand-in for the job of the runner (``jobs.interface.Job``)."""
    return SimpleNamespace(
        id=uuid.uuid4(),
        trip=trip,
        revision=trip.current_revision,
        payload={"request": str(request.pk), "target": list(target)},
        attempts=1,
        result={},
    )


def status_of(request: ComponentRequest) -> str:
    return ComponentRequest.objects.get(pk=request.pk).status


def refusal(function, *args, **kwargs) -> str:
    with pytest.raises(images.Refused) as caught:
        function(*args, **kwargs)
    return str(caught.value)


@pytest.fixture
def r(world, trip) -> dict:
    """Two photos of a trip with the same layout -- each could pass for the
    other -- stored through the upload service, and what was located in the
    first. The topic of the example is what a header of the trip is about."""
    world.add("topic", "food", trip)
    one = P.photo(size=(640, 427), seed=41)
    two = P.photo(size=(640, 427), seed=42, background=(132, 96, 46))
    p01, p02 = add_photos(trip, one, two)
    return {
        "p01": p01,
        "p02": p02,
        "one": one,
        "two": two,
        "food": "topic:food",
        "cup": located(trip, p01, "чашка кофе", CUP),
    }


# --- What this build can make -----------------------------------------------------


def test_this_build_schedules_the_photo_types_and_nothing_else(world, trip, r):
    assert capabilities.current() == capabilities.Profile(capabilities.LOCAL)
    for component_type in ("V01", "V06", "V07", "V10", "V12"):
        request = ask(trip, r, component_type)
        found = artwork.availability(trip, request)
        assert (found.capability, found.producible) == (True, True), component_type
        assert artwork._schedule(trip, lifecycle.approve(trip, request)).status == "queued"
    # A cutout has no segmenter here and a scene no generator: not scheduled,
    # and the 409 says why. Nothing stands in for either.
    for component_type, way in (("V02", "cutout"), ("V03", "generated")):
        if component_type == "V03":
            request = knowledge.create_request(
                trip,
                item(
                    "V03",
                    "detail",
                    {
                        "subject_ref": r["cup"],
                        "reference_asset_ids": [r["p01"]],
                        "description": "Чашка",
                    },
                    subject_ref=r["cup"],
                    scope_ref=r["p01"],
                    source_refs=[r["p01"]],
                ),
                producer="host",
            )
        else:
            request = ask(trip, r, component_type)
        error = conflict(artwork._schedule, trip, lifecycle.approve(trip, request))
        assert error.details["status"] == "approved"
        assert ("$.type", "capability") in codes(error.details["problems"]), component_type
        assert (
            "$.type",
            "capability",
            f"{component_type} is made by {way}, which has no producer here",
        ) in [
            (problem["path"], problem["code"], problem["message"])
            for problem in error.details["problems"]
        ]
    assert Component.objects.count() == 0


def test_the_registration_starts_live_without_a_guard_and_nothing_is_paid(
    world, trip, r, settings, monkeypatch
):
    """The registration an app's ``ready()`` makes is all the start-up does
    for this operation: no completer is resolved, no guard is built, no key
    is read -- a process starts in live mode without either, as PR-08's
    review ruled for the analysis (K1). The production of a component makes
    no model call at all (``production.handle``, through ``produce``): a job
    of the operation runs to a ready request and nothing is paid -- the
    completer the gateway would hand out was never asked for, and no row of
    a model call exists."""
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = ""  # a live completer could not even be made
    never = {"asked": 0}

    def unasked(*args, **kwargs):
        never["asked"] += 1
        raise AssertionError("the start-up asked the gateway for a completer")

    monkeypatch.setattr(gateway_runtime, "default_completer", unasked)
    apps.get_app_config("artwork").ready()
    assert job_registry.handler_for(production.OPERATION) is production.handle

    # The same live process runs a job of the operation, through the runner.
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["one"])
    assert job_runner.execute(job.id) == "succeeded"
    assert status_of(request) == "ready"
    assert never["asked"] == 0
    assert ModelCall.objects.count() == 0


@pytest.mark.parametrize(
    ("component_type", "target", "place", "origin", "made_by", "category", "suffix"),
    [
        ("V01", (900, 600), [900, 600], Origin.DOCUMENT, "photo@1", "derivative", "jpg"),
        # A panorama with no located subject and no focal point is not cut:
        # the whole photo, to be contained (M8).
        ("V07", (2000, 500), [2000, 500], Origin.DOCUMENT, "photo@1", "derivative", "jpg"),
        ("V10", (450, 300), [450, 300], Origin.PHOTO_CROP, "photo@1", "derivative", "jpg"),
        # A document is saved as a PNG: lossless (L4).
        ("V12", (900, 900), [900, 900], Origin.PHOTO_CROP, "photo@1", "derivative", "png"),
        ("V06", (1800, 600), [1795, 598], Origin.PHOTO_CROP, "montage@1", "art", "png"),
    ],
)
def test_every_photo_type_is_made_registered_and_stripped(
    world, trip, r, component_type, target, place, origin, made_by, category, suffix
):
    request = queued(trip, ask(trip, r, component_type))
    before = stored()
    component = production.produce(trip, request, target=target)

    # Registered: ready, with what made it and where it may come from.
    assert request.status == status_of(request) == "ready"
    assert component.request_id == request.pk
    assert (component.origin, component.production_version) == (origin, made_by)
    assert (component.type, component.role) == (component_type, request.role)
    assert (component.generator, component.text) == (None, "")
    assert (component.review_status, component.active) == ("pending", True)
    assert component.cache_key == request.cache_key and len(component.cache_key) == 64
    # The catalog measured the file itself; the hash is the hash of its bytes.
    made = read(component.file_key)
    assert component.content_hash == P.sha256(made)
    # What the file takes is stored with the component (M10).
    assert component.geometry["byte_size"] == len(made)
    assert component.file_key.startswith(f"{trip.id}/{category}/")
    assert component.file_key.endswith("." + suffix)
    shown = P.opened(made)
    assert (component.geometry["width"], component.geometry["height"]) == shown.size
    assert component.geometry["alpha"] is ("A" in shown.getbands())
    # What was asked, what it is made of, and nothing it should not carry.
    assert images.metadata(made) == {} and made != r["one"]
    assert component.geometry["target"] == place
    assert component.geometry["assets"][0] == {
        "ref": r["p01"],
        "content_hash": P.sha256(r["one"]),
    }
    assert component.provenance["producer"] == "host"
    assert len(component.provenance["input_hash"]) == 64
    assert r["p01"] in component.source_refs
    # Exactly one file was written, and the originals were not touched.
    assert len(stored()) == len(before) + 1 and set(before) < set(stored())
    assert artwork.availability(trip, request).ready is True


def test_a_photo_file_is_made_for_the_place_asked_and_no_larger(world, trip, r):
    request = queued(trip, ask(trip, r, "V01"))
    # A place larger than the picture: nothing is enlarged, the picture is kept.
    component = production.produce(trip, request, target=(2835, 2835))
    assert (component.geometry["width"], component.geometry["height"]) == (640, 427)
    assert component.geometry["below_target"] is True and component.geometry["scale"] == 1.0
    # A smaller place: the file fits inside it, at the picture's own proportion.
    small = queued(trip, ask(trip, r, "V01", role="detail"))
    made = production.produce(trip, small, target=(321, 300))
    assert (made.geometry["width"], made.geometry["height"]) == (321, 214)
    assert made.geometry["below_target"] is False
    assert made.geometry["target"] == [321, 300]
    # Without a place: the largest one the type takes.
    plain = queued(trip, ask(trip, r, "V01", role="context"))
    assert production.produce(trip, plain).geometry["target"] == [2835, 2835]


# --- The hero is the exact photo --------------------------------------------------


def test_the_hero_is_the_exact_photo_named(world, trip, r):
    before = stored()
    hero = queued(trip, ask(trip, r, "V01", role="hero"))
    component = production.produce(trip, hero, target=(640, 427))
    shown = read(component.file_key)
    # The picture named, whole -- and the other photo of the trip, which has
    # the same layout, is not it.
    assert P.alike(shown, r["one"])
    assert not P.close(P.mean(shown), P.mean(r["two"]), 20)
    assert shown != r["one"]  # a new file: made over, without its metadata
    assert component.provenance == {"producer": "host", "input_hash": P.sha256(r["one"])}
    assert component.geometry["assets"] == [{"ref": r["p01"], "content_hash": P.sha256(r["one"])}]
    assert (component.subject_ref, component.source_refs) == (r["p01"], [r["p01"]])
    key = asset_row(trip, r["p01"]).original_key
    assert read(key) == r["one"]
    assert Component.objects.count() == 1
    assert len(stored()) == len(before) + 1


def test_a_file_that_was_swapped_or_removed_is_never_replaced(world, trip, r):
    hero = queued(trip, ask(trip, r, "V01", role="hero"))
    key = asset_row(trip, r["p01"]).original_key
    # The other photo of the trip put where the first one was.
    (root() / key).write_bytes(r["two"])
    before = stored()
    assert refusal(production.produce, trip, hero) == (
        f"{r['p01']} is not the file its record names: the bytes differ"
    )
    assert Component.objects.count() == 0 and stored() == before
    # Through the job: the request fails, the refusal is a 422 that is never
    # asked again, and nothing stays behind.
    with pytest.raises(ApiError) as caught:
        production.handle(job_of(trip, hero))
    error = caught.value
    assert (error.status, error.code, error.retryable) == (422, "invalid_input", False)
    assert error.message == f"{r['p01']} is not the file its record names: the bytes differ"
    assert error.details == {"reason": error.message, "path": "$.payload.asset_id"}
    assert status_of(hero) == "failed"
    assert Component.objects.count() == 0 and stored() == before
    assert artwork.availability(trip, hero).ready is False
    # Gone altogether: a trouble of the storage, never a refusal. The next
    # attempt may pass where this one failed, so the request waits, queued.
    (root() / key).unlink()
    again = queued(trip, ask(trip, r, "V01", role="detail"))
    with pytest.raises(OSError):
        production.produce(trip, again)
    assert status_of(again) == "queued" and Component.objects.count() == 0
    with pytest.raises(OSError):
        production.handle(job_of(trip, again))
    assert status_of(again) == "queued"


def test_a_photo_stored_turned_is_read_the_way_it_was_taken(world, trip, r):
    turned = P.photo(size=(640, 427), seed=54, orientation=6, fmt="PNG")
    (ref,) = add_photos(trip, turned, suffix="png")
    request = queued(trip, ask(trip, r, "V01", role="detail", asset=ref))
    component = production.produce(trip, request, target=(427, 640))
    # The record the upload service wrote names the picture as it was taken,
    # turned: the file is that picture, and nothing of the turn is lost.
    assert (component.geometry["width"], component.geometry["height"]) == (427, 640)
    assert component.geometry["source"] == [427, 640]
    assert P.alike(
        read(component.file_key),
        P.picture(size=(640, 427), seed=54).transpose(Image.Transpose.ROTATE_270),
    )
    assert read(asset_row(trip, ref).original_key) == turned


def test_an_mpo_original_is_produced_not_refused(world, trip):
    """A JPEG with an embedded second picture -- an MPO, which the intake of
    PR-04 accepts -- is a photo like any other here: produced, and the photo
    it carries first."""
    first = P.picture(size=(640, 427), seed=61, background=(150, 40, 40))
    second = P.picture(size=(640, 427), seed=62, background=(40, 40, 150))
    mpo = io.BytesIO()
    first.save(mpo, "MPO", save_all=True, append_images=[second])
    with Image.open(mpo) as said:
        assert said.format == "MPO" and getattr(said, "n_frames", 1) == 2
    world.add("topic", "food", trip)
    (ref,) = add_photos(trip, mpo.getvalue())
    request = queued(
        trip,
        knowledge.create_request(
            trip,
            item(
                "V01",
                "hero",
                {"asset_id": ref},
                subject_ref=ref,
                scope_ref=ref,
                source_refs=[ref],
            ),
            producer="host",
        ),
    )
    component = production.produce(trip, request, target=(900, 600))
    made = P.opened(read(component.file_key))
    assert P.close(P.mean(made), P.mean(first), 8)
    assert not P.close(P.mean(made), P.mean(second), 8)
    assert component.geometry["assets"] == [{"ref": ref, "content_hash": P.sha256(mpo.getvalue())}]


# --- What a photo of the trip is made under ----------------------------------------


def test_no_photo_is_made_without_the_consent_of_the_trip(world, trip, r):
    """The consent of the trip is the rule of record for processing, and the
    service refuses to make a trip without it: every trip a trip row carries
    has its consent on record. The guard stands behind what the service can
    never hold -- a row without the record -- for the day one can exist."""
    with pytest.raises(ApiError) as refused_trip:
        trip_services.create_trip(trip.owner, language="ru", consent=False)
    assert refused_trip.value.code == "invalid" and "consent" in refused_trip.value.details
    request = queued(trip, ask(trip, r, "V01"))
    before = stored()
    trip.consent_at = None
    assert refusal(production.produce, trip, request) == (
        "the consent to process the photos of this trip is not on record"
    )
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert stored() == before


def test_a_photo_is_named_once_in_a_montage_request(world, trip, r):
    request = queued(
        trip,
        knowledge.create_request(
            trip,
            item(
                "V06",
                "header_art",
                {
                    "topic_ref": r["food"],
                    "asset_ids": [r["p01"], r["p01"]],
                    "description": "Коллаж",
                },
                subject_ref=r["food"],
                scope_ref=r["food"],
                source_refs=[r["p01"], r["p02"]],
            ),
            producer="host",
        ),
    )
    before = stored()
    with pytest.raises(images.Refused, match="the same photo is named twice"):
        production.produce(trip, request, target=(1800, 600))
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert stored() == before


def test_a_produced_file_is_under_the_limit_of_an_image_too(world, trip, r, settings):
    request = queued(trip, ask(trip, r, "V01"))
    settings.MAX_IMAGE_BYTES = 200
    before = stored()
    with pytest.raises(images.Refused, match="larger than the 200 bytes an image may take"):
        production.produce(trip, request, target=(900, 600))
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert stored() == before


def test_a_key_of_another_trip_is_not_read(world, trip, r):
    other = LocalStorage(root()).save(uuid.uuid4(), "original", r["one"], "jpg")
    photo = production.Photo(r["p01"], other, 640, 427, P.sha256(r["one"]), "jpg")
    assert refusal(production.read, trip.id, photo) == (
        f"{r['p01']} does not name a file of this trip"
    )


def test_the_file_is_measured_again_after_it_is_read(world, trip, r, settings, monkeypatch):
    """What a header declares and what a decoder delivers can disagree: the
    caps are read again over the bytes that arrived and over the pixels that
    came out. Through the job, the refusal is a 422 that names the photo."""
    request = queued(trip, ask(trip, r, "V01"))
    settings.MAX_IMAGE_BYTES = len(r["one"]) - 1
    before = stored()
    with pytest.raises(images.Refused, match=f"larger than the {settings.MAX_IMAGE_BYTES} bytes"):
        production.produce(trip, request, target=(900, 600))
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert stored() == before
    job = SimpleNamespace(
        id=uuid.uuid4(),
        trip=trip,
        revision=trip.current_revision,
        payload={"request": str(request.pk), "target": [900, 600]},
        attempts=1,
        result={},
    )
    with pytest.raises(ApiError) as caught:
        production.handle(job)
    assert caught.value.details == {"reason": caught.value.message, "path": "$.payload.asset_id"}
    assert status_of(request) == "failed"

    # The pixels are read again over what the decoder delivered, not over
    # what the header declared: a decoder that lies is caught.
    big = P.picture(size=(3000, 2000), seed=91)
    lying_decoded = images.Decoded(image=big, size=images.Size(640, 427), color="untagged")

    def lying(data, *, limit=None, max_pixels=None):
        return lying_decoded

    monkeypatch.setattr(images, "decode", lying)
    settings.MAX_IMAGE_PIXELS = 1000
    request = queued(trip, ask(trip, r, "V01", role="detail"))
    with pytest.raises(images.Refused, match="more pixels than this build reads"):
        production.produce(trip, request, target=(900, 600))
    assert Component.objects.count() == 0


def test_a_speck_the_analysis_located_is_not_a_subject(world, trip, r):
    """A box that spans less than a few pixels of the photo on a side is a
    speck, not a located subject: a detail of it is not made (L3)."""
    speck = located(trip, r["p01"], "пиксель", [0.45, 0.45, 0.46, 0.47])
    request = queued(
        trip,
        knowledge.create_request(
            trip,
            item(
                "V10",
                "detail",
                {"asset_id": r["p01"], "object_ref": speck},
                subject_ref=r["p01"],
                scope_ref=r["p01"],
                source_refs=[r["p01"]],
            ),
            producer="host",
        ),
    )
    before = stored()
    with pytest.raises(ApiError, match="the detail names an object that was not located"):
        production.handle(job_of(trip, request, target=(450, 300)))
    assert status_of(request) == "failed" and Component.objects.count() == 0
    assert stored() == before


def test_the_same_request_is_not_made_twice_and_the_same_input_gives_the_same_file(world, trip, r):
    one = queued(trip, ask(trip, r, "V01", role="hero"))
    first = production.produce(trip, one, target=(900, 600))
    again = production.produce(trip, one, target=(900, 600))
    assert again.pk == first.pk
    # The same request for another place is not made again: it was made for one.
    error = conflict(production.produce, trip, one, target=(450, 300))
    assert error.details == {"place": [900, 600]}
    made_once = stored()
    # Another request, the same photo and the same place: the same bytes.
    two = queued(trip, ask(trip, r, "V01", role="detail"))
    second = production.produce(trip, two, target=(900, 600))
    assert second.pk != first.pk and second.content_hash == first.content_hash
    assert read(second.file_key) == read(first.file_key)
    # Another place: another file.
    three = queued(trip, ask(trip, r, "V01", role="context"))
    third = production.produce(trip, three, target=(450, 300))
    assert third.content_hash != first.content_hash and third.geometry["target"] == [450, 300]
    assert (third.geometry["width"], third.geometry["height"]) == (450, 300)
    assert len(stored()) == len(made_once) + 2


def test_a_file_whose_registration_fails_leaves_no_file_behind(world, trip, r, monkeypatch):
    request = queued(trip, ask(trip, r, "V01"))
    real = lifecycle.register_file
    before = stored()

    def refusing(*args, **fields):
        raise ApiError("refused_for_test", "The file cannot be made for this request.", 422, {})

    monkeypatch.setattr(lifecycle, "register_file", refusing)
    with pytest.raises(ApiError):
        production.produce(trip, request, target=(900, 600))
    monkeypatch.undo()
    assert Component.objects.count() == 0 and stored() == before
    assert status_of(request) == "queued"
    # Made meanwhile by another run of the same job: that one counts, and the
    # file of this run is removed -- one component, one file.
    written: list[str] = []

    def racing(trip_of, current, key, **fields):
        written.append(key)
        other = LocalStorage(root()).save(trip.id, "derivative", r["one"], "jpg")
        real(trip_of, current, other, **fields)
        raise refuse_state("The request is ready already.", {"status": "ready"})

    monkeypatch.setattr(lifecycle, "register_file", racing)
    component = production.produce(trip, request, target=(900, 600))
    monkeypatch.undo()
    assert Component.objects.count() == 1 and component.request_id == request.pk
    assert component.file_key != written[0] and written[0] not in stored()
    assert len(stored()) == len(before) + 1
    assert status_of(request) == "ready"


def test_a_file_whose_registration_ends_in_a_database_error_stays(world, trip, r, monkeypatch):
    """The outcome of the commit is unknown: the file may be referenced by a
    component that was written. It is not removed."""
    request = queued(trip, ask(trip, r, "V01"))
    before = stored()

    def broken(*args, **fields):
        raise OperationalError("the connection to the database dropped")

    monkeypatch.setattr(lifecycle, "register_file", broken)
    with pytest.raises(OperationalError):
        production.produce(trip, request, target=(900, 600))
    monkeypatch.undo()
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert len(stored()) == len(before) + 1


def test_a_settle_moves_only_a_request_that_still_waits(world, trip, r):
    request = queued(trip, ask(trip, r, "V01"))
    lifecycle.exclude(trip, request)
    # An excluded request is final: a late report of its job changes nothing.
    production._settle_failed(SimpleNamespace(id=uuid.uuid4(), lease_owner="worker"), request)
    assert status_of(request) == "excluded"
    # Nor does one that was made meanwhile.
    made = queued(trip, ask(trip, r, "V01", role="detail"))
    production.produce(trip, made, target=(900, 600))
    production._settle_failed(SimpleNamespace(id=uuid.uuid4(), lease_owner="worker"), made)
    assert status_of(made) == "ready"


def test_the_original_is_never_written_to_and_only_derivatives_are_added(world, trip, r):
    keys = [asset_row(trip, r["p01"]).original_key, asset_row(trip, r["p02"]).original_key]
    before = [(key, P.sha256(read(key))) for key in keys]
    was = set(stored())
    for component_type, target in (
        ("V01", (900, 600)),
        ("V07", (2000, 500)),
        ("V10", (450, 300)),
        ("V12", (900, 900)),
        ("V06", (1800, 600)),
    ):
        production.produce(trip, queued(trip, ask(trip, r, component_type)), target=target)
    assert Component.objects.count() == 5
    assert [(key, P.sha256(read(key))) for key in keys] == before
    added = set(stored()) - was
    assert len(added) == 5 and all(key.startswith(f"{trip.id}/") for key in added)
    assert sorted(key.split("/")[1] for key in added) == [
        "art",
        "derivative",
        "derivative",
        "derivative",
        "derivative",
    ]


# --- A subject that must not be cut ------------------------------------------------


def test_a_panorama_keeps_the_subject_it_is_about(world, trip, r):
    # A picture wider than the 4:1 asked for, with a stall from the left edge
    # across most of it.
    pano = P.photo(size=(2400, 400), seed=55, marks=(((0.0, 0.2, 0.9, 0.8), P.RED),))
    (pano_ref,) = add_photos(trip, pano)
    stall = located(trip, pano_ref, "прилавок", [0.0, 0.2, 0.9, 0.8])
    request = queued(trip, ask(trip, r, "V07", asset=pano_ref, subject=stall))
    component = production.produce(trip, request, target=(1600, 400))
    # No 4:1 frame of that picture holds it: nothing is cut.
    assert component.geometry["fit"] == "contain" and component.geometry["crop"] is None
    assert component.geometry["not_cut"] == [stall]
    assert component.geometry["subjects"] == [
        {"ref": stall, "protected": True, "box": [0.0, 0.2, 0.9, 0.8]}
    ]
    assert (component.geometry["width"], component.geometry["height"]) == (1600, 267)
    assert (component.origin, component.production_version) == (Origin.DOCUMENT, "photo@1")
    # The whole picture is the file (at two thirds), the stall whole in it:
    # from the left edge to where it ends.
    shown = P.opened(read(component.file_key))
    assert P.alike(shown, pano)
    assert P.close(P.mean(shown, (0, 60, 200, 200)), P.RED, 8)
    # And what lies beyond the stall is there too, as it is in the picture.
    assert P.close(
        P.mean(shown, (1480, 60, 1590, 200)), P.mean(P.opened(pano), (2220, 90, 2385, 300)), 12
    )

    # About the picture only, with the stall handed in as what must be kept.
    plain = queued(trip, ask(trip, r, "V07", asset=pano_ref))
    kept = production.produce(
        trip,
        plain,
        target=(1600, 400),
        subjects=[images.Region(0.0, 0.2, 0.9, 0.8, stall, protected=True)],
    )
    assert kept.geometry["fit"] == "contain" and kept.geometry["not_cut"] == [stall]
    assert kept.geometry["crop"] is None
    # Nothing protected and no focal point: nothing is cut either. A panorama
    # with nothing that says where to cut is the whole photo, to be contained
    # in its place on the background of the template.
    free = queued(trip, ask(trip, r, "V07", asset=pano_ref, role="hero"))
    whole = production.produce(trip, free, target=(1600, 400))
    assert whole.geometry["fit"] == "contain" and whole.geometry["crop"] is None
    assert whole.geometry["subjects"] == [] and "not_cut" not in whole.geometry
    assert (whole.origin, whole.production_version) == (Origin.DOCUMENT, "photo@1")
    assert (whole.geometry["width"], whole.geometry["height"]) == (1600, 267)
    assert P.alike(read(whole.file_key), pano)
    assert P.close(P.mean(P.opened(read(whole.file_key)), (0, 60, 1330, 200)), P.RED, 8)


def test_a_panorama_without_its_place_is_not_made(world, trip, r):
    request = queued(trip, ask(trip, r, "V07"))
    before = stored()
    assert refusal(production.produce, trip, request) == (
        "V07 is made for its place: give its width and height in pixels"
    )
    assert Component.objects.count() == 0 and stored() == before
    # A place of a proportion the type does not take either.
    assert refusal(production.produce, trip, request, target=(900, 900)) == (
        "V07 is made from 2 to 4 times as wide as high; this place is 1.00 times as wide"
    )
    assert Component.objects.count() == 0


# --- The detail, the artifact, the montage -----------------------------------------


def test_a_detail_is_made_for_the_object_asked(world, trip, r):
    request = queued(trip, ask(trip, r, "V10"))
    component = production.produce(trip, request, target=(450, 300))
    subject = component.geometry["subjects"][0]
    x0, y0, x1, y1 = subject["box"]
    assert subject["ref"] == r["cup"] and subject["protected"] is True
    assert (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)) == (0.28, 0.08, 0.72, 0.92)
    assert abs((x0 + x1) / 2 - 0.5) <= 0.01 and abs((y0 + y1) / 2 - 0.5) <= 0.01
    # The middle of the file is the cup: the green block.
    made = P.opened(read(component.file_key))
    assert (made.width, made.height) == (324, 216)
    assert P.close(P.mean(made, (110, 40, 210, 170)), P.GREEN, 6)
    assert component.source_refs == [r["p01"], r["cup"]]


def test_an_object_the_analysis_only_supposes_is_not_located(world, trip, r):
    """Certainty is part of being located: what the analysis only supposes
    gives no frame to cut (V10) and no subject to keep (V12 falls back to the
    whole photo)."""
    guessed = knowledge.record_object(
        trip,
        asset_ref=r["p01"],
        label="чашка-двойник",
        bbox=CUP,
        attributes=["чашка"],
        certainty="uncertain",
        provenance_value=L1,
    )
    ref = str(knowledge_refs.object_ref(guessed))
    before = stored()
    # A detail of it is not scheduled: the materialization honours certainty,
    # and what the analysis only supposes is not located (Y9).
    detail = knowledge.create_request(
        trip,
        item(
            "V10",
            "detail",
            {"asset_id": r["p01"], "object_ref": ref},
            subject_ref=r["p01"],
            scope_ref=r["p01"],
            source_refs=[r["p01"]],
        ),
        producer="host",
    )
    assert production.subjects_of(trip.id, trip.current_revision, detail) == ()
    error = conflict(artwork._schedule, trip, lifecycle.approve(trip, detail))
    assert ("$.payload.object_ref", "geometry") in codes(error.details["problems"])
    assert status_of(detail) == "approved" and stored() == before
    # An artifact of it is the whole photo: nothing is cut around a guess.
    artifact = queued(
        trip,
        knowledge.create_request(
            trip,
            item(
                "V12",
                "artifact",
                {"asset_id": r["p01"], "object_ref": ref},
                subject_ref=r["p01"],
                scope_ref=r["p01"],
                source_refs=[r["p01"]],
            ),
            producer="host",
        ),
    )
    component = production.produce(trip, artifact, target=(900, 900))
    assert component.geometry["crop"] is None and component.geometry["subjects"] == []


def test_a_place_below_the_minimum_of_print_is_refused(world, trip, r):
    """A place the rules' minimum leaves under makes nothing: a file is made
    for a slot of the page, not for a corner of a corner of it (Y8)."""
    request = queued(trip, ask(trip, r, "V01"))
    before = stored()
    with pytest.raises(images.Refused, match=r"prints 0[.]1 mm across"):
        production.produce(trip, request, target=(1, 1))
    assert status_of(request) == "queued" and Component.objects.count() == 0
    assert stored() == before


def test_a_detail_without_enough_pixels_fails_its_request_and_writes_no_file(world, trip, r):
    speck = located(trip, r["p01"], "крошка", [0.45, 0.45, 0.47, 0.49])
    request = queued(
        trip,
        knowledge.create_request(
            trip,
            item(
                "V10",
                "detail",
                {"asset_id": r["p01"], "object_ref": speck},
                subject_ref=r["p01"],
                scope_ref=r["p01"],
                source_refs=[r["p01"]],
            ),
            producer="host",
        ),
    )
    before = stored()
    with pytest.raises(ApiError, match="the detail has not enough pixels for its place") as caught:
        production.handle(job_of(trip, request, target=(1200, 800)))
    assert (caught.value.status, caught.value.retryable) == (422, False)
    assert caught.value.details["path"] == "$.payload.object_ref"
    assert status_of(request) == "failed"
    assert Component.objects.count() == 0 and stored() == before


def test_an_artifact_is_a_crop_of_the_photo_and_says_that_no_right_is_on_record(world, trip, r):
    request = queued(trip, ask(trip, r, "V12"))
    component = production.produce(trip, request, target=(900, 900))
    assert component.origin == Origin.PHOTO_CROP and component.geometry["crop"] == [
        241,
        110,
        412,
        326,
    ]
    assert component.geometry["rights"] == "not_recorded"
    assert (component.geometry["width"], component.geometry["height"]) == (171, 216)


def test_an_artifact_that_names_no_object_is_not_made(world, trip, r):
    # Stored through the catalog alone: a stored request is checked once more
    # before anything is made for it -- an artifact is an object of a photo.
    request = catalog.create_request(
        trip,
        item(
            "V12",
            "artifact",
            {"asset_id": r["p01"], "object_ref": None},
            subject_ref=r["p01"],
            scope_ref=r["p01"],
            source_refs=[r["p01"]],
        ),
        producer="host",
    )
    before = stored()
    assert codes(refused(lifecycle.approve, trip, request)) == [
        ("$.payload.object_ref", "placeholder")
    ]
    assert status_of(request) == "candidate"
    assert conflict(production.produce, trip, request).details == {"status": "candidate"}
    assert Component.objects.count() == 0 and stored() == before


def test_a_montage_is_made_of_the_photos_it_names_in_order(world, trip, r):
    request = queued(trip, ask(trip, r, "V06"))
    component = production.produce(trip, request, target=(1800, 600))
    assert component.origin == Origin.PHOTO_CROP
    assert component.production_version == "montage@1"
    assert component.file_key.startswith(f"{trip.id}/art/") and component.file_key.endswith(".png")
    assert [tile["ref"] for tile in component.geometry["tiles"]] == [r["p01"], r["p02"]]
    hashes = [P.sha256(r["one"]), P.sha256(r["two"])]
    assert component.provenance == {
        "producer": "host",
        "input_hash": images.digest("".join(hashes).encode("ascii")),
    }
    assert component.geometry["assets"] == [
        {"ref": r["p01"], "content_hash": hashes[0]},
        {"ref": r["p02"], "content_hash": hashes[1]},
    ]
    # The place was brought down to the largest the type takes: one row of
    # two cells, the proportion of the place being that of two photos.
    assert component.geometry["target"] == [1795, 598]
    assert component.geometry["rows"] == [2] and component.geometry["gap"] == 22
    shown = P.opened(read(component.file_key))
    assert (shown.width, shown.height) == (1795, 598)
    after_first = stored()
    for tile, source, cell in zip(
        component.geometry["tiles"],
        (r["one"], r["two"]),
        ([0, 0, 887, 598], [909, 0, 886, 598]),
        strict=True,
    ):
        x, y, width, height = tile["box"]
        assert tile["cell"] == cell
        # Each photo whole, in its own cell, where the geometry says it is.
        assert 0 < width <= 887 and 0 < height <= 598
        assert abs(width * 427 - height * 640) <= 640
        assert P.alike((shown, (x, y, x + width, y + height)), source)
    # The gap between the cells is background, top to bottom; nothing else is.
    assert all(P.mean(shown, (x, 0, x + 1, 598)) == (255, 255, 255) for x in (895, 900, 905))
    assert all(
        P.mean(shown, (column, 0, column + 1, 598)) != (255, 255, 255) for column in (400, 1300)
    )
    # One of the photos is no longer a photo that can be made: nothing is
    # made. A photo the storage cannot hand over right now is a trouble of
    # the storage, not a refusal -- the attempt is asked again.
    gone = asset_row(trip, r["p02"]).original_key
    (root() / gone).unlink()
    another = queued(trip, ask(trip, r, "V06"))
    with pytest.raises(OSError):
        production.produce(trip, another, target=(1800, 600))
    assert Component.objects.count() == 1
    assert not set(stored()) - set(after_first) and gone not in stored()


def test_a_bad_tile_is_refused_about_the_photo_the_payload_names(world, trip, r):
    """A tile that is not the file its record names refuses the montage about
    the photo of the payload it is: the refusal and the 422 say
    ``$.payload.asset_ids``, not a bare ``$.payload`` -- the read runs inside
    the generator, and the refusal carries the path from there."""
    request = queued(trip, ask(trip, r, "V06"))
    other = asset_row(trip, r["p02"]).original_key
    (root() / other).write_bytes(r["one"])  # the second photo's bytes are another photo's
    with pytest.raises(images.Refused) as caught:
        production.produce(trip, request, target=(1800, 600))
    assert caught.value.path == "$.payload.asset_ids"
    before = stored()
    with pytest.raises(ApiError) as refused_job:
        production.handle(job_of(trip, request, target=(1800, 600)))
    assert (refused_job.value.status, refused_job.value.retryable) == (422, False)
    assert refused_job.value.details["path"] == "$.payload.asset_ids"
    assert status_of(request) == "failed"
    assert stored() == before


def test_a_montage_holds_one_photo_while_the_next_decodes(world, trip, r, monkeypatch):
    """One tile at a time: the helper that reads a tile is let go with its
    source, so the previous photo's bytes and pixels are gone before the
    next photo is read -- the peak is one picture, whatever the header's
    length."""
    request = queued(trip, ask(trip, r, "V06"))
    real_read = production.read
    released: list[weakref.ref] = []

    class Kept:
        """What the source of one tile alone refers to."""

    def one_at_a_time(trip_id, record, *, limit=None):
        source = real_read(trip_id, record, limit=limit)
        marker = Kept()
        for alive in released:
            assert alive() is None, "a previous source was still held as the next photo was read"
        released.append(weakref.ref(marker))
        return SimpleNamespace(
            photo=source.photo, data=source.data, picture=source.picture, kept=marker
        )

    monkeypatch.setattr(production, "read", one_at_a_time)
    component = production.produce(trip, request, target=(1800, 600))
    assert len(component.geometry["tiles"]) == 2
    assert all(alive() is None for alive in released)


# --- Nothing for what is not selected, stale or out of force ----------------------


def test_nothing_is_made_for_a_candidate_or_for_what_is_out_of_force(world, trip, r):
    before = stored()
    candidate = ask(trip, r, "V01")
    error = conflict(production.produce, trip, candidate)
    assert error.details == {"status": "candidate"}
    assert Component.objects.count() == 0 and stored() == before

    # The object a detail asks for is switched off: the request rests on
    # nothing that is in force.
    request = queued(trip, ask(trip, r, "V10"))
    ObjectCandidate.objects.filter(pk=Ref.parse(r["cup"]).id).update(active=False)
    error = conflict(production.produce, trip, request)
    assert error.details["status"] == "queued"
    assert ("$.payload.object_ref", "ref") in codes(error.details["problems"])
    assert status_of(request) == "queued"
    assert Component.objects.count() == 0 and stored() == before

    # The photo itself is removed: not a photo in force, by name.
    Asset.objects.filter(pk=Ref.parse(r["p01"]).id, trip=trip).update(
        active=False, removed_at=timezone.now()
    )
    assert refusal(production.photo_of, trip.id, r["p01"], trip.current_revision) == (
        f"{r['p01']} is not a photo of this trip that is in force"
    )
    assert (
        production.photo_of(trip.id, r["p02"], trip.current_revision).key
        == asset_row(trip, r["p02"]).original_key
    )


def test_an_excluded_request_is_left_alone_by_a_job(world, trip, r):
    request = queued(trip, ask(trip, r, "V01"))
    lifecycle.exclude(trip, request)
    before = stored()
    error = conflict(production.handle, job_of(trip, request))
    assert error.details == {"status": "excluded"}
    assert status_of(request) == "excluded"
    assert Component.objects.count() == 0 and stored() == before
    assert conflict(production.produce, trip, request).details == {"status": "excluded"}


def test_a_stale_job_settles_its_request_and_leaves_no_component_and_no_file(world, trip, r):
    first = queued(trip, ask(trip, r, "V01"))
    before = stored()
    # The job was made for the revision the photos were uploaded in; the trip
    # moved on before it ran.
    job = job_of(trip, first, target=(900, 600))
    moved = next_revision(trip)
    assert moved == trip.current_revision and job.revision < moved
    error = conflict(production.handle, job)
    assert error.message == "The trip changed since this result was made."
    assert error.details == {"revision": moved, "expected_revision": job.revision}
    # The request does not wait for a job of a revision nobody wants: it is
    # failed, by a compare-and-set on its own revision.
    assert status_of(first) == "failed"
    assert Component.objects.count() == 0 and stored() == before


def test_a_request_of_another_trip_is_a_mistake_of_the_caller(world, trip, r):
    request = ask(trip, r, "V01")
    with pytest.raises(ValueError, match="not a request of this trip"):
        production.produce(another_trip(), request)
    assert Component.objects.count() == 0


def test_a_job_that_names_no_request_or_no_place_is_refused_and_never_asked_again(world, trip, r):
    request = queued(trip, ask(trip, r, "V07"))
    cases = [
        ({}, "$.payload.request", "the job names no request"),
        ({"request": "not-an-id"}, "$.payload.request", "the job names no request"),
        (
            {"request": str(uuid.uuid4())},
            "$.payload.request",
            "the job names no request of this trip",
        ),
        (
            {"request": str(request.pk), "target": "wide"},
            "$.payload.target",
            "the place of the file is a width and a height in pixels",
        ),
        (
            {"request": str(request.pk), "target": [800]},
            "$.payload.target",
            "the place of the file is a width and a height in pixels",
        ),
        (
            {"request": str(request.pk), "target": [0, 100]},
            "$.payload.target",
            "the place of the file is two whole numbers of one pixel or more",
        ),
        (
            {"request": str(request.pk), "target": [800.5, 100]},
            "$.payload.target",
            "the place of the file is two whole numbers of one pixel or more",
        ),
        (
            {"request": str(request.pk), "target": [True, 100]},
            "$.payload.target",
            "the place of the file is two whole numbers of one pixel or more",
        ),
    ]
    for payload, path, message in cases:
        job = SimpleNamespace(
            id=uuid.uuid4(), trip=trip, revision=trip.current_revision, payload=payload, result={}
        )
        with pytest.raises(ApiError) as caught:
            production.handle(job)
        error = caught.value
        # A refusal is not a failure to be asked about again: the same payload
        # would be refused the same way.
        assert (error.status, error.code, error.retryable) == (422, "invalid_input", False), payload
        assert error.message == message, payload
        assert error.details == {"reason": message, "path": path}, payload
    # A job that names no request settles nothing -- there is no request. A
    # place nobody can make the file for does: nothing re-enqueues a corrected
    # job, so "queued" would be a promise nobody keeps.
    assert Component.objects.count() == 0
    assert status_of(request) == "failed"


def test_a_place_outside_the_slot_fails_its_request_before_any_file_is_read(world, trip, r):
    request = queued(trip, ask(trip, r, "V07"))
    before = stored()
    job = job_of(trip, request, target=(900, 900))
    with pytest.raises(ApiError) as caught:
        production.handle(job)
    error = caught.value
    assert (error.status, error.retryable) == (422, False)
    assert error.message == (
        "V07 is made from 2 to 4 times as wide as high; this place is 1.00 times as wide"
    )
    assert error.details == {"reason": error.message, "path": "$.payload.target"}
    assert status_of(request) == "failed" and stored() == before


def test_a_type_this_build_does_not_make_is_refused_at_the_first_attempt(world, trip, r):
    """A request the profile scheduled on a producer nobody here runs is
    refused as its own 422: the request is failed at once, and the job is
    not asked again."""
    request = knowledge.create_request(
        trip,
        item(
            "V03",
            "detail",
            {
                "subject_ref": r["cup"],
                "reference_asset_ids": [r["p01"]],
                "description": "Чашка",
            },
            subject_ref=r["cup"],
            scope_ref=r["p01"],
            source_refs=[r["p01"]],
        ),
        producer="host",
    )
    lifecycle.approve(trip, request)
    artwork._schedule(trip, request, profile=capabilities.Profile({"generated"}))
    assert status_of(request) == "queued"
    with pytest.raises(ApiError) as caught:
        production.handle(job_of(trip, request))
    error = caught.value
    assert (error.status, error.code, error.retryable) == (422, "invalid_input", False)
    assert error.message == "V03 is not made by this module"
    assert error.details == {"reason": error.message, "path": "$.type"}
    assert status_of(request) == "failed" and Component.objects.count() == 0


def test_the_reconciliation_reads_the_trip_once_what_ever_the_queue(world, trip):
    """One read of the jobs, one read of the queue, one update: the query
    count of the reconciliation is constant in how many requests wait -- one
    waiting request of the trip against five of it, the count the same."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    counts = []
    for number in (1, 5):
        user = get_user_model().objects.create_user(
            f"probe-{number}", password="a passphrase chosen for a probe"
        )
        user_trip = trip_services.create_trip(user, language="ru", consent=True)
        world.add("topic", "food", user_trip)
        files = [P.photo(size=(640, 427), seed=seed + 41) for seed in range(number)]
        for ref in add_photos(user_trip, *files):
            request = queued(
                user_trip,
                knowledge.create_request(
                    user_trip,
                    item(
                        "V01",
                        "hero",
                        {"asset_id": ref},
                        subject_ref=ref,
                        scope_ref=ref,
                        source_refs=[ref],
                    ),
                    producer="host",
                ),
            )
            production.enqueue(user_trip, request, (900, 600))
        next_revision(user_trip)
        with CaptureQueriesContext(connection) as captured:
            production.reconcile(user_trip)
        counts.append(len(captured))
    assert counts[0] == counts[1] and counts[0] == 3


def test_a_stale_expected_revision_changes_nothing(world, trip, r):
    """A read that names a revision the trip has left is refused before it
    settles anything: the reconciliation does not run for it."""
    staled = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, staled, (900, 600))
    next_revision(trip)
    with pytest.raises(ApiError) as caught:
        artwork.availability(trip, staled, expected_revision=job.revision)
    assert caught.value.status == 409
    assert status_of(staled) == "queued"


def test_the_reconciliation_fails_what_a_cancel_left_behind(world, trip, r):
    """A cancelled job's request does not wait for it: the owner's
    reconciliation fails it at the next read of the trip for production.
    A request whose job is live is not touched."""
    cancelled = queued(trip, ask(trip, r, "V01"))
    live = queued(trip, ask(trip, r, "V01", role="detail"))
    job, _made = production.enqueue(trip, cancelled, (900, 600))
    other, _made = production.enqueue(trip, live, (900, 600))
    job_services.cancel(trip, job.id)
    artwork.availability(trip, cancelled)
    assert status_of(cancelled) == "failed"
    assert status_of(live) == "queued"
    assert Job.objects.get(pk=other.pk).status == "queued"


def test_the_reconciliation_fails_what_an_advance_left_behind(world, trip, r):
    """A job staled by an advance of the revision: its request is failed by
    the reconciliation, and one whose job is on its way is left alone."""
    staled = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, staled, (900, 600))
    next_revision(trip)
    # The job was queued for the revision the trip left: it is stale.
    assert Job.objects.get(pk=job.pk).status == "stale"
    artwork.availability(trip, staled)
    assert status_of(staled) == "failed"
    # A request of the revision in force whose job is live waits.
    fresh = queued(trip, ask(trip, r, "V01", role="detail"))
    production.enqueue(trip, fresh, (900, 600))
    artwork.availability(trip, fresh)
    assert status_of(fresh) == "queued"


def test_a_failed_production_is_asked_again_through_the_one_door(world, trip, r):
    """Refuse, fail, retry: the refusal fails the request and its job, and
    ``production.retry`` moves the request back to queued and re-queues its
    job -- the runner then makes the request ready."""
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(job.id) == "failed"
    assert status_of(request) == "failed"
    assert Job.objects.get(pk=job.pk).status == "failed"
    (root() / key).write_bytes(r["one"])
    asked, made_again = production.retry(trip, request)
    assert made_again is False and asked.pk == job.pk
    assert status_of(request) == "queued"
    assert Job.objects.get(pk=job.pk).status == "queued"
    assert job_runner.execute(job.id) == "succeeded"
    assert status_of(request) == "ready"


def test_the_same_place_through_the_door_runs_the_dead_job_again(world, trip, r):
    """The place the job failed for, passed again: the door re-queues that
    job, its attempts kept. Answering the failed row as it is would queue the
    request for a job that stays dead, and the reconciliation would fail the
    request again. The runner then makes the request ready."""
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(job.id) == "failed"
    assert status_of(request) == "failed"
    (root() / key).write_bytes(r["one"])
    asked, made_again = production.retry(trip, request, (900, 600))
    assert made_again is False and asked.pk == job.pk
    assert status_of(request) == "queued"
    assert Job.objects.get(pk=job.pk).status == "queued"
    assert job_runner.execute(job.id) == "succeeded"
    assert status_of(request) == "ready"


def test_a_new_place_makes_a_new_job(world, trip, r):
    """A place that is not the one the production failed for is a new job;
    the failed one stays as it is."""
    request = queued(trip, ask(trip, r, "V07"))
    job, _made = production.enqueue(trip, request, (1600, 400))
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(job.id) == "failed"
    (root() / key).write_bytes(r["one"])
    asked, made_again = production.retry(trip, request, (1600, 500))
    assert made_again is True and asked.pk != job.pk
    assert asked.payload["target"] == [1600, 500]
    assert Job.objects.get(pk=job.pk).status == "failed"
    assert job_runner.execute(asked.id) == "succeeded"
    assert status_of(request) == "ready"


def test_the_reduced_place_of_a_header_runs_its_dead_job_again(world, trip, r):
    """A place above the type's longest side is stored reduced -- ``place_of``
    brings (1800, 600) for a header down to [1795, 598] -- so the door looks
    the job up by the place as ``place_of`` gives it: the place the job failed
    for, asked for as it was given, runs that job again, and the runner makes
    the request ready. The raw ask would miss the job and answer the dead row
    as it is, and the next reconciliation would fail the request again."""
    request = queued(trip, ask(trip, r, "V06"))
    job, _made = production.enqueue(trip, request, (1800, 600))
    assert job.payload["target"] == [1795, 598]
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(job.id) == "failed"
    assert status_of(request) == "failed"
    (root() / key).write_bytes(r["one"])
    asked, made_again = production.retry(trip, request, (1800, 600))
    assert made_again is False and asked.pk == job.pk
    assert status_of(request) == "queued"
    assert Job.objects.get(pk=job.pk).status == "queued"
    assert job_runner.execute(job.id) == "succeeded"
    assert status_of(request) == "ready"


def test_of_two_dead_jobs_the_older_place_runs_its_own_job(world, trip, r):
    """Two jobs of one request, each dead of its own place: the place asked
    for names its own job -- the older one runs again, the newer one stays as
    it is. Looking the newest job up first and comparing the raw ask with it
    would leave the request queued for the dead row it answered."""
    request = queued(trip, ask(trip, r, "V07"))
    older, _made = production.enqueue(trip, request, (1600, 400))
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(older.id) == "failed"
    (root() / key).write_bytes(r["one"])
    newer, made = production.retry(trip, request, (1600, 500))
    assert made is True and newer.pk != older.pk
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(newer.id) == "failed"
    (root() / key).write_bytes(r["one"])
    asked, made_again = production.retry(trip, request, (1600, 400))
    assert made_again is False and asked.pk == older.pk
    assert Job.objects.get(pk=older.pk).status == "queued"
    assert Job.objects.get(pk=newer.pk).status == "failed"
    assert status_of(request) == "queued"
    assert job_runner.execute(older.id) == "succeeded"
    assert status_of(request) == "ready"


def test_a_failed_request_without_a_job_gets_one_from_the_door(world, trip, r):
    """A request failed with no job of its own is not forgotten: the door
    makes the job, and the runner makes the request ready."""
    request = queued(trip, ask(trip, r, "V01"))
    lifecycle.fail(trip, request)
    assert Job.objects.filter(operation=production.OPERATION).count() == 0
    asked, made_again = production.retry(trip, request, (900, 600))
    assert made_again is True
    assert status_of(request) == "queued" and Job.objects.get(pk=asked.pk).status == "queued"
    assert job_runner.execute(asked.id) == "succeeded"
    assert status_of(request) == "ready"


def test_a_request_whose_job_gave_up_is_asked_again(world, trip, r, settings, monkeypatch):
    """A job whose attempts are used up is not live: the reconciliation fails
    its request, and the door asks for the attempt the person owes it."""
    settings.JOBS_MAX_ATTEMPTS = 1
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))

    def unavailable(*args, **fields):
        raise ApiError("provider_unreachable", "The provider did not answer.", 503, retryable=True)

    monkeypatch.setattr(lifecycle, "register_file", unavailable)
    assert job_runner.execute(job.id) == "failed"
    row = Job.objects.get(pk=job.pk)
    assert row.status == "failed" and row.retry_after is None
    artwork.availability(trip, request)
    assert status_of(request) == "failed"
    monkeypatch.undo()
    asked, _made_again = production.retry(trip, request)
    assert status_of(request) == "queued"
    assert Job.objects.get(pk=asked.pk).status == "queued"
    assert job_runner.execute(asked.id) == "succeeded"
    assert status_of(request) == "ready"


def test_a_settle_is_fenced_by_the_lease(world, trip, r):
    """A worker that lost the job settles nothing: the row no longer runs
    under its lease -- another worker took it, and it is the one that
    produces, or the reconciliation that decides."""
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    record = job_runner.claim(job.id, "worker-a")
    assert record is not None and record.lease_owner == "worker-a"
    # The lease was lost and the job was taken: still running, under another.
    Job.objects.filter(pk=job.id).update(lease_owner="worker-b")
    # The worker finishes anyway: its refusal is real, its settle is not.
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    with pytest.raises(ApiError) as caught:
        production.handle(record)
    assert (caught.value.status, caught.value.retryable) == (422, False)
    assert status_of(request) == "queued"
    assert Job.objects.get(pk=job.id).status == "running"


def test_a_retryable_failure_leaves_the_request_queued(world, trip, r, monkeypatch):
    request = queued(trip, ask(trip, r, "V01"))
    before = stored()

    def retryable(*args, **fields):
        raise ApiError("provider_unreachable", "The provider did not answer.", 503, retryable=True)

    monkeypatch.setattr(lifecycle, "register_file", retryable)
    with pytest.raises(ApiError) as caught:
        production.handle(job_of(trip, request))
    assert (caught.value.status, caught.value.retryable) == (503, True)
    monkeypatch.undo()
    # Another attempt may pass where this one failed: the request waits.
    assert status_of(request) == "queued" and stored() == before


def test_the_handler_returns_what_the_job_should_keep(world, trip, r):
    request = queued(trip, ask(trip, r, "V01"))
    result = production.handle(job_of(trip, request))
    made = lifecycle.component_of(request)
    assert result == {"component": str(made.id), "content_hash": made.content_hash}
    assert status_of(request) == "ready" and Component.objects.count() == 1


def test_the_production_is_the_handler_of_its_operation():
    assert production.OPERATION == "produce_component"
    assert production.OPERATION in job_registry.OPERATIONS
    assert job_registry.handler_for(production.OPERATION) is production.handle


def test_the_production_of_a_request_is_one_job_for_one_work(world, trip, r):
    request = queued(trip, ask(trip, r, "V07"))
    job, made = production.enqueue(trip, request, (1600, 400))
    assert made is True
    assert (job.operation, job.revision, job.trip_id) == (
        production.OPERATION,
        trip.current_revision,
        trip.pk,
    )
    assert job.payload == {"request": str(request.pk), "target": [1600, 400]}
    # The same ask again is the same job: one row, made once.
    again, made_again = production.enqueue(trip, request, (1600, 400))
    assert again.pk == job.pk and made_again is False
    # A place the type does not take is 422 from the ask, and makes no job.
    with pytest.raises(ApiError, match="V07 is made from") as refused_place:
        production.enqueue(trip, request, (900, 900))
    assert (refused_place.value.status, refused_place.value.retryable) == (422, False)
    assert Job.objects.filter(operation=production.OPERATION).count() == 1


def test_a_job_is_asked_for_a_queued_request_of_the_revision_in_force(world, trip, r):
    """The ask is the one door: it takes a request that is approved and
    schedules it here, or one that is queued already, always of the revision
    in force, and passes that revision to the job: a job is never made for a
    revision the trip has left."""
    approved = lifecycle.approve(trip, ask(trip, r, "V07", role="hero"))
    job, made = production.enqueue(trip, approved, (1600, 400))
    assert made is True and status_of(approved) == "queued"
    assert job.revision == trip.current_revision
    assert job.payload == {"request": str(approved.pk), "target": [1600, 400]}
    # A request of another revision than the one in force is refused.
    candidate = ask(trip, r, "V07", role="scene")
    lifecycle.approve(trip, candidate)
    artwork._schedule(trip, candidate)
    next_revision(trip)
    error = conflict(production.enqueue, trip, candidate, (1600, 400))
    assert error.details == {
        "revision": trip.current_revision,
        "request_revision": trip.current_revision - 1,
    }
    # The revision of the request is the one the job is made for.
    fresh = queued(trip, ask(trip, r, "V07", role="scene"))
    job, made = production.enqueue(trip, fresh, (1600, 400))
    assert made is True and job.revision == trip.current_revision


def test_a_refused_place_is_an_api_error_before_any_row_is_locked(world, trip, r):
    """A place the type does not take is 422 from the ask, decided before
    any row is locked: such a request cannot be produced by the public
    functions."""
    approved = lifecycle.approve(trip, ask(trip, r, "V07", role="hero"))
    before = stored()
    with pytest.raises(ApiError) as caught:
        production.enqueue(trip, approved, (900, 900))
    error = caught.value
    assert (error.status, error.code, error.retryable) == (422, "invalid_input", False)
    assert error.details["path"] == "$.target"
    assert status_of(approved) == "approved" and Component.objects.count() == 0
    with pytest.raises(ApiError):
        production.retry(trip, approved, (900, 900))
    assert stored() == before


def test_no_public_function_leaves_a_request_queued_without_a_job(world, trip, r):
    """Schedule is the ask's own move now, and no public door leaves a
    request queued without a job: the ask of an approved request makes the
    job with the move, and a refused place leaves the request approved with
    none. A queued request without a job -- the state only the lifecycle's
    own move makes -- is produced by no public function as it stands: the
    runner has no job of it to run, and the ask is what gives it one."""
    request = lifecycle.approve(trip, ask(trip, r, "V01"))
    lifecycle.schedule(trip, request)
    assert status_of(request) == "queued"
    assert not Job.objects.filter(operation=production.OPERATION).exists()
    # The door never leaves the state: an approved request comes out of the
    # ask queued, with its job beside it.
    approved = lifecycle.approve(trip, ask(trip, r, "V01", role="detail"))
    job, made = production.enqueue(trip, approved, (900, 600))
    assert made is True and Job.objects.get(pk=job.pk).status == "queued"
    assert status_of(approved) == "queued"
    # And the ask is the way out for the state itself: it makes the job,
    # and the runner then makes the request ready.
    asked, made_again = production.enqueue(trip, request, (900, 600))
    assert made_again is True and Job.objects.get(pk=asked.pk).status == "queued"
    assert job_runner.execute(asked.id) == "succeeded"
    assert status_of(request) == "ready"


def test_schedule_and_retry_are_not_public_on_the_services():
    """The services' own moves are named by the doors that use them (E2):
    ``schedule`` is the ask's move, ``retry`` the door back in's -- no public
    name of either is left on the module, so no caller outside the doors can
    move a request to queued without the job that makes it."""
    assert "schedule" not in artwork.__all__ and "retry" not in artwork.__all__
    assert getattr(artwork, "schedule", None) is None
    assert getattr(artwork, "retry", None) is None
    assert artwork._schedule.__name__ == "_schedule"
    assert artwork._retry.__name__ == "_retry"


def test_an_approved_request_that_cannot_be_made_leaves_no_job_row(world, trip, r):
    """The ask makes the job before it locks the request: an approved request
    that cannot be made gets the 409 under the lock, and the job it already
    made is rolled back with the transaction -- no row is left for a worker
    to pick up, and the request stays approved."""
    approved = lifecycle.approve(trip, ask(trip, r, "V10", role="detail"))
    ObjectCandidate.objects.filter(pk=Ref.parse(r["cup"]).id).update(active=False)
    before = stored()
    error = conflict(production.enqueue, trip, approved, (900, 600))
    assert (error.status, error.retryable) == (409, False)
    assert error.details["status"] == "approved"
    assert ("$.payload.object_ref", "ref") in codes(error.details["problems"])
    assert status_of(approved) == "approved"
    assert Job.objects.filter(operation=production.OPERATION).count() == 0
    assert Component.objects.count() == 0 and stored() == before


def test_the_doors_lock_the_trip_first_and_make_the_job_before_the_request(world, trip, r):
    """The one order of the locks, read on the statements the doors send (E3,
    in the manner of the catalog's own lock test): in the ask and in the door
    back in the first FOR UPDATE is the trip's row; in the ask the job is
    made before the request's row is locked -- a refusal under the lock rolls
    the job back with the transaction, as the proof beside this test shows."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    request = queued(trip, ask(trip, r, "V01"))
    with CaptureQueriesContext(connection) as captured:
        production.enqueue(trip, request, (900, 600))
    sqls = [query["sql"] for query in captured.captured_queries]
    for_update = [sql for sql in sqls if "FOR UPDATE" in sql]
    assert for_update and 'FROM "trips_trip"' in for_update[0]
    insert = sqls.index(next(sql for sql in sqls if 'INSERT INTO "jobs_job"' in sql))
    lock = sqls.index(
        next(sql for sql in sqls if 'FOR UPDATE OF "catalog_componentrequest"' in sql)
    )
    assert insert < lock

    job = Job.objects.get(operation=production.OPERATION)
    key = asset_row(trip, r["p01"]).original_key
    (root() / key).write_bytes(r["two"])
    assert job_runner.execute(job.id) == "failed"
    (root() / key).write_bytes(r["one"])
    with CaptureQueriesContext(connection) as captured:
        production.retry(trip, request)
    sqls = [query["sql"] for query in captured.captured_queries]
    for_update = [sql for sql in sqls if "FOR UPDATE" in sql]
    assert for_update and 'FROM "trips_trip"' in for_update[0]


def test_the_runner_makes_the_component_of_a_real_job(world, trip, r):
    """The whole road: the request scheduled, the job asked for, the runner
    claims it, the handler makes the file and fails the request's waiting,
    the runner keeps what the handler returned."""
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    outcome = job_runner.execute(job.id)
    assert outcome == "succeeded"
    made = lifecycle.component_of(request)
    assert made is not None and status_of(request) == "ready"
    assert Job.objects.get(pk=job.pk).result == {
        "component": str(made.id),
        "content_hash": made.content_hash,
    }
    assert Job.objects.get(pk=job.pk).status == "succeeded"


def test_a_redelivery_answers_what_an_earlier_attempt_kept_and_makes_nothing_twice(
    world, trip, r, monkeypatch
):
    """A redelivered message for a job whose earlier attempt had already made
    the component: the handler answers what the checkpoint kept, and makes
    nothing twice. The checkpoint is written the way
    ``jobs.services.checkpoint`` writes it -- nothing of this build's own
    roads writes one before a file today (ADR-0049, item 3)."""
    request = queued(trip, ask(trip, r, "V01"))
    job, _made = production.enqueue(trip, request, (900, 600))
    component = production.produce(trip, request, target=(900, 600))
    record = job_runner.claim(job.id, "worker-a")
    job_services.checkpoint(
        record, {"component": str(component.pk), "content_hash": component.content_hash}
    )
    before = stored()

    def not_twice(*args, **kwargs):
        raise AssertionError("a redelivery of a job makes nothing twice")

    monkeypatch.setattr(production, "produce", not_twice)
    assert production.handle(record) == {
        "component": str(component.pk),
        "content_hash": component.content_hash,
    }
    assert Component.objects.count() == 1 and stored() == before


def test_a_checkpoint_that_stands_no_more_is_not_answered(world, trip, r):
    # What an attempt kept that did not stand: no component of that name, or
    # none of this request. The job makes its request.
    for kept in (
        {"component": str(uuid.uuid4()), "content_hash": "0" * 64},
        {"component": "not-an-id"},
        {},
    ):
        request = queued(trip, ask(trip, r, "V01", role="detail"))
        job = job_of(trip, request)
        job.result = kept
        result = production.handle(job)
        assert result["component"] == str(lifecycle.component_of(request).pk)


# --- What a photo is named by ------------------------------------------------------


def test_a_photo_is_named_by_an_asset_reference_of_this_trip(world, trip, r):
    # The upload service wrote the rows, so the wrongness a record can carry
    # is the wrongness the product can hold: a reference of another kind, a
    # word that is no reference, and a photo that is not there.
    for not_a_photo in ("object:cup", "topic:food", "nonsense", ""):
        assert refusal(production.photo_of, trip.id, not_a_photo, trip.current_revision) == (
            "a photo is named by an asset reference"
        ), not_a_photo
    assert refusal(production.photo_of, trip.id, "asset:none", trip.current_revision) == (
        "asset:none is not a photo of this trip that is in force"
    )
    assert (
        production.photo_of(trip.id, r["p01"], trip.current_revision).key
        == asset_row(trip, r["p01"]).original_key
    )


def test_a_photo_that_is_removed_is_not_a_photo_of_this_trip(world, trip, r):
    # A removed photo stays as a row that says removed (PR-04): a reference to
    # it is inactive, never missing.
    Asset.objects.filter(pk=Ref.parse(r["p01"]).id, trip=trip).update(
        active=False, removed_at=timezone.now()
    )
    assert refusal(production.photo_of, trip.id, r["p01"], trip.current_revision) == (
        f"{r['p01']} is not a photo of this trip that is in force"
    )
    # What it would be made from cannot even be asked for: a request that
    # cites a photo that is not in force is refused when it is stored.
    with pytest.raises(ApiError) as caught:
        knowledge.create_request(
            trip,
            item(
                "V01",
                "detail",
                {"asset_id": r["p01"]},
                subject_ref=r["p01"],
                scope_ref=r["p01"],
                source_refs=[r["p01"]],
            ),
            producer="host",
        )
    assert ("$.subject_ref", "ref") in codes(caught.value.details["problems"])


# --- The cutout --------------------------------------------------------------------


def test_a_cutout_is_made_only_while_a_licensed_local_model_runs_here(
    world, trip, r, tmp_path, settings
):
    settings.ART_MODEL_CACHE = None
    segmentation.refresh()
    request = lifecycle.approve(trip, ask(trip, r, "V02"))
    # No segmenter: not scheduled, not made, and nothing stands in for it.
    error = conflict(artwork._schedule, trip, request)
    assert error.details["problems"] == [
        {
            "path": "$.type",
            "code": "capability",
            "message": "V02 is made by cutout, which has no producer here",
        }
    ]
    before = stored()
    assert conflict(production.produce, trip, request).details["status"] == "approved"
    assert Component.objects.count() == 0 and stored() == before
    assert rules.rule("V02").fallbacks == ("V01", "V10")

    # A licensed model in the cache and an adapter for it: made, with a real alpha.
    settings.ART_MODEL_CACHE = tmp_path
    P.fill_cache(tmp_path)
    segmentation.register("stand-in", P.StandIn)
    try:
        segmentation.refresh()
        assert artwork._schedule(trip, request).status == "queued"
        component = production.produce(trip, request, target=(600, 600))
        assert (component.origin, component.production_version) == (Origin.PHOTO_CROP, "cutout@1")
        assert component.geometry["alpha"] is True and component.geometry["model"] == "stand-in"
        assert component.provenance == {
            "producer": "host",
            "input_hash": P.sha256(r["one"]),
            "model_id": "local/stand-in@1",
        }
        shown = P.opened(read(component.file_key))
        assert shown.mode == "RGBA" and shown.getchannel("A").getextrema() == (0, 255)
        assert images.metadata(read(component.file_key)) == {}
    finally:
        segmentation.unregister("stand-in", P.StandIn)
        segmentation.refresh()


def test_an_alpha_that_is_a_crop_is_refused_and_its_request_fails(
    world, trip, r, tmp_path, settings
):
    settings.ART_MODEL_CACHE = tmp_path
    P.fill_cache(tmp_path)

    def rectangle(model=None):
        return P.StandIn(model, shape="rectangle")

    segmentation.register("stand-in", rectangle)
    try:
        segmentation.refresh()
        request = lifecycle.approve(trip, ask(trip, r, "V02"))
        assert artwork._schedule(trip, request).status == "queued"
        before = stored()
        with pytest.raises(ApiError, match="that is a crop, not a cutout") as caught:
            production.handle(job_of(trip, request, target=(600, 600)))
        assert (caught.value.status, caught.value.retryable) == (422, False)
        assert status_of(request) == "failed"
        assert Component.objects.count() == 0 and stored() == before
    finally:
        segmentation.unregister("stand-in", rectangle)
        segmentation.refresh()
