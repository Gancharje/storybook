"""Component requests and components: the only code that writes them.

A request is stored only after the catalog checked it. The type and the role
go together (the registry). The payload is the one its type asks for. Every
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
import unicodedata
from typing import Any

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
from travelbook.contracts.checks import EVIDENCE_KINDS, SCOPE_KINDS, members
from travelbook.contracts.loader import VERSION, payload_problems, request_item_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core import provenance
from travelbook.core.refs import KINDS, LocalIds, Ref, valid_id
from travelbook.trips import services as trips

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
    if any(unicodedata.category(char) in ("Cc", "Cs") and char not in "\n\t" for char in text):
        found.append("the text holds a control character or a character that cannot be stored")
    return found


def hash_text(text: str) -> str:
    """SHA-256 of the UTF-8 bytes of a text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def add_text(request: ComponentRequest, text: str, *, provenance_value: dict) -> Component:
    """The text component made for a text request (T01–T10)."""
    if not request.type.startswith("T"):
        raise ValueError("only a text request takes a text")
    found = [f"text: {problem}" for problem in text_problems(text)]
    if request.producer in LAYER_PRODUCERS and text != request.payload.get("text"):
        found.append("text: a text asked for by L1–L4 is the quote the request was checked for")
    found.extend(f"provenance.{problem}" for problem in provenance.problems(provenance_value))
    if found:
        raise refusal([Problem("$", "content", problem) for problem in found])
    with transaction.atomic():
        return Component.objects.create(
            request=request,
            type=request.type,
            role=request.role,
            subject_ref=request.subject_ref,
            origin=Origin.TEXT,
            text=text,
            content_hash=hash_text(text),
            provenance=dict(provenance_value),
            review_status=ReviewStatus.PENDING,
        )


__all__ = [
    "ALLOWED_REPRESENTATION_MAX_LENGTH",
    "LAYER_PRODUCERS",
    "PAYLOAD_REFS",
    "REQUEST_SCOPE_KINDS",
    "TEXT_MAX_LENGTH",
    "add_text",
    "create_checked_request",
    "create_request",
    "hash_text",
    "request_problems",
    "text_problems",
]


@transaction.atomic
def exclude_claim_requests(trip, *, revision, claim_ref):
    """Do not render an old value after explicit correction; preserve audit rows."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    excluded = []
    for row in ComponentRequest.objects.filter(trip=trip, revision=stamp).exclude(
        status=RequestStatus.EXCLUDED
    ):
        if claim_ref in [
            row.subject_ref,
            row.scope_ref,
            *row.source_refs,
            *row.dependencies,
        ] or any(
            key in PAYLOAD_REFS and claim_ref in (value if isinstance(value, list) else [value])
            for key, value, _, _, _ in members(row.payload)
        ):
            excluded.append(row.pk)
    ComponentRequest.objects.filter(pk__in=excluded).update(status=RequestStatus.EXCLUDED)
    Component.objects.filter(request_id__in=excluded).update(active=False)


@transaction.atomic
def editorial_requests(trip, *, revision):
    """Return all current L1–L4/host requests, not only those from L1/L2."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    available = []
    excluded = []
    for row in ComponentRequest.objects.filter(trip=trip, revision=stamp).order_by("pk"):
        ref = f"request:{row.pk}"
        if row.status == RequestStatus.EXCLUDED:
            excluded.append(ref)
            continue
        if row.producer == Producer.L5:
            continue
        payload_refs = {
            item
            for key, value, _, _, _ in members(row.payload)
            if key in PAYLOAD_REFS
            for item in (value if isinstance(value, list) else [value])
            if isinstance(item, str)
        }
        available.append(
            {
                "request_ref": ref,
                "producer": row.producer,
                "type": row.type,
                "role": row.role,
                "subject_ref": row.subject_ref,
                "scope_ref": row.scope_ref,
                "source_refs": row.source_refs,
                "dependencies": row.dependencies,
                "payload_refs": sorted(payload_refs),
                "description": row.description,
                "payload": row.payload,
                "visual_constraints": row.visual_constraints,
                "priority": row.priority,
                "activation": row.activation,
                "allowed_representation": row.allowed_representation or None,
                "status": row.status,
                "spec_version": row.spec_version,
            }
        )
    return available, excluded
