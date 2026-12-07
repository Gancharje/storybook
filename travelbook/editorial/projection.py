"""Pure exclusion/protection policy for an editorial source snapshot.

This is a candidate projection only, not a persisted source edit or a
publication authorization. The future correction transaction must revalidate
it under the trip lock and advance the source revision before use.
"""

from copy import deepcopy

from travelbook.core.errors import conflict, invalid
from travelbook.core.refs import Ref
from travelbook.editorial import snapshot

_EDITABLE = {"asset", "answer", "claim", "memory", "request", "topic"}
_PROTECTABLE = {"asset", "answer", "memory"}


def _targets(values, index, allowed):
    if not isinstance(values, (tuple, list)):
        raise invalid("Provide a list of source references.")
    result = set()
    for value in values:
        try:
            ref = Ref.parse(value)
        except ValueError:
            raise invalid("Choose valid source references.") from None
        if (
            str(ref) != value
            or ref.kind not in allowed
            or index.get(value, {}).get("state") != "available"
        ):
            raise invalid("Choose available source references in this snapshot.")
        if value in result:
            raise invalid("A source reference must not occur twice.")
        result.add(value)
    return result


def _links(data):
    """Only recorded structural relationships, never semantic guessing."""
    result = {}

    def add(ref, values):
        result[ref] = set(values) - {None, ""}

    for photo in data["photo_descriptions"]:
        for key, id_key in (("observations", "observation_ref"), ("objects", "object_ref")):
            for row in photo[key]:
                add(row[id_key], [photo["asset_id"]])
    for row in data["topics"]:
        add(row["topic_ref"], [*row["asset_ids"], *row["object_ids"]])
    for row in data["funnels"]:
        add(row["funnel_ref"], [row["scope_ref"]])
    for row in data["raw_answers"]:
        add(row["answer_ref"], [row["scope_ref"], row["asset_ref"]])
    for row in data["claims"]:
        add(row["claim_ref"], [row["subject_ref"], row["scope_ref"], *row["source_refs"]])
    for row in data["memories"]:
        add(
            row["memory_ref"],
            [
                *row["original_answer_refs"],
                *row["claim_refs"],
                *row["topic_refs"],
                *row["event_asset_ids"],
                *row["context_asset_ids"],
            ],
        )
    for row in data["available_component_requests"]:
        activation = row.get("activation") or {}
        add(
            row["request_ref"],
            [
                row["subject_ref"],
                row["scope_ref"],
                *row["source_refs"],
                *row["dependencies"],
                *row["payload_refs"],
                activation.get("answer_ref"),
            ],
        )
    return result


def _closure(data, roots):
    """Conservative omission: never expose the excluded story via another source.

    An excluded memory's originals or an excluded claim's answer evidence
    may contain the same material verbatim. Omit those originals as well.
    No substring deletion, new fact, or guessed dependency is introduced.
    """
    reasons = {ref: {"reason": "explicit", "trigger_ref": ref} for ref in sorted(roots)}
    links = _links(data)
    reverse = {}
    for row in data["memories"]:
        reverse[row["memory_ref"]] = set(row["original_answer_refs"])
    for row in data["claims"]:
        reverse[row["claim_ref"]] = {
            ref for ref in row["source_refs"] if ref.startswith("answer:")
        }
    while True:
        before = len(reasons)
        for ref in sorted(tuple(reasons)):
            for source in sorted(reverse.get(ref, ())):
                reasons.setdefault(
                    source, {"reason": "source_of_excluded_material", "trigger_ref": ref}
                )
        for ref, sources in sorted(links.items()):
            triggers = sorted(sources & reasons.keys())
            if triggers:
                reasons.setdefault(
                    ref, {"reason": "depends_on_excluded_material", "trigger_ref": triggers[0]}
                )
        if before == len(reasons):
            return reasons


def apply(data, *, exclude=(), protect=()):
    """Return a new candidate input, without mutating its historical source.

    A deliberate exclusion of a protected reference withdraws its protection.
    Collateral removal of any other protected source is a conflict. The caller
    may show the precise omission manifest and ask for an explicit decision.
    """
    index = snapshot.source_index(data)
    roots = _targets(exclude, index, _EDITABLE)
    additions = _targets(protect, index, _PROTECTABLE)
    if roots & additions:
        raise invalid("A source cannot be excluded and protected in the same edit.")
    protected = set(data["protected_refs"]) | additions
    reasons = _closure(data, roots)
    removed = set(reasons) & index.keys()
    collateral = (protected - roots) & removed
    if collateral:
        raise conflict(
            "This exclusion would remove other protected material.",
            {
                "protected_refs": sorted(collateral),
                "affected_refs": sorted(removed),
            },
        )

    result = deepcopy(data)
    for key, field in (
        ("photo_descriptions", "asset_id"),
        ("topics", "topic_ref"),
        ("raw_answers", "answer_ref"),
        ("claims", "claim_ref"),
        ("memories", "memory_ref"),
        ("funnels", "funnel_ref"),
        ("available_component_requests", "request_ref"),
        ("pending_originals", "ref"),
    ):
        result[key] = [row for row in result[key] if row[field] not in removed]
    for photo in result["photo_descriptions"]:
        for key, id_key in (("observations", "observation_ref"), ("objects", "object_ref")):
            photo[key] = [row for row in photo[key] if row[id_key] not in removed]
    relations = []
    dropped_relations = []
    for row in result["relations"]:
        if {row["left_ref"], row["right_ref"], *row["source_refs"]} & removed:
            dropped_relations.append(row["relation_id"])
        else:
            relations.append(row)
    result["relations"] = relations
    result["protected_refs"] = sorted(protected - removed)
    result["excluded_refs"] = sorted(set(data["excluded_refs"]) | removed)
    # This includes excluded refs without content; the historical full
    # snapshot and original domain rows are not changed.
    result["omissions"] = sorted(
        [
            *data.get("omissions", []),
            *({"ref": ref, **reasons[ref]} for ref in sorted(removed)),
        ],
        key=lambda row: row["ref"],
    )
    result["omitted_relation_ids"] = sorted(
        set(data.get("omitted_relation_ids", [])) | set(dropped_relations)
    )
    context = result["trip_context"] or {}
    result["trip_context"] = snapshot.trip_context(
        context.get("name", ""), result["raw_answers"], result["claims"]
    )
    result["source_index"] = snapshot.source_index(result)
    issues = snapshot.diagnostics(result, result["source_index"])
    # The photograph remains available even if an old topic summary had to
    # be removed. Explicitly diagnose it; do not silently hide that photo.
    assets = {row["asset_id"] for row in result["photo_descriptions"]}
    covered = {ref for row in result["topics"] for ref in row["asset_ids"]}
    issues.extend({"code": "asset_without_topic", "ref": ref} for ref in sorted(assets - covered))
    result["diagnostics"] = issues
    result["source_complete"] = not issues
    return result
