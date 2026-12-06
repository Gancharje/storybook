"""How many paid calls may be in flight at once, in one process (PR-07).

The completer asks the limiter for a place before a call is written or
reserved: ``MAX_VISION_CONCURRENCY`` calls that carry a picture,
``MAX_TEXT_CONCURRENCY`` text calls and -- for the image generation of PR-22,
which holds its place around its own transport call -- ``MAX_ART_CONCURRENCY``
of kind ``art``. They are counted apart.

A call that cannot get a place at once is refused, not queued: there is no
bound on how long a queue would wait. The refusal is an ``ApiError`` of 429,
code ``busy``, retryable, with ``retry_after_seconds`` in its details -- the
job runner waits that long instead of using its own backoff. The place is
released when the attempt is settled, after a failure too.

The counts are a setting of the project and not a claim about the provider's
limits; a 429 of the provider itself is the transport's ``rate_limited``.

One limiter serves a process. It is made at the first call of the process
that needs one, never in a parent that workers are forked from: its counts
are plain memory, and a place taken in one process is invisible to another.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from travelbook.core.errors import THROTTLED, ApiError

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
# What a refused call is asked to wait: a place is held for one attempt, which
# ends in seconds. A fixed second keeps the calls that were refused together
# from all returning at one moment only by their own timing.
BUSY_RETRY_AFTER_SECONDS = 1.0


class _Places:
    """The places of one kind, taken without waiting."""

    def __init__(self, limit: int):
        self.limit = limit
        self.in_flight = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self.in_flight >= self.limit:
                return False
            self.in_flight += 1
            return True

    def give(self) -> None:
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)


class Limiter:
    """The places of the three kinds. ``place`` is what a caller enters around
    a call; leaving the block releases the place, however it ended."""

    def __init__(self, *, vision: int, text: int, art: int):
        for kind, value in (("vision", vision), ("text", text), ("art", art)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ImproperlyConfigured(f"{SETTINGS[kind]} must be a positive integer")
        self._places = {
            "vision": _Places(vision),
            "text": _Places(text),
            "art": _Places(art),
        }

    def in_flight(self, kind: str) -> int:
        """How many calls of the kind hold their place now."""
        return self._places[kind].in_flight

    def limit(self, kind: str) -> int:
        return self._places[kind].limit

    @contextmanager
    def place(self, kind: str, *, job_id: str | None = None) -> Iterator[None]:
        """A place among the calls of ``kind`` in flight, for the block. When
        none is free the block is not entered: ``ApiError`` ``busy``, 429,
        retryable, with the wait in ``retry_after_seconds``."""
        places = self._places[kind]
        if not places.take():
            raise ApiError(
                BUSY,
                BUSY_MESSAGE,
                THROTTLED,
                {
                    "kind": kind,
                    "limit": places.limit,
                    "in_flight": places.in_flight,
                    "retry_after": BUSY_RETRY_AFTER_SECONDS,
                    "retry_after_seconds": BUSY_RETRY_AFTER_SECONDS,
                },
                retryable=True,
                job_id=job_id,
            )
        try:
            yield
        finally:
            places.give()


_default: Limiter | None = None


def default() -> Limiter:
    """The limiter of this process, made from the settings at the first call
    that needs one."""
    global _default
    if _default is None:
        _default = Limiter(
            vision=getattr(settings, "MAX_VISION_CONCURRENCY", 2),
            text=getattr(settings, "MAX_TEXT_CONCURRENCY", 2),
            art=getattr(settings, "MAX_ART_CONCURRENCY", 2),
        )
    return _default


def reset() -> None:
    """Forget the limiter of the process: the next call makes a new one. For a
    process that changes its settings -- a test; a worker never does."""
    global _default
    _default = None


__all__ = [
    "BUSY",
    "BUSY_MESSAGE",
    "BUSY_RETRY_AFTER_SECONDS",
    "KINDS",
    "SETTINGS",
    "Limiter",
    "default",
    "reset",
]
