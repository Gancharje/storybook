"""A request sent again is not done again: the record of the trips.

A request that changes the manuscript of a trip -- generate it, approve it --
names an ``Idempotency-Key``, as the photo endpoints do (spec/02). The record
that keeps the first answer is the one the trips keep (``ApiRequest``, PR-04):
one key is one request for one person and one trip. Sent again with the same
key and the same content, the kept answer is returned and nothing is done
twice; with the same key and other content, 409.

Nothing is stored here. This module only names what the two endpoints of the
editorial flow ask for -- the form of a key, of a revision and of a
fingerprint, a kept answer, a new one -- so that they agree, and it reaches
the trips service for each. That service is the owner of the record; when the
record moves to ``core``, as its own docstring foresees for the day a second
module needs it, this is the one module to change.
"""

from __future__ import annotations

from typing import Any

from travelbook.trips import services as trips

OPERATION_GENERATE = "generate"
OPERATION_APPROVE = "approve"


def key_of(value) -> str:
    """The ``Idempotency-Key`` of a request, or 400."""
    return trips._idempotency_key(value)


def revision_of(value) -> int | None:
    """The revision the caller saw (``Expected-Revision``), or None when the
    caller names none; 400 for anything but the number of a revision."""
    return trips._expected_revision(value)


def fingerprint_of(*parts) -> str:
    """The SHA-256 of what a request asked: what is compared when the request
    is sent again under the same key."""
    return trips._fingerprint(*parts)


def answered(user, trip, key: str):
    """The record of an earlier request under this key, or None."""
    return trips._answered(user, trip, key)


def replayed(earlier, fingerprint: str) -> tuple[int, dict[str, Any]]:
    """The answer kept for a request sent again: the same one, if it asked the
    same; 409 if it asked something else under the same key."""
    answer = trips._replayed(earlier, fingerprint)
    return answer.status, answer.body


def remember(user, trip, key: str, fingerprint: str, status: int, body: dict[str, Any]) -> None:
    """Keep the answer of a request, for the day it is sent again."""
    trips._remember(user, trip, key, fingerprint, trips.Answer(status, body))


__all__ = [
    "OPERATION_APPROVE",
    "OPERATION_GENERATE",
    "answered",
    "fingerprint_of",
    "key_of",
    "remember",
    "replayed",
    "revision_of",
]
