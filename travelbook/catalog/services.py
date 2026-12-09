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
from collections.abc import Iterable
from typing import Any

from django.db import transaction
from django.db.models import Q

from travelbook.catalog import registry
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    Origin,
    Producer,
    RequestStatus,
    ReviewStatus,
)
from travelbook.contracts.checks import EVIDENCE_KINDS, SCOPE_KINDS, members, named, unstorable
from travelbook.contracts.loader import VERSION, payload_problems, request_item_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core import provenance
from travelbook.core.clock import utc_now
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

# The statuses a request can still be chosen from (a snapshot of L5 carries
# exactly these), and the status a command of the person leaves behind when it
# takes a request out of the book (PR-15).
SELECTABLE = (RequestStatus.CANDIDATE, RequestStatus.APPROVED)
EXCLUDED = RequestStatus.EXCLUDED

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
    if (character := unstorable(text)) is not None:
        found.append(f"the text holds {named(character)}, which cannot be stored")
    return found


# --- What the book holds, and what it stops holding (SN8) --------------------------


def requests_of(trip) -> list[ComponentRequest]:
    """Every request of the trip, in the order it holds them (oldest first):
    what a snapshot names whole, chosen or not."""
    return list(ComponentRequest.objects.filter(trip_id=trip.pk).order_by("created_at", "pk"))


def selectable(trip) -> list[ComponentRequest]:
    """The requests of the trip that can still be chosen -- a candidate or an
    approved one --, oldest first: what a snapshot of L5 carries, and what a
    command of the person reads before it takes anything out of the book."""
    return list(
        ComponentRequest.objects.filter(trip_id=trip.pk)
        .filter(status__in=SELECTABLE)
        .order_by("created_at", "pk")
    )


def citing(trip, refs: Iterable[str]) -> list[ComponentRequest]:
    """The requests of the trip that can still be chosen and name one of
    ``refs`` -- as their subject, their scope, or among their sources: the
    reach a command of the person reads (Q14). One query, filtered by the
    references: not every selectable request loaded under the trip's lock,
    whatever the requests number."""
    named = sorted({ref for ref in refs if isinstance(ref, str)})
    if not named:
        return []
    reach = Q()
    for ref in named:
        reach |= Q(subject_ref=ref) | Q(scope_ref=ref) | Q(source_refs__contains=[ref])
    return list(
        ComponentRequest.objects.filter(trip_id=trip.pk)
        .filter(status__in=SELECTABLE)
        .filter(reach)
        .order_by("created_at", "pk")
    )


def citing_excluded(trip, refs: Iterable[str]) -> list[ComponentRequest]:
    """The requests of the trip that stand ``excluded`` and name one of
    ``refs`` -- as their subject, their scope, or among their sources: the
    reach the closure of a command took out of the book, folded over the
    commands (Q14; F2). One query, filtered by the references: not every
    request loaded, whatever the requests number."""
    named = sorted({ref for ref in refs if isinstance(ref, str)})
    if not named:
        return []
    reach = Q()
    for ref in named:
        reach |= Q(subject_ref=ref) | Q(scope_ref=ref) | Q(source_refs__contains=[ref])
    return list(
        ComponentRequest.objects.filter(trip_id=trip.pk)
        .filter(status=EXCLUDED)
        .filter(reach)
        .order_by("created_at", "pk")
    )


def exclude(trip, requests: Iterable[ComponentRequest]) -> int:
    """Take ``requests`` of this trip out of the book (PR-15): the status a
    command of the person leaves behind, written here, where the statuses of
    the request live. A row that can no longer be chosen stays as it is, and
    so does a row of another trip; answer how many were written."""
    wanted = [row.pk for row in requests]
    if not wanted:
        return 0
    return (
        ComponentRequest.objects.filter(trip_id=trip.pk)
        .filter(pk__in=wanted, status__in=SELECTABLE)
        .update(status=EXCLUDED, updated_at=utc_now())
    )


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
    "EXCLUDED",
    "LAYER_PRODUCERS",
    "PAYLOAD_REFS",
    "REQUEST_SCOPE_KINDS",
    "SELECTABLE",
    "TEXT_MAX_LENGTH",
    "add_text",
    "citing",
    "citing_excluded",
    "create_checked_request",
    "create_request",
    "exclude",
    "hash_text",
    "request_problems",
    "requests_of",
    "selectable",
    "text_problems",
]
