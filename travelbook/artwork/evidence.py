"""What the records a request cites say, read for the materialization.

The catalog validates a request against its references -- that each one
exists, belongs to the trip and is in force -- and reads no record. Reading
what a claim, an object or a memory *says* is done here: a number shown must
equal the value of the claim it cites, an object shown must lie in the photo
it names, and so on (``artwork.materialize``).

This is the one place that opens a record of another module, and it opens it
the way the reference convention meant: it asks the owner of the kind
(``core.refs.resolve``) and reads only what comes back. No model of another
module is imported here; what is read is a few named attributes of the record
its owner returned.

A kind whose model does not exist in a build -- an answer, a topic, until
their pull requests land -- cannot be read: its reference is an identity and
nothing more, and nothing is invented in its place. A photo has a model
since PR-04, and what a request reads of it is its size, its pixels and its
format.
"""

from __future__ import annotations

from travelbook.core.refs import RESERVED, Ref, resolve

_CLAIM = ("subject_ref", "scope_ref", "predicate", "value", "status")
# What a photo (trips.Asset) says of itself: its pixels, its size and the
# format it was decoded as when it was stored.
_ASSET = ("width", "height", "byte_size", "format")
_OBJECT = ("asset_ref", "label", "certainty")
_BOX = ("bbox_xmin", "bbox_ymin", "bbox_xmax", "bbox_ymax")
_MEMORY = ("event_asset_ids", "context_asset_ids", "visual_constraints", "priority")
_MEMORY_CLAIM = ("subject_ref", "scope_ref", "status")
_OBSERVATION = ("asset_ref", "certainty")
_REQUEST = ("type", "role", "status")
_COMPONENT = ("type", "role", "origin", "content_hash", "active", "review_status")


def _fields(record: object, names: tuple[str, ...]) -> dict | None:
    """The named attributes of a record; None when it does not have them all."""
    if not all(hasattr(record, name) for name in names):
        return None
    return {name: getattr(record, name) for name in names}


def _box(record: object) -> list[float] | None:
    """The box of an object candidate relative to its photo, or None when the
    analysis could not locate it."""
    if not all(hasattr(record, name) for name in _BOX):
        return None
    box = [getattr(record, name) for name in _BOX]
    return box if all(value is not None for value in box) else None


def _claims(record: object) -> list[dict] | None:
    """The claims linked to a memory, as references with their status, in
    one order -- by reference, never the order the database returned: the
    order goes into the key material of a request (``artwork.materialize``)."""
    linked = getattr(record, "claims", None)
    if not hasattr(linked, "all"):
        return None
    found = []
    for claim in linked.all():
        facts = _fields(claim, _MEMORY_CLAIM)
        if facts is None or not hasattr(claim, "pk"):
            return None
        found.append({"ref": f"claim:{claim.pk}", **facts})
    return sorted(found, key=lambda claim: claim["ref"])


def facts(ref: Ref, record: object) -> dict | None:
    """What ``record`` -- the record ``ref`` stands for -- says, as far as this
    build can read that kind; None when it cannot be read. Only what the
    materialization needs is read: values, statuses, boxes and references,
    never a prompt and never an original text."""
    if ref.kind == "claim":
        return _fields(record, _CLAIM)
    if ref.kind == "asset":
        return _fields(record, _ASSET)
    if ref.kind == "object":
        found = _fields(record, _OBJECT)
        return None if found is None else found | {"bbox_xyxy": _box(record)}
    if ref.kind == "memory":
        found = _fields(record, _MEMORY)
        claims = _claims(record)
        return None if found is None or claims is None else found | {"claims": claims}
    if ref.kind == "observation":
        return _fields(record, _OBSERVATION)
    if ref.kind == "request":
        return _fields(record, _REQUEST)
    if ref.kind == "component":
        return _fields(record, _COMPONENT)
    return None


def read(trip_id, refs, revision: int) -> dict[str, dict]:
    """``{reference: what its record says}`` for every reference that is in
    force and can be read. A reference that is reserved, a placeholder, out
    of force or unreadable is not in the result: the catalog has said what is
    wrong with the first three already."""
    found: dict[str, dict] = {}
    for item in refs:
        try:
            ref = Ref.parse(item) if not isinstance(item, Ref) else item
        except ValueError:
            continue
        if ref in RESERVED or ref.placeholder_index is not None or str(ref) in found:
            continue
        outcome = resolve(trip_id, ref, revision=revision)
        if not outcome.ok or outcome.record is None:
            continue
        said = facts(ref, outcome.record)
        if said is not None:
            found[str(ref)] = said
    return found


__all__ = ["facts", "read"]
