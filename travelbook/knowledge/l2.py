"""The L2 role: what the photos of a trip are asked together, and what the
answer must satisfy.

Pure functions: nothing here reads or writes the database, the storage or a
provider. ``plan`` says how the corpus is given to the model -- whole, or in
chunks that each fit one call; ``build_prompt`` is what is sent for one call;
``output_problems`` says what is wrong with an answer before anything is
stored; ``Versions`` names the prompt and the configuration a grouping is made
under.

The system message is the two runtime prompts of the handoff, copied byte for
byte under ``contracts/prompts`` and read through ``contracts.loader.prompt``
-- the common part and the role, nothing added. Its SHA-256 is the
``prompt_version`` of every call. The user message is data: the context the
specification names for L2 (spec/03), serialized as one JSON object, with the
compact contract the answer has to satisfy. Rules for the model belong to the
prompts; the ``constraints`` the specification asks for as input are the
limits and switches the host itself enforces, as data.

The input is every accepted analysis of L1 with what L1 saw of it: the photo,
its description, its observations and its objects, each under its canonical
reference, oldest photo first. Nothing is ever cut to make it fit. When the
whole corpus does not fit one call it is split, oldest first and in order,
into chunks that each fit, and one more call of the same role reconciles
them: it is given the complete index -- every photo, and the topic
memberships the chunks proposed -- and its answer is the grouping that is
stored. The host makes no topic itself, to fill a gap or for any other
reason: a photo the model leaves out fails the grouping.

What this module decides is what the host accepts. Every photo of the corpus
is in at least one topic; a photo may be in several, and a topic may hold one.
An object a topic names lies in a photo of that topic. A relation links two
topics of the same answer, and its sources are photos or observations of the
corpus that lie in one of the two. A request asks for a component type a
grouping may ask for, names nothing outside what the call was shown, and
takes its material from its own scope. What a title, a summary or a relation
description may hold as characters is the rule of the records, said here as
well: the gateway runs the validators on the answer, so a broken answer is
refused before anything is written and before another call is paid for. What
a title or a summary means, and whether a place or an event in
them is invented, is not for the host to judge: that is left to the review
of a person (spec/05).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from django.conf import settings

from travelbook.catalog import registry
from travelbook.catalog.services import PAYLOAD_REFS
from travelbook.contracts.checks import envelope_problems, local_ids, members, named, unstorable
from travelbook.contracts.loader import (
    digest,
    payload_problems,
    prompt,
    roles,
    schema,
)
from travelbook.contracts.problems import Problem, Problems
from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.core.refs import Ref
from travelbook.gateway import runtime
from travelbook.gateway.interface import Prompt, Validator
from travelbook.knowledge import l1
from travelbook.trips.services import LANGUAGE_CODES

# The operation names the runtime prompt and the job; the schema is the
# contract the answer has to satisfy.
OPERATION = "l2"
SCHEMA = "l2"

# The component types a grouping may ask for: the visual types the catalog
# activates at L2 whose references L2 can ground (architecture review, 14.1).
# Not offered, each for a reason: V01, which the host made from each photo
# with its analysis; V05 and V08, which L2 is not activated for; V11, whose
# places and coordinates need a claim or allowed metadata, and L2 has neither
# (a place is not invented); I04, I05, I07 and I09, which cite a claim; I06,
# the palette, which code measures from the photo; and the text types -- a
# text from L2 could quote no answer, and the title of a topic is made from
# what L2 wrote by L5, or falls back to it (T01).
OFFERED_TYPES = ("V03", "V04", "V06", "V07", "V12")
# The header illustration of a topic, the visual group request of L2.
HEADER_TYPE = "V06"

# What selects a call for the gateway: the whole corpus, one chunk of it
# (``chunk:<n>/<k>``), or the call that reconciles the chunks.
CORPUS = "corpus"
RECONCILIATION = "reconciliation"

# The model L2 runs under, as configured; the gateway verifies it (spec/07).
MODEL_SETTING = "RUNWARE_MODEL_L2"
# How many estimated tokens one call of L2 may hold (spec/01: the whole corpus
# when it fits, chunks when it does not). The call holds the system message,
# the data message and the contract, and the answer is reserved
# OUTPUT_SETTING of the same budget.
BUDGET_SETTING = "L2_INPUT_TOKENS"
# How many estimated tokens the answer of one call is reserved before the
# input is planned. An estimate and not a provider limit; the measured numbers
# come with the live gate of PR-32.
OUTPUT_SETTING = "L2_OUTPUT_TOKENS"
# How many chunks the corpus may be split into, at most: a plan that needs
# more than this would be paid for call after call, so it fails with that
# reason instead (nothing is cut to make it fit).
CHUNKS_SETTING = "L2_MAX_CHUNKS"
# The estimate is not a count of tokens: a run of characters that are an
# ASCII letter or digit -- an identifier or a reference is one -- costs one
# token between two of its characters, and every other character one token of
# its own, which is the conservative side for the punctuation of JSON. It is
# not a proven upper bound (see ``estimate_tokens``).
ASCII_CHARS_PER_TOKEN = 2
_PLAIN = re.compile(r"[0-9A-Za-z]+")
# How many references a problem names; the rest is counted.
MAX_NAMED = 20


class DoesNotFit(ApiError):
    """The corpus cannot be given to L2 as it is: not whole, and not in
    chunks that each fit one call. Nothing is cut to make it fit -- the
    grouping fails with this reason, for whoever looks after the deployment."""

    def __init__(self, message: str):
        super().__init__("context_exceeded", message, UNPROCESSABLE, retryable=False)


# --- The system message and its version --------------------------------------


def system_prompt() -> str:
    """The common part and the role, each as copied: the whole system message."""
    return prompt("common")[0] + prompt(OPERATION)[0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# The SHA-256 of the UTF-8 bytes of the system message, which are the bytes of
# the two copied files one after the other.
PROMPT_VERSION = _sha256(system_prompt().encode("utf-8"))


def context_budget() -> int:
    """How many estimated tokens one call of L2 may hold in all: the system
    message, the data message, the contract and the reserve for the answer.
    The setting is the operator's estimate; when the dated snapshot of the
    gateway documents a smaller context for the model configured for L2, the
    documented one is what holds -- nothing is sent that the model is
    documented not to take (spec/07). The snapshot is candidate data, no
    measured limit, and the measured numbers come with the live gate of
    PR-32; where no snapshot is readable, the setting stands."""
    value = getattr(settings, BUDGET_SETTING, None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{BUDGET_SETTING} is a whole number of tokens, at least 1")
    documented = runtime.documented_context(OPERATION)
    if documented is not None and documented < value:
        return documented
    return value


def output_reserve() -> int:
    """How many estimated tokens the answer of one call is reserved (``OUTPUT_SETTING``)."""
    value = getattr(settings, OUTPUT_SETTING, None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{OUTPUT_SETTING} is a whole number of tokens, at least 1")
    return value


def max_chunks() -> int:
    """How many chunks the corpus of one grouping may be split into (``CHUNKS_SETTING``)."""
    value = getattr(settings, CHUNKS_SETTING, None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{CHUNKS_SETTING} is a whole number of chunks, at least 1")
    return value


def _room_for_data() -> int:
    """What is left of the budget of one call for the data message: the budget
    holds the system message, the data message and the contract, and the
    answer of the call is reserved ``OUTPUT_SETTING`` of it. ``DoesNotFit``
    when even the fixed parts alone are over the budget: nothing is then sent,
    whatever the photos."""
    room = context_budget() - estimate_tokens(system_prompt()) - output_reserve()
    if room < 1:
        raise DoesNotFit(
            "The instructions and the reserve for the answer alone exceed the context of "
            f"one call ({BUDGET_SETTING}, {OUTPUT_SETTING})."
        )
    return room


def config_version(model_id: str) -> str:
    """The version of everything else a grouping depends on: the contract it
    was validated against, the component registry, what a grouping may ask
    for, and the model. How the corpus is split is not part of it: the same
    input under the same versions is the same grouping, however it was sent."""
    document = {
        "model": model_id,
        "schema": digest(SCHEMA),
        "registry": registry.digest(),
        "offered": list(OFFERED_TYPES),
    }
    return _sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def configured_model() -> str:
    """The model configured for L2. ``ValueError`` when none is."""
    model = getattr(settings, MODEL_SETTING, "")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"no model is configured for L2 ({MODEL_SETTING})")
    return model.strip()


@dataclass(frozen=True, slots=True)
class Versions:
    """What a grouping is made under. An accepted grouping counts for a trip
    only under the versions in force: a new prompt, contract or model groups
    the photos again."""

    model_id: str
    prompt_version: str
    config_version: str

    @classmethod
    def current(cls, model_id: str | None = None) -> Versions:
        """The versions in force: the prompt as deployed, and the model given
        or the one configured."""
        model = configured_model() if model_id is None else model_id
        return cls(model, PROMPT_VERSION, config_version(model))


# --- The data message --------------------------------------------------------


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
def offered() -> list[dict[str, Any]]:
    """What a grouping may ask for: each type with its roles and its payload."""
    return [
        {
            "type": component_type,
            "roles": list(_entry(component_type).slot_roles),
            "payload": l1.compact(l1.payload_contract(component_type)),
        }
        for component_type in OFFERED_TYPES
    ]


@cache
def output_contract() -> dict[str, Any]:
    """The contract of an L2 output, compact, asking for what a grouping may
    ask for: the types and roles of a request are the offered ones."""
    compact = l1.compact(schema(SCHEMA))
    request = compact["properties"]["requests"]["items"]["properties"]
    request["type"] = {"enum": list(OFFERED_TYPES)}
    request["role"] = {"enum": list(offered_roles())}
    return compact


@cache
def limits() -> dict[str, int]:
    """The sizes the contract of L2 allows: as many topics, photos in a topic,
    objects in a topic, relations and requests; and photos in one collage."""
    top = schema(SCHEMA)["properties"]
    topic = top["topics"]["items"]["properties"]
    return {
        "max_topics": top["topics"]["maxItems"],
        "max_assets_per_topic": topic["asset_ids"]["maxItems"],
        "max_objects_per_topic": topic["object_ids"]["maxItems"],
        "max_relations": top["relations"]["maxItems"],
        "max_requests": top["requests"]["maxItems"],
        "max_assets_per_montage": l1.payload_contract(HEADER_TYPE)["properties"]["asset_ids"][
            "maxItems"
        ],
    }


@cache
def constraints() -> dict[str, Any]:
    """What the host enforces of an answer, as data: the switches and the
    sizes. Nothing here is a rule the prompts do not state."""
    return {
        "every_asset_in_at_least_one_topic": True,
        "overlap_allowed": True,
        "singleton_topic_allowed": True,
        "object_in_a_member_asset": True,
        "relation_between_two_topics_of_this_response": True,
        "relation_source_in_a_member_asset_of_either_topic": True,
        "request_scope_is_a_topic_of_this_response_or_an_asset": True,
        "request_names_photos_of_its_scope_only": True,
        **limits(),
    }


def photo(
    asset_ref: str, *, description: str, observations: Iterable[Mapping], objects: Iterable[Mapping]
) -> dict[str, Any]:
    """What L1 saw of one photo, as it is sent: the photo, its description,
    its observations and its objects under their references. Compact: no
    bounding box, which nothing in L2 uses (spec/01)."""
    return {
        "asset_id": asset_ref,
        "description": description,
        "observations": [
            {"id": seen["id"], "text": seen["text"], "certainty": seen["certainty"]}
            for seen in observations
        ],
        "objects": [
            {
                "id": found["id"],
                "label": found["label"],
                "attributes": list(found["attributes"]),
                "certainty": found["certainty"],
            }
            for found in objects
        ],
    }


def build_context(*, language: str, photos: Sequence[Mapping]) -> dict[str, Any]:
    """The context of one call, as spec/03 names the input of L2:
    ``{language, photos, allowed_component_types, constraints}`` -- the photos
    are the whole corpus or one chunk of it -- and the contract the answer has
    to satisfy."""
    _language(language)
    return {
        "language": language,
        "photos": [dict(entry) for entry in photos],
        "allowed_component_types": offered(),
        "constraints": constraints(),
        "output_schema": output_contract(),
    }


def build_reconciliation(*, language: str, index: Mapping[str, Any]) -> dict[str, Any]:
    """The context of the call that reconciles the chunks: the complete index
    of the corpus under ``reconciliation``, and what a grouping may ask for."""
    _language(language)
    return {
        "language": language,
        "reconciliation": dict(index),
        "allowed_component_types": offered(),
        "constraints": constraints(),
        "output_schema": output_contract(),
    }


def _language(language: str) -> None:
    if language not in LANGUAGE_CODES:
        raise ValueError(f"the language of a trip is one of: {', '.join(LANGUAGE_CODES)}")


def serialize(context: Mapping[str, Any]) -> str:
    """The context as one JSON object: the user message, and nothing else."""
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


# --- The size of a call, and how the corpus is given -------------------------


def estimate_tokens(text: str) -> int:
    """An estimate of the tokens of ``text``, and not a count of them: no
    tokenizer of a provider runs here. It is not a proven upper bound either:
    a tokenizer may spend more tokens than this on text it has never seen, and
    the measured numbers for the model in use come with the live gate of
    PR-32. A character that is not an ASCII letter or digit -- the punctuation
    and the whitespace of JSON among them, which tokenizers cut finely -- is
    taken to cost one token of its own, and a run of ASCII letters or digits
    -- an identifier or a reference is one -- one token between two of its
    characters, rounded up."""
    runs = _PLAIN.findall(text)
    plain = sum(len(run) for run in runs)
    return sum(-(-len(run) // ASCII_CHARS_PER_TOKEN) for run in runs) + len(text) - plain


@dataclass(frozen=True, slots=True)
class Plan:
    """How the corpus is given to L2: ``chunks`` holds the photos of each
    call, oldest first; one chunk is the whole corpus."""

    chunks: tuple[tuple[dict, ...], ...]

    @property
    def chunked(self) -> bool:
        return len(self.chunks) > 1


def plan(photos: Sequence[Mapping], *, language: str) -> Plan:
    """The whole corpus in one call when it fits the budget; otherwise chunks
    in the order of the photos, each as full as the budget allows, so that
    every photo is in exactly one chunk. The system message and the reserve
    for the answer are subtracted first: the budget of a call holds them too.

    ``DoesNotFit`` when nothing is sent: the instructions and the reserve for
    the answer alone over the budget, or a call that would hold only the
    system message and the contract, or the entry of one photo alone. Nothing
    is shortened or left out to fit."""
    room = _room_for_data()
    if estimate_tokens(serialize(build_context(language=language, photos=photos))) <= room:
        return Plan((tuple(dict(entry) for entry in photos),))
    room -= estimate_tokens(serialize(build_context(language=language, photos=[])))
    if room <= 0:
        raise DoesNotFit(
            "The instructions and the contract of L2 alone exceed the context of one call "
            f"({BUDGET_SETTING})."
        )
    chunks: list[tuple[dict, ...]] = []
    held: list[dict] = []
    used = 0
    for entry in photos:
        size = estimate_tokens(serialize(entry)) + 1
        if size > room:
            raise DoesNotFit(
                f"What L1 saw of {entry['asset_id']} alone exceeds the context of one call "
                f"({BUDGET_SETTING}); it is not shortened."
            )
        if held and used + size > room:
            chunks.append(tuple(held))
            held, used = [], 0
        held.append(dict(entry))
        used += size
    chunks.append(tuple(held))
    return Plan(tuple(chunks))


def index_of(chunks: Sequence[Sequence[Mapping]], outputs: Sequence[Mapping]) -> dict[str, Any]:
    """The complete index of a corpus that was given in chunks: every photo of
    the corpus, and for each chunk the topics it proposed with their members,
    its relations and its requests. A topic of a chunk is named
    ``topic:c<N>_<local id>``: the number of its chunk keeps the local IDs of
    the chunks apart. Nothing of the index is made by the host: it is what the
    chunks answered."""
    return {
        "asset_ids": [entry["asset_id"] for chunk in chunks for entry in chunk],
        "chunks": [_indexed(number, output) for number, output in enumerate(outputs, start=1)],
    }


def _indexed(number: int, output: Mapping) -> dict[str, Any]:
    scoped = {
        f"topic:{item['local_id']}": f"topic:c{number}_{item['local_id']}"
        for item in output["topics"]
    }
    kept = ("type", "role", "scope_ref", "subject_ref", "source_refs", "payload", "description")
    return {
        "topics": [
            {
                "id": scoped[f"topic:{item['local_id']}"],
                "title": item["title"],
                "summary": item["summary"],
                "asset_ids": list(item["asset_ids"]),
                "object_ids": list(item["object_ids"]),
            }
            for item in output["topics"]
        ],
        "relations": [_replaced(item, scoped) for item in output["relations"]],
        "requests": [
            _replaced({name: item[name] for name in kept if name in item}, scoped)
            for item in output["requests"]
        ],
    }


def _replaced(node: object, aliases: Mapping[str, str]) -> object:
    """``node`` with every reference the aliases name replaced. Nothing else
    changes."""
    if isinstance(node, dict):
        return {key: _replaced(value, aliases) for key, value in node.items()}
    if isinstance(node, list):
        return [_replaced(item, aliases) for item in node]
    if isinstance(node, str) and node in aliases:
        return aliases[node]
    return node


@dataclass(frozen=True, slots=True)
class Shown:
    """What one call of L2 was shown: the photos, and for each observation
    and each object of them the photo it was seen in or lies in. A reference
    the call was not shown is refused: the model can name nothing else."""

    assets: tuple[str, ...]
    observations: Mapping[str, str]
    objects: Mapping[str, str]
    # The same photos as a set beside the tuple: the tuple is what was sent,
    # in order; whether a photo was shown is asked of the set, not of the
    # tuple, which a corpus of 200 would make a scan.
    asset_set: frozenset[str] = field(init=False, default=frozenset())

    def __post_init__(self) -> None:
        object.__setattr__(self, "asset_set", frozenset(self.assets))

    def photo_of(self, ref: Ref) -> str | None:
        """The photo a reference names, or the one it lies in; None for a
        reference that is not a photo, an observation or an object shown."""
        if ref.kind == "asset":
            return str(ref) if str(ref) in self.asset_set else None
        return self.observations.get(str(ref)) or self.objects.get(str(ref))


def shown_of(photos: Sequence[Mapping]) -> Shown:
    """What a call that gets these photos is shown."""
    return Shown(
        tuple(entry["asset_id"] for entry in photos),
        {seen["id"]: entry["asset_id"] for entry in photos for seen in entry["observations"]},
        {found["id"]: entry["asset_id"] for entry in photos for found in entry["objects"]},
    )


def shown_of_index(photos: Sequence[Mapping], index: Mapping[str, Any]) -> Shown:
    """What the call that reconciles the chunks is shown: every photo; the
    observations the chunks cited; the objects their topics named."""
    whole = shown_of(photos)
    observations: dict[str, str] = {}
    objects: dict[str, str] = {}
    for chunk in index["chunks"]:
        for topic in chunk["topics"]:
            for ref in topic["object_ids"]:
                if ref in whole.objects:
                    objects[ref] = whole.objects[ref]
        for item in (*chunk["relations"], *chunk["requests"]):
            for ref in item["source_refs"]:
                if ref in whole.observations:
                    observations[ref] = whole.observations[ref]
    return Shown(whole.assets, observations, objects)


@dataclass(frozen=True, slots=True)
class Call:
    """One call of L2: what selects it, the data message, and what the call is
    shown -- which is what its answer may name."""

    selector: str
    context: dict[str, Any]
    shown: Shown


def call_of(language: str, photos: Sequence[Mapping], *, selector: str) -> Call:
    """A call that gets these photos: the whole corpus, or one chunk of it."""
    if not photos:
        raise ValueError("a call of L2 is shown at least one photo")
    return Call(selector, build_context(language=language, photos=photos), shown_of(photos))


# Why the call that reconciles the chunks is refused when their complete
# index does not fit one call beside the system message and the reserve.
INDEX_TOO_LARGE = (
    "The complete index of the topics of the chunks exceeds the context of one call "
    f"({BUDGET_SETTING}); the corpus is not grouped in parts of it."
)


def index_room(index: Mapping[str, Any], *, language: str) -> int:
    """What is left of the budget of one call once the complete index of the
    chunks answered so far is put beside the system message and the reserve
    for the answer. The job asks after every chunk: an index that is already
    over the budget stops the job before the next chunk is paid for."""
    return _room_for_data() - estimate_tokens(
        serialize(build_reconciliation(language=language, index=index))
    )


def reconciliation_of(language: str, photos: Sequence[Mapping], index: Mapping[str, Any]) -> Call:
    """The call that reconciles the chunks. ``DoesNotFit`` when the complete
    index does not fit one call -- the budget of a call holds the system
    message and the reserve for the answer as well --: the corpus is then not
    grouped at all."""
    context = build_reconciliation(language=language, index=index)
    if index_room(index, language=language) < 0:
        raise DoesNotFit(INDEX_TOO_LARGE)
    return Call(RECONCILIATION, context, shown_of_index(photos, index))


def build_prompt(call: Call) -> Prompt:
    """What is sent for one call: the system message and the context as data.
    No image: L2 reads what L1 saw."""
    return Prompt(
        operation=OPERATION,
        prompt_version=PROMPT_VERSION,
        system=system_prompt(),
        user=serialize(call.context),
        selector=call.selector,
    )


def snapshot_hash(photos: Sequence[Mapping], *, language: str) -> str:
    """SHA-256 of the input of a grouping: what L1 saw of every active photo,
    oldest first, and the language -- the order of the members of one photo
    included. What identifies a grouping together with its versions: the same
    photos with the same analyses are the same input, whatever their order in
    the database."""
    document = {"language": language, "photos": [dict(entry) for entry in photos]}
    return _sha256(
        json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )


# --- What the host accepts ---------------------------------------------------


def _rows(value: object) -> enumerate:
    return enumerate(value) if isinstance(value, list) else enumerate(())


def _read(text: object) -> Ref | None:
    try:
        return Ref.parse(text)
    except ValueError:
        return None  # written wrongly: the envelope says so


def _grounded(
    text: object, at: str, shown: Shown, declared: set[str], problems: Problems
) -> Ref | None:
    """A reference in a request is a photo, an observation or an object the
    call was shown, or a topic the same answer declares."""
    ref = _read(text)
    if ref is None:
        return None
    if ref.kind == "topic":
        if ref.id not in declared:
            problems.add(at, "ref", f"{ref} is not a topic this answer declares")
        return ref
    if shown.photo_of(ref) is None:
        problems.add(at, "ref", f"{ref} is not a photo, an observation or an object shown to L2")
    return ref


def _scope(
    text: object,
    at: str,
    shown: Shown,
    declared: set[str],
    holds: Mapping[str, frozenset[str]],
    problems: Problems,
) -> tuple[frozenset[str], str] | None:
    """The photos a request takes its material from: those of the topic it is
    scoped to, or the one photo."""
    ref = _read(text)
    if ref is None:
        return None
    if ref.kind == "topic":
        if ref.id not in declared:
            problems.add(at, "ref", f"{ref} is not a topic this answer declares")
            return None
        return holds.get(ref.id, frozenset()), str(ref)
    if str(ref) in shown.asset_set:
        return frozenset({str(ref)}), str(ref)
    problems.add(at, "scope", f"{ref} is not a topic this answer declares nor a photo shown to L2")
    return None


def _topics(
    response: Mapping, shown: Shown, problems: Problems
) -> tuple[dict[str, frozenset[str]], set[str]]:
    """Checks each topic, and gives what each declared topic holds: its photos
    by local ID, and the local IDs the answer declares."""
    declared = {found.token for found in local_ids(response) if found.kind == "topic"}
    holds: dict[str, frozenset[str]] = {}
    for index, item in _rows(response.get("topics")):
        if not isinstance(item, dict):
            continue
        where = f"$.topics[{index}]"
        # What a record refuses about its texts, said by the validators of the
        # answer: the contract bounds and requires a title and a summary (the
        # envelope says so), and nothing that cannot be stored goes in one.
        if character := unstorable(item.get("title")):
            problems.add(
                f"{where}.title",
                "text",
                f"title holds {named(character)}, a character that cannot be stored",
            )
        if character := unstorable(item.get("summary")):
            problems.add(
                f"{where}.summary",
                "text",
                f"summary holds {named(character)}, a character that cannot be stored",
            )
        photos = set()
        for number, text in enumerate(item.get("asset_ids") or []):
            ref = _read(text)
            if ref is None:
                continue
            photos.add(str(ref))
            if shown.photo_of(ref) is None:
                problems.add(
                    f"{where}.asset_ids[{number}]", "ref", f"{ref} is not a photo shown to L2"
                )
        token = item.get("local_id")
        if isinstance(token, str) and token in declared:
            holds[token] = frozenset(photos)
        for number, text in enumerate(item.get("object_ids") or []):
            ref = _read(text)
            if ref is None:
                continue
            at = f"{where}.object_ids[{number}]"
            lying = shown.objects.get(str(ref))
            if lying is None:
                problems.add(at, "ref", f"{ref} is not an object shown to L2")
            elif lying not in photos:
                problems.add(
                    at, "object", f"{ref} lies in {lying}, which is not a photo of this topic"
                )
    return holds, declared


def _coverage(shown: Shown, holds: Mapping[str, frozenset[str]], problems: Problems) -> None:
    """Every photo of the corpus is in at least one topic."""
    union: set[str] = set()
    for photos in holds.values():
        union.update(photos)
    missing = [asset for asset in shown.assets if asset not in union]
    if missing:
        named = ", ".join(missing[:MAX_NAMED])
        more = f", … ({len(missing)} in all)" if len(missing) > MAX_NAMED else ""
        problems.add(
            "$.topics",
            "coverage",
            f"photos of the corpus that are in no topic ({len(missing)} of "
            f"{len(shown.assets)}): {named}{more}",
        )


def _endpoint(text: object, at: str, declared: set[str], problems: Problems) -> str | None:
    ref = _read(text)
    if ref is None:
        return None
    if ref.kind != "topic" or ref.id not in declared:
        problems.add(at, "ref", f"{ref} is not a topic this answer declares")
        return None
    return ref.id


def _relations(
    response: Mapping,
    shown: Shown,
    declared: set[str],
    holds: Mapping[str, frozenset[str]],
    problems: Problems,
) -> None:
    """A relation links two different topics of the answer, and each of its
    sources is a photo or an observation shown to L2 that lies in one of the
    two."""
    for index, item in _rows(response.get("relations")):
        if not isinstance(item, dict):
            continue
        where = f"$.relations[{index}]"
        # The same storage rule the record of the relation applies.
        if character := unstorable(item.get("description")):
            problems.add(
                f"{where}.description",
                "text",
                f"description holds {named(character)}, a character that cannot be stored",
            )
        left = _endpoint(item.get("left_ref"), f"{where}.left_ref", declared, problems)
        right = _endpoint(item.get("right_ref"), f"{where}.right_ref", declared, problems)
        if left is None or right is None:
            continue
        if left == right:
            problems.add(f"{where}.right_ref", "ref", "a relation links two different topics")
        scope = holds[left] | holds[right]
        for number, text in enumerate(item.get("source_refs") or []):
            ref = _read(text)
            if ref is None:
                continue
            at = f"{where}.source_refs[{number}]"
            # Evidence is a photo or an observation (spec/02): an object, a
            # claim or an answer is nothing a relation of L2 can rest on, and
            # an answer L2 was never shown at all.
            photo = shown.photo_of(ref) if ref.kind in ("asset", "observation") else None
            if photo is None:
                problems.add(at, "ref", f"{ref} is not a photo or an observation shown to L2")
            elif photo not in scope:
                problems.add(
                    at,
                    "scope",
                    f"{ref} is in {photo}, which is not a photo of either topic the relation links",
                )


def _request_problems(
    item: Mapping,
    where: str,
    shown: Shown,
    declared: set[str],
    holds: Mapping[str, frozenset[str]],
    problems: Problems,
) -> None:
    component_type = item.get("type")
    if component_type not in OFFERED_TYPES:
        problems.add(
            f"{where}.type",
            "type",
            f"{component_type!r} is not a component type a grouping may ask for; "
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
    # The one rule of a storable text (``unstorable``) for what the request
    # itself says: the gateway runs the validators on the answer, and what
    # cannot be stored is named before anything is written.
    if character := unstorable(item.get("description")):
        problems.add(
            f"{where}.description",
            "text",
            f"description holds {named(character)}, a character that cannot be stored",
        )
    constraints = item.get("visual_constraints")
    for index, constraint in enumerate(constraints if isinstance(constraints, list) else []):
        if character := unstorable(constraint):
            problems.add(
                f"{where}.visual_constraints[{index}]",
                "text",
                f"visual constraint holds {named(character)}, a character that cannot be stored",
            )

    scope = _scope(item.get("scope_ref"), f"{where}.scope_ref", shown, declared, holds, problems)
    # Every photo the request names, and where it names it.
    named_photos: list[tuple[str, str]] = []
    subject = _grounded(item.get("subject_ref"), f"{where}.subject_ref", shown, declared, problems)
    if subject is not None and (photo := shown.photo_of(subject)) is not None:
        named_photos.append((photo, f"{where}.subject_ref"))
    sources = item.get("source_refs")
    for index, source in enumerate(sources if isinstance(sources, list) else []):
        at = f"{where}.source_refs[{index}]"
        ref = _grounded(source, at, shown, declared, problems)
        if ref is not None and (photo := shown.photo_of(ref)) is not None:
            named_photos.append((photo, at))
    payload = item.get("payload")
    if isinstance(payload, dict):
        for key, value, at, _container, _draft in members(payload, f"{where}.payload"):
            # ... and for every string of the payload, a reference among them.
            listed = value if isinstance(value, list) else [value]
            for number, text in enumerate(listed):
                if character := unstorable(text):
                    place = f"{at}[{number}]" if isinstance(value, list) else at
                    problems.add(
                        place,
                        "text",
                        f"{key} holds {named(character)}, a character that cannot be stored",
                    )
            if key not in PAYLOAD_REFS or value is None:
                continue
            for number, text in enumerate(listed):
                place = f"{at}[{number}]" if isinstance(value, list) else at
                ref = _grounded(text, place, shown, declared, problems)
                if ref is not None and (photo := shown.photo_of(ref)) is not None:
                    named_photos.append((photo, place))
    if scope is not None:
        photos_of_scope, name = scope
        for photo, at in named_photos:
            if photo not in photos_of_scope:
                problems.add(
                    at, "scope", f"{photo} is named by the request but is not a photo of {name}"
                )
    if component_type == HEADER_TYPE and isinstance(payload, dict):
        # The header illustration is for the topic it is scoped to.
        scoped = _read(item.get("scope_ref"))
        if (
            scoped is not None
            and scoped.kind == "topic"
            and payload.get("topic_ref") != str(scoped)
        ):
            problems.add(
                f"{where}.payload.topic_ref",
                "scope",
                "the header illustration of a topic names that topic (scope_ref)",
            )


def output_problems(response: object, *, shown: Shown) -> list[Problem]:
    """What is wrong with an output of L2 for the corpus ``shown`` was shown,
    from the output alone: everything the envelope checks (the contract, local
    IDs, references), and the rules of L2 that need nothing but what the call
    was shown. Whether the topics may be written -- the trip, its revision, an
    earlier grouping -- is the work of the service that writes them."""
    if not isinstance(response, dict):
        return [Problem("$", "not_json", "The output is not one JSON object.")]
    problems = Problems()
    problems.extend(envelope_problems(SCHEMA, response))
    holds, declared = _topics(response, shown, problems)
    _coverage(shown, holds, problems)
    _relations(response, shown, declared, holds, problems)
    for index, item in _rows(response.get("requests")):
        if isinstance(item, dict):
            _request_problems(item, f"$.requests[{index}]", shown, declared, holds, problems)
    return problems.items


def validator(shown: Shown) -> Validator:
    """``output_problems`` for one call, as the gateway is given it."""

    def validate(response: Mapping[str, Any]) -> Iterable[Problem]:
        return output_problems(response, shown=shown)

    return validate


__all__ = [
    "ASCII_CHARS_PER_TOKEN",
    "BUDGET_SETTING",
    "CHUNKS_SETTING",
    "CORPUS",
    "HEADER_TYPE",
    "INDEX_TOO_LARGE",
    "MODEL_SETTING",
    "OFFERED_TYPES",
    "OPERATION",
    "OUTPUT_SETTING",
    "PROMPT_VERSION",
    "RECONCILIATION",
    "SCHEMA",
    "Call",
    "DoesNotFit",
    "Plan",
    "Shown",
    "Versions",
    "build_context",
    "build_prompt",
    "build_reconciliation",
    "call_of",
    "config_version",
    "configured_model",
    "constraints",
    "context_budget",
    "estimate_tokens",
    "index_of",
    "index_room",
    "limits",
    "max_chunks",
    "offered",
    "offered_roles",
    "output_contract",
    "output_problems",
    "output_reserve",
    "photo",
    "plan",
    "reconciliation_of",
    "serialize",
    "shown_of",
    "shown_of_index",
    "snapshot_hash",
    "system_prompt",
    "validator",
]
