"""Materializing a request: the payload as the records give it.

A request says what it asks for; the records it cites say what is so. The
two were compared when the request was stored, against the records as they
were then (``knowledge.services``). Before a request is produced, scheduled
or used they are compared again, against the records as they are now
(``artwork.services.materialize``):

* a value shown is the value of the claim it cites;
* an object shown lies in the photo it names, and was located in it;
* a scene is about the memory it cites, and rests on an action the person
  confirmed; an action of a panel is a claim of that memory;
* a callout points at the subject its claim is about;
* what is shown as a fact stands on a claim that is not uncertain; a favorite
  and a number on a rating scale stand on one the person gave;
* a unit, a period and the bounds of a scale are grounded in a record the
  request cites: a member no record carries is invented, and the type takes
  its fallback;
* one claim is cited once inside a table, a chart and a process;
* a map has no edge to a node that is not on it.

Nothing here decides what a text means or supplies a missing number: code
reads and compares. What cannot be grounded is a problem, and a request with
a problem is not available (``artwork.services.availability``).

The resolved inputs -- the request, and what its records said -- are hashed
into the cache key of the request: the same inputs give the same key, and a
changed record or payload gives another.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from travelbook.artwork import evidence
from travelbook.catalog import lifecycle
from travelbook.catalog.services import PAYLOAD_REFS
from travelbook.contracts.checks import members
from travelbook.contracts.problems import Problem, Problems
from travelbook.core import refs
from travelbook.core.refs import Ref

if TYPE_CHECKING:
    from travelbook.catalog.models import ComponentRequest

# The layout of the material a cache key is taken over.
INPUTS_VERSION = 1
# What a claim says of itself (``contracts.status``): one the person made,
# and one L4 only supposes.
STATED = "user_confirmed"
UNCERTAIN = "uncertain"
# The members a number is shown with: what the person's answer supplies, not
# what the payload may add (spec/04: comparable verified values, units and
# period mandatory, and no arbitrary scale). ``None`` means "not given"; a
# member that is present and that no cited record carries is invented, and
# the type takes its fallback. No record carries one yet -- the claims and
# the requests have no field for them -- so the numbers stay ungrounded
# until PR-13 and PR-23 give the fields (ADR-0048).
NUMERIC_MEMBERS = ("unit", "period", "scale_min", "scale_max")


@dataclass(frozen=True, slots=True)
class Resolved:
    """A request read against its records."""

    # The payload as the records give it: a reference becomes what its record
    # says, a value a record determines becomes that value.
    resolved: dict
    # ``{reference: what its record says}``, for the records that could be read.
    records: dict
    # Where the records differ from what the request says.
    problems: tuple[Problem, ...]


def cited(request: ComponentRequest) -> list[str]:
    """Every reference a request cites: its subject, its scope, its sources,
    the references of its payload, and what it depends on."""
    found = [request.subject_ref, request.scope_ref, *request.source_refs]
    for key, value, _where, _container, _draft in members(request.payload):
        if key in PAYLOAD_REFS:
            found.extend(value if isinstance(value, list) else [value])
    found.extend(request.dependencies)
    return [item for item in found if isinstance(item, str)]


def _same(given: object, stored: object) -> bool:
    """Whether a payload repeats the value of a claim. ``true`` is not ``1``."""
    if isinstance(given, bool) or isinstance(stored, bool):
        return isinstance(given, bool) and isinstance(stored, bool) and given == stored
    if isinstance(given, int | float) and isinstance(stored, int | float):
        return given == stored
    return type(given) is type(stored) and given == stored


def _placeholder(value: object) -> bool:
    """Whether a reference is the placeholder of a draft's option: no record
    stands for it yet. ``catalog.lifecycle.waiting_problems`` says so."""
    if not isinstance(value, str):
        return False
    try:
        return Ref.parse(value).placeholder_index is not None
    except ValueError:
        return False


def _written(value: object) -> str | None:
    """A reference as it is written canonically; None when the member holds
    no reference at all. A record is one row, and the database reads its id
    in either spelling of a UUID, so a member that spells it otherwise names
    the same record and is compared as it (ADR-0048)."""
    if not isinstance(value, str):
        return None
    try:
        return str(Ref.parse(value))
    except ValueError:
        return None


def _views(node: object, records: dict, key: str | None = None) -> object:
    """The payload with every reference replaced by what its record says."""
    if isinstance(node, dict):
        return {name: _views(value, records, name) for name, value in node.items()}
    if isinstance(node, list):
        return [_views(value, records, key) for value in node]
    if key in PAYLOAD_REFS and isinstance(node, str):
        said = records.get(_written(node))
        return {"ref": node, "readable": said is not None} | (said or {})
    return node


def _period_grounded(claims: list[dict]) -> bool:
    """Whether the period of numbers is grounded in the claims they cite.

    The contract asks a period for I04 and I09 and gives them no field for it;
    the ruling is that it is grounded from the cited claims, and that a
    request whose period cannot be grounded is unavailable and falls back to
    text (ADR-0015; the gap is flagged to the owner). A claim record carries
    no period in this build, so nothing is grounded yet: the field arrives
    with PR-13 and PR-23 (ADR-0048).
    """
    return False


def _ungrounded_members(payload: dict, records: dict) -> list[str]:
    """The numeric members that are present but not grounded. A member is
    grounded only where a cited record carries the same value: a claim that
    says EUR does not ground a request that says USD, and a claim that says
    an evening does not ground a request that says the whole day. ``None``
    means "not given"; no record of this build carries one of the members at
    all -- the fields arrive with PR-13 and PR-23 (ADR-0048)."""
    found = []
    for name in NUMERIC_MEMBERS:
        value = payload.get(name)
        if value is None:
            continue
        if not any(said.get(name) == value for said in records.values()):
            found.append(name)
    return found


def _compare(
    request: ComponentRequest, payload: dict, resolved: dict, records: dict, reported: set[str]
) -> list[Problem]:
    """Where the records differ from what the request says. ``reported`` are
    the places the catalog already named for a reference out of force."""
    problems = Problems()
    component_type = request.type

    def facts(container: dict, name: str, where: str) -> dict | None:
        """What the record a member cites says; None when nothing can be read
        -- silently where the catalog said why or a draft still waits, with a
        problem otherwise."""
        if where in reported:
            return None
        found = records.get(_written(container.get(name)))
        if found is None:
            if _placeholder(container.get(name)):
                return None
            problems.add(
                where, "unreadable", f"the record {name} cites cannot be read, so it shows nothing"
            )
        return found

    def certain(claim: dict, where: str, what: str) -> None:
        if claim["status"] == UNCERTAIN:
            problems.add(
                where, "evidence", f"{what} stands on a claim that is not uncertain; this one is"
            )

    def repeats(claim: dict, shown: object, where: str, into: dict, name: str) -> None:
        """``shown`` must be the value of ``claim``. The resolved payload takes
        the value of the record, whatever the request says."""
        if not _same(shown, claim["value"]):
            problems.add(where, "value", "is not the value of the claim it cites")
        into[name] = claim["value"]

    def grounded(claims: list[dict], where: str) -> None:
        if claims and not _period_grounded(claims):
            problems.add(
                where, "period", "the period of the numbers is not grounded in the claims they cite"
            )

    def ungrounded(payload: dict, base: str) -> None:
        """A unit, a period or a scale bound that is present but that no cited
        record carries at the same value is invented. The type takes its
        fallback; a member grounded where a record says it is."""
        for name in _ungrounded_members(payload, records):
            problems.add(f"{base}.{name}", "ungrounded", "is on no record the request cites")

    def once(named: object, seen: dict[str, int], index: int, at: str, what: str) -> bool:
        """One claim is cited once inside a table, a chart or a process: the
        same claim under two labels -- however its id is spelled -- would show
        one number as two. False when ``named`` was cited at an earlier entry
        already."""
        written = _written(named)
        if written is None:
            return True
        first = seen.get(written)
        if first is not None:
            problems.add(
                f"{at}.claim_ref", "duplicate", f"the claim of {what} {first} is cited again here"
            )
            return False
        seen[written] = index
        return True

    if component_type in ("V02", "V10", "V12"):
        if payload.get("object_ref") is not None:
            found = facts(payload, "object_ref", "$.payload.object_ref")
            if found is not None:
                if found["asset_ref"] != _written(payload.get("asset_id")):
                    problems.add(
                        "$.payload.object_ref", "evidence", "the object is not in the photo named"
                    )
                if component_type != "V12" and (
                    found.get("bbox_xyxy") is None or found.get("certainty") != "visible"
                ):
                    # What the analysis only supposes is not located: there is
                    # no box to cut or crop around a guess.
                    problems.add(
                        "$.payload.object_ref",
                        "geometry",
                        "the object was not located in the photo: there is no box to cut or crop",
                    )
    elif component_type == "V05":
        if payload.get("identity_known") is True:
            problems.add(
                "$.payload.identity_known",
                "consent",
                "showing the face of a real person needs a consent on record, and none can be "
                "recorded in this build",
            )
    elif component_type in ("V08", "V09"):
        if request.subject_ref != _written(payload.get("memory_ref")):
            problems.add("$.subject_ref", "subject", "a scene is about the memory it cites")
        memory = facts(payload, "memory_ref", "$.payload.memory_ref")
        if memory is not None:
            claims = {claim["ref"]: claim for claim in memory["claims"]}
            if component_type == "V08" and not any(c["status"] == STATED for c in claims.values()):
                problems.add(
                    "$.payload.memory_ref",
                    "evidence",
                    "a story scene needs an action the person confirmed; the memory has none",
                )
            if component_type == "V09":
                for index, action in enumerate(payload.get("action_claim_refs") or []):
                    if _placeholder(action):
                        continue
                    claim = claims.get(_written(action))
                    if claim is None:
                        problems.add(
                            f"$.payload.action_claim_refs[{index}]",
                            "evidence",
                            "the action is not a claim of the memory the panel cites",
                        )
                    elif claim["status"] != STATED:
                        # A panel shows an action as it happened: one the
                        # person confirmed, as a story scene does -- not one
                        # an analysis only supposes.
                        problems.add(
                            f"$.payload.action_claim_refs[{index}]",
                            "evidence",
                            "an action shown is one the person confirmed; this claim was not",
                        )
    elif component_type == "V11":
        nodes = [node.get("id") for node in payload.get("nodes") or [] if isinstance(node, dict)]
        if len(set(nodes)) != len(nodes):
            problems.add("$.payload.nodes", "duplicate", "a node of the map is named twice")
        for index, edge in enumerate(payload.get("edges") or []):
            for end in ("a", "b"):
                if isinstance(edge, dict) and edge.get(end) not in nodes:
                    problems.add(
                        f"$.payload.edges[{index}].{end}",
                        "map",
                        "the edge leads to a node that is not on the map",
                    )
    elif component_type == "I01":
        ungrounded(payload, "$.payload")
        claim = facts(payload, "claim_ref", "$.payload.claim_ref")
        shown, low, high = (
            payload.get(name) for name in ("numeric_value", "scale_min", "scale_max")
        )
        if claim is not None:
            if (shown is not None or low is not None or high is not None) and claim[
                "status"
            ] != STATED:
                problems.add(
                    "$.payload.numeric_value",
                    "evidence",
                    "a number on a rating scale is one the person gave; "
                    "this claim was not stated by the person",
                )
            if shown is not None:
                repeats(claim, shown, "$.payload.numeric_value", resolved, "numeric_value")
        if low is not None and high is not None and low >= high:
            problems.add(
                "$.payload.scale_max", "scale", "the top of the scale is not above its bottom"
            )
        if (low is not None and shown is not None and shown < low) or (
            high is not None and shown is not None and shown > high
        ):
            problems.add("$.payload.numeric_value", "scale", "the value is outside the scale")
    elif component_type == "I02":
        claim = facts(payload, "claim_ref", "$.payload.claim_ref")
        if claim is not None:
            certain(claim, "$.payload.claim_ref", "an attribute shown as a pictogram")
    elif component_type == "I03":
        # One rule in both places (the renderer demands the same): a favorite
        # is drawn for a request of L3 alone. The contract activates I03 for
        # L3 alone, and a request of L3 exists only after the person chose;
        # the claim's ``user_confirmed`` status is the proof of explicitness
        # this module can see, so both are demanded here.
        if request.producer != "L3":
            problems.add(
                "$.producer",
                "preference",
                "a favorite is drawn for a request of L3 alone: an explicit "
                "preference exists only after the person chose; this request "
                f"was made by {request.producer}",
            )
        claim = facts(payload, "claim_ref", "$.payload.claim_ref")
        if claim is not None and claim["status"] != STATED:
            problems.add(
                "$.payload.claim_ref",
                "evidence",
                "a favorite is an explicit preference of the person; "
                "this claim was not stated by the person",
            )
    elif component_type == "I04":
        ungrounded(payload, "$.payload")
        claim = facts(payload, "claim_ref", "$.payload.claim_ref")
        if claim is not None:
            repeats(claim, payload.get("value"), "$.payload.value", resolved, "value")
            certain(claim, "$.payload.claim_ref", "a number shown")
            grounded([claim], "$.payload")
    elif component_type == "I05":
        claim = facts(payload, "claim_ref", "$.payload.claim_ref")
        if claim is not None:
            if claim["subject_ref"] != _written(payload.get("subject_ref")):
                problems.add(
                    "$.payload.subject_ref",
                    "subject",
                    "the callout points at a subject its claim is not about",
                )
            certain(claim, "$.payload.claim_ref", "a callout shown")
    elif component_type in ("I07", "I09"):
        ungrounded(payload, "$.payload")
        read = []
        seen: dict[str, int] = {}
        for index, entry in enumerate(payload.get("items") or []):
            if not isinstance(entry, dict):
                continue
            at = f"$.payload.items[{index}]"
            if not once(entry.get("claim_ref"), seen, index, at, "item"):
                continue
            claim = facts(entry, "claim_ref", f"{at}.claim_ref")
            if claim is None:
                continue
            read.append(claim)
            repeats(claim, entry.get("value"), f"{at}.value", resolved["items"][index], "value")
            certain(claim, f"{at}.claim_ref", "a value shown")
        if component_type == "I09":
            grounded(read, "$.payload")
    elif component_type == "I08":
        seen: dict[str, int] = {}
        for index, step in enumerate(payload.get("steps") or []):
            if not isinstance(step, dict):
                continue
            at = f"$.payload.steps[{index}]"
            if not once(step.get("claim_ref"), seen, index, at, "step"):
                continue
            claim = facts(step, "claim_ref", f"{at}.claim_ref")
            if claim is not None:
                certain(claim, f"{at}.claim_ref", "a step of the process")
    return problems.items


def _dependency_components(
    trip_id, revision: int, request: ComponentRequest, records: dict
) -> dict:
    """What the components of a request's ready dependencies say. A
    dependency names its request, whose facts alone do not move when the
    component is switched off or refused by the review; the component's
    facts -- its content hash, whether it is active and what the review made
    of it -- are read beside, so that a changed component gives another key
    (ADR-0048)."""
    found: dict[str, dict] = {}
    for item in request.dependencies:
        if not isinstance(item, str):
            continue
        try:
            ref = Ref.parse(item)
        except ValueError:
            continue
        if ref.kind != "request":
            continue
        said = records.get(str(ref))
        if said is None or said.get("status") != lifecycle.READY:
            continue
        outcome = refs.resolve(trip_id, ref, revision=revision)
        component = lifecycle.component_of(outcome.record) if outcome.ok else None
        if component is None:
            continue
        said = evidence.facts(Ref("component", str(component.pk)), component)
        if said is not None:
            found[f"component:{component.pk}"] = said
    return found


def resolve(
    trip_id, revision: int, request: ComponentRequest, reported: set[str] | None = None
) -> Resolved:
    """The request read against its records, at one revision. ``reported``
    names the places where a reference was already found out of force."""
    records = evidence.read(trip_id, cited(request), revision)
    records.update(_dependency_components(trip_id, revision, request, records))
    resolved = _views(request.payload, records)
    found = _compare(
        request, request.payload, resolved, records, reported if reported is not None else set()
    )
    return Resolved(resolved, records, tuple(found))


def _canonical(value: Any) -> Any:
    """One writing for equal material, whatever the order of keys and whether
    a number was written ``4`` or ``4.0``."""
    if isinstance(value, dict):
        return {name: _canonical(item) for name, item in sorted(value.items())}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def input_key(request: ComponentRequest, records: dict) -> str:
    """The cache key of a request: SHA-256 over its resolved inputs -- what
    it asks, and what the records it cites said when it was resolved."""
    material = {
        "version": INPUTS_VERSION,
        "type": request.type,
        "role": request.role,
        "subject": request.subject_ref,
        "scope": request.scope_ref,
        "description": request.description,
        "constraints": request.visual_constraints,
        "payload": request.payload,
        "sources": request.source_refs,
        "records": records,
        "dependencies": request.dependencies,
    }
    text = json.dumps(
        _canonical(material),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


__all__ = [
    "INPUTS_VERSION",
    "NUMERIC_MEMBERS",
    "STATED",
    "UNCERTAIN",
    "Resolved",
    "cited",
    "input_key",
    "resolve",
]
