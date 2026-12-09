"""How many paid calls may be in flight at once (PR-07), counted apart for
text, vision and art, and held across processes (ruling M3).

The completer asks the limiter for a place before a call is written or
reserved: ``MAX_VISION_CONCURRENCY`` calls that carry a picture,
``MAX_TEXT_CONCURRENCY`` text calls and -- for the image generation of PR-22,
which holds its place around its own transport call -- ``MAX_ART_CONCURRENCY``
of kind ``art``. They are counted apart.

The places live in PostgreSQL (``gateway.models.CallPlace``: one row per
kind), so that the bound holds across workers and commands of every process.
A place is taken by ONE conditional UPDATE -- the row's count against its
bound, where a hold whose expiry (the transport timeout of the call) has
passed frees the row: a worker that died gives its place back with time. The
place is given back in ``finally``, after a failure too. A hold past its
timeout is reclaimed only when the whole row has expired -- every hold of the
row was taken earlier, so none can still be running.

A call that cannot get a place at once is refused, not queued: there is no
bound on how long a queue would wait. The refusal is an ``ApiError`` of 429,
code ``busy``, retryable, with ``retry_after_seconds`` in its details -- the
job runner waits that long instead of using its own backoff, and the wait is
not one of the job's attempts (``jobs.runner``).

The counts are a setting of the project and not a claim about the provider's
limits; a 429 of the provider itself is the transport's ``rate_limited``.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models import F, IntegerField, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from travelbook.core.errors import THROTTLED, ApiError
from travelbook.gateway.models import CallPlace

KINDS = ("vision", "text", "art")
# The setting of each kind, as ``core.config`` validates them.
SETTINGS = {
    "vision": "MAX_VISION_CONCURRENCY",
    "text": "MAX_TEXT_CONCURRENCY",
    "art": "MAX_ART_CONCURRENCY",
}

BUSY = "busy"
BUSY_MESSAGE = (
    "The model gateway is running as many calls as it may at once; the call was not made. "
    "Try again shortly."
)
# What a refused call is asked to wait: one second. A place is held for one
# attempt, which ends in seconds; the limiter knows no better number, and the
# job runner draws the wait it asks with its own jitter (ruling V7 of the
# second review), so that two workers refused together do not ask again in
# lockstep.
BUSY_RETRY_AFTER_SECONDS = 1.0


def _row(kind: str) -> CallPlace | None:
    row = CallPlace.objects.filter(pk=kind).first()
    if row is not None and (row.expires_at is None or row.expires_at < timezone.now()):
        # Past the expiry: nothing of the row can still be running.
        row.taken = 0
    return row


def _take(kind: str, limit: int, seconds: float, job_id: str | None) -> datetime:
    """One place of ``kind``, or the ``busy`` refusal; answers the expiry the
    hold itself was given. The row is locked for the read, and the take
    itself is ONE conditional UPDATE -- held to the row as it was read, so
    two processes cannot take the same place: the second one waits for the
    lock and reads what the first wrote. ``seconds`` is the transport
    timeout of the call: the expiry the hold is given, when the row frees
    again even if the worker died. The row keeps the greater expiry (ruling
    V7 of the second review): it expires when every hold it carries has, so
    a shorter hold cannot end the row early."""
    now = timezone.now()
    expiry = now + timedelta(seconds=seconds)
    with transaction.atomic():
        CallPlace.objects.get_or_create(pk=kind, defaults={"limit": limit})
        row = CallPlace.objects.select_for_update().get(pk=kind)
        expired = row.expires_at is None or row.expires_at < now
        # Room: the row has expired -- nothing of it can still be running,
        # every hold was taken earlier and is past its own timeout -- or the
        # count is under the bound, the greater of what the row holds and
        # what this process configures, so a raised bound applies at once.
        bound = max(row.limit, limit)
        held = 0 if expired else row.taken
        if held >= bound:
            raise ApiError(
                BUSY,
                BUSY_MESSAGE,
                THROTTLED,
                {
                    "kind": kind,
                    "limit": bound,
                    "in_flight": held,
                    "retry_after": BUSY_RETRY_AFTER_SECONDS,
                    "retry_after_seconds": BUSY_RETRY_AFTER_SECONDS,
                },
                retryable=True,
                job_id=job_id,
            )
        # The take, held to the row as it was read: under the lock nothing
        # else can have written it, and the statement writes nothing when
        # that ever stops being true.
        taken = CallPlace.objects.filter(pk=kind, expires_at=row.expires_at).update(
            taken=1 if expired else row.taken + 1,
            limit=limit,
            expires_at=expiry if expired else max(row.expires_at, expiry),
            updated_at=now,
        )
        if not taken:  # defensive: the row changed under the lock
            raise ApiError(
                BUSY,
                BUSY_MESSAGE,
                THROTTLED,
                {
                    "kind": kind,
                    "limit": bound,
                    "in_flight": held,
                    "retry_after": BUSY_RETRY_AFTER_SECONDS,
                    "retry_after_seconds": BUSY_RETRY_AFTER_SECONDS,
                },
                retryable=True,
                job_id=job_id,
            )
        return expiry


def _give(kind: str, expiry: datetime) -> None:
    """Give the place back: one off the count of the row, never below zero,
    while neither the hold nor the row has expired. A hold past its own
    timeout was reclaimed with the row's expiry -- a give-back after a
    reclaimed expiry (ruling V7 of the second review) takes no other call's
    place, and the row frees what is left at its own expiry. A row that has
    expired was reclaimed as a whole -- nothing of it can still be running
    -- and its count is not ours to touch."""
    if expiry <= timezone.now():
        return
    CallPlace.objects.filter(pk=kind, expires_at__gte=timezone.now()).update(
        taken=Greatest(Value(0), F("taken") - 1, output_field=IntegerField()),
        updated_at=timezone.now(),
    )


class Limiter:
    """The places of the three kinds. ``place`` is what a caller enters around
    a call; leaving the block releases the place, however it ended."""

    def __init__(self, *, vision: int, text: int, art: int):
        for kind, value in (("vision", vision), ("text", text), ("art", art)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ImproperlyConfigured(f"{SETTINGS[kind]} must be a positive integer")
        self._limits = {"vision": vision, "text": text, "art": art}

    def in_flight(self, kind: str) -> int:
        """How many calls of the kind hold their place now, over every
        process: what the store's row says, nothing when its expiry passed."""
        row = _row(kind)
        return 0 if row is None else row.taken

    def limit(self, kind: str) -> int:
        return self._limits[kind]

    @contextmanager
    def place(self, kind: str, *, seconds: float, job_id: str | None = None) -> Iterator[None]:
        """A place among the calls of ``kind`` in flight, for the block.
        ``seconds`` is the transport timeout of the attempt: the hold is given
        back at it even when the worker died. When none is free the block is
        not entered: ``ApiError`` ``busy``, 429, retryable, with the wait in
        ``retry_after_seconds``."""
        if kind not in self._limits:
            raise ValueError(f"no such kind of call: {kind!r}")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ValueError("a place is held for a positive number of seconds")
        expiry = _take(kind, self._limits[kind], float(seconds), job_id)
        try:
            yield
        finally:
            _give(kind, expiry)


_default: Limiter | None = None
_default_lock = threading.Lock()


def default() -> Limiter:
    """The limiter of this process, made from the settings once, under a
    lock: the completer asks for it when it is made, and two threads that
    ask together get one limiter, not two (ruling M12)."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = Limiter(
                    vision=getattr(settings, "MAX_VISION_CONCURRENCY", 2),
                    text=getattr(settings, "MAX_TEXT_CONCURRENCY", 2),
                    art=getattr(settings, "MAX_ART_CONCURRENCY", 2),
                )
    return _default


__all__ = [
    "BUSY",
    "BUSY_MESSAGE",
    "BUSY_RETRY_AFTER_SECONDS",
    "KINDS",
    "SETTINGS",
    "Limiter",
    "default",
]
