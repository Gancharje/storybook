"""The gate of PR-08: ``python manage.py l1_probe --live --trip <id> --asset
<ref> [--stage <label>]``.

ONE analysis of one photo, through the real handler and the real runner, with
the caps the process has: the completer the process is configured with is
built before anything is queued (a cap that cannot be read stops the gate
here), the job is queued for the anchor trip the operator names -- made once
by the operator through ``trips.services.create_trip`` (ruling of the second
review, V11, that PR-07's gate runs under) -- and this process runs it, once,
as a worker would. ``--stage`` names the cap of development the call is made
under, when the process carries stage caps. The command writes no user and no
trip: the photo is on the trip already, named by ``--asset``. Only synthetic
photographs may be named with ``--live``.

It prints a document -- the job's status, code and reason (what a paused job
keeps for the person), whether THIS run asked the
work (``asked_in_this_run``: false when ``enqueue`` answered a job an earlier
run made -- the rows below are that run's, and the exit stays at 1, since no
analysis was accepted in this run), the analysis row's status and its
``failure`` (the problems with their paths), every ModelCall row of the job
with its status, error category, estimated and actual cost, and their sum --
and exits 0 only when this run asked the call, the job SUCCEEDED, and the
analysis is ACCEPTED by THIS run's calls (the job's success is part of the
proof: a call the budget refuses leaves a call row and no analysis row, so
an older accepted row of other versions must not read as this run's -- a
paused, failed or stale job exits at 1 whatever an older row says; a photo
whose analysis was already in force -- the job succeeded and asked nothing
-- exits at 1 too, and
the document says so with ``reused``), 1
in every other case. A gate that cannot start says why and exits 1, never a
traceback: the mid-run roads end in a ``CommandError`` too. Nothing of the
model's answer reaches the document or a log beyond what a failure must say:
the problems of a refused answer quote the tokens of it that failed, with
the code and the sentence the handler kept. To
ask an ended job's work again, the operator retries that job through the jobs
API (`jobs.services.retry(trip, job_id)`, the route of PR-05: a failed,
canceled or stale job of the revision in force -- a succeeded one needs no
retry, its analysis is in force); a paused job is ``resume``d
(``jobs.services.resume(trip, job_id)``), not retried; and after a retry or
a resume this gate still runs nothing on a worker -- the work waits for one.
This gate adds no retry of its own.

``--offline`` runs the same one analysis over the fixture transport, as
PR-07's gate rehearses: the same road, at no cost, over recorded synthetic
answers. The rehearsal's completer is asked for by name
(``gateway.runtime.fixture_completer``): the fixture one whatever the
process's mode -- ``--offline`` never builds the paid client, not even in a
live-mode process. PR-07's gate builds its rehearsal completer the same way,
explicitly (``gateway_probe``). What the rehearsal wrote stays -- the handler
commits for real, and an accepted analysis is never unwritten -- so a
rehearsal runs against a trip that is made for rehearsals.

Nothing calls this command on its own.
"""

from __future__ import annotations

import json
import sys
import uuid as uuid_module
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref
from travelbook.gateway import runtime
from travelbook.jobs import registry as job_registry
from travelbook.jobs import runner
from travelbook.jobs import services as jobs_services
from travelbook.knowledge import l1_job
from travelbook.knowledge.models import PhotoAnalysis

# The answers the offline rehearsal reads, unless ``--fixtures`` says where.
OFFLINE_ANSWERS = Path("tests") / "fixtures" / "knowledge" / "probe"


def _require_live() -> None:
    """The paid gate runs only with everything that lets a call be made."""
    if runtime.mode() != "live":
        raise CommandError(
            "LLM_MODE is not live: the paid probe does not run. (--offline rehearses it.)"
        )
    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise CommandError("RUNWARE_API_KEY is not set: the paid probe does not run.")
    if getattr(settings, "PROJECT_BUDGET_USD", None) is None:
        raise CommandError("PROJECT_BUDGET_USD is unset: live calls are blocked.")


def _anchor(trip_id: str) -> tuple[str, int]:
    """The anchor trip, named by its id: made once by the operator, and the
    trip the records of the call leave with. Refused before anything is
    written or asked when the id is not the id of an active trip."""
    try:
        anchor = str(uuid_module.UUID(str(trip_id)))
    except (ValueError, TypeError, AttributeError):
        raise CommandError("--trip does not name the id of a trip.") from None
    state = jobs_services.trip_state(anchor)
    if state is None or not state[1]:
        raise CommandError(
            "--trip names no active trip: make the anchor once with "
            "trips.services.create_trip, and give its id here."
        )
    return anchor, state[0]


def _asset_ref(given: Any) -> str:
    """The reference of the photo the gate analyses, as the handler will see
    it. Only the form is checked here; a photo that is not there is said by
    the analysis the job refuses, in the document."""
    try:
        ref = Ref.parse(str(given))
    except ValueError:
        raise CommandError("--asset does not name a photo of the form asset:<id>.") from None
    if ref.kind != "asset":
        raise CommandError(f"--asset names a photo (asset:<id>), not {ref}.")
    return str(ref)


def run(
    *, live: bool, trip_id: str, asset: str, stage: str | None, fixtures: str | None
) -> dict[str, Any]:
    """The gate, as the document it prints. ``--stage`` is checked at the
    start: a label the process's stage caps do not know refuses the gate with
    the known ones named. The completer is built before the job is queued;
    the runner runs the one job in this process, under the stage the operator
    named when the process carries stage caps; the rows are read where their
    services keep them."""
    if stage is not None:
        # A typo must not pause a job mid-run as stage_unknown: the label is
        # refused here, with the known ones named (PR-07's gate checks the
        # same way).
        known = runtime.stage_caps()
        if known is not None and stage not in known:
            raise CommandError(
                f"the stage {stage!r} is not one the process's stage caps know: "
                f"the known stages are {', '.join(sorted(known))}."
            )
    if live:
        _require_live()
        if stage is None and getattr(settings, "DEV_STAGE_BUDGETS_PATH", None):
            # The guard refuses a call with no stage when the process carries
            # stage caps: the gate says what to name, before anything runs.
            raise CommandError(
                "The process carries stage caps (DEV_STAGE_BUDGETS_PATH): the call is "
                "made under one of them -- pass --stage <label>."
            )
        directory = None
    else:
        directory = Path(fixtures or (Path(settings.BASE_DIR) / OFFLINE_ANSWERS))
        if not directory.is_dir():
            raise CommandError(
                f"no fixture answers at {directory}: pass --fixtures <directory> "
                "(a directory of synthetic answers)."
            )
    anchor, revision = _anchor(trip_id)
    asset_ref = _asset_ref(asset)
    try:
        # The fixture completer is asked for by name: --offline never builds
        # the paid client, not even in a live-mode process -- the road that
        # chooses by mode would build it and drop the fixtures.
        done = runtime.default_completer() if live else runtime.fixture_completer(directory)
        handler = l1_job.make_handler(done)
    except (ValueError, ImproperlyConfigured) as error:
        # A configuration that cannot be read (a ``ConfigError`` of the
        # gateway, an ``ImproperlyConfigured`` of Django) says why here.
        raise CommandError(str(error)) from None
    # The one job of this process runs under the handler the gate made, with
    # the completer it built: what the start registered is put back after.
    # The stage frame is entered before the job is queued: under the eager
    # adapter the queue's own delivery runs the job here. The mid-run roads
    # -- enqueue's 409, the read's 404, a database error -- end in a
    # CommandError that says why, never in a traceback.
    try:
        with (
            job_registry.handed(l1_job.OPERATION, handler),
            runtime.stage(stage) if stage is not None else nullcontext(),
        ):
            job, made = jobs_services.enqueue(
                # What ``enqueue`` needs of a trip: its id, and the revision
                # it is in -- read above from the trip's own row.
                SimpleNamespace(pk=anchor, current_revision=revision),
                operation=l1_job.OPERATION,
                payload={"asset_ref": asset_ref},
            )
            if made:
                # This run asked the work. A job an earlier run made is left as it
                # stands: the runner has ended it (or another worker holds it),
                # and its rows below are that run's -- the document says so
                # (ruling N3 of the live gate of 2026-12-10), and a person asks
                # it again through the jobs API's retry, never through the gate.
                runner.execute(str(job.pk))
            row = jobs_services.job_payload(SimpleNamespace(pk=job.pk))
    except ApiError as error:
        raise CommandError(f"the job could not run: {error.message} ({error.code}).") from None
    except DatabaseError as error:
        # The kind of failure alone, as the runner says it: a message of the
        # driver may hold an address.
        raise CommandError(
            f"the database did not answer for the job ({type(error).__name__})."
        ) from None
    kept = (
        PhotoAnalysis.objects.filter(trip_id=anchor, asset_ref=asset_ref)
        .order_by("created_at", "id")
        .last()
    )
    calls = runtime.call_rows_of(job.pk)
    return {
        "live": live,
        "stage": stage,
        "trip": anchor,
        "asset": asset_ref,
        "asked_in_this_run": made,
        "job": {
            "id": row["id"],
            "status": row["status"],
            "attempts": row["attempts"],
            "code": row["error_code"],
            "reason": row["reason"],
        },
        "analysis": {
            "id": None if kept is None else str(kept.id),
            "status": None if kept is None else kept.status,
            "failure": None if kept is None else kept.failure,
            # True when this run's job succeeded and asked nothing: the
            # analysis was already in force, so nothing was accepted by THIS
            # run's calls and the exit stays at 1. A job that did not succeed
            # is not reuse, whatever an older accepted row of other versions
            # says.
            "reused": bool(row["status"] == "succeeded" and not calls["calls"]),
        },
        "calls": calls["calls"],
        "calls_cost_usd": calls["cost_usd"],
    }


class Command(BaseCommand):
    help = (
        "The gate of PR-08: one analysis of one photo through the real handler "
        "and the real runner (--live), or the same over fixtures (--offline)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="the paid run")
        parser.add_argument("--offline", action="store_true", help="the rehearsal over fixtures")
        parser.add_argument(
            "--trip",
            required=True,
            help=(
                "the id of the anchor trip the analysis leaves with -- made once by "
                "the operator through trips.services.create_trip; the probe writes no trip"
            ),
        )
        parser.add_argument(
            "--asset", required=True, help="the reference of the photo to analyse (asset:<id>)"
        )
        parser.add_argument(
            "--stage",
            help=(
                "--live: the stage of development the call is made under -- required when "
                "the process carries stage caps (DEV_STAGE_BUDGETS_PATH)"
            ),
        )
        parser.add_argument("--fixtures", help="--offline: a directory of fixture answers")

    def handle(self, *args, **options):
        if options["live"] and options["offline"]:
            raise CommandError("Give --live or --offline, not both.")
        if not options["live"] and not options["offline"]:
            raise CommandError("Give --live or --offline.")
        try:
            result = run(
                live=bool(options["live"]),
                trip_id=options["trip"],
                asset=options["asset"],
                stage=options["stage"],
                fixtures=options["fixtures"],
            )
        except ValueError as error:
            raise CommandError(str(error)) from None
        self.stdout.write(json.dumps(result, indent=2))
        # A gate that did not prove an accepted analysis in THIS run exits at
        # 1, where a script alerts on it -- an earlier run's accepted row is
        # its own proof, not this run's. The proof is this run's job
        # succeeding with its paid calls: a call the budget refuses leaves a
        # call row and no analysis row, so a job that ended paused, failed or
        # stale proves nothing, whatever older accepted row of other versions
        # stands for the photo. A photo whose analysis was already in force
        # (the job succeeded and asked nothing) exits at 1 too, and the
        # document says so (``reused``). The document is printed all the
        # same: read the analysis row, never the exit alone.
        if not (
            result["asked_in_this_run"]
            and result["job"]["status"] == "succeeded"
            and result["analysis"]["status"] == "accepted"
            and result["calls"]
        ):
            sys.exit(1)
