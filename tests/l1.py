"""Helpers of the tests of L1 (PR-08).

The gateway of PR-06/07 is stood in for, because a lane writes and tests its
module before it exists -- and the assets service too, but only where a test
needs it: the readable photo ids of the handoff fixtures (``asset:p01``), and
trips of many photos that are not worth a row and a file each (the 18- and
200-photo counts of the barrier). The real road of PR-04 exists on this lane
and is exercised, with real ``Asset`` rows and real bytes, by the tests of the
real road (``tests/test_l1_pipeline.py``, ``tests/test_l1_barrier.py``);
``Photos`` stands in for the one function of it a test of another lane's
planner reads (``trips.services.assets_ready``) when it runs without real
``Asset`` rows:

* ``Photos`` -- the active photos of the trips of a test, as
  ``trips.services.assets_ready`` hands them over (oldest first), installed
  over that one function with ``monkeypatch``;
* ``Gateway`` -- ``gateway.complete``: it keeps each prompt it was asked, reads
  the answer as the gateway does (one strict JSON object, then the service
  validators it was given) and raises otherwise;
* ``Task`` -- a job as its handler sees it (``jobs.interface.Job``);
* ``Upload``, ``add_photos``, ``remove_photo`` -- the real road: files as
  ``trips.services.add_assets`` reads them, and the service itself.

The outputs under ``fixtures/handoff/l1`` are synthetic too (``cases.json``).
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from django.db import transaction
from django.utils import timezone
from PIL import Image

from tests import handoff
from travelbook.contracts.parsing import parse_output
from travelbook.contracts.problems import Problem, refusal
from travelbook.core.storage import LocalStorage
from travelbook.gateway.interface import Answer, Prompt
from travelbook.knowledge.models import Evidence, PhotoAnalysis
from travelbook.trips import services as trips_services
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import Revision, Trip

FIXTURES = Path(__file__).with_name("fixtures") / "handoff" / "l1"
# The model the tests say L1 runs under; no model is called.
MODEL = "fixture:l1"

P01, P02 = "asset:p01", "asset:p02"

# The analysis of one photo runs outside any transaction -- a paid call must
# not hold the row lock of the trip (spec/01) -- and the handler refuses one.
# Every test that runs a handler, the barrier or the overlay command opens its
# own transaction: one marker here, so that the rule is written once.
outside = pytest.mark.django_db(transaction=True)


def cases() -> list[dict]:
    """The case specifications as the fixtures carry them."""
    book = json.loads((FIXTURES / "cases.json").read_bytes())
    assert book["label"] == "SYNTHETIC TEST ONLY"
    return book["cases"]


def case(name: str) -> dict:
    """One fixture file of ``fixtures/handoff/l1``."""
    return json.loads((FIXTURES / name).read_bytes())


def codes(problems) -> list[tuple[str, str]]:
    """``(path, code)`` of each problem, as an object or as it was sent as JSON."""
    found = []
    for problem in problems:
        if isinstance(problem, Problem):
            found.append((problem.path, problem.code))
        else:
            found.append((problem["path"], problem["code"]))
    return found


def for_photo(output: Mapping, asset_ref: str) -> dict:
    """An output of the fixtures with another photo analysed: its ``asset_id``
    and every reference to the photo of the fixture name the other one."""
    found = copy.deepcopy(dict(output))
    return handoff.substitute(found, {found["asset_id"]: asset_ref})


def png(width=640, height=480, color=(118, 136, 96)) -> bytes:
    """A synthetic image of one colour: nobody's photo."""
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def key_of(trip_id, category: str, suffix: str = "png") -> str:
    """A key of the private storage that names nothing on disk."""
    return f"{trip_id}/{category}/{uuid.uuid4()}.{suffix}"


def move_on(trip) -> int:
    """Move a trip to its next revision, with the limits in force as its
    revision keeps them (``trips.limits.current``), as the services of PR-05
    do: a reader of the revision gets the real limits, never an empty
    budget -- an empty ``limits`` hides a budget rule from a test built on
    this helper."""
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(
            trip=trip, number=number, reason=Revision.Reason.CREATED, limits=as_json(current())
        )
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    return trips_services.revision_in_force(trip).number


def delete_trip(trip) -> None:
    """A trip deleted by its owner: the tombstone first, then the rows."""
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()


def counts(trip) -> tuple[int, ...]:
    """How many records a trip has: observations, objects, evidence, requests
    (of L1 and of the host), analyses accepted, analyses failed."""
    return (
        trip.observation_set.count(),
        trip.objectcandidate_set.count(),
        Evidence.objects.filter(trip=trip).count(),
        trip.component_requests.count(),
        PhotoAnalysis.objects.filter(trip=trip, status="accepted").count(),
        PhotoAnalysis.objects.filter(trip=trip, status="failed").count(),
    )


class Photos:
    """The active photos of the trips of a test, as
    ``trips.services.assets_ready`` and ``trips.services.assets_active`` hand
    them over (active, normalised, oldest first) -- a stand-in, installed over
    those two functions with ``monkeypatch``.

    The real road of PR-04 is on this lane and is walked wherever it is
    cheap: all of ``tests/test_l1_progress.py`` and every small test of
    ``tests/test_l1_barrier.py`` use real ``Asset`` rows and real bytes. The
    tests that keep this stand-in need what the real road cannot give:

    * ``tests/test_l1_pipeline.py`` and ``tests/test_l1_overlay.py`` -- the
      outputs of the fixtures name their photos by readable ids
      (``asset:p01``, ``asset:pe01``), and an ``Asset`` row is named by its
      UUID, so the readable id is let to exist here;
    * ``tests/test_l1_barrier.py`` -- the two scale tests (18 and 200 photos)
      count rows that nobody reads and nobody opens.

    The photos of a trip are held as dicts in memory, so that a test of the
    planner can run without real ``Asset`` rows. The rows of ``trips.Asset``
    are what production serves; a test on real rows creates them directly.
    """

    def __init__(self):
        self.by_trip: dict = {}

    def add(self, trip, ident, *, root=None, data=None, **changes) -> dict:
        """Let the trip have the photo ``asset:<ident>``. With ``root`` its
        proxy is stored for real."""
        suffix = changes.get("format", "png")
        if root is not None:
            proxy_key = LocalStorage(root).save(
                trip.id, "proxy", data if data is not None else png(), suffix
            )
        else:
            proxy_key = key_of(trip.id, "proxy", suffix)
        asset = {
            "id": ident,
            "proxy_key": proxy_key,
            "width": 640,
            "height": 480,
            "format": suffix,
            "content_hash": hashlib.sha256(f"{trip.id}:{ident}".encode()).hexdigest(),
        } | changes
        self.by_trip.setdefault(trip.id, []).append(asset)
        return asset

    def ready(self, trip) -> list[dict]:
        return list(self.by_trip.get(trip.id, []))

    def remove(self, trip, asset) -> None:
        """The owner removed a photo: it is no longer active."""
        self.by_trip[trip.id].remove(asset)

    def install(self, monkeypatch) -> None:
        """Answer for ``trips.services.assets_ready`` and for
        ``trips.services.assets_active`` (every photo of the stand-in is a
        ready one) for the time of the test. The real functions exist on this
        lane (PR-04); the stand-in stays for the readable ids of the fixtures
        and for the scale tests, and the real road is tested where real
        ``Asset`` rows are made. A test that stands it in for dicts runs its
        planner without real ``Asset`` rows; a test on real rows does not
        install this stand-in at all."""
        monkeypatch.setattr(trips_services, "assets_ready", self.ready)
        monkeypatch.setattr(trips_services, "assets_active", self.ready)


class Gateway:
    """Stands in for ``gateway.complete``.

    Each call takes the next output. Text or bytes are read as the gateway
    reads them (one strict JSON object); a mapping is the answer as it is; a
    callable is given the prompt and what it returns is the output; an
    exception is raised. Then the validators the layer gave are run, and the
    answer is refused when they find something -- as the gateway refuses after
    its one repair.
    """

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.asked: list[Prompt] = []
        self.schemas: list[str | None] = []
        self.answers: list[Answer] = []
        self.held_checks: list[object] = []

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.asked.append(prompt)
        self.schemas.append(schema)
        self.held_checks.append(still_held)
        if not self.outputs:
            raise AssertionError("the model was asked once more than the test answers")
        output = self.outputs.pop(0)
        if isinstance(output, BaseException):
            raise output
        if callable(output):
            output = output(prompt)
        answer = self.read(output)
        problems = list(validate(answer)) if validate is not None else []
        if problems:
            raise refusal(problems)
        if still_held is not None and job is not None:
            still_held(job)
        answer = Answer(
            data=answer,
            model_call_id=uuid.uuid4(),
            usage={"input_tokens": 1000, "output_tokens": 100},
            cost_usd=None,
        )
        self.answers.append(answer)
        return answer

    @staticmethod
    def read(output) -> dict:
        if isinstance(output, bytes | str):
            return parse_output(output)
        return copy.deepcopy(dict(output))

    @property
    def calls(self) -> int:
        return len(self.asked)


@dataclass
class Task:
    """A job as its handler sees it (``jobs.interface.Job``): its trip, the
    revision it was made for, the photo in its payload, and the attempt."""

    trip: object
    asset_ref: str
    revision: int = 1
    attempts: int = 1
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    # The rest of the interface: what an earlier attempt kept (nothing here --
    # a redelivery is tested against a real row), and the lease of the worker
    # that holds the job (no worker holds a stand-in, so nothing of it is
    # checkpointed).
    result: dict = field(default_factory=dict)
    lease_owner: str = ""

    @property
    def payload(self) -> dict:
        return {"asset_ref": self.asset_ref}


class Upload:
    """A file as ``trips.services.add_assets`` reads it: a name and its bytes."""

    def __init__(self, name: str, data: bytes):
        self.name = name
        self.size = len(data)
        self._data = data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def add_photos(trip, *files: Upload) -> list[dict]:
    """Photos on the real road of PR-04: ``trips.services.add_assets`` with
    real bytes. What the answer accepted, in the order of the files."""
    answer = trips_services.add_assets(
        trip.owner, trip.id, files, idempotency_key=str(uuid.uuid4())
    )
    assert answer.status == 201, answer.body
    return answer.body["accepted"]


def remove_photo(trip, asset_id: str) -> None:
    """The owner removes one photo on the real road: the row stays and says
    removed, and the trip gets its next revision."""
    answer = trips_services.remove_asset(
        trip.owner, trip.id, asset_id, idempotency_key=str(uuid.uuid4())
    )
    assert answer.status == 200, answer.body


__all__ = [
    "FIXTURES",
    "MODEL",
    "P01",
    "P02",
    "Gateway",
    "Photos",
    "Task",
    "Upload",
    "add_photos",
    "case",
    "cases",
    "codes",
    "counts",
    "delete_trip",
    "for_photo",
    "key_of",
    "move_on",
    "outside",
    "png",
    "remove_photo",
]
