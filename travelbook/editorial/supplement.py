"""L4 for new stories and isolated fact corrections on the editorial projection.

Historical memory updates and corrections of interconnected facts are refused.
"""

from copy import deepcopy

from django.db import transaction

from travelbook.catalog import services as catalog
from travelbook.contracts.checks import local_ids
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

    A correction to an isolated fact can replace that fact and retire old
    requests. Interconnected knowledge needs explicit memory reconciliation.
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
    for row in data["memories"]:
        if (
            {target, *sources} & {*row["claim_refs"], *row["original_answer_refs"]}
            or row["memory_ref"] in {prior["subject_ref"], prior["scope_ref"]}
        ):
            raise conflict("This fact requires reconciliation of an existing memory.")
    # Requests activated by the old answer can contain its old value even
    # without directly naming the claim.
    requests = {row["request_ref"] for row in data["available_component_requests"]}
    for ref, refs in links.items():
        if ref in requests and refs & sources:
            affected.add(ref)
    while True:
        before = len(affected)
        for ref, refs in links.items():
            if ref != target and refs & affected:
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
        "memory_refs": [],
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
            if key not in {"retire_refs", "original_refs"}
        }
        if correction
        else None
    )
    context = extraction.ExtractionContext(
        {ref: original["text"]},
        available,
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
                    "Return only one grounded replacement claim, no memories or requests."
                    if correction
                    else "Create new memories only; existing_ref must be null."
                ),
                "Every new claim must cite the trigger original. Never invent event photos.",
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
        if len(output["claims"]) != 1 or output["memories"] or output["requests"]:
            found.add("$", "correction", "return only one grounded replacement claim")
        elif set(output["claims"][0]["source_refs"]) != context.trigger_originals:
            found.add("$.claims", "source", "cite only the correcting original")
    elif not output["memories"]:
        found.add("$.memories", "source", "retain the new original in a memory")
    for row in output["memories"]:
        if row["existing_ref"] is not None:
            found.add("$.memories", "ref", "historical memory updates are not enabled")
    for row in output["claims"]:
        if not context.trigger_originals.intersection(row["source_refs"]):
            found.add("$.claims", "source", "cite the new original")
    return found.items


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


def _replace_fact(data, plan, ref, made):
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
    data["claims"] = [row for row in data["claims"] if row["claim_ref"] != target]
    data["available_component_requests"] = [
        row for row in data["available_component_requests"] if row["request_ref"] not in removed
    ]
    relations = []
    dropped = set(data.get("omitted_relation_ids", []))
    for row in data["relations"]:
        if {row["left_ref"], row["right_ref"], *row["source_refs"]} & removed:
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
        _merge(candidate, "memories", "memory_ref", memories, made)
        _merge(candidate, "available_component_requests", "request_ref", requests, made)
        ref = ticket.answer_ref
        if context.correction:
            _replace_fact(candidate, context.correction, ref, made)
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
