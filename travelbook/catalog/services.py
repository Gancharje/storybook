"""Component requests and components: what is checked before either is written.

A request is stored only after the catalog checked it. A component is written
beside a stored request by the lifecycle (``catalog.lifecycle``), which is
held to the same rules. The type and the role go together (the registry). The
payload is the one its type asks for. Every
reference -- in the envelope and in the payload -- exists, is in force and
belongs to the trip, or was declared by the same model response; a declared
one is replaced here by the canonical reference. What a payload says about the
evidence (that a number equals the claim it cites, that an object lies in the
photo it names) is checked by ``knowledge.services``, which owns those records.

Every function names the trip and writes with the revision in force: a caller
that made its result for another revision gets 409 and nothing is stored. The
caller is responsible for the right to the trip: an entry point gets it
through ``trips.services.get_trip(user, trip_id)``, a job through its trip.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any

from django.db import transaction

from travelbook.catalog import registry
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    Origin,
    Producer,
    RequestStatus,
    ReviewStatus,
)
from travelbook.contracts.checks import (
    EVIDENCE_KINDS,
    SCOPE_KINDS,
    members,
    unstorable,
    unstorable_message,
)
from travelbook.contracts.loader import VERSION, payload_problems, request_item_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core import provenance
from travelbook.core.refs import KINDS, LocalIds, Ref, valid_id
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.contracts.checks import Expected

# The reference members of a payload, and the kind each one must have. The id
# of a node and the two ends of an edge of a map (V11) name nodes of the map,
# not records, and are not here.
PAYLOAD_REFS: dict[str, tuple[str, ...]] = {
    "action_claim_refs": ("claim",),
    "asset_id": ("asset",),
    "asset_ids": ("asset",),
    "claim_ref": ("claim",),
    "memory_ref": ("memory",),
    "object_ref": ("object",),
    "reference_asset_ids": ("asset",),
    "source_refs": EVIDENCE_KINDS,
    "subject_ref": KINDS,
    "topic_ref": ("topic",),
}
# A scope is a topic, a memory, a photo or a funnel, the reserved trip scope
# included. A text spec of an L5 plan may also be scoped to its unit.
REQUEST_SCOPE_KINDS = (*SCOPE_KINDS, "unit")

# The producers that are the four reading layers; L5 is the one that writes.
LAYER_PRODUCERS = (Producer.L1, Producer.L2, Producer.L3, Producer.L4)

# The longest text a component holds, as the payload contract says of T01–T10.
TEXT_MAX_LENGTH = 12_000
# The longest "allowed representation" the request table holds.
ALLOWED_REPRESENTATION_MAX_LENGTH = 40


def _canonical_payload(payload: dict, local: LocalIds | None) -> dict:
    """The payload with the declared local references replaced by the
    canonical ones. Nothing else in it changes."""

    def walk(node, key=None):
        if isinstance(node, dict):
            return {name: walk(value, name) for name, value in node.items()}
        if isinstance(node, list):
            return [walk(value, key) for value in node]
        if key in PAYLOAD_REFS and isinstance(node, str) and local is not None:
            try:
                canonical = local.canonical(Ref.parse(node))
            except ValueError:
                return node
            return str(canonical) if canonical is not None else node
        return node

    return walk(payload)


def _read(
    trip_id,
    revision: int,
    item: dict,
    *,
    local: LocalIds | None,
    draft: bool,
    dependencies: tuple[str, ...],
    path: str,
) -> tuple[list[Problem], dict[str, Any]]:
    """Check one request item: the problems found, and what was read of it."""
    problems = Problems()
    reading = Reader(trip_id, revision, local, draft, problems)
    if not isinstance(item, dict):
        # Something that is not an object is answered with a problem of its
        # own; nothing of it is read (``request_item_problems`` leaves a
        # non-object to the caller).
        problems.add(path, "type", "a request is an object")
        return problems.items, {"subject": None, "scope": None, "sources": [], "dependencies": []}
    component_type, role = item.get("type"), item.get("role")
    entry = registry.get(component_type)
    if entry is None:
        problems.add(f"{path}.type", "unknown_type", f"{component_type!r} is not a component type")
    elif not isinstance(role, str) or role not in entry.slot_roles:
        roles = ", ".join(entry.slot_roles)
        problems.add(
            f"{path}.role",
            "role",
            f"{role!r} is not a role of {component_type}; it is one of: {roles}",
        )
    problems.extend(payload_problems(component_type, item.get("payload"), path=f"{path}.payload"))
    # A layer schema has said this of a model response; a request the host
    # makes has no such check before this one.
    problems.extend(request_item_problems(item, path=path))

    read = {
        "subject": reading.ref(item.get("subject_ref"), KINDS, f"{path}.subject_ref"),
        "scope": reading.ref(item.get("scope_ref"), REQUEST_SCOPE_KINDS, f"{path}.scope_ref"),
        "sources": reading.listed(item.get("source_refs"), EVIDENCE_KINDS, f"{path}.source_refs"),
        "dependencies": reading.listed(dependencies, KINDS, f"{path}.dependencies"),
    }
    payload = item.get("payload")
    if isinstance(payload, dict):
        for key, value, where, _container, _draft in members(payload, f"{path}.payload"):
            # A member that may be null says "nothing" with null; the payload
            # contract is the one that refuses a null where none is allowed.
            if key in PAYLOAD_REFS and value is not None:
                reading.any(value, PAYLOAD_REFS[key], where)
    # What the host alone sets is not sent: not a status, not a path.
    problems.extend(_host_field_problems(item, path))
    return problems.items, read


def request_problems(
    trip_id,
    revision: int,
    item: dict,
    *,
    local: LocalIds | None = None,
    draft: bool = False,
    dependencies: tuple[str, ...] = (),
    path: str = "$",
) -> list[Problem]:
    """What is wrong with a request item for this trip at this revision.

    ``local`` holds the local IDs of the response the item is part of.
    ``draft`` tells that it is a request draft of an L3 option, which may hold
    the placeholder ``claim:optionN`` until the option is chosen.
    """
    return _read(
        trip_id, revision, item, local=local, draft=draft, dependencies=dependencies, path=path
    )[0]


def create_request(
    trip,
    item: dict,
    *,
    producer: str,
    local: LocalIds | None = None,
    draft: bool = False,
    dependencies: tuple[str, ...] = (),
    activation: dict | None = None,
    allowed_representation: str | None = None,
    expected_revision: int | None = None,
    path: str = "$",
) -> ComponentRequest:
    """Store a request as a candidate, in the revision in force.

    Raises 422 ``invalid_contract`` with every problem found, and 409 when the
    trip is not at ``expected_revision`` (or was deleted).

    A text asked for by L1–L4 is not stored here: whether it is a quote is
    what ``knowledge.services`` checks (ADR-0015), so it goes through there.
    """
    component_type = item.get("type") if isinstance(item, dict) else None
    asks_for_text = isinstance(component_type, str) and component_type.startswith("T")
    if producer in LAYER_PRODUCERS and asks_for_text:
        raise refusal(
            [
                Problem(
                    f"{path}.type",
                    "text",
                    "a text asked for by L1–L4 is stored through knowledge.services, "
                    "which checks that it is a quote",
                )
            ],
            message="The request does not satisfy the contract.",
        )
    return create_checked_request(
        trip,
        item,
        producer=producer,
        local=local,
        draft=draft,
        dependencies=dependencies,
        activation=activation,
        allowed_representation=allowed_representation,
        expected_revision=expected_revision,
        path=path,
    )


def create_checked_request(
    trip,
    item: dict,
    *,
    producer: str,
    local: LocalIds | None = None,
    draft: bool = False,
    dependencies: tuple[str, ...] = (),
    activation: dict | None = None,
    allowed_representation: str | None = None,
    expected_revision: int | None = None,
    path: str = "$",
) -> ComponentRequest:
    """What ``create_request`` does, for the one caller that has applied the
    rule of the text itself: ``knowledge.services``."""
    if producer not in Producer.values:
        raise ValueError(f"no such producer of a request: {producer}")
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems, read = _read(
            trip_id=trip.id,
            revision=revision.number,
            item=item,
            local=local,
            draft=draft,
            dependencies=dependencies,
            path=path,
        )
        # A request of a model response names its local ID; one the host
        # makes has none. The contract of the output asks for it there.
        if producer != Producer.HOST and (
            not isinstance(item, dict) or not valid_id(item.get("local_id"))
        ):
            problems.append(
                Problem(
                    f"{path}.local_id",
                    "local_id",
                    "a request made by a model response names its local ID",
                )
            )
        if activation is not None and not isinstance(activation, dict):
            problems.append(Problem("$", "activation", "activation is an object, or nothing"))
        representation = allowed_representation
        if representation is not None and (
            not isinstance(representation, str)
            or len(representation) > ALLOWED_REPRESENTATION_MAX_LENGTH
        ):
            problems.append(
                Problem(
                    "$",
                    "allowed_representation",
                    "the allowed representation is a text of at most "
                    f"{ALLOWED_REPRESENTATION_MAX_LENGTH} characters, or nothing",
                )
            )
        if problems:
            raise refusal(problems, message="The request does not satisfy the contract.")
        return ComponentRequest.objects.create(
            trip=trip,
            revision=revision,
            producer=producer,
            type=item["type"],
            role=item["role"],
            subject_ref=str(read["subject"]),
            scope_ref=str(read["scope"]),
            source_refs=[str(ref) for ref in read["sources"]],
            payload=_canonical_payload(item["payload"], local),
            description=item["description"],
            visual_constraints=list(item["visual_constraints"]),
            priority=item["priority"],
            activation=activation,
            dependencies=[str(ref) for ref in read["dependencies"]],
            allowed_representation=allowed_representation or "",
            status=RequestStatus.CANDIDATE,
            spec_version=VERSION,
        )


def text_problems(text: object) -> list[str]:
    """What is wrong with the text of a component."""
    if not isinstance(text, str) or not text:
        return ["the text is empty"]
    found = []
    if len(text) > TEXT_MAX_LENGTH:
        found.append(f"the text is longer than {TEXT_MAX_LENGTH} characters")
    if (character := unstorable(text)) is not None:
        found.append(unstorable_message("the text", character))
    return found


def requests_of_revision(trip_id, revision_id):
    """The request rows of one revision, as a queryset the caller maps (the
    layout reads them by id; publishing reaches them here, not through the
    models of the catalog -- the module map). No lock: a read takes
    nothing."""
    return ComponentRequest.objects.filter(trip_id=trip_id, revision_id=revision_id)


def components_of_revision(trip_id, revision_id):
    """The component rows made for the requests of one revision, as a
    queryset the caller maps (the layout and the render read them; again
    through this door, not through the models)."""
    return Component.objects.filter(request__trip_id=trip_id, request__revision_id=revision_id)


def hash_text(text: str) -> str:
    """SHA-256 of the UTF-8 bytes of a text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def add_text(
    trip,
    request: ComponentRequest,
    text: str,
    *,
    provenance_value: dict,
    original_text: Expected | None = None,
    expected_revision: int | None = None,
) -> Component:
    """The text component made for a text request (T01–T10) of ``trip``.

    What the text is (never empty, no control character, the quote an
    L1–L4 request was checked for) is said here; everything the row can
    contradict is said by the lifecycle about the request as the database
    holds it, under the lock -- the row of the trip first, the row of the
    request second (``catalog.lifecycle``)."""
    if not request.type.startswith("T"):
        raise ValueError("only a text request takes a text")
    found = [f"text: {problem}" for problem in text_problems(text)]
    found.extend(f"provenance.{problem}" for problem in provenance.problems(provenance_value))
    if found:
        raise refusal([Problem("$", "content", problem) for problem in found])
    with transaction.atomic():
        # The lifecycle reads the tables of this module; the request is ready
        # only once its component exists (``catalog.lifecycle``).
        from travelbook.catalog import lifecycle

        current, existing = lifecycle.text_target(
            trip,
            request,
            text,
            original_text=original_text,
            expected_revision=expected_revision,
        )
        if existing is not None:
            return existing
        component = Component.objects.create(
            request=current,
            type=current.type,
            role=current.role,
            subject_ref=current.subject_ref,
            origin=Origin.TEXT,
            text=text,
            content_hash=hash_text(text),
            provenance=dict(provenance_value),
            review_status=ReviewStatus.PENDING,
            source_refs=lifecycle.source_links(current),
            cache_key=current.cache_key,
            production_version=lifecycle.TEXT_PRODUCTION,
        )
        lifecycle.made(current)
        request.status = current.status
        return component


def review(trip, component: Component, status: str) -> Component:
    """What the host's review made of a component: accepted, or rejected
    (``pending`` is the row as it was made). The one write a stored component
    takes beside its being switched off with its request (``lifecycle.exclude``):
    a component is written once, and a correction makes a new one (ADR-0048).
    A component of another trip is a mistake of the caller."""
    if status not in ReviewStatus.values:
        raise ValueError(f"no such review of a component: {status}")
    with transaction.atomic():
        trips.revision_in_force(trip)
        try:
            held = Component.objects.select_for_update().get(
                pk=component.pk, request__trip_id=trip.id
            )
        except Component.DoesNotExist:
            raise ValueError("the component is not a component of this trip") from None
        held.review_status = status
        held.save(update_fields=["review_status", "updated_at"])
        component.review_status = held.review_status
        return component


# --- PR-19: what the host alone sets ---------------------------------------------

# The members of a request item that the host alone sets. An item that
# carries one is refused with a problem of its own, beside whatever the
# contract of the item says of an unknown member: a status is never sent.
_HOST_ONLY = (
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


def _host_field_problems(item: object, path: str) -> list[Problem]:
    """The host-owned members a request item carries."""
    if not isinstance(item, dict):
        return []
    return [
        Problem(
            f"{path}.{name}",
            "host_field",
            f"{name} is not for a request to carry: the host alone sets it",
        )
        for name in _HOST_ONLY
        if name in item
    ]


__all__ = [
    "ALLOWED_REPRESENTATION_MAX_LENGTH",
    "LAYER_PRODUCERS",
    "PAYLOAD_REFS",
    "REQUEST_SCOPE_KINDS",
    "TEXT_MAX_LENGTH",
    "add_text",
    "components_of_revision",
    "create_checked_request",
    "create_request",
    "hash_text",
    "request_problems",
    "requests_of_revision",
    "review",
    "text_problems",
]
