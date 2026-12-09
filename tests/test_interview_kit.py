"""Helpers of the tests of the interview (PR-11); no tests of its own.

The photos are real: uploaded through the assets service (``add`` and
``upload`` of ``tests.test_assets_services``), analysed and grouped by the real
jobs of L1 and L2 against stand-ins of the gateway. The plan is made through
``interview.planning.apply`` from the synthetic outputs under
``fixtures/handoff/l3`` and ``fixtures/interview``: hand-authored for tests, not
the output of a live model and not anybody's memories. No model is called.

``Book`` is one such trip: its photos, its topics, the readable ids of the
fixtures as aliases for the canonical ones, and the plan applied to it.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from tests import handoff
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import Gateway, Task, for_photo
from tests.l2 import Model, cover
from tests.l2 import run as grouped_by
from tests.l3 import MODEL as L3_MODEL
from tests.l3 import PROVENANCE, answer, case
from tests.l3 import models_in_settings as models_in_settings
from tests.test_assets_services import add, upload
from travelbook.core.errors import ApiError
from travelbook.interview import l3, planning, services
from travelbook.knowledge import grouping, l1_job, refs
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips

FIXTURES = Path(__file__).with_name("fixtures") / "interview"

# The readable ids of the fixtures, as ``tests.l3`` names them too.
TOPIC, STREET, MEMORY = "topic:food", "topic:street", "memory:m01"
P01, P02, P03 = "asset:p01", "asset:p02", "asset:p03"
PHOTOS = ("landscape.jpg", "portrait.png", "blocks.png")

__all__ = [
    "FIXTURES",
    "MEMORY",
    "P01",
    "P02",
    "P03",
    "PHOTOS",
    "STREET",
    "TOPIC",
    "Book",
    "book",
    "counts",
    "current",
    "delta",
    "first_option",
    "new_key",
    "option",
    "refused",
    "say",
    "session_of",
    "skip",
    "spicy",
    "synthetic",
    "waiting",
    "walk",
]


def new_key() -> str:
    """A key for one command."""
    return uuid.uuid4().hex


def synthetic(name: str) -> dict:
    """One synthetic output of L3 under ``fixtures/interview``, with its label."""
    document = json.loads((FIXTURES / name).read_bytes())
    assert document["label"] == "SYNTHETIC TEST ONLY", name
    return document["l3"]


class Book:
    """A trip with real photos, analysed and grouped, ready for a plan."""

    def __init__(self, trip):
        self.trip = trip
        # The references of the photos, oldest first.
        self.uploads: list[str] = []
        self.aliases: dict[str, str] = {}

    # --- made -------------------------------------------------------------------

    def add_photos(self, *names: str) -> list[str]:
        """Add real photos to the trip through the assets service; their
        references, oldest first."""
        accepted = add(self.trip.owner, self.trip, *(upload(name) for name in names))
        assert accepted.status == 201, accepted.body
        added = [f"asset:{row['asset_id']}" for row in accepted.body["accepted"]]
        self.uploads.extend(added)
        # The photos moved the trip to its next revision: the instance follows.
        self.trip.refresh_from_db()
        return added

    def analyse(self, refs) -> None:
        """Analyse each photo with the real job of L1, against a stand-in of
        the gateway that answers with the synthetic analysis of the handoff."""
        for ref in refs:
            output = for_photo(handoff.example("l1"), ref)
            job = Task(self.trip, ref, revision=self.trip.current_revision)
            l1_job.make_handler(Gateway(output), model_id=L1_MODEL)(job)

    def extend(self, *names: str) -> Book:
        """Add photos and analyse them."""
        self.analyse(self.add_photos(*names))
        return self

    def begin(self, groups=None, *names: str) -> Book:
        """Upload the photos, analyse each with the job of L1, and group them:
        by default two photos in two topics -- ``food`` with both, ``street``
        with the second -- as the example of the handoff has them."""
        self.extend(*(names or PHOTOS[:2]))
        self.group(self.topics_by_default() if groups is None else groups)
        return self

    def topics_by_default(self) -> list[list[str]]:
        """Two topics: every photo in the first, the second photo in the other."""
        return [self.uploads, self.uploads[1:]]

    def group(self, groups) -> None:
        """Group the photos of the trip: ``groups`` is the photos of one topic,
        or a list of the photos of each topic."""
        if groups and isinstance(groups[0], str):
            groups = [groups]
        every = self.uploads
        grouped_by(
            self.trip,
            Model(lambda prompt: cover(every, groups)),
            revision=self.trip.current_revision,
        )
        self.topics = list(grouping.topics_in_force(self.trip))
        named = (str(refs.topic_ref(topic)) for topic in self.topics)
        self.aliases = dict(zip((TOPIC, STREET), named, strict=False))
        self.aliases.update(zip((P01, P02, P03), self.uploads, strict=False))

    def photos_of(self) -> dict[str, object]:
        """``{reference: the photo}`` of the trip, oldest first."""
        return {f"asset:{photo.id}": photo for photo in trips.assets_ready(self.trip)}

    def plan(self, *funnels: dict, active=None, backlog=()):
        """Apply a plan of ``funnels`` to the trip -- every displayed funnel of
        them active, unless ``active`` names them -- and return the plan."""
        versions = l3.Versions.current(L3_MODEL)
        return planning.apply(
            self.trip,
            answer(list(funnels), active=active, backlog=backlog),
            model_call_ids=[uuid.uuid4()],
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        ).plan

    def funnels(self, name: str) -> dict[str, dict]:
        """The funnels of a fixture of ``fixtures/interview`` by their local id,
        with the canonical references."""
        return {funnel["local_id"]: funnel for funnel in self.own(name)["funnels"]}

    def planned(self, name: str, *locals: str) -> Book:
        """Apply a fixture of ``fixtures/interview`` to the trip: its funnels
        ``locals`` active, in that order."""
        funnels = self.funnels(name)
        self.plan(*(funnels[local] for local in locals), active=list(locals))
        return self

    def fixtured(self, name: str) -> dict:
        """A fixture of ``fixtures/handoff/l3`` with the canonical references."""
        return handoff.substitute(case(name), self.aliases)

    def own(self, name: str) -> dict:
        """A fixture of ``fixtures/interview`` with the canonical references."""
        return handoff.substitute(synthetic(name), self.aliases)

    def remember(self, text: str = "Долго ждали на вокзале"):
        """A memory of the trip, made from a story the person gave through the
        interview itself; its canonical reference under ``memory:m01``."""
        kept = services.story(self.trip, text=text, idempotency_key=new_key())
        memory = knowledge.record_memory(
            self.trip,
            summary="Дорога домой",
            answer_refs=[f"answer:{kept['answer_id']}"],
            claims=[],
            topic_refs=[self.aliases[TOPIC]],
            event_asset_ids=[],
            context_asset_ids=[],
            visual_constraints=[],
            priority="normal",
            provenance_value=PROVENANCE,
        )
        self.aliases[MEMORY] = str(refs.memory_ref(memory))
        return memory


@pytest.fixture
def book(trip) -> Book:
    """A trip of two analysed photos, grouped into the topics ``food`` and
    ``street``, with no plan yet."""
    return Book(trip).begin()


@pytest.fixture
def spicy(book) -> Book:
    """``book`` with the plan of ``pe-07`` applied: one funnel about food.
    Its first stage offers a taste, a price, a ``not_tried`` and an
    ``unknown``; its second, a multiple choice, states that some dishes were
    too spicy for the whole topic and drafts a pictogram that cites that claim
    (``claim:option0``); then a photo is chosen and a cue is given."""
    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return book


# --- Walking through an interview ---------------------------------------------


def current(book_or_trip) -> dict | None:
    """What is shown now."""
    return services.interaction(getattr(book_or_trip, "trip", book_or_trip))


def say(book, shown: dict | None = None, *, key: str | None = None, **choice) -> dict:
    """Answer what is shown now, as the screen sends it: the interaction and
    its version, and the revision the screen carried."""
    shown = shown if shown is not None else current(book)
    assert shown is not None, "nothing is shown"
    return services.answer(
        book.trip,
        interaction_id=shown["interaction_id"],
        question_version=shown["question_version"],
        expected_revision=shown["revision"],
        idempotency_key=key or new_key(),
        **choice,
    )


def option(book, ident: str, **given) -> dict:
    """Choose the option ``ident`` of what is shown now."""
    return say(book, option_ids=[ident], **given)


def skip(book, status: str = "skip", **given) -> dict:
    """Leave what is shown now unanswered."""
    return say(book, status=status, **given)


def walk(book, choose) -> list[dict]:
    """Answer every prompt the plan shows, as ``choose(shown)`` says for each;
    the prompts seen, in order."""
    seen = []
    while (shown := current(book)) is not None:
        assert shown["interaction_id"] not in [earlier["interaction_id"] for earlier in seen]
        seen.append(shown)
        say(book, shown, **choose(shown))
    return seen


def first_option(shown: dict) -> dict:
    """Something the prompt offers: its first option, its first photo, or words."""
    if shown["options"]:
        return {"option_ids": [shown["options"][0]["id"]]}
    if shown["photos"]:
        return {"asset_id": shown["photos"][0]["ref"]}
    return {"text": "Своими словами."}


def refused(call, code: str, status: int = 409, /, *args, **kwargs) -> ApiError:
    """``call(*args, **kwargs)`` is refused with ``code`` and ``status``, and is
    not retryable; the refusal itself, for what its details say."""
    with pytest.raises(ApiError) as caught:
        call(*args, **kwargs)
    error = caught.value
    assert (error.code, error.status, error.retryable) == (code, status, False), error.payload()
    return error


def session_of(book):
    """The session of the trip, as the database holds it now."""
    from travelbook.interview.models import Session

    return Session.objects.get(trip=book.trip)


def waiting(book):
    """The prompt of the trip that waits for its answer, as a record: its
    variant says which question is the current one."""
    from travelbook.interview.models import Interaction

    return Interaction.objects.select_related("variant", "funnel").get(trip=book.trip, pending=True)


def counts(trip) -> tuple[int, ...]:
    """How many records a trip has: sessions, prompts, answers, claims,
    requests, evidence rows."""
    from travelbook.interview.models import Answer, Interaction, Session
    from travelbook.knowledge.models import Claim, Evidence

    return (
        Session.objects.filter(trip=trip).count(),
        Interaction.objects.filter(trip=trip).count(),
        Answer.objects.filter(trip=trip).count(),
        Claim.objects.filter(trip=trip).count(),
        trip.component_requests.count(),
        Evidence.objects.filter(trip=trip).count(),
    )


def delta(before: tuple[int, ...], after: tuple[int, ...]) -> tuple[int, ...]:
    """What was stored between two counts, record by record."""
    return tuple(later - earlier for earlier, later in zip(before, after, strict=True))
