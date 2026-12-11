"""The L3 role: the plan of the interview of a trip, and what the answer must
satisfy.

Pure functions: nothing here reads or writes the database, the storage or a
provider. ``Input`` is the typed input of one call, built as spec/03 names it,
and ``Input.context`` is what is sent; ``shown_of`` says what a call was shown
and therefore what its answer may name; ``output_problems`` says what is
wrong with an answer before anything is stored; ``Versions`` names the prompt
and the configuration a plan is made under.

The system message is the two runtime prompts under ``contracts/prompts``,
read through ``contracts.loader.prompt`` -- the common part and the role.
The handoff's prompt files are kept byte for byte; the role of L3 travels
as version 2 (``l3_v2.md``): ``l3.md`` whole, with the two rules the host
enforces stated at its end -- a versioned prompt is never edited in place,
and the earlier version stays under its own name and its own hash. The
SHA-256 of the two files is the ``prompt_version`` of every call. The user
message is data: the context the
specification names for L3, serialized as one JSON object, with the compact
contract the answer has to satisfy. A description, an observation or a claim
in it is the evidence of the trip, as text; nothing of it is an instruction,
and nothing of it reaches the system message. A trip whose input does not
fit one call is compacted, rung by rung, until it fits -- or refused before
the call. A rung cuts text and drops whole items; an identifier is never
rewritten, and what was dropped the answer may not cite, for what a call
was shown is what was sent to it.

The answer of the model is untrusted data. It is read as one JSON object and
nothing else, it is checked against the contract of the project first (strict
-- no key the contract does not name), and then this module proves what code
can prove, each problem with the place in the answer and a stable code:

* four steps in every funnel, the stages 1 to 4 each once (``stage``);
* local IDs unique in the answer, option IDs and variant IDs unique inside a
  funnel (``duplicate_option_id``, ``duplicate_variant_id``), and
  ``trip_context`` reserved (``reserved_local_id``); a local ID that reads as
  another spelling of itself -- a UUID written upper-case or unhyphenated --
  is refused (``local_id``), for the orders name a funnel by the id it was
  given;
* the scope exists and belongs to the trip: a topic of the grouping in force,
  a memory of the trip, or the one reserved trip scope, once, and only from
  the plan of the whole trip (``ref``, ``scope``, ``duplicate_scope``);
* guards: exactly one default variant per stage, a variant without a guard
  (``default_missing``, ``default_twice``); every other variant guards on
  options of strictly earlier stages of the same funnel (``guard``); two
  variants of one stage never guard on the same set of options -- ambiguity
  is refused, no priority is picked (``ambiguous_guard``); ``next_stage`` is a
  later stage or null, so no loop and no step back (``next_stage``);
* the photos a variant shows are real, active photos of the trip -- an
  unknown, a removed or a generated ID is refused -- and inside a topic, photos
  of that topic (``photo``, ``scope``); stage 3 of a visual funnel is of kind
  ``photo`` with at least one real photo, or ``not_applicable``; a
  context-only frame is of kind ``photo`` and shows the real photos it is
  built on (``kind``, ``photo``);
* an option with the status ``unknown``, ``not_tried``, ``declined`` or
  ``none`` carries no claim draft and no request draft (``draft``); an
  option of a variant that shows photos carries no claim draft and no
  request draft either -- the choice there is the photo (``draft``, N11);
* ``claim:option<N>`` names a claim draft of the same option, zero-based and
  in range, wherever in a draft it is written -- its subject and every
  member of its payload (``placeholder``); a text draft cites existing
  evidence only (``source``);
* a request draft asks for a type the call was allowed (``type``), under a
  role that type has, with a payload that passes the payload contract;
* every displayed funnel stands in exactly one of the two orders, and the
  trip context in neither (``order``, ``ref``, ``duplicate``); a plan that
  displays no funnel is refused (``empty_plan``): it would ask nothing;
* the active list fits the budget that remains: four steps for each visual
  funnel and for the trip context (``budget_exceeded``), and no more
  displayed funnels active than the plan may hold (``too_many_funnels``).
  The backlog may hold more than the budget admits. The model orders; the
  code refuses a list that does not fit. It never cuts one and never
  reorders one.

Whether the references of a draft exist in the trip is checked against the
database by the service that writes the plan (``interview.planning``), as
every check is made again there.

What no code can prove is not checked and no heuristic stands in for it:
whether the cue of a stage 4 is grounded in a photo or in what the person
chose, whether a question assumes an event nobody confirmed, whether a
question demands a memory or presumes a feeling, whether two funnels ask the
same thing. Those are left to a person (spec/05). Nothing here reads a text
to decide what it means.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from django.conf import settings

from travelbook.catalog import registry
from travelbook.contracts.checks import REF_KEYS, envelope_problems, members
from travelbook.contracts.loader import digest, payload_problems, prompt, roles, schema
from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.contracts.problems import Problem, Problems
from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.core.refs import TRIP_CONTEXT, Ref
from travelbook.gateway.interface import Prompt, Validator
from travelbook.interview.models import SCOPE_KINDS, STAGES
from travelbook.knowledge import l1, services
from travelbook.trips.services import LANGUAGE_CODES

# The operation names the runtime prompt and the job; the schema is the
# contract the answer has to satisfy. ``l3_targeted`` is the operation of the
# branch of PR-14: it answers under the same contract, and nothing here runs
# it yet.
OPERATION = "l3"
TARGETED_OPERATION = "l3_targeted"
SCHEMA = "l3"

# The component types a plan may draft: those the catalog activates at L3
# (I01, I02, I03, T05), the visuals activated for L1-L4 whose material is a
# photo or an object the trip holds (V03, V12), and the infographics whose
# numbers are claims a chosen option drafts (I04, I07, I09). Not offered, each
# for a reason: V01, which the host makes from the photo a person chooses;
# V02 and V10, which are L1's alone and need a box and a mask; V04 and V07,
# activated for L1-L2; V05, for L1 and L4; V06, for L2; V08, V09 and I08, for
# L4; V11, whose places and coordinates need a claim or allowed metadata; I05,
# whose text must quote an answer or repeat the value of a claim, and the
# claim of a draft does not exist yet; I06, the palette, which code measures
# from the photo; and every other text type, which is L5's or captions what it
# hangs on -- a text drafted here cites existing evidence or is left to L5.
OFFERED_TYPES = ("V03", "V12", "I01", "I02", "I03", "I04", "I07", "I09", "T05")

# What selects a call for the gateway: the plan of the whole trip, or a branch
# about one scope.
PLAN = "plan"
BRANCH = "branch"

# The model L3 runs under, as configured; the gateway verifies it (spec/07).
MODEL_SETTING = "RUNWARE_MODEL_L3"

# What a funnel of the interview costs (spec/01): its four stages.
STEPS_PER_FUNNEL = STAGES
# The global budget of system steps, as the specification gives it by default;
# the limits of the revision of a trip say what applies to that trip.
DEFAULT_MAX_SYSTEM_STEPS = 40
# The most displayed funnels an initial plan holds active, as the
# specification gives it by default (spec/00: base plan default up to 8
# funnels); the limits of the revision of a trip say what applies to it.
DEFAULT_MAX_INITIAL_FUNNELS = 8
# The statuses that state nothing and ask for nothing (spec/01).
SPECIAL_STATUSES = ("unknown", "not_tried", "declined", "none")
# The stages a variant may pass on to: none (the end), or 2 to 4.
_LAST_STAGE = STAGES

# The limits of the contract that the host checks beyond its envelope: the
# predicate of a claim draft, and the visual constraints of a request draft.
# Read from the contract itself, the same numbers the columns of the claims
# and the memories of ``knowledge`` keep.
_DRAFT_OPTION = schema(SCHEMA)["properties"]["funnels"]["items"]["properties"]["steps"]["items"][
    "properties"
]["variants"]["items"]["properties"]["options"]["items"]["properties"]
CLAIM_PREDICATE_MAX_LENGTH = _DRAFT_OPTION["claim_drafts"]["items"]["properties"]["predicate"][
    "maxLength"
]
CONSTRAINTS_MAX = _DRAFT_OPTION["request_drafts"]["items"]["properties"]["visual_constraints"][
    "maxItems"
]
CONSTRAINT_MAX_LENGTH = _DRAFT_OPTION["request_drafts"]["items"]["properties"][
    "visual_constraints"
]["items"]["maxLength"]

MAX_NAMED = 20
# The most characters of a model-written name a problem message quotes;
# longer names are cut, and the length is what names them then.
NAMED_TEXT_MAX_LENGTH = 80


# --- The typed input ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Scope:
    """The scope of a call of L3, as spec/03 writes it: ``{kind, ref}``. The
    plan of the whole trip is made under the reserved trip scope; a branch
    (PR-14) under a memory or a topic."""

    kind: str
    ref: str

    @classmethod
    def trip(cls) -> Scope:
        """The scope of the plan of the whole trip."""
        return cls("trip", str(TRIP_CONTEXT))

    @classmethod
    def of(cls, kind: str, ref: str) -> Scope:
        """The scope ``kind`` names with ``ref``; ``ValueError`` for any other
        pair."""
        if kind == "trip":
            if ref != str(TRIP_CONTEXT):
                raise ValueError("the scope of the whole trip is funnel:trip_context")
            return cls(kind, str(TRIP_CONTEXT))
        if kind not in SCOPE_KINDS[:2]:
            raise ValueError("the kind of a scope is one of: " + ", ".join(SCOPE_KINDS))
        parsed = Ref.parse(ref)
        if parsed.kind != kind:
            raise ValueError(f"a scope of kind {kind} is written {kind}:id")
        return cls(kind, str(parsed))

    def data(self) -> dict[str, str]:
        return {"kind": self.kind, "ref": self.ref}


@dataclass(frozen=True, slots=True)
class Budget:
    """What the interview may still spend (spec/01): the global limit of
    system steps, how many were spent before this call, the most displayed
    funnels the plan may hold active (spec/00: the base plan is 8 funnels by
    default), and whether this call plans the trip context -- which the same
    steps carry, so a call that plans it admits one funnel fewer. The number
    the model is told is the number the host admits."""

    max_system_steps: int
    spent_steps: int = 0
    max_initial_funnels: int = DEFAULT_MAX_INITIAL_FUNNELS
    trip_context: bool = False

    def __post_init__(self) -> None:
        for name, value in (
            ("max_system_steps", self.max_system_steps),
            ("spent_steps", self.spent_steps),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} is a whole number of steps, zero or more")
        if (
            isinstance(self.max_initial_funnels, bool)
            or not isinstance(self.max_initial_funnels, int)
            or self.max_initial_funnels < 1
        ):
            raise ValueError("max_initial_funnels is a whole number of funnels, at least 1")
        if not isinstance(self.trip_context, bool):
            raise ValueError("trip_context says whether this call plans the trip context")
        if self.max_system_steps < 1:
            raise ValueError("max_system_steps is a whole number of steps, at least 1")
        if self.spent_steps > self.max_system_steps:
            raise ValueError("more steps were spent than the budget holds")

    @property
    def remaining(self) -> int:
        """The steps that remain to be reserved."""
        return self.max_system_steps - self.spent_steps

    @property
    def max_active_funnels(self) -> int:
        """How many displayed funnels the budget admits: as many as fit in
        the steps that remain -- less the steps of the trip context this
        call plans, if it plans one -- and never more than the plan may
        hold active."""
        steps = self.remaining - (STEPS_PER_FUNNEL if self.trip_context else 0)
        return min(max(steps, 0) // STEPS_PER_FUNNEL, self.max_initial_funnels)

    def data(self) -> dict[str, int | bool]:
        return {
            "max_system_steps": self.max_system_steps,
            "spent_steps": self.spent_steps,
            "remaining_steps": self.remaining,
            "steps_per_funnel": STEPS_PER_FUNNEL,
            "max_initial_funnels": self.max_initial_funnels,
            "max_active_funnels": self.max_active_funnels,
            "trip_context": self.trip_context,
        }


@dataclass(frozen=True, slots=True)
class Input:
    """The input of one call of L3, as spec/03 names it:
    ``{language, scope, topics, related_observations, known_claims,
    selected_heroes, available_requests, allowed_components, budget,
    current_plan?, new_goal?, parent_memory_ref?}``. Each member is built by
    the functions below, as data; ``context`` is the whole of it as it is
    sent."""

    language: str
    scope: Scope
    topics: tuple[Mapping, ...]
    related_observations: tuple[Mapping, ...] = ()
    known_claims: tuple[Mapping, ...] = ()
    selected_heroes: tuple[str, ...] = ()
    available_requests: tuple[Mapping, ...] = ()
    budget: Budget = Budget(DEFAULT_MAX_SYSTEM_STEPS)
    # The plan the funnels of the trip stand in, for a call about a branch;
    # None for the plan of the whole trip, and then it is not sent at all.
    current_plan: Mapping | None = None
    # The branch's own new information goal and its memory parent (spec/01:
    # a branch names an independent new goal and a memory parent), for a call
    # about a branch; None for the plan of the whole trip, and then they are
    # not sent at all.
    new_goal: str | None = None
    parent_memory_ref: str | None = None

    def context(self) -> dict[str, Any]:
        """The input under the keys the specification names -- ``current_plan``,
        ``new_goal`` and ``parent_memory_ref`` only for a call about a branch
        --, then what the host enforces and the contract the answer has to
        satisfy. One JSON object is made of it, nothing else. The three
        documents the host keeps cached are copied: one call of a worker edits
        its context, not the next one's."""
        _language(self.language)
        context: dict[str, Any] = {
            "language": self.language,
            "scope": self.scope.data(),
            "topics": [dict(topic) for topic in self.topics],
            "related_observations": [dict(found) for found in self.related_observations],
            "known_claims": [dict(claim) for claim in self.known_claims],
            "selected_heroes": list(self.selected_heroes),
            "available_requests": [dict(asked) for asked in self.available_requests],
            "allowed_components": copy.deepcopy(offered()),
            "budget": self.budget.data(),
        }
        if self.current_plan is not None:
            context["current_plan"] = dict(self.current_plan)
        if self.new_goal is not None:
            context["new_goal"] = self.new_goal
        if self.parent_memory_ref is not None:
            context["parent_memory_ref"] = self.parent_memory_ref
        context["constraints"] = copy.deepcopy(constraints())
        context["output_schema"] = copy.deepcopy(output_contract())
        return context


def _language(language: str) -> None:
    if language not in LANGUAGE_CODES:
        raise ValueError(f"the language of a trip is one of: {', '.join(LANGUAGE_CODES)}")


def topic(ref: str, *, title: str, summary: str, photos: Iterable[Mapping]) -> dict[str, Any]:
    """A topic of the grouping in force as it is sent: its reference, its
    title, its summary and the photos that are its members."""
    return {
        "id": ref,
        "title": title,
        "summary": summary,
        "photos": [dict(photo) for photo in photos],
    }


def photo(asset_ref: str, *, description: str, objects: Iterable[Mapping]) -> dict[str, Any]:
    """A photo as a member of a topic is sent: the photo, the description L1
    gave it and the objects L1 located in it. Compact: no bounding box, no
    attributes."""
    return {
        "asset_id": asset_ref,
        "description": description,
        "objects": [{"id": found["id"], "label": found["label"]} for found in objects],
    }


def observation(ref: str, *, asset_ref: str, text: str, certainty: str) -> dict[str, Any]:
    """An observation related to the topics as it is sent."""
    return {"id": ref, "asset_id": asset_ref, "text": text, "certainty": certainty}


def claim(
    ref: str, *, subject_ref: str, scope_ref: str, predicate: str, value: Any, status: str
) -> dict[str, Any]:
    """A claim the trip holds as it is sent. Its value is the claim's own."""
    return {
        "id": ref,
        "subject_ref": subject_ref,
        "scope_ref": scope_ref,
        "predicate": predicate,
        "value": value,
        "status": status,
    }


def request(ref: str, *, component_type: str, role: str, subject_ref: str, scope_ref: str) -> dict:
    """A request the trip holds as it is sent: what is asked for already, so
    that a plan does not ask for it again."""
    return {
        "id": ref,
        "type": component_type,
        "role": role,
        "subject_ref": subject_ref,
        "scope_ref": scope_ref,
    }


# --- The system message and its version --------------------------------------

# The role prompt of this layer: version 2 of `l3` (the version that states
# the two rules the host proves — a photo variant's options state and ask for
# nothing, and a claim draft's subject and scope lie in its funnel's scope).
# The earlier version stays under its own name, its hash pinned.
ROLE_PROMPT = "l3_v2"


def system_prompt() -> str:
    """The common part and the role, each as copied: the whole system message."""
    return prompt("common")[0] + prompt(ROLE_PROMPT)[0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# The SHA-256 of the UTF-8 bytes of the system message, which are the bytes of
# the two copied files one after the other.
PROMPT_VERSION = _sha256(system_prompt().encode("utf-8"))

# The version of the rules the host proves of an answer and tells the model
# (the refusals of ``output_problems`` and the entries of ``constraints``).
# Bumped with every change of a rule; the documents that carry them are
# hashed with it in ``config_version``, so that a plan names the rules it
# was accepted under even when no byte of the schema or of the prompt moved.
RULES_VERSION = "1"


def config_version(model_id: str) -> str:
    """The version of everything else a plan depends on: the contract it was
    validated against, the component registry, what a plan may draft, the
    rules of the host and the documents that carry them, and the model."""
    documents = json.dumps(
        {"allowed": offered(), "constraints": constraints(), "schema": output_contract()},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    document = {
        "model": model_id,
        "schema": digest(SCHEMA),
        "registry": registry.digest(),
        "offered": list(OFFERED_TYPES),
        "steps_per_funnel": STEPS_PER_FUNNEL,
        "rules": RULES_VERSION,
        "documents": _sha256(documents.encode("utf-8")),
    }
    return _sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def configured_model() -> str:
    """The model configured for L3. ``ValueError`` when none is."""
    model = getattr(settings, MODEL_SETTING, "")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"no model is configured for L3 ({MODEL_SETTING})")
    return model.strip()


@dataclass(frozen=True, slots=True)
class Versions:
    """What a plan is made under. An accepted plan counts for a trip only
    under the versions in force: a new prompt, contract or model plans the
    interview again."""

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


def _entry(component_type: str):
    entry = registry.get(component_type)
    if entry is None:
        # A test compares the offered types with the registry.
        raise ValueError(f"the component registry has no entry for {component_type}")
    return entry


@cache
def offered_roles() -> tuple[str, ...]:
    """The roles the offered types use, in the order of the contract."""
    used = {role for component_type in OFFERED_TYPES for role in _entry(component_type).slot_roles}
    return tuple(role for role in roles() if role in used)


@cache
def offered() -> list[dict[str, Any]]:
    """What a plan may draft: each type with its roles and its payload -- the
    compact affordances, not the artist's research."""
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
    """The contract of an L3 output, compact, asking for what a plan may
    draft: the types and roles of a request draft are the offered ones."""
    compact = l1.compact(schema(SCHEMA))
    steps = compact["properties"]["funnels"]["items"]["properties"]["steps"]
    variants = steps["items"]["properties"]["variants"]["items"]["properties"]
    draft = variants["options"]["items"]["properties"]["request_drafts"]["items"]["properties"]
    draft["type"] = {"enum": list(OFFERED_TYPES)}
    draft["role"] = {"enum": list(offered_roles())}
    return compact


@cache
def limits() -> dict[str, int]:
    """The sizes the contract of L3 allows."""
    top = schema(SCHEMA)["properties"]
    funnel = top["funnels"]["items"]["properties"]
    step = funnel["steps"]["items"]["properties"]
    variant = step["variants"]["items"]["properties"]
    option = variant["options"]["items"]["properties"]
    return {
        "max_funnels": top["funnels"]["maxItems"],
        "max_active": top["active_order"]["maxItems"],
        "max_backlog": top["backlog_order"]["maxItems"],
        "max_variants_per_stage": step["variants"]["maxItems"],
        "max_options_per_variant": variant["options"]["maxItems"],
        "max_guard_options": variant["guard_option_ids"]["maxItems"],
        "max_photos_per_variant": variant["photo_ids"]["maxItems"],
        "max_claim_drafts_per_option": option["claim_drafts"]["maxItems"],
        "max_request_drafts_per_option": option["request_drafts"]["maxItems"],
    }


@cache
def constraints() -> dict[str, Any]:
    """What the host enforces of an answer, as data: the switches and the
    sizes. Nothing here is a rule the prompt does not state."""
    return {
        "stages": list(range(1, STAGES + 1)),
        "each_stage_once": True,
        "one_default_variant_per_stage": True,
        "guard_on_options_of_earlier_stages_only": True,
        "same_guard_set_once_per_stage": True,
        "next_stage_later_or_null": True,
        "stage_3_kind": ["photo", "not_applicable"],
        "photo_ids_are_active_photos_of_the_trip": True,
        "photo_ids_of_the_scope": True,
        "photo_context_only_needs_real_photos": True,
        "statuses_without_drafts": list(SPECIAL_STATUSES),
        "claim_placeholder": "claim:option<N> names a claim draft of the same option",
        "text_draft_sources": "existing evidence only",
        "a_photo_variants_options_state_and_ask_for_nothing": True,
        "a_claim_drafts_subject_and_scope_lie_in_its_funnel_scope": True,
        "every_displayed_funnel_in_exactly_one_order": True,
        "at_least_one_displayed_funnel": True,
        "active_funnels_times_steps_per_funnel_within_remaining_steps": True,
        "active_funnels_at_most_max_initial_funnels": True,
        "the_trip_context_costs_steps_per_funnel_of_the_same_budget": True,
        "trip_context_scope": str(TRIP_CONTEXT),
        "trip_context_in_no_order": True,
        "funnel_scope_of_a_request": str(TRIP_CONTEXT),
        **limits(),
    }


def serialize(context: Mapping[str, Any]) -> str:
    """The context as one JSON object: the user message, and nothing else."""
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def manifest(context: Mapping[str, Any]) -> dict[str, Any]:
    """What identifies the input of a plan: the grouping in force as the
    model sees it -- each topic with the photos and the objects that are its
    members --, the language and the scope. Identifiers only, never what was
    sent and never what came back.

    The memories are not identity: the interview records them at its own
    boundaries while the plan stands (that is by design, spec/01), and what
    takes a plan out of force is a memory the plan itself stands on -- a
    funnel scoped to one, or a reference inside one of its drafts -- going
    or being corrected, which ``interview.planning`` checks against the
    rows. The claims, the heroes chosen so far, the existing requests and
    the budget are context as well: they may change while the grouping
    stands, and a plan is used again for as long as its grouping and its
    versions are in force (spec/01, as an analysis of L1 counts for a later
    revision).
    The askings of a branch are identity: an independent goal and a memory
    parent are what the branch asks the person about (spec/01), so two
    branches about one scope whose goals differ are two inputs (third round).

    Sorted by their identifiers: the same grouping is the same input in
    whatever order it is read.
    """
    document = {
        "language": context["language"],
        "scope": dict(context["scope"]),
        "topics": sorted(
            (
                {
                    "id": topic["id"],
                    "asset_ids": sorted(photo["asset_id"] for photo in topic["photos"]),
                    "object_ids": sorted(
                        found["id"] for photo in topic["photos"] for found in photo["objects"]
                    ),
                }
                for topic in context["topics"]
            ),
            key=lambda topic: topic["id"],
        ),
    }
    if context.get("new_goal") is not None:
        document["new_goal"] = context["new_goal"]
    if context.get("parent_memory_ref"):
        document["parent_memory_ref"] = context["parent_memory_ref"]
    return document


def input_hash(context: Mapping[str, Any]) -> str:
    """SHA-256 of the manifest of the input. What identifies a plan together
    with its versions: the same grouping under the same scope and language is
    the same input, whatever the order of the database -- and a branch is
    known by the goal and the memory parent it was asked under besides."""
    document = json.dumps(
        manifest(context),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return _sha256(document.encode("utf-8"))


# --- The size of one call, and what is sent ------------------------------------

# The plan of a trip is one call (spec/01). A trip at the top of the range
# (200 photos in 20 topics, every text as long as the contract of L1 allows)
# carries more than one call should hold, so what L3 is given is compacted,
# deterministically, rung by rung -- and nothing else is ever cut.
BUDGET_SETTING = "L3_INPUT_BYTES"
# The gateway's estimate of an input is its UTF-8 byte length plus this
# framing: the system message that travels with the data message, and an
# allowance for the problem list of the one repair. The number is pinned
# when the gateway is integrated, together with the real token bound of the
# model (spec/07) -- and the units differ from L2's, whose budget is in
# estimated tokens; that reconciliation is the integration's too.
REPAIR_ALLOWANCE_BYTES = 8192
FRAMING_BYTES = len(system_prompt().encode("utf-8")) + REPAIR_ALLOWANCE_BYTES
# The rungs, in the order of the cuts. The first rung reduces, of each photo,
# the observations and the object labels: the first ``COMPACT_ITEMS`` items,
# each cut to its beginning. The second cuts the description of each photo
# to a beginning. The last leaves the topics' titles and summaries and the
# photo identifiers. An identifier is never rewritten; the items a rung does
# not keep leave whole, and what a call was not sent it may not cite -- what
# a call was shown is what was sent to it.
COMPACT_ITEMS = 1
COMPACT_OBSERVATION = 80
COMPACT_LABEL = 64
COMPACT_DESCRIPTION = 200
# The floor of a photo in the first two rungs: the least text any of them
# leaves, so that no rung -- now or after a retuning -- plans blind. The
# model always sees in a few words what each photo is; the last rung is the
# one before a refusal, and it keeps the topics' words and the identifiers.
PHOTO_TEXT_FLOOR = 48


def input_budget() -> int:
    """The most bytes one call of L3 is given: what the gateway estimates for
    the data message -- its UTF-8 bytes plus the framing. The texts of a
    trip's input are compacted to fit; what no rung makes fit is refused
    before anything is sent."""
    value = getattr(settings, BUDGET_SETTING, None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{BUDGET_SETTING} is a whole number of bytes, at least 1")
    return value


def input_bytes(context: Mapping[str, Any]) -> int:
    """The UTF-8 bytes of the data message: what the gateway measures, with
    the framing of the call added on."""
    return len(serialize(context).encode("utf-8"))


def fits(context: Mapping[str, Any], *, budget: int) -> bool:
    """Whether the data message is within the budget of one call, as the
    gateway estimates it."""
    return input_bytes(context) + FRAMING_BYTES <= budget


def _beginning(text: str, at: int) -> str:
    """The beginning of a text that a rung leaves. Never less than the floor
    of a photo, whatever the rung's own measure is; what is shorter stays
    whole."""
    return text[: max(at, PHOTO_TEXT_FLOOR)]


def compact_observations(context: Mapping[str, Any]) -> dict[str, Any]:
    """The first rung: of each photo, the first ``COMPACT_ITEMS`` observations
    and the first ``COMPACT_ITEMS`` objects, each observation's text and each
    label cut to its beginning. The topics with their summaries and their
    descriptions, and every identifier, are what they were. The lists that
    leave are rebuilt; nothing is shared with the context given in."""
    kept: dict[str, int] = {}
    observations = []
    for found in context["related_observations"]:
        seen = kept.get(found["asset_id"], 0)
        if seen >= COMPACT_ITEMS:
            continue
        kept[found["asset_id"]] = seen + 1
        observations.append({**found, "text": _beginning(found["text"], COMPACT_OBSERVATION)})
    return {
        **context,
        "related_observations": observations,
        "topics": [
            {
                **topic,
                "photos": [
                    {
                        **photo,
                        "objects": [
                            {**found, "label": _beginning(found["label"], COMPACT_LABEL)}
                            for found in photo["objects"][:COMPACT_ITEMS]
                        ],
                    }
                    for photo in topic["photos"]
                ],
            }
            for topic in context["topics"]
        ],
    }


def compact_descriptions(context: Mapping[str, Any]) -> dict[str, Any]:
    """The second rung: the description of each photo cut to a beginning,
    never below the floor. Everything else is what it was."""
    return {
        **context,
        "topics": [
            {
                **topic,
                "photos": [
                    {**photo, "description": _beginning(photo["description"], COMPACT_DESCRIPTION)}
                    for photo in topic["photos"]
                ],
            }
            for topic in context["topics"]
        ],
    }


def compact_topics(context: Mapping[str, Any]) -> dict[str, Any]:
    """The last rung, before a refusal: of each topic, the title, the summary
    and the photo identifiers -- no photo texts, no observations, no
    objects. What the answer may name is still named: every identifier is
    here, and what a rung dropped the answer may not cite, for what a call
    was shown is what was sent to it."""
    return {
        **context,
        "related_observations": [],
        "topics": [
            {
                "id": topic["id"],
                "title": topic["title"],
                "summary": topic["summary"],
                "photos": [{"asset_id": photo["asset_id"]} for photo in topic["photos"]],
            }
            for topic in context["topics"]
        ],
    }


# The rungs, in the order of the cuts. Each is tried once; the first that
# brings the message within the budget is the one sent.
RUNGS = (
    (1, compact_observations),
    (2, compact_descriptions),
    (3, compact_topics),
)


@dataclass(frozen=True, slots=True)
class Sent:
    """What one call of L3 was sent as: the context after the rungs, how far
    they went to bring it within the budget (0 when it fitted whole), and
    the three sizes in bytes -- what the input was whole, what was sent, and
    the budget of one call. Kept with the plan: nothing of an input is
    silently truncated (spec/07)."""

    context: dict[str, Any]
    rung: int
    whole_bytes: int
    sent_bytes: int
    budget_bytes: int


def within_budget(context: Mapping[str, Any], *, budget: int | None = None) -> Sent:
    """The data message as it is sent: whole when it fits the budget of one
    call, and otherwise compacted, rung by rung in the order of the cuts,
    until one leaves it within the budget. ``ApiError`` 422 ``invalid_input``
    when even the last rung leaves it over: nothing is sent and nothing is
    paid for an input no plan can be asked for, and the reason is kept for
    the trip -- for the person it means the trip holds more than one call of
    L3 can plan, and the trip waits in ``planning_interview`` until the
    operator raises ``L3_INPUT_BYTES`` or lowers what a plan is asked for."""
    budget = input_budget() if budget is None else budget
    whole = input_bytes(context)
    rung, sent = 0, context
    if not fits(context, budget=budget):
        for number, cut in RUNGS:
            sent = cut(sent)
            rung = number
            if fits(sent, budget=budget):
                break
        if not fits(sent, budget=budget):
            size = input_bytes(sent) + FRAMING_BYTES
            raise ApiError(
                "invalid_input",
                f"The input of the plan does not fit one call: {size} bytes and the "
                f"budget is {budget} ({BUDGET_SETTING}); the last rung of the "
                "compaction leaves the topics and the identifiers only. The trip "
                "waits in planning_interview until the operator raises "
                f"{BUDGET_SETTING} or lowers what a plan is asked for.",
                UNPROCESSABLE,
                {"bytes": size, "budget": budget},
            )
    return Sent(dict(sent), rung, whole, input_bytes(sent), budget)


# --- What a call was shown ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shown:
    """What one call of L3 was shown, which is what its answer may name: the
    topics in force with the photos that are their members, the observations,
    the objects, the claims, the heroes and the requests, the component types
    it may draft for, the budget it was told, the scope it was called under
    -- and, which the context does not carry, every active photo of the trip
    and the memories the trip holds."""

    scope: Scope
    topics: Mapping[str, frozenset[str]]
    observations: frozenset[str]
    objects: frozenset[str]
    claims: frozenset[str]
    heroes: frozenset[str]
    requests: frozenset[str]
    components: frozenset[str]
    budget: Budget
    assets: frozenset[str]
    memories: frozenset[str]


def shown_of(
    context: Mapping[str, Any], *, assets: Iterable[str] = (), memories: Iterable[str] = ()
) -> Shown:
    """What a call that gets this context is shown. ``assets`` is every active
    photo of the trip and ``memories`` the memories it holds: both are what
    the answer may name and neither is in the context."""
    topics = {
        topic["id"]: frozenset(photo["asset_id"] for photo in topic["photos"])
        for topic in context["topics"]
    }
    heroes = frozenset(context["selected_heroes"])
    return Shown(
        scope=Scope(context["scope"]["kind"], context["scope"]["ref"]),
        topics=topics,
        observations=frozenset(found["id"] for found in context["related_observations"]),
        objects=frozenset(
            found["id"]
            for topic in context["topics"]
            for photo in topic["photos"]
            for found in photo.get("objects", ())
        ),
        claims=frozenset(claim["id"] for claim in context["known_claims"]),
        heroes=heroes,
        requests=frozenset(asked["id"] for asked in context["available_requests"]),
        components=frozenset(allowed["type"] for allowed in context["allowed_components"]),
        budget=_budget_of(context["budget"]),
        assets=frozenset(assets) | heroes,
        memories=frozenset(memories),
    )


def _budget_of(value: Mapping) -> Budget:
    return Budget(
        value["max_system_steps"],
        value["spent_steps"],
        value["max_initial_funnels"],
        value["trip_context"],
    )


@dataclass(frozen=True, slots=True)
class Call:
    """One call of L3: what selects it, the data message, and what the call is
    shown -- which is what its answer may name."""

    selector: str
    context: dict[str, Any]
    shown: Shown


def call_of(source: Input, *, assets: Iterable[str] = (), memories: Iterable[str] = ()) -> Call:
    """A call that gets this input."""
    context = source.context()
    selector = PLAN if source.scope.kind == "trip" else f"{BRANCH}:{source.scope.ref}"
    return Call(selector, context, shown_of(context, assets=assets, memories=memories))


def build_prompt(call: Call) -> Prompt:
    """What is sent for one call: the system message and the context as data.
    No image: L3 reads what L1 and L2 wrote."""
    return Prompt(
        operation=OPERATION,
        prompt_version=PROMPT_VERSION,
        system=system_prompt(),
        user=serialize(call.context),
        selector=call.selector,
    )


# --- Reading an answer --------------------------------------------------------


def read(data: bytes | str) -> dict:
    """The one JSON object of an answer; ``NotAnObject`` with the reasons for
    anything else: two objects, a cut answer, a key twice, what is not JSON."""
    return parse_output(data)


# --- What the host accepts ---------------------------------------------------


def _rows(value: object) -> enumerate:
    return enumerate(value) if isinstance(value, list) else enumerate(())


def _read(text: object) -> Ref | None:
    try:
        return Ref.parse(text)
    except ValueError:
        return None  # written wrongly: the envelope says so


def _grounded(ref: Ref, shown: Shown, at: str, problems: Problems) -> None:
    """A reference the call was not sent is not evidence it can cite: a rung
    of the compaction drops whole items, and what was dropped is not shown.
    The kinds the call was not sent a list of -- what it may ask for is the
    host's, and the placeholder names a draft -- are the database's to
    check, not this one's."""
    held: frozenset[str] | Mapping | None = None
    if ref.kind == "asset":
        held = shown.assets
    elif ref.kind == "observation":
        held = shown.observations
    elif ref.kind == "object":
        held = shown.objects
    elif ref.kind == "claim":
        held = shown.claims
    elif ref.kind == "memory":
        held = shown.memories
    elif ref.kind == "request":
        held = shown.requests
    elif ref.kind == "topic":
        held = shown.topics
    if held is not None and str(ref) not in held:
        problems.add(at, "ref", f"{ref} is not something this call was shown")


def _named(text: object) -> str:
    """A model-written name as it is reported in a problem: whole when it is
    short, and bounded when it is not — the length is what names it then
    (a problem message is kept for the trip, and nothing of the model's is
    unbounded there)."""
    named = repr(text) if isinstance(text, str) else str(text)
    return (
        named
        if len(named) <= NAMED_TEXT_MAX_LENGTH
        else (f"{named[:NAMED_TEXT_MAX_LENGTH]}… ({len(named)} characters)")
    )


def _request_problems(
    item: Mapping, where: str, claims: int, shown: Shown, problems: Problems
) -> None:
    """A request draft of an option. ``claims`` is how many claim drafts the
    same option holds."""
    component_type = item.get("type")
    if component_type not in shown.components:
        problems.add(
            f"{where}.type",
            "type",
            f"{_named(component_type)} is not a component type this call may draft for; "
            "it is one of: " + ", ".join(sorted(shown.components)),
        )
    elif item.get("role") not in _entry(component_type).slot_roles:
        problems.add(
            f"{where}.role",
            "role",
            f"{_named(item.get('role'))} is not a role of {component_type}; "
            "it is one of: " + ", ".join(_entry(component_type).slot_roles),
        )
    payload = item.get("payload")
    problems.extend(payload_problems(component_type, payload, path=f"{where}.payload"))
    # A visual constraint is a text the trip can store, and there are at most
    # as many as the contract allows.
    services._texts(
        item.get("visual_constraints"),
        f"{where}.visual_constraints",
        "visual_constraints",
        CONSTRAINTS_MAX,
        CONSTRAINT_MAX_LENGTH,
        problems,
    )
    # The subject of the draft is ranged like the members of its payload: a
    # placeholder names a claim draft of the same option, wherever in the
    # draft it is written. (The sources of a text draft are refused below as
    # evidence, not ranged; the payload follows.)
    subject = _read(item.get("subject_ref"))
    if (
        subject is not None
        and subject.placeholder_index is not None
        and subject.placeholder_index >= claims
    ):
        problems.add(
            f"{where}.subject_ref",
            "placeholder",
            f"{subject} is not a claim draft of the same option: it holds {claims} "
            "(claim:option0 is the first)",
        )
    elif subject is not None and subject.placeholder_index is None:
        _grounded(subject, shown, f"{where}.subject_ref", problems)
    scope = _read(item.get("scope_ref"))
    if scope is not None:
        _grounded(scope, shown, f"{where}.scope_ref", problems)
    if not isinstance(payload, dict):
        return
    # A placeholder names a claim draft of the same option, wherever in the
    # payload it is written -- in the members that cite a claim and in every
    # other member that admits one. A reference the call was not sent is
    # refused as ungrounded.
    for key, value, at, _container, _draft in members(payload, f"{where}.payload"):
        if key == "source_refs":
            continue
        listed = value if isinstance(value, list) else [value]
        for number, text in enumerate(listed):
            place = f"{at}[{number}]" if isinstance(value, list) else at
            ref = _read(text)
            if ref is None:
                continue
            if ref.placeholder_index is not None and ref.placeholder_index >= claims:
                problems.add(
                    place,
                    "placeholder",
                    f"{ref} is not a claim draft of the same option: it holds {claims} "
                    "(claim:option0 is the first)",
                )
            elif ref.placeholder_index is None and key in REF_KEYS:
                _grounded(ref, shown, place, problems)
    if isinstance(component_type, str) and component_type.startswith("T"):
        sources = payload.get("source_refs")
        for number, text in enumerate(sources if isinstance(sources, list) else []):
            ref = _read(text)
            if ref is None:
                continue
            if ref.placeholder_index is not None:
                problems.add(
                    f"{where}.payload.source_refs[{number}]",
                    "source",
                    f"{ref} is not evidence yet: a text draft cites existing evidence, "
                    "or is left to L5",
                )
            else:
                _grounded(ref, shown, f"{where}.payload.source_refs[{number}]", problems)


def _option(option: Mapping, at: str, kind: object, shown: Shown, problems: Problems) -> None:
    """An option with its drafts. The drafts of an option that states nothing
    are refused; a variant that shows photos asks no question, so an option
    of one states and asks for nothing; the drafts of any other option are
    checked as data."""
    status = option.get("status")
    claims = option.get("claim_drafts")
    claims = claims if isinstance(claims, list) else []
    drafts = option.get("request_drafts")
    drafts = drafts if isinstance(drafts, list) else []
    if status in SPECIAL_STATUSES:
        if claims:
            problems.add(
                f"{at}.claim_drafts",
                "draft",
                f"an option with the status {status} carries no claim draft: it states nothing",
            )
        if drafts:
            problems.add(
                f"{at}.request_drafts",
                "draft",
                f"an option with the status {status} carries no request draft: "
                "nothing is asked for from it",
            )
    if kind == "photo" and claims:
        problems.add(
            f"{at}.claim_drafts",
            "draft",
            "an option of a variant that shows photos carries no claim draft: "
            "the choice is the photo, and nothing is stated from it (N11)",
        )
    if kind == "photo" and drafts:
        problems.add(
            f"{at}.request_drafts",
            "draft",
            "an option of a variant that shows photos carries no request draft: "
            "the choice is the photo, and nothing is asked for from it (N11)",
        )
    for index, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        where = f"{at}.claim_drafts[{index}]"
        services._text(
            claim.get("predicate"),
            f"{where}.predicate",
            "predicate",
            CLAIM_PREDICATE_MAX_LENGTH,
            problems,
        )
        services._value_problems(claim.get("value"), f"{where}.value", problems)
        for member in ("subject_ref", "scope_ref"):
            named = _read(claim.get(member))
            if named is not None and named.placeholder_index is None:
                _grounded(named, shown, f"{where}.{member}", problems)
    for index, draft in enumerate(drafts):
        if isinstance(draft, dict):
            _request_problems(draft, f"{at}.request_drafts[{index}]", len(claims), shown, problems)


def _variant(
    variant: Mapping,
    at: str,
    number: int,
    allowed: frozenset[str] | None,
    scope_name: str,
    visual: bool,
    shown: Shown,
    problems: Problems,
) -> None:
    """The rules of one variant that need nothing but the variant, its stage
    and what the call was shown: the stage it passes on to, the photos it
    shows, and -- at stage 3 -- what kind it may be. ``allowed`` is the photos
    the scope holds, and None when the scope is the whole trip or was not
    found."""
    following = variant.get("next_stage")
    if following is not None and following <= number:
        problems.add(
            f"{at}.next_stage",
            "next_stage",
            f"next_stage of stage {number} is a later stage, or null for the end; "
            f"{following} is not later",
        )
    kind = variant.get("kind")
    flagged = variant.get("photo_context_only") is True
    photos = variant.get("photo_ids")
    photos = photos if isinstance(photos, list) else []
    for index, text in enumerate(photos):
        ref = _read(text)
        if ref is None:
            continue
        if str(ref) not in shown.assets:
            problems.add(
                f"{at}.photo_ids[{index}]",
                "photo",
                f"{ref} is not an active photo of this trip: unknown, removed or generated",
            )
        elif allowed is not None and str(ref) not in allowed:
            problems.add(
                f"{at}.photo_ids[{index}]", "scope", f"{ref} is not a photo of {scope_name}"
            )
    if flagged and (kind != "photo" or not photos):
        problems.add(
            f"{at}.photo_context_only",
            "photo",
            "a context-only frame is of kind photo and shows the real photos it is built on",
        )
    if number != 3:
        return
    if kind == "photo":
        if not photos:
            problems.add(
                f"{at}.photo_ids", "photo", "stage 3 of kind photo names at least one real photo"
            )
    elif kind == "not_applicable":
        # A context-only flag was reported above already: a stage that does
        # not apply is no context frame.
        if photos:
            problems.add(f"{at}.photo_ids", "photo", "a stage that does not apply shows no photo")
    elif visual:
        problems.add(
            f"{at}.kind", "kind", "stage 3 of a visual funnel is of kind photo or not_applicable"
        )


def _funnel_steps(
    funnel: Mapping,
    where: str,
    allowed: frozenset[str] | None,
    scope_name: str,
    visual: bool,
    shown: Shown,
    problems: Problems,
) -> None:
    """Every step of one funnel: the stages, the guards, the defaults and the
    options, each against the stages and the options before it."""
    steps: dict[int, tuple[str, list[tuple[Mapping, str]]]] = {}
    for index, step in _rows(funnel.get("steps")):
        if not isinstance(step, dict):
            continue
        at = f"{where}.steps[{index}]"
        number = step.get("stage")
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= STAGES:
            continue  # the contract says it
        if number in steps:
            problems.add(
                f"{at}.stage",
                "stage",
                f"stage {number} is given twice: each of the stages 1 to {STAGES} is given once",
            )
            continue
        steps[number] = (
            at,
            [
                (variant, f"{at}.variants[{place}]")
                for place, variant in _rows(step.get("variants"))
                if isinstance(variant, dict)
            ],
        )
    for number in range(1, STAGES + 1):
        if number not in steps:
            problems.add(
                f"{where}.steps",
                "stage",
                f"stage {number} is missing: a funnel has the stages 1 to {STAGES}, each once",
            )
    options: dict[str, str] = {}
    seen: set[str] = set()
    variants: dict[str, str] = {}
    for number in sorted(steps):
        at, listed = steps[number]
        defaults: list[tuple[object, str]] = []
        guards: dict[frozenset[str], object] = {}
        for variant, place in listed:
            ident = variant.get("id")
            if isinstance(ident, str):
                first = variants.get(ident)
                if first is not None:
                    problems.add(
                        f"{place}.id",
                        "duplicate_variant_id",
                        f"variant ID {ident} is used twice in this funnel (first at {first})",
                    )
                else:
                    variants[ident] = place
            guard = variant.get("guard_option_ids")
            ids = guard if isinstance(guard, list) else []
            _variant(variant, place, number, allowed, scope_name, visual, shown, problems)
            if ids:
                signature = frozenset(text for text in ids if isinstance(text, str))
                earlier = guards.get(signature)
                if earlier is not None:
                    problems.add(
                        f"{place}.guard_option_ids",
                        "ambiguous_guard",
                        f"two variants of stage {number} guard on the same options as "
                        f"{earlier}: the first match would depend on the order",
                    )
                else:
                    guards[signature] = ident
            else:
                defaults.append((ident, place))
            for place_option, option in _rows(variant.get("options")):
                if not isinstance(option, dict):
                    continue
                option_at = f"{place}.options[{place_option}]"
                option_id = option.get("id")
                if isinstance(option_id, str):
                    first = options.get(option_id)
                    if first is not None:
                        problems.add(
                            f"{option_at}.id",
                            "duplicate_option_id",
                            f"option ID {option_id} is used twice in this funnel "
                            f"(first at {first})",
                        )
                    else:
                        options[option_id] = option_at
                _option(option, option_at, variant.get("kind"), shown, problems)
            for index, text in enumerate(ids):
                if not isinstance(text, str):
                    continue
                if text not in seen:
                    problems.add(
                        f"{place}.guard_option_ids[{index}]",
                        "guard",
                        f"{text} is not an option of a stage before {number} in this funnel",
                    )
                elif ids.index(text) != index:
                    problems.add(
                        f"{place}.guard_option_ids[{index}]",
                        "guard",
                        f"{text} is listed twice in one guard",
                    )
        if not defaults:
            problems.add(
                f"{at}.variants",
                "default_missing",
                f"stage {number} has no default variant: "
                "exactly one variant of a stage has no guard",
            )
        elif len(defaults) > 1:
            problems.add(
                defaults[1][1],
                "default_twice",
                f"stage {number} has two default variants ({defaults[0][0]} and {defaults[1][0]}): "
                "exactly one variant of a stage has no guard",
            )
        seen.update(options)


def _funnels(response: Mapping, shown: Shown, problems: Problems) -> dict[str, tuple[bool, str]]:
    """Every funnel with its steps, and ``{local ID: (is the trip context,
    where it stands)}`` for the funnels the answer may put in an order."""
    funnels: dict[str, tuple[bool, str]] = {}
    trip_contexts: list[str] = []
    for index, funnel in _rows(response.get("funnels")):
        if not isinstance(funnel, dict):
            continue
        where = f"$.funnels[{index}]"
        local = funnel.get("local_id")
        if local == TRIP_CONTEXT.id:
            problems.add(
                f"{where}.local_id",
                "reserved_local_id",
                "trip_context is the id of the reserved trip scope and names no funnel",
            )
        elif (
            isinstance(local, str)
            and (read := _read(f"funnel:{local}")) is not None
            and read.id != local
        ):
            problems.add(
                f"{where}.local_id",
                "local_id",
                f"{local} reads as {read.id}: a funnel is named by the orders under "
                "the id it was given, written the same way (a UUID is spelled "
                "lower-case and hyphenated)",
            )
        kind = funnel.get("scope_kind")
        ref = _read(funnel.get("scope_ref"))
        is_trip = kind == "trip"
        if is_trip:
            trip_contexts.append(where)
            if shown.scope.kind != "trip":
                problems.add(
                    f"{where}.scope_kind",
                    "scope",
                    f"the trip context is planned by the plan of the whole trip; "
                    f"a call about {shown.scope.ref} plans none",
                )
        allowed, scope_name = None, str(ref)
        if kind == "topic" and ref is not None and str(ref) not in shown.topics:
            problems.add(f"{where}.scope_ref", "ref", f"{ref} is not a topic in force")
        elif kind == "topic" and ref is not None:
            allowed = shown.topics[str(ref)]
        elif kind == "memory" and ref is not None and str(ref) not in shown.memories:
            problems.add(f"{where}.scope_ref", "ref", f"{ref} is not a memory of this trip")
        _funnel_steps(funnel, where, allowed, scope_name, not is_trip, shown, problems)
        if isinstance(local, str) and local != TRIP_CONTEXT.id:
            funnels[local] = (is_trip, where)
    if len(trip_contexts) > 1:
        for where in trip_contexts[1:]:
            problems.add(
                f"{where}.scope_ref",
                "duplicate_scope",
                f"{TRIP_CONTEXT} is the one trip scope: a plan holds one trip context",
            )
    return funnels


def _orders(
    response: Mapping, funnels: Mapping[str, tuple[bool, str]], shown: Shown, problems: Problems
) -> None:
    """A plan the interview can walk: at least one displayed funnel, every
    displayed funnel in exactly one of the two orders, the trip context in
    neither, and the active list within the budget that remains -- the trip
    context costs the steps of a funnel too, and no more displayed funnels
    are active than the plan may hold."""
    trip = any(is_trip for is_trip, _place in funnels.values())
    if not any(not is_trip for is_trip, _place in funnels.values()):
        problems.add(
            "$.funnels",
            "empty_plan",
            "a plan displays no funnel: an interview that asks nothing is not a plan",
        )
    listed: dict[str, list[str]] = {}
    active = 0
    for name in ("active_order", "backlog_order"):
        for index, text in _rows(response.get(name)):
            at = f"$.{name}[{index}]"
            ref = _read(text)
            if ref is None:
                continue
            found = funnels.get(ref.id)
            if ref == TRIP_CONTEXT:
                problems.add(
                    at,
                    "ref",
                    f"{ref} is the reserved trip scope: the trip context stands in no order",
                )
            elif found is None or found[0]:
                problems.add(at, "ref", f"{ref} names no displayed funnel of this answer")
            else:
                listed.setdefault(ref.id, []).append(at)
                active += name == "active_order"
    for local, (is_trip, where) in funnels.items():
        if is_trip:
            continue
        places = listed.get(local, [])
        if not places:
            problems.add(
                f"{where}.local_id",
                "order",
                f"{local} is in neither active_order nor backlog_order: "
                "every displayed funnel is in exactly one",
            )
        for at in places[1:]:
            problems.add(at, "duplicate", f"funnel:{local} is listed more than once")
    most = shown.budget.max_active_funnels
    if active > most:
        problems.add(
            "$.active_order",
            "too_many_funnels",
            f"{active} funnels are active and the budget admits {most} "
            f"(max_initial_funnels is {shown.budget.max_initial_funnels})",
        )
    needed = (active + trip) * STEPS_PER_FUNNEL
    if needed > shown.budget.remaining:
        reserves = (
            f"the active list and the trip context reserve {needed} steps "
            f"({active} funnels and the trip context, {STEPS_PER_FUNNEL} steps each)"
            if trip
            else f"the active list reserves {needed} steps ({active} funnels of {STEPS_PER_FUNNEL})"
        )
        problems.add(
            "$.active_order",
            "budget_exceeded",
            f"{reserves} and {shown.budget.remaining} of {shown.budget.max_system_steps} remain",
        )


def output_problems(response: object, *, shown: Shown) -> list[Problem]:
    """What is wrong with an answer of L3 for what ``shown`` says the call was
    shown and told, from the answer alone: everything the envelope checks (the
    contract, local IDs, references, the scope written for its kind) and the
    rules of L3 that need nothing else. Whether the references of a draft
    exist in the trip is the work of the service that writes the plan."""
    if not isinstance(response, dict):
        return [Problem("$", "not_json", "The output is not one JSON object.")]
    problems = Problems()
    problems.extend(envelope_problems(SCHEMA, response))
    funnels = _funnels(response, shown, problems)
    _orders(response, funnels, shown, problems)
    return problems.items


def response_problems(data: bytes | str | Mapping, *, shown: Shown) -> list[Problem]:
    """What is wrong with an answer, from its text: that it is not one JSON
    object (``not_json``, ``too_large``, ``duplicate_key`` ...), and then
    everything ``output_problems`` finds."""
    if isinstance(data, bytes | str):
        try:
            response = parse_output(data)
        except NotAnObject as error:
            return list(error.problems)
    else:
        response = data
    return output_problems(response, shown=shown)


def validator(shown: Shown) -> Validator:
    """``output_problems`` for one call, as the gateway is given it."""

    def validate(response: Mapping[str, Any]) -> Iterable[Problem]:
        return output_problems(response, shown=shown)

    return validate


__all__ = [
    "BRANCH",
    "BUDGET_SETTING",
    "COMPACT_DESCRIPTION",
    "COMPACT_ITEMS",
    "COMPACT_LABEL",
    "COMPACT_OBSERVATION",
    "DEFAULT_MAX_INITIAL_FUNNELS",
    "DEFAULT_MAX_SYSTEM_STEPS",
    "FRAMING_BYTES",
    "MODEL_SETTING",
    "OFFERED_TYPES",
    "OPERATION",
    "PHOTO_TEXT_FLOOR",
    "PLAN",
    "PROMPT_VERSION",
    "REPAIR_ALLOWANCE_BYTES",
    "ROLE_PROMPT",
    "RULES_VERSION",
    "RUNGS",
    "SCHEMA",
    "SPECIAL_STATUSES",
    "STEPS_PER_FUNNEL",
    "TARGETED_OPERATION",
    "Budget",
    "Call",
    "Input",
    "Scope",
    "Sent",
    "Shown",
    "Versions",
    "build_prompt",
    "call_of",
    "claim",
    "compact_descriptions",
    "compact_observations",
    "compact_topics",
    "config_version",
    "configured_model",
    "constraints",
    "fits",
    "input_budget",
    "input_bytes",
    "input_hash",
    "limits",
    "manifest",
    "observation",
    "offered",
    "offered_roles",
    "output_contract",
    "output_problems",
    "photo",
    "read",
    "request",
    "response_problems",
    "serialize",
    "shown_of",
    "system_prompt",
    "topic",
    "validator",
    "within_budget",
]
