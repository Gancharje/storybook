"""The component registry and the records: what the catalog holds and refuses.

The registry is the handoff's own file, byte for byte, and the 39 ids and
the roles are pinned here as they are there. What code adds to it -- how a
type is made, which origin it may have, what takes its place -- is checked
against it type by type. Whether a book may go without a type is said by no
rule: that is the chosen variant's business (ADR-0048).

A request is a plan and a component is a thing. The services are where the
two are kept apart, so they are where that is tested: a status is written by
the host alone (an item that carries one is refused, and there is no route
that could), each move is guarded, and the database repeats the table of
moves and refuses ``ready`` for a request that has no component. A file is
measured, not believed; a quote is word for word or is not made.

The photos, answers and topics of the handoff's synthetic example exist
through resolvers a test registers; a record with a model is made for real.
"""

import dataclasses
import errno
import hashlib
import io
import re
import threading
import time
import uuid
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from PIL import Image, ImageDraw, ImageFile

from tests import handoff
from tests.test_surface import THE_TABLE
from travelbook.artwork import capabilities
from travelbook.artwork import services as artwork
from travelbook.catalog import files, lifecycle, registry, rules, services
from travelbook.catalog.models import Component, ComponentRequest, Origin, RequestStatus
from travelbook.catalog.refs import component_ref
from travelbook.contracts.loader import (
    VERSION,
    component_types,
    payload_problems,
    request_types,
    schema,
)
from travelbook.contracts.problems import Problem
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import LocalIds, Ref, Verdict
from travelbook.core.storage import LocalStorage, new_key
from travelbook.jobs import services as jobs
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips_services
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

L1 = {"producer": "L1"}
L5 = {"producer": "L5"}
HOST = {"producer": "host"}
PHRASE = "a passphrase chosen for a test account"
A05 = "Продавец предложил самому приготовить блинчик."
STATUSES = tuple(RequestStatus.values)

# The roles of the 39 types, as the handoff lists them (contracts/components.json).
ROLES = {
    "V01": ("hero", "detail", "context", "collection"),
    "V02": ("detail", "collection"),
    "V03": ("detail", "collection"),
    "V04": ("detail", "collection", "scene"),
    "V05": ("detail", "character"),
    "V06": ("header_art",),
    "V07": ("hero", "scene"),
    "V08": ("scene",),
    "V09": ("panel_1", "panel_2", "panel_3"),
    "V10": ("detail", "collection"),
    "V11": ("map",),
    "V12": ("artifact",),
    "I01": ("rating",),
    "I02": ("sensory",),
    "I03": ("favorite",),
    "I04": ("number",),
    "I05": ("callout",),
    "I06": ("palette",),
    "I07": ("chart",),
    "I08": ("process",),
    "I09": ("comparison",),
    "T01": ("title",),
    "T02": ("intro",),
    "T03": ("caption",),
    "T04": ("caption",),
    "T05": ("impression", "caption", "sensory"),
    "T06": ("quote",),
    "T07": ("story", "story_2"),
    "T08": ("speech",),
    "T09": ("meta",),
    "T10": ("title", "pull"),
    **{f"D0{number}": ("decoration",) for number in range(1, 9)},
}

# The baseline way each type is made (spec/04, "Production capabilities").
PRODUCTION = {
    **dict.fromkeys(("V01", "V07", "V10", "V12"), "photo"),
    "V02": "cutout",
    "V06": "montage",
    **dict.fromkeys(("V03", "V04", "V05", "V08", "V09"), "generated"),
    **dict.fromkeys(
        ("V11", "I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08", "I09"), "vector"
    ),
    **{f"T{n:02d}": "text" for n in range(1, 11)},
    **{f"D0{n}": "template" for n in range(1, 9)},
}

# What takes the place of a type, and where the row comes from: the catalog's
# own column (components.json, hash-checked) is the authority -- or spec/04,
# which is stricter and wins for V02, a real photo never replaced by
# generated art. V12 keeps the catalog's пропуск: a document is omitted, never
# replaced by a photo. A row the catalog words without ids names its reading
# in the reason.
FALLBACKS: dict[str, tuple[tuple[str, ...], str, str | None]] = {
    "V02": (
        ("V01", "V10"),
        "spec/04",
        "the same subject or a detail of it; the catalog's V03 would replace a real photo with art",
    ),
    "V03": (("V02", "V01"), "components.json", None),
    "V04": (("V01",), "components.json", None),
    "V07": (("V01",), "components.json", None),
    "V08": (
        ("V01", "T07"),
        "components.json",
        "its words name no id: the context photo (V01) or the literary template (T07), "
        "as spec/04 reads beside them",
    ),
    "V09": (("V08", "T07"), "components.json", None),
    "V10": (("V01",), "components.json", None),
    "V12": ((), "components.json", "пропуск; не подделывать билет -- the artifact is omitted"),
    "I01": (("T05",), "components.json", None),
    "I02": (("T05",), "components.json", None),
    "I03": (("T05",), "components.json", None),
    "I04": (("T05", "T09"), "components.json", None),
    "I05": (("T04",), "components.json", None),
    "I07": (("T05",), "components.json", None),
    "I08": (("T07",), "components.json", None),
    "I09": (("T05",), "components.json", None),
    "T04": (("T03",), "components.json", None),
    "T06": (("T05",), "components.json", None),
    "T08": (("T07",), "components.json", None),
    "T10": (("T01",), "components.json", None),
}

# What a model or a client never sends with a request: the host alone sets
# it (``catalog.services._HOST_ONLY``, all nine of them).
HOST_FIELDS = (
    "status",
    "file_key",
    "content_hash",
    "cache_key",
    "active",
    "review_status",
    "generator",
    "geometry",
    "production_version",
)

GENERATED_TYPES = {"V03", "V04", "V05", "V06", "V07", "V08", "V09"}


def refused(function, *args, **kwargs) -> list[dict]:
    """The problems of the 422 the function raises."""
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422), error.payload()
    return error.details["problems"]


def conflict(function, *args, **kwargs) -> ApiError:
    """The 409 the function raises."""
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    error = caught.value
    assert (error.code, error.status) == ("conflict", 409), error.payload()
    return error


def codes(problems) -> list[tuple[str, str]]:
    """``(path, code)`` of problems, as a service returns them or as its error
    details carry them."""
    return [
        (problem["path"], problem["code"])
        if isinstance(problem, dict)
        else (problem.path, problem.code)
        for problem in problems
    ]


def item(component_type="V01", role="hero", payload=None, **changes) -> dict:
    """A request item on the wire, complete; anything may be changed."""
    made = {
        "local_id": "r",
        "type": component_type,
        "role": role,
        "subject_ref": "asset:p01",
        "scope_ref": "asset:p01",
        "source_refs": ["asset:p01"],
        "description": "A photo of the example.",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": "asset:p01"} if payload is None else payload,
    }
    return made | changes


def text_spec(world, trip, component_type="T07", role="story", text="x", **kwargs):
    """A text request, as L5 leaves one: a candidate with its sources."""
    payload = {"source_refs": ["answer:a05"], "text": text}
    return knowledge.create_request(
        trip,
        item(component_type, role, payload, source_refs=["answer:a05"]),
        producer="L5",
        **kwargs,
    )


def next_revision(trip) -> int:
    """Move a trip to its next revision, the way the services that write one
    do (PR-05): under the lock of the trip's row, with the limits in force,
    and the jobs of the revision left behind marked stale."""
    with transaction.atomic():
        held = trips_services.revision_in_force(trip)
        number = held.number + 1
        Revision.objects.create(
            trip=trip,
            number=number,
            reason=Revision.Reason.ASSETS_ADDED,
            limits=as_json(current()),
        )
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
        jobs.revision_advanced(trip, number)
    return trips_services.revision_in_force(trip).number


def another_trip():
    user = get_user_model().objects.create_user("someone", password=PHRASE)
    return trips_services.create_trip(user, language="ru", consent=True)


def stands(world, trip, kind, ident, active: bool) -> None:
    """What the host does when evidence is excluded or brought back."""
    key = (kind, trip.id, ident)
    world.targets[key] = dataclasses.replace(world.targets[key], active=active)


def cup(world, trip, bbox=(0.2, 0.25, 0.7, 0.8)):
    """The cup of the example, located in the first photo."""
    return knowledge.record_object(
        trip,
        asset_ref="asset:p01",
        label="чашка кофе",
        bbox=list(bbox) if bbox else None,
        attributes=["чашка"],
        certainty="visible",
        provenance_value=L1,
    )


def stored_file(trip, data: bytes, suffix: str, category="art") -> str:
    """A file in the private storage of the trip, as a producer leaves one."""
    root = Path(settings.MEDIA_ROOT_PRIVATE)
    root.mkdir(parents=True, exist_ok=True)
    return LocalStorage(root).save(trip.id, category, data, suffix)


def png(mode="RGB", size=(8, 6), transparent=None) -> bytes:
    """A real PNG: opaque, with an unused alpha channel, or with a real one
    (``transparent`` is the box of the opaque part)."""
    image = Image.new(mode, size, (10, 20, 30, 255))
    if transparent is not None:
        alpha = Image.new("L", size, 0)
        ImageDraw.Draw(alpha).rectangle(transparent, fill=255)
        image.putalpha(alpha)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# A minimal real PDF: a page of its own, a cross-reference table, the start
# and the end of the document -- what the sanity check of ``files.measure``
# asks of a document, and no more than that (it is not a parser).
REAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    b"3 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n9\n%%EOF\n"
)


def jpeg(size=(8, 6)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 20, 30)).save(buffer, format="JPEG")
    return buffer.getvalue()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


GEN = {"model_call": "2f0a6a8e-3c6b-4d8e-9f10-112233445566", "model_id": "runware:400@4", "seed": 7}

# The profiles a file is registered under: ready means a producer of the
# build the profile names stands behind it (ADR-0048). PR-20 makes files of
# photos, so this build's own profile is not the text-only one a test of the
# seam needs; it is named outright.
PHOTOS = capabilities.Profile({"photo"})
CUTOUTS = capabilities.Profile({"cutout"})
VECTORS = capabilities.Profile({"vector"})
ART = capabilities.Profile({"generated"})
TEXT_ONLY = capabilities.Profile({"text"})


# --- The registry ---------------------------------------------------------------


def test_the_registry_is_the_handoffs_file_and_names_39_types():
    entries = registry.entries()
    assert len(entries) == 39
    assert registry.digest() == handoff.baseline()["contracts/components.json"]
    assert tuple(entries) == component_types()
    assert {entry.id: entry.slot_roles for entry in entries.values()} == ROLES
    assert set(request_types()) == set(entries) - {f"D0{number}" for number in range(1, 9)}
    assert registry.allows("T05", "impression") and not registry.allows("T05", "intro")
    assert registry.get("X99") is None and not registry.allows("V01", "heroine")


def test_every_type_has_one_production_rule():
    table = rules.rules()
    assert set(table) == set(registry.entries()) and set(rules.load()) == set(table)
    assert {component_type: rule.production for component_type, rule in table.items()} == PRODUCTION
    for component_type, rule in table.items():
        assert rule.component_type == component_type
        assert set(rule.origins) <= set(Origin.values) and rule.origins
        assert set(rule.fallbacks) <= set(table)
        assert component_type not in rule.fallbacks
        assert rule.fallbacks == FALLBACKS.get(component_type, ((), "", None))[0], component_type
        text = component_type.startswith("T")
        assert bool(rule.formats) is not text, component_type


def test_every_fallback_row_names_its_source():
    """One source per row: the catalog's own column, or spec/04 with the
    reason it is stricter. A catalog row that names ids names exactly the
    fallbacks the rule keeps; a row the catalog gives no id in, or one where
    the spec wins, says so here."""
    table = rules.rules()
    for component_type, (expected, source, reason) in FALLBACKS.items():
        rule = table[component_type]
        assert rule.fallbacks == expected, component_type
        named = set(re.findall(r"[VITD][0-9]{2}", registry.get(component_type).fallback))
        if source == "components.json" and named:
            assert named == set(expected), component_type
        if source == "spec/04" or (not named and expected):
            assert reason, component_type
    # The two rows the spec wins, and the one the catalog omits.
    assert table["V02"].fallbacks == ("V01", "V10")
    assert table["V12"].fallbacks == ()
    # Every other row gives the type no fallback at all.
    for component_type, rule in table.items():
        if component_type not in FALLBACKS:
            assert rule.fallbacks == (), component_type


def test_every_rule_says_its_necessity(monkeypatch):
    """The flags arrived with PR-23 and PR-25, as the interim rounds of this
    table anticipated: every rule carries ``optional`` and answers a
    ``necessity`` of ``required`` or ``optional`` -- and a row for a type the
    registry does not have still does not start."""
    original = rules._ROWS
    table = rules.rules()
    for component_type, rule in table.items():
        assert isinstance(rule.optional, bool), component_type
        assert rule.necessity == ("optional" if rule.optional else "required"), component_type

    one = SimpleNamespace(component_type="X99", optional=True)

    def complaint(rows) -> str:
        monkeypatch.setattr(rules, "_ROWS", rows)
        rules._load.cache_clear()
        with pytest.raises(ValueError) as caught:
            rules.load()
        return str(caught.value)

    assert "do not name the same types" in complaint((*original, one))
    monkeypatch.setattr(rules, "_ROWS", original)
    rules._load.cache_clear()
    assert set(rules.load()) == set(registry.entries())


def test_the_real_and_the_generated_are_kept_apart_by_origin():
    table = rules.rules()
    assert {t for t, rule in table.items() if "generated" in rule.origins} == GENERATED_TYPES
    # A photo, a cutout and an artifact are never generated.
    for component_type in ("V01", "V02", "V10", "V12"):
        assert rules.allows_origin(component_type, "generated") is False
    assert table["V01"].origins == ("document", "photo_crop")
    assert table["V02"].origins == ("photo_crop",) and table["V02"].takes("png")
    assert table["V10"].allows_origin("document") is False
    for component_type in ("I01", "I09", "V11"):
        assert table[component_type].origins == ("diagram",)
    assert all(table[f"T0{number}"].origins == ("text",) for number in range(1, 10))
    assert all(table[f"D0{number}"].origins == ("decorative",) for number in range(1, 9))
    assert rules.allows_origin("T01", "generated") is False
    assert rules.rule("X99") is None and rules.rule(None) is None


def test_the_decorations_take_the_place_of_nothing():
    table = rules.rules()
    for number in range(1, 9):
        component_type = f"D0{number}"
        # What the template brings it may leave out; no type takes a
        # decoration's place, and the necessity is the handoff's own word:
        # "нет" is required, anything else the template may skip.
        assert table[component_type].fallbacks == ()
        assert table[component_type].production == "template"
        assert table[component_type].optional is (registry.get(component_type).fallback != "нет"), (
            component_type
        )
        assert table[component_type].necessity == (
            "optional" if table[component_type].optional else "required"
        )
    assert rules.rule("V01").formats == ("jpg", "jpeg", "png") and rules.rule("T01").formats == ()


def test_rules_that_do_not_fit_the_registry_do_not_start(monkeypatch):
    original = rules._ROWS

    def complaint(rows) -> str:
        monkeypatch.setattr(rules, "_ROWS", rows)
        rules._load.cache_clear()
        with pytest.raises(ValueError) as caught:
            rules.load()
        return str(caught.value)

    one = next(rule for rule in original if rule.component_type == "V01")
    without = tuple(rule for rule in original if rule.component_type != "V01")
    assert "missing ['V01']" in complaint(without)
    assert "unknown ['X99']" in complaint(
        (*original, dataclasses.replace(one, component_type="X99"))
    )
    assert "no way of making" in complaint((*without, dataclasses.replace(one, production="magic")))
    assert "no origin of a component" in complaint(
        (*without, dataclasses.replace(one, origins=("x",)))
    )
    assert "not a type of the registry" in complaint(
        (*without, dataclasses.replace(one, fallbacks=("X99",)))
    )
    assert "does not take its own place" in complaint(
        (*without, dataclasses.replace(one, fallbacks=("V01",)))
    )
    assert "decoration takes the place of nothing" in complaint(
        (*without, dataclasses.replace(one, fallbacks=("D01",)))
    )
    assert "text is made as text" in complaint(
        (*without, dataclasses.replace(one, production="text"))
    )

    monkeypatch.setattr(rules, "_ROWS", original)
    rules._load.cache_clear()
    assert set(rules.load()) == set(registry.entries())


# --- A request is stored --------------------------------------------------------


def test_a_request_is_stored_as_a_candidate_with_canonical_references(world, trip):
    handoff.context(world, trip)
    local = LocalIds()
    found = cup(world, trip)
    local.declare("object", "cup", knowledge_refs.object_ref(found))
    payload = {
        "subject_ref": "object:cup",
        "reference_asset_ids": ["asset:p01"],
        "description": "Чашка по фото",
    }
    made = services.create_request(
        trip, item("V03", "detail", payload), producer="host", local=local
    )

    assert (made.status, made.producer, made.spec_version, made.cache_key) == (
        "candidate",
        "host",
        VERSION,
        "",
    )
    assert made.payload == payload | {"subject_ref": str(knowledge_refs.object_ref(found))}
    assert (made.subject_ref, made.scope_ref, made.source_refs) == (
        "asset:p01",
        "asset:p01",
        ["asset:p01"],
    )
    assert (made.dependencies, made.activation, made.allowed_representation) == ([], None, "")
    assert trip.component_requests.count() == 1


@pytest.mark.parametrize(
    ("component_type", "role", "payload", "expected"),
    [
        ("V01", "title", {"asset_id": "asset:p01"}, ("$.role", "role")),
        ("X99", "hero", {"asset_id": "asset:p01"}, ("$.type", "unknown_type")),
        ("V01", "hero", {"asset_id": "asset:none"}, ("$.payload.asset_id", "ref")),
        ("V01", "hero", {"asset_id": "photo:p01"}, ("$.payload.asset_id", "format")),
        (
            "V01",
            "hero",
            {"asset_id": "asset:p01", "extra": 1},
            ("$.payload.extra", "unknown_field"),
        ),
        ("I04", "number", {"claim_ref": "claim:none", "value": 1}, ("$.payload", "missing_field")),
        ("V11", "map", {}, ("$.payload", "missing_field")),
    ],
)
def test_a_wrong_role_a_dangling_reference_and_a_wrong_payload_are_refused(
    world, trip, component_type, role, payload, expected
):
    handoff.context(world, trip)
    problem = refused(
        services.create_request, trip, item(component_type, role, payload), producer="host"
    )[0]
    assert (problem["path"], problem["code"]) == expected
    assert trip.component_requests.count() == 0


def test_every_payload_is_validated_against_its_own_type():
    assert len(component_types()) == 39
    for component_type in component_types():
        found = payload_problems(component_type, {"nonsense": True})
        assert ("$.payload.nonsense", "unknown_field") in [
            (problem.path, problem.code) for problem in found
        ], component_type
    assert payload_problems("V01", {"asset_id": "asset:p01"}) == []
    assert payload_problems("V01", {"asset_id": "asset:p01", "x": 1})[0].path == "$.payload.x"


def test_no_role_asks_for_a_decoration(world, trip):
    handoff.context(world, trip)
    decorations = {f"D0{number}" for number in range(1, 9)}
    # The contract of a request item names no decoration: a template brings one.
    assert set(component_types()) - set(request_types()) == decorations
    for name in ("l1", "l2", "l4"):
        offered = schema(name)["properties"]["requests"]["items"]["properties"]["type"]["enum"]
        assert set(offered) == set(request_types()), name
    # The host stores one for a template: it rests on no evidence of the person.
    decoration = item(
        "D03", "decoration", {"style_key": "classic", "template_id": "A01"}, source_refs=[]
    )
    made = services.create_request(trip, decoration, producer="host")
    assert (made.type, made.role, made.source_refs) == ("D03", "decoration", [])


@pytest.mark.parametrize("member", HOST_FIELDS)
@pytest.mark.parametrize("value", ["ready", True])
def test_a_status_sent_from_outside_is_refused(world, trip, member, value):
    handoff.context(world, trip)
    sent = item(**{member: value})
    own = (f"$.{member}", "host_field")
    message = f"{member} is not for a request to carry: the host alone sets it"
    # Beside whatever the contract of the item says, the member gets a problem
    # of its own: it is not the sender's to give.
    found = refused(services.create_request, trip, sent, producer="host")
    assert codes(found).count(own) == 1 and message in [problem["message"] for problem in found]
    # And on the way a model output takes, the same refusal.
    found = refused(knowledge.create_request, trip, sent, producer="L1")
    assert codes(found).count(own) == 1 and message in [problem["message"] for problem in found]
    assert trip.component_requests.count() == 0
    assert lifecycle.item_of(text_spec(world, trip)) == {
        "type": "T07",
        "role": "story",
        "subject_ref": "asset:p01",
        "scope_ref": "asset:p01",
        "source_refs": ["answer:a05"],
        "description": "A photo of the example.",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"source_refs": ["answer:a05"], "text": "x"},
    }


def test_no_route_exists_that_could_carry_a_status():
    assert not [
        route
        for route in THE_TABLE
        if any(word in route for word in ("component", "request", "status"))
    ]


def test_a_producer_that_does_not_exist_is_a_mistake_of_the_caller(world, trip):
    with pytest.raises(ValueError, match="no such producer"):
        services.create_request(trip, item(), producer="L9")


@pytest.mark.parametrize("item", ["a request", ["not", "an", "object"], None, 42])
def test_something_that_is_not_an_object_is_answered_not_crashed(world, trip, item):
    handoff.context(world, trip)
    problem = refused(services.create_request, trip, item, producer="host")[0]
    assert (problem["path"], problem["code"]) == ("$", "type")
    assert problem["message"] == "a request is an object"
    assert trip.component_requests.count() == 0


# --- Text -----------------------------------------------------------------------


def test_a_text_component_makes_its_request_ready(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    assert spec.status == "candidate" and lifecycle.component_of(spec) is None
    assert lifecycle.component_in_force(spec) is False
    # Only a selected request is produced (AC15): nothing is written for a
    # candidate; the host takes it into the book, and the text is written
    # for it then. L5's own requests enter the lifecycle as selected --
    # until PR-17 selects them itself (ADR-0048).
    conflict(services.add_text, trip, spec, "Текст", provenance_value=L5)
    lifecycle.approve(trip, spec)

    text = "Запомнилось предложение продавца."
    component = services.add_text(trip, spec, text, provenance_value=L5)

    assert ComponentRequest.objects.get(pk=spec.pk).status == "ready" == spec.status
    assert (component.type, component.role, component.origin) == ("T07", "story", Origin.TEXT)
    assert component.content_hash == services.hash_text(text) == sha256(text.encode())
    assert (component.source_refs, component.cache_key, component.production_version) == (
        ["answer:a05"],
        "",
        "text@1",
    )
    assert (component.review_status, component.active, component.generator, component.geometry) == (
        "pending",
        True,
        None,
        None,
    )
    assert lifecycle.component_of(spec).pk == component.pk
    assert lifecycle.component_in_force(spec) is True
    outcome = refs.resolve(trip.id, component_ref(component), revision=1)
    assert outcome.verdict is Verdict.RESOLVED


def test_a_quote_is_word_for_word_or_is_not_made(world, trip):
    handoff.context(world, trip)
    quote = text_spec(world, trip, "T06", "quote", A05)
    unreadable = refused(services.add_text, trip, quote, A05, provenance_value=L5)[0]
    assert unreadable == {
        "path": "$",
        "code": "content",
        "message": "text: no cited answer can be read, so the quote is not verified",
    }
    paraphrase = refused(
        services.add_text,
        trip,
        quote,
        "Продавец предложил приготовить блинчик сам.",
        provenance_value=L5,
        original_text=world.original_text,
    )[0]
    assert paraphrase["message"] == "text: the text is not word for word in a cited answer"
    lifecycle.approve(trip, quote)
    made = services.add_text(
        trip, quote, A05, provenance_value=L5, original_text=world.original_text
    )
    assert made.text == A05 and quote.status == "ready"

    speech = text_spec(world, trip, "T08", "speech", "x")
    refused(
        services.add_text,
        trip,
        speech,
        "Скажи, как тебя зовут?",
        provenance_value=L5,
        original_text=world.original_text,
    )
    lifecycle.approve(trip, speech)
    again = services.add_text(
        trip, speech, A05, provenance_value=L5, original_text=world.original_text
    )
    assert again.text == A05

    # A story is written, not quoted: nothing is compared.
    story = text_spec(world, trip, "T07", "story", "x")
    lifecycle.approve(trip, story)
    written = services.add_text(
        trip, story, "Запомнилось предложение продавца.", provenance_value=L5
    )
    assert written.text == "Запомнилось предложение продавца."


def test_a_text_is_not_made_for_a_request_out_of_force(world, trip):
    handoff.context(world, trip)
    gone = text_spec(world, trip)
    lifecycle.approve(trip, gone)
    stands(world, trip, "answer", "a05", False)
    problem = refused(services.add_text, trip, gone, "Текст", provenance_value=L5)[0]
    assert (problem["path"], problem["code"]) == ("$.source_refs[0]", "ref")
    assert ComponentRequest.objects.get(pk=gone.pk).status == "approved"
    assert Component.objects.count() == 0
    stands(world, trip, "answer", "a05", True)
    assert services.add_text(trip, gone, "Текст", provenance_value=L5).text == "Текст"

    excluded = text_spec(world, trip)
    lifecycle.exclude(trip, excluded)
    assert conflict(services.add_text, trip, excluded, "Текст", provenance_value=L5).details == {
        "status": "excluded"
    }

    failed = text_spec(world, trip)
    lifecycle.approve(trip, failed)
    lifecycle.schedule(trip, failed)
    lifecycle.fail(trip, failed)
    assert conflict(services.add_text, trip, failed, "Текст", provenance_value=L5).details == {
        "status": "failed"
    }

    earlier = text_spec(world, trip)
    lifecycle.approve(trip, earlier)
    number = next_revision(trip)
    error = conflict(services.add_text, trip, earlier, "Текст", provenance_value=L5)
    assert error.message == "The request was made for an earlier revision."
    assert error.details == {"revision": number, "request_revision": 1}
    assert ComponentRequest.objects.get(pk=earlier.pk).status == "approved"

    fresh = text_spec(world, trip)
    conflict(services.add_text, trip, fresh, "Текст", provenance_value=L5, expected_revision=1)


def test_the_same_text_given_again_makes_nothing_twice(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    first = services.add_text(trip, spec, "Текст", provenance_value=L5)
    again = services.add_text(trip, spec, "Текст", provenance_value=L5)
    assert again.pk == first.pk and Component.objects.count() == 1
    other = conflict(services.add_text, trip, spec, "Другой текст", provenance_value=L5)
    assert other.message == "The request is ready; it cannot be made now."


@pytest.mark.django_db(transaction=True)
def test_one_component_is_made_when_two_texts_arrive_at_the_same_moment(world, trip):
    """Two texts for one request at once: the lock on the row lets one through."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    outcome = {}
    both_here = threading.Barrier(2)

    def attempt(text):
        try:
            both_here.wait(timeout=30)
            held = ComponentRequest.objects.get(pk=spec.pk)
            outcome[text] = services.add_text(trip, held, text, provenance_value=L5).text
        except ApiError as error:
            outcome[text] = error.status
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    first = threading.Thread(target=attempt, args=("first",))
    second = threading.Thread(target=attempt, args=("second",))
    first.start()
    second.start()
    first.join(60)
    second.join(60)

    assert not first.is_alive() and not second.is_alive()
    made = [text for text in outcome.values() if text in ("first", "second")]
    assert len(made) == 1 and set(outcome.values()) - set(made) == {409}, outcome
    assert Component.objects.filter(request_id=spec.pk).count() == 1
    assert ComponentRequest.objects.get(pk=spec.pk).status == "ready"


def test_the_lock_of_a_move_names_one_table(world, trip):
    """The lock of a move is of the request's row alone: a revision written
    meanwhile waits its turn instead of the two rows holding each other."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    with CaptureQueriesContext(connection) as captured:
        lifecycle.approve(trip, spec)
    for_update = [q["sql"] for q in captured.captured_queries if "FOR UPDATE" in q["sql"]]
    assert any('FOR UPDATE OF "catalog_componentrequest"' in sql for sql in for_update)
    assert all('FOR UPDATE OF "trips_revision"' not in sql for sql in for_update)


@pytest.mark.django_db(transaction=True)
def test_excluding_and_making_take_their_locks_in_one_order(world, trip, monkeypatch):
    """exclude holds the row of the trip and then the row of the request;
    making a text held them the other way round once, and PostgreSQL killed
    one side with a deadlock. The interleaving that deadlocks is forced: the
    making is held BEFORE it takes the trip's row -- under the request-first
    order it holds the request's row already, so the exclusion takes the
    trip's row and waits on it, and released, each side holds what the other
    waits for. The exclusion's end is asserted. One order everywhere, so the
    two take turns instead of ending each other."""
    handoff.context(world, trip)
    real_revision = trips_services.revision_in_force

    for _round in range(4):
        spec = text_spec(world, trip)
        lifecycle.approve(trip, spec)
        outcome: dict[str, object] = {}
        held = threading.Event()
        rest = threading.Event()

        def held_then_wait(
            this_trip, *args, this_name="maker", this_held=held, this_rest=rest, **kwargs
        ):
            """Hold the making before the trip's row is taken: under the
            request-first order the request's row is held here already, and
            the exclusion runs into it; released, each side wants the row
            the other holds."""
            if threading.current_thread().name == this_name:
                this_held.set()
                this_rest.wait(timeout=30)
            return real_revision(this_trip, *args, **kwargs)

        monkeypatch.setattr(
            trips_services,
            "revision_in_force",
            partial(held_then_wait, this_name="maker"),
        )

        def hide(this_spec=spec, this_outcome=outcome, this_rest=rest):
            try:
                lifecycle.exclude(trip, ComponentRequest.objects.get(pk=this_spec.pk))
                this_outcome["exclude"] = "excluded"
            except ApiError as error:
                this_outcome["exclude"] = error.status
            finally:
                this_rest.set()
                # Each thread has its own connection; the test's teardown needs them closed.
                connection.close()

        def write(this_spec=spec, this_outcome=outcome):
            try:
                held = ComponentRequest.objects.get(pk=this_spec.pk)
                this_outcome["text"] = services.add_text(
                    trip, held, "Текст", provenance_value=HOST
                ).text
            except ApiError as error:
                this_outcome["text"] = error.status
            finally:
                connection.close()

        maker = threading.Thread(target=write, name="maker")
        first = threading.Thread(target=hide)
        maker.start()
        assert held.wait(timeout=30), outcome  # the making is held before its first row
        first.start()
        # The exclusion now runs until it waits on a row the making holds --
        # or ends, which the release below leaves to the making. The poll is
        # bounded by the exclusion's end, and the end itself is asserted
        # under the joins: a deadlock would have killed one side with a
        # database error instead of an end.
        until = time.monotonic() + 30
        while time.monotonic() < until and first.is_alive():
            with connection.cursor() as cur:
                cur.execute("SELECT count(*) FROM pg_locks WHERE not granted")
                if cur.fetchone()[0]:
                    break
            time.sleep(0.05)
        rest.set()
        maker.join(60)
        first.join(60)

        assert not maker.is_alive() and not first.is_alive(), outcome
        assert outcome["exclude"] == "excluded", outcome  # the exclusion ends
        # The text went through or arrived too late; the exclusion went
        # through whatever the interleaving was.
        assert outcome["text"] in ("Текст", 409), outcome
        assert ComponentRequest.objects.get(pk=spec.pk).status == "excluded"
        assert Component.objects.filter(request_id=spec.pk).count() <= 1


@pytest.mark.django_db(transaction=True)
def test_excluding_and_registering_a_file_take_their_locks_in_one_order(world, trip, monkeypatch):
    """The same race with a file on the other side (PR-20): a person's
    exclusion and a job's registration of one request, with the interleaving
    that deadlocks forced -- the registration is held BEFORE it takes the
    trip's row (under the request-first order it holds the request's row
    already), the exclusion takes the trip's row and waits on it, and only
    then is the registration released. The exclusion's end is asserted.
    Repeated; the database ends neither (no SQLSTATE 40P01)."""
    handoff.context(world, trip)
    real_revision = trips_services.revision_in_force

    for _round in range(4):
        photo = services.create_request(trip, item(), producer="host")
        lifecycle.approve(trip, photo)
        artwork._schedule(trip, photo)
        key = stored_file(trip, png(), "png")
        outcome: dict[str, object] = {}
        held = threading.Event()
        rest = threading.Event()

        def held_then_wait(
            this_trip, *args, this_name="registrar", this_held=held, this_rest=rest, **kwargs
        ):
            """Hold the registration before the trip's row is taken: under
            the request-first order the request's row is held here already,
            and the exclusion runs into it; released, each side wants the
            row the other holds."""
            if threading.current_thread().name == this_name:
                this_held.set()
                this_rest.wait(timeout=30)
            return real_revision(this_trip, *args, **kwargs)

        monkeypatch.setattr(
            trips_services,
            "revision_in_force",
            partial(held_then_wait, this_name="registrar"),
        )

        def hide(this_photo=photo, this_outcome=outcome, this_rest=rest):
            try:
                lifecycle.exclude(trip, ComponentRequest.objects.get(pk=this_photo.pk))
                this_outcome["exclude"] = "excluded"
            except ApiError as error:
                this_outcome["exclude"] = error.status
            finally:
                this_rest.set()
                connection.close()

        def register(this_photo=photo, this_key=key, this_outcome=outcome):
            try:
                held = ComponentRequest.objects.get(pk=this_photo.pk)
                made = lifecycle.register_file(
                    trip,
                    held,
                    this_key,
                    origin="document",
                    made_by="photo@1",
                    provenance_value=HOST,
                    profile=PHOTOS,
                )
                this_outcome["file"] = str(made.pk)
            except ApiError as error:
                this_outcome["file"] = error.status
            finally:
                connection.close()

        registrar = threading.Thread(target=register, name="registrar")
        first = threading.Thread(target=hide)
        registrar.start()
        assert held.wait(timeout=30), outcome  # the registration is held before its first row
        first.start()
        until = time.monotonic() + 30
        while time.monotonic() < until and first.is_alive():
            with connection.cursor() as cur:
                cur.execute("SELECT count(*) FROM pg_locks WHERE not granted")
                if cur.fetchone()[0]:
                    break
            time.sleep(0.05)
        rest.set()
        registrar.join(60)
        first.join(60)

        assert not registrar.is_alive() and not first.is_alive(), outcome
        assert outcome["exclude"] == "excluded", outcome  # the exclusion ends
        # Either the exclusion won and the registration was refused, or the
        # file was registered and the exclusion moved the ready request to
        # excluded. A deadlock would have killed one side instead.
        made = Component.objects.filter(request_id=photo.pk).first()
        assert outcome["file"] in (409, None if made is None else str(made.pk)), outcome
        assert ComponentRequest.objects.get(pk=photo.pk).status == "excluded"
        assert Component.objects.filter(request_id=photo.pk).count() <= 1


# --- Files ----------------------------------------------------------------------


def test_a_file_is_measured_not_believed(world, trip):
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    data = png()
    key = stored_file(trip, data, "png")

    component = lifecycle.register_file(
        trip, hero, key, origin="document", made_by="photo@1", provenance_value=HOST, profile=PHOTOS
    )

    assert (component.content_hash, component.file_key, component.text) == (sha256(data), key, "")
    # The byte size is the catalog's own measurement, not the producer's
    # number (ADR-0049, item 6).
    assert (component.geometry, component.generator, component.production_version) == (
        {"width": 8, "height": 6, "alpha": False, "byte_size": len(data)},
        None,
        "photo@1",
    )
    assert (component.origin, component.source_refs, component.type) == (
        Origin.DOCUMENT,
        ["asset:p01"],
        "V01",
    )
    assert hero.status == "ready" and lifecycle.component_of(hero).pk == component.pk
    # The same file again: nothing is made twice.
    assert (
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        ).pk
        == component.pk
    )

    detail = services.create_request(trip, item("V01", "detail"), producer="host")
    lifecycle.approve(trip, detail)
    landscape = jpeg((12, 4))
    made = lifecycle.register_file(
        trip,
        detail,
        stored_file(trip, landscape, "jpg"),
        origin="photo_crop",
        made_by="photo@1",
        provenance_value=HOST,
        geometry={"focal": [0.5, 0.5]},
        profile=PHOTOS,
    )
    assert made.content_hash == sha256(landscape)
    assert made.geometry == {
        "focal": [0.5, 0.5],
        "width": 12,
        "height": 4,
        "alpha": False,
        "byte_size": len(landscape),
    }


def test_a_file_that_is_not_there_or_not_of_the_type_is_refused(world, trip):
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    fields = {
        "origin": "document",
        "made_by": "photo@1",
        "provenance_value": HOST,
        "profile": PHOTOS,
    }

    def register(key, **changes):
        return lifecycle.register_file(trip, hero, key, **(fields | changes))

    cases = {
        "the file is not in the namespace of this trip": stored_file(another_trip(), png(), "png"),
        "not a key of the private storage": "photo.jpg",
        "a component is made for the book: not an original, and not a proxy": stored_file(
            trip, png(), "png", "original"
        ),
        "the file is not in the private storage": new_key(trip.id, "art", "png"),
        "a file of this type is one of: jpg, jpeg, png": stored_file(trip, b"%PDF-1.4", "pdf"),
        "the file does not decode as an image": stored_file(trip, b"not an image", "png"),
        "the file is not the format its name says": stored_file(trip, jpeg(), "png"),
    }
    for message, key in cases.items():
        assert refused(register, key) == [{"path": "$.file", "code": "file", "message": message}]
    real = stored_file(trip, png(), "png")
    assert refused(register, real, geometry={"width": 9}) == [
        {"path": "$.geometry.width", "code": "geometry", "message": "the file is 8 × 6 pixels"}
    ]
    assert refused(register, real, geometry={"alpha": True})[0]["message"] == files.NO_ALPHA
    assert refused(register, "x", made_by="photo") == [
        {
            "path": "$.made_by",
            "code": "version",
            "message": 'is what made the file and its version, as "photo@1"',
        }
    ]
    assert refused(register, "x", provenance_value={"prompt": "You are …"}) == [
        {
            "path": "$.provenance",
            "code": "provenance",
            "message": "'prompt' is not part of a provenance",
        }
    ]
    assert ComponentRequest.objects.get(pk=hero.pk).status == "approved"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None


def test_a_transient_storage_error_is_asked_again_not_refused(world, trip, monkeypatch):
    """A failure of the storage to read a file that is there -- permissions,
    an I/O error -- is not the file's content: it raises as it is, and the
    attempt is asked again -- never a 422 for what the content is not at
    fault for. An absent file is another thing: the producer's refusal, and
    a 422 with its reason. Nothing is stored, and the request stays where
    the production left it; the file a failed attempt leaves is an orphan
    for PR-30 (ADR-0048). The same attempt, asked again, makes the
    component."""
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    artwork._schedule(trip, hero, profile=PHOTOS)
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    key = stored_file(trip, png(), "png")

    def closed(self, opened):
        raise PermissionError("the disk said no")

    real_open = LocalStorage.open
    monkeypatch.setattr(LocalStorage, "open", closed)
    with pytest.raises(PermissionError):
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None

    # The same trouble at the open that carries the header and the pixels is
    # the storage's as well, not the content's: it raises as it is, and is
    # never the refusal that says the file does not decode.
    seen = {"opens": 0}

    def second(self, opened):
        seen["opens"] += 1
        if seen["opens"] == 2:
            raise PermissionError("the disk said no")
        return real_open(self, opened)

    monkeypatch.setattr(LocalStorage, "open", second)
    with pytest.raises(PermissionError):
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    assert seen["opens"] == 2  # the size read passed; the picture's open failed
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None

    monkeypatch.setattr(LocalStorage, "open", real_open)
    made = lifecycle.register_file(
        trip,
        hero,
        key,
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    )
    assert hero.status == "ready" and made.file_key == key
    assert ComponentRequest.objects.get(pk=hero.pk).status == "ready"


def test_a_read_error_in_the_middle_of_the_decode_is_asked_again_not_refused(
    world, trip, monkeypatch
):
    """An OSError with the system's own error number, raised while the file
    is decoded -- at the read of its header, or in the middle of its pixels
    -- after the file was opened, is the storage's trouble and not the
    content's (E4): it raises as it is, and the attempt is asked again --
    never the 422 that says the file does not decode. The same attempt, asked
    again, makes the component."""
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    artwork._schedule(trip, hero, profile=PHOTOS)
    key = stored_file(trip, png(), "png")

    real_open = LocalStorage.open
    seen = {"opens": 0}

    # The read of the header fails, after the open: the open itself passes,
    # and the first read of the bytes fails with the system's own error
    # number. The size read never reads a byte (it seeks and tells), so the
    # failure is the picture's read.
    def torn_read(*size):
        raise OSError(errno.EIO, "the disk said no in the middle of the header")

    def second(self, opened):
        seen["opens"] += 1
        if seen["opens"] == 2:
            handle = real_open(self, opened)
            handle.read = torn_read
            return handle
        return real_open(self, opened)

    monkeypatch.setattr(LocalStorage, "open", second)
    with pytest.raises(OSError):
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    assert seen["opens"] == 2  # the size read passed; the header's read failed
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None

    monkeypatch.setattr(LocalStorage, "open", real_open)

    # The read of the pixels fails, in the middle of the decode.
    def torn(self):
        raise OSError(errno.EIO, "the disk said no in the middle of the pixels")

    real_load = ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", torn)
    with pytest.raises(OSError):
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None

    monkeypatch.setattr(ImageFile.ImageFile, "load", real_load)
    made = lifecycle.register_file(
        trip,
        hero,
        key,
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    )
    assert hero.status == "ready" and made.file_key == key
    assert ComponentRequest.objects.get(pk=hero.pk).status == "ready"


def test_a_transient_storage_error_at_the_hashing_open_is_asked_again_not_refused(
    world, trip, monkeypatch
):
    """The hashing opens the file once more after the picture was read
    (``files._digest``): a transient trouble of the storage there is the
    storage's as well (E4) -- it raises as it is, never a 422 for what the
    content is not at fault for. The same attempt, asked again, makes the
    component."""
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    artwork._schedule(trip, hero, profile=PHOTOS)
    key = stored_file(trip, png(), "png")

    real_open = LocalStorage.open
    seen = {"opens": 0}

    def third(self, opened):
        seen["opens"] += 1
        if seen["opens"] == 3:
            raise PermissionError(13, "the disk said no at the hashing")
        return real_open(self, opened)

    monkeypatch.setattr(LocalStorage, "open", third)
    with pytest.raises(PermissionError):
        lifecycle.register_file(
            trip,
            hero,
            key,
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    assert seen["opens"] == 3  # the size read and the picture passed; the hashing's open failed
    assert ComponentRequest.objects.get(pk=hero.pk).status == "queued"
    assert Component.objects.count() == 0 and lifecycle.component_of(hero) is None

    monkeypatch.setattr(LocalStorage, "open", real_open)
    made = lifecycle.register_file(
        trip,
        hero,
        key,
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    )
    assert hero.status == "ready" and made.file_key == key
    assert ComponentRequest.objects.get(pk=hero.pk).status == "ready"


def test_a_vector_type_takes_a_document_that_is_not_decoded(world, trip):
    handoff.context(world, trip)
    schematic = {
        "nodes": [{"id": "a", "label": "Кофе", "source_refs": ["asset:p01"]}],
        "edges": [],
        "schematic": True,
    }
    spec = services.create_request(trip, item("V11", "map", schematic), producer="host")
    lifecycle.approve(trip, spec)
    data = REAL_PDF
    made = lifecycle.register_file(
        trip,
        spec,
        stored_file(trip, data, "pdf"),
        origin="diagram",
        made_by="vector@1",
        provenance_value=HOST,
        profile=VECTORS,
    )
    assert (made.content_hash, made.geometry, made.origin) == (
        sha256(data),
        {"byte_size": len(data)},
        Origin.DIAGRAM,
    )
    assert spec.status == "ready"


def test_a_document_is_a_real_pdf_within_the_caps(world, trip, monkeypatch):
    """A map or a chart is registered from a real PDF: it starts and ends as
    one (trailing whitespace allowed), it is taken only within the caps a
    photo is taken within, and its size is measured and kept (ADR-0048)."""
    handoff.context(world, trip)
    schematic = {
        "nodes": [{"id": "a", "label": "Кофе", "source_refs": ["asset:p01"]}],
        "edges": [],
        "schematic": True,
    }

    def approved_map():
        found = services.create_request(trip, item("V11", "map", schematic), producer="host")
        return lifecycle.approve(trip, found)

    def refused_map(key):
        return refused(
            lifecycle.register_file,
            trip,
            approved_map(),
            key,
            origin="diagram",
            made_by="vector@1",
            provenance_value=HOST,
            profile=VECTORS,
        )

    # Junk bytes are not a map; a head and a tail alone are not a PDF either
    # (no body: no page, no cross-reference), and neither is a pages tree
    # without a page of its own.
    assert refused_map(stored_file(trip, b"junk that is no pdf", "pdf")) == [
        {"path": "$.file", "code": "file", "message": files.NOT_A_PDF}
    ]
    assert refused_map(stored_file(trip, b"%PDF-1.4\nno end here", "pdf")) == [
        {"path": "$.file", "code": "file", "message": files.NOT_A_PDF}
    ]
    no_body = b"%PDF-1.4\n%%EOF\n\n "
    assert refused_map(stored_file(trip, no_body, "pdf")) == [
        {"path": "$.file", "code": "file", "message": files.NOT_A_PDF}
    ]
    pages_only = (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Pages /Count 0 >>\nendobj\n"
        b"xref\n0 1\ntrailer\n<< /Size 1 >>\nstartxref\n9\n%%EOF\n"
    )
    assert refused_map(stored_file(trip, pages_only, "pdf")) == [
        {"path": "$.file", "code": "file", "message": files.NOT_A_PDF}
    ]
    real = REAL_PDF + b"\n "
    spec = approved_map()
    made = lifecycle.register_file(
        trip,
        spec,
        stored_file(trip, real, "pdf"),
        origin="diagram",
        made_by="vector@1",
        provenance_value=HOST,
        profile=VECTORS,
    )
    assert made.content_hash == sha256(real) and made.geometry == {"byte_size": len(real)}
    assert spec.status == "ready"
    stored = files.measure(trip.id, made.file_key, ("pdf",))
    assert stored.size == len(real) and stored.suffix == "pdf"

    # The caps a photo is taken within hold for a document, and for an image:
    # the byte cap refuses before anything is hashed.
    monkeypatch.setattr(settings, "MAX_IMAGE_BYTES", 32)
    assert refused_map(stored_file(trip, REAL_PDF, "pdf")) == [
        {
            "path": "$.file",
            "code": "file",
            "message": "a component of the book is at most 32 bytes",
        }
    ]
    monkeypatch.setattr(settings, "MAX_IMAGE_BYTES", 20971520)
    monkeypatch.setattr(settings, "MAX_IMAGE_PIXELS", 4)
    hero = lifecycle.approve(trip, services.create_request(trip, item(), producer="host"))
    assert refused(
        lifecycle.register_file,
        trip,
        hero,
        stored_file(trip, png(), "png"),
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    ) == [
        {
            "path": "$.file",
            "code": "file",
            "message": "a component of the book is at most 4 pixels",
        }
    ]
    # The pixel cap is read from the header: a truncated image whose header
    # opens (the size is in it) is refused for its pixels, not for its body
    # -- with the cap lifted, the same bytes are refused for the body alone.
    truncated = png()[:41]
    assert refused(
        lifecycle.register_file,
        trip,
        lifecycle.approve(trip, services.create_request(trip, item(), producer="host")),
        stored_file(trip, truncated, "png"),
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    ) == [
        {
            "path": "$.file",
            "code": "file",
            "message": "a component of the book is at most 4 pixels",
        }
    ]
    monkeypatch.setattr(settings, "MAX_IMAGE_PIXELS", 50000000)
    assert refused(
        lifecycle.register_file,
        trip,
        lifecycle.approve(trip, services.create_request(trip, item(), producer="host")),
        stored_file(trip, truncated, "png"),
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    ) == [{"path": "$.file", "code": "file", "message": "the file does not decode as an image"}]


def test_the_origin_must_be_one_the_type_may_have(world, trip):
    handoff.context(world, trip)
    photo = services.create_request(trip, item(), producer="host")
    with pytest.raises(ValueError, match="V01 is not made as 'generated'"):
        lifecycle.register_file(
            trip,
            photo,
            "k",
            origin="generated",
            made_by="art@1",
            provenance_value=HOST,
            generator=GEN,
            profile=ART,
        )
    inset = services.create_request(
        trip,
        item(
            "V10",
            "detail",
            {
                "asset_id": "asset:p01",
                "object_ref": str(knowledge_refs.object_ref(cup(world, trip))),
            },
        ),
        producer="host",
    )
    with pytest.raises(ValueError, match="V10 is not made as 'document'"):
        lifecycle.register_file(
            trip,
            inset,
            "k",
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    story = text_spec(world, trip)
    with pytest.raises(ValueError, match="only a request for a file takes a file"):
        lifecycle.register_file(
            trip,
            story,
            "k",
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    with pytest.raises(ValueError, match="only a text request takes a text"):
        services.add_text(trip, photo, "текст", provenance_value=L5)
    assert refused(
        lifecycle.register_file,
        trip,
        photo,
        "x",
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        generator=GEN,
        profile=PHOTOS,
    ) == [
        {"path": "$.generator", "code": "generator", "message": "is given only for generated art"}
    ]


def test_a_cutout_needs_real_transparency(world, trip):
    handoff.context(world, trip)
    found = cup(world, trip)
    payload = {"asset_id": "asset:p01", "object_ref": str(knowledge_refs.object_ref(found))}
    spec = knowledge.create_request(trip, item("V02", "detail", payload), producer="L1")
    lifecycle.approve(trip, spec)

    def register(data):
        return lifecycle.register_file(
            trip,
            spec,
            stored_file(trip, data, "png"),
            origin="photo_crop",
            made_by="cutout@1",
            provenance_value=HOST,
            profile=CUTOUTS,
        )

    # An opaque PNG, and a PNG whose alpha channel is never used, are not a cutout.
    for opaque in (png(), png("RGBA")):
        assert refused(register, opaque) == [
            {"path": "$.file", "code": "file", "message": files.NO_ALPHA}
        ]
    made = register(png("RGBA", transparent=(2, 1, 5, 4)))
    assert made.geometry["alpha"] is True and spec.status == "ready"
    assert rules.rule("V02").production == "cutout"


def test_generated_art_is_registered_only_for_a_scheduled_production(world, trip):
    handoff.context(world, trip)
    detail = {"subject_ref": "asset:p01", "reference_asset_ids": ["asset:p01"], "description": "d"}
    spec = services.create_request(trip, item("V03", "detail", detail), producer="host")
    lifecycle.approve(trip, spec)
    data = png("RGBA", transparent=(1, 1, 6, 5))
    key = stored_file(trip, data, "png")

    def register():
        return lifecycle.register_file(
            trip,
            spec,
            key,
            origin="generated",
            made_by="art@1",
            provenance_value=HOST,
            generator=GEN,
            profile=ART,
        )

    error = conflict(register)
    assert error.message == (
        "Generated art is registered only for a request whose production was scheduled."
    )
    assert ComponentRequest.objects.get(pk=spec.pk).status == "approved"
    assert Component.objects.count() == 0

    ComponentRequest.objects.filter(pk=spec.pk).update(status="queued")  # approved → queued
    made = register()
    assert (made.origin, made.generator, made.content_hash) == (Origin.GENERATED, GEN, sha256(data))
    assert made.geometry["alpha"] is True and spec.status == "ready"
    assert register().pk == made.pk  # the same file again: nothing is made twice


@pytest.mark.parametrize(
    ("generator", "complaints"),
    [
        (None, ["generated art names the model call and the model that made it"]),
        ({"model_id": "m"}, ["model_call is missing"]),
        ({"model_call": "abc", "model_id": "m"}, ["model_call is the id of the model call"]),
        (
            {"model_call": GEN["model_call"], "model_id": "m", "prompt": "You are …"},
            ["prompt is not part of a generator"],
        ),
        (
            {"model_call": GEN["model_call"], "model_id": True},
            ["model_id is a short text on one line"],
        ),
        (
            {"model_call": GEN["model_call"], "model_id": "m", "seed": True},
            ["seed is a whole number"],
        ),
    ],
)
def test_a_generator_names_the_model_call_and_the_model_and_never_a_key(generator, complaints):
    assert lifecycle.generator_problems(generator) == complaints
    assert lifecycle.generator_problems(GEN) == []


def test_nothing_is_made_for_a_candidate(world, trip):
    handoff.context(world, trip)
    photo = services.create_request(trip, item(), producer="host")
    data = png()
    key = stored_file(trip, data, "png")
    error = conflict(
        lifecycle.register_file,
        trip,
        photo,
        key,
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    )
    assert error.details == {"status": "candidate"} and Component.objects.count() == 0
    assert photo.status == "candidate" and lifecycle.component_of(photo) is None
    assert files.measure(trip.id, key, ("png",)).content_hash == sha256(data)


def test_a_file_is_registered_only_where_a_producer_stands_behind_it(world, trip):
    """Ready means a producer of this build stands behind the file: a file
    for a production with no producer in the profile is refused, whatever
    the producer that made it says (ADR-0048)."""
    handoff.context(world, trip)
    hero = services.create_request(trip, item(), producer="host")
    lifecycle.approve(trip, hero)
    key = stored_file(trip, png(), "png")

    error = conflict(
        lifecycle.register_file,
        trip,
        hero,
        key,
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=TEXT_ONLY,
    )
    assert error.details == {"type": "V01", "production": "photo"}
    assert ComponentRequest.objects.get(pk=hero.pk).status == "approved"
    assert Component.objects.count() == 0

    made = lifecycle.register_file(
        trip, hero, key, origin="document", made_by="photo@1", provenance_value=HOST, profile=PHOTOS
    )
    assert hero.status == "ready" and lifecycle.component_of(hero).pk == made.pk
    # And "ready" says so only while a producer stands behind the file.
    assert artwork.availability(trip, hero, profile=TEXT_ONLY).ready is False
    assert artwork.availability(trip, hero, profile=PHOTOS).ready is True


# --- The status machine ---------------------------------------------------------


def test_the_table_of_moves():
    assert set(lifecycle.TRANSITIONS) == set(STATUSES)
    assert {
        "candidate": {"approved", "excluded"},
        "approved": {"queued", "ready", "excluded"},
        "queued": {"ready", "failed", "excluded"},
        "failed": {"queued", "excluded"},
        "ready": {"excluded"},
        "excluded": set(),
    } == lifecycle.TRANSITIONS
    assert lifecycle.may_move("candidate", "approved") and lifecycle.may_move("failed", "queued")
    assert not lifecycle.may_move("excluded", "candidate") and not lifecycle.may_move(
        "ready", "failed"
    )
    # Nothing is made of a candidate: only what was selected is produced (AC15).
    assert not lifecycle.may_move("candidate", "ready")
    assert not lifecycle.may_move("approved", "approved") and not lifecycle.may_move(
        "ready", "ready"
    )
    assert not lifecycle.may_move("done", "ready") and not lifecycle.may_move("ready", "done")
    assert lifecycle.TEXT_FROM == ("approved", "queued")
    assert lifecycle.FILE_FROM == ("approved", "queued")


def through(status: str, world, trip) -> ComponentRequest:
    """A request in ``status``, moved there by the services."""
    spec = text_spec(world, trip)
    if status in ("approved", "queued", "failed", "ready"):
        lifecycle.approve(trip, spec)
    if status in ("queued", "failed"):
        lifecycle.schedule(trip, spec)
    if status == "failed":
        lifecycle.fail(trip, spec)
    if status == "ready":
        services.add_text(trip, spec, "Текст", provenance_value=L5)
    if status == "excluded":
        lifecycle.exclude(trip, spec)
    return ComponentRequest.objects.get(pk=spec.pk)


@pytest.mark.parametrize("status", STATUSES)
def test_the_database_repeats_the_table_of_moves(world, trip, status):
    handoff.context(world, trip)
    spec = through(status, world, trip)
    for target in STATUSES:
        if target == status:
            continue
        # ``ready`` is in the table from four statuses, and the database asks
        # for the component besides: this request has none unless it is ready.
        allowed = lifecycle.may_move(status, target) and target != "ready"
        if allowed:
            with transaction.atomic():
                ComponentRequest.objects.filter(pk=spec.pk).update(status=target)
                transaction.set_rollback(True)
        else:
            with pytest.raises(IntegrityError), transaction.atomic():
                ComponentRequest.objects.filter(pk=spec.pk).update(status=target)
        assert ComponentRequest.objects.get(pk=spec.pk).status == status, (status, target)
    with pytest.raises(IntegrityError), transaction.atomic():
        ComponentRequest.objects.filter(pk=spec.pk).update(status="done")


def test_a_request_is_ready_only_once_its_component_exists(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    with pytest.raises(IntegrityError, match="ready only once"), transaction.atomic():
        ComponentRequest.objects.filter(pk=spec.pk).update(status="ready")
    with pytest.raises(ValueError, match="ready only once"):
        lifecycle._move(spec, "ready")

    # With a component the database lets the move through. This is what
    # ``add_text`` does, written out: the component first, then the status.
    with transaction.atomic():
        Component.objects.create(
            request=spec,
            type="T07",
            role="story",
            subject_ref=spec.subject_ref,
            origin=Origin.TEXT,
            text="Текст",
            content_hash=services.hash_text("Текст"),
            provenance={},
            production_version="text@1",
            review_status="pending",
        )
        ComponentRequest.objects.filter(pk=spec.pk).update(status="ready")
    assert lifecycle.component_of(spec).text == "Текст"


def test_approve_takes_a_candidate_into_the_book(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    assert lifecycle.approve(trip, spec).status == "approved" == spec.status
    assert lifecycle.approve(trip, spec).status == "approved"  # again: nothing changes
    assert ComponentRequest.objects.count() == 1

    retracted = text_spec(world, trip)
    stands(world, trip, "answer", "a05", False)
    # Named twice in the request -- in its envelope and in its payload.
    assert codes(refused(lifecycle.approve, trip, retracted)) == [
        ("$.source_refs[0]", "ref"),
        ("$.payload.source_refs[0]", "ref"),
    ]
    assert ComponentRequest.objects.get(pk=retracted.pk).status == "candidate"
    stands(world, trip, "answer", "a05", True)
    assert lifecycle.approve(trip, retracted).status == "approved"


def test_approve_refuses_what_is_not_a_candidate_of_this_revision(world, trip):
    handoff.context(world, trip)
    draft = handoff.example("l3")["funnels"][0]["steps"][1]["variants"][0]["options"][0]
    waiting = knowledge.create_request(
        trip, draft["request_drafts"][0], producer="L3", draft=True, activation={"option": "spicy"}
    )
    found = refused(lifecycle.approve, trip, waiting)
    assert ("$", "waiting") in codes(found)
    assert ("$.payload.claim_ref", "placeholder") in codes(found)
    assert ComponentRequest.objects.get(pk=waiting.pk).status == "candidate"

    other = another_trip()
    spec = text_spec(world, trip)
    with pytest.raises(ValueError, match="not a request of this trip"):
        lifecycle.approve(other, spec)
    conflict(lifecycle.approve, trip, spec, expected_revision=2)
    number = next_revision(trip)
    error = conflict(lifecycle.approve, trip, spec)
    assert error.message == "The request was made for an earlier revision."
    assert error.details == {"revision": number, "request_revision": 1}
    assert ComponentRequest.objects.get(pk=spec.pk).status == "candidate"


@pytest.mark.parametrize("status", STATUSES)
def test_exclude_hides_the_request_and_what_was_made_for_it(world, trip, status):
    handoff.context(world, trip)
    spec = through(status, world, trip)
    assert lifecycle.exclude(trip, spec).status == "excluded" == spec.status
    assert lifecycle.exclude(trip, spec).status == "excluded"  # again: nothing changes
    assert ComponentRequest.objects.get(pk=spec.pk).status == "excluded"
    request = refs.resolve(trip.id, Ref("request", str(spec.pk)), revision=1)
    assert request.verdict is Verdict.INACTIVE and not request.ok
    component = lifecycle.component_of(spec)
    if status == "ready":
        assert component.active is False and lifecycle.component_in_force(spec) is False
        outcome = refs.resolve(trip.id, component_ref(component), revision=1)
        assert outcome.verdict is Verdict.INACTIVE
    else:
        assert component is None
    conflict(lifecycle.approve, trip, spec)


def test_a_component_is_out_of_force_when_another_path_excluded_its_request(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    component = services.add_text(trip, spec, "Текст", provenance_value=L5)
    ComponentRequest.objects.filter(pk=spec.pk).update(status="excluded")
    outcome = refs.resolve(trip.id, component_ref(component), revision=1)
    assert outcome.verdict is Verdict.INACTIVE and not outcome.ok


def test_what_a_request_depends_on_must_be_made_and_active(world, trip):
    handoff.context(world, trip)
    base = text_spec(world, trip)
    dependent = text_spec(world, trip, dependencies=(str(knowledge.ref_of(base)),))
    assert dependent.dependencies == [str(knowledge.ref_of(base))]

    def problems(request=dependent):
        return lifecycle.dependency_problems(trip.id, 1, request.dependencies)

    # What it depends on is not made yet: a request alone is not a component.
    not_made = [Problem("$.dependencies[0]", "dependency", f"request:{base.pk} is not made yet")]
    assert problems() == not_made
    missing = "request:" + str(uuid.uuid4())
    assert codes(lifecycle.dependency_problems(trip.id, 1, [missing])) == [
        ("$.dependencies[0]", "ref")
    ]

    lifecycle.approve(trip, base)
    assert problems() == not_made
    lifecycle.schedule(trip, base)
    assert problems() == not_made
    lifecycle.fail(trip, base)
    assert problems() == [
        Problem("$.dependencies[0]", "dependency", f"request:{base.pk} was to be made and failed")
    ]
    lifecycle.retry(trip, base)
    assert problems() == not_made
    lifecycle.exclude(trip, base)
    assert codes(problems()) == [("$.dependencies[0]", "ref")]

    made = text_spec(world, trip)
    lifecycle.approve(trip, made)
    services.add_text(trip, made, "Текст", provenance_value=L5)
    picture = services.create_request(
        trip, item("V01", "detail"), producer="host", dependencies=(str(knowledge.ref_of(made)),)
    )
    assert problems(picture) == []
    off = [
        Problem(
            "$.dependencies[0]",
            "dependency",
            f"request:{made.pk} has no component that is in force",
        )
    ]
    Component.objects.filter(request=made).update(active=False)
    assert problems(picture) == off
    Component.objects.filter(request=made).update(active=True)
    services.review(trip, Component.objects.get(request=made), "rejected")
    assert problems(picture) == off


def test_schedule_fail_and_retry_follow_the_table(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    conflict(lifecycle.schedule, trip, spec)  # a candidate is not scheduled
    lifecycle.approve(trip, spec)
    # Whether a way of making the type exists is artwork's, said under the
    # lock at make time; what a way is missing is refused there
    # (``artwork.services._schedule``). Scheduling a request that is
    # scheduled already changes nothing.
    assert lifecycle.schedule(trip, spec).status == "queued"
    assert lifecycle.schedule(trip, spec).status == "queued"  # again: nothing
    assert lifecycle.fail(trip, spec).status == "failed" == spec.status
    assert lifecycle.fail(trip, spec).status == "failed"  # again: nothing
    conflict(lifecycle.schedule, trip, spec)
    # A failed production is asked again only for what can be made now; that
    # the way exists is said by artwork under the lock, and the table alone
    # lets failed → queued through.
    assert lifecycle.retry(trip, spec).status == "queued"
    assert lifecycle.retry(trip, spec).status == "queued"  # again: nothing
    services.add_text(trip, spec, "Текст", provenance_value=L5)
    assert conflict(lifecycle.fail, trip, spec).details == {"status": "ready"}
    conflict(lifecycle.approve, trip, spec)


def test_a_request_scheduled_and_left_there_is_not_stranded(world, trip):
    """``schedule`` is called by the layout's ``enqueue`` only, inside its
    transaction -- the one door to a production (ADR-0048; PR-20 closes it).
    A request left queued by a caller that stopped after ``schedule`` is the
    door's defect, not the lifecycle's; what the lifecycle promises is that
    ``schedule`` alone never leaves a request it cannot itself move on: its
    own services end a queued request -- the production's report, or the
    host hiding it -- or make it."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    lifecycle.schedule(trip, spec)
    assert ComponentRequest.objects.get(pk=spec.pk).status == "queued"

    # The production's own report ends it, and asks it again.
    assert artwork.fail(trip, spec).status == "failed"
    assert artwork._retry(trip, spec).status == "queued"
    # The host hiding it ends it too, and an excluded request is final.
    assert lifecycle.exclude(trip, spec).status == "excluded"
    conflict(lifecycle.schedule, trip, spec)

    # Or the lifecycle makes it: a queued text is written.
    made = text_spec(world, trip)
    lifecycle.approve(trip, made)
    artwork._schedule(trip, made)
    component = services.add_text(trip, made, "Текст", provenance_value=HOST)
    assert made.status == "ready" and component.text == "Текст"
    assert Component.objects.count() == 1


def test_nothing_is_scheduled_for_an_earlier_revision_or_on_a_dependency_out_of_force(world, trip):
    handoff.context(world, trip)
    dependency = text_spec(world, trip)
    earlier = text_spec(world, trip)
    lifecycle.approve(trip, earlier)
    dependent = text_spec(world, trip, dependencies=(str(knowledge.ref_of(dependency)),))
    lifecycle.approve(trip, dependent)
    lifecycle.exclude(trip, dependency)
    assert codes(refused(lifecycle.schedule, trip, dependent)) == [("$.dependencies[0]", "ref")]

    number = next_revision(trip)
    error = conflict(lifecycle.schedule, trip, earlier, expected_revision=1)
    assert error.details == {"revision": number, "expected_revision": 1}
    error = conflict(lifecycle.schedule, trip, earlier)
    assert error.message == "The request was made for an earlier revision."
    assert error.details == {"revision": number, "request_revision": 1}
    assert ComponentRequest.objects.get(pk=earlier.pk).status == "approved"


def test_a_move_answers_for_an_earlier_revision_even_where_it_would_change_nothing(world, trip):
    """A request of a revision the trip left answers 409 as every other
    status does -- also where the move would have changed nothing, as a
    second schedule or retry would not (ADR-0048)."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    lifecycle.schedule(trip, spec)
    number = next_revision(trip)
    error = conflict(lifecycle.schedule, trip, spec)
    assert error.message == "The request was made for an earlier revision."
    assert error.details == {"revision": number, "request_revision": 1}
    assert ComponentRequest.objects.get(pk=spec.pk).status == "queued"

    again = text_spec(world, trip)
    lifecycle.approve(trip, again)
    lifecycle.schedule(trip, again)
    next_revision(trip)
    conflict(lifecycle.retry, trip, again)
    assert ComponentRequest.objects.get(pk=again.pk).status == "queued"


def test_nothing_is_made_for_a_request_whose_dependency_left_between_schedule_and_make(world, trip):
    """What a request depends on is said again when it is made, under the
    lock: a dependency excluded after the production was scheduled leaves
    nothing to make, for a text and for a file alike (ADR-0048)."""
    handoff.context(world, trip)
    base = text_spec(world, trip)
    lifecycle.approve(trip, base)
    services.add_text(trip, base, "Текст", provenance_value=HOST)
    dependent = text_spec(world, trip, dependencies=(f"request:{base.pk}",))
    lifecycle.approve(trip, dependent)
    artwork._schedule(trip, dependent)
    assert ComponentRequest.objects.get(pk=dependent.pk).status == "queued"
    lifecycle.exclude(trip, base)

    problem = refused(services.add_text, trip, dependent, "Текст", provenance_value=HOST)[0]
    assert (problem["path"], problem["code"]) == ("$.dependencies[0]", "ref")
    assert Component.objects.count() == 1  # only the base's own
    assert ComponentRequest.objects.get(pk=dependent.pk).status == "queued"

    other = text_spec(world, trip)
    lifecycle.approve(trip, other)
    services.add_text(trip, other, "Текст", provenance_value=HOST)
    photo = services.create_request(
        trip, item(), producer="host", dependencies=(f"request:{other.pk}",)
    )
    lifecycle.approve(trip, photo)
    artwork._schedule(trip, photo, profile=PHOTOS)
    lifecycle.exclude(trip, other)
    problem = refused(
        lifecycle.register_file,
        trip,
        photo,
        stored_file(trip, png(), "png"),
        origin="document",
        made_by="photo@1",
        provenance_value=HOST,
        profile=PHOTOS,
    )[0]
    assert (problem["path"], problem["code"]) == ("$.dependencies[0]", "ref")
    assert Component.objects.count() == 2  # the two dependencies' own
    assert ComponentRequest.objects.get(pk=photo.pk).status == "queued"


def test_the_database_refuses_a_key_a_version_or_sources_that_are_not_shaped(world, trip):
    """The shape constraints of a row are reached where nothing older
    contradicts it -- on the insert of a fresh row, which the written-once
    trigger does not look at -- and the error names the constraint that
    fired. On an update of a row that exists the trigger refuses first
    (``test_a_component_is_written_once``); the request's key is written by
    ``remember_inputs``, and nothing else."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)

    def inserted(**bent) -> str:
        made = text_spec(world, trip)
        fields = {
            "request": made,
            "type": "T07",
            "role": "story",
            "subject_ref": made.subject_ref,
            "origin": Origin.TEXT,
            "text": "Другой текст",
            "content_hash": services.hash_text("Другой текст"),
            "provenance": {},
            "production_version": "text@1",
            "review_status": "pending",
        }
        with pytest.raises(IntegrityError) as caught, transaction.atomic():
            Component.objects.create(**(fields | bent))
        return str(caught.value)

    assert "catalog_component_cache_key" in inserted(cache_key="abc")
    assert "catalog_component_cache_key" in inserted(cache_key="g" * 64)
    assert "catalog_component_production" in inserted(production_version="1")
    assert "catalog_component_production" in inserted(production_version="text")
    assert "catalog_component_sources" in inserted(source_refs={})
    # A bent origin on a fresh row is refused too, but never alone: the
    # content constraint enumerates the origins it holds, so it fires first
    # for any value outside them. The refusal is the point; the named
    # constraint is the one that stands in front.
    assert "catalog_component_content" in inserted(origin="fake", file_key="f/ake")

    revision = spec.revision
    for value in ("abc", "z" * 64):
        with pytest.raises(IntegrityError) as caught, transaction.atomic():
            ComponentRequest.objects.create(
                trip=trip,
                revision=revision,
                producer="L5",
                type="T07",
                role="story",
                subject_ref="asset:p01",
                scope_ref="asset:p01",
                source_refs=["answer:a05"],
                payload={"source_refs": ["answer:a05"], "text": "x"},
                description="A photo of the example.",
                visual_constraints=[],
                priority="normal",
                dependencies=[],
                status=RequestStatus.CANDIDATE,
                spec_version=VERSION,
                cache_key=value,
            )
        assert "catalog_request_cache_key" in str(caught.value)

    lifecycle.approve(trip, spec)
    component = services.add_text(trip, spec, "Текст", provenance_value=L5)
    assert (component.cache_key, component.production_version, component.source_refs) == (
        "",
        "text@1",
        ["answer:a05"],
    )
    assert lifecycle.remember_inputs(spec, "a" * 64).cache_key == "a" * 64
    assert ComponentRequest.objects.get(pk=spec.pk).cache_key == "a" * 64


def test_a_component_is_written_once(world, trip):
    """What a component was made from, what it holds and what named it are
    written once, when the row is made (spec/04: immutable source refs): the
    model refuses the write, and the database refuses it for every other
    path. What the review made of it and that it was switched off are the
    one writes a row that exists takes; a correction makes a new component
    (ADR-0048)."""
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    lifecycle.approve(trip, spec)
    component = services.add_text(trip, spec, "Текст", provenance_value=L5)
    for change in (
        {"origin": Origin.PHOTO_CROP},
        {"content_hash": "b" * 64},
        {"source_refs": ["asset:p01"]},
        {"text": "Другой текст"},
        {"file_key": "f/forbidden"},
        {"type": "T01"},
        {"request_id": uuid.uuid4()},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            Component.objects.filter(pk=component.pk).update(**change)
        with pytest.raises(RuntimeError), transaction.atomic():
            component.save(update_fields=["text"])
        with pytest.raises(RuntimeError), transaction.atomic():
            component.save()
    assert Component.objects.get(pk=component.pk).text == "Текст"

    # The one write beside the switching off: what the review made of it --
    # through the service, and never beside it.
    reviewed = services.review(trip, component, "rejected")
    assert Component.objects.get(pk=component.pk).review_status == "rejected"
    assert reviewed.review_status == "rejected" and component.review_status == "rejected"
    assert refs.resolve(trip.id, component_ref(component), revision=1).verdict is Verdict.INACTIVE
    with pytest.raises(ValueError, match="no such review"):
        services.review(trip, component, "maybe")
    other = another_trip()
    with pytest.raises(ValueError, match="not a component of this trip"):
        services.review(other, component, "accepted")

    # A component leaves only with its trip: not by hand.
    with pytest.raises(IntegrityError), transaction.atomic():
        Component.objects.get(pk=component.pk).delete()
    assert Component.objects.filter(pk=component.pk).exists()


def test_a_request_is_born_a_candidate(world, trip):
    """No request comes into the world approved, queued, ready, failed or
    excluded: the host stores a candidate, and the moves happen after (the
    INSERT the status trigger did not look at before, ADR-0048)."""
    handoff.context(world, trip)
    revision = trip.revisions.get(number=trip.current_revision)
    fields = {
        "trip": trip,
        "revision": revision,
        "producer": "L5",
        "type": "T07",
        "role": "story",
        "subject_ref": "asset:p01",
        "scope_ref": "asset:p01",
        "source_refs": ["answer:a05"],
        "payload": {"source_refs": ["answer:a05"], "text": "x"},
        "description": "A photo of the example.",
        "visual_constraints": [],
        "priority": "normal",
        "dependencies": [],
        "spec_version": VERSION,
    }
    for status in STATUSES:
        if status == RequestStatus.CANDIDATE:
            continue
        with pytest.raises(IntegrityError, match="born a candidate"), transaction.atomic():
            ComponentRequest.objects.create(**fields, status=status)
    born = ComponentRequest.objects.create(**fields, status=RequestStatus.CANDIDATE)
    assert ComponentRequest.objects.get(pk=born.pk).status == "candidate"


def test_source_links_say_what_a_component_was_made_from(world, trip):
    handoff.context(world, trip)
    found = cup(world, trip)
    cup_ref = str(knowledge_refs.object_ref(found))
    payload = {"asset_id": "asset:p01", "object_ref": cup_ref}
    cutout = knowledge.create_request(
        trip, item("V02", "detail", payload, source_refs=["asset:p01", "answer:a03"]), producer="L1"
    )
    assert lifecycle.source_links(cutout) == ["asset:p01", "answer:a03", cup_ref]
    assert lifecycle.source_links(text_spec(world, trip)) == ["answer:a05"]

    caption = text_spec(world, trip, "T04", "caption", "x")
    lifecycle.approve(trip, caption)
    made = services.add_text(trip, caption, "Продавец у жаровни", provenance_value=L5)
    assert made.source_refs == ["answer:a05"]
    assert [c.pk for c in lifecycle.components_from(trip, "answer:a05")] == [made.pk]
    assert list(lifecycle.components_from(trip, "answer:a01")) == []
    assert list(lifecycle.components_from(another_trip(), "answer:a05")) == []


def test_sources_and_components_compare_canonical_references(world, trip):
    """One record is one reference, however its UUID is spelled: a source
    named twice in two spellings is named once, and what was made from a
    reference is found by either spelling of it."""
    handoff.context(world, trip)
    canonical = str(knowledge_refs.object_ref(cup(world, trip)))
    upper = "object:" + str(Ref.parse(canonical).id).upper()
    payload = {"asset_id": "asset:p01", "object_ref": upper}
    cutout = knowledge.create_request(
        trip,
        item("V02", "detail", payload, source_refs=["asset:p01"]),
        producer="L1",
    )
    assert lifecycle.source_links(cutout) == ["asset:p01", canonical]

    lifecycle.approve(trip, cutout)
    made = lifecycle.register_file(
        trip,
        cutout,
        stored_file(trip, png("RGBA", transparent=(2, 1, 5, 4)), "png"),
        origin="photo_crop",
        made_by="cutout@1",
        provenance_value=HOST,
        profile=CUTOUTS,
    )
    assert made.source_refs == ["asset:p01", canonical]
    assert [c.pk for c in lifecycle.components_from(trip, upper)] == [made.pk]
    assert [c.pk for c in lifecycle.components_from(trip, canonical)] == [made.pk]
    # And the reference itself, not its spelling, is what is asked for.
    assert [c.pk for c in lifecycle.components_from(trip, Ref.parse(canonical))] == [made.pk]


def test_a_caller_of_another_trip_or_without_a_request_is_a_mistake(world, trip):
    handoff.context(world, trip)
    spec = text_spec(world, trip)
    with pytest.raises(ValueError, match="not a request of this trip"):
        lifecycle.approve(another_trip(), spec)
    with pytest.raises(ValueError, match="no such status"):
        lifecycle._move(spec, "done")
    with pytest.raises(ValueError, match="does not move"):
        lifecycle._move(spec, "queued")
