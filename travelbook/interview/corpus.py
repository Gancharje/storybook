"""Editorial read of actual answers, not the unchosen drafts of a plan."""

from travelbook.interview.models import Answer, Extraction


def answers(trip) -> list[dict]:
    """Keep immutable originals and the chosen labels in their displayed order."""
    rows = (
        Answer.objects.filter(trip_id=trip.pk)
        .select_related("revision", "interaction__funnel")
        .order_by("created_at", "pk")
    )
    found = []
    for row in rows:
        interaction = row.interaction if row.interaction_id else None
        invalid = interaction is not None and (
            interaction.trip_id != trip.pk or interaction.funnel.trip_id != trip.pk
        )
        shown = interaction.shown if interaction is not None and not invalid else {}
        labels = [
            option["label"] for option in shown.get("options", ()) if option["id"] in row.option_ids
        ]
        scope = (
            interaction.funnel.scope_ref
            if interaction is not None and not invalid
            else row.memory_ref or row.topic_ref
        )
        found.append(
            {
                "ref": f"answer:{row.pk}",
                "revision": row.revision.number,
                "kind": row.kind,
                "status": row.status,
                "scope_ref": scope,
                "topic_ref": row.topic_ref,
                "memory_ref": row.memory_ref,
                "option_ids": row.option_ids,
                "option_labels": labels,
                "original_text": row.text or None,
                "hero_ref": row.hero_ref,
                "context_ref": row.context_ref,
                "question": shown.get("question"),
                "provenance": {
                    "producer": "person",
                    "input_hash": interaction.digest
                    if interaction is not None and not invalid
                    else None,
                },
                "_requires": [
                    ref
                    for ref in (scope, row.topic_ref, row.memory_ref, row.hero_ref, row.context_ref)
                    if ref
                ],
                "_issue": (
                    "unresolved_dependency"
                    if invalid or len(labels) != len(row.option_ids)
                    else None
                ),
            }
        )
    return found


def expected_refs(trip) -> set[str]:
    """All answer IDs, even when the answer reader cannot project a row."""
    return {
        f"answer:{pk}" for pk in Answer.objects.filter(trip_id=trip.pk).values_list("pk", flat=True)
    }


def pending_protected(trip, protected_answers):
    """Protected words must not silently bypass an unfinished extraction.

    The caller holds the trip fence shared by story storage and extraction
    settlement. Check all applied boundaries, not only the newest job.
    A pure hero choice needs no textual extraction.
    """
    covered = {
        ref
        for refs in Extraction.objects.filter(
            trip_id=trip.pk, status=Extraction.Status.APPLIED
        ).values_list("answer_refs", flat=True)
        for ref in refs
    }
    return sorted(
        f"answer:{row.pk}"
        for row in Answer.objects.filter(trip_id=trip.pk, status="answered")
        if f"answer:{row.pk}" in protected_answers
        and f"answer:{row.pk}" not in covered
        and (row.text.strip() or row.option_ids)
    )
