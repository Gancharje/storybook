"""The gate of PR-09: ``python manage.py l2_probe --live --trip <id>
[--stage <label>]`` or the same with ``--offline``.

ONE grouping of all the photos of a trip, through the real handler and the
real runner, in this process: the job is queued for the trip the operator
names -- made once, its photos analysed (the barrier of L1 is what the
grouping waits for) -- and the runner runs it here, as a worker would. The
probe writes no grouping of its own: what is committed goes through
``knowledge.grouping`` exactly as a worker's would, and a trip that already
holds the grouping of its photos is answered by that one -- no call, exit 1,
the document says so.

``--stage`` names the cap of development the calls are made under, when the
process carries stage caps: the label is checked before anything is queued,
so a typo says so here instead of pausing a job (the review of PR-08 found
that in ``l1_probe``). ``--input-tokens N`` lowers ``L2_INPUT_TOKENS`` for
this run only, so that a small rehearsal corpus is split into chunks and the
reconciliation call runs; without it the product's own setting holds.

It prints one JSON document -- identifiers and counts, never an answer:
the photos in scope and their accepted analyses of L1, the job's status and
code (and the runner's ``reason`` when it paused), the grouping's status,
its themes as ids with member counts, the photos outside every theme, the
chunks and their sizes, every ModelCall row of the job with its outcome and
cost, and their sum. It exits 0 only when THIS process claimed and ran the job
(``ran_here``), the job SUCCEEDED and the grouping its calls made is
accepted: a job another worker took -- the claim refused here -- a paused,
failed or stale job, and an older grouping of the trip -- however recent --
prove nothing; the document says which, and that nothing else is this run's.
Anything else exits 1, with the document printed all the same.
A gate that cannot start says why and exits without a document, never a
traceback; a mid-run error is a CommandError. Nothing of what the model
answered reaches the document or a log beyond what a failure must say: the
problems of a refused answer quote the tokens of it that failed, with the
code and the sentence the handler kept.

``--offline`` runs the same grouping over the fixture transport, as the
gate of PR-08 rehearses: the same road, at no cost, over recorded synthetic
answers, against a trip that is made for rehearsals. What the rehearsal
wrote stays -- the handler commits for real, and an accepted grouping is
never unwritten.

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
from django.db.models import Count
from django.test import override_settings

from travelbook.gateway import runtime
from travelbook.jobs import registry as job_registry
from travelbook.jobs import runner
from travelbook.jobs import services as jobs_services
from travelbook.knowledge import analysis, l2_job
from travelbook.knowledge.models import Grouping, TopicMembership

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


def _stage_is_known(stage: str) -> None:
    """The stage the operator named is one the process knows, before
    anything is queued: under stage caps an unknown label is refused by the
    guard only at the first call, which pauses the job -- the gate says the
    known labels here instead (as the review of PR-08 found for ``l1_probe``;
    its round fixes that gate the same way)."""
    path = getattr(settings, "DEV_STAGE_BUDGETS_PATH", None)
    if not path:
        return
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        known = sorted(document.get("stage_caps_usd", {}))
    except (OSError, ValueError):
        raise CommandError(
            "DEV_STAGE_BUDGETS_PATH cannot be read, so no stage is known: the gate does not start."
        ) from None
    if stage not in known:
        raise CommandError(f"--stage {stage} is none of the stages the process knows: {known}.")


def _anchor(trip_id: str) -> tuple[str, int]:
    """The trip of the gate, named by its id: made once by the operator, and
    the trip the records of the calls leave with. Refused before anything is
    written or asked when the id is not the id of an active trip."""
    try:
        anchor = str(uuid_module.UUID(str(trip_id)))
    except (ValueError, TypeError, AttributeError):
        raise CommandError("--trip does not name the id of a trip.") from None
    state = jobs_services.trip_state(anchor)
    if state is None or not state[1]:
        raise CommandError(
            "--trip names no active trip: make the rehearsal trip once, give its "
            "photos their analyses of L1, and give its id here."
        )
    return anchor, state[0]


def _corpus_of(trip_id: str) -> dict[str, Any]:
    """The photos the grouping is waiting for, as counts: every active photo
    of the trip, and the ones whose analysis of L1 is accepted -- the barrier
    is what the job pauses on, and the counts say so before it does."""
    trip = analysis.trip_of(trip_id)
    if trip is None:
        raise CommandError(
            "--trip names a trip without an analysis of L1: give their photos their analyses first."
        )
    try:
        coverage = analysis.barrier(trip, analysis.versions_in_force())
    except analysis.AnalysisBlocked as blocked:
        coverage = blocked.coverage
    # The photos the grouping waits on with an accepted analysis under the
    # versions in force -- not every accepted row of every generation, which
    # would count a re-analysed photo more than once (L7).
    return {"in_scope": coverage.total, "accepted_analyses": len(coverage.accepted)}


def run(
    *,
    live: bool,
    trip_id: str,
    stage: str | None,
    fixtures: str | None,
    input_tokens: int | None,
) -> dict[str, Any]:
    """The gate, as the document it prints. The completer is built before the
    job is queued; the runner runs the one job in this process, under the
    stage the operator named when the process carries stage caps; the rows
    are read where their services keep them."""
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
    if stage is not None:
        # A typo must not pause a job mid-run as stage_unknown: the label is
        # refused here, with the known ones named. A run that names no stage
        # is not refused for one it never named (L4, as ``l1_probe`` does).
        _stage_is_known(stage)
    anchor, revision = _anchor(trip_id)
    photos = _corpus_of(anchor)
    try:
        # The fixture completer is asked for by name: --offline never builds
        # the paid client, not even in a live-mode process -- the road that
        # chooses by mode would build it and drop the fixtures.
        done = runtime.default_completer() if live else runtime.fixture_completer(directory)
        handler = l2_job.make_handler(
            done, checkpoint=jobs_services.checkpoint, pause=jobs_services.pause
        )
    except (ValueError, ImproperlyConfigured) as error:
        # A configuration that cannot be read (a ``ConfigError`` of the
        # gateway, an ``ImproperlyConfigured`` of Django) says why here.
        raise CommandError(str(error)) from None
    # The one job of this process runs under the handler the gate made, with
    # the completer it built: what the start registered is put back after.
    # ``--input-tokens`` holds for this run only; the stage frame is entered
    # before the job is queued.
    with (
        override_settings(L2_INPUT_TOKENS=input_tokens)
        if input_tokens is not None
        else nullcontext(),
        job_registry.handed(l2_job.OPERATION, handler),
        runtime.stage(stage) if stage is not None else nullcontext(),
    ):
        job, made = jobs_services.enqueue(
            SimpleNamespace(pk=anchor, current_revision=revision),
            operation=l2_job.OPERATION,
        )
        # A job that exists is answered as it is (``jobs.services``): a second
        # run of the gate on the same trip does not run the trip's job again
        # -- what this run asked is said in the document, and the gate proves
        # nothing of its own.
        outcome = None
        if made:
            # Whether THIS process claimed and ran the job: ``enqueue`` hands
            # the message to the broker at commit, so a worker on the same
            # broker may take the job before this process's runner does --
            # its rows would be another run's, and the proof is this run
            # alone (L6). Eager (under the test profile) the delivery itself
            # ran the job in this process at the commit; otherwise the
            # runner's claim says which process did.
            outcome = runner.execute(str(job.pk))
    ran_here = (made and settings.JOBS_EAGER) or (
        outcome is not None and outcome not in (runner.FENCED, runner.GONE)
    )

    row = jobs_services.job_payload(SimpleNamespace(pk=job.pk))
    calls = runtime.call_rows_of(job.pk)
    asked = len(calls["calls"]) if made and ran_here else 0
    # The grouping of THIS run's calls, if any: the one whose calls are
    # contained in the call rows of this run's job and whose row was made by
    # this job or after it -- chosen by that overlap, never by "latest",
    # which an older grouping of the trip would steal (M1). A failed attempt
    # records no id of its own (the call that failed answered nothing), so
    # its row carries no calls and is still the run's when it was made by
    # this job (N1): an older failed row of the trip, with its empty calls,
    # is contained by any set and would be read for this run.
    kept = (
        Grouping.objects.filter(
            trip_id=anchor,
            model_call_ids__contained_by=runtime.call_ids_of(job.pk),
            created_at__gte=job.created_at,
        )
        .order_by("-created_at", "-id")
        .first()
    )
    older = Grouping.objects.filter(trip_id=anchor).order_by("created_at", "id").last()
    themes: list[dict[str, Any]] = []
    outside: list[str] = []
    chunks: list[dict[str, Any]] = []
    mode = None
    failure = None
    if kept is not None:
        failure = kept.failure
        snapshot = kept.snapshot or {}
        mode = snapshot.get("mode")
        chunks = [{"photos": len(chunk)} for chunk in snapshot.get("chunks", [])]
        if kept.status == "accepted":
            counted = {
                member["topic_id"]: member["total"]
                for member in TopicMembership.objects.filter(topic__grouping_id=kept.id)
                .values("topic_id")
                .annotate(total=Count("pk"))
                .order_by()
            }
            themes = [
                {"id": str(topic.id), "members": counted.get(topic.id, 0)}
                for topic in kept.topics.order_by("position")
            ]
            members = set(
                TopicMembership.objects.filter(
                    topic__grouping_id=kept.id, object_ref=""
                ).values_list("asset_ref", flat=True)
            )
            scope = [entry["asset_id"] for entry in snapshot.get("assets", [])]
            outside = [ref for ref in scope if ref not in members]
    return {
        "live": live,
        "stage": stage,
        "trip": anchor,
        "input_tokens": input_tokens,
        "photos": photos | {"outside_themes": outside},
        "job": {
            "id": row["id"],
            "status": row["status"],
            "attempts": row["attempts"],
            "code": row["error_code"],
            "reason": row["reason"],
        },
        "grouping": {
            "id": None if kept is None else str(kept.id),
            "status": None if kept is None else kept.status,
            "accepted_in_this_run": (
                made
                and ran_here
                and row["status"] == "succeeded"
                and kept is not None
                and kept.status == "accepted"
                and bool(calls["calls"])
            ),
            # An older grouping of the trip is another run's proof, never
            # this one's: when no grouping of this run's calls stands, the
            # document says so, with the state the job ended in above.
            "older": older is not None and (kept is None or older.id != kept.id),
            "mode": mode,
            "chunks": chunks,
            "themes": themes,
            "failure": failure,
        },
        "asked_in_this_run": asked,
        "ran_here": ran_here,
        "calls": calls["calls"],
        "calls_cost_usd": calls["cost_usd"],
    }


class Command(BaseCommand):
    help = (
        "The gate of PR-09: one grouping of all the photos of a trip through "
        "the real handler and the real runner (--live), or the same over "
        "fixtures (--offline)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="the paid run")
        parser.add_argument("--offline", action="store_true", help="the rehearsal over fixtures")
        parser.add_argument(
            "--trip",
            required=True,
            help=(
                "the id of the trip the grouping leaves with -- made once, with the "
                "analyses of L1 its photos wait for; the probe writes no trip"
            ),
        )
        parser.add_argument(
            "--stage",
            help=(
                "--live: the stage of development the call is made under -- required when "
                "the process carries stage caps (DEV_STAGE_BUDGETS_PATH), and it must be "
                "one the process knows"
            ),
        )
        parser.add_argument("--fixtures", help="--offline: a directory of fixture answers")
        parser.add_argument(
            "--input-tokens",
            type=int,
            help=(
                "lower L2_INPUT_TOKENS for this run only, so that a small corpus is "
                "split into chunks and the reconciliation call runs"
            ),
        )

    def handle(self, *args, **options):
        if options["live"] and options["offline"]:
            raise CommandError("Give --live or --offline, not both.")
        if not options["live"] and not options["offline"]:
            raise CommandError("Give --live or --offline.")
        if options["input_tokens"] is not None and options["input_tokens"] < 1:
            raise CommandError("--input-tokens is a whole number of tokens, at least 1.")
        try:
            result = run(
                live=bool(options["live"]),
                trip_id=options["trip"],
                stage=options["stage"],
                fixtures=options["fixtures"],
                input_tokens=options["input_tokens"],
            )
        except ValueError as error:
            raise CommandError(str(error)) from None
        except CommandError:
            raise
        except Exception as error:  # a gate never ends in a traceback
            # The kind alone, never the message: a driver's sentence may hold
            # an address (L5, as the base's L1 keeps its own refusal).
            raise CommandError(type(error).__name__) from None
        self.stdout.write(json.dumps(result, indent=2))
        # A gate that did not prove a grouping accepted by this run's calls
        # exits at 1, where a script alerts on it. The document is printed all
        # the same: read the grouping row, never the exit alone.
        if not result["grouping"]["accepted_in_this_run"]:
            sys.exit(1)
