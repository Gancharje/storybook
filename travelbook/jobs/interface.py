"""Contract-first worker boundary. Domain code owns its data, not the queue."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID


class Job(Protocol):
    id: UUID
    trip: Any
    revision: int
    payload: Mapping[str, Any]
    attempts: int
    lease_token: UUID


@dataclass(frozen=True)
class PreparedResult:
    """Prepare outside transactions; apply only DB writes under the final CAS.

    A handler must not write accepted domain results before this callback.
    No provider calls, file generation or other slow I/O inside apply.
    Return only durable reference IDs and bounded counters.
    """

    apply: Callable[[], Mapping[str, Any]]


Handler = Callable[[Job], PreparedResult | Mapping[str, Any]]


class JobFailure(Exception):
    """Only explicit safe-to-repeat failures can be retried.

    A gateway must persist uncertain billing state before raising an error.
    An unclassified exception is always terminal until separately reconciled.
    """

    def __init__(
        self,
        code: str,
        *,
        safe_to_retry: bool = False,
        paused: bool = False,
        retry_after_seconds: int = 0,
    ):
        super().__init__(code)
        self.code = code
        self.safe_to_retry = safe_to_retry
        self.paused = paused
        self.retry_after_seconds = retry_after_seconds
