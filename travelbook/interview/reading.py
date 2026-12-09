"""The reads of the interview that the later roles build on (PR-15).

One query for the kind, not one for the record: the answers of a trip, each
with the prompt it answered and that prompt's funnel and stage -- so that a
snapshot of two hundred answers costs one query, not two hundred. The revision
each answer was made in rides along: what a person chose, and when, is what a
snapshot reads for the choosing (SN13). Every answer is in force: an answer is
written once and is never taken back (``refs``).

Reads only. What a display or an answer may do is ``interview.services``; what
an extraction covers is ``knowledge.l4``.
"""

from __future__ import annotations

from travelbook.interview.models import Answer


def answers_of(trip):
    """The answers of the trip, oldest first, each with its interaction, its
    funnel, its stage and its revision loaded (``Answer.original()`` reads the
    prompt shown without a second query)."""
    return (
        Answer.objects.filter(trip_id=trip.id)
        .select_related("interaction__funnel", "interaction__stage", "revision")
        .order_by("created_at", "pk")
    )


__all__ = ["answers_of"]
