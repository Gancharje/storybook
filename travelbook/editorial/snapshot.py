"""The complete snapshot of a trip that L5 plans and writes from (PR-15;
spec/03, the input of the literary editor).

The builder reads the corpus of one trip -- every active photo with what its
accepted analysis saw, the topics in force, every answer with its original
exactly as stored, the claims and the memories in force, the requests that can
still be chosen, and what the person's commands (``knowledge.corrections``)
say about all of it -- and hands it over as one JSON-shaped document, stamped
with the trip and the revision it was built for and with the hash of its own
content. It calls no model and writes nothing: the caller holds the trip's row
(a plan built on the document commits only for the revision the document
names), and the document is the same bytes for the same corpus -- every list
is ordered by the store, and nothing in it carries a moment of the day.

Who holds a record is resolved per kind, one query for the kind and not one
for the record: the photos of the trip, their accepted analyses, the topics
with their members, the answers of the interview, the claims, the memories,
the requests, the commands -- each kind read once, so that a trip of two
hundred photos costs the corpus a bounded number of queries, not one per
photo. What is in force follows the rules the owning modules keep
(``analysis.accepted_in_force``, ``grouping.topics_in_force``, the active
memories, the claims that are not retracted, a request that can still be
chosen); a record out of force is not sent, and, where the person's own
commands or a missing analysis are the reason, named among the diagnostics.

Nothing shaped like a key of the private storage (``core.storage``), and
nothing shaped like an address, is put in front of a model -- in a bare string,
in an item of a list, or as the key of an object, whichever place it rode in
on. The words of the person
are exempt: an answer that carries an address is the person's own words, kept
as they were typed and quoted as they were given (``text`` of an answer row,
``text`` of a correction). Every other text the corpus holds -- a description
L1 wrote, a title L2 chose, a summary L4 extracted -- is scanned as it is
placed; a text that carries such a shape is emptied in the document and named
among the diagnostics with the reference of its record, so that every id of the
corpus is either in the snapshot or named by one (nothing protected or asked
for is silently dropped).

The reader of the document (``Snapshot``, PR-16) is the input of a plan, read
as the builder above handed it over: a mapping of twelve keys, and nothing
here reads the database. It is read twice: before the call, to refuse a
snapshot a plan cannot be made from (nothing protected is missing, everything
protected can be carried, the bands can be read); and after it, to check the
plan against what the model was given.

Two things are needed for that check, and both come from the snapshot alone:

* what it supplies. Every value written ``kind:id`` under a key that names a
  reference (``asset_ref``, ``source_refs``, ``asset_ids``, ``id``) is a
  record the plan may name. A bare id takes the kind of its key (``asset_id``)
  or of the list it is in. A plan names nothing else: a reference that is
  neither supplied nor declared by the plan is a new fact or a new request.
* what is protected, and what the user excluded. Both lists are read as they
  stand; a protected reference the user also excluded is no longer required.

The reader asks for no field by name: it follows the references wherever they
are, so that a record is known by the typed reference of its own kind that it
carries.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from django.db import connection, transaction

from travelbook.catalog import services as catalog
from travelbook.contracts import loader
from travelbook.contracts.checks import REF_KEYS, members
from travelbook.contracts.loader import component_types, roles
from travelbook.contracts.problems import Problem, Problems
from travelbook.core import refs, storage
from travelbook.core.errors import conflict, unprocessable
from travelbook.core.refs import KINDS, Ref, TRIP_CONTEXT, valid_id
from travelbook.core.storage import shaped_like_key
from travelbook.interview import reading as interview_reading
from travelbook.interview import refs as interview_refs
from travelbook.knowledge import analysis, corrections, grouping, reading
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge_services
from travelbook.trips import services as trips

# The document this builder writes; a change of the shape is another version.
# 2: `text_capacity_bands` moved to the top level, where spec/03 names it.
DOCUMENT_VERSION = 2
SCHEMA = "l5_plan"

# The shape of a key of the private storage, anywhere in a text: the one
# grammar of ``core.storage``, read loose enough for any category and any form
# the storage may come to hold. A test compares it with the keys the storage
# itself makes (SN11, SN15).
_KEY_SHAPE = storage.KEY_SHAPE

# The three shapes nothing that leaves for a model may carry (Q10): a KEY by
# the grammar above; an ADDRESS; a BARE DOTTED NAME that a host could be. The
# words of the person are exempt from all three (``_answer_row``).
#
# A label of a host: letters and digits of any alphabet, hyphens between them.
_LABEL = r"[^\W_-]+(?:-[^\W_-]+)*"
# An address: a scheme with its target -- glued to a word of any language too
# --, a host the web names itself, a mailbox, and a port, a path or a query
# after a dotted name (SN11, Q10).
_ADDRESS = re.compile(
    rf"(?i)(?:https?|ftp)://\S+"  # a scheme, wherever it stands
    rf"|www\.{_LABEL}(?:\.{_LABEL})+"  # a host the web names itself
    rf"|[\w.+-]+@{_LABEL}(?:\.{_LABEL})+"  # a mailbox
    rf"|\b{_LABEL}(?:\.{_LABEL})+(?=:\d|[/?])"  # a port, a path, a query after a dotted name
)
# A bare dotted name, matched whole; whether the match is emptied is decided
# on its labels (``_bare_host``).
_DOTTED_NAME = re.compile(rf"(?<![\w-]){_LABEL}(?:\.{_LABEL})+(?![\w-])")
# The last label of a file the trip itself may hold: a name that ends in one
# is a file, not a host.
_FILE_FORMS = frozenset(
    (
        "js",
        "py",
        "json",
        "md",
        "txt",
        "jpg",
        "jpeg",
        "png",
        "gif",
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "csv",
        "html",
        "css",
        "zip",
        "mp3",
        "mp4",
    )
)
# What a person is called before the dot: Mr.Smith is a name, not a host.
_TITLES = frozenset(("mr", "mrs", "ms", "dr", "prof", "st"))


def _bare_host(text: str) -> bool:
    """Whether the text carries a bare dotted name that a host could be: every
    label letters, digits or a hyphen (the letters of any alphabet included),
    the last label two letters or more, and none of what a host is not -- a
    file name (``config.py``), a name with a title (``Mr.Smith``), a number
    (``1.2.3``), a name whose last label begins with the capital."""
    for found in _DOTTED_NAME.finditer(text):
        labels = found.group(0).split(".")
        last = labels[-1]
        if len(last) < 2 or not last.isalpha():
            continue  # the last label is not two letters or more
        if last.lower() in _FILE_FORMS:
            continue  # a file name
        if any(label.lower() in _TITLES for label in labels[:-1]):
            continue  # a name with a title before the dot
        if all(label.isdigit() for label in labels):
            continue  # a number
        if last[0].isupper():
            continue  # a name that begins with the capital
        return True
    return False


def _private(text: str) -> str | None:
    """``storage_key`` or ``address`` when the text carries a shape nothing
    that leaves for a model may carry; None when it carries neither."""
    if _KEY_SHAPE.search(text) is not None:
        return "storage_key"
    if _ADDRESS.search(text) is not None or _bare_host(text):
        return "address"
    return None


@dataclass
class _Placed:
    """The diagnostics of one build, in the order the sections placed them;
    sorted before the document is handed over, so that the order never depends
    on where in the corpus a text was found."""

    items: list[dict[str, Any]]

    def scan(self, value: object, ref: str, field: str) -> Any:
        """The value as the document carries it: a text that carries a private
        shape is emptied and named. Lists and objects keep their shape, item by
        item; numbers and booleans are not texts (SN11: an object is walked,
        never passed as it is). The KEYS of an object are scanned like values
        are (Q10): a key that carries a shape is emptied and named by the place
        it rode in on, never by itself -- the key must not reach the model
        through the diagnostic (W4) --, and what stood under it keeps its
        place, named the same way."""
        if isinstance(value, str):
            code = _private(value)
            if code is not None:
                self.items.append({"code": code, "ref": ref, "detail": field})
                return ""
            return value
        if isinstance(value, list):
            return [self.scan(item, ref, f"{field}[{index}]") for index, item in enumerate(value)]
        if isinstance(value, dict):
            carried = {}
            for index, (name, item) in enumerate(value.items()):
                if not isinstance(name, str):
                    carried[name] = item
                    continue
                code = _private(name)
                if code is None:
                    carried[name] = self.scan(item, ref, f"{field}.{name}")
                    continue
                place = f"{field}[key {index}]"
                self.items.append({"code": code, "ref": ref, "detail": place})
                carried[""] = self.scan(item, ref, place)
            return carried
        return value


@dataclass(frozen=True, slots=True)
class Built:
    """What one build made: the document, and the hash that stamps it -- the
    SHA-256 of the document without the hash itself, so that a plan made on it
    is known by the exact corpus it was made for."""

    document: dict[str, Any]
    hash: str


@lru_cache(maxsize=1)
def capacity_bands() -> tuple[str, ...]:
    """The bands of text capacity, as the contract of the plan names them --
    the sizes a unit's text may take (role capacity, not template ids)."""
    return tuple(_texts_of_plan()["word_band"]["enum"])


@lru_cache(maxsize=1)
def capabilities() -> dict[str, tuple[str, ...]]:
    """What L5 may ask for when it plans: the kinds of its units, the text
    types and the roles a text may take -- each as the contract of the plan
    names it, in the order it names it. The bands of capacity stand at the top
    level of the document (SN5), and are not repeated here (Q13)."""
    units = loader.schema(SCHEMA)["properties"]["units"]["items"]["properties"]
    texts = _texts_of_plan()
    return {
        "unit_kinds": tuple(units["kind"]["enum"]),
        "text_types": tuple(texts["type"]["enum"]),
        "text_roles": tuple(texts["role"]["enum"]),
    }


def _texts_of_plan() -> dict[str, Any]:
    """The contract of a text of a unit: what it must name, as the schema of
    the plan carries it."""
    units = loader.schema(SCHEMA)["properties"]["units"]["items"]["properties"]
    texts = units["texts"]["items"]["properties"]
    for name in ("type", "role", "word_band"):
        if not isinstance(texts.get(name, {}).get("enum"), (list, tuple)):
            raise ValueError(f"the contract of the plan names no enum for {name}")
    return texts


def build(trip, *, revision: int | None = None) -> Built:
    """The snapshot of the trip, for the revision it stands in now. The whole
    read is one transaction (Q7): the row of the trip is read again through the
    trips service and locked for the build -- a write that takes the row waits
    until the build is done, and what the sections read is one corpus. When the
    caller opened no transaction, the build opens one; inside a transaction of
    the caller's (PR-16 builds in one), the caller's lock -- taken here with
    the row -- covers the whole read, and no savepoint of its own is opened.
    The builder trusts no instance it is given: a trip that moved on, or that
    is gone, is 409 (SN7). The builder reads only, and the document it hands
    over carries the revision and the hash it was made for."""
    if connection.in_atomic_block:
        return _build(trip, revision=revision)
    with transaction.atomic():
        return _build(trip, revision=revision)


def _build(trip, *, revision: int | None) -> Built:
    held = trips.row_in_force(trip)
    if revision is None:
        revision = held.current_revision
    if revision != held.current_revision:
        raise conflict(
            "The snapshot is built for the revision the trip stands in now.",
            {"revision": held.current_revision, "expected_revision": revision},
        )
    placed = _Placed([])

    assets = list(trips.assets_ready(trip))
    asset_refs = [analysis.asset_ref_of(asset) for asset in assets]
    # The photos are read once for the kind: the analyses of the same rows,
    # handed the rows that were read (SN13).
    held = analysis.accepted_in_force(trip, analysis.versions_in_force(), assets=assets)
    observations = reading.observations_of(trip, held.values())
    objects = reading.objects_of(trip, held.values())

    photos = [
        _photo_row(ref, held.get(ref), observations.get(ref, ()), objects.get(ref, ()), placed)
        for ref in asset_refs
    ]
    topics = [_topic_row(topic, placed) for topic in grouping.topics_in_force(trip)]

    answers = list(interview_reading.answers_of(trip))
    state = corrections.state(trip)
    context: list[dict[str, Any]] = []
    raw: list[dict[str, Any]] = []
    heroes: list[tuple[str, int]] = []
    answer_refs: list[str] = []
    for record in answers:
        ref = str(interview_refs.answer_ref(record))
        answer_refs.append(ref)
        row = _answer_row(record, ref, state, placed)
        scope = record.interaction.funnel.scope_ref if record.interaction_id else None
        (context if scope == str(TRIP_CONTEXT) else raw).append(row)
        if record.hero_ref:
            # The choosing, with the revision it was made in: the person's
            # later word wins over a withdrawal before it (SN12, SN13).
            heroes.append((record.hero_ref, record.revision.number))

    claims: list[dict[str, Any]] = []
    claim_refs: list[str] = []
    for claim in reading.claims_in_force(trip):
        ref = str(knowledge_refs.claim_ref(claim))
        claim_refs.append(ref)
        claims.append(_claim_row(claim, ref, state, placed))

    memory_rows = reading.memories_of(trip)
    memories = [_memory_row(memory, state, placed) for memory in memory_rows if memory.active]

    requests: list[dict[str, Any]] = []
    for asked in catalog.requests_of(trip):
        if asked.status in catalog.SELECTABLE:
            requests.append(_request_row(asked, placed))
        else:
            placed.items.append(
                {
                    "code": "not_selectable",
                    "ref": str(knowledge_services.ref_of(asked)),
                    "detail": asked.status,
                }
            )

    held_memories = frozenset(
        str(knowledge_refs.memory_ref(memory)) for memory in memory_rows if memory.active
    )
    # The claims in force count as records of the corpus, as the photos, the
    # answers and the memories do (SN1): an excluded claim stands in the
    # corpus and stands out of the book, so it is named among the excluded
    # references, and no diagnostic says of it what is not true.
    in_force = (
        frozenset(asset_refs) | frozenset(answer_refs) | frozenset(claim_refs) | held_memories
    )
    # A record the person corrected that no longer stands is named: a claim
    # retracted after its correction stands in no section, and every id of the
    # corpus is in the document or named by one (SN13).
    for ref in sorted({ref for ref in state.corrected if ref.startswith("claim:")} - in_force):
        placed.items.append({"code": "not_active", "ref": ref, "detail": "corrected"})
    protected, excluded = _person_refs(state, heroes, in_force, placed)

    document: dict[str, Any] = {
        "document_version": DOCUMENT_VERSION,
        "trip_id": str(trip.id),
        "revision": revision,
        "language": trip.language,
        "trip_context": context,
        "raw_answers": raw,
        "photo_descriptions": photos,
        "topics": topics,
        "claims": claims,
        "memories": memories,
        "available_component_requests": requests,
        "component_capabilities": {name: list(roles) for name, roles in capabilities().items()},
        "text_capacity_bands": list(capacity_bands()),
        "protected_refs": protected,
        "excluded_refs": excluded,
        "editorial_preferences": {},
        "coverage": {
            "counts": {
                "assets": len(photos),
                "observations": sum(len(rows) for rows in observations.values()),
                "objects": sum(len(rows) for rows in objects.values()),
                "topics": len(topics),
                "answers": len(answers),
                "claims": len(claims),
                "memories": len(memories),
                "requests": len(requests),
            },
            "diagnostics": _diagnostics(placed, memory_rows),
        },
    }
    digest = hashlib.sha256(
        json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    document["input_hash"] = digest
    return Built(document=document, hash=digest)


def _photo_row(ref, held, observations, objects, placed: _Placed) -> dict[str, Any]:
    """One photo of the corpus: what its accepted analysis said, and what it
    located. A photo no accepted analysis covers under the versions in force
    stands with an empty description and is named among the diagnostics."""
    if held is None:
        placed.items.append({"code": "unanalyzed", "ref": ref, "detail": None})
        description = ""
    else:
        description = placed.scan(held.description, ref, "description")
    return {
        "asset_id": ref,
        "description": description,
        "observations": [
            {
                "id": str(knowledge_refs.observation_ref(row)),
                "text": placed.scan(row.text, str(knowledge_refs.observation_ref(row)), "text"),
                "certainty": row.certainty,
            }
            for row in observations
        ],
        "objects": [
            {
                "id": str(knowledge_refs.object_ref(row)),
                "label": placed.scan(row.label, str(knowledge_refs.object_ref(row)), "label"),
            }
            for row in objects
        ],
    }


def _topic_row(topic, placed: _Placed) -> dict[str, Any]:
    ref = str(knowledge_refs.topic_ref(topic))
    return {
        "id": ref,
        "title": placed.scan(topic.title, ref, "title"),
        "summary": placed.scan(topic.summary, ref, "summary"),
        "photos": [member.asset_ref for member in topic.members if not member.object_ref],
    }


def _claim_row(claim, ref: str, state: corrections.State, placed: _Placed) -> dict[str, Any]:
    return {
        "id": ref,
        "subject_ref": claim.subject_ref,
        "scope_ref": claim.scope_ref,
        "predicate": placed.scan(claim.predicate, ref, "predicate"),
        "value": placed.scan(claim.value, ref, "value"),
        "status": claim.status,
        "source_refs": list(claim.source_refs),
        "correction": _correction_of(state, ref),
    }


def _memory_row(memory, state: corrections.State, placed: _Placed) -> dict[str, Any]:
    ref = str(knowledge_refs.memory_ref(memory))
    return {
        "id": ref,
        "summary": placed.scan(memory.summary, ref, "summary"),
        "priority": memory.priority,
        "original_answer_refs": list(memory.original_answer_refs),
        "claim_refs": sorted(str(knowledge_refs.claim_ref(claim)) for claim in memory.claims.all()),
        "topic_refs": placed.scan(list(memory.topic_refs), ref, "topic_refs"),
        "event_asset_refs": placed.scan(list(memory.event_asset_ids), ref, "event_asset_refs"),
        "context_asset_refs": placed.scan(
            list(memory.context_asset_ids), ref, "context_asset_refs"
        ),
        "visual_constraints": placed.scan(
            list(memory.visual_constraints), ref, "visual_constraints"
        ),
        "correction": _correction_of(state, ref),
    }


def _answer_row(record, ref: str, state: corrections.State, placed: _Placed) -> dict[str, Any]:
    """One answer as the snapshot carries it: the original exactly as stored
    (``Answer.original()`` -- the words typed, or the labels of the options as
    they were shown), and the correction of the person beside it when one is in
    force. The person's own words are never scanned, whatever they carry; a
    choice without typed words carries the labels the plan showed, and those
    are the plan's texts -- scanned like every other text (SN4)."""
    asked = record.interaction if record.interaction_id else None
    original = record.original()
    text = original if record.text else placed.scan(original, ref, "text")
    return {
        "id": ref,
        "kind": record.kind,
        "status": record.status,
        "text": text,
        "funnel": asked.funnel.local_id if asked is not None else None,
        "stage": asked.stage.stage if asked is not None else None,
        "topic_ref": record.topic_ref or None,
        "memory_ref": record.memory_ref or None,
        "hero_ref": record.hero_ref or None,
        "correction": _correction_of(state, ref),
    }


def _request_row(asked, placed: _Placed) -> dict[str, Any]:
    ref = str(knowledge_services.ref_of(asked))
    return {
        "id": ref,
        "type": asked.type,
        "role": asked.role,
        "subject_ref": asked.subject_ref,
        "scope_ref": asked.scope_ref,
        "source_refs": list(asked.source_refs),
        "description": placed.scan(asked.description, ref, "description"),
        "priority": asked.priority,
    }


def _correction_of(state: corrections.State, ref: str) -> dict[str, str] | None:
    """The correction of the person in force for ``ref``, as the row carries
    it; None when none is. The words are the person's: no scan touches them."""
    row = state.corrected.get(ref)
    if row is None:
        return None
    attached: dict[str, str] = {"id": str(row.id), "action": row.action}
    if row.action == corrections.CORRECT:
        attached["text"] = row.text
    return attached


def _person_refs(
    state: corrections.State,
    heroes: list[tuple[str, int]],
    in_force: frozenset[str],
    placed: _Placed,
) -> tuple[list[str], list[str]]:
    """What the person protects and what the person excluded, in force only:
    a protection of a record a later change took out of force names nothing
    here, and is named among the diagnostics instead. A hero the person chose
    is protected unless the person withdrew it after the choosing (AC13) -- a
    hero chosen after a withdrawal stands protected, for the later word wins
    (SN12, SN13); an exclusion stands over both."""
    chosen_at: dict[str, int] = {}
    for ref, at in heroes:
        chosen_at[ref] = max(chosen_at.get(ref, 0), at)
    protected = set(state.protected)
    for ref, at in chosen_at.items():
        left = state.withdrawn_at.get(ref)
        if left is None or left <= at:
            protected.add(ref)
    wanted = protected - state.excluded
    known = {ref for ref in wanted if ref in in_force}
    for ref in sorted(wanted - known):
        placed.items.append({"code": "not_active", "ref": ref, "detail": "protected"})
    for ref in sorted(state.excluded - in_force):
        placed.items.append({"code": "not_active", "ref": ref, "detail": "excluded"})
    return sorted(known), sorted(state.excluded & in_force)


def _diagnostics(placed: _Placed, memory_rows) -> list[dict[str, Any]]:
    """Everything named besides the sections themselves, each with its stable
    code: the texts a private shape was found in, a photo no accepted analysis
    covers, a request that can no longer be chosen, the memories a command of
    the person took out of force, and what the person protects or excludes
    where the record no longer stands. Deterministic: sorted by code, then
    reference, then detail."""
    items = list(placed.items) + [
        {
            "code": "out_of_force",
            "ref": str(knowledge_refs.memory_ref(memory)),
            "detail": memory.inactive_reason or None,
        }
        for memory in memory_rows
        if not memory.active
    ]
    return sorted(items, key=lambda item: (item["code"], str(item["ref"]), str(item["detail"])))


# The collections of the snapshot and the kind each holds.
COLLECTIONS: dict[str, str] = {
    "photo_descriptions": "asset",
    "topics": "topic",
    "raw_answers": "answer",
    "memories": "memory",
    "claims": "claim",
    "available_component_requests": "request",
}
PROTECTED, EXCLUDED = "protected_refs", "excluded_refs"
# The twelve keys of the input of the plan, in the order of spec/03.
KEYS = (
    "language",
    "trip_context",
    *COLLECTIONS,
    PROTECTED,
    EXCLUDED,
    "text_capacity_bands",
    "editorial_preferences",
)
BANDS = ("micro", "short", "medium", "long")
MESSAGE = "The snapshot of the trip cannot be the input of a plan."

# The kind of a record in a list, for a bare ``id``.
_KIND_OF_LIST = {
    **COLLECTIONS,
    "assets": "asset",
    "observations": "observation",
    "objects": "object",
    "funnels": "funnel",
    "requests": "request",
    "components": "component",
    "units": "unit",
    "trip_context": "answer",
}
_SUFFIXES = ("_refs", "_ref", "_ids", "_id")
# The temporary IDs of a response are never a reference.
_NOT_A_REFERENCE = ("local_id", "spec_local_id", "text_spec_local_id")
_TYPES_AND_ROLES = frozenset((*component_types(), *roles()))


def thaw(value: Any) -> Any:
    """A plain copy of a read-only structure: mappings become dictionaries and
    tuples lists. The readers of the contracts know ``dict`` and ``list``."""
    if isinstance(value, Mapping):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [thaw(item) for item in value]
    return value


def reference_key(key: object) -> bool:
    """Whether ``key`` names a reference, or a list of them: a name the
    contracts read as one, ``id`` or ``ref``, or one that ends in ``_ref``,
    ``_refs``, ``_id`` or ``_ids`` after a kind of the convention
    (``asset_id``, ``memory_refs``)."""
    if not isinstance(key, str) or key in _NOT_A_REFERENCE:
        return False
    if key in REF_KEYS or key in ("id", "ref"):
        return True
    return any(key.endswith(suffix) and key[: -len(suffix)] in KINDS for suffix in _SUFFIXES)


def ref_of(value: object, key: str, list_key: str = "") -> Ref | None:
    """The typed reference ``value`` stands for under ``key``, or None for
    anything else. A value written ``kind:id`` is taken as it is. A bare id
    takes the kind its key names or, for a plain ``id``, the kind of the list
    the record is in."""
    if not isinstance(value, str):
        return None
    try:
        return Ref.parse(value)
    except ValueError:
        pass
    if not valid_id(value):
        return None
    kind = _kind_of_key(key, list_key)
    return Ref(kind, value) if kind is not None else None


def _kind_of_key(key: str, list_key: str) -> str | None:
    for suffix in _SUFFIXES:
        if key.endswith(suffix) and key[: -len(suffix)] in KINDS:
            return key[: -len(suffix)]
    return _KIND_OF_LIST.get(list_key) if key in ("id", "ref") else None


def _reference_values(node: object, skip: tuple[str, ...] = ()) -> Iterator[Ref]:
    """Every typed reference that a value under a key naming one stands for,
    at any depth."""
    for key, value, _where, container, _draft in members(node):
        if key in skip or not reference_key(key):
            continue
        for item in value if isinstance(value, list) else [value]:
            found = ref_of(item, key, container)
            if found is not None:
                yield found


def supplied_in(node: object, skip: tuple[str, ...] = ()) -> frozenset[Ref]:
    """Every reference a structure supplies."""
    return frozenset(_reference_values(node, skip))


def identity_of(item: object, collection: str) -> Ref | None:
    """The reference a record of a collection is known by: the first typed
    reference of the collection's kind that it carries, or None. The trip
    context is no collection of its own; its rows are answers."""
    if not isinstance(item, dict):
        return None
    wanted = COLLECTIONS.get(collection) or _KIND_OF_LIST.get(collection)
    if wanted is None:
        return None
    for key, value in item.items():
        if reference_key(key):
            for member in value if isinstance(value, list) else [value]:
                found = ref_of(member, key, collection)
                if found is not None and found.kind == wanted:
                    return found
    return None


# The fields of a row that say which text the row is about.
_TYPE_AND_ROLE = ("type", "role")


def _selectors(key: str) -> frozenset[str]:
    """The type or role a key names (``T05``, ``impression``); nothing for any
    other key."""
    return frozenset({key}) if key in _TYPES_AND_ROLES else frozenset()


def _offers(
    node: object, labels: frozenset[str] = frozenset()
) -> Iterator[tuple[frozenset[str], str]]:
    """``(what a band is filed under, the band)`` for every capacity band
    named anywhere in ``text_capacity_bands``, whatever its shape.

    A band is filed under the types and roles on its way: those of the keys it
    is nested in (``{"title": {"micro": …}}``, ``{"T07": {"story": …}}``) and
    those of the ``type`` and ``role`` fields of the row it is written in.
    """
    if isinstance(node, dict):
        row = frozenset(
            value
            for key, value in node.items()
            if key in _TYPE_AND_ROLE and isinstance(value, str) and value in _TYPES_AND_ROLES
        )
        for key, value in node.items():
            if key in BANDS:
                yield labels | row, key
            else:
                yield from _offers(value, labels | row | _selectors(key))
    elif isinstance(node, list):
        for item in node:
            yield from _offers(item, labels)
    elif isinstance(node, str) and node in BANDS:
        yield labels, node


def _listed(data: Mapping, key: str, problems: Problems, name: str) -> list[Ref]:
    """The typed references of a list of the snapshot that holds nothing but
    references. An entry that is not one is a problem."""
    found = []
    for index, value in enumerate(data.get(key) or []):
        try:
            found.append(Ref.parse(value))
        except ValueError:
            problems.add(f"$.{key}[{index}]", "ref", f"a {name} reference is written kind:id")
    return found


def subject_of(record: object) -> Ref | None:
    """The reference a request record is about, as its ``subject_ref`` names
    it; None for a record that offers no subject."""
    if not isinstance(record, dict):
        return None
    value = record.get("subject_ref")
    return ref_of(value, "subject_ref") if isinstance(value, str) else None


def _unsatisfiable(protected, shows) -> list[Problem]:
    """The protected references that no plan can carry: a component is never
    carried (visuals are requests only), a unit is made by the plan itself,
    and a hero is carried only by an available request whose subject it is.
    Refused here, before anything is paid for."""
    found = []
    for ref in protected:
        if ref.kind == "component":
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, but a component is never carried by a plan: "
                    "a plan names visual requests, not components",
                )
            )
        elif ref.kind == "unit":
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, but a unit is made by the plan itself: "
                    "no plan can carry it",
                )
            )
        elif ref.kind in ("asset", "object") and not any(ref in shown for shown in shows.values()):
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, and no available request shows it: a hero is "
                    "carried by a request whose subject it is",
                )
            )
    return found


def _gone_record(item: object, container: str, gone: frozenset[Ref]) -> bool:
    """Whether a record of a list is one of the records that are gone: the
    reference of its own kind that it carries names one of them."""
    if not isinstance(item, dict):
        return False
    wanted = COLLECTIONS.get(container) or _KIND_OF_LIST.get(container)
    if wanted is None:
        return False
    for key, value in item.items():
        if not reference_key(key):
            continue
        for member in value if isinstance(value, list) else [value]:
            found = ref_of(member, key, container)
            if found is not None and found.kind == wanted and found in gone:
                return True
    return False


def _keep(value: object, key: str, gone: frozenset[Ref]) -> Any:
    """A reference member, or a list of them, without the ones that are gone;
    None when the member itself named only a gone record."""
    if isinstance(value, list):
        return [item for item in value if (found := ref_of(item, key)) is None or found not in gone]
    found = ref_of(value, key)
    return None if found is not None and found in gone else value


def _without(node: object, gone: frozenset[Ref]) -> Any:
    """``node`` with nothing left that a gone record is or names: the record
    itself is taken out of its list, and every reference to it with it."""
    if isinstance(node, dict):
        row = {}
        for key, item in node.items():
            if reference_key(key):
                kept = _keep(item, key, gone)
                if kept is not None:
                    row[key] = kept
            elif isinstance(item, list):
                row[key] = [
                    _without(member, gone) if isinstance(member, dict | list) else member
                    for member in item
                    if not _gone_record(member, key, gone)
                ]
            elif isinstance(item, dict):
                row[key] = _without(item, gone)
            else:
                row[key] = item
        return row
    if isinstance(node, list):
        return [_without(item, gone) for item in node]
    return node


def _refused(problems: Problems):
    """The 422 of a snapshot no plan can be made from, in the shape of a
    refusal under a code of its own."""
    return unprocessable("invalid_input", MESSAGE, {"problems": problems.as_json()})


# The builder's rule, which the reader keeps (PR-15): every text the builder
# places is scanned, and one that carries a shape nothing that leaves for a
# model may carry is emptied and named among the diagnostics -- its only
# exception is the person's own words, kept as they were typed. So an
# address can stand in real output only where the person's words stand;
# anywhere else it is refused here, by the one grammar the builder scans
# with (``_ADDRESS``, ``_bare_host`` -- above, PR-15's own), and a value
# that has the form of a key of the private store is refused wherever it
# stands, under whatever key, alone or in a list. A name of a file of the
# trip is no address (PR-15): the reader refuses it nowhere.
# The collections whose rows carry the words the person typed.
_ANSWER_ROWS = ("trip_context", "raw_answers")


def _words_of_the_person(key: str, where: str, container: str) -> bool:
    """Whether the member is the person's own words, kept as they were typed:
    the text of an answer row, and the text of a correction -- the fields
    PR-15's builder leaves unscanned, whatever they carry."""
    return key == "text" and (
        container in _ANSWER_ROWS or where.endswith(".correction.text")
    )


def _an_address(text: str) -> bool:
    """Whether the text carries an address by the one grammar of the
    builder: a scheme with its target, a host the web names itself, a
    mailbox, or a bare dotted name that a host could be."""
    return _ADDRESS.search(text) is not None or _bare_host(text)


class Snapshot:
    """The input of a plan, read.

    ``usable`` is what the plan may name: every reference the snapshot
    supplies except what the user excluded. ``protected`` keeps the order of
    the snapshot. ``shows`` says what a visual request puts on the page: the
    request itself and its subject. ``records`` maps the reference of a
    record to the record.

    ``trip_id`` and ``revision`` say what the snapshot was built for. When
    they are given, the owners are asked about the records of the kinds they
    answer for, and their two verdicts are told apart: a record of another
    trip, or none at all, refuses the snapshot here; a record that is no
    longer in force is left out of what is sent, and the omission is
    recorded in ``omitted``. A kind without an owner is left as it is.

    Raises 422 ``invalid_input`` for a snapshot no plan can be made from.
    That is before anything is paid for.
    """

    def __init__(self, data: Mapping, *, trip_id=None, revision=None):
        problems = Problems()
        if not isinstance(data, Mapping):
            problems.add("$", "type", "the snapshot is not an object")
            raise _refused(problems)
        self.trip_id = trip_id
        self.revision = revision
        self.data = thaw(data)
        missing = [key for key in KEYS if key not in self.data]
        if missing:
            problems.add("$", "missing", "missing: " + ", ".join(missing))
        language = self.data.get("language")
        if not isinstance(language, str) or not language:
            problems.add("$.language", "value", "the language of the trip is missing")
        for key in (*COLLECTIONS, PROTECTED, EXCLUDED):
            if self.data.get(key) is not None and not isinstance(self.data[key], list):
                problems.add(f"$.{key}", "type", "must be a list")
        # The trip context is a list of answer rows (PR-15 builds it so): a
        # shape that is no list cannot be read around, and a row that names
        # no record of its kind is not a row of the corpus. Both are refused
        # here, before anything is asked of an owner or of the model.
        frame = self.data.get("trip_context")
        if frame is not None and not isinstance(frame, list):
            problems.add("$.trip_context", "type", "must be a list of answer rows")
        elif isinstance(frame, list):
            for index, row in enumerate(frame):
                if identity_of(row, "trip_context") is None:
                    problems.add(
                        f"$.trip_context[{index}]",
                        "ref",
                        "the answer row names no record of its kind: a row of the trip "
                        "context is known by the typed reference of an answer",
                    )
        for key, value, where, container, _draft in members(self.data):
            # A string member, and every string item of a list member: an
            # address is refused at the place it stands, index named.
            if isinstance(value, str):
                places = ((where, value),)
            elif isinstance(value, list):
                places = (
                    (f"{where}[{index}]", item)
                    for index, item in enumerate(value)
                    if isinstance(item, str)
                )
            else:
                continue
            for place, text in places:
                if shaped_like_key(text):
                    problems.add(
                        place,
                        "value",
                        f"{key} is shaped like a key of the private storage: the snapshot "
                        "carries data, not addresses of files",
                    )
                elif not _words_of_the_person(key, where, container) and _an_address(text):
                    problems.add(
                        place,
                        "value",
                        f"{key} carries an address: the snapshot carries data, not addresses",
                    )
        self.language: str = language if isinstance(language, str) else ""
        self.collections = {key: self.data.get(key) or [] for key in COLLECTIONS}
        # Both lists are read as they stand and supply nothing by themselves:
        # a protected reference must have a record somewhere else.
        supplied = supplied_in(self.data, skip=(PROTECTED, EXCLUDED))
        excluded = _listed(self.data, EXCLUDED, problems, "excluded")
        protected = _listed(self.data, PROTECTED, problems, "protected")
        if problems:
            raise _refused(problems)

        # What the owners answer decides what is sent, and the two verdicts
        # are told apart as the reference registry tells them apart: a record
        # of another trip, or none at all, is a snapshot of the wrong trip
        # and refuses the job here, with the reference named. A record that
        # is no longer in force is left out of what the model would read,
        # and the omission is recorded (ADR-0045).
        foreign, inactive = self._owner_answers(supplied, frozenset(excluded))
        if foreign:
            for ref in sorted(foreign, key=str):
                problems.add(
                    "$",
                    "ref",
                    f"{ref} is not a record of this trip: the snapshot supplies a record "
                    "its owner refuses",
                )
            raise _refused(problems)
        self.omitted: frozenset[Ref] = inactive
        if inactive:
            counts = Counter(ref.kind for ref in inactive)
            logging.getLogger(__name__).warning(
                "the snapshot omits records its owners no longer keep in force: %s",
                ", ".join(f"{kind} {count}" for kind, count in sorted(counts.items())),
            )
        gone = inactive
        if gone:
            # The trip context is a list of answer rows, and a refused row is
            # taken out of it. A shape the purge cannot read -- anything but
            # the list -- would keep the refused record standing in it, or
            # lose it in silence: refused here, for the builder to fix,
            # rather than sent.
            frame = self.data.get("trip_context") or []
            frame_refs = supplied_in(frame) & gone
            if frame_refs and not isinstance(frame, list):
                problems.add(
                    "$.trip_context",
                    "ref",
                    f"{sorted(frame_refs, key=str)[0]} is refused by its owner, and the "
                    "trip context cannot be read around it: it is a list of answer "
                    "rows, or it is refused",
                )
                raise _refused(problems)
            self.data = _without(self.data, gone)
            self.collections = {key: self.data.get(key) or [] for key in COLLECTIONS}
            supplied = supplied_in(self.data, skip=(PROTECTED, EXCLUDED))

        self.excluded = frozenset(excluded)
        self.usable = supplied - self.excluded
        self.protected = tuple(dict.fromkeys(ref for ref in protected if ref not in self.excluded))
        self.records: dict[Ref, dict] = {}
        for collection, items in self.collections.items():
            for item in items:
                found = identity_of(item, collection)
                if found is not None:
                    self.records[found] = item
        for ref in self.protected:
            if ref in gone:
                problems.add(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected by the user and its owner refuses it: the record "
                    "is no longer in force, and the snapshot carries it no more",
                )
            elif ref not in supplied:
                problems.add(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected by the user and the snapshot supplies no such record",
                )
        self._bands = frozenset(_offers(self.data["text_capacity_bands"]))
        if not self._bands:
            problems.add(
                "$.text_capacity_bands",
                "value",
                "no capacity band is named; it is one of: " + ", ".join(BANDS),
            )

        # The requests the user excluded are not available: they are named in
        # no unit and show nothing.
        self.requests = {
            ref: record
            for ref, record in self.records.items()
            if ref.kind == "request" and ref not in self.excluded
        }
        # The protected records that exist: those an input that does not fit
        # keeps whole.
        self.protected_records = frozenset(ref for ref in self.protected if ref in self.records)
        # What a visual request puts on the page: itself and its subject. A
        # request names its subject; a record that offers none keeps the
        # wider rule -- everything it mentions is shown.
        self.shows = {}
        for ref, record in self.requests.items():
            subject = subject_of(record)
            self.shows[ref] = (
                frozenset({ref, subject})
                if subject is not None
                else frozenset({ref}) | supplied_in(record)
            )
        problems.extend(_unsatisfiable(self.protected, self.shows))
        if problems:
            raise _refused(problems)

    def _owner_answers(
        self, supplied: frozenset[Ref], excluded: frozenset[Ref]
    ) -> tuple[frozenset[Ref], frozenset[Ref]]:
        """What the owners answer for the records of the kinds they own:
        ``(of another trip or none at all, no longer in force)``. Nothing is
        asked where no owner answers; a kind without one is left as it is."""
        if self.trip_id is None or self.revision is None:
            return frozenset(), frozenset()
        foreign: set[Ref] = set()
        inactive: set[Ref] = set()
        for ref in supplied - excluded:
            if ref.kind not in refs.registered():
                continue
            verdict = refs.resolve(self.trip_id, ref, revision=self.revision).verdict
            if verdict is refs.Verdict.DANGLING:
                foreign.add(ref)
            elif verdict is refs.Verdict.INACTIVE:
                inactive.add(ref)
        return frozenset(foreign), frozenset(inactive)

    def bands_for(self, component_type: str, role: str) -> frozenset[str]:
        """The capacity bands offered for a text of this type in this role."""
        wanted = {component_type, role}
        return frozenset(band for labels, band in self._bands if labels <= wanted)


__all__ = [
    "BANDS",
    "Built",
    "COLLECTIONS",
    "EXCLUDED",
    "KEYS",
    "MESSAGE",
    "PROTECTED",
    "Snapshot",
    "build",
    "capabilities",
    "capacity_bands",
    "identity_of",
    "ref_of",
    "reference_key",
    "subject_of",
    "supplied_in",
    "thaw",
]
