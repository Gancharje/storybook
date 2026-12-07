"""Typed references: the syntax, who answers for a kind, and local IDs.

This is the shared kernel of the project. The module imports nothing of the
project and opens nothing. It knows the eleven kinds of the reference
convention of spec/02 and the syntax ``kind:id``. It does not know what a
record is: each domain module registers a resolver for the kinds it owns when
it starts, and ``resolve`` asks that resolver.

A resolver answers for one trip. It returns what it knows about the record it
found -- the record, the revision it was made in and whether it is still in
force -- or ``None``. A record that does not exist for that trip is ``None``,
and so is a record of somebody else's trip: the two are never told apart.

``LocalIds`` holds the temporary IDs of one model response while the host
applies that response. A local ID is mapped to the canonical reference of the
record made from it, inside the transaction that commits the response, and is
forgotten with it.
"""

from __future__ import annotations

import enum
import re
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

# The kinds of the convention, in the order in which spec/02 lists them.
KINDS = (
    "asset",
    "observation",
    "object",
    "topic",
    "funnel",
    "answer",
    "claim",
    "memory",
    "request",
    "component",
    "unit",
)
ID_MAX_LENGTH = 100
_ID = re.compile(rf"[A-Za-z0-9_-]{{1,{ID_MAX_LENGTH}}}")
# The longest reference as text: the longest kind, a colon, the longest id.
REF_MAX_LENGTH = max(map(len, KINDS)) + 1 + ID_MAX_LENGTH
# The same syntax for a check constraint of the database. PostgreSQL ends the
# string with ``$``; Python would let a final newline through and is not used.
REF_SYNTAX = rf"({'|'.join(KINDS)}):[A-Za-z0-9_-]{{1,{ID_MAX_LENGTH}}}"

_PLACEHOLDER = re.compile(r"option([0-9]{1,6})")
# An id written as a UUID, in either of its two spellings. One record has one
# reference: the database reads the upper-case and the unhyphenated spelling
# as the same id, so a reference is brought to the lower-case hyphenated one.
_UUID = re.compile(r"[0-9A-Fa-f]{32}|[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")


def valid_id(text: object) -> bool:
    """Whether ``text`` can be the id of a reference or a local ID."""
    return isinstance(text, str) and _ID.fullmatch(text) is not None


@dataclass(frozen=True, slots=True)
class Ref:
    """``kind:id`` on the wire: what points at a record of one trip."""

    kind: str
    id: str

    @classmethod
    def parse(cls, text: object) -> Ref:
        """The reference a string writes; ``ValueError`` with a readable reason
        for anything else."""
        if not isinstance(text, str):
            raise ValueError("a reference is a string")
        kind, colon, ident = text.partition(":")
        if not colon or ":" in ident:
            raise ValueError("a reference is written kind:id")
        if kind not in KINDS:
            raise ValueError("unknown kind; a reference starts with one of: " + ", ".join(KINDS))
        if not _ID.fullmatch(ident):
            raise ValueError("the id of a reference is 1 to 100 letters, digits, '_' or '-'")
        if _UUID.fullmatch(ident):
            ident = str(uuid.UUID(ident))
        return cls(kind, ident)

    def __str__(self) -> str:
        return f"{self.kind}:{self.id}"

    @property
    def placeholder_index(self) -> int | None:
        """The number of ``claim:option<N>``, the placeholder of an L3 request
        draft; None for every other reference."""
        if self.kind != "claim":
            return None
        found = _PLACEHOLDER.fullmatch(self.id)
        return int(found.group(1)) if found else None


# The one scope that is not a displayed funnel (spec/03): the host supplies it.
TRIP_CONTEXT = Ref("funnel", "trip_context")
RESERVED = frozenset({TRIP_CONTEXT})


class Verdict(enum.Enum):
    """What became of a reference."""

    RESOLVED = (
        "resolved"  # a record of this trip, in force, made no later than the revision asked for
    )
    RESERVED = "reserved"  # the reserved trip scope
    DANGLING = "dangling"  # no such record for this trip
    INACTIVE = "inactive"  # there, but retracted, excluded or otherwise out of force
    STALE = "stale"  # made in a later revision than the one asked for
    UNOWNED = "unowned"  # no module answers for the kind, so nothing is confirmed


@dataclass(frozen=True)
class Target:
    """What a resolver reports about a record it owns."""

    record: object
    revision: int
    active: bool
    historical: bool = False


Resolver = Callable[[uuid.UUID, str], "Target | None"]


@dataclass(frozen=True)
class Resolution:
    ref: Ref
    verdict: Verdict
    # The record, when there is one and the resolver returns it.
    record: object | None = None

    @property
    def ok(self) -> bool:
        return self.verdict in (Verdict.RESOLVED, Verdict.RESERVED)


_resolvers: dict[str, Resolver] = {}
_projection = ContextVar("source_projection", default=None)


@contextmanager
def projected_sources(trip_id, revision, available, excluded):
    """Resolve retained historical evidence only during a domain commit."""
    token = _projection.set((trip_id, revision, frozenset(available), frozenset(excluded)))
    try:
        yield
    finally:
        _projection.reset(token)


def projected_source_allowed(trip_id, revision, ref):
    """Whether an explicitly retained reference is in the scoped source view."""
    scope = _projection.get()
    return bool(
        scope is not None
        and scope[:2] == (trip_id, revision)
        and ref in scope[2]
        and ref not in scope[3]
    )


def register(kind: str, resolver: Resolver) -> None:
    """Let ``resolver`` answer for ``kind``. Another resolver for a kind that
    has one is refused: one kind, one owner."""
    if kind not in KINDS:
        raise ValueError(f"no such kind of reference: {kind}")
    known = _resolvers.get(kind)
    if known is not None and known is not resolver:
        raise ValueError(f"another resolver already answers for {kind}")
    _resolvers[kind] = resolver


def unregister(kind: str, resolver: Resolver) -> None:
    """Take back a registration; only the resolver that made it can."""
    if _resolvers.get(kind) is resolver:
        del _resolvers[kind]


def registered() -> tuple[str, ...]:
    """The kinds that have an owner, in the order of the convention."""
    return tuple(kind for kind in KINDS if kind in _resolvers)


def resolve(trip_id: uuid.UUID, ref: Ref, *, revision: int) -> Resolution:
    """Ask the owner of ``ref.kind`` about ``ref``, for one trip and one
    revision. Nothing is raised for a reference that is refused: the verdict
    says why."""
    if ref in RESERVED:
        return Resolution(ref, Verdict.RESERVED)
    resolver = _resolvers.get(ref.kind)
    if resolver is None:
        return Resolution(ref, Verdict.UNOWNED)
    target = resolver(trip_id, ref.id)
    if target is None:
        return Resolution(ref, Verdict.DANGLING)
    if target.revision > revision:
        return Resolution(ref, Verdict.STALE)
    projection = _projection.get()
    if projection is not None and projection[:2] == (trip_id, revision):
        _, _, available, excluded = projection
        if str(ref) in excluded or (target.revision < revision and str(ref) not in available):
            return Resolution(ref, Verdict.INACTIVE)
        if str(ref) in available and target.historical:
            return Resolution(ref, Verdict.RESOLVED, target.record)
    if not target.active:
        return Resolution(ref, Verdict.INACTIVE)
    return Resolution(ref, Verdict.RESOLVED, target.record)


def reason(resolution: Resolution) -> str:
    """Why a reference was refused, in words for the caller of a service."""
    ref = resolution.ref
    if resolution.verdict is Verdict.DANGLING:
        return f"{ref} is not a record of this trip"
    if resolution.verdict is Verdict.INACTIVE:
        return f"{ref} is no longer in force"
    if resolution.verdict is Verdict.STALE:
        return f"{ref} was made in a later revision than the one this result was made for"
    return f"a reference of kind {ref.kind} cannot be verified here"


class DuplicateLocalId(ValueError):
    """A local ID was declared twice in one response."""


class LocalIds:
    """The temporary IDs of one model response, and what they became.

    The service that makes a record from an item of the response declares the
    item's local ID with the canonical reference of that record. From then on
    ``canonical`` turns a reference of the same response into the canonical
    one. A token belongs to one item of the response, whatever its kind.
    """

    def __init__(self) -> None:
        self._canonical: dict[Ref, Ref] = {}
        self._tokens: dict[str, Ref] = {}

    def declare(self, kind: str, local_id: str, canonical: Ref) -> Ref:
        """Record that ``kind:local_id`` means ``canonical`` from now on."""
        if kind not in KINDS or not valid_id(local_id):
            raise ValueError("a local ID is 1 to 100 letters, digits, '_' or '-'")
        if canonical.kind != kind:
            raise ValueError("a local ID is mapped to a reference of its own kind")
        earlier = self._tokens.get(local_id)
        if earlier is not None:
            raise DuplicateLocalId(local_id)
        self._tokens[local_id] = canonical
        self._canonical[Ref(kind, local_id)] = canonical
        return canonical

    def canonical(self, ref: Ref) -> Ref | None:
        """The canonical reference a local one of this response was mapped to,
        or None when the response declared no such local ID."""
        return self._canonical.get(ref)

    def mapping(self) -> dict[str, str]:
        """``{"object:cup": "object:<canonical id>"}``: for the record of the
        response that a caller keeps."""
        return {str(local): str(canonical) for local, canonical in self._canonical.items()}


__all__ = [
    "ID_MAX_LENGTH",
    "KINDS",
    "REF_MAX_LENGTH",
    "REF_SYNTAX",
    "RESERVED",
    "TRIP_CONTEXT",
    "DuplicateLocalId",
    "LocalIds",
    "Ref",
    "Resolution",
    "Resolver",
    "Target",
    "Verdict",
    "reason",
    "register",
    "registered",
    "resolve",
    "unregister",
    "valid_id",
]
