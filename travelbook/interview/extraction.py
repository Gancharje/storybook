"""L4 extraction contract and atomic materialization; no adaptive dispatch."""

from dataclasses import dataclass, field

from django.db import transaction

from travelbook.contracts.checks import REF_KEYS, envelope_problems, local_ids, members
from travelbook.contracts.loader import payload_problems
from travelbook.contracts.problems import Problems, refusal
from travelbook.core.refs import LocalIds, Ref, projected_source_allowed, resolve
from travelbook.gateway.services import accepted_provenance
from travelbook.knowledge import refs
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips


@dataclass(frozen=True)
class ExtractionContext:
    """Exact references actually supplied to the model, not the whole database."""

    originals: dict[str, str]
    allowed_refs: frozenset[str]
    event_eligible: frozenset[str] = field(default_factory=frozenset)
    existing_event_assets: dict[str, frozenset[str]] = field(default_factory=dict)
    trigger_originals: frozenset[str] | None = None
    correction: dict | None = None
    correction_answer_ref: str = ""


def problems(context, response):
    found = Problems()
    if not isinstance(response, dict):
        found.add("$", "type", "L4 must return an object")
        return found.items
    found.extend(envelope_problems("l4", response))
    if found.items:
        return found.items
    declared = {f"{row.kind}:{row.token}" for row in local_ids(response)}
    for item in response["requests"]:
        found.extend(payload_problems(item["type"], item["payload"]))
    if found.items:
        return found.items
    for key, value, path, _, _ in members(response):
        if key not in REF_KEYS or value is None:
            continue
        for ref in value if isinstance(value, list) else [value]:
            if ref is not None and ref not in context.allowed_refs and ref not in declared:
                found.add(path, "ref", "reference was not supplied or declared")
    for item in response["claims"]:
        originals = [
            context.originals[ref] for ref in item["source_refs"] if ref in context.originals
        ]
        if item["certainty"] == "stated" and not originals:
            found.add("$.claims", "source", "stated claim needs a supplied original")
        excerpt = item["exact_excerpt"]
        if excerpt is not None and not any(excerpt in original for original in originals):
            found.add("$.claims", "excerpt", "excerpt must occur verbatim in a cited original")
        # A local memory can be created before its claims, but claims cannot
        # cite other not-yet-materialized local claims or requests.
        refs_used = [item["subject_ref"], item["scope_ref"], *item["source_refs"]]
        if any(ref in declared and not ref.startswith("memory:") for ref in refs_used):
            found.add("$.claims", "dependency", "unsupported forward claim dependency")
    updates = set()
    for item in response["memories"]:
        if not set(item["original_answer_refs"]) <= set(context.originals):
            found.add("$.memories", "source", "memory needs supplied original answers")
        existing = item["existing_ref"]
        eligible = context.event_eligible | context.existing_event_assets.get(existing, frozenset())
        if not set(item["event_asset_ids"]) <= eligible:
            found.add("$.memories", "photo", "context-only photos cannot become event evidence")
        if context.trigger_originals is not None and not (
            set(item["original_answer_refs"]) & context.trigger_originals
        ):
            found.add("$.memories", "source", "memory must cite an original from this trigger")
        if existing is not None:
            if existing not in context.allowed_refs or existing in declared or existing in updates:
                found.add("$.memories", "ref", "invalid or repeated existing memory")
            updates.add(existing)
    if context.correction is not None:
        candidates = _correction_candidates(context, response)
        if len(candidates) != 1:
            found.add("$.claims", "correction", "exactly one grounded replacement is required")
        else:
            local_ref = "claim:" + candidates[0]["local_id"]
            for memory_ref in context.correction["memory_refs"]:
                if not any(
                    row["existing_ref"] == memory_ref and local_ref in row["claim_refs"]
                    for row in response["memories"]
                ):
                    found.add("$.memories", "correction", "update the affected memory")
    return found.items


def _correction_candidates(context, response):
    target = context.correction
    if target is None:
        return []
    aliases = {
        "memory:" + row["local_id"]: row["existing_ref"]
        for row in response["memories"]
        if row["existing_ref"] is not None
    }
    return [
        item
        for item in response["claims"]
        if aliases.get(item["subject_ref"], item["subject_ref"]) == target["subject_ref"]
        and aliases.get(item["scope_ref"], item["scope_ref"]) == target["scope_ref"]
        and item["predicate"] == target["predicate"]
        and item["certainty"] == "stated"
        and context.correction_answer_ref in item["source_refs"]
        and item["exact_excerpt"]
        and item["exact_excerpt"] in context.originals[context.correction_answer_ref]
    ]


def _canonical(local, text):
    ref = Ref.parse(text)
    return str(local.canonical(ref) or ref)


def _rewrite(value, local, key=None):
    if isinstance(value, dict):
        return {k: _rewrite(v, local, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_rewrite(row, local, key) for row in value]
    if isinstance(value, str) and key in REF_KEYS:
        return _canonical(local, value)
    return value


def _resolve(trip, revision, text, kind):
    ref = Ref.parse(text)
    outcome = resolve(trip.pk, ref, revision=revision)
    if ref.kind != kind or not outcome.ok or outcome.record is None:
        found = Problems()
        found.add("$", "ref", "reference is not active in this trip")
        raise refusal(found)
    return outcome.record


@transaction.atomic
def accept(job, context, answer, *, preserve_prior_claim=False):
    """Apply one accepted call under the worker's final revision/lease CAS.

    Existing memories retain their identity and originals. No action is
    executed here; the canonical proposal is returned to the next PR.
    """
    trip, revision = job.trip, job.revision
    trips.revision_in_force(trip, expected_revision=revision)
    errors = problems(context, answer.data)
    if errors:
        raise refusal(errors)
    provenance = accepted_provenance(
        trip, answer.model_call_id, revision=revision, operation="l4", job_id=job.id
    )
    local = LocalIds()
    memories = []
    for item in answer.data["memories"]:
        existing = (
            _resolve(trip, revision, item["existing_ref"], "memory")
            if item["existing_ref"] is not None
            else None
        )
        if preserve_prior_claim and existing is not None:
            # Editorial reconciliation has a separate validated, immutable
            # snapshot materialization. Bind the stable memory identity here;
            # never mutate the acquisition row or its historical claim links.
            ref = item["existing_ref"]
            if (
                context.correction is None
                or ref not in context.correction["memory_refs"]
                or not projected_source_allowed(trip.pk, revision, ref)
            ):
                found = Problems()
                found.add("$.memories", "correction", "invalid projected memory update")
                raise refusal(found)
            local.declare("memory", item["local_id"], refs.memory_ref(existing))
            continue
        memory = knowledge.record_memory(
            trip,
            summary=item["summary"],
            answer_refs=item["original_answer_refs"],
            claims=[],
            topic_refs=item["topic_refs"],
            event_asset_ids=item["event_asset_ids"],
            context_asset_ids=item["context_asset_ids"],
            visual_constraints=item["visual_constraints"],
            priority=item["priority"],
            provenance_value=provenance,
            expected_revision=revision,
            existing=existing,
        )
        local.declare("memory", item["local_id"], refs.memory_ref(memory))
        memories.append((memory, item["claim_refs"]))
    candidates = _correction_candidates(context, answer.data)
    corrected = candidates[0]["local_id"] if candidates else None
    for item in answer.data["claims"]:
        subject = _canonical(local, item["subject_ref"])
        scope = _canonical(local, item["scope_ref"])
        sources = [_canonical(local, ref) for ref in item["source_refs"]]
        fields = {
            "subject_ref": subject,
            "scope_ref": scope,
            "predicate": item["predicate"],
            "value": item["value"],
            "certainty": item["certainty"],
            "source_refs": sources,
            "excerpt": item["exact_excerpt"],
            "provenance_value": provenance,
            "expected_revision": revision,
        }
        if item["local_id"] == corrected:
            claim = knowledge.correct_claim(
                trip,
                target_ref=context.correction["claim_ref"],
                preserve_prior=preserve_prior_claim,
                **fields,
            )
        else:
            claim = knowledge.record_claim(trip, deduplicate=True, **fields)
        local.declare("claim", item["local_id"], refs.claim_ref(claim))
    for memory, claim_refs in memories:
        linked = [
            _resolve(trip, revision, _canonical(local, ref), "claim")
            for ref in claim_refs
            if context.correction is None or ref != context.correction["claim_ref"]
        ]
        knowledge.add_claims(trip, memory, *linked, expected_revision=revision)
    for item in answer.data["requests"]:
        made = knowledge.create_request(
            trip,
            item,
            producer="L4",
            local=local,
            activation={"model_call": str(answer.model_call_id)},
            expected_revision=revision,
        )
        local.declare("request", item["local_id"], knowledge.ref_of(made))
    return {
        "local_refs": local.mapping(),
        "action": _rewrite(answer.data["action"], local),
        "fallback_actions": _rewrite(answer.data["fallback_actions"], local),
    }
