"""Durable L4 story/funnel-boundary jobs and bounded host dispatch."""

import hashlib
import json

from django.db import transaction
from django.db.models import Q

from travelbook.catalog import registry
from travelbook.contracts.loader import request_types, schema
from travelbook.core.errors import ApiError, conflict
from travelbook.core.refs import TRIP_CONTEXT, Ref, resolve
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import complete, text_context_limit
from travelbook.interview import adaptive, branches, extraction
from travelbook.interview.models import Answer, Funnel, InterviewSession
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import services as knowledge
from travelbook.knowledge import thematic
from travelbook.trips import services as trips


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _answer_row(row):
    question = row.interaction
    result = {
        "answer_ref": f"answer:{row.pk}",
        "kind": "story" if question is None else question.draft["kind"],
        "scope_ref": row.story_scope_ref if question is None else question.funnel.scope_ref,
        "question": None if question is None else question.draft["question"],
        "status": row.status,
        "text": row.text,
        "option_ids": row.option_ids,
        "asset_ref": row.asset_ref or None,
        "photo_context_only": row.photo_context_only,
    }
    prompt = getattr(row, "adaptive_prompt", None)
    if prompt is not None:
        result["question"] = prompt.question
        result["adaptive_kind"] = prompt.kind
    if row.corrects_claim_ref:
        result["corrects_claim_ref"] = row.corrects_claim_ref
    return result


def _event(session, payload):
    if set(payload) not in (
        {"session_id", "trigger", "ref"},
        {"session_id", "trigger", "ref", "action_epoch"},
        {"session_id", "trigger", "ref", "action_epoch", "execution_parent_ref"},
    ):
        raise JobFailure("invalid_contract")
    ref = Ref.parse(payload["ref"])
    if payload["trigger"] == "story" and ref.kind == "answer":
        rows = Answer.objects.filter(
            story_session=session, pk=ref.id, status="answered"
        ).select_related("interaction__funnel")
    elif payload["trigger"] == "boundary" and ref.kind == "funnel":
        if str(ref) not in session.completed_funnels:
            raise JobFailure("invalid_contract")
        rows = Answer.objects.filter(
            interaction__session=session, interaction__funnel_id=ref.id
        ).select_related("interaction__funnel")
    else:
        raise JobFailure("invalid_contract")
    result = [_answer_row(row) for row in rows.order_by("created_at", "pk")]
    if not result:
        raise JobFailure("invalid_contract")
    return result


def _schedule(trip, session, trigger, ref, *, allow_adaptation=True):
    payload = {"session_id": str(session.pk), "trigger": trigger, "ref": ref}
    if allow_adaptation:
        payload["action_epoch"] = session.action_epoch
        payload["execution_parent_ref"] = branches.execution_parent(session)
    originals = _event(session, payload)
    return jobs.enqueue(
        trip,
        revision=session.plan.revision.number,
        operation="l4",
        input_hash=_digest([payload, originals]),
        prompt_version=build_prompt("l4", {}).prompt_version,
        config_version=session.plan.config_version,
        payload=payload,
    )


def schedule_story(trip, session, record):
    return _schedule(trip, session, "story", f"answer:{record.pk}")


def schedule_boundary(trip, session, funnel_ref):
    return _schedule(trip, session, "boundary", funnel_ref)


def _definitions():
    supported = set(request_types())
    result = {}
    for branch in schema("component_payloads")["oneOf"]:
        properties = branch["properties"]
        kind = properties["type"]["const"]
        if kind in supported:
            entry = registry.get(kind)
            result[kind] = {
                "roles": list(entry.slot_roles),
                "required_evidence": entry.required_evidence,
                "payload": properties["payload"],
            }
    return result


@transaction.atomic
def _load(job):
    trip = job.trip
    stamp = trips.revision_in_force(trip, expected_revision=job.revision)
    session = (
        InterviewSession.objects.filter(
            pk=job.payload.get("session_id"), plan__trip=trip, plan__revision=stamp
        )
        .select_related("plan__revision", "ledger")
        .first()
    )
    if session is None or session.plan.config_version != job.config_version:
        raise JobFailure("invalid_contract")
    event = _event(session, job.payload)
    if _digest([job.payload, event]) != job.input_hash:
        raise JobFailure("invalid_contract")
    source = thematic.initial_interview_source(trip, revision=job.revision)
    memories = knowledge.extraction_memories(trip, revision=job.revision)
    originals = {
        row["answer_ref"]: row["text"]
        for row in event
        if row["status"] == "answered" and row["text"]
    }
    trigger_originals = frozenset(originals)
    # Only actual recorded originals, not summaries or model-written paraphrases.
    for memory in memories:
        for value in memory["original_answer_refs"]:
            outcome = resolve(trip.pk, Ref.parse(value), revision=job.revision)
            text = getattr(outcome.record, "text", None)
            if not outcome.ok or not isinstance(text, str) or not text:
                raise JobFailure("invalid_contract")
            originals[value] = text
    # Keep the global theme map, but full visual details only for the relevant
    # scope, selected photos and existing memories. Unscoped stories retain a
    # compact description for every asset, with no fabricated relevance.
    scopes = {row["scope_ref"] for row in event if row["scope_ref"]}
    selected = {row["asset_ref"] for row in event if row["asset_ref"]}
    for memory in memories:
        if memory["memory_ref"] in scopes:
            scopes.update(memory["topic_refs"])
        selected.update(memory["event_asset_ids"])
        selected.update(memory["context_asset_ids"])
    for topic in source["topics"]:
        if topic["topic_ref"] in scopes:
            selected.update(topic["asset_ids"])
    photos = [
        photo
        if photo["asset_id"] in selected
        else {
            "asset_id": photo["asset_id"],
            "description": photo["description"],
            "observations": [],
            "objects": [],
        }
        for photo in source["photos"]
    ]
    funnels = [
        {
            "funnel_ref": f"funnel:{row.pk}",
            "scope_ref": row.scope_ref,
            "title": row.title,
            "branch_depth": getattr(getattr(row, "adaptive_branch", None), "depth", 0),
        }
        for row in (
            Funnel.objects.filter(plan=session.plan)
            .select_related("adaptive_branch")
            .order_by("pk")
        )
    ]
    allowed = {str(TRIP_CONTEXT), *originals}
    allowed.update(row["answer_ref"] for row in event)
    allowed.update(row["funnel_ref"] for row in funnels)
    allowed.update(row["topic_ref"] for row in source["topics"])
    allowed.update(row["claim_ref"] for row in source["known_claims"])
    allowed.update(row["request_ref"] for row in source["available_requests"])
    allowed.update(row["memory_ref"] for row in memories)
    for photo in photos:
        allowed.add(photo["asset_id"])
        allowed.update(item["observation_ref"] for item in photo["observations"])
        allowed.update(item["object_ref"] for item in photo["objects"])
    correction = None
    correction_answer_ref = ""
    if event[0].get("corrects_claim_ref"):
        selected = event[0]["corrects_claim_ref"]
        correction = next(
            (
                row
                for row in knowledge.correction_targets(trip, revision=job.revision)
                if row["claim_ref"] == selected
            ),
            None,
        )
        if correction is None:
            raise JobFailure("invalid_contract")
        correction_answer_ref = event[0]["answer_ref"]
    context = extraction.ExtractionContext(
        originals,
        frozenset(allowed),
        existing_event_assets={
            row["memory_ref"]: frozenset(row["event_asset_ids"]) for row in memories
        },
        trigger_originals=trigger_originals,
        correction=correction,
        correction_answer_ref=correction_answer_ref,
    )
    ledger = session.ledger
    request = build_prompt(
        "l4",
        {
            "language": source["language"],
            "trigger": job.payload["trigger"],
            "original_answers": event,
            "explicit_correction_target": correction,
            "previous_original_texts": originals,
            "topics": source["topics"],
            "photos": photos,
            "known_claims": source["known_claims"],
            "known_memories": memories,
            "available_requests": source["available_requests"],
            "plan": {
                "funnels": funnels,
                "active_order": adaptive.order_for(session),
                "closed_funnels": session.closed_funnels,
                "backlog_order": session.plan.backlog_order,
                "completed_funnels": session.completed_funnels,
                "root_index": session.root_index,
                "stage": session.stage_number,
                "execution_parent_ref": job.payload.get("execution_parent_ref"),
                "stopped": session.stopped,
                "finished": session.finished,
            },
            "budget": {
                "remaining_system_steps": ledger.max_steps - ledger.spent_steps,
                "reserved_steps": ledger.reserved_steps,
                "remaining_branches": max(
                    0,
                    source["limits"]["max_extra_branches"]
                    - ledger.started_branches
                    - ledger.reserved_branches,
                ),
                "remaining_extra_steps": max(
                    0,
                    source["limits"]["max_extra_steps"]
                    - ledger.spent_extra_steps
                    - ledger.reserved_extra_steps,
                ),
                "remaining_clarifications": max(
                    0,
                    source["limits"]["max_clarifications"]
                    - ledger.spent_clarifications
                    - ledger.reserved_clarifications,
                ),
                "limits": source["limits"],
            },
            "allowed_refs": sorted(allowed),
            "allowed_components": _definitions(),
            "constraints": [
                "Hero choices do not establish that a photograph depicts the remembered event.",
                "New memories may use context photos, but not unconfirmed event photos.",
                "For existing memories preserve previously established event/context membership.",
                "Do not repeat structured claims already present in known_claims.",
                "If no new original text exists, return no new memories.",
                "Action proposals are inert until a separate host decision.",
                "For explicit correction extract exactly one stated replacement with same "
                "subject, scope and predicate, cite the new answer and exact excerpt, update "
                "affected memories, and do not cite the superseded claim as active evidence.",
            ],
        },
        selector=job.payload["ref"],
    )
    if request.prompt_version != job.prompt_version:
        raise JobFailure("invalid_contract")
    # Guard competing memory updates without rejecting stop/resume or a
    # newly displayed question. New structured claims are independently
    # validated when materialized; they do not overwrite existing memories.
    return context, request, _digest(memories)


def prepare(job, *, completer=complete):
    context, request, memory_hash = _load(job)
    if thematic.context_size(request) > text_context_limit("l4", job.config_version):
        raise JobFailure("invalid_contract")
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema="l4",
        validate=lambda output: extraction.problems(context, output),
    )

    def apply():
        if _digest(knowledge.extraction_memories(job.trip, revision=job.revision)) != memory_hash:
            # Never overwrite a memory changed since the model saw it.
            # Do not automatically repeat an already billed inference.
            raise JobFailure("invalid_contract")
        try:
            result = extraction.accept(job, context, answer)
        except ApiError as error:
            if error.code == "invalid_contract":
                raise JobFailure("invalid_contract") from None
            raise
        decision = adaptive.dispatch(job, result)
        return {
            **result,
            "trigger": job.payload["trigger"],
            "ref": job.payload["ref"],
            "decision": decision,
        }

    return PreparedResult(apply)


def automatic_adaptation(session):
    """The explicit offline replay profile has no automatic model worker."""
    return session.plan.config_version != "offline-fixture-v1"


def waiting_for_decision(trip, session):
    """Avoid displaying a new question before a still-current live L4 decision.

    Terminal, paused and older-epoch jobs never block navigation. Existing
    displayed questions remain immutable and usable during extraction.
    """
    if not automatic_adaptation(session):
        return False
    if session.interactions.filter(displayed_at__isnull=False, answer__isnull=True).exists():
        return False
    if session.adaptive_prompts.filter(state__in=["reserved", "displayed"]).exists():
        return False
    return any(
        row["status"] in {"queued", "running"}
        and row["payload"].get("session_id") == str(session.pk)
        and row["payload"].get("action_epoch") == session.action_epoch
        for row in jobs.operation_records(
            trip, revision=session.plan.revision.number, operation="l4"
        )
    )


_supplement_handler = None


def register_supplement_handler(handler):
    """Register editorial dispatch without reversing application imports."""
    global _supplement_handler
    if _supplement_handler is not None and _supplement_handler is not handler:
        raise ValueError("Supplement handler is already registered.")
    _supplement_handler = handler


def worker_prepare(job):
    if job.payload.get("trigger") == "editorial_story":
        if _supplement_handler is None:
            raise JobFailure("missing_handler")
        return _supplement_handler(job)
    if job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)


def story_counts(trip, session):
    status = {}
    for row in jobs.operation_records(trip, revision=session.plan.revision.number, operation="l4"):
        payload = row["payload"]
        if payload.get("session_id") == str(session.pk) and payload.get("trigger") == "story":
            status[payload["ref"]] = row["status"]
    refs = {f"answer:{pk}" for pk in session.stories.values_list("pk", flat=True)}
    return {
        "interpreted": sum(status.get(ref) == "succeeded" for ref in refs),
        "failed": sum(status.get(ref) in {"failed", "stale", "canceled"} for ref in refs),
        "paused": sum(status.get(ref) == "paused" for ref in refs),
        "pending": sum(
            status.get(ref) not in {"succeeded", "failed", "stale", "canceled"} for ref in refs
        ),
    }


@transaction.atomic
def backfill_originals(trip, *, revision):
    """Explicit owner-service maintenance: schedule old originals, never duplicate."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    known = {
        row["payload"].get("ref")
        for row in jobs.operation_records(trip, revision=revision, operation="l4")
        if row["payload"].get("trigger") == "story"
    }
    created = []
    for row in (
        Answer.objects.filter(story_session__plan__trip=trip, story_session__plan__revision=stamp)
        .select_related("story_session__plan__revision")
        .order_by("created_at", "pk")
    ):
        if f"answer:{row.pk}" not in known:
            job = _schedule(
                trip, row.story_session, "story", f"answer:{row.pk}", allow_adaptation=False
            )
            created.append(str(job.pk))
    return created


@transaction.atomic
def editorial_source(trip, *, revision):
    """Owner-approved answers, never planned options or invented memories."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    session = (
        InterviewSession.objects.filter(plan__trip=trip, plan__revision=stamp)
        .select_related("plan")
        .order_by("-plan__version")
        .first()
    )
    if session is None:
        raise conflict("No interview session exists for the current revision.")
    rows = (
        Answer.objects.filter(Q(story_session=session) | Q(interaction__session=session))
        .select_related("interaction__funnel", "adaptive_prompt")
        .order_by("created_at", "pk")
    )
    status = {}
    for job in jobs.operation_records(trip, revision=revision, operation="l4"):
        payload = job["payload"]
        if payload.get("session_id") == str(session.pk) and payload.get("trigger") == "story":
            status[payload["ref"]] = job["status"]
    raw = []
    pending = []
    protected = set()
    for row in rows:
        item = _answer_row(row)
        item["question_version"] = (
            row.interaction.question_version
            if row.interaction_id
            else getattr(getattr(row, "adaptive_prompt", None), "question_version", None)
        )
        if row.story_session_id:
            state = status.get(item["answer_ref"], "unprocessed")
            item["interpretation_status"] = state
            if state != "succeeded":
                pending.append({"ref": item["answer_ref"], "status": state})
        if row.status == "answered" and row.asset_ref and not row.photo_context_only:
            protected.add(row.asset_ref)
        raw.append(item)
    return {
        "raw_answers": raw,
        "pending_originals": pending,
        "protected_refs": sorted(protected),
        "funnels": [
            {"funnel_ref": f"funnel:{row.pk}", "scope_ref": row.scope_ref, "title": row.title}
            for row in session.plan.funnels.order_by("pk")
        ],
        "interview_plan_id": str(session.plan_id),
        "interview_config_version": session.plan.config_version,
        "interview_prompt_version": session.plan.prompt_version,
    }
