"""The L1 role: what one photo is asked, and what the answer must satisfy.

Pure functions: nothing here reads or writes the database, the storage or a
provider. ``build_prompt`` is what is sent for one photo; ``output_problems``
says what is wrong with an answer before anything is stored; ``Versions``
names the prompt and the configuration an analysis is made under.

The system message is the two runtime prompts of the handoff, copied byte for
byte under ``contracts/prompts`` and read through ``contracts.loader.prompt``
-- the common part and the role, nothing added. Its SHA-256 is the
``prompt_version`` of every call. The user message is data: the context the
specification names for L1 (spec/03), serialized as one JSON object, with the
compact contract the answer has to satisfy. Rules for the model belong to the
prompts; this module adds none of its own words to what is sent.

What this module does decide is what the host accepts: the photo analysed is
the photo asked for; a request asks for a component type a photo may ask for,
with a role of that type; every reference is the photo or a record the same
response declares; a character asked for from a photo has no known identity.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from django.conf import settings

from travelbook.catalog import registry
from travelbook.catalog.services import PAYLOAD_REFS
from travelbook.contracts.checks import envelope_problems, local_ids, members, named, unstorable
from travelbook.contracts.loader import digest, payload_problems, prompt, roles, schema
from travelbook.contracts.problems import Problem, Problems
from travelbook.core.refs import Ref
from travelbook.gateway.interface import Image, Prompt, Validator
from travelbook.trips.services import LANGUAGE_CODES

# The operation names the runtime prompt and the job; the schema is the
# contract the answer has to satisfy.
OPERATION = "l1"
SCHEMA = "l1"

# The component types a photo may ask for: the visual types the catalog
# activates at L1 whose references L1 can ground (architecture review, 14.1),
# without V01, which the host makes from the photo itself. Claim-bearing
# types need a claim, which L1 neither receives nor emits; a text from L1
# could quote no answer; the palette I06 is measured by code.
OFFERED_TYPES = ("V02", "V03", "V04", "V05", "V07", "V10", "V12")
# The field of V05 that says whether a person is identified.
IDENTITY_FIELD = "identity_known"

# The model L1 runs under, as configured; the gateway verifies it (spec/07).
MODEL_SETTING = "RUNWARE_MODEL_L1"


# --- The system message and its version --------------------------------------


def system_prompt() -> str:
    """The common part and the role, each as copied: the whole system message."""
    return prompt("common")[0] + prompt(OPERATION)[0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# The SHA-256 of the UTF-8 bytes of the system message, which are the bytes of
# the two copied files one after the other.
PROMPT_VERSION = _sha256(system_prompt().encode("utf-8"))


def config_version(model_id: str) -> str:
    """The version of everything else an analysis depends on: the contract it
    was validated against, the component registry, what a photo may ask for,
    and the model."""
    document = {
        "model": model_id,
        "schema": digest(SCHEMA),
        "registry": registry.digest(),
        "offered": list(OFFERED_TYPES),
    }
    return _sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def configured_model() -> str:
    """The model configured for L1. ``ValueError`` when none is."""
    model = getattr(settings, MODEL_SETTING, "")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"no model is configured for L1 ({MODEL_SETTING})")
    return model.strip()


@dataclass(frozen=True, slots=True)
class Versions:
    """What an analysis is made under. An accepted analysis counts for a photo
    only under the versions in force: a new prompt, contract or model analyses
    the photo again."""

    model_id: str
    prompt_version: str
    config_version: str

    @classmethod
    def current(cls, model_id: str | None = None) -> Versions:
        """The versions in force: the prompt as deployed, and the model given
        or the one configured. An explicitly blank id is no model, whatever
        the setting says."""
        if model_id is not None and not str(model_id).strip():
            raise ValueError("the model id of the analysis is blank")
        model = configured_model() if model_id is None else str(model_id).strip()
        return cls(model, PROMPT_VERSION, config_version(model))


# --- The data message --------------------------------------------------------


# What a schema says for a machine and not for a model.
_QUIET = frozenset({"$schema", "$id", "description"})
# ``^(?:asset|observation|object):…`` -- the kinds a position accepts.
_KINDS = re.compile(r"^\^\(\?:([a-z|]+)\):")


def _compact(node: object) -> object:
    """A contract without what the model cannot use: the same rules, shorter.
    A pattern that names kinds of reference becomes the list of the kinds."""
    if isinstance(node, Mapping):
        compact = {}
        for key, value in node.items():
            if key == "properties":
                compact[key] = {name: _compact(subschema) for name, subschema in value.items()}
                continue
            if key in _QUIET:
                continue
            if key == "pattern":
                kinds = _KINDS.match(str(value))
                if kinds:
                    compact["kinds"] = kinds.group(1).split("|")
                continue
            compact[key] = _compact(value)
        return compact
    if isinstance(node, list | tuple):
        return [_compact(item) for item in node]
    return node


@cache
def offered_roles() -> tuple[str, ...]:
    """The roles the offered types use, in the order of the contract."""
    used = {role for component_type in OFFERED_TYPES for role in _entry(component_type).slot_roles}
    return tuple(role for role in roles() if role in used)


def _entry(component_type: str):
    entry = registry.get(component_type)
    if entry is None:
        # A test compares the offered types with the registry.
        raise ValueError(f"the component registry has no entry for {component_type}")
    return entry


@cache
def payload_contract(component_type: str) -> Mapping[str, Any]:
    """The ``payload`` part of the branch of a component type."""
    for branch in schema("component_payloads")["oneOf"]:
        if branch["properties"]["type"]["const"] == component_type:
            return branch["properties"]["payload"]
    raise ValueError(f"the payload contract has no branch for {component_type}")


@cache
def offered() -> list[dict[str, Any]]:
    """What a photo may ask for: each type with its roles and its payload."""
    return [
        {
            "type": component_type,
            "roles": list(_entry(component_type).slot_roles),
            "payload": _compact(payload_contract(component_type)),
        }
        for component_type in OFFERED_TYPES
    ]


@cache
def output_contract() -> dict[str, Any]:
    """The contract of an L1 output, compact, asking for what a photo may ask
    for: the types and roles of a request are the offered ones."""
    compact = _compact(schema(SCHEMA))
    request = compact["properties"]["requests"]["items"]["properties"]
    request["type"] = {"enum": list(OFFERED_TYPES)}
    request["role"] = {"enum": list(offered_roles())}
    return compact


def build_context(
    *,
    asset_ref: str,
    language: str,
    width: int,
    height: int,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The context of one photo, as spec/03 names its input:
    ``{asset_id, language, dimensions_px, metadata, allowed_component_types}``
    -- the dimensions are those of the oriented proxy, the metadata only what
    is allowed and known (none until the assets service hands any) -- and the
    contract the answer has to satisfy."""
    if language not in LANGUAGE_CODES:
        raise ValueError(f"the language of a trip is one of: {', '.join(LANGUAGE_CODES)}")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise ValueError("the dimensions of a photo are whole pixels, positive")
    return {
        "asset_id": asset_ref,
        "language": language,
        "dimensions_px": {"width": width, "height": height},
        "metadata": dict(metadata or {}),
        "allowed_component_types": offered(),
        "output_schema": output_contract(),
    }


def serialize(context: Mapping[str, Any]) -> str:
    """The context as one JSON object: the user message, and nothing else."""
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def build_prompt(
    *,
    asset_ref: str,
    language: str,
    width: int,
    height: int,
    image: Image,
    metadata: Mapping[str, Any] | None = None,
) -> Prompt:
    """What is sent for one photo: the system message, the context as data and
    the oriented proxy -- one image, never an original and never an address."""
    context = build_context(
        asset_ref=asset_ref,
        language=language,
        width=width,
        height=height,
        metadata=metadata,
    )
    return Prompt(
        operation=OPERATION,
        prompt_version=PROMPT_VERSION,
        system=system_prompt(),
        user=serialize(context),
        images=(image,),
        selector=asset_ref,
    )


def input_hash(prompt: Prompt) -> str:
    """SHA-256 of everything that was sent: the system message, the data
    message and each image with its media type."""
    digest = hashlib.sha256()
    for text in (prompt.system, prompt.user):
        data = text.encode("utf-8")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    for image in prompt.images:
        data = image.data
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(image.media_type.encode("ascii") + b"\0" + data)
    return digest.hexdigest()


# --- What the host accepts ---------------------------------------------------


def _grounded(
    text: object, at: str, photo: Ref, declared: set[tuple[str, str]], problems: Problems
) -> None:
    """A reference in a request is the photo analysed or a record the same
    response declares. The model was shown one photo and nothing else of the
    trip, so it can name nothing else."""
    try:
        ref = Ref.parse(text)
    except ValueError:
        return  # written wrongly: the envelope says so
    if ref != photo and (ref.kind, ref.id) not in declared:
        problems.add(
            at, "ref", f"{ref} is neither the photo analysed nor a record this response declares"
        )


def _storable_problems(value: object, at: str, name: str, problems: Problems) -> None:
    """The one rule of a storable text (``contracts.checks.unstorable``), said
    for every free text of the output: the description of the analysis, the
    text of an observation, a label and its attributes, and the free texts of
    a request -- its description, its visual constraints and the description
    its payload carries. Said here, so that the one repair mends it before the
    call is paid for instead of the answer being thrown away after it."""
    if (character := unstorable(value)) is not None:
        problems.add(
            at, "text", f"{name} holds {named(character)}, a character that cannot be stored"
        )


def _request_problems(
    item: dict, where: str, photo: Ref, declared: set[tuple[str, str]], problems: Problems
) -> None:
    asset_ref = str(photo)
    component_type = item.get("type")
    if component_type not in OFFERED_TYPES:
        problems.add(
            f"{where}.type",
            "type",
            f"{component_type!r} is not a component type a photo may ask for; "
            "it is one of: " + ", ".join(OFFERED_TYPES),
        )
    elif item.get("role") not in _entry(component_type).slot_roles:
        problems.add(
            f"{where}.role",
            "role",
            f"{item.get('role')!r} is not a role of {component_type}; "
            "it is one of: " + ", ".join(_entry(component_type).slot_roles),
        )
    problems.extend(payload_problems(component_type, item.get("payload"), path=f"{where}.payload"))
    _storable_problems(item.get("description"), f"{where}.description", "description", problems)
    constraints = item.get("visual_constraints")
    for number, constraint in enumerate(constraints if isinstance(constraints, list) else []):
        _storable_problems(
            constraint, f"{where}.visual_constraints[{number}]", "constraint", problems
        )
    payload = item.get("payload")
    if isinstance(payload, dict):
        _storable_problems(
            payload.get("description"), f"{where}.payload.description", "description", problems
        )
    if item.get("scope_ref") != asset_ref:
        problems.add(
            f"{where}.scope_ref", "scope", "a request made from one photo is scoped to that photo"
        )
    for key in ("subject_ref", "scope_ref"):
        _grounded(item.get(key), f"{where}.{key}", photo, declared, problems)
    sources = item.get("source_refs")
    for index, source in enumerate(sources if isinstance(sources, list) else []):
        _grounded(source, f"{where}.source_refs[{index}]", photo, declared, problems)
    payload = item.get("payload")
    if isinstance(payload, dict):
        if component_type == "V05" and payload.get(IDENTITY_FIELD) is not False:
            problems.add(
                f"{where}.payload.{IDENTITY_FIELD}",
                "identity",
                "L1 does not identify a person: a character asked for from a photo has "
                "no known identity (identity_known is false)",
            )
        for key, value, at, _container, _draft in members(payload, f"{where}.payload"):
            if key not in PAYLOAD_REFS:
                continue
            for reference in value if isinstance(value, list) else [value]:
                if reference is not None:
                    _grounded(reference, at, photo, declared, problems)


def output_problems(response: object, *, asset_ref: str) -> list[Problem]:
    """What is wrong with an output of L1 for the photo ``asset_ref``, from the
    output alone: everything the envelope checks (the contract, local IDs,
    references, the bounding boxes), and the rules of L1 that need nothing
    else. Whether a photo and its records exist in the trip is the work of the
    services that write them."""
    if not isinstance(response, dict):
        return [Problem("$", "not_json", "The output is not one JSON object.")]
    problems = Problems()
    problems.extend(envelope_problems(SCHEMA, response))
    if response.get("asset_id") != asset_ref:
        problems.add("$.asset_id", "asset", "is not the photo this analysis was made for")
    _storable_problems(response.get("description"), "$.description", "description", problems)
    photo = Ref.parse(asset_ref)
    declared = {(found.kind, found.token) for found in local_ids(response)}
    observations = response.get("observations")
    for index, item in enumerate(observations if isinstance(observations, list) else []):
        if isinstance(item, dict):
            _storable_problems(item.get("text"), f"$.observations[{index}].text", "text", problems)
    objects = response.get("objects")
    for index, item in enumerate(objects if isinstance(objects, list) else []):
        if not isinstance(item, dict):
            continue
        _storable_problems(item.get("label"), f"$.objects[{index}].label", "label", problems)
        attributes = item.get("attributes")
        for number, attribute in enumerate(attributes if isinstance(attributes, list) else []):
            _storable_problems(
                attribute, f"$.objects[{index}].attributes[{number}]", "attribute", problems
            )
    requests = response.get("requests")
    for index, item in enumerate(requests if isinstance(requests, list) else []):
        if isinstance(item, dict):
            _request_problems(item, f"$.requests[{index}]", photo, declared, problems)
    return problems.items


def validator(asset_ref: str) -> Validator:
    """``output_problems`` for one photo, as the gateway is given it."""

    def validate(response: Mapping[str, Any]) -> Iterable[Problem]:
        return output_problems(response, asset_ref=asset_ref)

    return validate


# Lane B — PR-09: L2 sends the compact form of a contract as well.
compact = _compact


__all__ = [
    "IDENTITY_FIELD",
    "MODEL_SETTING",
    "OFFERED_TYPES",
    "OPERATION",
    "PROMPT_VERSION",
    "SCHEMA",
    "Versions",
    "build_context",
    "build_prompt",
    "compact",
    "config_version",
    "configured_model",
    "input_hash",
    "offered",
    "offered_roles",
    "output_contract",
    "output_problems",
    "payload_contract",
    "serialize",
    "system_prompt",
    "validator",
]
