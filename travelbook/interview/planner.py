"""Initial L3 worker: current knowledge in, inert versioned plan out."""

from django.db import transaction

from travelbook.catalog import registry
from travelbook.contracts.loader import schema
from travelbook.core.refs import TRIP_CONTEXT, Ref, resolve
from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import accepted_provenance, complete, text_context_limit
from travelbook.interview import validation
from travelbook.interview.models import Funnel, FunnelPlan, Stage, Variant
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import services as knowledge
from travelbook.knowledge import thematic
from travelbook.trips import limits
from travelbook.trips import services as trips


def _context(source):
    budget = limits.load(source["limits"])
    scopes = {}
    owners = {}
    all_photos = frozenset(photo["asset_id"] for photo in source["photos"])
    for photo in source["photos"]:
        for item in photo["observations"]:
            owners[item["observation_ref"]] = photo["asset_id"]
        for item in photo["objects"]:
            owners[item["object_ref"]] = photo["asset_id"]

    def scope(kind, ref, assets):
        known = {ref, *assets}
        known.update(key for key, asset in owners.items() if asset in assets)
        known.update(
            item["claim_ref"]
            for item in source["known_claims"]
            if item["scope_ref"] in {ref, *assets} and item["subject_ref"] in known
        )
        known.update(
            item["request_ref"]
            for item in source["available_requests"]
            if item["scope_ref"] in {ref, *assets} and item["subject_ref"] in known
        )
        return validation.Scope(kind, frozenset(assets), frozenset(), frozenset(known), owners)

    for topic in source["topics"]:
        ref = topic["topic_ref"]
        scopes[ref] = scope("topic", ref, topic["asset_ids"])
    trip_ref = str(TRIP_CONTEXT)
    scopes[trip_ref] = scope("trip", trip_ref, all_photos)
    return validation.PlanContext(
        scopes, max_steps=budget.max_system_steps, max_active=budget.max_initial_funnels
    )


def request_for(source, context):
    definitions = {}
    for branch in schema("component_payloads")["oneOf"]:
        properties = branch["properties"]
        kind = properties["type"]["const"]
        if kind in validation.ALLOWED_COMPONENTS:
            entry = registry.get(kind)
            definitions[kind] = {
                "roles": list(entry.slot_roles),
                "required_evidence": entry.required_evidence,
                "payload": properties["payload"],
            }
    return build_prompt(
        "l3",
        {
            "language": source["language"],
            "scope": (
                {"kind": "memory", "ref": context.target}
                if context.target is not None
                else {"kind": "trip", "ref": str(TRIP_CONTEXT)}
            ),
            "target_memory": source.get("memory"),
            "topics": source["topics"],
            "related_observations": source["photos"],
            "known_claims": source["known_claims"],
            "selected_heroes": [],
            "available_requests": source["available_requests"],
            "allowed_components": definitions,
            "allowed_scopes": {
                ref: {
                    "kind": item.kind,
                    "event_asset_ids": sorted(item.event_photos),
                    "context_asset_ids": sorted(item.context_photos),
                    "allowed_refs": sorted(item.refs),
                }
                for ref, item in context.scopes.items()
            },
            "budget": {
                "remaining_system_steps": context.max_steps,
                "max_initial_funnels": context.max_active,
                "reserved_per_active": 4,
            },
            "user_preferences": {},
        },
        selector="initial" if context.target is None else "targeted",
    )


def targeted_request(trip, *, revision, memory_ref, remaining_steps, depth, goal=None):
    """Prepare a bounded memory branch contract, without dispatch or reservation.

    The caller in the adaptive interview PR will supply the remaining ledger
    allowance and depth under the session lock. This does not execute a branch.
    """
    source = thematic.memory_interview_source(trip, revision=revision, memory_ref=memory_ref)
    budget = limits.load(source["limits"])
    if (
        type(remaining_steps) is not int
        or not 0 <= remaining_steps <= min(budget.max_extra_steps, budget.max_system_steps)
        or type(depth) is not int
        or not 1 <= depth <= budget.max_branch_depth
    ):
        raise JobFailure("invalid_contract")
    memory = source["memory"]
    if goal is not None:
        originals = {}
        for ref in memory["original_answer_refs"]:
            outcome = resolve(trip.pk, Ref.parse(ref), revision=revision)
            text = getattr(outcome.record, "text", None)
            if not outcome.ok or not isinstance(text, str) or not text:
                raise JobFailure("invalid_contract")
            originals[ref] = text
        memory.update(information_goal=goal, branch_depth=depth, originals=originals)
    events = frozenset(memory["event_asset_ids"])
    contexts = frozenset(memory["context_asset_ids"])
    owners = {}
    for photo in source["photos"]:
        for item in photo["observations"]:
            owners[item["observation_ref"]] = photo["asset_id"]
        for item in photo["objects"]:
            owners[item["object_ref"]] = photo["asset_id"]
    known = {memory_ref, *events, *contexts, *owners}
    known.update(
        item["claim_ref"]
        for item in source["known_claims"]
        if item["scope_ref"] in {memory_ref, *events} and item["subject_ref"] in known
    )
    known.update(
        item["request_ref"]
        for item in source["available_requests"]
        if item["scope_ref"] in {memory_ref, *events} and item["subject_ref"] in known
    )
    scope = validation.Scope("memory", events, contexts, frozenset(known), owners)
    context = validation.PlanContext({memory_ref: scope}, remaining_steps, 1, target=memory_ref)
    return context, request_for(source, context)


def problems(trip, revision, context, response):
    found = validation.problems(context, response)
    if found:
        return found
    for funnel in response["funnels"]:
        for step in funnel["steps"]:
            for variant in step["variants"]:
                for option in variant["options"]:
                    for request in option["request_drafts"]:
                        found.extend(
                            knowledge.request_problems(
                                trip, revision, request, producer="L3", draft=True
                            )
                        )
    return found


def _load(job):
    trip = job.trip
    source = thematic.initial_interview_source(trip, revision=job.revision)
    trip.refresh_from_db(fields=["phase"])
    if (
        trip.phase != "planning_interview"
        or job.payload != {"snapshot_id": source["snapshot_id"]}
        or job.input_hash != thematic.interview_source_hash(source)
    ):
        raise JobFailure("invalid_contract")
    context = _context(source)
    request = request_for(source, context)
    if request.prompt_version != job.prompt_version or thematic.context_size(
        request
    ) > text_context_limit("l3", job.config_version):
        raise JobFailure("invalid_contract")
    return context, request


@transaction.atomic
def accept(job, answer, context):
    """Only invoked under job CAS; never materialize option effects."""
    trip = job.trip
    stamp = trips.revision_in_force(trip, expected_revision=job.revision)
    if problems(trip, job.revision, context, answer.data):
        raise JobFailure("invalid_contract")
    provenance = accepted_provenance(
        trip, answer.model_call_id, revision=job.revision, operation="l3", job_id=job.id
    )
    if FunnelPlan.objects.filter(trip=trip, revision=stamp, version=1).exists():
        raise JobFailure("invalid_contract")
    plan = FunnelPlan.objects.create(
        trip=trip,
        revision=stamp,
        model_call_id=answer.model_call_id,
        input_hash=provenance["input_hash"],
        prompt_version=provenance["prompt_version"],
        config_version=job.config_version,
        reserved_steps=4 * len(answer.data["active_order"]),
    )
    canonical = {}
    for item in answer.data["funnels"]:
        funnel = Funnel.objects.create(
            plan=plan,
            local_id=item["local_id"],
            scope_kind=item["scope_kind"],
            scope_ref=item["scope_ref"],
            title=item["title"],
            information_goal=item["information_goal"],
        )
        canonical["funnel:" + item["local_id"]] = str(Ref("funnel", str(funnel.pk)))
        for step in item["steps"]:
            stage = Stage.objects.create(funnel=funnel, number=step["stage"])
            Variant.objects.bulk_create(
                [
                    Variant(stage=stage, local_id=row["id"], position=index, draft=row)
                    for index, row in enumerate(step["variants"])
                ]
            )
    plan.active_order = [canonical[ref] for ref in answer.data["active_order"]]
    plan.backlog_order = [canonical[ref] for ref in answer.data["backlog_order"]]
    plan.save(update_fields=["active_order", "backlog_order"])
    trips.advance_after_interview_plan(trip, revision=job.revision)
    return plan


def prepare(job, *, completer=complete):
    if "branch_id" in job.payload:
        from travelbook.interview import branches

        return branches.prepare(job, completer=completer)
    context, request = _load(job)
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema="l3",
        validate=lambda output: problems(job.trip, job.revision, context, output),
    )

    def apply():
        current, current_request = _load(job)
        if input_digest(current_request) != input_digest(request):
            raise JobFailure("invalid_contract")
        plan = accept(job, answer, current)
        return {"plan_id": str(plan.pk), "reserved_steps": plan.reserved_steps}

    return PreparedResult(apply)


def worker_prepare(job):
    if job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)
