"""Read the append-only editorial decisions and resolve their dependency effects."""

from collections import defaultdict, deque

from travelbook.editorial.models import Correction


def history(trip) -> list[Correction]:
    return list(
        Correction.objects.filter(trip=trip)
        .select_related("revision")
        .order_by("revision__number", "pk")
    )


def latest(history_rows, operation, target):
    return next(
        (
            row
            for row in reversed(history_rows)
            if row.operation == operation and row.target_ref == target
        ),
        None,
    )


def exclusions(history_rows):
    excluded = set()
    for row in history_rows:
        if row.operation == "exclude":
            if row.replacement:
                excluded.add(row.target_ref)
            else:
                excluded.discard(row.target_ref)
    return excluded


def protections(history_rows, answers):
    # A selection made in the revision of a withdrawal is necessarily later:
    # the withdrawal created that revision under the same trip lock.
    selected = {}
    for answer in answers:
        hero = answer["hero_ref"]
        if hero:
            selected[hero] = max(answer["revision"], selected.get(hero, 0))
    protected = set(selected)
    for row in history_rows:
        if row.operation != "protect":
            continue
        if row.replacement or selected.get(row.target_ref, 0) >= row.revision.number:
            protected.add(row.target_ref)
        else:
            protected.discard(row.target_ref)
    return protected


def reverse_edges(rows, evidence, links):
    """Every material dependency points from its source to its consumer."""
    edges = defaultdict(set)
    for ref, row in rows.items():
        for source in row.get("_requires", ()):
            if source:
                edges[source].add(ref)
    for target, items in evidence.items():
        if target in rows:
            for item in items:
                edges[item["source_ref"]].add(target)
    for link in links:
        for source in (link["left_ref"], link["right_ref"], *link["source_refs"]):
            edges[source].add(link["ref"])
    return edges


def descendants(edges, targets):
    """A cycle or diamond is visited once; the roots are included."""
    seen = set(targets)
    todo = deque(seen)
    while todo:
        for ref in edges.get(todo.popleft(), ()):
            if ref not in seen:
                seen.add(ref)
                todo.append(ref)
    return seen


def apply(rows, answers, evidence, links, history_rows):
    """Project decisions, without changing historical rows or original words."""
    protected = protections(history_rows, answers)
    excluded = exclusions(history_rows)
    retired = set()
    decisions = {}
    for row in history_rows:
        if row.operation == "correct":
            retired.update(set(row.affected_refs) - {row.target_ref})
            retired.discard(row.target_ref)
            decisions[row.target_ref] = row

    edges = reverse_edges(rows, evidence, links)
    retired = descendants(edges, retired) | (descendants(edges, excluded) - excluded)
    for ref, row in rows.items():
        if ref in excluded:
            row["_issue"] = "excluded"
        elif ref in retired and row["_issue"] is None:
            row["_issue"] = "retired_dependency"
        decision = decisions.get(ref)
        if decision is not None:
            row["correction"] = {
                "operation_id": str(decision.pk),
                "revision": decision.revision.number,
                "field": decision.field,
                "original": decision.original,
                "replacement": decision.replacement,
                "provenance": decision.provenance,
            }
            if decision.field == "text":
                # A replacement is attributed separately, never a quotation.
                row["corrected_text"] = decision.replacement
            else:
                row[decision.field] = decision.replacement
    for link in links:
        if link["ref"] in retired and link["_issue"] is None:
            link["_issue"] = "retired_dependency"
    return protected


def manifest(history_rows):
    """Digest the immutable operation history, without volatile read timestamps."""
    return [
        {
            "operation_id": str(row.pk),
            "revision": row.revision.number,
            "target_ref": row.target_ref,
            "operation": row.operation,
            "field": row.field,
            "original": row.original,
            "replacement": row.replacement,
            "affected_refs": row.affected_refs,
            "supersedes": str(row.supersedes_id) if row.supersedes_id else None,
            "provenance": row.provenance,
        }
        for row in history_rows
    ]
