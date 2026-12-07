"""L4 for new stories and grounded fact corrections on the editorial projection.

Correction-specific memory summaries are versioned in the source snapshot.
The historical acquisition rows remain unchanged.
"""

from copy import deepcopy

from django.conf import settings
from django.db import transaction

from travelbook.catalog import services as catalog
from travelbook.contracts.checks import local_ids
from travelbook.contracts.loader import schema
from travelbook.contracts.problems import Problems
from travelbook.core.errors import ApiError, conflict, invalid
from travelbook.core.refs import projected_sources, valid_id
from travelbook.editorial import projection, snapshot
from travelbook.editorial.models import KnowledgeSnapshot, SupplementInterpretation
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import complete, text_context_limit
from travelbook.interview import extraction, interpretation
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import services as knowledge
from travelbook.knowledge import thematic
from travelbook.trips import services as trips


def _original(data, ref):
    if not isinstance(ref, str) or not ref.startswith("answer:"):
        raise invalid("Choose a saved story.")
    row = snapshot.read_ref(data, ref)
    if not row.get("editorial_revision") or row["interpretation_status"] != "unprocessed":
        raise conflict("This original is not awaiting supplemental interpretation.")
    return row


def _correction_plan(data, original):
    """Find only structurally affected evidence, before any provider call.

    A correction to a fact can replace it and reconcile affected memories.
    Other dependent facts must not be silently rewritten.
    """
    target = original.get("corrects_claim_ref")
    if not target:
        return None
    prior = snapshot.read_ref(data, target)
    if prior["status"] != "user_confirmed":
        raise conflict("The selected fact is no longer active.")
    sources = set(prior["source_refs"])
    affected = {target}
    links = projection._links(data)
    memory_rows = {}
    for row in data["memories"]:
        tied = {target, *sources} & {*row["claim_refs"], *row["original_answer_refs"]}
        if tied or row["memory_ref"] in {prior["subject_ref"], prior["scope_ref"]}:
            memory_rows[row["memory_ref"]] = row
    memory_limit = schema("l4")["properties"]["memories"]["maxItems"]
    if len(memory_rows) > memory_limit:
        raise conflict("The affected memories exceed the correction contract limit.")
    if any(target not in row["claim_refs"] for row in memory_rows.values()):
        raise conflict("This correction has ambiguous memory dependencies.")
    # Retire requests derived from the old value or affected summary.
    requests = {row["request_ref"] for row in data["available_component_requests"]}
    for ref, refs in links.items():
        if ref in requests and refs & (sources | memory_rows.keys()):
            affected.add(ref)
    while True:
        before = len(affected)
        for ref, refs in links.items():
            if ref != target and ref not in memory_rows and refs & affected:
                if ref not in requests:
                    raise conflict("This fact has other knowledge dependencies.")
                affected.add(ref)
        if len(affected) == before:
            break
    if affected & set(data["protected_refs"]):
        raise conflict("This correction affects protected material.")
    return {
        "claim_ref": target,
        "subject_ref": prior["subject_ref"],
        "scope_ref": prior["scope_ref"],
        "predicate": prior["predicate"],
        "value": prior["value"],
        "memory_refs": sorted(memory_rows),
        "memory_rows": memory_rows,
        "retire_refs": sorted(affected - {target}),
        "original_refs": sorted(sources),
    }


@transaction.atomic
def enqueue(user, trip_id, *, revision, ref, key):
    if type(revision) is not int or revision < 1 or not valid_id(key):
        raise invalid("Provide a revision and a valid Idempotency-Key.")
    if not isinstance(ref, str):
        raise invalid("Choose a saved story.")
    body_hash = snapshot.digest([revision, ref])
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip)
    prior = SupplementInterpretation.objects.filter(trip=trip, key=key).first()
    if prior:
        if prior.body_hash != body_hash:
            raise conflict("This idempotency key was already used.")
        return prior.response
    if stamp.number != revision:
        raise conflict("The trip changed.")
    base = snapshot.capture(user, trip_id, revision=revision)
    return _enqueue_snapshot(trip, base, ref=ref, key=key)


@transaction.atomic
def _enqueue_snapshot(trip, base, *, ref, key):
    """Enqueue for a validated snapshot under its current trip revision lock."""
    revision = base.revision.number
    trips.revision_in_force(trip, expected_revision=revision)
    body_hash = snapshot.digest([revision, ref])
    prior = SupplementInterpretation.objects.filter(trip=trip, key=key).first()
    if prior:
        if prior.body_hash != body_hash:
            raise conflict("This idempotency key was already used.")
        return prior.response
    original = _original(base.data, ref)
    _correction_plan(base.data, original)
    if SupplementInterpretation.objects.filter(source=base, answer_ref=ref).exists():
        raise conflict("This snapshot and story already have an interpretation request.")
    if any(
        row["status"] in {"queued", "running", "paused"}
        and row["payload"].get("trigger") == "editorial_story"
        for row in jobs.operation_records(trip, revision=revision, operation="l4")
    ):
        raise conflict("Finish the current interpretation first.")
    payload = {"trigger": "editorial_story", "ref": ref, "source_hash": base.content_hash}
    job = jobs.enqueue(
        trip,
        revision=revision,
        operation="l4",
        input_hash=snapshot.digest(payload),
        prompt_version=build_prompt("l4", {}).prompt_version,
        config_version=base.data["interview_config_version"],
        payload=payload,
    )
    response = {"job_id": str(job.pk), "answer_ref": ref, "revision": revision}
    SupplementInterpretation.objects.create(
        trip=trip,
        source=base,
        job_id=job.pk,
        key=key,
        answer_ref=ref,
        body_hash=body_hash,
        response=response,
    )
    return response


def automatic_enabled(data):
    """Only configured live projects opt into automatic model scheduling."""
    return settings.LLM_MODE == "live" and data["interview_config_version"].startswith("live-")


def schedule_saved(trip, base, *, ref, previous_pending):
    """Best-effort scheduling at the original's revision transaction boundary.

    Earlier unresolved originals can include running or uncertain paid calls.
    Keep them for explicit review/retry instead of silently resubmitting them.
    A semantic preflight refusal leaves the new original durably pending.
    """
    if not automatic_enabled(base.data):
        return {"interpretation_dispatch": "manual_offline"}
    if previous_pending:
        return {"interpretation_dispatch": "earlier_original_pending"}
    key = "auto-" + snapshot.digest([base.content_hash, ref])
    try:
        # The nested atomic helper rolls back a partially created ticket/job
        # on an expected refusal without undoing the saved original.
        receipt = _enqueue_snapshot(trip, base, ref=ref, key=key)
    except ApiError as error:
        if error.status not in {400, 404, 409, 422}:
            raise
        return {"interpretation_dispatch": "requires_review"}
    return {
        "job_id": receipt["job_id"],
        "interpretation_dispatch": "queued",
    }


def _context(data, ref, limits):
    original = _original(data, ref)
    available = frozenset(
        value for value, item in data["source_index"].items() if item["state"] == "available"
    )
    correction = _correction_plan(data, original)
    target = (
        {
            key: value
            for key, value in correction.items()
            if key not in {"retire_refs", "original_refs", "memory_rows"}
        }
        if correction
        else None
    )
    originals = {ref: original["text"]}
    existing_events = {}
    if correction:
        for memory_ref, memory in correction["memory_rows"].items():
            for old_ref in memory["original_answer_refs"]:
                old = snapshot.read_ref(data, old_ref)
                if not old.get("text"):
                    raise conflict("An original of the affected memory is unavailable.")
                originals[old_ref] = old["text"]
            existing_events[memory_ref] = frozenset(memory["event_asset_ids"])
    context = extraction.ExtractionContext(
        originals,
        available,
        existing_event_assets=existing_events,
        trigger_originals=frozenset({ref}),
        correction=correction,
        correction_answer_ref=ref if correction else "",
    )
    claims = [
        {key: value for key, value in row.items() if key != "supersedes_ref"}
        for row in data["claims"]
    ]
    prompt = build_prompt(
        "l4",
        {
            "language": data["language"],
            "trigger": "story",
            "original_answers": [original],
            "explicit_correction_target": target,
            "previous_original_texts": context.originals,
            "topics": data["topics"],
            "photos": data["photo_descriptions"],
            "known_claims": claims,
            "known_memories": data["memories"],
            "available_requests": data["available_component_requests"],
            "allowed_refs": sorted(available),
            "allowed_components": interpretation._definitions(),
            "plan": {"stopped": True, "finished": True, "funnels": [], "active_order": []},
            "budget": {
                "remaining_system_steps": 0,
                "remaining_branches": 0,
                "remaining_extra_steps": 0,
                "remaining_clarifications": 0,
                "reserved_steps": 0,
                "limits": limits,
            },
            "constraints": [
                "Interpret only the new supplied original. Do not recover omitted information.",
                (
                    "Return one grounded replacement claim and reconcile the named memories."
                    if correction
                    else "Create new memories only; existing_ref must be null."
                ),
                "Every new claim must cite the trigger original. Never invent event photos.",
                (
                    "For correction, preserve every original, topic, photo, constraint and "
                    "priority of each affected memory. Add the correcting original and replace "
                    "the retired claim reference. Correct the summary, not the historical text. "
                    "Do not return requests. Earlier originals may contain the corrected error."
                    if correction
                    else "Use the supplied evidence only."
                ),
                "The interview is closed. No action will be executed.",
            ],
        },
        selector=ref,
    )
    return context, prompt


def problems(context, output, excluded):
    found = Problems()
    found.extend(extraction.problems(context, output))
    if found:
        return found.items
    for row in local_ids(output):
        if f"{row.kind}:{row.token}" in context.allowed_refs | excluded:
            found.add("$", "ref", "local ID conflicts with a source ID")
    if context.correction:
        _reconciliation_problems(context, output, found)
    else:
        if not output["memories"]:
            found.add("$.memories", "source", "retain the new original in a memory")
        for row in output["memories"]:
            if row["existing_ref"] is not None:
                found.add("$.memories", "ref", "unrequested memory update")
    for row in output["claims"]:
        if not context.trigger_originals.intersection(row["source_refs"]):
            found.add("$.claims", "source", "cite the new original")
    return found.items


def _reconciliation_problems(context, output, found):
    plan = context.correction
    if len(output["claims"]) != 1 or output["requests"]:
        found.add("$", "correction", "return one replacement claim and no requests")
        return
    claim = output["claims"][0]
    if set(claim["source_refs"]) != context.trigger_originals:
        found.add("$.claims", "source", "cite only the correcting original")
    expected = plan["memory_rows"]
    actual = [row["existing_ref"] for row in output["memories"]]
    if len(actual) != len(expected) or set(actual) != set(expected):
        found.add("$.memories", "correction", "reconcile exactly the affected memories")
        return
    replacement = "claim:" + claim["local_id"]
    for row in output["memories"]:
        old = expected[row["existing_ref"]]
        originals = set(old["original_answer_refs"]) | context.trigger_originals
        claims = (set(old["claim_refs"]) - {plan["claim_ref"]}) | {replacement}
        for field, values in (
            ("original_answer_refs", originals),
            ("claim_refs", claims),
            ("topic_refs", set(old["topic_refs"])),
            ("event_asset_ids", set(old["event_asset_ids"])),
            ("context_asset_ids", set(old["context_asset_ids"])),
            ("visual_constraints", set(old["visual_constraints"])),
        ):
            if set(row[field]) != values or len(row[field]) != len(values):
                found.add("$.memories." + field, "correction", "retain existing evidence")
        if row["priority"] != old["priority"]:
            found.add("$.memories.priority", "correction", "retain priority")
        if row["summary"] == old["summary"]:
            found.add("$.memories.summary", "correction", "reconcile the earlier summary")


@transaction.atomic
def _load(job):
    trip = job.trip
    stamp = trips.revision_in_force(trip, expected_revision=job.revision)
    ticket = (
        SupplementInterpretation.objects.filter(trip=trip, job_id=job.pk, result__isnull=True)
        .select_related("source")
        .first()
    )
    base = snapshot.capture(trip.owner, trip.pk, revision=job.revision)
    if (
        ticket is None
        or ticket.source_id != base.pk
        or job.payload
        != {
            "trigger": "editorial_story",
            "ref": ticket.answer_ref,
            "source_hash": base.content_hash,
        }
        or snapshot.digest(job.payload) != job.input_hash
        or job.config_version != base.data["interview_config_version"]
    ):
        raise JobFailure("invalid_contract")
    context, request = _context(base.data, ticket.answer_ref, stamp.limits)
    if request.prompt_version != job.prompt_version:
        raise JobFailure("invalid_contract")
    return ticket, base, context, request


def _merge(candidate, key, field, rows, made):
    candidate[key].extend(row for row in rows if row[field] in made)
    candidate[key].sort(key=lambda row: row[field])


def _replace_fact(data, plan, made, output, model_call_id):
    """Retire a fact in this view, never rewrite the historical domain row."""
    target = plan["claim_ref"]
    replacements = [
        row
        for row in data["claims"]
        if row["claim_ref"] in made and row["supersedes_ref"] == target
    ]
    if len(replacements) != 1:
        raise JobFailure("invalid_contract")
    removed = {target, *plan["retire_refs"]}
    replacement = replacements[0]["claim_ref"]
    memory_updates = {row["existing_ref"]: row for row in output["memories"]}
    for row in data["memories"]:
        update = memory_updates.get(row["memory_ref"])
        if update is None:
            continue
        row["summary"] = update["summary"]
        row["original_answer_refs"] = list(update["original_answer_refs"])
        row["claim_refs"] = sorted((set(row["claim_refs"]) - {target}) | {replacement})
        row["reconciliation"] = {
            "supersedes_claim_ref": target,
            "model_call_id": str(model_call_id),
        }
    data["claims"] = [row for row in data["claims"] if row["claim_ref"] != target]
    data["available_component_requests"] = [
        row for row in data["available_component_requests"] if row["request_ref"] not in removed
    ]
    relations = []
    dropped = set(data.get("omitted_relation_ids", []))
    for row in data["relations"]:
        if {row["left_ref"], row["right_ref"], *row["source_refs"]} & (
            removed | plan["memory_rows"].keys()
        ):
            dropped.add(row["relation_id"])
        else:
            relations.append(row)
    data["relations"] = relations
    data["omitted_relation_ids"] = sorted(dropped)
    data["excluded_refs"] = sorted(set(data["excluded_refs"]) | removed)
    data.setdefault("omissions", []).extend(
        {"ref": value, "reason": "superseded_fact", "trigger_ref": target}
        for value in sorted(removed)
    )
    data["omissions"].sort(key=lambda row: row["ref"])
    data.setdefault("retracted_claim_sources", []).append(
        {"claim_ref": target, "source_refs": plan["original_refs"]}
    )
    for row in data["raw_answers"]:
        if row["answer_ref"] in plan["original_refs"]:
            row["superseded_claim_refs"] = sorted({*row.get("superseded_claim_refs", []), target})


def prepare(job, *, completer=complete):
    ticket, base, context, request = _load(job)
    excluded = frozenset(base.data["excluded_refs"])

    def validate(output):
        return problems(context, output, excluded)

    if thematic.context_size(request) > text_context_limit("l4", job.config_version):
        raise JobFailure("invalid_contract")
    answer = completer(request, trip=job.trip, job=job, schema="l4", validate=validate)

    def apply():
        trip = job.trip
        if snapshot.capture(trip.owner, trip.pk, revision=job.revision).pk != base.pk:
            raise JobFailure("invalid_contract")
        if validate(answer.data):
            raise JobFailure("invalid_contract")
        try:
            with projected_sources(trip.pk, job.revision, context.allowed_refs, excluded):
                accepted = extraction.accept(
                    job, context, answer, preserve_prior_claim=context.correction is not None
                )
        except ApiError as error:
            if error.code == "invalid_contract":
                raise JobFailure("invalid_contract") from None
            raise
        made = set(accepted["local_refs"].values())
        candidate = deepcopy(base.data)
        claims, _, _ = thematic.editorial_claims(trip, revision=job.revision)
        requests, _ = catalog.editorial_requests(trip, revision=job.revision)
        memories = knowledge.extraction_memories(trip, revision=job.revision)
        _merge(candidate, "claims", "claim_ref", claims, made)
        updated = set(context.correction["memory_refs"]) if context.correction else set()
        _merge(candidate, "memories", "memory_ref", memories, made - updated)
        _merge(candidate, "available_component_requests", "request_ref", requests, made)
        ref = ticket.answer_ref
        if context.correction:
            _replace_fact(candidate, context.correction, made, answer.data, answer.model_call_id)
        for row in candidate["raw_answers"]:
            if row["answer_ref"] == ref:
                row["interpretation_status"] = "succeeded"
        candidate["pending_originals"] = [
            row for row in candidate["pending_originals"] if row["ref"] != ref
        ]
        candidate["parent_snapshot_hash"] = base.content_hash
        old_context = candidate["trip_context"] or {}
        candidate["trip_context"] = snapshot.trip_context(
            old_context.get("name", ""), candidate["raw_answers"], candidate["claims"]
        )
        snapshot.reindex(candidate)
        if any(
            row["code"] == "unavailable_source" and row.get("owner_ref") in made
            for row in candidate["diagnostics"]
        ):
            raise JobFailure("invalid_contract")
        result = KnowledgeSnapshot.objects.create(
            trip=trip,
            revision=base.revision,
            schema_version=base.schema_version,
            content_hash=snapshot.digest(candidate),
            data=candidate,
        )
        ticket.result = result
        ticket.save(update_fields=["result"])
        return {
            "snapshot_id": str(result.pk),
            "answer_ref": ref,
            "local_refs": accepted["local_refs"],
            "decision": {"outcome": "ignored", "reason": "stopped_or_closed"},
        }

    return PreparedResult(apply)


def worker_prepare(job):
    if job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)
