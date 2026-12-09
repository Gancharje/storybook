"""What a layer gives to the job runner, and what the runner hands back.

A layer never enqueues, claims or retries (PR-05 does). It writes one handler
per operation: ``handler(job)`` reads the trip, the revision and the payload of
the job, asks the model through ``travelbook.gateway.interface`` and commits
the result through its own services with the revision in force. The runner owns
the lease, the attempts, the pause and the compare-and-set of the commit.

Until the runner exists a layer tests its handler with a stand-in job.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol
from uuid import UUID

# The named outcome a handler raises to say "not now": the runner queues the
# job again and the attempt is not consumed. PR-13: a job delivered while
# another of the same work is running defers to it -- the attempt that started
# first holds the road -- so that answers both name are extracted once. The
# runner reads this code -- a handler and the runner that run it ship together
# (the jobs sync).
DEFERRED_CODE = "job_deferred"
DEFERRED_MESSAGE = "Another attempt of the same work is running; this one waits for it."


class Job(Protocol):
    """The job as its handler sees it."""

    id: UUID
    trip: Any  # the trip of the job; the handler names it to its services
    revision: int  # the number of the revision the job was made for
    payload: Mapping[str, Any]
    attempts: int  # 1 for the first run
    # What an earlier attempt of this job kept before it stopped (``jobs.services.checkpoint``).
    result: Mapping[str, Any]  # empty on the first run


# The function a layer registers for one operation. It returns what the job
# should keep as its result, or raises.
Handler = Callable[[Job], Mapping[str, Any]]
