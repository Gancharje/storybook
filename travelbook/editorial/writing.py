"""L5 writing per planned unit; no review, invented material or layout computation."""

from django.db import transaction

from travelbook.catalog import services as catalog
from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.problems import Problems
from travelbook.contracts.quotes import quote_problem
from travelbook.core.errors import ApiError, conflict, invalid
from travelbook.core.refs import LocalIds, Ref, projected_sources
from travelbook.editorial import literary, snapshot
from travelbook.editorial.models import ManuscriptVersion, UnitWriting
from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import accepted_provenance, complete, text_context_limit
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import thematic

OPERATION = "l5_write"


def _unit(plan, ref):
    for index, row in enumerate(plan.data["units"]):
        if plan.unit_refs["unit:" + row["local_id"]] == ref:
            return index, row
    raise invalid("Choose a unit of the current literary plan.")


def _canonical(plan, value):
    return plan.unit_refs.get(value, value)


def _evidence(data, refs):
    """Read relevant records from the current snapshot, not historical ORM summaries."""
    result = {}
    for ref in sorted(refs):
        if data["source_index"].get(ref, {}).get("state") == "available":
            result[ref] = snapshot.read_ref(data, ref)
    return result


def _context(plan, ref):
    index, unit = _unit(plan, ref)
    data = plan.source.data
    relevant = set(unit["source_refs"]) | set(unit["visual_request_refs"]) | {unit["scope_ref"]}
    for spec in unit["texts"]:
        relevant.update([spec["subject_ref"], spec["scope_ref"], *spec["source_refs"]])
    # Include the exact originals of selected memories/claims, and mark the
    # difference between context photos and actual event photos in their records.
    for row in _evidence(data, relevant).values():
        if isinstance(row, dict):
            for key in (
                "original_answer_refs",
                "claim_refs",
                "source_refs",
                "event_asset_ids",
                "context_asset_ids",
            ):
                relevant.update(row.get(key, []))
    evidence = _evidence(data, relevant)
    units = plan.data["units"]
    neighbors = [
        {"unit_ref": plan.unit_refs["unit:" + item["local_id"]], "intent": item["intent"]}
        for item in units[max(0, index - 1) : index + 2]
        if item is not unit
    ]
    bands = [
        row
        for row in data["text_capacity_bands"]["roles"]
        if (row["type"], row["role"]) in {(s["type"], s["role"]) for s in unit["texts"]}
    ]
    return {
        "language": data["language"],
        "global_plan": plan.data,
        "unit_ref": ref,
        "unit": unit,
        "unit_refs": plan.unit_refs,
        "neighbor_intents": neighbors,
        "motif": plan.data["motif"],
        "evidence": evidence,
        "text_capacity_bands": bands,
        "constraints": [
            "Fill each spec exactly once, with its own allowed source references.",
            "Direct quotes must occur in a cited original answer, without added words.",
            "Earlier superseded assertions are history, not current facts.",
            "Never invent feelings, actions, dialogue, chronology, sensory facts or motives.",
            "Do not repeat the interview or merely describe visible details.",
            "Prefer shorter truthful prose; never exceed the upper word band.",
            "No visible citations, markup, page or layout instructions.",
        ],
    }


def request_for(plan, ref):
    return build_prompt(OPERATION, _context(plan, ref), selector=ref)


def _visual_links(data, unit):
    refs = set(unit["visual_request_refs"])
    for row in data["available_component_requests"]:
        if row["request_ref"] in refs and row["type"] == "V01":
            refs.add(row["subject_ref"])
    return refs


def _coverage(data, refs):
    covered = set(refs) & set(data["protected_refs"])
    for memory in data["memories"]:
        originals = set(memory["original_answer_refs"])
        if memory["memory_ref"] in refs:
            covered.update(originals & set(data["protected_refs"]))
        if (memory["memory_ref"] in refs or originals & refs) and (
            memory["memory_ref"] in data["protected_refs"]
        ):
            covered.add(memory["memory_ref"])
    return covered


def problems(plan, ref, output):
    found = Problems()
    found.extend(envelope_problems(OPERATION, output))
    if found:
        return found.items
    _, unit = _unit(plan, ref)
    data = plan.source.data
    if output["unit_ref"] != ref:
        found.add("$.unit_ref", "scope", "wrong literary unit")
    specs = {row["local_id"]: row for row in unit["texts"]}
    actual = [row["spec_local_id"] for row in output["blocks"]]
    if len(actual) != len(specs) or set(actual) != set(specs):
        found.add("$.blocks", "coverage", "fill every expected text spec once")
        return found.items
    allowed_visual = _visual_links(data, unit)
    bands = {
        (row["type"], row["role"]): row["bands"] for row in data["text_capacity_bands"]["roles"]
    }
    cited = set()
    for i, block in enumerate(output["blocks"]):
        path = f"$.blocks[{i}]"
        spec = specs[block["spec_local_id"]]
        refs = set(block["source_refs"])
        if not refs <= set(spec["source_refs"]) or not refs <= literary._available(data):
            found.add(path + ".source_refs", "scope", "cite only evidence of this text spec")
        cited.update(refs)
        if not set(block["visual_links"]) <= allowed_visual:
            found.add(path + ".visual_links", "scope", "link only this unit's selected visuals")
        text = block["text"]
        for issue in catalog.text_problems(text):
            found.add(path + ".text", "text", issue)
        band = bands.get((spec["type"], spec["role"]), {}).get(spec["word_band"])
        if not text.strip() or band is None or len(text.split()) > band[1]:
            found.add(path + ".text", "capacity", "text exceeds the selected band or is empty")
        if spec["type"] in {"T06", "T08"} and not block["exact_quote"]:
            found.add(path + ".exact_quote", "quote", "direct quote type requires exact words")
        if block["exact_quote"]:
            originals = [
                answer["text"]
                for answer in data["raw_answers"]
                if answer["answer_ref"] in refs and not answer.get("superseded_claim_refs")
            ]
            issue = quote_problem(text, path + ".text", originals)
            if issue:
                found.extend([issue])
    expected = {value for spec in specs.values() for value in spec["source_refs"]}
    if not _coverage(data, expected) <= _coverage(data, cited):
        found.add("$.blocks", "coverage", "retain the planned protected text evidence")
    return found.items


def _payload(plan, ref):
    return {"plan_id": str(plan.pk), "source_hash": plan.source.content_hash, "unit_ref": ref}


@transaction.atomic
def enqueue(user, trip_id, *, revision):
    """Schedule every text-bearing unit once; visual-only pauses stay silent."""
    plan = literary.current(user, trip_id, revision=revision)
    config = plan.config_version
    limit = text_context_limit(OPERATION, config)
    pending = []
    for unit in plan.data["units"]:
        if not unit["texts"]:
            continue
        ref = plan.unit_refs["unit:" + unit["local_id"]]
        request = request_for(plan, ref)
        if thematic.context_size(request) > limit:
            raise conflict(
                "A literary unit exceeds the configured context limit.", {"unit_ref": ref}
            )
        pending.append((ref, request))
    receipts = []
    for ref, request in pending:
        job = jobs.enqueue(
            plan.source.trip,
            revision=revision,
            operation=OPERATION,
            input_hash=input_digest(request),
            prompt_version=request.prompt_version,
            config_version=config,
            payload=_payload(plan, ref),
        )
        receipts.append({"unit_ref": ref, "job_id": str(job.pk)})
    _seal_complete(plan)
    return {"plan_id": str(plan.pk), "revision": revision, "jobs": receipts}


def _load(job):
    try:
        plan = literary.current(job.trip.owner, job.trip_id, revision=job.revision)
        ref = job.payload["unit_ref"]
        _, unit = _unit(plan, ref)
    except (ApiError, KeyError):
        raise JobFailure("invalid_contract") from None
    request = request_for(plan, ref)
    if (
        not unit["texts"]
        or job.payload != _payload(plan, ref)
        or job.operation != OPERATION
        or job.config_version != plan.config_version
        or job.input_hash != input_digest(request)
        or job.prompt_version != request.prompt_version
        or thematic.context_size(request) > text_context_limit(OPERATION, job.config_version)
    ):
        raise JobFailure("invalid_contract")
    return plan, ref, unit, request


def _components(plan, unit, output, provenance):
    data = plan.source.data
    trip = plan.source.trip
    revision = plan.source.revision.number
    local = LocalIds()
    for value, canonical in plan.unit_refs.items():
        local.declare("unit", Ref.parse(value).id, Ref.parse(canonical))
    blocks = {block["spec_local_id"]: block for block in output["blocks"]}
    result = []
    with projected_sources(trip.pk, revision, literary._available(data), data["excluded_refs"]):
        for spec in unit["texts"]:
            block = blocks[spec["local_id"]]
            request = catalog.create_request(
                trip,
                {
                    "local_id": spec["local_id"],
                    "type": spec["type"],
                    "role": spec["role"],
                    "subject_ref": spec["subject_ref"],
                    "scope_ref": spec["scope_ref"],
                    "source_refs": block["source_refs"],
                    "description": spec["purpose"],
                    "visual_constraints": [],
                    "priority": "normal",
                    "payload": {"text": block["text"], "source_refs": block["source_refs"]},
                },
                producer="L5",
                local=local,
                dependencies=tuple(block["visual_links"]),
                expected_revision=revision,
            )
            component = catalog.add_text(request, block["text"], provenance_value=provenance)
            result.append(
                {
                    "spec_local_id": spec["local_id"],
                    "request_ref": f"request:{request.pk}",
                    "component_ref": f"component:{component.pk}",
                    "type": spec["type"],
                    "role": spec["role"],
                    "subject_ref": _canonical(plan, spec["subject_ref"]),
                    "scope_ref": _canonical(plan, spec["scope_ref"]),
                    "word_band": spec["word_band"],
                    **block,
                }
            )
    return result


def _preview(plan):
    accepted = {row.unit_ref: row for row in plan.writings.all()}
    units = []
    for unit in plan.data["units"]:
        ref = plan.unit_refs["unit:" + unit["local_id"]]
        writing = accepted.get(ref)
        units.append(
            {
                "unit_ref": ref,
                "kind": unit["kind"],
                "intent": unit["intent"],
                "visual_request_refs": unit["visual_request_refs"],
                "complete": not unit["texts"] or writing is not None,
                "writing_id": str(writing.pk) if writing else None,
                "blocks": writing.components if writing else [],
            }
        )
    return {
        "plan_id": str(plan.pk),
        "source_hash": plan.source.content_hash,
        "title": plan.data["title"],
        "motif": plan.data["motif"],
        "voice": plan.data["voice"],
        "units": units,
        "complete": all(unit["complete"] for unit in units),
    }


def _seal_complete(plan):
    data = _preview(plan)
    if not data["complete"]:
        return None
    version, _ = ManuscriptVersion.objects.get_or_create(
        plan=plan, defaults={"data": data, "content_hash": snapshot.digest(data)}
    )
    if version.content_hash != snapshot.digest(data):
        raise JobFailure("invalid_contract")
    return version


def prepare(job, *, completer=complete):
    plan, ref, unit, request = _load(job)
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema=OPERATION,
        validate=lambda output: problems(plan, ref, output),
    )

    def apply():
        current, current_ref, _, current_request = _load(job)
        if (
            current.pk != plan.pk
            or current_ref != ref
            or input_digest(current_request) != job.input_hash
        ):
            raise JobFailure("invalid_contract")
        if problems(current, ref, answer.data):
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
        try:
            components = _components(current, unit, answer.data, provenance)
        except ApiError as error:
            if error.code == "invalid_contract":
                raise JobFailure("invalid_contract") from None
            raise
        writing = UnitWriting.objects.create(
            plan=current,
            unit_ref=ref,
            job_id=job.pk,
            model_call_id=answer.model_call_id,
            input_hash=job.input_hash,
            data=dict(answer.data),
            components=components,
        )
        version = _seal_complete(current)
        return {
            "writing_id": str(writing.pk),
            "manuscript_id": str(version.pk) if version else None,
        }

    return PreparedResult(apply)


def worker_prepare(job):
    if job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)


@transaction.atomic
def preview(user, trip_id, *, revision):
    plan = literary.current(user, trip_id, revision=revision)
    data = _preview(plan)
    version = ManuscriptVersion.objects.filter(plan=plan).first()
    if data["complete"] and (version is None or snapshot.digest(data) != version.content_hash):
        raise conflict("The manuscript version is not sealed.")
    return {**data, "manuscript_id": str(version.pk) if version else None}
