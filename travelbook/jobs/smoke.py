"""The operation ``smoke``: what the Compose smoke test runs. Never a layer's.

The step of the CI that starts the Compose stack hands jobs of this operation
to the real worker (``manage.py smoke_jobs``, from the web container). The
handler does no work of the product: it keeps a count of its runs in the
result of the job — through the checkpoint of the runner, fenced by the
lease — waits as long as the payload says, and fails as many times as the
payload says. So the smoke test can prove that one job runs once, that a job
survives the restart of a worker, and that a job of an old revision ends
stale.

It is registered where ``JOBS_SMOKE`` is on, when the application starts
(``travelbook.jobs.apps``): in the worker of the Compose stack of the CI
alone — a handler registered in one container cannot run in another — and
wherever the command that hands jobs to that worker runs (``smoke_jobs``).
No route and no service of the product enqueues it.
"""

from __future__ import annotations

import time

from travelbook.core.errors import ApiError
from travelbook.jobs import registry, services
from travelbook.jobs.interface import Job

OPERATION = "smoke"
# A smoke job never waits longer than this, whatever its payload says. Longer
# than the lease of a job (60 s): the step of the CI runs one that outlives
# its lease, to see the heartbeat of its worker keep it.
MAX_SECONDS = 90


def handler(job: Job) -> dict:
    """Wait ``payload["seconds"]`` (at most ``MAX_SECONDS``) and keep how many
    times the job ran. Fail ``payload["fail_times"]`` times first: the number
    of attempts the job already made counts, so that a retry gets further."""
    seconds = job.payload.get("seconds", 0)
    if not isinstance(seconds, int | float) or isinstance(seconds, bool) or seconds < 0:
        raise ValueError("seconds must be a number of seconds, zero or more")
    fail_times = job.payload.get("fail_times", 0)
    if not isinstance(fail_times, int) or isinstance(fail_times, bool) or fail_times < 0:
        raise ValueError("fail_times must be a whole number, zero or more")
    runs = job.result.get("runs", 0) + 1
    services.checkpoint(job, {"runs": runs})
    time.sleep(min(seconds, MAX_SECONDS))
    if job.attempts <= fail_times:
        raise ApiError("smoke_failure", "The smoke job was told to fail.", 500)
    return {"runs": runs, "slept": min(seconds, MAX_SECONDS)}


def register() -> None:
    """Make ``handler`` the one that runs ``smoke``; calling it again changes nothing."""
    registry.register(OPERATION, handler)
