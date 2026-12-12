"""The live gate of PR-07: ``python manage.py gateway_probe --live --stage
PR-07 --trip <id>``.

The anchor trip is named by its id -- made once by the operator through
``trips.services.create_trip`` (ruling of the second review, V11): the
command writes no user and no trip of its own, and every call leaves with
that trip.

Per candidate model it makes three calls -- one tiny text response, one
vision call with a synthetic picture asked in the JSON output format (L5 of
the live probe of 2026-12-09), one strict JSON test in JSON mode -- each a
reserved and settled call through the guarded completer: the gate is
paid too, and nothing in it asks the provider unguarded. It refuses to start
without ``LLM_MODE=live``, the key, ``PROJECT_BUDGET_USD``, a cap for the
stage named and the id of an active trip. A candidate the dated snapshot
lists without token prices is named and not called.

It prints, per call, the model, the provider's request id, the usage, the
estimated and the actual cost and what was observed -- and nothing else: no
key, no prompt text, no answer, no image. One call that ends in a refusal,
an unknown fate, a refusal of the budget or a record that cannot be made --
a key taken, or any other refusal of the database -- stops the gate.

``--offline`` runs the same three calls over the fixture transport and prints
the same shape with ``"live": false``: a rehearsal that keeps nothing -- no
row, no entry of the ledger -- and is not live evidence.

Nothing calls this command on its own.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import uuid as uuid_module
import zlib
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.test.utils import override_settings
from django.utils import timezone

from travelbook.contracts.problems import Problem
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, completer, config, limiter, runtime
from travelbook.gateway.completer import make_completer
from travelbook.gateway.interface import Completer, Image, Prompt
from travelbook.gateway.models import ModelCall
from travelbook.gateway.transport import FixtureTransport

# What is asked: synthetic text, and a picture made here. The names of the
# parameters are those of the OpenAI Chat Completions format.
SYSTEM = "You are a probe. Return exactly one JSON object and nothing else."
TEXT = 'Return exactly this JSON object: {"issues": [], "summary": "probe"}.'
VISION = (
    "The picture is a synthetic test image: a plain square of one colour. "
    "Return one JSON object with exactly these fields: "
    '"asset_id" is "asset:probe"; "description" is "A plain square of one colour."; '
    '"observations" is [{"local_id": "ob1", "text": "A plain square of one colour", '
    '"certainty": "visible"}]; "objects" is []; "requests" is [].'
)
EXPECTED_TEXT = {"issues": [], "summary": "probe"}
EXPECTED_VISION = {
    "asset_id": "asset:probe",
    "description": "A plain square of one colour.",
    "observations": [
        {"local_id": "ob1", "text": "A plain square of one colour", "certainty": "visible"}
    ],
    "objects": [],
    "requests": [],
}

# (the call, the operation and its contract, the selector, carries a picture)
CALLS = (
    ("text", "l5_review", "l5_review", "probe_text", False),
    ("vision", "l1", "l1", "probe_vision", True),
    ("json_mode", "l5_review", "l5_review", "probe_json_mode", False),
)

# The strict JSON test is asked in JSON mode: the one parameter name a layer
# never sends -- the probe finds out whether the model honours it.
JSON_MODE = {"type": "json_object"}

# What ends the gate: a refusal of the budget, a call of unknown fate (stop
# and reconcile), a key the provider refused, an adapter without an answer,
# a validator of the probe that raised, a provider that failed on its side,
# and a provider that says it is overloaded -- the gate stops and says so:
# the finding of the call after it would stand on a refusal, not on the
# model.
STOP = frozenset(
    {
        "budget_exhausted",
        "budget_frozen",
        "outcome_unknown",
        "no_fixture",
        "validator_fault",
        "provider_unavailable",
        "provider_overloaded",
    }
)

# The offline rehearsal reads its answers here, unless ``--fixtures`` says where.
OFFLINE_ANSWERS = Path("tests") / "fixtures" / "gateway" / "probe"


def _png(size: int = 16) -> bytes:
    """A tiny picture made here: a plain square of one colour, as a PNG.
    Nothing of a person, nothing read from a file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    row = b"\x00" + bytes((40, 96, 160)) * size
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )


def _prompt(text: str, *, operation: str, selector: str, picture: bool) -> Prompt:
    version = hashlib.sha256((SYSTEM + text).encode("utf-8")).hexdigest()
    picture_ = (Image(data=_png(), media_type="image/png"),) if picture else ()
    return Prompt(
        operation=operation,
        prompt_version=version,
        system=SYSTEM,
        user=text,
        images=picture_,
        selector=selector,
        text_budget=runtime.text_budget(operation) if operation == "l5_review" else None,
    )


def _asking_for(expected: dict[str, Any]):
    """The strict test: the answer is the object that was asked for, exactly."""

    def validate(data):
        if data == expected:
            return []
        return [Problem("$", "other_object", "The output is not the object that was asked for.")]

    return validate


def _saying(row: ModelCall | None, call: str, model: str, observed: str) -> dict[str, Any]:
    """One line of the gate: the call, the model, what the provider reported
    and what was observed. Nothing of what was sent or answered."""
    return {
        "call": call,
        "model": row.model if row is not None else model,
        "provider_request_id": None if row is None else row.provider_request_id or None,
        "usage": None
        if row is None
        else {
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "reasoning_tokens": row.reasoning_tokens,
        },
        "estimated_cost_usd": None if row is None else budget.text(row.estimated_cost_usd),
        "actual_cost_usd": None if row is None else budget.text(row.actual_cost_usd),
        "observed": observed,
    }


def _require_paid(stage: str | None) -> str:
    """The paid gate runs only with everything that lets a call be made.
    Returns the stage, which it made sure is a label the ledger knows."""
    if runtime.mode() != "live":
        raise CommandError(
            "LLM_MODE is not live: the paid gate does not run. (--offline rehearses it.)"
        )
    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise CommandError("RUNWARE_API_KEY is not set: the paid gate does not run.")
    if getattr(settings, "PROJECT_BUDGET_USD", None) is None:
        raise CommandError("PROJECT_BUDGET_USD is unset: live calls are blocked.")
    if not stage:
        raise CommandError("--stage is required: it names the cap the calls are made under.")
    try:
        caps = budget.read_caps()
    except config.ConfigError as error:
        raise CommandError(str(error)) from None
    if caps.stage_usd is None or stage not in caps.stage_usd:
        raise CommandError(
            f"DEV_STAGE_BUDGETS_PATH authorizes no cap for the stage {stage!r}: "
            "live calls are blocked."
        )
    return stage


def _one(
    done: Completer,
    job: Any,
    model: str,
    call: str,
    operation: str,
    schema: str,
    selector: str,
    picture: bool,
) -> tuple[str, ModelCall | None, bool]:
    """One call of the gate: what was observed, its row, and whether the gate
    stops after it. One attempt only: a repair is not made here. The call
    belongs to its job -- every paid attempt has the record of its logical
    call (PR-06), and the rows leave with the trip the job was made for."""
    validate = _asking_for(EXPECTED_VISION if picture else EXPECTED_TEXT)
    started = timezone.now()
    stops = False
    # The JSON output format goes with the JSON-mode call -- and, since the
    # live probe of 2026-12-09 (L5), with the vision call: the finding PR-07
    # carried, a vision answer the contract refused, was the fenced Markdown
    # the provider answers a vision call without the format. The plain text
    # call stays plain: the difference is what the gate observes.
    asked_in_json = call == "json_mode" or picture
    try:
        prompt = _prompt(
            VISION if picture else TEXT, operation=operation, selector=selector, picture=picture
        )
        if asked_in_json:
            with completer.response_format(JSON_MODE):
                done(prompt, trip=None, job=job, schema=schema, validate=validate)
            observed = "json_mode_honoured" if call == "json_mode" else "accepted"
        else:
            done(prompt, trip=None, job=job, schema=schema, validate=validate)
            observed = "accepted"
    except ApiError as error:
        category = error.details.get("category")
        observed = error.code if not category else f"{error.code} ({category})"
        stops = error.code in STOP or category == "refused"
    except config.ConfigError:
        # The configuration refuses this call: nothing was written or asked.
        observed, stops = "not_configured", False
    row = (
        ModelCall.objects.filter(operation=operation, model=model, created_at__gte=started)
        .order_by("created_at")
        .last()
    )
    return observed, row, stops


def _anchor(trip_id: str) -> Any:
    """The anchor trip, named by its id (ruling of the second review, V11):
    made once by the operator through ``trips.services.create_trip``, and
    the trip the records of the calls leave with. The command writes no user
    and no trip of its own. Refused before anything is written or asked
    when the id is not the id of an active trip."""
    try:
        anchor = uuid_module.UUID(str(trip_id))
    except (ValueError, TypeError, AttributeError):
        raise CommandError("--trip is not the id of a trip.") from None
    from travelbook.jobs import services as jobs_services

    state = jobs_services.trip_state(anchor)
    if state is None or not state[1]:
        raise CommandError(
            "--trip names no active trip: make the anchor once with "
            "trips.services.create_trip, and give its id here."
        )
    return anchor


def _probe_job(trip_id: Any, selector: str, model: str, run_id: str) -> Any:
    """The job one probe call belongs to: one row per call, ended at once --
    the call is made here, in this process, and the job is its record, not
    work for a worker to claim. The hash of its input names the call: the
    model, the selector and the run id -- two candidates make two jobs, and
    two runs against one anchor make two of each (the anchor is made once by
    the operator and serves every run; a re-run pays again and counts again
    under the calls cap, ruling of the live run of 2026-12-09). The record
    reads the revision it was made for through the anchor trip's own row,
    and is of the record's own operation (ruling V12 of the second review):
    no product's job stands in its place."""
    from travelbook.jobs import services as jobs_services

    return jobs_services.record(
        trip_id,
        input_hash=hashlib.sha256(f"{model}/{selector}/{run_id}".encode()).hexdigest(),
    )


def _constraint(error: IntegrityError) -> str:
    """The constraint of a refused record, as ``jobs.services.constraint_of``
    reads it off the error's cause; ``unknown`` when the driver names none."""
    from travelbook.jobs import services as jobs_services

    return jobs_services.constraint_of(error) or "unknown"


def run(
    *,
    live: bool,
    trip_id: str | None,
    stage: str | None,
    models: list[str] | None = None,
    fixtures: Path | str | None = None,
) -> dict[str, Any]:
    """The gate, as the document it prints. ``live`` is the paid run; else the
    rehearsal over the fixture transport, which the caller rolls back. The
    calls leave with the anchor trip ``trip_id`` names."""
    if live:
        stage = _require_paid(stage)
        directory = None
    else:
        directory = Path(fixtures or (Path(settings.BASE_DIR) / OFFLINE_ANSWERS))
        if not directory.is_dir():
            raise CommandError(
                f"no fixture answers at {directory}: pass --fixtures <directory> "
                "(a directory of synthetic answers)."
            )
    if not trip_id:
        raise CommandError(
            "--trip is required: the id of the anchor trip the calls leave with, "
            "made once by the operator through trips.services.create_trip."
        )
    anchor = _anchor(trip_id)
    candidates = models or [
        model for model, entry in sorted(config.models().items()) if entry.get("kind") == "chat"
    ]
    # One id per run (ruling of the live run of 2026-12-09): the document
    # names it, and every record of the run's calls keys on it -- the anchor
    # serves every run, and a re-run is a run of its own.
    run_id = str(uuid_module.uuid4())
    result: dict[str, Any] = {
        "live": live,
        "run": run_id,
        "stage": stage,
        # The date the snapshot gives itself -- what a finding is written
        # into; the digest of the file is the rows' ``config_version``.
        "snapshot_version": config.dated_version(),
        "models": [],
        "stopped": None,
    }
    # Paid calls are made under their stage; a rehearsal names one only.
    with budget.stage(stage) if stage else nullcontext():
        done = (
            runtime.default_completer()
            if live
            else make_completer(
                transport=FixtureTransport.from_directory(directory),
                limiter=limiter.default(),
            )
        )
        # The calls belong to the anchor trip, a job each (ruling e): every
        # paid attempt carries the record of its logical call, and the rows
        # of the run leave with these. The rehearsal's rows are rolled back
        # by the caller; the paid run's are the evidence of the gate.
        for model in candidates:
            entry: dict[str, Any] = {"model": model, "skipped": None, "calls": []}
            result["models"].append(entry)
            try:
                capability, prices = config.capability(model), config.prices(model)
            except config.ConfigError as error:
                entry["skipped"] = str(error)
                continue
            if prices.input_per_million is None or prices.output_per_million is None:
                entry["skipped"] = "the dated snapshot gives no token prices: not called"
                continue
            # The candidate under test is the model of both operations; one
            # attempt per call, so that the gate makes three calls at most.
            with override_settings(
                RUNWARE_MODEL_L1=model, RUNWARE_MODEL_L5=model, MAX_LLM_ATTEMPTS=1
            ):
                for call, operation, schema, selector, picture in CALLS:
                    if picture and not capability.accepts_images:
                        entry["calls"].append(
                            _saying(None, call, model, "no image input in the snapshot")
                        )
                        continue
                    try:
                        job = _probe_job(anchor, selector, model, run_id)
                    except LookupError as error:
                        # (ruling of the live run of 2026-12-09) A record that
                        # cannot be made is a clean refusal, never a traceback:
                        # the gate stops here, before the paid call of this
                        # entry and every one after it, and the calls already
                        # made keep their lines.
                        result["stopped"] = f"record_refused ({error})"
                        return result
                    except IntegrityError as error:
                        # (this fix round) Any other refusal of the database --
                        # a check, a not-null, a foreign key -- is a record
                        # that cannot be made all the same: the gate stops
                        # here, before the paid call of this entry and every
                        # one after it, with a document that names the
                        # constraint the driver gave -- or ``unknown``. Never
                        # a traceback.
                        result["stopped"] = f"record_refused_other_integrity ({_constraint(error)})"
                        return result
                    observed, row, stops = _one(
                        done,
                        job,
                        model,
                        call,
                        operation,
                        schema,
                        selector,
                        picture,
                    )
                    entry["calls"].append(_saying(row, call, model, observed))
                    if stops:
                        result["stopped"] = observed
                        return result
    if live:
        ledger = budget.current()
        result["ledger"] = {
            "spent_usd": budget.text(ledger.spent_usd),
            "reserved_usd": budget.text(ledger.reserved_usd),
            "unknown_usd": budget.text(ledger.unknown_usd),
            "frozen": ledger.frozen,
        }
    return result


class Command(BaseCommand):
    help = (
        "The gate of PR-07: three reserved and settled calls per candidate model "
        "(--live --stage <stage>), or the same over fixtures (--offline)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="the paid run")
        parser.add_argument("--offline", action="store_true", help="the rehearsal over fixtures")
        parser.add_argument(
            "--trip",
            help=(
                "the id of the anchor trip the calls leave with -- made once by the "
                "operator through trips.services.create_trip; the probe writes no trip "
                "of its own"
            ),
        )
        parser.add_argument("--stage", help="the stage of development the calls are made under")
        parser.add_argument(
            "--model",
            action="append",
            dest="models",
            metavar="AIR_ID",
            help="a candidate model; by default every chat model of the snapshot",
        )
        parser.add_argument("--fixtures", help="--offline: a directory of fixture answers")

    def handle(self, *args, **options):
        if options["live"] and options["offline"]:
            raise CommandError("Give --live or --offline, not both.")
        live = bool(options["live"])
        if not live:
            # A rehearsal keeps nothing: no row, no entry of the ledger.
            with transaction.atomic():
                result = run(
                    live=False,
                    trip_id=options["trip"],
                    stage=options["stage"],
                    models=options["models"],
                    fixtures=options["fixtures"],
                )
                transaction.set_rollback(True)
        else:
            try:
                result = run(
                    live=True,
                    trip_id=options["trip"],
                    stage=options["stage"],
                    models=options["models"],
                    fixtures=None,
                )
            except ValueError as error:
                raise CommandError(str(error)) from None
        self.stdout.write(json.dumps(result, indent=2))
        # (ruling of the second review, V10, finding 14) A gate that stopped
        # says so twice: in the document, and in its exit -- 1, where a
        # script can alert on it. The document is printed all the same: read
        # ``stopped``, never the exit alone.
        if result["stopped"]:
            sys.exit(1)
