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
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from django.db import connection, transaction

from travelbook.catalog import services as catalog
from travelbook.contracts import loader
from travelbook.core import storage
from travelbook.core.errors import conflict
from travelbook.core.refs import TRIP_CONTEXT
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


__all__ = ["Built", "build", "capabilities", "capacity_bands"]
