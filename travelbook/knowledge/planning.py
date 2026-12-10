"""The plan of the interview: what L3 made for a trip, and the only code that
writes it.

Every function names the trip. ``apply`` writes one plan in the revision in
force and in one transaction: the plan -- versioned as a grouping is --, its
funnels, their stages, their variants and the two orders. A result made for
another revision gets 409 and nothing is stored. The output is checked here
again, against what the trip holds now and not against what a caller says was
shown: every rule of ``knowledge.l3``, and then every reference of a draft
against the records of the trip.

The barriers come first. A plan is made for accepted analyses and an accepted
grouping: ``snapshot`` passes the barrier of L1 and the barrier of L2
(``knowledge.analysis``, ``knowledge.grouping``) before it reads anything, and
``barrier`` here is what the interview waits for (spec/01).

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
row being changed. A plan that a command of the person named
(``knowledge.corrections``) is out of force besides: it stands for a corpus
the person corrected, so ``in_force`` answers None for it, the barrier names
the cause ``corrected``, and ``apply`` does not reuse it -- the interview is
planned again (PR-11), nothing replaces the plan here.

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
from typing import Any, ClassVar

from django.db import IntegrityError, connection, transaction

from travelbook.catalog import services as catalog
from travelbook.contracts.checks import SCOPE_KINDS
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError
from travelbook.core.refs import KINDS, Ref
from travelbook.knowledge import analysis, corrections, grouping, l1, l2, l3, refs, services
from travelbook.knowledge.models import (
    Claim,
    Funnel,
    Memory,
    ObjectCandidate,
    Observation,
    Plan,
    Stage,
    Variant,
)
from travelbook.trips import services as trips

PRODUCER = "L3"

ACCEPTED = Plan.Status.ACCEPTED
FAILED = Plan.Status.FAILED

# The members of an option that are kept, as the validated response gave them.
OPTION_MEMBERS = ("id", "label", "status", "claim_drafts", "request_drafts")

# What the 422 ``plan_input`` message names of the heroes that are no assets
# of the input: a fixed count of them, each cut to a fixed length -- the
# strings are the caller's, and the message is caller-visible (F9). The
# details carry the heroes whole.
HEROES_NAMED = 5
HERO_NAMED_MAX_LENGTH = 80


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
        """What identifies the input of a plan, with its scope and language."""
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
    requests of the trip that can still be chosen (the catalog's own, F1), the
    allowed components and the budget -- the ``max_system_steps`` of the
    revision of the trip, less what was spent.
    What the person excluded (``knowledge.corrections.state``) stands out of
    it all: the photo out of the topic lists, out of the assets the call may
    name, and with its observations out of the related ones (F2), the claim
    out of the known claims -- a claim that names an excluded record as its
    subject or its scope stands out too (L2) --, the memory out of the
    memories -- an excluded memory is no scope of a branch, for it stands for
    a corpus the person barred from the book --, and a request that names an
    excluded record out of the available ones (L2).

    The plan of the whole trip is made under the reserved trip scope; a call
    about a branch names its scope, which must be a topic in force or a
    memory of the trip (``ValueError`` otherwise: that is a mistake of the
    caller, not of a model). A hero the trip cannot show -- an active photo it
    is, so an excluded one is none -- is the named refusal ``plan_input``, not
    retryable (L6): no call is paid for an input that makes no valid plan.
    """
    barred = corrections.state(trip).excluded
    l1_versions = l1_versions or analysis.versions_in_force()
    held = grouping.barrier(trip, l2_versions, l1_versions=l1_versions)
    kept = analysis.accepted_in_force(trip, l1_versions)
    analyses = list(kept.values())
    seen: dict[str, list[dict]] = {}
    for row in Observation.objects.filter(analysis__in=analyses, active=True).order_by(
        "created_at", "pk"
    ):
        seen.setdefault(row.asset_ref, []).append(
            l3.observation(
                str(refs.observation_ref(row)),
                asset_ref=row.asset_ref,
                text=row.text,
                certainty=row.certainty,
            )
        )
    found: dict[str, list[dict]] = {}
    for row in ObjectCandidate.objects.filter(analysis__in=analyses, active=True).order_by(
        "created_at", "pk"
    ):
        found.setdefault(row.asset_ref, []).append(
            {"id": str(refs.object_ref(row)), "label": row.label}
        )
    topics = tuple(
        l3.topic(
            str(refs.topic_ref(topic)),
            title=topic.title,
            summary=topic.summary,
            photos=[
                l3.photo(
                    member.asset_ref,
                    description=kept[member.asset_ref].description,
                    objects=found.get(member.asset_ref, ()),
                )
                for member in topic.members
                if not member.object_ref and member.asset_ref not in barred
            ],
        )
        for topic in grouping.topics_in_force(trip)
    )
    assets: list[str] = []
    related: list[dict] = []
    for asset in analysis.active_assets(trip):
        asset_ref = analysis.asset_ref_of(asset)
        if asset_ref in barred:
            continue  # the person excluded it: no call is paid on what the book may not use (F2)
        assets.append(asset_ref)
        related.extend(seen.get(asset_ref, ()))
    heroes = tuple(selected_heroes)
    unknown = [hero for hero in heroes if hero not in assets]
    if unknown:
        # Not a mistake of the caller to be asked again (L6): a hero that is
        # no asset of the input -- an excluded photo, a removed one -- makes no
        # valid plan, and the refusal says so without a retry. The message is
        # bounded: a fixed count of the caller's strings, each cut (F9); the
        # details carry the heroes whole.
        named = [hero[:HERO_NAMED_MAX_LENGTH] for hero in unknown[:HEROES_NAMED]]
        more = len(unknown) - len(named)
        raise ApiError(
            "plan_input",
            "a hero chosen is an active photo of the trip: "
            + ", ".join(named)
            + (f"; and {more} more" if more else ""),
            UNPROCESSABLE,
            {"heroes": unknown},
            retryable=False,
        )
    memories = frozenset(
        str(refs.memory_ref(memory))
        for memory in Memory.objects.filter(trip_id=trip.id, active=True)
        if str(refs.memory_ref(memory)) not in barred
    )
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
            known_claims=tuple(_claims(trip, barred)),
            selected_heroes=heroes,
            available_requests=tuple(_requests(trip, barred)),
            budget=l3.Budget(limits.max_system_steps, spent_steps),
        ),
        grouping=held,
        assets=frozenset(assets),
        memories=memories,
    )


def _claims(trip, barred: frozenset[str]) -> Iterator[dict]:
    for claim in (
        Claim.objects.filter(trip_id=trip.id)
        .exclude(status=Claim.Status.RETRACTED)
        .order_by("created_at", "pk")
    ):
        # What the person excluded stands out, and so does a claim that names
        # an excluded record as its subject or its scope (L2): an answer that
        # echoed it would name what no call may use.
        if (
            str(refs.claim_ref(claim)) in barred
            or claim.subject_ref in barred
            or claim.scope_ref in barred
        ):
            continue
        yield l3.claim(
            str(refs.claim_ref(claim)),
            subject_ref=claim.subject_ref,
            scope_ref=claim.scope_ref,
            predicate=claim.predicate,
            value=claim.value,
            status=claim.status,
        )


def _requests(trip, barred: frozenset[str]) -> Iterator[dict]:
    # One definition, the catalog's own (F1): only a request that can still be
    # chosen -- the status a snapshot of L5 carries -- is available, so a
    # request the closure of a command took out of the book rides no more.
    for asked in catalog.selectable(trip):
        # What the exclusion bars stands out of the input (L2): a request that
        # names an excluded record -- as its subject, its scope or among its
        # sources, the reach a command reads -- is no available one.
        if (
            asked.subject_ref in barred
            or asked.scope_ref in barred
            or barred & set(asked.source_refs)
        ):
            continue
        yield l3.request(
            str(services.ref_of(asked)),
            component_type=asked.type,
            role=asked.role,
            subject_ref=asked.subject_ref,
            scope_ref=asked.scope_ref,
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
    """The accepted plan of the trip for this input and these versions,
    whichever revision it was made in; None when there is none."""
    return (
        Plan.objects.filter(
            trip_id=trip.id,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=ACCEPTED,
        )
        .order_by("created_at")
        .first()
    )


def output_problems(trip, revision: int, response: object, found: Snapshot) -> list[Problem]:
    """What is wrong with an output of L3 for the trip at the revision, against
    the input in force ``found``: every rule of ``knowledge.l3``, and then
    every reference of a draft against the records of the trip -- a subject and
    a scope that exist, a payload that agrees with the evidence. Read-only: a
    repair gets the chance to fix what would have been refused only after the
    call was paid for."""
    return validate(trip, revision, response, found.shown)


def validate(trip, revision: int, response: object, shown: l3.Shown) -> list[Problem]:
    """What is wrong with an output of L3 for the trip at the revision, for
    what the call was shown (``shown``): every rule of ``knowledge.l3``, and
    then -- only when those pass, so that the paths name what is there -- the
    references of every draft against the records of the trip, the excluded
    ones included (L2: both readers of the drafts hold the set). The service
    validators of the job are this (``knowledge.l3_job.make_validator``)."""
    problems = Problems()
    problems.extend(l3.output_problems(response, shown=shown))
    if problems or not isinstance(response, dict):
        return problems.items
    barred = corrections.state(trip).excluded
    for f, funnel in enumerate(response["funnels"]):
        for s, step in enumerate(funnel["steps"]):
            for v, variant in enumerate(step["variants"]):
                for o, option in enumerate(variant["options"]):
                    at = f"$.funnels[{f}].steps[{s}].variants[{v}].options[{o}]"
                    for c, draft in enumerate(option["claim_drafts"]):
                        _claim_problems(
                            trip, revision, draft, f"{at}.claim_drafts[{c}]", problems, barred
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
                                barred=barred,
                            )
                        )
    return problems.items


def _claim_problems(
    trip, revision: int, draft: Mapping, at: str, problems: Problems, barred: frozenset[str]
) -> None:
    """The subject and the scope of a claim draft are records of this trip (or
    the reserved trip scope), in force, made no later than the revision, and
    named by no exclusion (L2)."""
    reader = Reader(trip.id, revision, None, False, problems)
    reader.ref(draft.get("subject_ref"), KINDS, f"{at}.subject_ref")
    reader.ref(draft.get("scope_ref"), SCOPE_KINDS, f"{at}.scope_ref")
    for name in ("subject_ref", "scope_ref"):
        text = draft.get(name)
        if not isinstance(text, str):
            continue
        try:
            ref = Ref.parse(text)
        except ValueError:
            continue  # written wrongly: the envelope says so
        # The reference the reader returns, not the raw text (F3): an id
        # spelled upper-cased or unhyphenated names the record all the same.
        if str(ref) in barred:
            problems.add(f"{at}.{name}", "ref", f"{ref} is a record the person excluded")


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
    delivered twice stores nothing twice. A plan a command of the person named
    is never reused (SN2): it stands for a corpus the person corrected, and
    the attempt is refused ``plan_stale`` naming ``corrected`` -- the
    interview is planned again, nothing replaces the plan here. Otherwise the
    new plan takes the place of the one that was in force (``supersedes``).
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
        problems = output_problems(trip, revision.number, response, found)
        if problems:
            raise refusal(problems)

        input_hash = found.input_hash()
        again = {
            "input_hash": input_hash,
            "prompt_version": prompt_version,
            "config_version": config_version,
        }
        named = named_plans(trip)
        try:
            # One lock and one savepoint: the database refuses a second
            # accepted plan for the same input and versions, and everything of
            # this attempt goes with it.
            with _one_writer(trip), transaction.atomic():
                held = find_accepted(trip, **again)
                if held is not None:
                    if held.id in named:
                        raise PlanningBlocked("corrected")
                    return Applied(held, True)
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
                    supersedes=latest(trip),
                )
                _write(trip, plan, revision, response)
                return Applied(plan, False)
        except IntegrityError:
            # A writer that did not take the lock: the database still allows
            # one accepted plan, and this run keeps what the other wrote --
            # unless what the other wrote is a plan a command of the person
            # named; that one is out of force (SN2).
            held = find_accepted(trip, **again)
            if held is None:
                raise
            if held.id in named:
                raise PlanningBlocked("corrected") from None
            return Applied(held, True)


def _write(trip, plan: Plan, revision, response: Mapping) -> None:
    """The records of an accepted output: the funnels with their stages and
    the variants of each stage, in the order of the output. Inside the
    transaction of ``apply``. Nothing else is written: no evidence, no claim,
    no memory, no request."""
    funnels: list[Funnel] = []
    stages: list[Stage] = []
    variants: list[Variant] = []
    for position, item in enumerate(response["funnels"]):
        funnel = Funnel(
            trip=trip,
            revision=revision,
            plan=plan,
            local_id=item["local_id"],
            scope_kind=item["scope_kind"],
            scope_ref=item["scope_ref"],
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
                    Variant(
                        trip=trip,
                        revision=revision,
                        funnel=funnel,
                        stage=stage,
                        position=place,
                        local_id=variant["id"],
                        guard_option_ids=list(variant["guard_option_ids"]),
                        kind=variant["kind"],
                        question=variant["question"] or "",
                        options=[
                            {name: option[name] for name in OPTION_MEMBERS}
                            for option in variant["options"]
                        ],
                        photo_ids=list(variant["photo_ids"]),
                        photo_context_only=variant["photo_context_only"],
                        next_stage=variant["next_stage"],
                    )
                )
    Funnel.objects.bulk_create(funnels)
    Stage.objects.bulk_create(stages)
    Variant.objects.bulk_create(variants)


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
) -> Plan:
    """Keep why one attempt on the plan of a trip failed, in the revision in
    force. A failure is a row of its own and never touches an accepted plan.
    What was sent is kept when something was sent; None means nothing was."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return Plan.objects.create(
            trip=trip,
            revision=revision,
            status=FAILED,
            input_hash=input_hash or "",
            model_call_ids=[str(call) for call in model_call_ids],
            model_id=model_id,
            prompt_version=prompt_version,
            config_version=config_version,
            failure=dict(failure),
        )


# --- What is in force, and what a person reads --------------------------------


def latest(trip) -> Plan | None:
    """The accepted plan of the trip that was applied last -- the newest by
    its moment, the id breaking the tie of one moment (F9); None when the trip
    has none."""
    return (
        Plan.objects.filter(trip_id=trip.id, status=ACCEPTED).order_by("-created_at", "-pk").first()
    )


def named_plans(trip) -> frozenset:
    """The accepted plans that a command of the person named (SN2): each one
    stands for a corpus the person corrected, and is in force no more. What
    the store's one function decides (``knowledge.corrections``, Q1); the job
    of L3 asks it before it hands a plan back as reused (Q4)."""
    return frozenset(plan.id for plan in corrections.invalidated_plans(trip))


def _matching(trip, versions: l3.Versions, **given) -> tuple[Snapshot, Plan | None] | None:
    """The input in force and the accepted plan that was made for it under
    ``versions``; None when the grouping in force cannot be established -- a
    photo is not analysed, or the photos are not grouped as they are now."""
    try:
        found = snapshot(trip, grouping.versions_in_force(), **given)
    except (analysis.AnalysisBlocked, grouping.GroupingBlocked):
        return None
    return found, find_accepted(
        trip,
        input_hash=found.input_hash(),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )


def in_force(trip, *, expected_revision: int | None = None) -> Plan | None:
    """The plan in force of the trip -- the accepted plan for the grouping the
    trip holds now, under the versions in force -- or None when there is none:
    none was made, the trip is not grouped as it is now, or the plan that
    would stand was named by a command of the person (SN2). 409 when the trip
    is not at ``expected_revision``. Reads only."""
    trips.revision_in_force(trip, expected_revision=expected_revision)
    held = _matching(trip, versions_in_force())
    if held is None:
        return None
    plan = held[1]
    if plan is not None and plan.id in named_plans(trip):
        return None
    return plan


class PlanningBlocked(ApiError):
    """The barrier of L3: the trip has no plan for the grouping it holds now
    under the versions in force, so the interview does not start. Not
    retryable as it is: what is run again is the plan itself."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "missing": "The interview of the trip is not planned yet.",
        "stale": "The interview of the trip is not planned for its photos as they are now.",
        "corrected": "The interview of the trip is not planned for its records as the "
        "person corrected them.",
    }

    def __init__(self, reason: str):
        super().__init__(
            "not_planned" if reason == "missing" else "plan_stale",
            self.MESSAGES[reason],
            CONFLICT,
            {"reason": reason},
            retryable=False,
        )


def barrier(trip, versions: l3.Versions) -> Plan:
    """The plan in force of the trip, or ``PlanningBlocked``. It passes when
    the accepted plan for the grouping the trip holds now, under the versions
    in force, exists (``AnalysisBlocked`` and ``GroupingBlocked`` first, when a
    photo is not analysed or the photos are not grouped as they are now). A
    plan a command of the person named blocks with the cause ``corrected``
    (SN2): it stands for a corpus that no longer stands."""
    found = snapshot(trip, grouping.versions_in_force())
    plan = find_accepted(
        trip,
        input_hash=found.input_hash(),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    if plan is not None and plan.id in named_plans(trip):
        raise PlanningBlocked("corrected")
    if plan is None:
        raise PlanningBlocked("missing" if latest(trip) is None else "stale")
    return plan


def overview(trip, versions: l3.Versions) -> dict[str, Any]:
    """The plan of the trip as the API and the page send it: what is in force,
    whether it is still about the photos the trip has now, the budget, the
    two orders and the funnels by their local IDs, and the last failure if it
    is newer than the plan. A plan that a command of the person named is out
    of force with the cause ``corrected`` (Q9), and the overview answers that
    plan's own fields (L7) -- the plan the person's command took out of force,
    not the newest one. Reads only; a trip that is not grouped as it is now
    has a plan in no force, and says so under ``grouping``."""
    held = _matching(trip, versions)
    newest = latest(trip)
    payload: dict[str, Any] = {
        "trip_id": str(trip.id),
        "revision": trip.current_revision,
        "prompt_version": versions.prompt_version,
        "config_version": versions.config_version,
        "state": "none",
        "cause": None,
        "grouping": "ok" if held is not None else "blocked",
        "plan_id": None,
        "made_in_revision": None,
        "up_to_date": False,
        "budget": held[0].source.budget.data() if held is not None else None,
        "funnels": 0,
        "active_order": [],
        "backlog_order": [],
        "scopes": [],
        "failure": _why(trip, newest),
    }
    if newest is None:
        return payload
    plan = held[1] if held is not None else None
    named = plan is not None and plan.id in named_plans(trip)
    in_force_now = plan is not None and not named
    if not in_force_now and not named:
        plan = newest
    funnels = list(plan.funnels.order_by("position"))
    payload.update(
        {
            "state": "current" if in_force_now else "stale",
            "cause": "corrected" if named else None,
            "plan_id": str(plan.id),
            "made_in_revision": plan.revision.number,
            "up_to_date": (plan.prompt_version, plan.config_version)
            == (versions.prompt_version, versions.config_version),
            "funnels": len(funnels),
            "active_order": list(plan.active_order),
            "backlog_order": list(plan.backlog_order),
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
    """Why a failed attempt failed, in the shape that is safe to show: the
    last one -- the newest by its moment, the id breaking the tie of one
    moment (F9) --, when it is newer than the plan applied last, by the same
    order (F7)."""
    failure = (
        Plan.objects.filter(trip_id=trip.id, status=FAILED).order_by("-created_at", "-pk").first()
    )
    if failure is None or (
        newest is not None and (failure.created_at, failure.pk) <= (newest.created_at, newest.pk)
    ):
        return None
    return {"code": failure.failure.get("code"), "message": failure.failure.get("message")}


# --- What the interview reads ------------------------------------------------


def variant_data(variant: Variant) -> dict[str, Any]:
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


def _variants(funnel: Funnel, stage: int) -> list[Variant]:
    return list(Variant.objects.filter(funnel=funnel, stage__stage=stage).order_by("position"))


def stage_data(funnel: Funnel, stage: int) -> list[dict[str, Any]]:
    """The variants of one stage of a funnel, in the order the model gave
    them, each in the shape PR-11 reads (``variant_data``)."""
    return [variant_data(variant) for variant in _variants(funnel, stage)]


def variant_for(funnel: Funnel, stage: int, chosen_option_ids: Iterable[str]) -> Variant:
    """The variant of ``stage`` that the interview asks a person who chose
    ``chosen_option_ids`` in the earlier stages of the same funnel: the first
    variant of the stage whose guard is fully satisfied by what was chosen,
    and otherwise the default. A pure evaluation: nothing is written.

    Only what the person chose among the options of the stages before this one
    in this funnel counts, so an option of another funnel or of a later stage
    satisfies no guard. That two variants of one stage guard on the same
    options cannot happen: ``knowledge.l3`` refuses it before a plan is
    stored.
    """
    earlier: set[str] = set()
    for variant in Variant.objects.filter(funnel=funnel, stage__stage__lt=stage).order_by(
        "stage__stage", "position"
    ):
        earlier.update(option["id"] for option in variant.options)
    chosen = set(chosen_option_ids) & earlier
    default: Variant | None = None
    for variant in _variants(funnel, stage):
        if variant.guard_option_ids:
            if set(variant.guard_option_ids) <= chosen:
                return variant
        elif default is None:
            default = variant
    if default is None:
        # Cannot happen for a plan that passed: refused, not guessed.
        raise ValueError(f"stage {stage} of {funnel} has no default variant")
    return default


__all__ = [
    "ACCEPTED",
    "FAILED",
    "OPTION_MEMBERS",
    "PRODUCER",
    "Applied",
    "PlanningBlocked",
    "Snapshot",
    "apply",
    "barrier",
    "find_accepted",
    "in_force",
    "latest",
    "named_plans",
    "output_problems",
    "overview",
    "record_failure",
    "request_input",
    "snapshot",
    "stage_data",
    "validate",
    "variant_data",
    "variant_for",
    "versions_in_force",
]
