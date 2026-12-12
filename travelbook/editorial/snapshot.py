"""The complete L5 corpus projection and its immutable, current-only versions."""

import hashlib
import json
from contextlib import contextmanager
from dataclasses import asdict

from django.db import transaction

from travelbook.catalog import corpus as catalog
from travelbook.catalog import registry
from travelbook.contracts import loader
from travelbook.core.errors import conflict
from travelbook.core.refs import TRIP_CONTEXT
from travelbook.editorial import overlay
from travelbook.editorial.models import KnowledgeSnapshot
from travelbook.interview import corpus as interview
from travelbook.knowledge import corpus as knowledge
from travelbook.trips import corpus as trips
from travelbook.trips import services as trip_services

CONTEXT = str(TRIP_CONTEXT)
# Version 2 includes the independently enumerated evidence targets.
SCHEMA_VERSION = 2

DIAGNOSTICS = {
    "missing_analysis": (
        "blocker",
        "An active photo has no current accepted analysis.",
        "Complete L1.",
    ),
    "stale_grouping": (
        "blocker",
        "The grouping does not cover the current L1 input.",
        "Complete L2.",
    ),
    "inactive": (
        "info",
        "This record is no longer selectable.",
        "Retain it for history.",
    ),
    "superseded": (
        "info",
        "A later or different input has replaced this record.",
        "Use current material.",
    ),
    "excluded": (
        "info",
        "This record was excluded.",
        "Restore it explicitly if needed.",
    ),
    "failed_analysis": (
        "info",
        "This analysis attempt failed.",
        "Use an accepted attempt.",
    ),
    "failed_request": (
        "info",
        "This component request failed.",
        "Review its production or fallback.",
    ),
    "optional_missing": (
        "info",
        "Optional input has not been supplied.",
        "Leave it unset or supply it explicitly.",
    ),
    "unresolved_dependency": (
        "blocker",
        "A required reference cannot be used in this trip.",
        "Review or regenerate the affected material.",
    ),
    "protected_unavailable": (
        "blocker",
        "A selected hero is not available.",
        "Restore it or explicitly withdraw it.",
    ),
    "retired_dependency": (
        "info",
        "This material depends on historical or excluded input.",
        "Keep it for audit; use current material.",
    ),
    "unresolved_evidence": (
        "blocker",
        "An evidence source or target cannot be used in this trip.",
        "Review or regenerate the affected evidence.",
    ),
    "retired_evidence": (
        "info",
        "An evidence source is historical or excluded.",
        "Keep the evidence for audit; use current sources.",
    ),
    "unresolved_topic_link": (
        "blocker",
        "A topic link has an unavailable endpoint or required source.",
        "Review the link or complete grouping again.",
    ),
    "retired_topic_link": (
        "info",
        "A topic link depends on historical input.",
        "Keep the link for audit; use current grouping.",
    ),
}

SECTIONS = {
    "topic": "topics",
    "answer": "raw_answers",
    "memory": "memories",
    "claim": "claims",
    "request": "available_component_requests",
}


def _kind(ref):
    return ref.split(":", 1)[0]


def _diagnose(found, ref, code, **details):
    severity, message, remedy = DIAGNOSTICS[code]
    found["diagnostics"].append(
        {
            "ref": ref,
            "code": code,
            "severity": severity,
            "message": message,
            "remedy": remedy,
            **details,
        }
    )


def _index(found, ref, path):
    found["source_index"][ref] = {"status": "material", "path": path}


def _append(found, section, row):
    target = found["document"][section]
    path = [section, len(target)]
    target.append(row)
    _index(found, row["ref"], path)
    return path


def _blocking(code):
    return DIAGNOSTICS[code][0] == "blocker"


def _support_issue(sources, known, issues):
    """No usable supporting evidence is different from a lost association.

    Explicit row dependencies remain mandatory. Where evidence rows exist,
    at least one must still support the target; an unavailable additional
    association is diagnosed separately without discarding supported material.
    A record with no evidence rows is governed by its explicit dependencies.
    """
    if not sources or any(source in known and source not in issues for source in sources):
        return None
    if any(source not in known or _blocking(issues[source]) for source in sources):
        return "unresolved_evidence"
    return "retired_evidence"


def _current_evidence_ids(manifest):
    """Both recorded and verified evidence can support material.

    Evidence is written once; retirement is represented by a successor,
    not by mutating the old status. Only a local, same-target successor
    retires its predecessor. The full manifest is still hashed.
    """
    replaced = {
        edge["supersedes_id"]
        for edge in manifest.values()
        if edge["supersedes_id"] in manifest
        and manifest[edge["supersedes_id"]]["target_ref"] == edge["target_ref"]
    }
    return {
        ident
        for ident, edge in manifest.items()
        if ident not in replaced and edge["status"] in ("recorded", "verified")
    }


def _available(rows, expected, evidence, current_evidence):
    """Resolve mandatory dependencies and supporting evidence to a fixed point.

    Asset protection is checked on the actual protected ref after resolution,
    not inferred for every hero-role component request. Historical requests
    retire like other historical material, even if their photo is protected.
    """
    issues = {ref: row["_issue"] for ref, row in rows.items() if row["_issue"]}
    known = expected | {CONTEXT}
    supporting = {
        ref: {
            item["source_ref"]
            for item in evidence.get(ref, ())
            if item["evidence_id"] in current_evidence
        }
        for ref in rows
    }
    changed = True
    while changed:
        changed = False
        for ref, row in rows.items():
            previous = issues.get(ref)
            if previous not in (None, "retired_dependency", "retired_evidence"):
                continue
            required = set(row["_requires"])
            support_issue = (
                "retired_evidence"
                if evidence.get(ref) and not supporting[ref]
                else _support_issue(supporting[ref], known, issues)
            )
            if not required <= known or any(
                source in issues and _blocking(issues[source]) for source in required
            ):
                code = "unresolved_dependency"
            elif support_issue == "unresolved_evidence":
                code = support_issue
            elif required & issues.keys():
                code = "retired_dependency"
            elif support_issue:
                code = support_issue
            else:
                code = previous
            if code != previous:
                issues[ref] = code
                changed = True
    return issues


def _usable_evidence(found, evidence, expected, issues, current_evidence):
    """Account for each unusable evidence edge without reading foreign rows."""
    usable = {}
    for target, items in sorted(evidence.items()):
        for item in items:
            source = item["source_ref"]
            if target not in expected:
                ref = f"evidence:{item['evidence_id']}"
                code = "unresolved_evidence"
            elif item["evidence_id"] not in current_evidence:
                ref, code = target, "retired_evidence"
            elif source not in expected and source != CONTEXT:
                ref, code = target, "unresolved_evidence"
            elif source in issues:
                ref = target
                code = "unresolved_evidence" if _blocking(issues[source]) else "retired_evidence"
            else:
                usable.setdefault(target, []).append(item)
                continue
            _diagnose(found, ref, code, evidence_id=item["evidence_id"])
    return usable


def _material(row, evidence):
    material = {key: value for key, value in row.items() if not key.startswith("_")}
    material["evidence"] = evidence.get(row["ref"], [])
    return material


def _document(trip):
    schema = loader.schema("l5_plan")["properties"]["units"]["items"]["properties"]
    bands = schema["texts"]["items"]["properties"]["word_band"]["enum"]
    return {
        "language": trip.language,
        "trip_context": None,
        "photo_descriptions": [],
        "topics": [],
        "raw_answers": [],
        "memories": [],
        "claims": [],
        "available_component_requests": [],
        "protected_refs": [],
        "excluded_refs": [],
        "text_capacity_bands": list(bands),
        "editorial_preferences": {},
        "component_capabilities": {
            name: {**asdict(entry), "slot_roles": list(entry.slot_roles)}
            for name, entry in sorted(registry.entries().items())
        },
        "component_registry_version": registry.digest(),
        "contract_version": loader.VERSION,
        "text_capacity_version": loader.digest("l5_plan"),
        "topic_links": [],
    }


def _context(found):
    doc = found["document"]
    answers = {
        row["ref"]: row
        for row in doc["raw_answers"]
        if row["status"] == "answered" and row["selectable"]
    }
    answer_refs = {
        ref
        for ref, row in answers.items()
        if row["scope_ref"] == CONTEXT
        and (row["original_text"] or row["option_labels"] or row["hero_ref"] or row["context_ref"])
    }
    claim_refs = []
    for row in doc["claims"]:
        if row["scope_ref"] != CONTEXT:
            continue
        claim_refs.append(row["ref"])
        answer_refs.update(ref for ref in row["source_refs"] if ref in answers)
    if answer_refs or claim_refs:
        doc["trip_context"] = {
            "answer_refs": sorted(answer_refs),
            "claim_refs": sorted(claim_refs),
        }
    else:
        _diagnose(found, CONTEXT, "optional_missing")


def materialization_graph(trip) -> dict:
    """Reuse the same currentness, correction and dependency graph under the trip lock."""
    trip_services.revision_in_force(trip)
    trips.generation(trip)
    photos = trips.photos(trip)
    kept = knowledge.read(trip)
    answers = interview.answers(trip)
    requests = catalog.requests(trip)
    expected = (
        trips.expected_refs(trip)
        | knowledge.expected_refs(trip)
        | interview.expected_refs(trip)
        | catalog.expected_refs(trip)
    )
    projected_refs = [row["ref"] for row in [*photos, *kept["rows"], *answers, *requests]]
    if set(projected_refs) != expected or len(projected_refs) != len(expected):
        raise RuntimeError("The projection does not enumerate the complete corpus.")
    accepted = kept["accepted"]
    for row in photos:
        ref = row["ref"]
        row["_issue"] = (
            "inactive" if not row["active"] else None if ref in accepted else "missing_analysis"
        )
        # A photo is selectable here only together with its accepted L1 row.
        # Feed this dependency into eligibility before constructing index paths.
        row["_requires"] = [f"analysis:{accepted[ref]}"] if ref in accepted else []
    rows = {row["ref"]: row for row in [*photos, *kept["rows"], *answers, *requests]}
    history = overlay.history(trip)
    protected = overlay.apply(rows, answers, kept["evidence"], kept["links"], history)
    current_evidence = _current_evidence_ids(kept["evidence_manifest"])
    issues = _available(rows, expected, kept["evidence"], current_evidence)
    return {
        "rows": rows,
        "issues": issues,
        "protected": protected,
        "current_evidence": current_evidence,
        "kept": kept,
        "photos": photos,
        "answers": answers,
        "expected": expected,
        "history": history,
    }


@transaction.atomic
def project(trip) -> dict:
    """Freeze a trip's material and account for every corpus ID, without writing rows."""
    graph = materialization_graph(trip)
    rows, issues = graph["rows"], graph["issues"]
    protected, current_evidence = graph["protected"], graph["current_evidence"]
    kept, photos = graph["kept"], graph["photos"]
    answers, expected, history = graph["answers"], graph["expected"], graph["history"]
    accepted = kept["accepted"]
    found = {"document": _document(trip), "source_index": {}, "diagnostics": []}
    doc = found["document"]
    doc["protected_refs"] = sorted(protected)
    if history:
        # Historical values remain in the append-only rows, not selectable L5 text.
        doc["correction_history_digest"] = _digest(overlay.manifest(history))
    evidence = kept["evidence"]
    # Even nonselectable material participates in the input identity. Only its
    # hash, not its text or unresolved dependencies, is exposed in the document.
    doc["corpus_content_hashes"] = {
        ref: _digest({"row": row, "evidence": evidence.get(ref, [])})
        for ref, row in sorted(rows.items())
    }
    # Hash every evidence edge independently of the target's existence or
    # selectability. A diagnostic alone cannot represent its full contents.
    doc["evidence_content_hashes"] = {
        ident: _digest(edge) for ident, edge in sorted(kept["evidence_manifest"].items())
    }
    # Keep the owning reader's edge targets independently of the material
    # lists. A hidden target can justify omission without exposing its words;
    # a lost edge of a selectable target must not masquerade as an omission.
    doc["evidence_targets"] = {
        ident: edge["target_ref"] for ident, edge in sorted(kept["evidence_manifest"].items())
    }
    doc["knowledge_versions"] = kept["versions"]
    doc["topic_link_hashes"] = {link["ref"]: _digest(link) for link in kept["links"]}
    evidence = _usable_evidence(found, evidence, expected, issues, current_evidence)

    for ref, code in sorted(issues.items()):
        found["source_index"][ref] = {"status": "diagnostic"}
        _diagnose(found, ref, code)
        if code == "excluded":
            doc["excluded_refs"].append(ref)

    paths = {}
    for row in photos:
        ref = row["ref"]
        if ref in issues:
            continue
        analysis_id = accepted[ref]
        analysis_ref = f"analysis:{analysis_id}"
        photo = _material(row, evidence)
        analysis_row = rows[analysis_ref]
        photo.update(
            description=analysis_row["description"],
            analysis_id=analysis_id,
            analysis=_material(analysis_row, evidence),
            observations=[],
            objects=[],
        )
        path = _append(found, "photo_descriptions", photo)
        paths[ref] = path
        _index(found, analysis_ref, [*path, "analysis_id"])

    for ref, row in rows.items():
        kind = _kind(ref)
        if kind == "answer":
            answer = _material(row, evidence)
            answer["selectable"] = ref not in issues
            if ref in issues:
                # The index remains diagnostic, never a selectable source.
                doc["raw_answers"].append(answer)
            else:
                _append(found, "raw_answers", answer)
            continue
        if ref in issues:
            continue
        if kind in ("observation", "object"):
            path = paths[row["asset_ref"]]
            section = "observations" if kind == "observation" else "objects"
            target = doc[path[0]][path[1]][section]
            _index(found, ref, [*path, section, len(target)])
            target.append(_material(row, evidence))
        elif kind in SECTIONS:
            _append(found, SECTIONS[kind], _material(row, evidence))

    for ref in doc["protected_refs"]:
        if ref not in expected or ref in issues:
            _diagnose(found, ref, "protected_unavailable")

    if (
        not kept["grouped"]
        and any(row["active"] for row in photos)
        and "stale_grouping" not in issues.values()
    ):
        _diagnose(found, "grouping:current", "stale_grouping")
    for link in kept["links"]:
        refs = {link["left_ref"], link["right_ref"], *link["source_refs"]}
        known = expected | {CONTEXT}
        if link["_issue"] is not None:
            code = "unresolved_topic_link" if _blocking(link["_issue"]) else "retired_topic_link"
        elif not refs <= known or any(ref in issues and _blocking(issues[ref]) for ref in refs):
            code = "unresolved_topic_link"
        elif refs & issues.keys():
            code = "retired_topic_link"
        else:
            doc["topic_links"].append(
                {key: value for key, value in link.items() if key != "_issue"}
            )
            continue
        _diagnose(found, link["ref"], code)
    _context(found)
    _diagnose(found, "editorial_preferences", "optional_missing")
    if set(found["source_index"]) != expected:
        raise RuntimeError("The editorial source index does not cover the complete corpus.")
    return found


def _digest(value) -> str:
    """Canonical UTF-8 JSON; the projection orders unordered rows by ID."""
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _input_digest(revision, found) -> str:
    return _digest(
        {
            "revision": revision.number,
            "schema_version": SCHEMA_VERSION,
            **found,
        }
    )


def _latest(trip):
    return KnowledgeSnapshot.objects.filter(trip_id=trip.pk).order_by("-version").first()


def _matches(row, revision, generation, digest):
    return (
        row is not None
        and row.revision_id == revision.pk
        and row.schema_version == SCHEMA_VERSION
        and row.corpus_generation == generation
        and row.digest == digest
    )


def _locked_fence(trip, *, expected_revision=None, expected_corpus_generation=None):
    """Check a worker's fence against authoritative state under the trip lock."""
    revision = trip_services.revision_in_force(trip, expected_revision=expected_revision)
    generation = trips.generation(trip)
    if expected_corpus_generation is not None and generation != expected_corpus_generation:
        raise conflict(
            "The editorial inputs changed since this result was made.",
            {
                "corpus_generation": generation,
                "expected_corpus_generation": expected_corpus_generation,
            },
        )
    return revision, generation


@transaction.atomic
def materialize(
    trip, *, expected_revision=None, expected_corpus_generation=None
) -> KnowledgeSnapshot:
    """Reuse only an identical current version; otherwise append a new one.

    Workers pass both expected fence values. An unpinned call materializes
    fresh input, not a result computed elsewhere. Check the fence before
    projecting or allocating; hold the trip lock until after insertion.
    """
    revision, generation = _locked_fence(
        trip,
        expected_revision=expected_revision,
        expected_corpus_generation=expected_corpus_generation,
    )
    found = project(trip)
    digest = _input_digest(revision, found)
    latest = _latest(trip)
    if _matches(latest, revision, generation, digest):
        return latest
    return KnowledgeSnapshot.objects.create(
        trip=trip,
        revision=revision,
        version=1 if latest is None else latest.version + 1,
        schema_version=SCHEMA_VERSION,
        corpus_generation=generation,
        digest=digest,
        **found,
    )


def _current_locked(trip, revision, generation):
    latest = _latest(trip)
    if (
        latest is None
        or latest.revision_id != revision.pk
        or latest.schema_version != SCHEMA_VERSION
        or latest.corpus_generation != generation
    ):
        return None
    digest = _input_digest(revision, project(trip))
    return latest if _matches(latest, revision, generation, digest) else None


@transaction.atomic
def current(trip) -> KnowledgeSnapshot | None:
    """Read the newest matching snapshot, including diagnostic-only versions."""
    revision, generation = _locked_fence(trip)
    return _current_locked(trip, revision, generation)


@transaction.atomic
def require_current(
    trip,
    *,
    snapshot_id,
    version: int,
    digest: str,
    expected_revision: int | None = None,
    expected_corpus_generation: int | None = None,
) -> KnowledgeSnapshot:
    """Refuse stale or blocked pinned input at consumption and publication.

    The pin implies the stored revision and corpus generation even when the
    caller does not supply them separately. Recompute the complete input
    digest under the same trip lock; never materialize as a side effect.

    This read alone is not a publication transaction. Publishing callers
    use publication_guard, which holds the lock through their final write.
    """
    revision, generation = _locked_fence(
        trip,
        expected_revision=expected_revision,
        expected_corpus_generation=expected_corpus_generation,
    )
    latest = _current_locked(trip, revision, generation)
    if (
        latest is None
        or str(latest.pk) != str(snapshot_id)
        or type(version) is not int
        or latest.version != version
        or latest.digest != digest
    ):
        raise conflict("The editorial snapshot is no longer current.")
    if any(item["severity"] == "blocker" for item in latest.diagnostics):
        raise conflict("The editorial snapshot has unresolved blocking inputs.")
    return latest


@contextmanager
def publication_guard(
    trip,
    *,
    snapshot_id,
    version: int,
    digest: str,
    expected_revision: int | None = None,
    expected_corpus_generation: int | None = None,
):
    """Retain the trip lock through the caller's final publication write.

    Enter after paid work and rendering, not around either. A stale pin
    never reaches the body; an exception in the body rolls back its writes.
    """
    with transaction.atomic():
        yield require_current(
            trip,
            snapshot_id=snapshot_id,
            version=version,
            digest=digest,
            expected_revision=expected_revision,
            expected_corpus_generation=expected_corpus_generation,
        )
