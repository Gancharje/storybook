"""The Celery tasks of the jobs — the one place the task library is used.

The broker carries a job id and nothing else (spec/01): ``run`` receives one
and hands it to the worker's sequence (``travelbook.jobs.runner``). A task
never raises for a job that failed: the end of the job is in its row. What
leaves a task is a mistake of the runner itself, and the log of the worker
has it.

``reconcile`` is the periodic reconciler (``CELERY_BEAT_SCHEDULE``): the
same function as the command ``reconcile_jobs``.

``deliver`` is how a job that is queued reaches a worker. It is called at
the commit of the transaction that queued the job and never before, so that
a worker never reads a row that was rolled back. Under ``JOBS_EAGER`` (the
test profile) the job runs in the process at once, through the same claim,
heartbeat and finish — not through a shortcut.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings

from travelbook.jobs import runner

logger = logging.getLogger(__name__)


@shared_task
def run(job_id):
    """Claim the job and run it; ``jobs.runner.execute`` says what it answers."""
    return runner.execute(job_id)


@shared_task
def reconcile():
    """Give every job that lost its worker or its message a way forward."""
    # Imported here: the reconciler hands jobs over through this module.
    from travelbook.jobs import reconcile as module

    return module.reconcile()


def deliver(job_id: str) -> bool:
    """Hand the queued job ``job_id`` to a worker. Answer whether it was.

    Called from ``transaction.on_commit``. When the broker cannot be reached
    the job stays queued and the reconciler hands it over again
    (``JOBS_RESEND_AFTER``): the database, not the broker, says what has to
    run.
    """
    if settings.JOBS_EAGER:
        runner.execute(job_id)
        return True
    try:
        run.delay(job_id)
    except Exception as error:
        # The kind of failure alone: a message of the broker library may hold
        # an address or credentials.
        logger.warning(
            "Job %s could not be handed to the broker (%s).", job_id, type(error).__name__
        )
        return False
    return True
