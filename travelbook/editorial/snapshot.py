"""The complete L5 corpus projection; persistence is a separate step."""

from dataclasses import asdict

from django.db import transaction

from travelbook.catalog import corpus as catalog
from travelbook.catalog import registry
from travelbook.contracts import loader
from travelbook.core.refs import TRIP_CONTEXT
from travelbook.interview import corpus as interview
from travelbook.knowledge import corpus as knowledge
from travelbook.trips import corpus as trips
from travelbook.trips import services as trip_services

CONTEXT = str(TRIP_CONTEXT)

DIAGNOSTICS = {
    "missing_analysis": (
        "blocker", "An active photo has no current accepted analysis.", "Complete L1.",
    ),
    "stale_grouping": (
        "blocker", "The grouping does not cover the current L1 input.", "Complete L2.",
    ),
    "inactive": (
        "info", "This record is no longer selectable.", "Retain it for history.",
    ),
    "superseded": (
        "info", "A later or different input has replaced this record.", "Use current material.",
    ),
    "excluded": (
        "info", "This request was excluded.", "Restore it explicitly if needed.",
    ),
    "failed_analysis": (
        "info", "This analysis attempt failed.", "Use an accepted attempt.",
    ),
    "failed_request": (
        "info", "This component request failed.", "Review its production or fallback.",
    ),
    "optional_missing": (
        "info", "Optional input has not been supplied.", "Leave it unset or supply it explicitly.",
    ),
    "unresolved_dependency": (
        "blocker", "A required reference cannot be used in this trip.",
        "Review or regenerate the affected material.",
    ),
    "protected_unavailable": (
        "blocker", "A selected hero is not available.", "Restore it or explicitly withdraw it.",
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


def _diagnose(found, ref, code):
    severity, message, remedy = DIAGNOSTICS[code]
    found["diagnostics"].append(
        {"ref": ref, "code": code, "severity": severity, "message": message, "remedy": remedy}
    )


def _index(found, ref, path):
    found["source_index"][ref] = {"status": "material", "path": path}


def _append(found, section, row):
    target = found["document"][section]
    path = [section, len(target)]
    target.append(row)
    _index(found, row["ref"], path)
    return path


def _available(rows, expected):
    """Resolve dependencies against the independently enumerated local corpus.

    Original answers remain readable when their old scope is no longer
    selectable. Other records cannot cite unavailable material. A fixed
    point also handles mutually linked claims and memories.
    """
    issues = {ref: row["_issue"] for ref, row in rows.items() if row["_issue"]}
    known = expected | {CONTEXT}
    for ref, row in rows.items():
        if ref not in issues and not set(row["_requires"]) <= known:
            issues[ref] = "unresolved_dependency"
    changed = True
    while changed:
        changed = False
        for ref, row in rows.items():
            if ref in issues or _kind(ref) == "answer":
                continue
            if any(dependency in issues for dependency in row["_requires"]):
                issues[ref] = "unresolved_dependency"
                changed = True
    return issues


def _material(row, evidence, expected):
    material = {key: value for key, value in row.items() if not key.startswith("_")}
    material["evidence"] = [
        item for item in evidence.get(row["ref"], ()) if item["source_ref"] in expected
        or item["source_ref"] == CONTEXT
    ]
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
        row["ref"]: row for row in doc["raw_answers"] if row["status"] == "answered"
    }
    answer_refs = {
        ref for ref, row in answers.items() if row["scope_ref"] == CONTEXT
        and (row["original_text"] or row["hero_ref"] or row["context_ref"])
    }
    claim_refs = []
    for row in doc["claims"]:
        if row["scope_ref"] != CONTEXT:
            continue
        claim_refs.append(row["ref"])
        answer_refs.update(ref for ref in row["source_refs"] if ref in answers)
    if answer_refs or claim_refs:
        doc["trip_context"] = {
            "answer_refs": sorted(answer_refs), "claim_refs": sorted(claim_refs),
        }
    else:
        _diagnose(found, CONTEXT, "optional_missing")


@transaction.atomic
def project(trip) -> dict:
    """Freeze a trip's material and account for every corpus ID, without writing rows."""
    trip_services.revision_in_force(trip)
    photos = trips.photos(trip)
    kept = knowledge.read(trip)
    answers = interview.answers(trip)
    requests = catalog.requests(trip)
    expected = {
        row["ref"] for row in [*photos, *kept["rows"], *answers, *requests]
    }
    accepted = kept["accepted"]
    for row in photos:
        ref = row["ref"]
        row["_issue"] = (
            "inactive" if not row["active"] else None if ref in accepted else "missing_analysis"
        )
        row["_requires"] = []
    rows = {row["ref"]: row for row in [*photos, *kept["rows"], *answers, *requests]}
    issues = _available(rows, expected)
    found = {"document": _document(trip), "source_index": {}, "diagnostics": []}
    doc = found["document"]
    evidence = kept["evidence"]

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
        photo = _material(row, evidence, expected)
        analysis_row = rows[analysis_ref]
        photo.update(
            description=analysis_row["description"],
            analysis_id=analysis_id,
            analysis=_material(analysis_row, evidence, expected),
            observations=[],
            objects=[],
        )
        path = _append(found, "photo_descriptions", photo)
        paths[ref] = path
        _index(found, analysis_ref, [*path, "analysis_id"])

    for ref, row in rows.items():
        if ref in issues:
            continue
        kind = _kind(ref)
        if kind in ("observation", "object"):
            path = paths[row["asset_ref"]]
            section = "observations" if kind == "observation" else "objects"
            target = doc[path[0]][path[1]][section]
            _index(found, ref, [*path, section, len(target)])
            target.append(_material(row, evidence, expected))
        elif kind in SECTIONS:
            _append(found, SECTIONS[kind], _material(row, evidence, expected))

    for row in answers:
        hero = row["hero_ref"]
        if hero in expected:
            doc["protected_refs"].append(hero)
    doc["protected_refs"] = sorted(set(doc["protected_refs"]))
    for ref in doc["protected_refs"]:
        if ref in issues:
            _diagnose(found, ref, "protected_unavailable")

    if not kept["grouped"] and any(row["active"] for row in photos):
        if not any(code == "stale_grouping" for code in issues.values()):
            _diagnose(found, "grouping:current", "stale_grouping")
    for link in kept["links"]:
        refs = {link["left_ref"], link["right_ref"], *link["source_refs"]}
        if refs <= expected - issues.keys():
            doc["topic_links"].append(link)
    _context(found)
    _diagnose(found, "editorial_preferences", "optional_missing")
    if set(found["source_index"]) != expected:
        raise RuntimeError("The editorial source index does not cover the complete corpus.")
    return found
