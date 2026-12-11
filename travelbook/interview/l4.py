"""The L4 role: what an extraction at a boundary of the interview covers, the
input it is given, what its answer must satisfy, and what is written from it.

One run of L4 covers every answer of the trip that no applied extraction
lists (``interview.l4_job`` asks for one job per boundary once the jobs sync
has wired the asking, not on this base; the answers of the boundary are
named in the payload of the job, and the run reads them back from the
store). ``pending`` reads the uncovered answers and the context the
specification names (spec/03): the language; every uncovered answer with its
original text exactly as stored -- the words the person typed, or the labels
of the options the person chose, never a paraphrase --, its kind and the
funnel and stage it was asked in; the current funnel; the funnels of the plan
in force (compact); the claims in force of the topics in force; the memories
in force with their claims; the descriptions of the photos of those topics;
the remaining budget of the session; the stop state; the allowed component
types. No photo is sent and nothing is analysed again.

The whole input is bounded by ``L4_INPUT_TOKENS``. When it does not fit one
call, the answers are extracted in chunks by the funnel they were asked in --
the answers of a story, which was asked in none, stand together as one chunk
-- each chunk with its own context. A corpus that fits no chunk is refused
(``DoesNotFit``): nothing is ever cut.

The answer of the model is untrusted data. It is checked against the contract
of the project first (``contracts.checks.envelope_problems``: the schema of
L4, local IDs, references written correctly, and the rules of the layer --
a claim marked stated cites an answer, event photos and context photos are
disjoint), and then this module proves what code can prove, each problem with
its place and a stable code:

* every reference resolves to a record of this trip that is in the input: an
  answer the run covers, an asset or an object shown with the topics, a topic
  in force, a claim the input carries, a memory in force, a funnel of the
  plan in force -- or a local ID the same response declares, which becomes
  the canonical reference of the record made from it in the same transaction;
  anything else is refused, so a memory of another trip, or one that is not
  in force, is refused here already (``ref``);
* ``exact_excerpt`` is an exact substring of the original text of one of the
  answers the claim cites. Two texts are compared after NFC normalisation and
  with every run of whitespace collapsed to one space (``contracts.quotes``):
  the same character in another Unicode form is forgiven, and a line break or
  two spaces where the person wrote one is forgiven; a changed letter,
  another punctuation mark or another case is not. A paraphrase is never an
  exact quote, and an excerpt of what the person was offered and did not
  choose cannot pass: the originals are the answers the person chose or said,
  and nothing else;
* an event photo and a context photo of a memory are disjoint, and each is a
  real, active photo of the trip (``overlap`` of the envelope, ``photo``
  here);
* ``existing_ref`` names a memory of this trip that is in force -- one of
  another trip, one that was excluded, or one declared by the same response
  is refused (``ref``);
* a request asks for a type this call is allowed (``type``), under a role
  that type has, with a payload that passes the payload contract, and its
  text quotes a cited answer word for word or repeats the value of a cited
  claim, as every request of L1–L4 must (ADR-0015).

What no code can prove is not checked and no heuristic stands in for it:
whether a claim is true, whether a memory is what the person meant, whether
an action is wise. The action and its fallbacks are kept on the row of the
run, checked for their shape only; PR-14 validates and dispatches them.
Nothing here moves the session, creates a funnel or shows a prompt.

How a memory is extended and a contradicting claim is linked is the work of
``knowledge.services`` (``merge_memory``, and ``record_claim`` with
``supersedes``): a claim that repeats a stored selection -- the same subject,
scope, predicate, value and source -- is not stored again and is counted as a
duplicate; a claim that contradicts a claim in force does not erase it, it is
linked to it as its correcting claim. Nothing here invents a second road.

What the trip knows is read through ``knowledge.services`` (the module map:
the records of another module are reached through its services), and the plan
is read where it lives, in this app. The job of a boundary is asked for when
the runner of PR-05 and the gateway of PR-06 are in this base; until then the
handler is tested with a stand-in of either side.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import IntegrityError, connection, transaction

from travelbook.catalog import registry
from travelbook.contracts.checks import REF_KEYS, envelope_problems, local_ids, members
from travelbook.contracts.loader import digest, prompt, roles, schema
from travelbook.contracts.parsing import parse_output
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.quotes import excerpt_problem
from travelbook.core.refs import LocalIds, Ref, resolve
from travelbook.gateway.interface import Prompt
from travelbook.interview import planning
from travelbook.interview.models import Answer, Extraction
from travelbook.jobs.services import newest_of
from travelbook.knowledge import analysis, grouping, l1, l2, refs, services
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.knowledge.models import Claim, Memory

OPERATION = "l4"
SCHEMA = "l4"
PRODUCER = "L4"

# The component types an extraction may ask for, as the registry documents
# them -- kept here, never parsed from the data: the visuals of a story (V03
# the object chosen, V05 a person needed, V08 the episode, V09 a single
# action, V11 known geography, V12 a document held), the infographics whose
# numbers cite a claim that exists (I02 confirmed attribute, I04 a number,
# I05 a detail, I07 measurable data, I08 known steps, I09 a shared axis), and
# the texts that quote (T06 a verbatim fragment, T07 a memory, T08 a known
# line, T09 a confirmation -- each an exact quote of a cited answer, stored
# through ``knowledge.services``, which checks it). Not offered, each for a
# reason: V01, which the host makes from the photo a person chooses; V02,
# V04, V06, V07 and V10, which L1 or L2 make; I01 and I03, which L3 asks for;
# I06, the palette, which code measures from the photo; T01–T03 and T10,
# which L2 or L5 write; T04, the linked source of the upload path; T05, whose
# words are L5's; and the templates, which nobody asks for.
OFFERED_TYPES = (
    "V03",
    "V05",
    "V08",
    "V09",
    "V11",
    "V12",
    "I02",
    "I04",
    "I05",
    "I07",
    "I08",
    "I09",
    "T06",
    "T07",
    "T08",
    "T09",
)

# The model L4 runs under, as configured; the gateway verifies it (spec/07).
MODEL_SETTING = "RUNWARE_MODEL_L4"
# How many estimated tokens one call of L4 may hold (the instructions, the
# answers with their context and the contract together). An estimate and not a
# provider limit; nothing is ever cut to fit (``chunks``).
BUDGET_SETTING = "L4_INPUT_TOKENS"

APPLIED = Extraction.Status.APPLIED
FAILED = Extraction.Status.FAILED

# The reference members whose answer is read against the trip, not against
# what the input carries: an event photo or a context photo is a real photo of
# the trip, and ``existing_ref`` is a memory of this trip that is in force.
DB_REF_KEYS = frozenset({"event_asset_ids", "context_asset_ids", "existing_ref"})

# What the run counts, in the order the row keeps them.
COUNTS = ("claims", "claims_duplicate", "memories_created", "memories_updated", "requests")


# --- The versions of a run -------------------------------------------------------


def system_prompt() -> str:
    """The common part and the role, each as copied: the whole system message."""
    return prompt("common")[0] + prompt(OPERATION)[0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# The SHA-256 of the UTF-8 bytes of the system message, which are the bytes of
# the two copied files one after the other.
PROMPT_VERSION = _sha256(system_prompt().encode("utf-8"))


def config_version(model_id: str) -> str:
    """The version of everything else an extraction depends on: the contract
    it was validated against, the component registry, what an extraction may
    ask for, and the model."""
    document = {
        "model": model_id,
        "schema": digest(SCHEMA),
        "registry": registry.digest(),
        "offered": list(OFFERED_TYPES),
    }
    return _sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def configured_model() -> str:
    """The model configured for L4. ``ValueError`` when none is."""
    model = getattr(settings, MODEL_SETTING, "")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"no model is configured for L4 ({MODEL_SETTING})")
    return model.strip()


@dataclass(frozen=True, slots=True)
class Versions:
    """What a run is made under. It is not read when the answers are read
    (``pending`` reads the store alone); it is recorded on the row of the run
    and is what ``find_applied`` answers by: the same answers under other
    versions are another run, and a new prompt, contract or model extracts
    the answers of a later boundary again."""

    model_id: str
    prompt_version: str
    config_version: str

    @classmethod
    def current(cls, model_id: str | None = None) -> Versions:
        """The versions in force: the prompt as deployed, and the model given
        or the one configured."""
        model = configured_model() if model_id is None else model_id
        return cls(model, PROMPT_VERSION, config_version(model))


# The output of one call of L4 and of its one repair, in estimated tokens:
# the bound the gateway configures for the operation (``gateway.config``,
# PR-06: 8000 for ``l4``). The layer reads no module of the gateway beyond
# ``gateway.interface``, so the bound of a call stands here, in the layer,
# and a test ties it to the bound the gateway names for ``l4``
# (``tests/test_l3_architecture.py``), so the two cannot drift. The
# provider reads input and output out of one context window.
OUTPUT_RESERVE = 8000


def output_reserve() -> int:
    """The part of ``L4_INPUT_TOKENS`` that is not the data message: the
    system message as it is deployed, and the output of one call and of its
    one repair (``OUTPUT_RESERVE``)."""
    return l2.estimate_tokens(system_prompt()) + 2 * OUTPUT_RESERVE


def context_budget() -> int:
    """How many estimated tokens the data message of one call may hold: the
    setting, less ``output_reserve`` -- the system message, the output of the
    call and of its one repair. ``ValueError`` when the setting leaves
    nothing: that is a mistake of the deployment, not of a boundary."""
    value = getattr(settings, BUDGET_SETTING, None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{BUDGET_SETTING} is a whole number of tokens, at least 1")
    bound = value - output_reserve()
    if bound < 1:
        raise ValueError(
            f"{BUDGET_SETTING} leaves no room for the system message and the output of one "
            f"call and its repair ({output_reserve()} tokens); raise it"
        )
    return bound


# --- What one call is shown -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shown:
    """What one call of L4 was shown, which is what its answer may name: the
    answers the run covers, the photos and the objects of the topics in force,
    the topics, the claims the input carries, the memories in force and the
    funnels of the plan in force -- and, which the context does not carry, the
    original text of each answer, to compare an excerpt with."""

    answers: frozenset[str]
    assets: frozenset[str]
    objects: frozenset[str]
    topics: frozenset[str]
    claims: frozenset[str]
    memories: frozenset[str]
    funnels: frozenset[str]
    originals: Mapping[str, str]

    def universe(self, kind: str) -> frozenset[str]:
        """The references of ``kind`` the answer may name; empty for a kind
        the input never carries."""
        found = {
            "answer": self.answers,
            "asset": self.assets,
            "object": self.objects,
            "topic": self.topics,
            "claim": self.claims,
            "memory": self.memories,
            "funnel": self.funnels,
        }.get(kind)
        return found if found is not None else frozenset()

    def read(self, ref: Ref) -> str | None:
        """The original an answer reference names; None for anything else. As
        ``contracts.checks.Expected``: what a service needs to compare a quote
        with what the person said."""
        return self.originals.get(str(ref))


@dataclass(frozen=True, slots=True)
class Entry:
    """One answer the run covers, as the input carries it: the reference of
    the record, its kind (a question or a story), its status, the original
    text exactly as stored -- None when the answer carries no words, as a
    photo chosen on its own does not --, and the funnel and stage it was asked
    in. A story may name the topic or the memory it is about."""

    ref: str
    kind: str
    status: str
    text: str | None
    funnel: str | None
    stage: int | None
    topic_ref: str = ""
    memory_ref: str = ""

    def data(self) -> dict[str, Any]:
        return {
            "id": self.ref,
            "kind": self.kind,
            "status": self.status,
            "text": self.text,
            "funnel": self.funnel,
            "stage": self.stage,
            "topic_ref": self.topic_ref or None,
            "memory_ref": self.memory_ref or None,
        }


def entry_of(record, item: Mapping[str, Any]) -> Entry:
    """The entry of one stored answer, with the funnel and stage the boundary
    named for it. ``record.original()`` is the words as typed, or the labels
    of the options as they were shown (PR-11)."""
    funnel = item.get("funnel")
    stage = item.get("stage")
    return Entry(
        ref=f"answer:{record.id}",
        kind=str(record.kind),
        status=str(record.status),
        text=record.original(),
        funnel=funnel if isinstance(funnel, str) and funnel else None,
        stage=stage if isinstance(stage, int) and not isinstance(stage, bool) else None,
        topic_ref=str(getattr(record, "topic_ref", "") or ""),
        memory_ref=str(getattr(record, "memory_ref", "") or ""),
    )


@dataclass(frozen=True, slots=True)
class Read:
    """What one run of L4 read from the store: the answers it covers and the
    context around them. ``context`` is what a call is sent; ``shown`` is what
    its answer may name."""

    trip: object
    language: str
    entries: tuple[Entry, ...]
    topics: tuple[dict, ...]
    claims: tuple[dict, ...]
    memories: tuple[dict, ...]
    funnels: tuple[dict, ...]
    budget: dict[str, int]
    stop: dict[str, bool]
    shown: Shown

    def refs(self) -> list[str]:
        """The references of the answers this run covers."""
        return [entry.ref for entry in self.entries]

    def _funnel(self, local_id: str | None) -> dict | None:
        """The funnel of a chunk, as the context names it: the plan in force
        described it, or only its local id is left when another plan took its
        place."""
        if local_id is None:
            return None
        for funnel in self.funnels:
            if funnel["local_id"] == local_id:
                return dict(funnel)
        return {"local_id": local_id}

    def context(
        self, *, entries: Sequence[Entry] | None = None, current_funnel: str | None = None
    ) -> dict[str, Any]:
        """The input of one call, under the keys the specification names."""
        return {
            "language": self.language,
            "answers": [entry.data() for entry in (self.entries if entries is None else entries)],
            "current_funnel": self._funnel(current_funnel),
            "available_funnels": [dict(funnel) for funnel in self.funnels],
            "known_claims": [dict(claim) for claim in self.claims],
            "memories": [dict(memory) for memory in self.memories],
            "relevant_topics": [dict(topic) for topic in self.topics],
            "budget": dict(self.budget),
            "stop": dict(self.stop),
            "allowed_component_types": offered(),
            "constraints": constraints(),
            "output_schema": output_contract(),
        }

    def input_hash(self) -> str:
        """What identifies the input of a run: the covered answers' ids."""
        return input_hash(self.entries)


def pending(trip, payload: Mapping[str, Any], revision: int) -> Read:
    """What a run covers and is shown, read from the store: the answers of the
    boundary that no applied extraction lists, and the context around them.

    The caller holds the trip's lock in a short transaction; the call to the
    model is made outside it. An answer the payload names that no longer
    resolves is left out: it cannot be quoted, and nothing is invented for it.
    """
    answers = payload.get("answers") if isinstance(payload, Mapping) else None
    if not isinstance(answers, list):
        raise ValueError("an L4 job names the answers of its boundary in payload['answers']")
    covered = {
        ref
        for row in Extraction.objects.filter(trip_id=trip.id, status=APPLIED)
        for ref in row.answer_refs
    }
    entries = []
    for item in answers:
        if not isinstance(item, Mapping) or not isinstance(item.get("ref"), str):
            raise ValueError("an answer of a boundary is named by {'ref': 'answer:<id>'}")
        ref = Ref.parse(item["ref"])
        if ref.kind != "answer":
            raise ValueError(f"an L4 job covers answers, not {ref}")
        if str(ref) in covered:
            continue
        outcome = resolve(trip.id, ref, revision=revision)
        if outcome.ok:
            entries.append(entry_of(outcome.record, item))
    return _read(trip, revision, entries, payload)


def _read(trip, revision: int, entries: list[Entry], payload: Mapping[str, Any]) -> Read:
    """The context around the entries, read from the store: the topics in
    force with the descriptions their accepted analyses gave, the claims in
    force the input carries, the memories in force with their claims, and the
    funnels of the plan in force. No barrier is raised: a trip whose photos
    are not grouped as they are now is still extracted from what it holds."""
    kept = analysis.accepted_in_force(trip, analysis.versions_in_force())
    # The objects of the photos, read once for the whole context: the
    # candidates the accepted analyses in force left, by their photo. The list
    # is the form the planner passes (`planning.snapshot`); `__in` is never
    # given a view.
    objects_of = services.object_inputs(trip, list(kept.values()))
    topics: list[dict] = []
    assets: dict[str, dict] = {}
    objects: set[str] = set()
    for topic in grouping.topics_in_force(trip):
        photos = []
        for member in topic.members:
            if member.object_ref:
                continue
            photo = _photo(
                member.asset_ref,
                kept.get(member.asset_ref),
                objects_of.get(member.asset_ref, ()),
            )
            photos.append(photo)
            assets[photo["asset_id"]] = photo
            objects.update(found["id"] for found in photo["objects"])
        topics.append(
            {
                "id": str(refs.topic_ref(topic)),
                "title": topic.title,
                "summary": topic.summary,
                "photos": photos,
            }
        )
    topic_refs = {topic["id"] for topic in topics}

    claims: list[dict] = []
    claim_refs: set[str] = set()
    for claim in services.claims_standing(trip):
        # Every claim in force is in the context: one scoped to a memory, a
        # photo or a funnel is as much what the person said as one scoped to
        # a topic, and the answer may cite it.
        found = _claim_data(claim)
        claims.append(found)
        claim_refs.add(found["id"])

    memories = []
    memory_refs: set[str] = set()
    # The memories in force with their claims, read through the services of
    # the knowledge app: the claims of each memory come in one query, in the
    # order the memories were made.
    for memory, linked in services.memories_standing(trip):
        claims_of = [_claim_data(claim) for claim in linked]
        claim_refs.update(found["id"] for found in claims_of)
        memory_refs.add(str(refs.memory_ref(memory)))
        memories.append(
            {
                "id": str(refs.memory_ref(memory)),
                "summary": memory.summary,
                "priority": memory.priority,
                "claims": claims_of,
                "topic_refs": list(memory.topic_refs),
                "event_asset_ids": list(memory.event_asset_ids),
                "context_asset_ids": list(memory.context_asset_ids),
                "visual_constraints": list(memory.visual_constraints),
            }
        )

    funnels: list[dict] = []
    funnel_refs: set[str] = set()
    plan = planning.in_force(trip)
    if plan is not None:
        for funnel in plan.funnels.order_by("position"):
            funnels.append(
                {
                    "local_id": funnel.local_id,
                    "scope_kind": funnel.scope_kind,
                    "scope_ref": funnel.scope_ref,
                    "title": funnel.title,
                    "information_goal": funnel.information_goal,
                }
            )
            funnel_refs.add(f"funnel:{funnel.local_id}")

    return Read(
        trip=trip,
        language=trip.language,
        entries=tuple(entries),
        topics=tuple(topics),
        claims=tuple(claims),
        memories=tuple(memories),
        funnels=tuple(funnels),
        budget=_budget(trip, payload),
        stop=_stop(payload),
        shown=Shown(
            answers=frozenset(entry.ref for entry in entries),
            assets=frozenset(assets),
            objects=frozenset(objects),
            topics=frozenset(topic_refs),
            claims=frozenset(claim_refs),
            memories=frozenset(memory_refs),
            funnels=frozenset(funnel_refs),
            originals={entry.ref: entry.text for entry in entries if isinstance(entry.text, str)},
        ),
    )


def _photo(asset_ref: str, held: Any, candidates) -> dict:
    """A photo as the context carries it: the photo, the description its
    accepted analysis gave it, and the objects the analyses in force located
    in it. Compact: no bounding box, no attributes."""
    return {
        "asset_id": asset_ref,
        "description": held.description if held is not None else "",
        "objects": [{"id": row["ref"], "label": row["label"]} for row in candidates],
    }


def _claim_data(claim: Claim) -> dict:
    """A claim as the context carries it, compact."""
    return {
        "id": str(refs.claim_ref(claim)),
        "subject_ref": claim.subject_ref,
        "scope_ref": claim.scope_ref,
        "predicate": claim.predicate,
        "value": claim.value,
        "status": claim.status,
    }


def _whole(value: object) -> int | None:
    """A whole number the boundary may have reported; None for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _budget(trip, payload: Mapping[str, Any]) -> dict[str, int]:
    """What the session may still spend, as the boundary reported it: the
    global limit of the revision in force, and how many prompts it had shown."""
    maximum = trips.limits_of(trip).max_system_steps
    spent = _whole(payload.get("spent_steps"))
    spent = 0 if spent is None else min(max(spent, 0), maximum)
    return {
        "max_system_steps": maximum,
        "spent_steps": spent,
        "remaining_steps": maximum - spent,
    }


def _stop(payload: Mapping[str, Any]) -> dict[str, bool]:
    """The stop state as the boundary reported it: the interview was stopped,
    or it had ended, when the last answer of the boundary was stored."""
    return {
        "stopped": payload.get("stopped") is True,
        "finished": payload.get("finished") is True,
    }


# --- The data message and its size ------------------------------------------------


def serialize(context: Mapping[str, Any]) -> str:
    """The context as one JSON object: the user message, and nothing else."""
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class Chunk:
    """The answers of one call: one funnel's answers with their context, or
    -- when the whole input fits one call -- every answer of the boundary. The
    answers of a story, which was asked in no funnel, stand together."""

    entries: tuple[Entry, ...]
    funnel: str | None

    @property
    def refs(self) -> list[str]:
        return [entry.ref for entry in self.entries]


@dataclass(frozen=True, slots=True)
class Split:
    """How a run's answers are given to the model: the chunks that fit one
    call each, and the groups that fit none -- named so that the run can
    record the refusal and not ask for them again."""

    chunks: tuple[Chunk, ...]
    refused: tuple[Chunk, ...]


def chunks(read: Read) -> Split:
    """How the answers of a boundary are given to the model: whole when they
    fit the budget, otherwise one chunk per funnel, in the order the answers
    were given -- and, apart, the groups that fit no call. Nothing is ever
    cut: a group that fits no chunk comes back in ``refused`` for the run to
    record, and the other groups proceed."""
    budget = context_budget()
    whole = l2.estimate_tokens(serialize(read.context()))
    if whole <= budget:
        return Split((Chunk(tuple(read.entries), _one_funnel(read.entries)),), ())
    base = l2.estimate_tokens(serialize(read.context(entries=())))
    room = budget - base
    groups: dict[str | None, list[Entry]] = {}
    for entry in read.entries:
        groups.setdefault(entry.funnel, []).append(entry)
    fitting: list[Chunk] = []
    refused: list[Chunk] = []
    for name, entries in groups.items():
        # What the chunk adds to the context every call carries anyway: the
        # answers themselves, and the one funnel named as the current one.
        size = (
            l2.estimate_tokens(serialize(read.context(entries=entries, current_funnel=name))) - base
        )
        place = Chunk(tuple(entries), name)
        if room <= 0 or size > room:
            refused.append(place)
        else:
            fitting.append(place)
    return Split(tuple(fitting), tuple(refused))


def _one_funnel(entries: Sequence[Entry]) -> str | None:
    """The one funnel every entry of a call was asked in, or None."""
    funnels = {entry.funnel for entry in entries}
    return funnels.pop() if len(funnels) == 1 else None


def call_of(read: Read, chunk: Chunk, *, number: int, total: int) -> Prompt:
    """What is sent for one chunk: the system message and the context as data.
    No image: L4 reads what the person said and what the store holds."""
    return Prompt(
        operation=OPERATION,
        prompt_version=PROMPT_VERSION,
        system=system_prompt(),
        user=serialize(read.context(entries=chunk.entries, current_funnel=chunk.funnel)),
        selector="answers" if total == 1 else f"chunk:{number}/{total}",
    )


def shown_of(read: Read, chunk: Chunk) -> Shown:
    """What a call that gets this chunk is shown: the answers of the chunk,
    and everything else the whole input carried."""
    return replace(
        read.shown,
        answers=frozenset(chunk.refs),
        originals={
            entry.ref: entry.text
            for entry in chunk.entries
            if isinstance(entry.text, str) and entry.text
        },
    )


# --- The contract, as it is sent ---------------------------------------------------


def _entry(component_type: str):
    entry = registry.get(component_type)
    if entry is None:
        raise ValueError(f"the component registry has no entry for {component_type}")
    return entry


def offered_roles() -> tuple[str, ...]:
    """The roles the offered types use, in the order of the contract."""
    used = {role for component_type in OFFERED_TYPES for role in _entry(component_type).slot_roles}
    return tuple(role for role in roles() if role in used)


def offered() -> list[dict[str, Any]]:
    """What an extraction may ask for: each type with its roles and its
    payload -- the compact affordances, not the artist's research."""
    return [
        {
            "type": component_type,
            "roles": list(_entry(component_type).slot_roles),
            "payload": l1.compact(l1.payload_contract(component_type)),
        }
        for component_type in OFFERED_TYPES
    ]


def output_contract() -> dict[str, Any]:
    """The contract of an L4 output, compact, asking for what an extraction
    may ask for: the types and roles of a request are the offered ones."""
    compact = l1.compact(schema(SCHEMA))
    request = compact["properties"]["requests"]["items"]["properties"]
    request["type"] = {"enum": list(OFFERED_TYPES)}
    request["role"] = {"enum": list(offered_roles())}
    return compact


def constraints() -> dict[str, Any]:
    """What the host enforces of an answer, as data: the switches and the
    sizes. Nothing here is a rule the prompt does not state."""
    top = schema(SCHEMA)["properties"]
    claim = top["claims"]["items"]["properties"]
    return {
        "references_are_what_this_call_was_shown": True,
        "stated_claims_cite_an_answer": True,
        "excerpt_word_for_word_in_a_cited_answer": True,
        "event_and_context_photos_disjoint": True,
        "event_and_context_photos_are_photos_of_this_trip": True,
        "existing_ref_is_a_memory_of_this_trip_in_force": True,
        "a_stored_selection_is_not_stored_again": True,
        "a_contradicting_claim_supersedes_the_one_it_corrects": True,
        "actions_are_kept_not_executed": True,
        "max_claims": top["claims"]["maxItems"],
        "max_memories": top["memories"]["maxItems"],
        "max_requests": top["requests"]["maxItems"],
        "max_fallback_actions": top["fallback_actions"]["maxItems"],
        "max_excerpt_chars": claim["exact_excerpt"]["anyOf"][0]["maxLength"],
    }


# --- Reading an answer --------------------------------------------------------------


def read(data: bytes | str) -> dict:
    """The one JSON object of an answer; ``NotAnObject`` with the reasons for
    anything else: two objects, a cut answer, a key twice, what is not JSON."""
    return parse_output(data)


def output_problems(response: object, *, shown: Shown) -> list[Problem]:
    """What is wrong with an answer of L4 for what ``shown`` says the call was
    shown, from the answer alone: everything the envelope checks, then the
    references it may name and the excerpts it may quote. Whether a memory of
    the trip stands behind ``existing_ref``, whether an event photo is real,
    and what a request asks for, is the work of ``validate``, which reads the
    trip."""
    if not isinstance(response, dict):
        return [Problem("$", "not_json", "The output is not one JSON object.")]
    problems = Problems()
    problems.extend(envelope_problems(SCHEMA, response))
    if problems:
        return problems.items
    declared = {(found.kind, found.token) for found in local_ids(response)}
    for key, value, where, container, _draft in members(response):
        # What a request names is read against the trip by the service that
        # stores requests; nothing here repeats it.
        if container == "requests" or key not in REF_KEYS or value is None:
            continue
        listed = value if isinstance(value, list) else [value]
        for index, item in enumerate(listed):
            at = f"{where}[{index}]" if isinstance(value, list) else where
            if item is None:
                continue
            try:
                ref = Ref.parse(item)
            except ValueError:
                continue  # written wrongly: the envelope says so
            if (ref.kind, ref.id) in declared or ref.placeholder_index is not None:
                continue
            if key in DB_REF_KEYS:
                continue  # read against the trip, not against the input
            if str(ref) not in shown.universe(ref.kind):
                problems.add(at, "ref", f"{ref} is not in what this call was shown")
    for index, claim in enumerate(response.get("claims") or []):
        _originals_problems(
            claim.get("source_refs") or [], f"$.claims[{index}].source_refs", shown, problems
        )
        _excerpt_problems(claim, f"$.claims[{index}]", shown, problems)
    for index, memory in enumerate(response.get("memories") or []):
        _originals_problems(
            memory.get("original_answer_refs") or [],
            f"$.memories[{index}].original_answer_refs",
            shown,
            problems,
        )
    return problems.items


def _originals_problems(refs: object, where: str, shown: Shown, problems: Problems) -> None:
    """The store refuses a claim or a memory that cites an answer whose
    original cannot be read -- a photo chosen on its own carries no words --
    and the validator refuses it with the same words, before the answer is
    applied."""
    for position, text in enumerate(refs if isinstance(refs, list) else []):
        try:
            ref = Ref.parse(text)
        except ValueError:
            continue  # written wrongly: the envelope says so
        if ref.kind == "answer" and str(ref) in shown.answers and str(ref) not in shown.originals:
            problems.add(f"{where}[{position}]", "source", f"the original of {ref} cannot be read")


def _excerpt_problems(claim: object, where: str, shown: Shown, problems: Problems) -> None:
    """The exact excerpt of a claim is word for word in one of the answers the
    claim cites, compared after NFC normalisation with every run of whitespace
    collapsed to one space. An excerpt of what the person was offered and did
    not choose cannot pass: the originals are the covered answers, and the
    covered answers are what the person chose or said."""
    if not isinstance(claim, dict):
        return
    excerpt = claim.get("exact_excerpt")
    if not isinstance(excerpt, str) or not excerpt:
        return
    originals = []
    for text in claim.get("source_refs") or []:
        try:
            ref = Ref.parse(text)
        except ValueError:
            continue
        if ref.kind == "answer":
            found = shown.read(ref)
            if isinstance(found, str) and found:
                originals.append(found)
    if (found := excerpt_problem(excerpt, f"{where}.exact_excerpt", originals)) is not None:
        problems.add(found.path, found.code, found.message)


def _memory_problems(
    trip, revision: int, memory: object, index: int, declared: set[tuple[str, str]], problems
) -> None:
    """What a memory of the answer names that only the trip can answer: that
    ``existing_ref`` is a memory of this trip that is in force, and that every
    event photo and context photo is a real, active photo of the trip."""
    if not isinstance(memory, dict):
        return
    existing = memory.get("existing_ref")
    if existing is not None:
        try:
            ref = Ref.parse(existing)
        except ValueError:
            pass  # written wrongly: the envelope says so
        else:
            at = f"$.memories[{index}].existing_ref"
            if (ref.kind, ref.id) in declared:
                problems.add(
                    at, "ref", f"{ref} is declared by this response, not a memory that exists"
                )
            else:
                outcome = resolve(trip.id, ref, revision=revision)
                if outcome.verdict.name == "DANGLING":
                    problems.add(at, "ref", f"{ref} is not a memory of this trip")
                elif outcome.verdict.name == "INACTIVE":
                    problems.add(at, "ref", f"{ref} is a memory that was excluded")
                elif not outcome.ok:
                    problems.add(at, "ref", f"{ref} cannot be verified here")
    for name in ("event_asset_ids", "context_asset_ids"):
        listed = memory.get(name)
        for position, text in enumerate(listed if isinstance(listed, list) else []):
            try:
                ref = Ref.parse(text)
            except ValueError:
                continue  # written wrongly: the envelope says so
            if not resolve(trip.id, ref, revision=revision).ok:
                problems.add(
                    f"$.memories[{index}].{name}[{position}]",
                    "photo",
                    f"{ref} is not an active photo of this trip",
                )
    _merge_problems(trip, revision, memory, index, problems)


def _merge_problems(trip, revision: int, memory: Mapping, index: int, problems) -> None:
    """What the store will refuse when the answer extends a memory that
    exists: the photos it adds may not turn a photo the memory holds from a
    context photo into an event photo or the other way round, and a claim
    that was retracted may not be linked to it again."""
    existing = memory.get("existing_ref")
    if existing is None:
        return
    try:
        ref = Ref.parse(existing)
    except ValueError:
        return  # written wrongly: the envelope says so
    outcome = resolve(trip.id, ref, revision=revision)
    if not outcome.ok or outcome.ref.kind != "memory":
        return  # refused above already, with the words of the verdict
    held = outcome.record
    events = set(memory.get("event_asset_ids") or ())
    contexts = set(memory.get("context_asset_ids") or ())
    if set(held.context_asset_ids) & events or set(held.event_asset_ids) & contexts:
        problems.add(
            f"$.memories[{index}].event_asset_ids",
            "overlap",
            "a photo is not both an event photo and a context photo",
        )
    for position, text in enumerate(memory.get("claim_refs") or []):
        try:
            claimed = resolve(trip.id, Ref.parse(text), revision=revision)
        except ValueError:
            continue  # written wrongly: the envelope says so
        # A retracted claim is INACTIVE, and the verdict carries no record to
        # read a status from: what the store refuses to link, the validator
        # refuses here, where the one repair of the gateway still sees it.
        if claimed.verdict.name == "INACTIVE":
            problems.add(
                f"$.memories[{index}].claim_refs[{position}]",
                "ref",
                "is a retracted claim",
            )


def validate(trip, revision: int, response: object, shown: Shown) -> list[Problem]:
    """What is wrong with an output of L4 for the trip at the revision, for
    what ``shown`` says the call was shown: every rule of ``output_problems``,
    and then -- only when those pass, so that the paths name what is there --
    what the trip answers about the memory it is asked to update, the photos
    it is asked to keep apart, and every request it is asked for. Read-only: a
    repair gets the chance to fix what would have been refused only after the
    call was paid for."""
    problems = Problems()
    problems.extend(output_problems(response, shown=shown))
    if problems or not isinstance(response, dict):
        return problems.items
    declared = {(item.kind, item.token) for item in local_ids(response)}
    for index, memory in enumerate(response["memories"]):
        _memory_problems(trip, revision, memory, index, declared, problems)
    local = LocalIds()
    for item in local_ids(response):
        local.declare(item.kind, item.token, Ref(item.kind, item.token))
    for index, item in enumerate(response["requests"]):
        if item.get("type") not in OFFERED_TYPES:
            problems.add(
                f"$.requests[{index}].type",
                "type",
                f"{item.get('type')!r} is not a component type this call may ask for; "
                "it is one of: " + ", ".join(OFFERED_TYPES),
            )
        problems.extend(
            services.request_problems(
                trip,
                revision,
                item,
                producer=PRODUCER,
                local=local,
                original_text=shown.read,
                path=f"$.requests[{index}]",
            )
        )
    for index, action in enumerate([response["action"], *response["fallback_actions"]]):
        where = "$.action" if index == 0 else f"$.fallback_actions[{index - 1}]"
        _action_problems(action, where, problems)
    return problems.items


# The texts of an action, with the bound of each, as the contract writes them.
ACTION_TEXTS = (("new_goal", 500), ("question", 600), ("reason", 600))


def _action_problems(action: object, where: str, problems: Problems) -> None:
    """The texts of an action are stored with the action: what cannot be
    stored as typed is refused here, with the words of the store. A null
    says "nothing", and nothing is not checked."""
    if not isinstance(action, dict):
        return
    for name, maximum in ACTION_TEXTS:
        value = action.get(name)
        if value is not None:
            services._text(value, f"{where}.{name}", name, maximum, problems)


# --- What identifies a run ----------------------------------------------------------


def input_hash(entries: Iterable[Entry]) -> str:
    """SHA-256 of the covered answers' references: what identifies a run
    together with its versions. The same answers under the same versions are
    the same run, whatever order the database read them in."""
    document = json.dumps(
        sorted(entry.ref for entry in entries), ensure_ascii=False, separators=(",", ":")
    )
    return _sha256(document.encode("utf-8"))


def find_applied(
    trip, *, input_hash: str, prompt_version: str, config_version: str
) -> Extraction | None:
    """The applied extraction of the trip for this input and these versions,
    whichever revision it was made in; None when there is none."""
    return (
        Extraction.objects.filter(
            trip_id=trip.id,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=APPLIED,
        )
        .order_by("created_at")
        .first()
    )


def find_refused(
    trip, *, input_hash: str, prompt_version: str, config_version: str
) -> Extraction | None:
    """The row that records why the answers of a group were not asked for:
    None when the refusal is not standing, and the group is planned again."""
    return (
        Extraction.objects.filter(
            trip_id=trip.id,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=FAILED,
            failure__code="context_exceeded",
        )
        .order_by("created_at")
        .first()
    )


@dataclass(frozen=True, slots=True)
class Applied:
    """What ``apply`` left: the extraction, whether an earlier run answered
    instead, and what was counted. ``extraction`` is None when there was
    nothing to cover any more."""

    extraction: Extraction | None
    reused: bool
    counts: dict


@dataclass(frozen=True, slots=True)
class _Writer:
    """The references of one response as they become canonical: the local ID
    of an item is declared with the record made from it, and from then on a
    reference of the same response names that record. It also carries what the
    run was shown (the originals of the covered answers) and the provenance
    every record of the run is written with."""

    local: LocalIds
    shown: Shown
    provenance_value: dict

    def canonical(self, text: str) -> str:
        """The canonical reference a reference of this response names: a local
        ID becomes the record made from it; anything else stands as it is."""
        try:
            ref = Ref.parse(text)
        except ValueError:
            return text
        found = self.local.canonical(ref)
        return str(found) if found is not None else text

    def original(self, ref: Ref) -> str | None:
        """The original of an answer this run covers; None for anything else
        (the service then reads the record itself, where a stored text is)."""
        return self.shown.read(ref)


# The applied extraction's own constraint: one applied extraction per input
# and versions (migration ``0012``) -- the one collision a twin's insert makes.
APPLIED_UNIQUE = "interview_extraction_applied"


def _twin_wrote(error: IntegrityError) -> bool:
    """Whether the database refused the insert of the applied extraction
    itself, on its own unique constraint: what a twin that wrote first
    collides with. Any other integrity error is a defect and is raised as it
    is."""
    cause = error.__cause__
    return getattr(getattr(cause, "diag", None), "constraint_name", None) == APPLIED_UNIQUE


@contextmanager
def _one_writer(trip) -> Iterator[None]:
    """A lock of the database on the extractions of a trip, held until the
    transaction around it ends. Two runs that come back from the model
    together are taken one after the other, and each next one finds what the
    one before wrote."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"travelbook:l4-extraction:{trip.id}"],
        )
    yield


def _as_shown(trip, payload: Mapping[str, Any], revision: int, chunk: Chunk) -> Chunk:
    """The chunk as the call was shown it: every answer of the chunk that the
    payload names and the trip still resolves -- including one a twin's run
    applied already, which the answer may name and quote. An answer that no
    longer resolves is left out, as ``pending`` leaves it out: nothing is
    invented for it."""
    named: dict[str, Mapping[str, Any]] = {}
    answers = payload.get("answers") if isinstance(payload, Mapping) else None
    if isinstance(answers, list):
        for item in answers:
            if isinstance(item, Mapping) and isinstance(item.get("ref"), str):
                named[item["ref"]] = item
    entries = []
    for ref in chunk.refs:
        item = named.get(ref)
        if item is None:
            continue
        outcome = resolve(trip.id, Ref.parse(ref), revision=revision)
        if outcome.ok:
            entries.append(entry_of(outcome.record, item))
    return replace(chunk, entries=tuple(entries))


def apply(
    trip,
    payload: Mapping[str, Any],
    response: Mapping[str, Any],
    *,
    chunk: Chunk,
    model_call_ids: Sequence,
    model_id: str,
    prompt_version: str,
    config_version: str,
    expected_revision: int | None = None,
) -> Applied:
    """Store one output of L4 for the trip, in the revision in force: the
    claims it extracted, the memories it created or extended, the requests it
    asked for, and the row of the run with the action it proposes -- kept, not
    executed. The run covers the answers of ``chunk`` -- the ones the call was
    made for -- and no others.

    Raises 422 ``invalid_contract`` for an output that is refused and 409 when
    the trip is not at ``expected_revision`` (or was deleted); in every case
    nothing is stored, and the answers stay uncovered for the next boundary.
    Nothing a caller says the model was shown is believed: the input is read
    here again, and the answer is checked against the chunk AS SHOWN to the
    model -- the answers the payload names, a twin's run covered included.
    What is applied is still only what is new: an answer a twin already
    stored is skipped, never refused.

    When the trip already has an applied extraction for the answers the chunk
    covers and these versions, that one is returned and nothing is written --
    a job delivered twice stores nothing twice. When nothing of the chunk is
    left to cover, nothing is written at all.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        found = pending(trip, payload, revision.number)
        covered_now = [entry for entry in found.entries if entry.ref in set(chunk.refs)]
        if not covered_now:
            return Applied(None, False, dict.fromkeys(COUNTS, 0))
        fresh = replace(chunk, entries=tuple(covered_now))
        # The answer is validated against the chunk AS SHOWN to the model --
        # the answers the payload names, the ones a twin's run applied
        # already included. What is applied is still only what is new.
        shown = shown_of(found, _as_shown(trip, payload, revision.number, chunk))
        problems = validate(trip, revision.number, response, shown)
        if problems:
            raise refusal(problems)
        hash_ = input_hash(fresh.entries)
        again = {
            "input_hash": hash_,
            "prompt_version": prompt_version,
            "config_version": config_version,
        }
        try:
            # One lock and one savepoint: the database refuses a second applied
            # extraction for the same input and versions, and everything of
            # this attempt goes with it.
            with _one_writer(trip), transaction.atomic():
                held = find_applied(trip, **again)
                if held is not None:
                    return Applied(held, True, dict(held.counts))
                extraction = _write(
                    trip,
                    revision,
                    response,
                    shown=shown,
                    covered=fresh,
                    hash_=hash_,
                    model_call_ids=model_call_ids,
                    model_id=model_id,
                    prompt_version=prompt_version,
                    config_version=config_version,
                )
                return Applied(extraction, False, dict(extraction.counts))
        except IntegrityError as error:
            # A twin that inserted between the check and the insert: the
            # database still allows one applied extraction, and this run
            # keeps what the other wrote. The catch is on the extraction's
            # own constraint; any other integrity error is a defect and is
            # raised as it is.
            if not _twin_wrote(error):
                raise
            held = find_applied(trip, **again)
            if held is None:
                raise
            return Applied(held, True, dict(held.counts))


def _write(
    trip,
    revision,
    response: Mapping[str, Any],
    *,
    shown: Shown,
    covered: Chunk,
    hash_: str,
    model_call_ids: Sequence,
    model_id: str,
    prompt_version: str,
    config_version: str,
) -> Extraction:
    """The records of an applied output, inside the transaction of ``apply``:
    the memories first, without their claims (a claim of the same response may
    be scoped to one of them), then the claims, then the links between them,
    then the requests, and last the row of the run with the action's
    references made canonical. ``covered`` is the chunk as the trip still
    leaves it uncovered: what the run records. ``shown`` is the chunk as the
    call was shown it, so that the originals of the answers the response cites
    are readable even where a twin's run covered them."""
    writer = _Writer(
        local=LocalIds(),
        shown=shown,
        provenance_value={
            "producer": PRODUCER,
            "model_call": str(model_call_ids[0]),
            "model_id": model_id,
            "prompt_version": prompt_version,
            "input_hash": hash_,
        },
    )
    counts = dict.fromkeys(COUNTS, 0)
    # The memories first, without their claims: a claim of the same response
    # may be scoped to one of them (``memory:<local_id>``), and the claims of
    # a memory are linked once the claims stand (``add_claims``).
    held: list[tuple[Mapping, Memory]] = []
    for item in response["memories"]:
        memory = _write_memory(trip, revision, item, writer, counts)
        writer.local.declare("memory", item["local_id"], refs.memory_ref(memory))
        held.append((item, memory))
    for item in response["claims"]:
        _write_claim(trip, revision, item, writer, counts)
    for item, memory in held:
        claims = [_claim_of(trip, revision, writer.canonical(ref), at) for ref, at in _cited(item)]
        services.add_claims(trip, memory, *claims, expected_revision=revision.number)
    for index, item in enumerate(response["requests"]):
        stored = services.create_request(
            trip,
            item,
            producer=PRODUCER,
            local=writer.local,
            original_text=writer.original,
            expected_revision=revision.number,
            path=f"$.requests[{index}]",
        )
        writer.local.declare("request", item["local_id"], services.ref_of(stored))
        counts["requests"] += 1
    return Extraction.objects.create(
        trip=trip,
        revision=revision,
        status=APPLIED,
        input_hash=hash_,
        answer_refs=covered.refs,
        model_call_ids=[str(call) for call in model_call_ids],
        model_id=model_id,
        prompt_version=prompt_version,
        config_version=config_version,
        counts=counts,
        action=_canonical_action(response["action"], writer),
        fallback_actions=[_canonical_action(item, writer) for item in response["fallback_actions"]],
    )


def _write_claim(trip, revision, item: Mapping, writer: _Writer, counts: dict) -> None:
    """One claim of the response, as the store holds it: a claim that repeats
    a stored selection -- the same subject, scope, predicate and value -- is
    not stored again; its local ID names the claim that is there, and the run
    counts it. When the sources differ, the stored claim is enriched with the
    evidence of the answers it did not cite yet -- one fact, one claim, more
    evidence. A claim that contradicts a claim in force does not erase it: it
    is written as its correcting claim (``knowledge.services.record_claim``
    with ``supersedes``). What is in force decides which claim that is: a
    claim another corrects is neither the one a repeat is counted against nor
    the one a correction replaces -- the repeat and the supersedes follow the
    link to the claim that stands, so a correction back to an earlier value
    corrects the claim in force, and never enriches the one it stands
    behind."""
    subject = writer.canonical(item["subject_ref"])
    scope = writer.canonical(item["scope_ref"])
    sources = [writer.canonical(ref) for ref in item["source_refs"]]
    held = services.claims_of_subject(
        trip, subject_ref=subject, scope_ref=scope, predicate=item["predicate"]
    )
    superseded = {claim.supersedes_id for claim in held if claim.supersedes_id is not None}
    in_force = [claim for claim in held if claim.pk not in superseded]
    same = next(
        (claim for claim in in_force if services._same_value(item["value"], claim.value)),
        None,
    )
    if same is not None:
        _enrich(trip, revision, same, sources, writer)
        writer.local.declare("claim", item["local_id"], refs.claim_ref(same))
        counts["claims_duplicate"] += 1
        return
    contradicted = next(
        (
            claim
            for claim in reversed(in_force)
            if not services._same_value(item["value"], claim.value)
        ),
        None,
    )
    claim = services.record_claim(
        trip,
        subject_ref=subject,
        scope_ref=scope,
        predicate=item["predicate"],
        value=item["value"],
        certainty=item["certainty"],
        source_refs=sources,
        provenance_value=writer.provenance_value,
        excerpt=item.get("exact_excerpt") or None,
        original_text=writer.original,
        supersedes=contradicted,
        expected_revision=revision.number,
    )
    writer.local.declare("claim", item["local_id"], refs.claim_ref(claim))
    counts["claims"] += 1


def _enrich(trip, revision, stored: Claim, sources: list[str], writer: _Writer) -> None:
    """The evidence of the answers a stored claim did not cite yet is added to
    it: the fact stands once, and the answers that said it again stand behind
    it. Nothing is written for a source the claim already cites."""
    for text in sources:
        ref = Ref.parse(text)
        if ref.kind != "answer" or text in set(stored.source_refs):
            continue
        original = writer.original(ref)
        if not isinstance(original, str) or not original:
            continue
        services.append_evidence(
            trip,
            source_ref=ref,
            target_ref=refs.claim_ref(stored),
            provenance_value=writer.provenance_value,
            original_text=original,
            expected_revision=revision.number,
        )


def _write_memory(trip, revision, item: Mapping, writer: _Writer, counts: dict) -> Memory:
    """One memory of the response, without its claims: created through
    ``knowledge.services`` when ``existing_ref`` is none, extended through it
    when one is given -- the answers, claims and photos it held stay, and
    what the answer added is joined to them. The claims are linked later
    (``_write``), once the claims of the response stand."""
    answers = [writer.canonical(ref) for ref in item["original_answer_refs"]]
    topics = [writer.canonical(ref) for ref in item["topic_refs"]]
    events = [writer.canonical(ref) for ref in item["event_asset_ids"]]
    contexts = [writer.canonical(ref) for ref in item["context_asset_ids"]]
    existing = item["existing_ref"]
    if existing is None:
        memory = services.record_memory(
            trip,
            summary=item["summary"],
            answer_refs=answers,
            claims=[],
            topic_refs=topics,
            event_asset_ids=events,
            context_asset_ids=contexts,
            visual_constraints=list(item["visual_constraints"]),
            priority=item["priority"],
            provenance_value=writer.provenance_value,
            original_text=writer.original,
            expected_revision=revision.number,
        )
        counts["memories_created"] += 1
        return memory
    memory = services.merge_memory(
        trip,
        _memory_of(trip, revision, writer.canonical(existing), "$.memories"),
        answer_refs=answers,
        claims=[],
        topic_refs=topics,
        event_asset_ids=events,
        context_asset_ids=contexts,
        summary=item["summary"],
        priority=item["priority"],
        visual_constraints=list(item["visual_constraints"]),
        provenance_value=writer.provenance_value,
        original_text=writer.original,
        expected_revision=revision.number,
    )
    counts["memories_updated"] += 1
    return memory


def _cited(item: Mapping) -> Iterator[tuple[str, str]]:
    """The claims a memory names, with the place a refusal of one names."""
    for position, ref in enumerate(item["claim_refs"]):
        yield ref, f"$.memories.claim_refs[{position}]"


def _canonical_action(action: Mapping, writer: _Writer) -> dict:
    """The action as it is stored: its references to memories of the same
    response are the canonical ones, now that the memories stand."""
    stored = dict(action)
    for name in ("target_ref", "parent_memory_ref"):
        if stored.get(name) is not None:
            stored[name] = writer.canonical(stored[name])
    return stored


def _claim_of(trip, revision, text: str, at: str) -> Claim:
    """The claim a reference of this response names: resolved against the
    trip, never guessed. The validator proved it before the call was paid
    for; a reference that does not resolve now is refused as the store
    refuses it -- 422, never asked again -- not raised as a mistake."""
    outcome = resolve(trip.id, Ref.parse(text), revision=revision.number)
    record = outcome.record if outcome.ok else None
    if record is None or outcome.ref.kind != "claim":
        raise refusal(
            [
                Problem(
                    at, "ref", f"{text} is not a claim of this trip at revision {revision.number}"
                )
            ]
        )
    return record


def _memory_of(trip, revision, text: str, at: str) -> Memory:
    """The memory a reference of this response names, as ``_claim_of`` reads
    a claim."""
    outcome = resolve(trip.id, Ref.parse(text), revision=revision.number)
    record = outcome.record if outcome.ok else None
    if record is None or outcome.ref.kind != "memory":
        raise refusal(
            [
                Problem(
                    at, "ref", f"{text} is not a memory of this trip at revision {revision.number}"
                )
            ]
        )
    return record


def record_failure(
    trip,
    *,
    model_id: str,
    prompt_version: str,
    config_version: str,
    failure: Mapping[str, Any],
    input_hash: str | None = None,
    model_call_ids: Sequence = (),
    expected_revision: int | None = None,
) -> Extraction:
    """Keep why one run failed, in the revision in force. A failure is a row
    of its own and never touches an applied extraction. What was sent is kept
    when something was sent; None means nothing was."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return Extraction.objects.create(
            trip=trip,
            revision=revision,
            status=FAILED,
            input_hash=input_hash or "",
            answer_refs=[],
            model_call_ids=[str(call) for call in model_call_ids],
            model_id=model_id,
            prompt_version=prompt_version,
            config_version=config_version,
            counts=dict.fromkeys(COUNTS, 0),
            action=None,
            fallback_actions=[],
            failure=dict(failure),
        )


# --- What a page shows ---------------------------------------------------------------


def extraction_state(trip) -> dict[str, Any]:
    """Where the extractions of the trip stand, read from the stores: how
    many answers of the last boundary wait for an extraction, how many wait
    behind a failed one, the state of the last run, and the newest job of
    the operation -- ended or waiting, with what the person can do about it.

    What waits is what the newest boundary named, and no applied extraction
    lists: an answer given after the last boundary is not counted until a
    later boundary names it. The name of a boundary is the
    payload of the newest job of the operation, one row read once. A trip
    whose boundary asked for no job yet is read from the store alone: every
    uncovered answer waits, as it did before the
    job of the operation existed. Answers wait behind a failure only while
    the failed run is the newest thing that happened and no attempt is
    scheduled: a retry the runner has put on the clock keeps them merely
    waiting, and a run that applied after the failure leaves nothing waiting
    behind it."""
    applied = list(
        Extraction.objects.filter(trip_id=trip.id, status=APPLIED).order_by("created_at", "pk")
    )
    covered = {ref for row in applied for ref in row.answer_refs}
    # The newest job of the operation: one row read once through the jobs'
    # service, for what the page shows of it and for the answers its
    # boundary named.
    newest = newest_of(trip, OPERATION)
    if newest is not None and isinstance(newest["payload"], Mapping):
        # The payload of the boundary's job narrows the state to what the
        # boundary named: a boundary that names nothing waits nothing.
        named = newest["payload"].get("answers")
        named_refs = [
            item["ref"]
            for item in (named if isinstance(named, list) else [])
            if isinstance(item, dict) and isinstance(item.get("ref"), str)
        ]
    else:
        # No job of the operation for the trip: nothing of a boundary was
        # asked for, and every uncovered answer waits.
        named_refs = [
            f"answer:{answer_id}"
            for answer_id in Answer.objects.filter(trip_id=trip.id)
            .order_by("created_at", "id")
            .values_list("id", flat=True)
        ]
    waiting = [ref for ref in named_refs if ref not in covered]
    last = (
        Extraction.objects.select_related("revision")
        .filter(trip_id=trip.id)
        .order_by("-created_at", "-pk")
        .first()
    )
    newest_applied = applied[-1] if applied else None
    scheduled = newest is not None and newest["retry_after"] is not None
    failed = (
        len(waiting)
        if last is not None
        and last.status == FAILED
        and not scheduled
        and (newest_applied is None or last.created_at > newest_applied.created_at)
        else 0
    )
    return {
        "pending": len(waiting),
        "failed": failed,
        "last": None
        if last is None
        else {
            "extraction_id": str(last.id),
            "status": last.status,
            "made_in_revision": last.revision.number,
            "covered": len(last.answer_refs),
            "failure": None
            if last.failure is None
            else {"code": last.failure.get("code"), "message": last.failure.get("message")},
        },
        "job": None
        if newest is None
        else {
            "id": newest["id"],
            "status": newest["status"],
            "retryable": newest["retryable"],
            "retry_after": newest["retry_after"],
            "reason": newest["reason"],
        },
    }


def applied_extractions(trip):
    """The applied extractions of the trip, oldest first: the actions a
    dispatcher reads the proposals from (PR-14). A read of the rows and
    nothing else -- the dispatcher asks its own records which of them it has
    taken already."""
    return Extraction.objects.filter(trip_id=trip.id, status=APPLIED).order_by("created_at", "pk")


__all__ = [
    "APPLIED",
    "BUDGET_SETTING",
    "COUNTS",
    "DB_REF_KEYS",
    "FAILED",
    "MODEL_SETTING",
    "OFFERED_TYPES",
    "OPERATION",
    "PRODUCER",
    "PROMPT_VERSION",
    "SCHEMA",
    "Applied",
    "Chunk",
    "Entry",
    "Read",
    "Shown",
    "Split",
    "Versions",
    "applied_extractions",
    "apply",
    "call_of",
    "chunks",
    "config_version",
    "configured_model",
    "constraints",
    "context_budget",
    "entry_of",
    "extraction_state",
    "find_applied",
    "find_refused",
    "input_hash",
    "offered",
    "offered_roles",
    "output_contract",
    "output_problems",
    "output_reserve",
    "pending",
    "read",
    "record_failure",
    "serialize",
    "shown_of",
    "system_prompt",
    "validate",
]
