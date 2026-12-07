"""Build the complete source slice of L5 input under the existing trip lock.

No model calls, no editorial decisions, no production or publication.
The generation boundary checks completeness and the exact source identity.
"""

import hashlib
import json
from copy import deepcopy

from django.db import transaction

from travelbook.catalog import registry
from travelbook.catalog import services as catalog
from travelbook.core.errors import conflict, invalid, not_found
from travelbook.core.refs import TRIP_CONTEXT, Ref
from travelbook.editorial import capacity
from travelbook.editorial.models import EditorialEdit, KnowledgeSnapshot, SupplementInterpretation
from travelbook.interview import interpretation
from travelbook.jobs import services as jobs
from travelbook.knowledge import thematic
from travelbook.trips import services as trips

SCHEMA_VERSION = 1


def digest(data):
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def source_index(data):
    """A stable reference -> path index; excluded sources have no content path."""
    index = {str(TRIP_CONTEXT): {"path": ["trip_context"], "state": "available"}}

    def add(ref, path):
        if ref in index:
            raise conflict("The source index contains duplicate IDs.", {"ref": ref})
        index[ref] = {"path": path, "state": "available"}

    for n, photo in enumerate(data["photo_descriptions"]):
        path = ["photo_descriptions", n]
        add(photo["asset_id"], path)
        for key, name in (("observations", "observation_ref"), ("objects", "object_ref")):
            for j, item in enumerate(photo[key]):
                add(item[name], [*path, key, j])
    for key, field in (
        ("topics", "topic_ref"),
        ("raw_answers", "answer_ref"),
        ("memories", "memory_ref"),
        ("claims", "claim_ref"),
        ("funnels", "funnel_ref"),
        ("available_component_requests", "request_ref"),
    ):
        for n, item in enumerate(data[key]):
            add(item[field], [key, n])
    for ref in data["excluded_refs"]:
        if ref in index:
            raise conflict("An excluded source is also available.", {"ref": ref})
        index[ref] = {"path": None, "state": "excluded"}
    return index


def diagnostics(data, index):
    """Check links in the complete corpus rather than truncating missing input."""
    issues = [{"code": "unprocessed_original", **row} for row in data["pending_originals"]]

    def check(owner, refs):
        for ref in sorted(set(refs) - {None, ""}):
            if index.get(ref, {}).get("state") != "available":
                issues.append({"code": "unavailable_source", "owner_ref": owner, "ref": ref})

    for row in data["topics"]:
        check(row["topic_ref"], [*row["asset_ids"], *row["object_ids"]])
    for row in data["relations"]:
        check(row["relation_id"], [row["left_ref"], row["right_ref"], *row["source_refs"]])
    for row in data["raw_answers"]:
        check(row["answer_ref"], [row["scope_ref"], row["asset_ref"]])
    for row in data["funnels"]:
        check(row["funnel_ref"], [row["scope_ref"]])
    for row in data["memories"]:
        check(
            row["memory_ref"],
            [
                *row["original_answer_refs"],
                *row["claim_refs"],
                *row["topic_refs"],
                *row["event_asset_ids"],
                *row["context_asset_ids"],
            ],
        )
    for row in data["claims"]:
        check(row["claim_ref"], [row["subject_ref"], row["scope_ref"], *row["source_refs"]])
    for row in data["available_component_requests"]:
        check(
            row["request_ref"],
            [
                row["subject_ref"],
                row["scope_ref"],
                *row["source_refs"],
                *row["dependencies"],
                *row["payload_refs"],
            ],
        )
    check("protected_refs", data["protected_refs"])
    context = data["trip_context"] or {}
    check(str(TRIP_CONTEXT), [*context.get("answer_refs", []), *context.get("claim_refs", [])])
    return issues


def trip_context(name, raw_answers, claims):
    """Only supplied project name and evidence in the reserved trip scope."""
    scope = str(TRIP_CONTEXT)
    context = {}
    if name:
        context["name"] = name
    answer_refs = [
        row["answer_ref"]
        for row in raw_answers
        if row["scope_ref"] == scope and row["status"] == "answered"
    ]
    claim_refs = [row["claim_ref"] for row in claims if row["scope_ref"] == scope]
    if answer_refs:
        context["answer_refs"] = sorted(answer_refs)
    if claim_refs:
        context["claim_refs"] = sorted(claim_refs)
    return context or None


@transaction.atomic
def capture(user, trip_id, *, revision):
    """Owner-only, stable source capture. Replay unchanged input returns one row."""
    if type(revision) is not int or revision < 1:
        raise invalid("Provide expected_revision.")
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase", "language", "name"])
    if stamp.reason == "editorial_edit":
        edit = (
            EditorialEdit.objects.filter(trip=trip, result__revision=stamp)
            .select_related("result")
            .first()
        )
        if edit is None or digest(edit.result.data) != edit.result.content_hash:
            raise conflict("The editorial revision has no valid source snapshot.")
        accepted = (
            SupplementInterpretation.objects.filter(trip=trip, result__revision=stamp)
            .select_related("result")
            .order_by("-result__created_at", "-pk")
            .first()
        )
        result = accepted.result if accepted else edit.result
        if digest(result.data) != result.content_hash:
            raise conflict("The editorial revision has no valid source snapshot.")
        return result
    if trip.phase not in {"interviewing", "interview_closed"}:
        raise conflict("The trip has not reached the interview.")
    visual = thematic.editorial_source(trip, revision=revision)
    interview = interpretation.editorial_source(trip, revision=revision)
    requests, excluded = catalog.editorial_requests(trip, revision=revision)
    data = {
        **visual,
        **interview,
        "schema_version": SCHEMA_VERSION,
        "revision": revision,
        "language": trip.language,
        "trip_context": trip_context(trip.name, interview["raw_answers"], visual["claims"]),
        "editorial_preferences": {},
        "source_corpus_refs": sorted(row["asset_id"] for row in visual["photo_descriptions"]),
        "text_capacity_bands": capacity.manifest(),
        "available_component_requests": requests,
        "excluded_refs": sorted(set(visual["excluded_refs"]) | set(excluded)),
        "component_capabilities": [
            {
                "type": entry.id,
                "roles": list(entry.slot_roles),
                "name": entry.name,
                "required_evidence": entry.required_evidence,
                "production": entry.production,
                "fallback": entry.fallback,
            }
            for entry in registry.entries().values()
        ],
        "component_registry_hash": registry.digest(),
    }
    mark_superseded_originals(data)
    reindex(data)
    row, _ = KnowledgeSnapshot.objects.get_or_create(
        trip=trip,
        revision=stamp,
        content_hash=digest(data),
        defaults={"schema_version": SCHEMA_VERSION, "data": data},
    )
    return row


def mark_superseded_originals(data):
    """Keep verbatim originals, but explicitly label the retracted assertion.

    An answer can support more than one claim. Do not silently drop the
    remaining facts or treat the original as current factual truth.
    """
    refs = {}
    for claim in data.get("retracted_claim_sources", []):
        for ref in claim["source_refs"]:
            refs.setdefault(ref, []).append(claim["claim_ref"])
    for row in data["raw_answers"]:
        if row["answer_ref"] in refs:
            row["superseded_claim_refs"] = sorted(refs[row["answer_ref"]])


def read_ref(data, value):
    """Resolve current editorial evidence by its frozen index, not old ORM state."""
    try:
        ref = Ref.parse(value)
    except ValueError:
        raise invalid("Provide a canonical source reference.") from None
    if str(ref) != value:
        raise invalid("Provide a canonical source reference.")
    entry = data["source_index"].get(value)
    if entry is None or entry["state"] != "available" or entry["path"] is None:
        raise not_found()
    result = data
    for part in entry["path"]:
        result = result[part]
    return result


@transaction.atomic
def review(user, trip_id, *, ref=None):
    """Read the current owner-scoped editorial revision and its evidence."""
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip)
    row = capture(user, trip_id, revision=stamp.number)
    if ref is not None:
        return {
            "revision": stamp.number,
            "source_snapshot_hash": row.content_hash,
            "source_ref": ref,
            "source": read_ref(row.data, ref),
        }
    data = row.data
    tickets = {
        str(ticket.job_id): ticket.answer_ref
        for ticket in SupplementInterpretation.objects.filter(trip=trip, source__revision=stamp)
    }
    interpretation_jobs = [
        {
            "job_id": job["job_id"],
            "answer_ref": tickets[job["job_id"]],
            "status": job["status"],
        }
        for job in jobs.operation_records(trip, revision=stamp.number, operation="l4")
        if job["job_id"] in tickets
    ]
    return {
        "revision": stamp.number,
        "source_revision": data.get("source_revision", stamp.number),
        "source_snapshot_hash": row.content_hash,
        "source_complete": data["source_complete"],
        "source_index": data["source_index"],
        "protected_refs": data["protected_refs"],
        "excluded_refs": data["excluded_refs"],
        "diagnostics": data["diagnostics"],
        "pending_originals": data["pending_originals"],
        "interpretation_jobs": interpretation_jobs,
        "text_corrections": [
            {
                "answer_ref": answer["answer_ref"],
                "corrects_claim_ref": answer["corrects_claim_ref"],
                "status": answer.get("interpretation_status", "unprocessed"),
                "replacement_refs": [
                    claim["claim_ref"]
                    for claim in data["claims"]
                    if claim["supersedes_ref"] == answer["corrects_claim_ref"]
                    and answer["answer_ref"] in claim["source_refs"]
                ],
            }
            for answer in data["raw_answers"]
            if answer.get("corrects_claim_ref")
        ],
    }


def reindex(data):
    """Rebuild the source index and all structural diagnostics after a projection."""
    data["source_index"] = source_index(data)
    issues = diagnostics(data, data["source_index"])
    assets = {row["asset_id"] for row in data["photo_descriptions"]}
    covered = {ref for row in data["topics"] for ref in row["asset_ids"]}
    issues.extend({"code": "asset_without_topic", "ref": ref} for ref in sorted(assets - covered))
    if "source_corpus_refs" in data:
        manifest = set(data["source_corpus_refs"])
        excluded = set(data["excluded_refs"])
        issues.extend(
            {"code": "missing_corpus_asset", "ref": ref}
            for ref in sorted(manifest - assets - excluded)
        )
        issues.extend(
            {"code": "unexpected_corpus_asset", "ref": ref} for ref in sorted(assets - manifest)
        )
    data["diagnostics"] = issues
    data["source_complete"] = not issues


@transaction.atomic
def require_ready(user, trip_id, *, revision, expected_hash=None):
    """The source boundary for PR-16; never starts generation.

    Callers bind their logical job to this exact revision and content hash.
    A historical hash is not permission to plan on an obsolete projection.
    Pending originals and structural diagnostics must be resolved explicitly.
    """
    trip = trips.get_trip(user, trip_id)
    trips.revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase not in {"interview_closed", "editing"}:
        raise conflict("Close the interview before preparing literary input.")
    row = capture(user, trip_id, revision=revision)
    if expected_hash is not None and row.content_hash != expected_hash:
        raise conflict("The literary source changed.", {"source_snapshot_hash": row.content_hash})
    data = deepcopy(row.data)
    if "source_corpus_refs" not in data or "text_capacity_bands" not in data:
        raise conflict("The literary source manifest is incomplete.")
    reindex(data)
    if digest(row.data) != row.content_hash or data != row.data:
        raise conflict("The literary source failed its integrity check.")
    if not data["source_complete"] or data["pending_originals"]:
        raise conflict(
            "Resolve the outstanding literary sources first.",
            {"diagnostics": data["diagnostics"], "pending_originals": data["pending_originals"]},
        )
    return row
