"""The output contracts of the five roles, and the payload contract.

The files under ``schemas/`` are byte-for-byte copies of the handoff's
``contracts/*.schema.json`` (PR-03); a test compares their SHA-256 with the
baseline in ``docs/handoff-baseline.sha256``. They are read once and checked
to be valid schemas of draft 2020-12. Nothing here edits one to fit a layer:
a schema says the shape of an output, and what it cannot say -- references
that exist, order inside a bounding box, a quote that is exact -- is the work
of the other modules of this package and of the services.

The runtime prompts under ``prompts/`` are copies too; ``prompt`` reads one
and names its version.

The problem messages are written for the model that has to repair its output:
they name the place and what is wrong there, and nothing of the inside of the
service.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, best_match

from travelbook.contracts.problems import Problem

# The outputs of the roles, and the contract of every typed payload.
SCHEMA_NAMES = ("l1", "l2", "l3", "l4", "l5_plan", "l5_review", "l5_write")
PAYLOAD_SCHEMA = "component_payloads"
DIALECT = "https://json-schema.org/draft/2020-12/schema"
# The version in the ``$id`` of every output schema, ``urn:travelbook:<name>:v1``.
VERSION = "v1"

SCHEMA_DIR = Path(__file__).with_name("schemas")

# The runtime prompts of the roles, copies too (``prompts/``): the common part
# and one per role.
PROMPT_NAMES = ("common", "l1", "l2", "l3", "l4", "l5_plan", "l5_review", "l5_write")
PROMPT_DIR = Path(__file__).with_name("prompts")

_NOUNS = {
    "object": "an object",
    "array": "a list",
    "string": "a string",
    "number": "a number",
    "integer": "a whole number",
    "boolean": "true or false",
    "null": "null",
}
# "Additional properties are not allowed ('a', 'b' were unexpected)"
_UNEXPECTED = re.compile(r"\((.*) (?:was|were) unexpected\)")
_QUOTED = re.compile(r"'([^']*)'")


def _checked(name: str) -> str:
    if name not in (*SCHEMA_NAMES, PAYLOAD_SCHEMA):
        raise ValueError(f"no such contract: {name}")
    return name


@cache
def _parsed(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / f"{_checked(name)}.schema.json"
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError(f"the contract {name} cannot be read") from error


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@cache
def schema(name: str) -> Mapping[str, Any]:
    """A contract, read-only at every depth."""
    return _freeze(_parsed(_checked(name)))


@cache
def digest(name: str) -> str:
    """SHA-256 of the file of a contract, as the baseline lists it."""
    return hashlib.sha256((SCHEMA_DIR / f"{_checked(name)}.schema.json").read_bytes()).hexdigest()


def _prompt_name(name: str) -> str:
    if name not in PROMPT_NAMES:
        raise ValueError(f"no such prompt: {name}")
    return name


@cache
def prompt(name: str) -> tuple[str, str]:
    """The text of a runtime prompt and the SHA-256 of its bytes: the
    ``prompt_version`` of every call that used it."""
    data = (PROMPT_DIR / f"{_prompt_name(name)}.md").read_bytes()
    try:
        return data.decode("utf-8"), hashlib.sha256(data).hexdigest()
    except UnicodeDecodeError as error:
        raise ValueError(f"the prompt {name} is not UTF-8 text") from error


@cache
def prompt_next(name: str) -> tuple[str, str] | None:
    """The NEXT VERSION of a runtime prompt, written by this project, and the
    SHA-256 of its bytes; None where no next version is written. The copied
    prompt of the handoff is a version too and never changes: a change of the
    rules is a new file beside it, under ``prompts/next/``, pinned by one
    SHA-256 line in the versions baseline of this project
    (``next_versions``) -- never an edit of a file in place, and never an
    instruction written in code. A next version that says nothing is refused
    here: it would change the version a write records while the message
    carries no rule."""
    path = PROMPT_DIR / "next" / f"{_prompt_name(name)}.v2.md"
    if not path.is_file():
        return None
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"the prompt {name} is not UTF-8 text") from error
    if not text.strip():
        raise ValueError(f"{name}: the next version of the prompt is empty")
    return text, hashlib.sha256(data).hexdigest()


def next_versions() -> dict[str, str]:
    """The versions baseline of this project: ``{file name: SHA-256}`` of
    every next version written, read from ``prompts/next/baseline.sha256``
    -- one line per file, ``hash`` two spaces ``name``, as the handoff
    baseline is written. A version file that is not listed, a hash that does
    not match, and a listed line without its file are refused: a version is
    a new file and one baseline line, never an edit in place."""
    baseline = PROMPT_DIR / "next" / "baseline.sha256"
    recorded: dict[str, str] = {}
    for line in baseline.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        digest, _, name = line.partition("  ")
        recorded[name.strip()] = digest.strip()
    return recorded


@cache
def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(_parsed(name))


def load() -> None:
    """Read and check every contract; ``ValueError`` names what is wrong.

    Called when the application starts: a release whose contracts are broken
    does not start.
    """
    problems = []
    for name in (*SCHEMA_NAMES, PAYLOAD_SCHEMA):
        document = _parsed(name)
        try:
            Draft202012Validator.check_schema(document)
        except SchemaError as error:
            problems.append(f"{name}: {error.message}")
        if document.get("$schema") != DIALECT:
            problems.append(f"{name}: is not a schema of {DIALECT}")
        if name != PAYLOAD_SCHEMA and document.get("$id") != f"urn:travelbook:{name}:{VERSION}":
            problems.append(f"{name}: its $id is not urn:travelbook:{name}:{VERSION}")
    for name in PROMPT_NAMES:
        try:
            if not prompt(name)[0].strip():
                problems.append(f"{name}: the prompt is empty")
            next_version = prompt_next(name)
            if next_version is not None and not next_version[0].strip():
                problems.append(f"{name}: the next version of the prompt is empty")
        except (OSError, ValueError) as error:
            problems.append(f"{name}: {error}")
    if problems:
        raise ValueError("the contracts are not valid: " + "; ".join(problems))


def _show(value: object, limit: int = 60) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _listed(values, limit: int = 12) -> str:
    names = [str(value) for value in values]
    listed = ", ".join(names[:limit])
    return listed + (f", … ({len(names)} in all)" if len(names) > limit else "")


def _extra_fields(error) -> list[str]:
    """The fields an ``additionalProperties`` error names: one error for them
    all. Their names are in the message; the path of the error is the path of
    the object, not of a field."""
    found = _UNEXPECTED.search(error.message)
    return _QUOTED.findall(found.group(1)) if found else []


def _describe(error) -> tuple[str, str]:
    """``(code, message)`` for one error of the schema library."""
    keyword, expected, value = error.validator, error.validator_value, error.instance
    if keyword == "additionalProperties":
        names = _extra_fields(error)
        return "unknown_field", (
            f"{_listed(names)}: not a field of this object" if names else error.message
        )
    if keyword == "required":
        missing = [name for name in expected if name not in value]
        return "missing_field", "missing: " + ", ".join(missing)
    if keyword == "const":
        return "value", f"must be {expected!r}"
    if keyword == "enum":
        return "value", "must be one of: " + _listed(expected)
    if keyword == "type":
        kinds = expected if isinstance(expected, list) else [expected]
        return "type", "must be " + " or ".join(_NOUNS.get(kind, kind) for kind in kinds)
    if keyword == "pattern":
        return "format", f"{_show(value)} does not have the required form"
    if keyword in ("anyOf", "oneOf", "allOf"):
        return _alternative(error)
    if keyword == "minLength":
        return "length", f"must be at least {expected} characters long"
    if keyword == "maxLength":
        return "length", f"must be at most {expected} characters long"
    if keyword == "minItems":
        return "length", f"must have at least {expected} items"
    if keyword == "maxItems":
        return "length", f"must have at most {expected} items"
    if keyword == "minimum":
        return "range", f"must be at least {expected}"
    if keyword == "maximum":
        return "range", f"must be at most {expected}"
    if keyword == "exclusiveMinimum":
        return "range", f"must be greater than {expected}"
    if keyword == "exclusiveMaximum":
        return "range", f"must be less than {expected}"
    if keyword == "uniqueItems":
        return "duplicate", "must not have the same item twice"
    return "invalid", error.message


def _alternative(error) -> tuple[str, str]:
    """An error of ``anyOf``, ``oneOf`` or ``allOf``: what the value could
    have been. When every branch says one thing -- ``3`` or ``null`` -- all of
    them are named; otherwise the most relevant one is."""
    if not error.context:
        return "value", "is not a valid value for this field"
    leaves = [_describe(child) for child in error.context]
    if all(message.startswith("must be ") for _code, message in leaves):
        wanted = list(dict.fromkeys(message.removeprefix("must be ") for _code, message in leaves))
        return "value", "must be " + " or ".join(wanted)
    return _describe(best_match(error.context))


def _problem(error, path: str | None = None) -> Problem:
    code, message = _describe(error)
    where = error.json_path if path is None else path + error.json_path[1:]
    if code == "unknown_field":
        names = _extra_fields(error)
        if len(names) == 1:
            where += "." + names[0]
    return Problem(where, code, message)


def schema_problems(name: str, data: object) -> list[Problem]:
    """What ``data`` has that the contract ``name`` does not allow."""
    return [_problem(error) for error in _validator(_checked(name)).iter_errors(data)]


@cache
def _payload_validators() -> dict[str, Draft202012Validator]:
    """One validator per component type: the ``payload`` part of its branch."""
    branches = {}
    for branch in _parsed(PAYLOAD_SCHEMA)["oneOf"]:
        properties = branch["properties"]
        branches[properties["type"]["const"]] = Draft202012Validator(properties["payload"])
    return branches


def component_types() -> tuple[str, ...]:
    """Every type a payload exists for, in the order of the contract."""
    return tuple(_payload_validators())


def payload_problems(
    component_type: object, payload: object, *, path: str = "$.payload"
) -> list[Problem]:
    """Problems of one typed payload. A type that has no payload is one problem
    of its own; the payload is not looked at then."""
    if not isinstance(component_type, str) or component_type not in _payload_validators():
        return [Problem(path, "unknown_type", f"{_show(component_type)} is not a component type")]
    return [
        _problem(error, path)
        for error in _payload_validators()[component_type].iter_errors(payload)
    ]


# What the catalog reads itself in a request item: the typed payload, the
# references and the type with its role. Every other member is checked here
# against the contract of the output, so that a request made by the host --
# which no layer schema has seen -- meets the same limits. The local ID is
# not required: it names an item of a model response, and a request the host
# makes is not part of one (the contract of an output asks for it there).
_READ_BY_CATALOG = (
    "payload",
    "subject_ref",
    "scope_ref",
    "source_refs",
    "type",
    "role",
    "local_id",
)


@cache
def _request_item_validator() -> Draft202012Validator:
    item = schema("l1")["properties"]["requests"]["items"]
    return Draft202012Validator(
        {
            **item,
            "required": [name for name in item["required"] if name not in _READ_BY_CATALOG],
            # A member the catalog reads itself stays allowed and is not
            # looked at here; ``additionalProperties`` keeps refusing the rest.
            "properties": {**item["properties"], **dict.fromkeys(_READ_BY_CATALOG, True)},
        }
    )


def request_item_problems(item: object, *, path: str = "$") -> list[Problem]:
    """Problems of a request item outside its payload, its references and its
    type: the description, the visual constraints, the priority, an unknown
    member. Something that is not an object is left to the caller."""
    if not isinstance(item, dict):
        return []
    return [_problem(error, path) for error in _request_item_validator().iter_errors(item)]


@cache
def roles() -> tuple[str, ...]:
    """The semantic roles a request can name, in the order of the contract."""
    return tuple(schema("l1")["properties"]["requests"]["items"]["properties"]["role"]["enum"])


@cache
def request_types() -> tuple[str, ...]:
    """The types a request can name: every component type except the eight
    decorations (D01--D08), which a template brings and no role asks for."""
    return tuple(schema("l1")["properties"]["requests"]["items"]["properties"]["type"]["enum"])


__all__ = [
    "DIALECT",
    "PAYLOAD_SCHEMA",
    "PROMPT_DIR",
    "PROMPT_NAMES",
    "SCHEMA_DIR",
    "SCHEMA_NAMES",
    "VERSION",
    "component_types",
    "digest",
    "load",
    "next_versions",
    "payload_problems",
    "prompt",
    "prompt_next",
    "request_item_problems",
    "request_types",
    "roles",
    "schema",
    "schema_problems",
]
