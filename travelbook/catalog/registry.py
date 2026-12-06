"""The static component registry: the 39 types a book is made of.

``data/components.json`` is a byte-for-byte copy of the handoff's
``contracts/components.json`` (PR-03); a test compares its SHA-256 with the
baseline. It is read once, when the application starts, and checked against
the payload contract: one entry for every type that has a payload and nothing
else, and no role that a request could not name.

What the entry says -- which type a role may ask for (``slot_roles``) -- is
enforced by the services. The words it holds beyond that (the name, what a
type needs, how it is made, what takes its place) are documentation of the
handoff and are shown, never parsed.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from travelbook.contracts.loader import component_types, roles

DATA = Path(__file__).with_name("data") / "components.json"
KEYS = (
    "activation",
    "fallback",
    "format_geometry",
    "id",
    "name",
    "production",
    "required_evidence",
    "slot_roles",
)
TEXTS = ("activation", "fallback", "format_geometry", "name", "production", "required_evidence")
_ID = re.compile(r"[VITD][0-9]{2}")


@dataclass(frozen=True)
class Entry:
    """One component type of the registry."""

    id: str
    name: str
    activation: str
    required_evidence: str
    production: str
    format_geometry: str
    fallback: str
    slot_roles: tuple[str, ...]


@lru_cache(maxsize=1)
def _load() -> dict[str, Entry]:
    try:
        document = json.loads(DATA.read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError("the component registry cannot be read") from error
    if not isinstance(document, list):
        raise ValueError("the component registry is not a list")

    found: dict[str, Entry] = {}
    for item in document:
        if not isinstance(item, dict) or tuple(sorted(item)) != KEYS:
            raise ValueError(
                "an entry of the component registry has other fields than the eight known"
            )
        entry = Entry(
            id=item["id"],
            name=item["name"],
            activation=item["activation"],
            required_evidence=item["required_evidence"],
            production=item["production"],
            format_geometry=item["format_geometry"],
            fallback=item["fallback"],
            slot_roles=tuple(item["slot_roles"]),
        )
        if not _ID.fullmatch(entry.id) or entry.id in found:
            raise ValueError(
                f"the id of a component type is wrong or twice in the registry: {entry.id!r}"
            )
        if any(
            not isinstance(text, str) or not text for text in (getattr(entry, k) for k in TEXTS)
        ):
            raise ValueError(f"{entry.id}: a descriptive text is missing")
        if not entry.slot_roles:
            raise ValueError(f"{entry.id}: no role may ask for this type")
        if len(set(entry.slot_roles)) != len(entry.slot_roles) or not set(entry.slot_roles) <= set(
            roles()
        ):
            raise ValueError(f"{entry.id}: a role is named twice or is no role of the contracts")
        found[entry.id] = entry

    if set(found) != set(component_types()):
        raise ValueError(
            "the component registry and the payload contract do not name the same types"
        )
    return found


def entries() -> dict[str, Entry]:
    """The registry, read-only; by the id of the type."""
    return MappingProxyType(_load())


def get(component_type: object) -> Entry | None:
    """The entry of a type, or None when the registry has none."""
    return _load().get(component_type) if isinstance(component_type, str) else None


def allows(component_type: object, role: object) -> bool:
    """Whether ``role`` may ask for ``component_type``."""
    entry = get(component_type)
    return entry is not None and role in entry.slot_roles


def digest() -> str:
    """SHA-256 of the registry file, as the baseline lists it."""
    return hashlib.sha256(DATA.read_bytes()).hexdigest()


__all__ = ["DATA", "Entry", "allows", "digest", "entries", "get"]
