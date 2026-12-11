"""Complete, trip-scoped editorial reads of L1, L2 and accumulated knowledge."""

from collections import defaultdict
from dataclasses import asdict

from travelbook.contracts.problems import Problems, refusal
from travelbook.knowledge import analysis, grouping, services
from travelbook.knowledge.models import (
    MEMORY_SUMMARY_MAX_LENGTH,
    Claim,
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    Relation,
    Topic,
)


def _rows(model, trip):
    return model.objects.filter(trip_id=trip.pk).select_related("revision").order_by("pk")


def _stamp(kind, row):
    return {"ref": f"{kind}:{row.pk}", "revision": row.revision.number}


def _versions(row):
    return {
        "model_id": row.model_id,
        "prompt_version": row.prompt_version,
        "config_version": row.config_version,
        "input_hash": row.input_hash,
    }


def _analyses(trip, accepted):
    for row in _rows(PhotoAnalysis, trip):
        current = accepted.get(row.asset_ref)
        issue = None
        if row.status == "failed":
            issue = "failed_analysis"
        elif current is None or current.pk != row.pk:
            issue = "superseded"
        yield {
            **_stamp("analysis", row),
            "asset_ref": row.asset_ref,
            "description": row.description,
            "content_hash": row.content_hash,
            "model_call_id": str(row.model_call_id) if row.model_call_id else None,
            "provenance": {"producer": "L1", **_versions(row)},
            "_requires": [row.asset_ref],
            "_issue": issue,
        }


def _details(trip, accepted):
    for kind, model in (("observation", Observation), ("object", ObjectCandidate)):
        for row in _rows(model, trip):
            current = accepted.get(row.asset_ref)
            issue = None
            if not row.active:
                issue = "inactive"
            elif row.analysis_id and (current is None or current.pk != row.analysis_id):
                issue = "superseded"
            data = (
                {"text": row.text}
                if kind == "observation"
                else {
                    "label": row.label,
                    "attributes": row.attributes,
                    "bbox": (
                        [row.bbox_xmin, row.bbox_ymin, row.bbox_xmax, row.bbox_ymax]
                        if row.bbox_xmin is not None
                        else None
                    ),
                }
            )
            yield {
                **_stamp(kind, row),
                **data,
                "asset_ref": row.asset_ref,
                "analysis_id": str(row.analysis_id) if row.analysis_id else None,
                "certainty": row.certainty,
                "_requires": [row.asset_ref],
                "_issue": issue,
            }


def _topics(trip, current):
    rows = _rows(Topic, trip).select_related("grouping").prefetch_related("memberships")
    for row in rows.order_by("position", "pk"):
        issue = None
        if row.retracted:
            issue = "superseded"
        elif current is None or current.pk != row.grouping_id:
            issue = "stale_grouping"
        members = sorted(
            (member.asset_ref, member.object_ref)
            for member in row.memberships.all()
            if member.trip_id == trip.pk
        )
        if len(members) != len(row.memberships.all()) and issue is None:
            issue = "unresolved_dependency"
        assets = [asset for asset, obj in members if not obj]
        objects = [obj for _, obj in members if obj]
        yield {
            **_stamp("topic", row),
            "title": row.title,
            "summary": row.summary,
            "position": row.position,
            "grouping_id": str(row.grouping_id),
            "asset_refs": assets,
            "object_refs": objects,
            "memberships": [
                {"asset_ref": asset, "object_ref": obj} for asset, obj in members
            ],
            "provenance": {
                "producer": "L2",
                **_versions(row.grouping),
                "model_call_ids": row.grouping.model_call_ids,
            },
            "_requires": [*assets, *objects, *(asset for asset, _ in members)],
            "_issue": issue,
        }


def _claims(trip):
    rows = list(_rows(Claim, trip))
    superseded = {row.supersedes_id for row in rows if row.supersedes_id}
    for row in rows:
        issue = None
        if row.pk in superseded:
            issue = "superseded"
        elif row.status == "retracted":
            issue = "inactive"
        yield {
            **_stamp("claim", row),
            "subject_ref": row.subject_ref,
            "scope_ref": row.scope_ref,
            "predicate": row.predicate,
            "value": row.value,
            "status": row.status,
            "source_refs": row.source_refs,
            "excerpt": row.excerpt,
            "_requires": [row.subject_ref, row.scope_ref, *row.source_refs],
            "_issue": issue,
        }


def _memories(trip):
    for row in _rows(Memory, trip).prefetch_related("claims"):
        claims = sorted(f"claim:{claim.pk}" for claim in row.claims.all())
        yield {
            **_stamp("memory", row),
            "summary": row.summary,
            "original_answer_refs": row.original_answer_refs,
            "claim_refs": claims,
            "topic_refs": row.topic_refs,
            "event_asset_ids": row.event_asset_ids,
            "context_asset_ids": row.context_asset_ids,
            "visual_constraints": row.visual_constraints,
            "priority": row.priority,
            "_requires": [
                *row.original_answer_refs,
                *claims,
                *row.topic_refs,
                *row.event_asset_ids,
                *row.context_asset_ids,
            ],
            "_issue": None if row.active else "inactive",
        }


def read(trip) -> dict:
    """Enumerate all rows before deciding which can be used in the document."""
    versions = analysis.versions_in_force()
    accepted = analysis.accepted_in_force(trip, versions)
    grouping_versions = grouping.versions_in_force()
    try:
        current = grouping.grouping_in_force(trip, grouping_versions, l1_versions=versions)
    except analysis.AnalysisBlocked:
        current = None
    evidence = defaultdict(list)
    evidence_manifest = {}
    for row in _rows(Evidence, trip):
        edge = {
            "evidence_id": str(row.pk),
            "source_ref": row.source_ref,
            "revision": row.revision.number,
            "status": row.status,
            "provenance": row.provenance,
        }
        evidence[row.target_ref].append(edge)
        # Keep the full local edge for input identity, even when its target
        # is absent. Original payloads do not enter selectable material.
        evidence_manifest[str(row.pk)] = {
            **edge,
            "target_ref": row.target_ref,
            "original_text": row.original_text,
            "original_data": row.original_data,
            "supersedes_id": str(row.supersedes_id) if row.supersedes_id else None,
        }
    links = [
        {
            "ref": f"relation:{row.pk}",
            "kind": row.kind,
            "left_ref": row.left_ref,
            "right_ref": row.right_ref,
            "source_refs": row.source_refs,
            "description": row.description,
            "revision": row.revision.number,
            "_issue": (
                "inactive"
                if not row.active
                else "stale_grouping"
                if current is None
                else "superseded"
                if row.grouping_id != current.pk
                else None
            ),
        }
        for row in _rows(Relation, trip)
    ]
    return {
        "rows": [
            *_analyses(trip, accepted),
            *_details(trip, accepted),
            *_topics(trip, current),
            *_claims(trip),
            *_memories(trip),
        ],
        "accepted": {ref: str(row.pk) for ref, row in accepted.items()},
        "grouped": current is not None,
        "versions": {"L1": asdict(versions), "L2": asdict(grouping_versions)},
        "evidence": dict(evidence),
        "evidence_manifest": evidence_manifest,
        "links": links,
    }


def expected_refs(trip) -> set[str]:
    """The database manifest, independent of the projection's row readers."""
    models = (
        ("analysis", PhotoAnalysis),
        ("observation", Observation),
        ("object", ObjectCandidate),
        ("topic", Topic),
        ("memory", Memory),
        ("claim", Claim),
    )
    return {
        f"{kind}:{pk}"
        for kind, model in models
        for pk in model.objects.filter(trip_id=trip.pk).values_list("pk", flat=True)
    }


def validate_replacement(field: str, value: object) -> None:
    """Apply the owning module's existing claim and summary value rules."""
    problems = Problems()
    if field == "value":
        services._value_problems(value, "$.replacement.value", problems)
    elif field == "summary":
        services._text(value, "$.replacement.value", field, MEMORY_SUMMARY_MAX_LENGTH, problems)
        if isinstance(value, str) and not value.strip():
            problems.add("$.replacement.value", "text", "The summary must not be blank.")
    else:
        raise ValueError("Not a knowledge correction field.")
    if problems:
        raise refusal(problems)
