"""Smoke test of the job runner against the real worker of the Compose stack:
``python manage.py smoke_jobs --trip <id> --revision <n> [once | start | await]``.

Run from the web container (the ``docker`` job of the CI). The worker is the
real one, in its own container, reached through the real broker; this command
only queues jobs of the operation ``smoke`` and reads their rows. Nothing of
the product is asked: no model, no photo.

* ``once`` — the same work asked for by two threads at once makes one job,
  which runs once; asked for again, it is the same job and does not run again.
* ``start --seconds N`` — queue a job that runs for ``N`` seconds and wait
  until the worker holds it. Its id is on the last line.
* ``await --job ID --expect succeeded | recovered | stale`` — wait until the
  job ended and say what ended it. ``succeeded`` (the default): the worker
  finished it in one attempt — a job that was run again is not that.
  ``recovered``: the worker that held it was killed, its lease ran out, the
  reconciler queued the job again and another worker finished it — two
  attempts. ``stale``: the trip moved on to its next revision while it ran.

While ``await`` waits the command does nothing but look: it runs no pass of
the reconciler by hand. The pass that queues a job whose worker died is the
one beat schedules inside the worker, every minute (``CELERY_BEAT_SCHEDULE``)
— so the step that calls this proves that beat, and not a pass of its own.
The wait (150 s) covers the lease (60 s) and the minute of beat after it.

The command reaches the trip only through its jobs (``jobs`` imports nothing
of ``trips`` or of the accounts): the trip is made, advanced and removed by
the step that calls this, and ``--revision`` names the revision it is in when
its first job is queued.
"""

import threading
import time
import uuid
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from travelbook.jobs import services, smoke
from travelbook.jobs.models import ENDED, Job, Status

PHASES = ("once", "start", "await")
EXPECTATIONS = ("succeeded", "recovered", "stale")


class Command(BaseCommand):
    help = "Smoke-test the job runner against the real worker: once, restart, stale."

    def add_arguments(self, parser):
        parser.add_argument("phase", nargs="?", default="once", choices=PHASES)
        parser.add_argument("--trip", required=True, help="The id of a trip made for this test.")
        parser.add_argument(
            "--revision",
            type=int,
            default=None,
            help="The revision the trip is in (its first job).",
        )
        parser.add_argument("--job", default=None, help="The job to wait for (await).")
        parser.add_argument(
            "--expect",
            default="succeeded",
            choices=EXPECTATIONS,
            help="succeeded: ended so in one attempt; recovered: run again by another "
            "worker after the lease of the first ran out; stale: of a revision left.",
        )
        parser.add_argument(
            "--seconds", type=int, default=20, help="How long the job runs (start)."
        )
        parser.add_argument(
            "--settle",
            type=int,
            default=3,
            help="Seconds to watch a job that ended before saying it ran once (once).",
        )
        parser.add_argument("--wait", type=int, default=150, help="Seconds to wait at most.")

    def handle(self, *args, **options):
        # The handler the worker has where ``JOBS_SMOKE`` is on; this process
        # registers it for a run under the eager adapter.
        smoke.register()
        try:
            trip_id = uuid.UUID(str(options["trip"]))
        except (ValueError, AttributeError):
            raise CommandError("--trip does not name an id.") from None
        if options["phase"] == "await":
            if not options["job"]:
                raise CommandError("await needs --job.")
            self.until_ended(options)
            return
        has_jobs = Job.objects.filter(trip_id=trip_id).exists()
        if not has_jobs and options["revision"] is None:
            raise CommandError("The trip has no job yet: name its revision with --revision.")
        # What ``enqueue`` needs of a trip: its id, and for its first job the
        # revision it is in — read under the lock of the trip from then on.
        trip = SimpleNamespace(pk=trip_id, current_revision=options["revision"])
        if options["phase"] == "once":
            self.once(trip, options)
        else:
            self.start(trip, options)

    # --- The phases -----------------------------------------------------------------

    def once(self, trip, options) -> None:
        answers = []
        both_here = threading.Barrier(2)

        def ask():
            try:
                both_here.wait(timeout=30)
                answers.append(
                    services.enqueue(trip, operation=smoke.OPERATION, payload={"seconds": 2})
                )
            finally:
                # The connection is this thread's; it is closed when the thread ends.
                connection.close()

        threads = [threading.Thread(target=ask) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        rows = list(Job.objects.filter(trip_id=trip.pk))
        made = sorted(flag for _job, flag in answers) if len(answers) == 2 else []
        self.expect(
            len(rows) == 1 and made == [False, True],
            f"two requests for the same work made {len(rows)} jobs (made: {made})",
        )
        job = self.wait(rows[0].id, ENDED, options["wait"])
        kept = {"runs": 1, "slept": 2}
        self.expect(
            job.status == Status.SUCCEEDED and job.attempts == 1 and job.result == kept,
            f"the job is {job.status} after {job.attempts} attempt(s) and keeps {job.result}",
        )
        # Asked for again: it is the same job, and it does not run again.
        again, made_again = services.enqueue(
            job.trip, operation=smoke.OPERATION, payload={"seconds": 2}
        )
        self.expect(not made_again and again.pk == job.pk, "the same work was queued again")
        time.sleep(options["settle"])  # a second delivery would show by now
        after = Job.objects.get(pk=job.pk)
        self.expect(
            after.result == kept and after.attempts == 1 and after.finished_at == job.finished_at,
            f"the job ran again: {after.attempts} attempt(s), keeps {after.result}",
        )
        self.stdout.write(f"once: job {job.id} ran once and the same work did not run again")

    def start(self, trip, options) -> None:
        job, made = services.enqueue(
            trip,
            operation=smoke.OPERATION,
            payload={"seconds": options["seconds"], "mark": uuid.uuid4().hex},
        )
        self.expect(made, "a job of this mark exists already")
        held = self.wait(job.id, ENDED | {Status.RUNNING}, options["wait"])
        self.expect(
            held.status == Status.RUNNING,
            f"the job ended ({held.status}) before the worker could be interrupted",
        )
        self.stdout.write(str(job.id))

    def until_ended(self, options) -> None:
        """The ``await`` phase (``await`` is a word of the language)."""
        try:
            job_id = uuid.UUID(str(options["job"]))
        except (ValueError, AttributeError):
            raise CommandError("--job does not name an id.") from None
        job = self.wait(job_id, ENDED, options["wait"])
        expected = options["expect"]
        if expected == "stale":
            self.expect(
                job.status == Status.STALE and job.result == {},
                f"the job of the old revision is {job.status} and keeps {job.result}",
            )
        elif expected == "recovered":
            self.expect(
                job.status == Status.SUCCEEDED
                and job.attempts == 2
                and job.result.get("runs") == 2,
                f"the job is {job.status} after {job.attempts} attempt(s) and keeps {job.result}",
            )
        else:
            # One attempt, and no other: a job that was lost on the way and
            # run again ended succeeded too, and that is not what was asked.
            self.expect(
                job.status == Status.SUCCEEDED and job.attempts == 1,
                f"the job is {job.status} after {job.attempts} attempt(s): {job.error}",
            )
        self.stdout.write(f"await: job {job.id} ended {job.status} after {job.attempts} attempt(s)")

    # --- Waiting --------------------------------------------------------------------

    def wait(self, job_id, statuses, limit: int) -> Job:
        """The job as soon as it is in one of ``statuses``; an error when it is
        not within ``limit`` seconds. Nothing is ever lost silently: the state
        of the job is said when the wait ends. Nothing is done for the job
        here: the worker and the reconciler that beat schedules move it."""
        deadline = time.monotonic() + limit
        while True:
            try:
                job = Job.objects.get(pk=job_id)
            except (Job.DoesNotExist, ValidationError, ValueError):
                raise CommandError(f"There is no job {job_id}.") from None
            if job.status in statuses:
                return job
            if time.monotonic() > deadline:
                raise CommandError(
                    f"Job {job_id} is still {job.status} after {limit} s "
                    f"({job.attempts} attempt(s), error: {job.error or 'none'})."
                )
            time.sleep(1)

    def expect(self, condition, message: str) -> None:
        if not condition:
            raise CommandError(f"The smoke test failed: {message}.")
