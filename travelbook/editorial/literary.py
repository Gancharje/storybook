"""L5 global semantic plan. No page geometry, prose writing or layout choices."""

from uuid import uuid4

from django.db import transaction

from travelbook.catalog import registry
from travelbook.contracts.checks import envelope_problems, local_ids
from travelbook.contracts.problems import Problems
from travelbook.core.errors import ApiError, conflict
from travelbook.editorial import literary_context, snapshot
from travelbook.editorial.models import LiteraryPlan
from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import accepted_provenance, complete, text_context_limit
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import thematic

OPERATION = "l5_plan"


def _available(data):
    return {ref for ref, row in data["source_index"].items() if row["state"] == "available"}


def _visual_requests(data):
    return {
        row["request_ref"]: row
        for row in data["available_component_requests"]
        if not row["type"].startswith("T")
    }


def _candidates(data):
    return {
        *(row["asset_id"] for row in data["photo_descriptions"]),
        *(row["memory_ref"] for row in data["memories"]),
        *_visual_requests(data),
    }


def request_for(data, *, mode="full"):
    """Supply complete source content and manifest, in a sealed encoding."""
    context = {
        key: data[key]
        for key in (
            "language",
            "trip_context",
            "photo_descriptions",
            "topics",
            "raw_answers",
            "memories",
            "claims",
            "relations",
            "available_component_requests",
            "component_capabilities",
            "protected_refs",
            "excluded_refs",
            "text_capacity_bands",
            "editorial_preferences",
        )
    }
    context["source_manifest"] = sorted(_available(data))
    context["source_corpus_refs"] = data["source_corpus_refs"]
    context["scopes"] = [
        {"funnel_ref": row["funnel_ref"], "scope_ref": row["scope_ref"]} for row in data["funnels"]
    ]
    context["allowed_visual_request_refs"] = sorted(_visual_requests(data))
    context["editorial_candidates"] = sorted(_candidates(data))
    context["constraints"] = [
        "Every protected source must be used; protected hero must use its selected V01 request.",
        "Protected answers must be cited directly or through a selected memory.",
        "For a protected memory include a text spec citing its memory or original answer.",
        "For each unused editorial candidate give an explicit exclusion reason.",
        "Do not use excluded references as evidence. Superseded claims are not current facts.",
        "A memory may move to another topic or be a text-only episode; context is not event proof.",
        "No new visual requests, new facts or physical layout decisions.",
        "Use registered text role and supported word band; motif may be null.",
    ]
    if mode == "full":
        return build_prompt(OPERATION, context, selector="global")
    if mode == "compact-v1":
        return literary_context.compact_prompt(context)
    raise ValueError("Unknown literary input encoding.")


def bounded_request(data, *, max_bytes):
    """No truncation or model routing; fail if neither complete encoding fits."""
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("Invalid literary context limit.")
    for mode in ("full", "compact-v1"):
        request = request_for(data, mode=mode)
        if thematic.context_size(request) <= max_bytes:
            return mode, request
    raise thematic.ContextLimit("complete_literary_context_exceeds_bound")


def problems(data, response):
    """Validate structural evidence, never score or choose literary meaning."""
    found = Problems()
    found.extend(envelope_problems(OPERATION, response))
    if found:
        return found.items
    available = _available(data)
    excluded = set(data["excluded_refs"])
    protected = set(data["protected_refs"])
    visuals = _visual_requests(data)
    memories = {row["memory_ref"]: row for row in data["memories"]}
    bands = {
        (row["type"], row["role"]): set(row["bands"])
        for row in data["text_capacity_bands"]["roles"]
    }
    local_units = {"unit:" + row["local_id"] for row in response["units"]}
    for row in local_ids(response):
        if f"{row.kind}:{row.token}" in available | excluded:
            found.add(row.path, "ref", "local ID conflicts with existing source")
    used = set()
    selected_visuals = set()
    protected_covered = set()
    for i, unit in enumerate(response["units"]):
        path = f"$.units[{i}]"
        evidence = set(unit["source_refs"])
        selected = set(unit["visual_request_refs"])
        scope = unit["scope_ref"]
        if scope not in available | local_units:
            found.add(path + ".scope_ref", "ref", "unknown or excluded scope")
        if not evidence <= available:
            found.add(path + ".source_refs", "ref", "unknown or excluded evidence")
        if not selected <= visuals.keys():
            found.add(path + ".visual_request_refs", "ref", "use only approved visual requests")
        unit_used = evidence | selected | {scope}
        for ref in selected & visuals.keys():
            row = visuals[ref]
            # Count actual selected asset IDs, not every incidental source of
            # an illustration or unrelated photo.
            if row["type"] == "V01":
                unit_used.add(row["subject_ref"])
        declared = set(unit["protected_refs"])
        if not declared <= protected:
            found.add(path + ".protected_refs", "ref", "not a protected source")
        if not declared <= unit_used:
            found.add(path + ".protected_refs", "coverage", "protected source is not used")
        text_evidence = set()
        for j, spec in enumerate(unit["texts"]):
            at = f"{path}.texts[{j}]"
            pair = (spec["type"], spec["role"])
            if spec["role"] not in registry.get(spec["type"]).slot_roles:
                found.add(at + ".role", "role", "incompatible text type and role")
            if spec["word_band"] not in bands.get(pair, set()):
                found.add(at + ".word_band", "capacity", "unsupported capacity band")
            if not set(spec["source_refs"]) <= evidence:
                found.add(at + ".source_refs", "scope", "text evidence must be in its unit")
            for field in ("subject_ref", "scope_ref"):
                if spec[field] not in available | local_units:
                    found.add(at + "." + field, "ref", "unknown or excluded reference")
            text_evidence.update(spec["source_refs"])
        for ref in protected & unit_used:
            if ref.startswith("asset:"):
                hero_requests = {
                    key
                    for key, row in visuals.items()
                    if row["type"] == "V01" and row["role"] == "hero" and row["subject_ref"] == ref
                }
                photo_requests = {
                    key
                    for key, row in visuals.items()
                    if row["type"] == "V01" and row["subject_ref"] == ref
                }
                if selected & (hero_requests or photo_requests) and ref in declared:
                    protected_covered.add(ref)
            elif ref in memories:
                originals = set(memories[ref]["original_answer_refs"])
                if ref in declared and (ref in text_evidence or originals & text_evidence):
                    protected_covered.add(ref)
            elif ref.startswith("answer:"):
                if ref in text_evidence:
                    protected_covered.add(ref)
            elif ref in declared:
                protected_covered.add(ref)
        # A protected original can be represented through a selected memory.
        for ref in unit_used & memories.keys():
            originals = set(memories[ref]["original_answer_refs"])
            if ref in text_evidence:
                protected_covered.update(protected & originals)
        used.update(unit_used)
        selected_visuals.update(selected)
    omitted = [row["ref"] for row in response["exclusions"]]
    if len(omitted) != len(set(omitted)):
        found.add("$.exclusions", "duplicate", "list each omission once")
    for row in response["exclusions"]:
        if row["ref"] not in available | excluded or not row["reason"].strip():
            found.add("$.exclusions", "ref", "unknown omission or empty reason")
    if set(omitted) & (used | protected):
        found.add("$.exclusions", "coverage", "used or protected evidence cannot be omitted")
    if protected - protected_covered:
        found.add("$.units", "coverage", "every protected source must be represented")
    if _candidates(data) - used - set(omitted):
        found.add("$.exclusions", "coverage", "explain each unused editorial candidate")
    for ref in selected_visuals & visuals.keys():
        dependencies = {
            value for value in visuals[ref]["dependencies"] if value.startswith("request:")
        }
        if not dependencies <= selected_visuals:
            found.add("$.units", "ref", "selected request has missing visual dependency")
    return found.items


@transaction.atomic
def enqueue(user, trip_id, *, revision, expected_hash=None):
    """Owner-scoped logical job; exact same source reuses the same job ID."""
    source = snapshot.require_ready(user, trip_id, revision=revision, expected_hash=expected_hash)
    config = source.data["interview_config_version"]
    try:
        limit = text_context_limit(OPERATION, config)
    except JobFailure as error:
        if not error.paused:
            raise
        raise conflict("The literary model configuration is not verified.") from None
    try:
        mode, request = bounded_request(source.data, max_bytes=limit)
    except thematic.ContextLimit:
        raise conflict(
            "The complete literary context exceeds the configured model limit.",
            {"code": "literary_context_too_large", "source_hash": source.content_hash},
        ) from None
    job = jobs.enqueue(
        source.trip,
        revision=revision,
        operation=OPERATION,
        input_hash=input_digest(request),
        prompt_version=request.prompt_version,
        config_version=config,
        payload={
            "source_id": str(source.pk),
            "source_hash": source.content_hash,
            "context_encoding": mode,
        },
    )
    return {"job_id": str(job.pk), "source_hash": source.content_hash, "revision": revision}


def _load(job):
    try:
        source = snapshot.require_ready(
            job.trip.owner,
            job.trip_id,
            revision=job.revision,
            expected_hash=job.payload.get("source_hash"),
        )
    except ApiError:
        raise JobFailure("invalid_contract") from None
    # Already queued full-format jobs from the initial implementation have
    # no encoding field. Do not silently reinterpret those inputs.
    mode = job.payload.get("context_encoding", "full")
    if mode not in {"full", "compact-v1"}:
        raise JobFailure("invalid_contract")
    request = request_for(source.data, mode=mode)
    payload = {"source_id": str(source.pk), "source_hash": source.content_hash}
    if "context_encoding" in job.payload:
        payload["context_encoding"] = mode
    if (
        job.payload != payload
        or job.operation != OPERATION
        or job.input_hash != input_digest(request)
        or job.prompt_version != request.prompt_version
        or job.config_version != source.data["interview_config_version"]
    ):
        raise JobFailure("invalid_contract")
    if thematic.context_size(request) > text_context_limit(OPERATION, job.config_version):
        raise JobFailure("invalid_contract")
    return source, request


def prepare(job, *, completer=complete):
    source, request = _load(job)
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema=OPERATION,
        validate=lambda output: problems(source.data, output),
    )

    def apply():
        current, current_request = _load(job)
        if current.pk != source.pk or input_digest(current_request) != input_digest(request):
            raise JobFailure("invalid_contract")
        if problems(current.data, answer.data):
            raise JobFailure("invalid_contract")
        provenance = accepted_provenance(
            job.trip,
            answer.model_call_id,
            revision=job.revision,
            operation=OPERATION,
            job_id=job.pk,
        )
        if provenance["input_hash"] != job.input_hash:
            raise JobFailure("invalid_contract")
        plan = LiteraryPlan.objects.create(
            source=current,
            job_id=job.pk,
            model_call_id=answer.model_call_id,
            input_hash=job.input_hash,
            prompt_version=job.prompt_version,
            config_version=job.config_version,
            data=dict(answer.data),
            unit_refs={
                "unit:" + unit["local_id"]: f"unit:{uuid4()}" for unit in answer.data["units"]
            },
        )
        return {"plan_id": str(plan.pk), "source_hash": current.content_hash}

    return PreparedResult(apply)


def worker_prepare(job):
    if job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)


@transaction.atomic
def current(user, trip_id, *, revision):
    source = snapshot.require_ready(user, trip_id, revision=revision)
    plan = LiteraryPlan.objects.filter(source=source).first()
    if plan is None:
        raise conflict("The current literary plan is not ready.")
    return plan
