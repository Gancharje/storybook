"""The plan of the interview: what L3 made for a trip, and the only code that
writes it.

Every function names the trip. ``apply`` writes one plan in the revision in
force and in one transaction: the plan -- versioned as a grouping is --, its
funnels, their stages, their variants and the two orders. A result made for
another revision gets 409 and nothing is stored. The output is checked here
again, against what the trip holds now and not against what a caller says was
shown: every rule of ``interview.l3``, and then every reference of a draft
against the records of the trip.

The barriers come first. A plan is made for accepted analyses and an accepted
grouping: ``snapshot`` passes the barrier of L1 and the barrier of L2
(``knowledge.analysis``, ``knowledge.grouping``) before it reads anything, and
``barrier`` here is what the interview waits for (spec/01). The records of
what L1 and L2 made, and of the claims and the memories, are read through the
services of ``knowledge`` (the module map: another module's models are
reached only through its services).

Which plan is in force is not written in a row. It is the accepted plan whose
input is what the trip holds now, under the versions in force: identified by
the grouping in force -- its topics with their photos --, the scope and the
language, and by the prompt, the contract, the catalog and the model. The
database allows one accepted plan for each of these together. A second run
for the same grouping and the same versions finds that one: it calls nothing
and stores nothing, whatever revision it was made in and whatever the
interview has recorded since. Under other versions, or for another grouping,
the plan that is applied next takes the place of the one before it
(``supersedes``), and the earlier one is out of force from then on without a
row being changed.

Nothing of a plan is evidence. ``apply`` writes no claim, no memory and no
request: what an option would make stays inside that option until a person
chooses it, and only then does the interview write it (PR-11), through
``knowledge.services``.

Nothing here decides what a question or a cue means.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

from django.db import IntegrityError, connection, transaction

from travelbook.contracts.checks import REF_KEYS, SCOPE_KINDS, members
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core.errors import CONFLICT, ApiError
from travelbook.core.refs import KINDS, Ref, resolve
from travelbook.interview import l3
from travelbook.interview.models import Funnel, Invite, Plan, QuestionVariant, Session, Stage
from travelbook.knowledge import analysis, grouping, l1, l2, refs, services
from travelbook.trips import services as trips

PRODUCER = "L3"

ACCEPTED = Plan.Status.ACCEPTED
FAILED = Plan.Status.FAILED

# The members of an option that are kept, as the validated response gave them.
OPTION_MEMBERS = ("id", "label", "status", "claim_drafts", "request_drafts")


def versions_in_force(model_id: str | None = None) -> l3.Versions:
    """The versions a plan counts under: the prompt as deployed, the contract
    and the catalog as they are, and the model configured. What the interview,
    a page or the barrier of the trip reads."""
    return l3.Versions.current(model_id)


# --- The input of L3 ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The input of L3 for a trip at one moment: what the model is given
    (``source``, the typed input) and what its answer may name besides it --
    every active photo of the trip and the memories it holds. ``grouping`` is
    the grouping in force the input was taken from."""

    source: l3.Input
    grouping: grouping.Grouping
    assets: frozenset[str]
    memories: frozenset[str]

    @property
    def context(self) -> dict[str, Any]:
        """The input as it is sent, under the keys the specification names."""
        return self.source.context()

    @property
    def shown(self) -> l3.Shown:
        """What a call that gets this input is shown."""
        return l3.shown_of(self.context, assets=self.assets, memories=self.memories)

    def input_hash(self) -> str:
        """What identifies the input of a plan, with its scope and language.
        The memories are not identity: the plan is checked against the ones
        it stands on, not against all the trip holds."""
        return l3.input_hash(self.context)

    def call(self) -> l3.Call:
        """The one call of L3 this input is sent in."""
        return l3.call_of(self.source, assets=self.assets, memories=self.memories)


def snapshot(
    trip,
    l2_versions: l2.Versions,
    *,
    l1_versions: l1.Versions | None = None,
    scope: l3.Scope | None = None,
    spent_steps: int = 0,
    selected_heroes: Sequence[str] = (),
) -> Snapshot:
    """The input in force of L3 for a trip.

    The barriers first: ``AnalysisBlocked`` (409) when a photo has no accepted
    analysis under the versions of L1 in force, ``GroupingBlocked`` (409) when
    the trip has no accepted grouping for the photos and analyses it has now
    under ``l2_versions``. Then what the specification names as the input of
    L3 (spec/03): the topics in force with their photos -- each with the
    description and the objects of its accepted analysis --, the observations
    of those photos, the claims of the trip that still stand, the heroes
    chosen so far (``selected_heroes``; none at the initial plan), the
    requests the trip holds, the allowed components and the budget -- the
    ``max_system_steps`` of the revision of the trip, less what was spent.

    The plan of the whole trip is made under the reserved trip scope; a call
    about a branch names its scope, which must be a topic in force or a
    memory of the trip (``ValueError`` otherwise: that is a mistake of the
    caller, not of a model).
    """
    l1_versions = l1_versions or analysis.versions_in_force()
    held = grouping.barrier(trip, l2_versions, l1_versions=l1_versions)
    kept = analysis.accepted_in_force(trip, l1_versions)
    analyses = list(kept.values())
    seen = services.observation_inputs(trip, analyses)
    found = services.object_inputs(trip, analyses)
    topics = tuple(
        l3.topic(
            str(refs.topic_ref(topic)),
            title=topic.title,
            summary=topic.summary,
            photos=[
                l3.photo(
                    member.asset_ref,
                    description=kept[member.asset_ref].description,
                    objects=[
                        {"id": row["ref"], "label": row["label"]}
                        for row in found.get(member.asset_ref, ())
                    ],
                )
                for member in topic.members
                if not member.object_ref
            ],
        )
        for topic in grouping.topics_in_force(trip)
    )
    assets: list[str] = []
    related: list[dict] = []
    for asset in analysis.active_assets(trip):
        asset_ref = analysis.asset_ref_of(asset)
        assets.append(asset_ref)
        related.extend(
            l3.observation(
                row["ref"],
                asset_ref=row["asset_ref"],
                text=row["text"],
                certainty=row["certainty"],
            )
            for row in seen.get(asset_ref, ())
        )
    heroes = tuple(selected_heroes)
    unknown = [hero for hero in heroes if hero not in assets]
    if unknown:
        raise ValueError("a hero chosen is an active photo of the trip: " + ", ".join(unknown))
    memories = frozenset(services.memory_refs(trip))
    wanted = scope if scope is not None else l3.Scope.trip()
    if wanted.kind == "topic" and wanted.ref not in {topic["id"] for topic in topics}:
        raise ValueError(f"{wanted.ref} is not a topic in force")
    if wanted.kind == "memory" and wanted.ref not in memories:
        raise ValueError(f"{wanted.ref} is not a memory of this trip")
    limits = trips.limits_of(trip)
    return Snapshot(
        source=l3.Input(
            language=trip.language,
            scope=wanted,
            topics=topics,
            related_observations=tuple(related),
            known_claims=tuple(l3.claim(**given) for given in services.claim_inputs(trip)),
            selected_heroes=heroes,
            available_requests=tuple(
                l3.request(**given) for given in services.request_inputs(trip)
            ),
            budget=l3.Budget(
                limits.max_system_steps,
                spent_steps,
                limits.max_initial_funnels,
                wanted.kind == "trip",
            ),
        ),
        grouping=held,
        assets=frozenset(assets),
        memories=memories,
    )


def request_input(
    trip,
    l2_versions: l2.Versions | None = None,
    *,
    l1_versions: l1.Versions | None = None,
    scope: l3.Scope | None = None,
    spent_steps: int = 0,
    selected_heroes: Sequence[str] = (),
    current_plan: Mapping | None = None,
) -> dict[str, Any]:
    """The input of one call of L3 for the trip, as data: the user message is
    this, serialized as one JSON object (``l3.serialize``). The plan of the
    whole trip by default; a call about a branch names its scope and the plan
    the funnels of the trip stand in."""
    found = snapshot(
        trip,
        l2_versions or grouping.versions_in_force(),
        l1_versions=l1_versions,
        scope=scope,
        spent_steps=spent_steps,
        selected_heroes=selected_heroes,
    )
    if current_plan is None:
        return found.context
    return replace(found.source, current_plan=current_plan).context()


# --- Writing a plan ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Applied:
    """What ``apply`` left: the plan, and whether an earlier plan answered
    instead."""

    plan: Plan
    reused: bool


@contextmanager
def _one_writer(trip) -> Iterator[None]:
    """A lock of the database on the plan of a trip, held until the transaction
    around it ends. Two runs that come back from the model together are taken
    one after the other, and each next one finds what the one before wrote."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"travelbook:l3-plan:{trip.id}"],
        )
    yield


def find_accepted(
    trip, *, input_hash: str, prompt_version: str, config_version: str
) -> Plan | None:
    """The accepted plan of the trip for this input and these versions of the
    highest replacement -- the one in force; None when the identity has no
    accepted plan."""
    return (
        Plan.objects.filter(
            trip_id=trip.id,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=ACCEPTED,
        )
        .order_by("-replacement", "created_at")
        .first()
    )


def output_problems(trip, revision: int, response: object, found: Snapshot) -> list[Problem]:
    """What is wrong with an output of L3 for the trip at the revision, against
    the input in force ``found``: every rule of ``interview.l3``, and then
    every reference of a draft against the records of the trip -- a subject and
    a scope that exist, a payload that agrees with the evidence. Read-only: a
    repair gets the chance to fix what would have been refused only after the
    call was paid for."""
    return validate(trip, revision, response, found.shown)


def validate(trip, revision: int, response: object, shown: l3.Shown) -> list[Problem]:
    """What is wrong with an output of L3 for the trip at the revision, for
    what the call was shown (``shown``): every rule of ``interview.l3``, and
    then -- only when those pass, so that the paths name what is there -- the
    references of every draft against the records of the trip. The service
    validators of the job are this (``interview.l3_job.make_validator``)."""
    problems = Problems()
    problems.extend(l3.output_problems(response, shown=shown))
    if problems or not isinstance(response, dict):
        return problems.items
    for f, funnel in enumerate(response["funnels"]):
        # The photos of the scope are read once for the funnel, not once per
        # draft of it.
        scope_photos: set[str] | None = None
        if funnel["scope_kind"] in ("topic", "memory") and any(
            option["claim_drafts"]
            for step in funnel["steps"]
            for variant in step["variants"]
            for option in variant["options"]
        ):
            scope_photos = _scope_photos(
                trip, revision, funnel["scope_kind"], Ref.parse(funnel["scope_ref"])
            )
        for s, step in enumerate(funnel["steps"]):
            for v, variant in enumerate(step["variants"]):
                for o, option in enumerate(variant["options"]):
                    at = f"$.funnels[{f}].steps[{s}].variants[{v}].options[{o}]"
                    for c, draft in enumerate(option["claim_drafts"]):
                        _claim_problems(trip, revision, draft, f"{at}.claim_drafts[{c}]", problems)
                        for member in ("subject_ref", "scope_ref"):
                            if funnel["scope_kind"] in ("topic", "memory") and not subject_in_scope(
                                trip,
                                revision,
                                funnel["scope_kind"],
                                funnel["scope_ref"],
                                draft.get(member),
                                photos=scope_photos,
                            ):
                                problems.add(
                                    f"{at}.claim_drafts[{c}].{member}",
                                    "scope",
                                    f"{draft.get(member)} lies outside the scope of this funnel",
                                )
                    for r, draft in enumerate(option["request_drafts"]):
                        problems.extend(
                            services.request_problems(
                                trip,
                                revision,
                                draft,
                                producer=PRODUCER,
                                draft=True,
                                path=f"{at}.request_drafts[{r}]",
                            )
                        )
    return problems.items


def subject_in_scope(
    trip,
    revision: int,
    scope_kind: str,
    scope_ref: str,
    subject_ref: object,
    photos: set[str] | None = None,
) -> bool:
    """Whether the subject of a claim draft lies in the scope of its funnel.
    One rule judges it on both sides: the session applies it when it stores
    a chosen answer (PR-11), and the validation of a plan applies it here,
    before anything is stored. For a topic funnel the subject is the topic
    itself, a member photo of it, an object that lies in a member photo, or
    an observation made on a member photo; for a memory funnel, the memory
    itself, a topic it stands on, the photos it stands on -- its event and
    context photos and the member photos of its topics -- and the objects
    and the observations on those photos. The reserved trip scope, another
    topic, and a memory outside the funnel are outside. What the trip-scope
    funnel of the trip context drafts is the session's rule to govern (the
    context asks nothing of a photo)."""
    if scope_kind == "trip":
        return True
    try:
        subject = Ref.parse(subject_ref)
        scope = Ref.parse(scope_ref)
    except ValueError:
        return False  # the reference checks refuse it elsewhere
    if subject.kind == "topic":
        # The funnel's own topic, or a topic the memory stands on.
        if scope_kind == "topic":
            return subject == scope
        memory = resolve(trip.id, scope, revision=revision)
        return memory.ok and str(subject) in {str(entry) for entry in memory.record.topic_refs}
    if subject.kind == "memory":
        # The funnel's own memory; in a topic funnel, a memory about the
        # topic -- the subject memory itself stands on it.
        if scope_kind == "memory":
            return subject == scope
        about = resolve(trip.id, subject, revision=revision)
        return about.ok and str(scope) in {str(entry) for entry in about.record.topic_refs}
    if photos is None:
        photos = _scope_photos(trip, revision, scope_kind, scope)
    if subject.kind == "asset":
        return str(subject) in photos
    if subject.kind in ("object", "observation"):
        found = resolve(trip.id, subject, revision=revision)
        return found.ok and getattr(found.record, "asset_ref", None) in photos
    return False


def _scope_photos(trip, revision: int, scope_kind: str, scope: Ref) -> set[str]:
    """The photos a funnel's scope stands on: the member photos of the topic,
    or of a memory -- its event and context photos and the member photos of
    the topics it stands on."""
    if scope_kind == "topic":
        for topic in grouping.topics_in_force(trip):
            if str(refs.topic_ref(topic)) == str(scope):
                return {member.asset_ref for member in topic.members}
        return set()
    memory = resolve(trip.id, scope, revision=revision)
    if not memory.ok:
        return set()
    photos = {
        entry if str(entry).startswith("asset:") else f"asset:{entry}"
        for entry in [*memory.record.event_asset_ids, *memory.record.context_asset_ids]
    }
    standing = set(memory.record.topic_refs)
    for topic in grouping.topics_in_force(trip):
        if str(refs.topic_ref(topic)) in standing:
            photos |= {member.asset_ref for member in topic.members}
    return photos


def _claim_problems(trip, revision: int, draft: Mapping, at: str, problems: Problems) -> None:
    """The subject and the scope of a claim draft are records of this trip (or
    the reserved trip scope), in force and made no later than the revision."""
    reader = Reader(trip.id, revision, None, False, problems)
    reader.ref(draft.get("subject_ref"), KINDS, f"{at}.subject_ref")
    reader.ref(draft.get("scope_ref"), SCOPE_KINDS, f"{at}.scope_ref")


def _local(order: Sequence) -> list[str]:
    return [Ref.parse(text).id for text in order]


def apply(
    trip,
    response: Mapping[str, Any],
    *,
    model_call_ids: Sequence,
    model_id: str,
    prompt_version: str,
    config_version: str,
    expected_revision: int | None = None,
    spent_steps: int = 0,
    selected_heroes: Sequence[str] = (),
    compaction: Mapping[str, int] | None = None,
) -> Applied:
    """Store one output of L3 for the trip, in the revision in force.

    Raises 422 ``invalid_contract`` for an output that is refused and 409 when
    the trip is not at ``expected_revision`` (or was deleted), and the
    barriers of L1 and of L2 when the trip is not grouped as it is now; in
    every case nothing is stored. Nothing a caller says it showed the model is
    believed: the input is read here again, and the answer is checked against
    that.

    When the trip already has an accepted plan for its grouping in force and
    these versions, that one is returned and nothing is written -- a job
    delivered twice stores nothing twice, and the answer of the late delivery
    is not read at all: the plan is looked for under the lock before the
    answer is validated, so a refused answer leaves no failure over a plan
    that stands. Otherwise the new plan takes the place of the one that was
    in force (``supersedes``).
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        if not model_call_ids or any(not isinstance(call, uuid.UUID) for call in model_call_ids):
            raise ValueError("a plan names the calls that made it, by their ids")
        found = snapshot(
            trip,
            grouping.versions_in_force(),
            spent_steps=spent_steps,
            selected_heroes=selected_heroes,
        )
        # The answer is grounded on what was sent, not on the whole input:
        # the rungs of the compaction drop whole items, and a dropped one is
        # not evidence the answer may cite.
        carried = l3.within_budget(found.context)
        sent_shown = l3.shown_of(carried.context, assets=found.assets, memories=found.memories)
        input_hash = found.input_hash()
        again = {
            "input_hash": input_hash,
            "prompt_version": prompt_version,
            "config_version": config_version,
        }
        try:
            # One lock and one savepoint: the database refuses two accepted
            # plans of one identity at one replacement number, and everything
            # of this attempt goes with it. The reuse is decided under the
            # lock, before the answer is read: whatever this delivery
            # carries, the plan that is in force -- the one of the identity
            # with the highest replacement, and out of force by no cause --
            # answers for the input, and one out of force is replaced.
            with _one_writer(trip), transaction.atomic():
                held = find_accepted(trip, **again)
                if held is not None and stale_cause(trip, held) is None:
                    # The plan that stands answers for the input and is in
                    # force: the trip leaves planning_interview on the reuse
                    # path too.
                    complete(trip)
                    return Applied(held, True)
                # A plan of this identity that is out of force is replaced,
                # never reused: the new plan takes the next replacement
                # number, under the writer's lock, and names the plan it
                # replaced.
                replacement = held.replacement + 1 if held is not None else 0
                problems = validate(trip, revision.number, response, sent_shown)
                if problems:
                    raise refusal(problems)
                plan = Plan.objects.create(
                    trip=trip,
                    revision=revision,
                    status=ACCEPTED,
                    input_hash=input_hash,
                    model_call_ids=[str(call) for call in model_call_ids],
                    model_id=model_id,
                    prompt_version=prompt_version,
                    config_version=config_version,
                    active_order=_local(response["active_order"]),
                    backlog_order=_local(response["backlog_order"]),
                    compaction=dict(compaction) if compaction else None,
                    replacement=replacement,
                    supersedes=held or latest(trip),
                )
                _write(trip, plan, revision, response)
                # A replan makes the old invitation identity permanently stale,
                # even before the next fetch. The trip lock is already held.
                session = Session.objects.select_for_update().filter(trip=trip).first()
                if session is not None:
                    Invite.invalidate_pending(session, "stale_interaction", include_waiting=True)
                # The plan is persisted and validated: the interview may
                # begin. Inside the transaction that wrote the plan, so that
                # the phase and the plan are one.
                complete(trip)
                return Applied(plan, False)
        except IntegrityError:
            # A writer that did not take the lock: the database allows one
            # accepted plan per identity and replacement number, and this run
            # keeps what the other wrote -- when that one is in force. A
            # stale one is not reused: the guard stays, the error goes to the
            # runner, and the next attempt replaces.
            held = find_accepted(trip, **again)
            if held is None or stale_cause(trip, held) is not None:
                raise
            # The plan that stands answers here too: the trip leaves
            # planning_interview on this reuse path as on the others.
            complete(trip)
            return Applied(held, True)


def _write(trip, plan: Plan, revision, response: Mapping) -> None:
    """The records of an accepted output: the funnels with their stages and
    the variants of each stage, in the order of the output. Inside the
    transaction of ``apply``. Nothing else is written: no evidence, no claim,
    no memory, no request. Every reference is stored canonical
    (``core.refs.Ref.parse``): the answer was matched on the parsed
    references, and one record has one spelling."""
    funnels: list[Funnel] = []
    stages: list[Stage] = []
    variants: list[QuestionVariant] = []
    for position, item in enumerate(response["funnels"]):
        funnel = Funnel(
            trip=trip,
            revision=revision,
            plan=plan,
            local_id=item["local_id"],
            scope_kind=item["scope_kind"],
            scope_ref=str(Ref.parse(item["scope_ref"])),
            title=item["title"],
            information_goal=item["information_goal"],
            position=position,
        )
        funnels.append(funnel)
        for step in sorted(item["steps"], key=lambda step: step["stage"]):
            default = next(
                variant for variant in step["variants"] if not variant["guard_option_ids"]
            )
            stage = Stage(
                trip=trip,
                revision=revision,
                funnel=funnel,
                stage=step["stage"],
                question=default["question"] or "",
            )
            stages.append(stage)
            for place, variant in enumerate(step["variants"]):
                variants.append(
                    QuestionVariant(
                        trip=trip,
                        revision=revision,
                        funnel=funnel,
                        stage=stage,
                        position=place,
                        local_id=variant["id"],
                        guard_option_ids=list(variant["guard_option_ids"]),
                        kind=variant["kind"],
                        question=variant["question"] or "",
                        options=[_written_option(option) for option in variant["options"]],
                        photo_ids=[str(Ref.parse(photo)) for photo in variant["photo_ids"]],
                        photo_context_only=variant["photo_context_only"],
                        next_stage=variant["next_stage"],
                    )
                )
    Funnel.objects.bulk_create(funnels)
    Stage.objects.bulk_create(stages)
    QuestionVariant.objects.bulk_create(variants)


def _written(value: object, ref: bool) -> object:
    """The value as it is stored: under a member that names references
    (``contracts.checks.REF_KEYS``), a string is a reference, and is stored
    canonical (``Ref.parse``) -- here, not at the choice of the option
    (PR-11). Every other string is text, and stays what it was. The
    references were validated, and every one of them parses."""
    if isinstance(value, dict):
        return {key: _written(item, key in REF_KEYS) for key, item in value.items()}
    if isinstance(value, list):
        return [_written(item, ref) for item in value]
    if ref and isinstance(value, str):
        return str(Ref.parse(value))
    return value


def _written_option(option: Mapping) -> dict:
    """The option as it is stored: the members the validated response gave
    (``OPTION_MEMBERS``), with the references of its drafts canonical."""
    return {
        name: _written(option[name], name in REF_KEYS) for name in OPTION_MEMBERS if name in option
    }


# --- The branch of an interview (PR-14) ---------------------------------------


def branch_problems(
    response: object, scope: l3.Scope, taken: frozenset[str] = frozenset()
) -> list[Problem]:
    """What a branch answer may not hold beyond the contract of L3: the
    targeted call plans exactly one funnel, about the scope the dispatch asked
    it under, and no trip context and no backlog; and its funnel is not named
    like a funnel of the plan in force (``taken``), which would leave
    ``funnel:<id>`` naming two funnels (PR-14). A branch is one funnel, and
    the dispatch reserved the counters of one branch for it; a funnel about
    anything else would ask about what nobody reserved it for."""
    problems = Problems()
    if not isinstance(response, dict):
        return problems.items
    listed = response.get("funnels")
    listed = listed if isinstance(listed, list) else []
    for index, funnel in enumerate(listed):
        if not isinstance(funnel, dict):
            continue  # the contract says so; here it only has to be readable
        if funnel.get("scope_kind") != scope.kind or funnel.get("scope_ref") != scope.ref:
            problems.add(
                f"$.funnels[{index}].scope_ref",
                "branch_scope",
                f"a branch is one funnel about {scope.ref}, not about {funnel.get('scope_ref')}",
            )
        local = funnel.get("local_id")
        if isinstance(local, str) and local in taken:
            problems.add(
                f"$.funnels[{index}].local_id",
                "branch_local_id",
                f"a branch funnel is not {local}: the plan in force has a funnel of that id",
            )
    active = response.get("active_order")
    active = active if isinstance(active, list) else []
    if (
        len(listed) != 1
        or not isinstance(listed[0], dict)
        or active != [f"funnel:{listed[0].get('local_id')}"]
    ):
        problems.add(
            "$.active_order",
            "branch_scope",
            "a branch plans exactly one funnel, and it is the one it was asked about",
        )
    if response.get("backlog_order"):
        problems.add("$.backlog_order", "branch_scope", "a branch has no backlog")
    return problems.items


def branch_input_hash(found: Snapshot, *, new_goal: str, parent_memory_ref: str) -> str:
    """What a branch plan is known by: the input of its call -- the scope, the
    budget, the language -- together with the goal and the memory parent the
    dispatch asked it under. Two branches about one scope whose goals differ
    are two plans: each asks the person something of its own (third round)."""
    source = replace(found.source, new_goal=new_goal, parent_memory_ref=parent_memory_ref)
    return l3.input_hash(source.context())


def apply_branch(
    trip,
    response: Mapping[str, Any],
    *,
    scope: l3.Scope,
    new_goal: str,
    parent_memory_ref: str,
    model_call_ids: Sequence,
    model_id: str,
    prompt_version: str,
    config_version: str,
    expected_revision: int | None = None,
    spent_steps: int = 0,
    selected_heroes: Sequence[str] = (),
) -> Applied:
    """Store one output of the targeted call of L3 -- the branch an action of
    L4 asked for (PR-14) -- as its own accepted plan of the trip, in the
    revision in force.

    A branch is a plan in the shape of any other: versioned, written once,
    its funnels, stages and variants as the validated response gave them. It
    is nobody's plan in force: its input is the branch's scope, so the plan
    the interview runs on keeps its force, and the session follows the branch
    from where it stands. It supersedes nothing; it leaves with its trip.

    Raises 422 ``invalid_contract`` for an output that is refused and 409 when
    the trip is not at ``expected_revision`` (or was deleted); in every case
    nothing is stored. A job delivered twice finds the branch that was applied
    for the same scope, goal and versions and writes nothing.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        if not model_call_ids or any(not isinstance(call, uuid.UUID) for call in model_call_ids):
            raise ValueError("a plan names the calls that made it, by their ids")
        found = snapshot(
            trip,
            grouping.versions_in_force(),
            scope=scope,
            spent_steps=spent_steps,
            selected_heroes=selected_heroes,
        )
        problems = output_problems(trip, revision.number, response, found)
        departed = in_force(trip)
        if departed is None:
            # The database refuses a branch that names no plan it departed
            # from (``interview_plan_branch``): a branch is planned under the
            # plan of the trip that asked for it. The handler refuses this
            # before its call (409); a writer that arrives without it is
            # refused here, with a name -- never the database's error
            # (third round).
            raise ApiError(
                "branch_without_plan",
                "A branch names the plan of the trip it departed from; "
                "the trip is not planned as it is now.",
                CONFLICT,
            )
        problems.extend(
            branch_problems(
                response,
                scope,
                taken=frozenset(departed.funnels.values_list("local_id", flat=True)),
            )
        )
        if problems:
            raise refusal(problems)

        again = {
            "input_hash": branch_input_hash(
                found, new_goal=new_goal, parent_memory_ref=parent_memory_ref
            ),
            "prompt_version": prompt_version,
            "config_version": config_version,
        }
        try:
            # One lock and one savepoint, as ``apply`` takes: the same lock the
            # plan of the whole trip writes under, so a branch and a replan
            # never write at once.
            with _one_writer(trip), transaction.atomic():
                held = find_accepted(trip, **again)
                if held is not None:
                    return Applied(held, True)
                plan = Plan.objects.create(
                    trip=trip,
                    revision=revision,
                    status=ACCEPTED,
                    # The mark only this function writes: the plan is a
                    # branch, and it names the plan of the trip it departed
                    # from -- the plan in force now, under the versions in
                    # force. The database refuses a branch without it
                    # (``interview_plan_branch``).
                    kind=Plan.Kind.BRANCH,
                    branched_from=departed,
                    input_hash=again["input_hash"],
                    model_call_ids=[str(call) for call in model_call_ids],
                    model_id=model_id,
                    prompt_version=prompt_version,
                    config_version=config_version,
                    active_order=_local(response["active_order"]),
                    backlog_order=_local(response["backlog_order"]),
                )
                _write(trip, plan, revision, response)
                return Applied(plan, False)
        except IntegrityError:
            # A writer that did not take the lock: the database still allows
            # one accepted plan for the input, and this run keeps what the
            # other wrote.
            held = find_accepted(trip, **again)
            if held is None:
                raise
            return Applied(held, True)


def branch_funnel(trip, plan_id, local_id: str) -> Funnel | None:
    """The funnel a branch plan planned, as the dispatch of the interview
    reads it when the targeted call has answered (PR-14). None when the plan
    is not the trip's or holds no funnel by that local id. Reads only."""
    return Funnel.objects.filter(plan_id=plan_id, plan__trip_id=trip.id, local_id=local_id).first()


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
    targeted: bool = False,
) -> Plan:
    """Keep why one attempt on the plan of a trip failed, in the revision in
    force. A failure is a row of its own and never touches an accepted plan.
    What was sent is kept when something was sent; None means nothing was.
    A failed targeted attempt is stamped as one (``targeted``): a branch row
    that names no plan it departed from -- it never was the plan of the trip,
    and ``_why`` does not name it for the trip (third round)."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return Plan.objects.create(
            trip=trip,
            revision=revision,
            status=FAILED,
            kind=Plan.Kind.BRANCH if targeted else Plan.Kind.ROOT,
            input_hash=input_hash or "",
            model_call_ids=[str(call) for call in model_call_ids],
            model_id=model_id,
            prompt_version=prompt_version,
            config_version=config_version,
            failure=dict(failure),
        )


# --- What is in force, and what a person reads --------------------------------


def latest(trip) -> Plan | None:
    """The plan of the whole trip that was applied last; None when the trip
    has none. A branch (``apply_branch``) is nobody's plan in force (PR-14):
    what is in force, what the page reads and what a later plan supersedes are
    the plans of the whole trip alone."""
    return (
        Plan.objects.filter(trip_id=trip.id, status=ACCEPTED, kind=Plan.Kind.ROOT)
        .order_by("-created_at")
        .first()
    )


def _over_the_cap(trip, plan: Plan | None) -> bool:
    """Whether the plan holds more funnels active than the revision in force
    admits -- more funnels than ``max_initial_funnels``, or more steps than
    ``max_system_steps`` (the trip context of the plan counted as the write
    counted it): it was made under a richer revision, and the interview
    starts only from a plan that fits the budget its revision keeps."""
    if plan is None:
        return False
    limits = trips.limits_of(trip)
    steps = len(plan.active_order) * l3.STEPS_PER_FUNNEL
    if plan.funnels.filter(scope_kind="trip").exists():
        steps += l3.STEPS_PER_FUNNEL
    return len(plan.active_order) > limits.max_initial_funnels or steps > limits.max_system_steps


def _standing(trip, ref: str, plan: Plan) -> bool:
    """Whether the reference is a record of the trip, in force and made no
    later than the revision the plan was written in."""
    return resolve(trip.id, Ref.parse(ref), revision=plan.revision.number).ok


def _standing_memories(trip, plan: Plan) -> bool:
    """Whether every memory the plan stands on is still in force: a funnel
    scoped to one, or a reference inside one of its drafts. A memory that is
    gone or was corrected takes the plan out of force; the memories the
    interview records after the plan do not -- they arrive at the boundaries
    of the interview by design (spec/01), and new material is added by a
    targeted call of L3, not by a replan."""
    for funnel in plan.funnels.prefetch_related("stages__variants"):
        if funnel.scope_kind == "memory" and not _standing(trip, funnel.scope_ref, plan):
            return False
        for option in (
            variant.options for stage in funnel.stages.all() for variant in stage.variants.all()
        ):
            for key, value, _at, _container, _draft in members(option):
                if key not in REF_KEYS:
                    continue
                for text in value if isinstance(value, list) else [value]:
                    if not isinstance(text, str):
                        continue
                    if Ref.parse(text).kind == "memory" and not _standing(trip, text, plan):
                        return False
    return True


def stale_cause(trip, plan: Plan | None) -> str | None:
    """Why a written plan is out of force, or None when it stands: ``cap``
    when the revision in force keeps a lower budget, ``memory`` when it
    stands on a memory that is gone or was corrected. The gate every reuse
    site asks: a plan that is out of force is replaced, never reused."""
    if plan is None:
        return None
    if _over_the_cap(trip, plan):
        return "cap"
    if not _standing_memories(trip, plan):
        return "memory"
    return None


def _matching(trip, versions: l3.Versions, **given) -> tuple[Snapshot, Plan | None] | None:
    """The input in force and the accepted plan that was made for it under
    ``versions``; None when the grouping in force cannot be established -- a
    photo is not analysed, or the photos are not grouped as they are now. A
    plan over the cap of the revision in force, or one that stands on a
    memory that is gone or was corrected, is out of force."""
    try:
        found = snapshot(trip, grouping.versions_in_force(), **given)
    except (analysis.AnalysisBlocked, grouping.GroupingBlocked):
        return None
    plan = find_accepted(
        trip,
        input_hash=found.input_hash(),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    return found, (None if stale_cause(trip, plan) else plan)


def in_force(trip, *, expected_revision: int | None = None) -> Plan | None:
    """The plan in force of the trip -- the accepted plan for the grouping the
    trip holds now, under the versions in force -- or None when there is none:
    none was made, or the trip is not grouped as it is now. 409 when the trip
    is not at ``expected_revision``. Reads only."""
    trips.revision_in_force(trip, expected_revision=expected_revision)
    held = _matching(trip, versions_in_force())
    return held[1] if held is not None else None


class PlanningBlocked(ApiError):
    """The barrier of L3: the trip has no plan for the grouping it holds now
    under the versions in force, so the interview does not start. Not
    retryable as it is: what is run again is the plan itself. A stale plan
    says why: the lowered cap of the revision in force, a memory it stands on
    that is gone or was corrected, or the photos as they are now."""

    MESSAGES: Mapping[str, str] = {
        "missing": "The interview of the trip is not planned yet.",
        "cap": "The plan of the interview does not fit the budget its revision keeps.",
        "memory": ("The plan of the interview stands on a memory that is gone or was corrected."),
        "grouping": ("The interview of the trip is not planned for its photos as they are now."),
    }

    def __init__(self, reason: str, cause: str | None = None):
        message = self.MESSAGES[cause] if cause else self.MESSAGES[reason]
        details = {"reason": reason, **({"cause": cause} if cause else {})}
        super().__init__(
            "not_planned" if reason == "missing" else "plan_stale",
            message,
            CONFLICT,
            details,
            retryable=False,
        )


def barrier(trip, versions: l3.Versions) -> Plan:
    """The plan in force of the trip, or ``PlanningBlocked``. It passes when
    the accepted plan for the grouping the trip holds now, under the versions
    in force, exists (``AnalysisBlocked`` and ``GroupingBlocked`` first, when a
    photo is not analysed or the photos are not grouped as they are now). The
    revision is read from the database first, so that the input is taken from
    the revision the trip is in now, not from the caller's instance."""
    trips.revision_in_force(trip)
    found = snapshot(trip, grouping.versions_in_force())
    plan = find_accepted(
        trip,
        input_hash=found.input_hash(),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    if plan is None:
        if latest(trip) is None:
            raise PlanningBlocked("missing")
        raise PlanningBlocked("stale", "grouping")
    cause = stale_cause(trip, plan)
    if cause is not None:
        raise PlanningBlocked("stale", cause)
    return plan


def overview(trip, versions: l3.Versions) -> dict[str, Any]:
    """The plan of the trip as the API and the page send it: what is in force,
    whether it is still about the photos the trip has now, the budget, the
    two orders and the funnels by their local IDs, and the last failure if it
    is newer than the plan. The revision is read from the database first; a
    trip that is not grouped as it is now has a plan in no force, and says so
    under ``grouping``. Reads only otherwise."""
    trips.revision_in_force(trip)
    held = _matching(trip, versions)
    newest = latest(trip)
    payload: dict[str, Any] = {
        "trip_id": str(trip.id),
        "revision": trip.current_revision,
        "prompt_version": versions.prompt_version,
        "config_version": versions.config_version,
        "state": "none",
        "grouping": "ok" if held is not None else "blocked",
        "plan_id": None,
        "made_in_revision": None,
        "up_to_date": False,
        "budget": held[0].source.budget.data() if held is not None else None,
        "funnels": 0,
        "active_order": [],
        "backlog_order": [],
        "scopes": [],
        "compaction": None,
        "failure": _why(trip, newest),
    }
    if newest is None:
        return payload
    plan = held[1] if held is not None else None
    in_force_now = plan is not None
    if not in_force_now:
        plan = newest
    funnels = list(plan.funnels.order_by("position"))
    payload.update(
        {
            "state": "current" if in_force_now else "stale",
            "plan_id": str(plan.id),
            "made_in_revision": plan.revision.number,
            "up_to_date": (plan.prompt_version, plan.config_version)
            == (versions.prompt_version, versions.config_version),
            "funnels": len(funnels),
            "active_order": list(plan.active_order),
            "backlog_order": list(plan.backlog_order),
            "compaction": plan.compaction,
            "scopes": [
                {
                    "local_id": funnel.local_id,
                    "scope_kind": funnel.scope_kind,
                    "scope_ref": funnel.scope_ref,
                    "title": funnel.title,
                }
                for funnel in funnels
            ],
        }
    )
    return payload


def _why(trip, newest: Plan | None) -> dict[str, Any] | None:
    """Why a failed attempt on the plan of the whole trip failed, in the shape
    that is safe to show: the last one, when it is newer than the plan applied
    last. The attempts of a branch are the branch's (ADR-0043): their rows are
    stamped as branches and are not the failure the page names."""
    failure = (
        Plan.objects.filter(trip_id=trip.id, status=FAILED, kind=Plan.Kind.ROOT)
        .order_by("-created_at")
        .first()
    )
    if failure is None or (newest is not None and failure.created_at <= newest.created_at):
        return None
    return {"code": failure.failure.get("code"), "message": failure.failure.get("message")}


# --- What the interview reads ------------------------------------------------


def variant_data(variant: QuestionVariant) -> dict[str, Any]:
    """One variant as the interview reads it (PR-11): ``{id, guard_option_ids,
    kind, question, options, photo_ids, photo_context_only, next_stage}``,
    with each option as the validated response gave it. The drafts are data:
    nothing of them is a record."""
    return {
        "id": variant.local_id,
        "guard_option_ids": list(variant.guard_option_ids),
        "kind": variant.kind,
        "question": variant.question or None,
        "options": [dict(option) for option in variant.options],
        "photo_ids": list(variant.photo_ids),
        "photo_context_only": variant.photo_context_only,
        "next_stage": variant.next_stage,
    }


def _variants(funnel: Funnel, stage: int) -> list[QuestionVariant]:
    return list(
        QuestionVariant.objects.filter(funnel=funnel, stage__stage=stage).order_by("position")
    )


def stage_data(funnel: Funnel, stage: int) -> list[dict[str, Any]]:
    """The variants of one stage of a funnel, in the order the model gave
    them, each in the shape PR-11 reads (``variant_data``). A stage the
    funnel does not hold is 409 ``no_such_stage``, as ``variant_for``
    answers: a caller's mistake is never an empty stage."""
    rows = _variants(funnel, stage)
    if not rows:
        raise ApiError(
            "no_such_stage",
            "The funnel has no such stage.",
            CONFLICT,
            {"stage": stage},
        )
    return [variant_data(variant) for variant in rows]


def variant_for(funnel: Funnel, stage: int, chosen_option_ids: Iterable[str]) -> QuestionVariant:
    """The variant of ``stage`` that the interview asks a person who chose
    ``chosen_option_ids`` in the earlier stages of the same funnel: the first
    variant of the stage whose guard is fully satisfied by what was chosen,
    and otherwise the default. A pure evaluation: nothing is written.

    Only what the person chose among the options of the stages before this one
    in this funnel counts, so an option of another funnel or of a later stage
    satisfies no guard. That two variants of one stage guard on the same
    options cannot happen: ``interview.l3`` refuses it before a plan is
    stored. A stage the plan does not hold is 409 ``no_such_stage`` -- a
    caller's mistake, never guessed at.
    """
    earlier: set[str] = set()
    for variant in QuestionVariant.objects.filter(funnel=funnel, stage__stage__lt=stage).order_by(
        "stage__stage", "position"
    ):
        earlier.update(option["id"] for option in variant.options)
    chosen = set(chosen_option_ids) & earlier
    rows = _variants(funnel, stage)
    if not rows:
        raise ApiError(
            "no_such_stage",
            "The funnel has no such stage.",
            CONFLICT,
            {"stage": stage},
        )
    default: QuestionVariant | None = None
    for variant in rows:
        if variant.guard_option_ids:
            if set(variant.guard_option_ids) <= chosen:
                return variant
        elif default is None:
            default = variant
    if default is None:
        # Cannot happen for a plan that passed: refused, not guessed.
        raise ValueError(f"stage {stage} of {funnel} has no default variant")
    return default


def funnels_of(plan: Plan) -> dict[str, list[Funnel]]:
    """The displayed funnels of a plan as its two orders hold them:
    ``{"active": [...], "backlog": [...]}``, the rows in the order of each
    order -- what the interview (PR-11) walks is ``active``. The trip context
    is in neither. A stored plan names only funnels it holds; an order that
    names anything else is a plan that was not written here, and is refused,
    not skipped."""
    rows = {funnel.local_id: funnel for funnel in plan.funnels.all()}
    held: dict[str, list[Funnel]] = {}
    for name, order in (("active", plan.active_order), ("backlog", plan.backlog_order)):
        listed = []
        for local in order:
            funnel = rows.get(local)
            if funnel is None:
                raise ValueError(f"{local} of {name}_order is not a funnel of this plan")
            listed.append(funnel)
        held[name] = listed
    return held


def complete(trip) -> None:
    """The plan is persisted and validated: the interview begins. The trip
    leaves ``planning_interview``, and this function is the authority of the
    move (the architecture review, section 4). The phase is read from the
    row of the trip, not from the instance in the hand. A trip that is not
    waiting for its plan -- the interview has begun, or a replan is written
    while a person answers -- stays where it is: no phase moves twice."""
    if trips.phase_of(trip) == trips.Phase.PLANNING_INTERVIEW:
        trip.phase = trips.Phase.PLANNING_INTERVIEW
        trips.move_phase(trip, "planning", trips.Phase.INTERVIEWING)
        trip.save(update_fields=["phase"])


__all__ = [
    "ACCEPTED",
    "FAILED",
    "OPTION_MEMBERS",
    "PRODUCER",
    "Applied",
    "PlanningBlocked",
    "Snapshot",
    "apply",
    "apply_branch",
    "barrier",
    "branch_funnel",
    "branch_input_hash",
    "branch_problems",
    "complete",
    "find_accepted",
    "funnels_of",
    "in_force",
    "latest",
    "output_problems",
    "overview",
    "record_failure",
    "request_input",
    "snapshot",
    "stage_data",
    "stale_cause",
    "validate",
    "variant_data",
    "variant_for",
    "versions_in_force",
]
