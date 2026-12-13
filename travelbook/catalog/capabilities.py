"""Versioned production metadata, not a parser of the descriptive registry.

This module describes capabilities and computes identities; it neither produces
content nor declares evidence sufficient. Callers must supply the results of
server-side evidence and content validation. The cache identity is not an
authorization check or a cache lookup.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from uuid import UUID

from travelbook.catalog import registry
from travelbook.catalog.corpus import payload_refs
from travelbook.catalog.models import Origin
from travelbook.catalog.services import PAYLOAD_REFS
from travelbook.contracts import loader
from travelbook.core.refs import RESERVED, Ref
from travelbook.core.text import unstorable

CAPABILITY_VERSION = "v1"
# The installed local producers use these exact origins. The other
# descriptive routes remain unavailable, including optional segmentation.
LOCAL_ROUTES = frozenset(
    {
        ("V01", "photo_crop"),
        ("V06", "photo_crop"),
        ("V07", "photo_crop"),
        ("V10", "photo_crop"),
        ("V12", "document"),
    }
)
GRAPHIC_TYPES = frozenset({"V11", *(f"I{i:02}" for i in range(1, 10) if i != 4)})
GRAPHIC_ROUTES = frozenset((kind, "diagram") for kind in GRAPHIC_TYPES)
PROOF_ONLY_TYPES = frozenset(f"D{i:02}" for i in range(1, 9))
LOCAL_ROUTES = LOCAL_ROUTES | GRAPHIC_ROUTES
DEFAULT_MODES = frozenset({"text", "photo", "montage", "artifact", "diagram"})
_HASH = re.compile(r"[0-9a-f]{64}")

# A mode names a production route, not a semantic role. An origin is the
# representation of the resulting content, never a fallback to another type.
_ROUTES = MappingProxyType(
    {
        "V01": (("document", "photo"), ("photo_crop", "photo")),
        "V02": (("photo_crop", "segmentation"),),
        "V03": (("generated", "image_provider"),),
        "V04": (("generated", "image_provider"),),
        "V05": (("generated", "image_provider"),),
        "V06": (("photo_crop", "montage"), ("generated", "image_provider")),
        "V07": (("document", "photo"), ("photo_crop", "photo")),
        "V08": (("generated", "image_provider"),),
        "V09": (("generated", "image_provider"),),
        "V10": (("photo_crop", "photo"),),
        "V11": (("diagram", "diagram"),),
        "V12": (("document", "artifact"), ("photo_crop", "artifact")),
        **{f"I{i:02}": (("diagram", "diagram"),) for i in range(1, 10)},
        **{f"T{i:02}": (("text", "text"),) for i in range(1, 11)},
        **{f"D{i:02}": (("decorative", "template"),) for i in range(1, 9)},
    }
)


@dataclass(frozen=True)
class Capability:
    version: str
    routes: tuple[tuple[str, str], ...]
    required_fields: tuple[str, ...]
    optional_fields: tuple[str, ...]
    template_owned: bool

    @property
    def origins(self) -> tuple[str, ...]:
        return tuple(origin for origin, _mode in self.routes)


@cache
def entries() -> Mapping[str, Capability]:
    """The complete, immutable capability table, checked against the contracts."""
    branches = {
        branch["properties"]["type"]["const"]: branch["properties"]["payload"]
        for branch in loader.schema(loader.PAYLOAD_SCHEMA)["oneOf"]
    }
    if set(_ROUTES) != set(registry.entries()) or set(_ROUTES) != set(branches):
        raise ValueError("the capability table must cover precisely the frozen component types")
    result = {}
    for kind, routes in _ROUTES.items():
        origins = tuple(origin for origin, _mode in routes)
        if (
            not origins
            or len(set(origins)) != len(origins)
            or not set(origins) <= set(Origin.values)
        ):
            raise ValueError(f"{kind}: invalid capability origins")
        payload = branches[kind]
        required = tuple(payload["required"])
        result[kind] = Capability(
            version=CAPABILITY_VERSION,
            routes=routes,
            required_fields=required,
            optional_fields=tuple(key for key in payload["properties"] if key not in required),
            template_owned=kind not in loader.request_types(),
        )
    return MappingProxyType(result)


def allows_origin(component_type: str, origin: str) -> bool:
    cap = entries().get(component_type)
    return cap is not None and origin in cap.origins


@dataclass(frozen=True)
class Availability:
    configured: bool
    sufficient_evidence: bool
    validated_content: bool

    @property
    def ready(self) -> bool:
        # Validated existing content does not disappear merely because a
        # producer is now disabled; eligibility is checked by lifecycle.
        return self.sufficient_evidence and self.validated_content


def availability(
    component_type: str,
    origin: str,
    *,
    configured_modes: frozenset[str] | None = None,
    sufficient_evidence: bool = False,
    validated_content: bool = False,
) -> Availability:
    """Describe three distinct levels using trusted server validation results."""
    if not allows_origin(component_type, origin):
        raise ValueError("origin is not allowed for this component type")
    if type(sufficient_evidence) is not bool or type(validated_content) is not bool:
        raise ValueError("availability requires boolean validation results")
    if validated_content and not sufficient_evidence:
        raise ValueError("validated content requires sufficient evidence")
    mode = dict(entries()[component_type].routes)[origin]
    configured = (
        mode in DEFAULT_MODES and (mode == "text" or (component_type, origin) in LOCAL_ROUTES)
        if configured_modes is None
        else mode in configured_modes
    )
    return Availability(configured, sufficient_evidence, validated_content)


def _canonical_ref(value: str) -> str:
    ref = Ref.parse(value)
    if ref not in RESERVED:
        try:
            return str(Ref(ref.kind, str(UUID(ref.id))))
        except ValueError as error:
            raise ValueError("cache identity requires a canonical persisted reference") from error
    return str(ref)


def _canonical_payload(value, key=None):
    if isinstance(value, dict):
        return {name: _canonical_payload(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [_canonical_payload(item, key) for item in value]
    if isinstance(value, str):
        if unstorable(value):
            raise ValueError("payload contains unstorable text")
        if key in PAYLOAD_REFS:
            return _canonical_ref(value)
    return value


def _digest(value: str) -> str:
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValueError("cache identity requires SHA-256 digests")
    return value


def cache_identity(
    *,
    trip_id: UUID | str,
    revision: int,
    corpus_generation: int,
    component_type: str,
    role: str,
    origin: str,
    subject_ref: str,
    scope_ref: str,
    payload: dict,
    description: str,
    visual_constraints: tuple[str, ...],
    allowed_representation: str,
    source_refs: tuple[str, ...],
    dependencies: tuple[str, ...],
    evidence_hashes: Mapping[str, str],
    production_version: str,
    configuration_hash: str,
) -> str:
    """Hash a validated production input within its trip and corpus fence.

    The caller must own the trip and resolve the complete transitive evidence
    closure under that fence, hashing the actual immutable evidence content
    (not just IDs). Check the direct references here so an omitted direct
    input cannot accidentally alias a different cache entry. The later
    evidence service owns closure completeness, scope and authorization.
    The request's separate visual instructions are bound directly. The caller
    must compute configuration_hash on the server from the complete effective
    production configuration, including the requested aspect, target pixel
    dimensions, provider/model settings and any other consumed options.
    Do not use a client-supplied digest or include raw provider credentials.
    """
    if not registry.allows(component_type, role) or not allows_origin(component_type, origin):
        raise ValueError("invalid component type, role or origin")
    if loader.payload_problems(component_type, payload):
        raise ValueError("invalid typed payload")
    if type(revision) is not int or revision < 1:
        raise ValueError("invalid revision")
    if type(corpus_generation) is not int or corpus_generation < 0:
        raise ValueError("invalid corpus generation")
    if (
        not isinstance(production_version, str)
        or not production_version.strip()
        or unstorable(production_version)
    ):
        raise ValueError("production version is required")
    if not isinstance(visual_constraints, (tuple, list)):
        raise ValueError("visual constraints must be an ordered array")
    instructions = (description, allowed_representation, *visual_constraints)
    if any(not isinstance(value, str) or unstorable(value) for value in instructions):
        raise ValueError("invalid production instructions")
    canonical = _canonical_payload(payload)
    subject = _canonical_ref(subject_ref)
    scope = _canonical_ref(scope_ref)
    sources = tuple(map(_canonical_ref, source_refs))
    depends = tuple(map(_canonical_ref, dependencies))
    hashes = {}
    for ref, content_hash in evidence_hashes.items():
        name = _canonical_ref(ref)
        if name in hashes:
            raise ValueError("duplicate canonical evidence reference")
        hashes[name] = _digest(content_hash)
    required = {subject, scope, *sources, *depends, *payload_refs(canonical)}
    required.difference_update(map(str, RESERVED))
    if not required <= hashes.keys():
        raise ValueError("cache identity is missing direct evidence hashes")
    identity = {
        "trip": str(UUID(str(trip_id))),
        "revision": revision,
        "corpus_generation": corpus_generation,
        "type": component_type,
        "role": role,
        "origin": origin,
        "subject": subject,
        "scope": scope,
        "payload": canonical,
        "description": description,
        "visual_constraints": visual_constraints,
        "allowed_representation": allowed_representation,
        "sources": sources,
        "dependencies": depends,
        "evidence": hashes,
        "registry": registry.digest(),
        "payload_contract": loader.digest(loader.PAYLOAD_SCHEMA),
        "capability": entries()[component_type].version,
        "production": production_version,
        "configuration": _digest(configuration_hash),
    }
    encoded = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
