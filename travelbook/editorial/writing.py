"""The input of the writing: the prompt the model is given for one unit.

Two messages, as for the plan (``assembly``). The system message is trusted:
the common part of the runtime prompts, the part of the writing, and what the
contract asks to supply with them (spec/03) -- the output schema, the text
types with the roles each may take, and the version of the prompt. The prompt
files are read as they were copied and nothing is added to them. The user
message is data only.

The data is what the prompt of the writing names as its input: the plan in
force (its title, motif, voice and concept); one unit with the text specs
expected of it; the exact originals the unit may cite; the visual requests of
the unit with their descriptions; the intents of the two neighbouring units;
and what was written before, in the order of the plan. The exact allowed
identifiers and the word range of every text are in the data too. Nothing
else of the trip is sent: not the snapshot, not the other units.

One call writes one unit: the output schema names exactly one ``unit_ref``.
A book of one unit is one call; any other book is one call per unit, in the
order of the plan.

Nothing is cut. An input that does not fit the bound is refused before
anything is paid for (422 ``invalid_input``), and the refusal says how large
it is: a truncation is never silent (spec/01, spec/03).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from travelbook.catalog import registry
from travelbook.contracts.checks import EVIDENCE_KINDS
from travelbook.contracts.loader import digest, prompt, prompt_next, schema
from travelbook.contracts.problems import Problem
from travelbook.core.errors import unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial.snapshot import Snapshot, band_range, supplied_in
from travelbook.editorial.write_validation import QUOTE_TYPES, write_problems
from travelbook.gateway.interface import Prompt

OPERATION = "l5_write"
COMMON = "common"
SCHEMA = "l5_write"
# Characters of the user message a write is sent within, at most. The gateway
# holds the true bound in tokens once the context of the model is verified
# (PR-07); until then this one keeps a runaway input from being sent.
INPUT_CHAR_BUDGET = 300_000
MESSAGE = "The unit cannot be the input of a write."
# The neutral separator that sets the next version of a role's prompt apart
# from the copied prompt: no wording of the host inside the prompt, and the
# separator is part of the hashed text, so the identity of a prompt version
# covers every character of the message that depends on the version. The
# review composes its own next version with the same separator (PR-18); the
# private name is what this module and its tests read.
_NEXT_SEPARATOR = NEXT_SEPARATOR = "\n\n-----\n\n"

# The kinds a block may link its text to visually (the contract of the writing).
LINK_KINDS = ("request", "component", "asset")
# The protected kinds a unit carries by being cited (``validation``); a memory
# is carried by the scope of a unit as well.
CITED_KINDS = ("answer", "observation", "claim")
# Under which name the original of each citable kind is sent: ``EVIDENCE_NAMES``
# is the name the review reads it by (PR-18), ``_ORIGINALS`` the one the write
# input builds with (PR-17). One map, said once.
EVIDENCE_NAMES = _ORIGINALS = {
    "answer": "answers",
    "memory": "memories",
    "claim": "claims",
    "asset": "photos",
    "observation": "observations",
}


@cache
def prompt_version() -> str:
    """The version the writer's words are read under: the SHA-256 of
    ``common.md``, then the SHA-256 of the writing's role text -- the copied
    version of the handoff and, when one is written, its next version hashed
    together with the separator that sets it apart, so that the identity
    covers every character of the message that depends on the version, and a
    manuscript names exactly the text it was written under. The hash of the
    copied version itself never changes; the versions baseline
    (``loader.next_versions``) pins the next version's file."""
    copied = prompt(OPERATION)
    following = prompt_next(OPERATION)
    if following is None:
        role = copied[1]
    else:
        role = hashlib.sha256(
            (copied[0] + NEXT_SEPARATOR + following[0]).encode("utf-8")
        ).hexdigest()
    return f"{prompt(COMMON)[1]}+{role}"


@cache
def _supplied() -> str:
    """What the contract asks to supply with the prompt: the output schema,
    the text types with their roles, and the version of the prompt. The text
    types are those a plan may specify."""
    contract = schema(SCHEMA)
    output = json.dumps(contract, ensure_ascii=False, separators=(",", ":"), default=dict)
    types = schema("l5_plan")["properties"]["units"]["items"]["properties"]["texts"]["items"]
    roles_of = {
        entry.id: list(entry.slot_roles)
        for entry in registry.entries().values()
        if entry.id in types["properties"]["type"]["enum"]
    }
    return (
        f"Output schema ({contract['$id']}):\n{output}\n\n"
        "Text types and the roles each may take:\n"
        + json.dumps(roles_of, ensure_ascii=False, separators=(",", ":"))
        + f"\n\nPrompt version: {prompt_version()}"
    )


@cache
def system_text() -> str:
    """The trusted message: the common part, then the writing and its next
    version behind a neutral separator -- no wording of the host inside the
    prompt -- then what is supplied with them."""
    parts = [prompt(COMMON)[0], prompt(OPERATION)[0]]
    following = prompt_next(OPERATION)
    if following is not None:
        parts.append(NEXT_SEPARATOR + following[0])
    parts.append(_supplied())
    return "\n\n".join(parts)


@dataclass(frozen=True, slots=True)
class TextToWrite:
    """One text spec of the unit as the plan stored it: its references are
    canonical."""

    local_id: str
    type: str
    role: str
    subject: Ref
    scope: Ref
    sources: tuple[Ref, ...]
    word_band: str
    purpose: str


@dataclass(frozen=True, slots=True)
class Neighbour:
    """The unit before or after the one being written, as far as the writing
    needs to know it."""

    ref: Ref
    kind: str
    scope: Ref
    intent: str


@dataclass(frozen=True, slots=True)
class WrittenText:
    type: str
    role: str
    text: str


@dataclass(frozen=True, slots=True)
class WrittenUnit:
    """A unit written before, in this pass or an earlier one: what lets the
    model see which motifs and turns of phrase were already used."""

    ref: Ref
    kind: str
    texts: tuple[WrittenText, ...]


@dataclass(frozen=True, slots=True)
class Brief:
    """What the writing of one unit needs of its plan: plain data, no record.

    ``others_cite`` is what the other units of the plan cite, so that a
    protected source only this unit cites is known here. ``written_before`` is
    in the order of the plan.
    """

    title: str
    motif: str | None
    voice: str
    concept: str
    ref: Ref
    kind: str
    scope: Ref
    sources: tuple[Ref, ...]
    intent: str
    representation: str
    visuals: tuple[Ref, ...]
    texts: tuple[TextToWrite, ...]
    previous: Neighbour | None
    following: Neighbour | None
    others_cite: frozenset[Ref]
    written_before: tuple[WrittenUnit, ...]


@dataclass(frozen=True, slots=True)
class Expected:
    """What a block has to be to fill one text spec: the type (a quote and a
    speech are exact quotes) and the words the text may have."""

    local_id: str
    type: str
    role: str
    band: str
    words: tuple[int, int]


@dataclass(frozen=True, slots=True)
class WriteInput:
    """What one call of the writing is given, and what identifies it."""

    system: str
    user: str
    brief: Brief
    # What a block may cite and link, and what only this unit can carry.
    citable: frozenset[Ref]
    visuals: frozenset[Ref]
    sole: tuple[Ref, ...]
    # The original text of each citable answer that has one.
    originals: Mapping[Ref, str]
    expected: tuple[Expected, ...]
    view: Snapshot
    prompt_version: str
    schema_digest: str
    # SHA-256 of the user message: of what was sent as data.
    input_hash: str
    # What a repair was told to observe (PR-18): the issues of the review it
    # answers, as plain data. Empty for a first write.
    issues: tuple[Mapping[str, Any], ...] = ()

    @property
    def ref(self) -> Ref:
        return self.brief.ref

    def prompt(self) -> Prompt:
        return Prompt(
            operation=OPERATION,
            prompt_version=self.prompt_version,
            system=self.system,
            user=self.user,
            selector=str(self.brief.ref),
        )

    def problems(self, response: Mapping) -> list[Problem]:
        """The validator the gateway calls: the writing against this input."""
        return write_problems(response, self)


def _dumps(value: Any) -> str:
    """One JSON object, as compact as it goes, with its keys in order: the
    same input is always the same text, and so the same hash."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- What the unit may cite ------------------------------------------------------


def observation_record(view: Snapshot, ref: Ref) -> dict | None:
    """The record of an observation: it is supplied inside a photo."""
    for photo in view.collections["photo_descriptions"]:
        for value in photo.values() if isinstance(photo, dict) else ():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict) and ref in supplied_in(item):
                        return item
    return None


# The read is the writer's (PR-17); the review imports it by its public name.
_observation_record = observation_record


def _trip_context_record(view: Snapshot, ref: Ref) -> dict | None:
    """The record the context of the trip holds: the answers the trip itself
    was given live there, the way an observation lives inside its photo."""
    for item in view.data.get("trip_context") or []:
        if isinstance(item, dict) and ref in supplied_in(item):
            return item
    return None


def _record_of(view: Snapshot, ref: Ref) -> dict | None:
    """The record a citable reference stands for: the collections of the
    snapshot first, then the context of the trip. Nothing else: a reference
    whose record cannot be found is refused before the unit is written."""
    if ref.kind == "observation":
        return _observation_record(view, ref)
    record = view.records.get(ref)
    if isinstance(record, dict):
        return record
    return _trip_context_record(view, ref)


def _refused(details: dict) -> Exception:
    return unprocessable("invalid_input", MESSAGE, details)


def citable_of(brief: Brief) -> frozenset[Ref]:
    """The evidence a unit may cite: the sources of the unit and of each of
    its text specs, and what the unit or a text of it is about."""
    return frozenset(
        ref
        for ref in (
            *brief.sources,
            *(ref for text in brief.texts for ref in text.sources),
            brief.scope,
            *(text.subject for text in brief.texts),
        )
        if ref.kind in EVIDENCE_KINDS
    )


# The fields of an issue of a review that a repair is told, as they were stored.
ISSUE_FIELDS = (
    "code",
    "severity",
    "text_spec_local_id",
    "source_refs",
    "explanation",
    "suggestion",
)


def build_write_input(
    brief: Brief,
    snapshot: Snapshot | Mapping,
    *,
    budget: int = INPUT_CHAR_BUDGET,
    issues: Iterable[Mapping[str, Any]] = (),
    must_cite: Iterable[Ref] = (),
) -> WriteInput:
    """The input of the writing for one unit of a plan.

    ``issues`` and ``must_cite`` are what makes the input that of a repair
    (PR-18): the issues of the review the write answers, given to the model as
    facts to observe under ``review_issues`` -- never as text to repeat, which
    ``write_validation`` refuses -- and the protected sources this write has
    to cite, which a block then has to cite as it must a ``sole`` source. A
    first write names neither, and its input is what it was.

    Raises 422 ``invalid_input`` for a unit no write can be made for, before
    anything is paid for: the plan cites a source or a visual request the
    snapshot does not supply, a citable source has no record the input could
    carry, a quote or a speech can cite no answer with an original text, a
    capacity band names no word range, or the input does not fit ``budget``
    characters. A reference that is named in ``may_cite`` is always sent with
    its record: evidence is never dropped silently.
    """
    if not isinstance(budget, int) or budget <= 0:
        raise ValueError("the input bound is a positive number of characters")
    if not brief.texts:
        raise ValueError("the unit has no text spec to write")
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    told = tuple({field: issue[field] for field in ISSUE_FIELDS} for issue in issues)

    citable = citable_of(brief)
    gone = sorted(str(ref) for ref in citable if ref not in view.usable)
    if gone:
        raise _refused({"unit_ref": str(brief.ref), "not_supplied": gone})
    required = tuple(dict.fromkeys(Ref(ref.kind, ref.id) for ref in must_cite))
    if any(ref not in citable or ref not in view.usable for ref in required):
        raise ValueError("a source a write must cite is evidence the unit may cite")

    links: set[Ref] = set()
    for ref in brief.visuals:
        if ref not in view.requests:
            raise _refused({"unit_ref": str(brief.ref), "not_available": [str(ref)]})
        links |= {ref} | {shown for shown in view.shows[ref] if shown.kind in LINK_KINDS}
    links &= view.usable

    originals: dict[Ref, str] = {}
    evidence: dict[str, list] = {name: [] for name in _ORIGINALS.values()}
    for ref in sorted(citable, key=str):
        record = _record_of(view, ref)
        if not isinstance(record, dict):
            raise _refused({"unit_ref": str(brief.ref), "no_record": [str(ref)]})
        evidence[_ORIGINALS[ref.kind]].append(record)
        if ref.kind == "answer" and isinstance(record.get("text"), str) and record["text"]:
            originals[ref] = record["text"]

    expected = []
    for text in brief.texts:
        words = band_range(view, text.type, text.role, text.word_band)
        if words is None:
            raise _refused(
                {
                    "unit_ref": str(brief.ref),
                    "text_spec": text.local_id,
                    "word_band": text.word_band,
                    "type": text.type,
                    "role": text.role,
                }
            )
        # A quote and a speech are exact quotes: without an answer whose
        # original text was sent, no attempt could say so. Refused here, so
        # that the unit is never paid for and failed.
        if text.type in QUOTE_TYPES and not any(
            ref.kind == "answer" and ref in originals for ref in citable
        ):
            raise _refused(
                {
                    "unit_ref": str(brief.ref),
                    "text_spec": text.local_id,
                    "type": text.type,
                    "role": text.role,
                }
            )
        expected.append(Expected(text.local_id, text.type, text.role, text.word_band, words))

    sole = tuple(
        ref
        for ref in view.protected
        if ref.kind in CITED_KINDS and ref in citable and ref not in brief.others_cite
    )
    # A protected source a repair has to cite is one the write has to cite,
    # as a source only this unit carries is.
    sole = (*sole, *(ref for ref in required if ref not in sole))

    def neighbour(unit: Neighbour | None) -> dict | None:
        if unit is None:
            return None
        return {
            "unit_ref": str(unit.ref),
            "kind": unit.kind,
            "scope_ref": str(unit.scope),
            "intent": unit.intent,
        }

    data = {
        "language": view.language,
        "plan": {
            "title": brief.title,
            "motif": brief.motif,
            "voice": brief.voice,
            "concept": brief.concept,
        },
        "unit": {
            "unit_ref": str(brief.ref),
            "kind": brief.kind,
            "scope_ref": str(brief.scope),
            "source_refs": [str(ref) for ref in brief.sources],
            "intent": brief.intent,
            "representation_preference": brief.representation,
            "text_specs": [
                {
                    "spec_local_id": text.local_id,
                    "type": text.type,
                    "role": text.role,
                    "subject_ref": str(text.subject),
                    "scope_ref": str(text.scope),
                    "source_refs": [str(ref) for ref in text.sources],
                    "word_band": text.word_band,
                    "words": list(asked.words),
                    "purpose": text.purpose,
                }
                for text, asked in zip(brief.texts, expected, strict=True)
            ],
            "visual_requests": [view.records[ref] for ref in brief.visuals],
            "may_cite": [str(ref) for ref in sorted(citable, key=str)],
            "may_link": [str(ref) for ref in sorted(links, key=str)],
        },
        "neighbours": {
            "previous": neighbour(brief.previous),
            "next": neighbour(brief.following),
        },
        "evidence": evidence,
        "must_cite": [str(ref) for ref in sole],
        "written_before": [
            {
                "unit_ref": str(unit.ref),
                "kind": unit.kind,
                "texts": [
                    {"type": text.type, "role": text.role, "text": text.text} for text in unit.texts
                ],
            }
            for unit in brief.written_before
        ],
    }
    if told:
        data["review_issues"] = list(told)
    user = _dumps(data)
    if len(user) > budget:
        raise _refused({"unit_ref": str(brief.ref), "characters": len(user), "bound": budget})
    return WriteInput(
        system=system_text(),
        user=user,
        brief=brief,
        citable=frozenset(citable),
        visuals=frozenset(links),
        sole=sole,
        originals=originals,
        expected=tuple(expected),
        view=view,
        prompt_version=prompt_version(),
        schema_digest=digest(SCHEMA),
        input_hash=_sha256(user),
        issues=told,
    )


__all__ = [
    "CITED_KINDS",
    "INPUT_CHAR_BUDGET",
    "ISSUE_FIELDS",
    "LINK_KINDS",
    "MESSAGE",
    "OPERATION",
    "SCHEMA",
    "Brief",
    "Expected",
    "Neighbour",
    "TextToWrite",
    "WriteInput",
    "WrittenText",
    "WrittenUnit",
    "build_write_input",
    "citable_of",
    "prompt_version",
    "system_text",
]
