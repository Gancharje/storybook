"""Helpers of the tests of L1 (PR-08).

The photos are synthetic images made here. The gateway of PR-06/07 does not
exist on this lane yet and is stood in for (``Gateway``); the assets service
of PR-04 exists, and ``Photos`` stands in for the one function of it a test
of another lane's planner reads (``trips.services.assets_ready``) when it
runs without real ``Asset`` rows:

* ``Photos`` -- the active photos of the trips of a test, as
  ``trips.services.assets_ready`` hands them over (oldest first), installed
  over that one function with ``monkeypatch``;
* ``Gateway`` -- ``gateway.complete``: it keeps each prompt it was asked, reads
  the answer as the gateway does (one strict JSON object, then the service
  validators it was given) and raises otherwise;
* ``Task`` -- a job as its handler sees it (``jobs.interface.Job``).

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
    """A stand-in for ``trips.services.assets_ready``: it holds the photos of
    a trip as dicts in memory, so that a test of the planner can run without
    real ``Asset`` rows. The rows of ``trips.Asset`` are what production
    serves; a test on real rows creates them directly."""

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
        """Answer for ``trips.services.assets_ready`` -- that one function,
        which exists and reads ``Asset`` rows. A test that stands it in for
        dicts runs its planner without real ``Asset`` rows; a test on real
        rows does not install this stand-in at all."""
        monkeypatch.setattr(trips_services, "assets_ready", self.ready, raising=False)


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

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None) -> Answer:
        self.asked.append(prompt)
        self.schemas.append(schema)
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

    @property
    def payload(self) -> dict:
        return {"asset_ref": self.asset_ref}


__all__ = [
    "FIXTURES",
    "MODEL",
    "P01",
    "P02",
    "Gateway",
    "Photos",
    "Task",
    "case",
    "cases",
    "codes",
    "counts",
    "delete_trip",
    "for_photo",
    "key_of",
    "move_on",
    "png",
]
