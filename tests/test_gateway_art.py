"""The art road of PR-22: the gates, the UUID on the row before the first
byte, the outcome table at the ledger, the validation of what was made, the
private store, and what each refusal means for the job runner.

Nothing here reaches a network: the transports are scripted or the live one
over an HTTP step the test replaces. A fixture here is never live evidence;
the live gate is ``manage.py art_probe --live --stage PR-22``, and it is
blocked in this environment (no key, no authorized session)."""

import base64
import hashlib
import importlib
import io
import json
import struct
import uuid
import zlib
from contextlib import nullcontext
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

import pytest
from django.db import transaction
from django.utils import timezone
from PIL import Image as PillowImage
from PIL import PngImagePlugin

from travelbook.core import provenance
from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.core.storage import LocalStorage, parse_key
from travelbook.gateway import art, budget, config, limiter
from travelbook.gateway import transport as gateway_transport
from travelbook.gateway.interface import Image
from travelbook.gateway.models import BudgetLedger, ModelCall, Status
from travelbook.gateway.transport import (
    FLUX_AIR,
    QWEN_AIR,
    RunwareTransport,
    TransportError,
    Usage,
)
from travelbook.jobs.models import Job
from travelbook.jobs.runner import _verdict

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "gateway" / "models_synthetic.json"
FLUX = FLUX_AIR
QWEN = QWEN_AIR
FLUX_CEILING = Decimal("0.005")
QWEN_PRICE = Decimal("0.02")
D = Decimal

# The requests of this file keep the smallest sizes the profiles admit.
FLUX_SIZE = (128, 128)
QWEN_SIZE = (512, 512)

# A stand-in for the provider credential in tests: constant, uniform, not a key.
SENTINEL = "sentinel-" + "y" * 16

pytestmark = pytest.mark.django_db


# --- What the tests hold -------------------------------------------------------------------


def png_bytes(width: int, height: int, mode: str = "RGB", transparent: bool = False) -> bytes:
    """A synthetic picture made here: a plain square of one colour. Nothing
    of a person, nothing read from a file."""
    image = PillowImage.new(
        mode, (width, height), (40, 96, 160, 255) if mode == "RGBA" else (40, 96, 160)
    )
    if transparent:
        image.putpixel((0, 0), (40, 96, 160, 0))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def huge_declared_png(width: int = 30000, height: int = 30000) -> bytes:
    """A PNG whose header declares far more pixels than this build reads."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" * height))
        + chunk(b"IEND", b"")
    )


def ceilings_document(path: Path, *, with_flux: bool = True) -> Path:
    """The operator-supplied ceilings document a test writes. The figure is
    a test constant, and the document names its source, its date and who
    approved it -- the shape the setting asks for."""
    models = {}
    if with_flux:
        models[FLUX] = {
            "usd_per_image": str(FLUX_CEILING),
            "source": "operator of the test",
            "date": "2026-12-08",
            "approval": "test approval",
        }
    document = {"models": models}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def stage_caps(path: Path, **caps: str) -> Path:
    path.write_text(
        json.dumps({"stage_caps_usd": caps, "authorization": {"authorized_total_usd": "5.00"}}),
        encoding="utf-8",
    )
    return path


def configure(settings, tmp_path, **changes) -> None:
    """A priced, capped run: the synthetic snapshot, a project budget, the
    operator's ceiling for FLUX, and both art models configured."""
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.PROJECT_BUDGET_USD = D("1.00")
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = None
    settings.MAX_LLM_CALLS = None
    settings.MAX_PROJECT_TOKENS = None
    settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(tmp_path / "ceilings.json")
    settings.RUNWARE_ART_SIMPLE_MODEL = FLUX
    settings.RUNWARE_ART_COMPLEX_MODEL = QWEN
    settings.RUNWARE_QWEN_ROUTE_CONFIRMED = False
    for name, value in changes.items():
        setattr(settings, name, value)


class ScriptedImages:
    """A transport with a script for ``infer_image``; every request it is
    asked is recorded, and so is what the rows of the road held at that
    moment -- the UUID must be there before the first byte is sent."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []
        self.rows_when_asked = []

    def complete(self, request):
        raise AssertionError("the art road made no text call")

    def infer_image(self, request):
        self.requests.append(request)
        self.rows_when_asked.append(
            list(
                ModelCall.objects.filter(operation=request.operation).values("task_uuid", "status")
            )
        )
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def answer(content: bytes, *, cost="0.00500000", seed=42, request_id="img-synthetic-1"):
    """One ``Response`` of an image attempt: the base64 payload, the cost as
    the provider returned it, the seed it used."""
    return gateway_transport.Response(
        content=base64.b64encode(content).decode("ascii"),
        finish_reason="stop",
        usage=Usage(),
        provider_request_id=request_id,
        cost_usd=None
        if cost is None
        else D(cost).quantize(D("0.00000001"), rounding=ROUND_CEILING),
        duration_ms=12,
        seed=seed,
    )


def refused(category, *, retry_after=None):
    return TransportError(category, retry_after=retry_after)


def road(transport, *, guard=None, limiter_=None):
    return art.make_art_caller(transport=transport, guard=guard, limiter_=limiter_)


def ask(made, *, operation="art_edit", references=None, **changes):
    """One call of the road, with the smallest request the profile admits.
    The stand-in reference is a real picture: the transport reads what a
    reference's bytes claim."""
    if references is None:
        references = (png_bytes(8, 8),)
    values = {
        "trip": changes.pop("trip"),
        "operation": operation,
        "positive_prompt": "a synthetic ink study of the supplied object",
        "width": changes.pop("width", FLUX_SIZE[0]),
        "height": changes.pop("height", FLUX_SIZE[1]),
        "references": tuple(Image(data=data, media_type="image/png") for data in references),
    }
    values.update(changes)
    return made(**values)


@pytest.fixture
def guard(settings, tmp_path):
    configure(settings, tmp_path)
    return budget.BudgetGuard()


# --- The UUID is on the row before the first byte ------------------------------------------


def test_the_task_uuid_is_on_the_row_before_the_first_byte(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    (seen,) = scripted.rows_when_asked
    assert seen == [{"task_uuid": scripted.requests[0].task_uuid, "status": "prepared"}]
    assert artwork.task_uuid == seen[0]["task_uuid"]


def test_one_attempt_writes_one_row_with_one_uuid(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    (call,) = ModelCall.objects.all()
    assert call.task_uuid == artwork.task_uuid
    assert call.status == Status.SUCCEEDED
    # The record of the artwork carries the provenance a component will.
    assert provenance.problems(artwork.provenance) == []
    from travelbook.catalog import lifecycle

    assert lifecycle.generator_problems(artwork.generator) == []


def test_the_seed_is_omitted_where_none_was_given(settings, tmp_path, trip, guard):
    """M2: neither the caller nor the provider named a seed, so the record
    carries no seed key at all -- a ``seed`` of null is not a whole number,
    and a component of it would be refused."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), seed=None))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    assert artwork.seed is None
    assert "seed" not in artwork.generator
    from travelbook.catalog import lifecycle

    assert lifecycle.generator_problems(artwork.generator) == []


# --- The outcome table ---------------------------------------------------------------------


def test_a_reported_cost_settles_the_call_at_it(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost="0.00400000"))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    row = BudgetLedger.objects.get(singleton=1)
    assert row.spent_usd == D("0.00400000")
    assert row.reserved_usd == 0 and row.unknown_usd == 0
    assert budget.unended() == []
    assert artwork.cost_usd == D("0.00400000")
    # (F7) The row says where its figure comes from and what the provider
    # itself returned, as the completer's rows do; the report reads the same.
    (call,) = ModelCall.objects.all()
    assert call.cost_source == "provider"
    assert D(call.provider_cost_usd) == D("0.00400000")
    (group,) = budget.report()["by_operation_and_model"]
    assert group["cost_usd"]["sources"] == {"provider": 1}


def test_the_record_carries_where_its_cost_comes_from_and_that_it_is_generated(
    settings, tmp_path, trip, guard
):
    """L3: the artwork names where its figure comes from -- the provider, or
    nothing known -- and that it is generated, never a photograph of the
    trip; a component of it will carry both."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost="0.00400000"))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    assert artwork.cost_source == "provider"
    assert artwork.origin == "generated"
    record = artwork.as_record()
    assert record["cost_source"] == "provider" and record["origin"] == "generated"
    held = ask(
        road(ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost=None)), guard=guard), trip=trip
    )
    assert held.cost_source == "unknown"


def test_no_reported_cost_keeps_the_estimate_held(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost=None))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    row = BudgetLedger.objects.get(singleton=1)
    # What the ledger holds for a call of no known cost is the estimate with
    # its margin (the core's reservation), until a person ends the call.
    assert row.unknown_usd == budget.reserved_amount(FLUX_CEILING) and row.spent_usd == 0
    assert artwork.cost_usd is None
    held = budget.unended()
    assert [str(call.id) for call in held] == [str(artwork.model_call_id)]


def test_a_reported_cost_of_zero_is_not_a_known_cost(settings, tmp_path, trip, guard):
    """L2: a cost of 0 is the provider's word and nothing more while the
    snapshot has not seen the model live -- as the text road keeps one
    (``completer.reported``): the actual stays unknown, the estimate stays
    held, and the call is never settled at $0.00."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost="0"))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    row = BudgetLedger.objects.get(singleton=1)
    # The zero the provider returned stands beside the unknown actual, and
    # the ledger holds the estimate with its margin, until a person ends the
    # call -- nothing was spent, nothing was released.
    assert row.spent_usd == 0
    assert row.unknown_usd == budget.reserved_amount(FLUX_CEILING)
    assert [str(call.id) for call in budget.unended()] == [str(artwork.model_call_id)]
    assert artwork.cost_usd is None


def test_a_figure_no_column_keeps_ends_the_call_unknown(settings, tmp_path, trip, guard):
    """F5: the stretch between the transport's answer and the settlement is
    guarded, as the completer's attempt is. A cost the gateway cannot keep
    -- ``1E+30`` -- ends the row UNKNOWN with the estimate held, and what
    the caller reads is the road's ``outcome_unknown``: never a raw fault
    that leaves the row prepared and the guard untold."""
    configure(settings, tmp_path)
    response = gateway_transport.Response(
        content=base64.b64encode(png_bytes(*FLUX_SIZE)).decode("ascii"),
        finish_reason="stop",
        usage=Usage(),
        provider_request_id="img-synthetic-1",
        cost_usd=D("1E+30"),
        duration_ms=12,
        seed=42,
    )
    scripted = ScriptedImages(response)
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == (Status.UNKNOWN, "internal")
    assert call.actual_cost_usd is None
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.unknown_usd == budget.reserved_amount(FLUX_CEILING) and ledger.spent_usd == 0
    assert [str(row.id) for row in budget.unended()] == [str(call.id)]


def test_a_refusal_before_the_queue_is_failed_at_no_cost(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("bad_request"))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert error.code == "provider_refused" and error.retryable is False
    (call,) = ModelCall.objects.all()
    assert call.status == Status.FAILED and D(call.actual_cost_usd) == 0
    row = BudgetLedger.objects.get(singleton=1)
    assert row.spent_usd == 0 and row.unknown_usd == 0 and row.reserved_usd == 0


def a_job(trip, operation="art_edit"):
    """One job of an art operation: the logical call whose rows the road
    counts the attempts from."""
    return Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation=operation,
        input_hash="0" * 64,
        max_attempts=3,
    )


def test_a_rate_limit_before_the_queue_is_a_retryable_refusal(settings, tmp_path, trip, guard):
    """Ruling 1: one attempt per delivery, and no waiting loop in the road.
    A rate limit that refused the submit before any task was queued is
    handed to the runner as a retryable refusal with the wait the provider
    named; the row holds nothing, and no second task is made here."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("rate_limited", retry_after=4.0))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert error.code == "rate_limited" and error.retryable is True
    assert error.details["retry_after"] == 4  # whole seconds, never rounded down
    assert error.details["retry_after_seconds"] >= 4.0
    (call,) = ModelCall.objects.all()
    assert call.status == Status.FAILED and D(call.actual_cost_usd) == 0
    assert len(scripted.requests) == 1  # one attempt; the road asked once
    verdict = verdict_of(error)
    assert verdict["retryable"] is True and verdict["retry_after"] is not None


def test_an_overload_before_the_queue_is_a_retryable_refusal(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("overloaded", retry_after=2.0))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    assert raised.value.code == "provider_overloaded" and raised.value.retryable is True
    (call,) = ModelCall.objects.all()
    assert call.status == Status.FAILED and D(call.actual_cost_usd) == 0
    assert BudgetLedger.objects.get(singleton=1).spent_usd == 0


def test_a_delivery_after_a_rate_limit_makes_a_new_attempt_under_a_new_uuid(
    settings, tmp_path, trip, guard
):
    """The runner asks again after the named wait: the new delivery reads the
    refused row (it never ran) and writes its own row under its own new task
    UUID -- the provider never saw the first task, so a new task is the same
    logical call, never a second one."""
    configure(settings, tmp_path)
    job = a_job(trip)
    with pytest.raises(ApiError):
        ask(
            road(ScriptedImages(refused("rate_limited", retry_after=0.0)), guard=guard),
            trip=trip,
            job=job,
        )
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    artwork = ask(road(scripted, guard=guard), trip=trip, job=job)
    first, second = ModelCall.objects.order_by("created_at", "attempt")
    assert first.task_uuid != second.task_uuid
    assert first.status == Status.FAILED and D(first.actual_cost_usd) == 0
    assert second.status == Status.SUCCEEDED
    assert artwork.task_uuid == second.task_uuid
    assert len(scripted.requests) == 1
    assert BudgetLedger.objects.get(singleton=1).spent_usd == artwork.cost_usd


def test_two_run_attempts_are_the_cap_and_a_third_is_refused(settings, tmp_path, trip, guard):
    """Ruling 1: the cap of paid attempts is counted from the rows of the
    logical call, the way the gateway core counts them. Two deliveries whose
    rows were started are the cap; a third is refused before anything is
    written or asked."""
    configure(settings, tmp_path)
    job = a_job(trip)
    with pytest.raises(ApiError):  # the first attempt ends unknown: it was sent
        ask(road(ScriptedImages(refused("timeout")), guard=guard), trip=trip, job=job)
    with pytest.raises(ApiError):  # the second one is sent as well, and ends unknown
        ask(road(ScriptedImages(refused("timeout")), guard=guard), trip=trip, job=job)
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip, job=job)
    error = raised.value
    assert (error.code, error.status, error.retryable) == ("attempts_exhausted", 422, False)
    assert scripted.requests == [] and ModelCall.objects.count() == 2
    rows = ModelCall.objects.order_by("created_at", "attempt")
    assert [row.attempt for row in rows] == [1, 2]


def test_a_row_written_between_the_read_and_the_write_is_refused_underway(
    settings, tmp_path, trip, guard, monkeypatch
):
    """L2: the partial unique index of the prepared rows holds at the road's
    own write too. A prepared row of the logical call that appeared between
    the road's read and its write -- another worker's attempt -- is what the
    caller reads as the retryable ``attempt_underway``, never a raw fault."""
    configure(settings, tmp_path)
    job = a_job(trip)
    ModelCall.objects.create(
        job=job,
        operation="art_edit",
        attempt=1,
        model=FLUX,
        request_fingerprint=digest_of(),
        prompt_version="0" * 64,
        config_version=config.version(),
        price_snapshot=config.prices(FLUX).snapshot(FLUX),
        estimated_cost_usd=FLUX_CEILING,
        task_uuid=uuid.uuid4(),
        started_at=timezone.now(),
    )
    scripted = ScriptedImages()

    def blind(self, *args, **kwargs):
        # The read a moment before the other worker's write landed: the road
        # saw no history, and the write is what meets the index.
        return None, 1

    monkeypatch.setattr(art._ArtRoad, "_previous", blind)

    class NoPlace:
        """The limiter stand-in of this test: the place is a formality here,
        what the test reads is the write of the row."""

        def place(self, kind, *, seconds, job_id=None):
            return nullcontext()

    # The index violation ends the statement, not the work: under its own
    # savepoint the road refuses and the test reads on, the way a call in
    # autocommit does.
    with transaction.atomic(), pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard, limiter_=NoPlace()), trip=trip, job=job)
    error = raised.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    assert scripted.requests == []  # nothing was asked on another worker's attempt
    assert ModelCall.objects.count() == 1  # the standing row, and no second one


def test_a_row_settled_between_the_reserve_and_the_start_pays_nothing(
    settings, tmp_path, trip, guard
):
    """L2: the write that starts the attempt holds to the row it saw. A row
    that was settled meanwhile -- another end won the race between the road's
    read and its start -- is no longer ours to ask: no request is made, and
    what the caller reads is the road's ``outcome_unknown`` for the fault."""

    class SettledMeanwhile:
        """A guard of the road whose row another end settled before the start."""

        def reserve(self, call):
            ModelCall.objects.filter(pk=call.pk).update(
                status=Status.FAILED, error_category="internal", actual_cost_usd=Decimal(0)
            )

        def settle(self, call, outcome):
            raise AssertionError("nothing was asked; there is nothing to settle")

    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=SettledMeanwhile()), trip=trip)
    error = raised.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)
    assert scripted.requests == []  # the settled row is not ours to ask


def test_an_accepted_call_is_never_paid_again(settings, tmp_path, trip, guard):
    """F4: a logical call whose earlier attempt was accepted already is not
    paid again. The road refuses before anything is written or asked, the
    way the completer refuses it -- ``result_accepted``, a code the job
    runner pauses on, until a person frees the key (budget_accept)."""
    configure(settings, tmp_path)
    job = a_job(trip)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost="0.00400000"))
    artwork = ask(road(scripted, guard=guard), trip=trip, job=job)
    assert len(scripted.requests) == 1  # the one paid attempt
    again = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    with pytest.raises(ApiError) as raised:
        ask(road(again, guard=guard), trip=trip, job=job)
    error = raised.value
    assert (error.code, error.status, error.retryable) == ("result_accepted", 429, False)
    assert error.details["model_call_id"] == str(artwork.model_call_id)
    assert again.requests == []  # the second payment was refused before the transport
    assert ModelCall.objects.count() == 1  # and no second row was written
    assert budget.current().paid_attempts == 1


def digest_of(
    *,
    operation="art_edit",
    model=FLUX,
    prompt="a synthetic ink study of the supplied object",
    width=FLUX_SIZE[0],
    height=FLUX_SIZE[1],
    seed=None,
    references=None,
):
    """The fingerprint the road computes for the request ``ask`` makes: the
    same inputs, read the same way, for the rows a test stands up by hand."""
    if references is None:
        references = (png_bytes(8, 8),)
    version = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return gateway_transport.fingerprint(
        operation,
        model,
        prompt,
        "",
        tuple(Image(data=data, media_type="image/png") for data in references),
        extra={
            "width": width,
            "height": height,
            "seed": seed,
            "number_results": 1,
            "prompt_version": version,
        },
    )


def test_an_attempt_underway_is_refused_retryable_inside_the_timeout(
    settings, tmp_path, trip, guard
):
    """A prepared row whose worker may still answer blocks the new delivery:
    the refusal is retryable and names what is left of the attempt's time."""
    configure(settings, tmp_path)
    job = a_job(trip)
    standing = ModelCall.objects.create(
        job=job,
        operation="art_edit",
        attempt=1,
        model=FLUX,
        request_fingerprint=digest_of(),
        estimated_cost_usd=FLUX_CEILING,
        task_uuid=uuid.uuid4(),
        started_at=timezone.now(),
    )
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip, job=job)
    error = raised.value
    assert error.code == "attempt_underway" and error.retryable is True
    assert error.details["model_call_id"] == str(standing.id)
    assert 0 < error.details["retry_after_seconds"] <= 300 + 60
    assert scripted.requests == [] and ModelCall.objects.count() == 1


def test_a_row_a_dead_worker_left_is_answered_by_polling_its_uuid(
    settings, tmp_path, trip, guard, monkeypatch
):
    """H3, ruling 4: a prepared row of the logical call, started longer ago
    than one attempt may take, is recovered by polling the task UUID its row
    keeps -- ``getResponse`` only, never a second submit, no second row, no
    second reservation. The task settles once, at the reservation its own
    worker made."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL
    job = a_job(trip)
    task_uuid = uuid.uuid4()
    row = ModelCall.objects.create(
        job=job,
        operation="art_edit",
        attempt=1,
        model=FLUX,
        request_fingerprint=digest_of(),
        prompt_version="0" * 64,
        config_version=config.version(),
        price_snapshot=config.prices(FLUX).snapshot(FLUX),
        estimated_cost_usd=FLUX_CEILING,
        task_uuid=task_uuid,
        started_at=timezone.now() - timedelta(seconds=1000),
    )
    guard.reserve(row)  # the reservation of the worker that died
    seen = []

    def http(url, headers, body, timeout):
        task = json.loads(body)[0]
        seen.append(task["taskType"])
        picture = base64.b64encode(png_bytes(*FLUX_SIZE)).decode("ascii")
        return 200, json.dumps(
            {
                "data": [
                    {
                        "taskType": "imageInference",
                        "taskUUID": str(task_uuid),
                        "status": "success",
                        "imageUUID": "eeeeeeee-3333-4333-8333-333333333333",
                        "imageBase64Data": picture,
                        "seed": 9,
                        "cost": 0.002,
                    }
                ]
            }
        ).encode()

    transport = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        poll_deadline=0.05,
        poll_interval=0.01,
    )
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)
    artwork = ask(road(transport, guard=guard), trip=trip, job=job)
    assert seen and set(seen) == {"getResponse"}  # polled, never submitted again
    assert artwork.task_uuid == task_uuid
    assert artwork.cost_usd == D("0.00200000")
    assert ModelCall.objects.count() == 1  # no second row was written
    (call,) = ModelCall.objects.all()
    assert call.status == Status.SUCCEEDED and call.id == row.id
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.spent_usd == artwork.cost_usd and ledger.reserved_usd == 0


def test_a_row_a_dead_worker_left_that_the_poll_cannot_settle_is_unknown(
    settings, tmp_path, trip, guard, monkeypatch
):
    """Ruling 4: when the poll of the persisted UUID cannot settle within its
    deadline, the attempt is unknown and the call is refused -- never a
    second task."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL
    job = a_job(trip)
    task_uuid = uuid.uuid4()
    row = ModelCall.objects.create(
        job=job,
        operation="art_edit",
        attempt=1,
        model=FLUX,
        request_fingerprint=digest_of(),
        prompt_version="0" * 64,
        config_version=config.version(),
        price_snapshot=config.prices(FLUX).snapshot(FLUX),
        estimated_cost_usd=FLUX_CEILING,
        task_uuid=task_uuid,
        started_at=timezone.now() - timedelta(seconds=1000),
    )
    guard.reserve(row)
    seen = []

    def http(url, headers, body, timeout):
        task = json.loads(body)[0]
        seen.append(task["taskType"])
        return 200, json.dumps(
            {
                "data": [
                    {
                        "taskType": "imageInference",
                        "taskUUID": str(task_uuid),
                        "status": "processing",
                    }
                ]
            }
        ).encode()

    transport = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        poll_deadline=0.05,
        poll_interval=0.01,
    )
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)
    with pytest.raises(ApiError) as raised:
        ask(road(transport, guard=guard), trip=trip, job=job)
    error = raised.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)
    assert set(seen) == {"getResponse"}  # polled only, never submitted again
    assert ModelCall.objects.count() == 1
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == ("unknown", "timeout")
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.unknown_usd == budget.reserved_amount(FLUX_CEILING) and ledger.spent_usd == 0


@pytest.mark.parametrize("status", [429, 401, 400])
def test_a_dead_worker_s_poll_that_is_refused_ends_unknown(
    settings, tmp_path, trip, guard, monkeypatch, status
):
    """F1: the recovery poll polls a task the provider accepted -- the worker
    submitted it and died. A poll that answers 429, 401 or 400 says nothing
    of the task's fate: the row ends UNKNOWN, the estimate stays held, the
    refusal is not retryable, and no second task is ever made for it -- every
    request the road makes is a ``getResponse`` under the UUID the row
    keeps."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL
    job = a_job(trip)
    task_uuid = uuid.uuid4()
    row = ModelCall.objects.create(
        job=job,
        operation="art_edit",
        attempt=1,
        model=FLUX,
        request_fingerprint=digest_of(),
        prompt_version="0" * 64,
        config_version=config.version(),
        price_snapshot=config.prices(FLUX).snapshot(FLUX),
        estimated_cost_usd=FLUX_CEILING,
        task_uuid=task_uuid,
        started_at=timezone.now() - timedelta(seconds=1000),
    )
    guard.reserve(row)  # the reservation of the worker that died
    seen = []

    def http(url, headers, body, timeout):
        seen.append(json.loads(body)[0]["taskType"])
        return status, b"{}"

    transport = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        # The failures of the polls end the attempt at their cap, before any
        # deadline could: the category the poll raised is what this test reads.
        poll_deadline=10.0,
        poll_interval=0.01,
    )
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)
    with pytest.raises(ApiError) as raised:
        ask(road(transport, guard=guard), trip=trip, job=job)
    error = raised.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)
    assert set(seen) == {"getResponse"}  # polled only, never submitted again
    assert ModelCall.objects.count() == 1
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == ("unknown", "timeout")
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.unknown_usd == budget.reserved_amount(FLUX_CEILING) and ledger.spent_usd == 0


def test_an_unknown_fate_is_never_resubmitted(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("timeout"))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert error.code == "outcome_unknown" and error.retryable is False
    assert ModelCall.objects.count() == 1  # one attempt, and no second task
    (call,) = ModelCall.objects.all()
    assert call.status == Status.UNKNOWN and call.actual_cost_usd is None
    row = BudgetLedger.objects.get(singleton=1)
    assert row.unknown_usd == budget.reserved_amount(FLUX_CEILING)  # the reservation stays, held


def test_a_connection_lost_on_the_submission_makes_no_second_uuid(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("connection"))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    assert raised.value.code == "outcome_unknown"
    (call,) = ModelCall.objects.all()
    assert call.status == Status.UNKNOWN and call.task_uuid is not None
    assert ModelCall.objects.count() == 1


def test_a_task_that_was_submitted_never_ends_not_run(settings, tmp_path, trip, guard, monkeypatch):
    """H2, through the road: the provider accepted the submit, then every
    poll is refused with a 429. The attempt ends of unknown fate -- the
    estimate stays held, the row is never settled at zero, and no second
    task is made for it. The category is driven directly: the deadline is
    one the three failures cannot outlive, so what maps the refusal to the
    deadline's unknown is the conversion itself, on any machine."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL

    def http(url, headers, body, timeout):
        task = json.loads(body)[0]
        if task["taskType"] == "imageInference":
            return 200, json.dumps({"data": [], "errors": []}).encode()
        return 429, b"{}"

    transport = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        poll_deadline=10.0,
        poll_interval=0.01,
    )
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)
    with pytest.raises(ApiError) as raised:
        ask(road(transport, guard=guard), trip=trip)
    error = raised.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)
    (call,) = ModelCall.objects.all()
    assert call.status == Status.UNKNOWN and call.actual_cost_usd is None
    assert BudgetLedger.objects.get(singleton=1).unknown_usd == budget.reserved_amount(FLUX_CEILING)
    assert ModelCall.objects.count() == 1  # one attempt, and no second task


# --- The one task of one submit, through the native transport ------------------------------

BODY_OK = "the provider answered"


def test_the_submit_carries_the_row_s_uuid_and_never_resubmits(
    settings, tmp_path, trip, guard, monkeypatch
):
    """Through the live transport over a replaced HTTP step: the task UUID
    of the submit is the one the row held before the call; a conflict is
    answered by polling, and the submit is made exactly once."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL
    seen: list = []

    def http(url, headers, body, timeout):
        task = json.loads(body)[0]
        seen.append(
            {
                "taskType": task["taskType"],
                "taskUUID": task.get("taskUUID"),
                "row": [
                    str(value)
                    for value in ModelCall.objects.filter(operation="art_edit").values_list(
                        "task_uuid", flat=True
                    )
                ],
            }
        )
        if task["taskType"] == "imageInference":
            return 200, json.dumps({"data": [], "errors": []}).encode()
        if len(seen) == 2:  # the first poll: the conflict of an earlier run
            return 200, json.dumps(
                {"errors": [{"code": "taskConflict", "conflictTaskUUID": seen[0]["taskUUID"]}]}
            ).encode()
        picture = base64.b64encode(png_bytes(*FLUX_SIZE)).decode("ascii")
        return 200, json.dumps(
            {
                "data": [
                    {
                        "taskType": "imageInference",
                        "taskUUID": seen[0]["taskUUID"],
                        "status": "success",
                        "imageUUID": "eeeeeeee-2222-4222-8222-222222222222",
                        "imageBase64Data": picture,
                        "seed": 5,
                        "cost": 0.001,
                    }
                ]
            }
        ).encode()

    made = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        poll_deadline=0.05,
        poll_interval=0.01,
    )
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)
    artwork = ask(road(made, guard=guard), trip=trip)
    submit, first, second = seen
    assert submit["taskType"] == "imageInference"
    assert submit["row"] == [submit["taskUUID"]]  # the UUID was on the row already
    assert first["taskType"] == "getResponse" and first["taskUUID"] == submit["taskUUID"]
    assert second["taskType"] == "getResponse"
    assert len(seen) == 3  # one submit, two polls; never a second submit
    (call,) = ModelCall.objects.all()
    assert str(call.task_uuid) == submit["taskUUID"]
    assert artwork.cost_usd == D("0.00100000")
    assert artwork.seed == 5


# --- What was made is validated before anything is stored ----------------------------------


def test_a_picture_that_is_not_a_png_is_refused_and_stored_nowhere(settings, tmp_path, trip, guard):
    """Ruling 6: a picture the build refuses locally is a failed attempt of
    an invalid output, at the cost the provider reported -- never a
    succeeded call, and never the standing result of the logical call."""
    configure(settings, tmp_path)
    jpeg = io.BytesIO()
    PillowImage.new("RGB", FLUX_SIZE).save(jpeg, "JPEG")
    scripted = ScriptedImages(answer(jpeg.getvalue(), cost="0.00400000"))
    settings.MEDIA_ROOT_PRIVATE.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert error.code == art.INVALID_OUTPUT and error.status == UNPROCESSABLE
    assert error.retryable is False
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == (Status.FAILED, "invalid_output")
    assert D(call.actual_cost_usd) == D("0.00400000")  # made and billed all the same
    # (made exact) The money moved and the refused output is not an accepted
    # one: the ledger's spend and the report's count say so.
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.spent_usd == D("0.00400000") and ledger.unknown_usd == 0
    (group,) = budget.report()["by_operation_and_model"]
    assert group["accepted_outputs"] == 0
    assert budget.accepted("art_edit", digest_of(), job_id=None) is None
    assert budget.unended() == []  # the cost is known; no person must end it
    stored = [item for item in Path(settings.MEDIA_ROOT_PRIVATE).rglob("*") if item.is_file()]
    assert stored == []  # the refused picture is stored nowhere


def test_a_refused_picture_without_a_reported_cost_holds_the_estimate(
    settings, tmp_path, trip, guard
):
    """Ruling 6: the provider named no cost for the picture it made and the
    build refused -- the row is failed at no known cost, and the estimate
    stays held until a person ends the call."""
    configure(settings, tmp_path)
    jpeg = io.BytesIO()
    PillowImage.new("RGB", FLUX_SIZE).save(jpeg, "JPEG")
    scripted = ScriptedImages(answer(jpeg.getvalue(), cost=None))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    assert raised.value.code == art.INVALID_OUTPUT
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == (Status.FAILED, "invalid_output")
    assert call.actual_cost_usd is None
    ledger = BudgetLedger.objects.get(singleton=1)
    assert ledger.unknown_usd == budget.reserved_amount(FLUX_CEILING) and ledger.spent_usd == 0
    assert [str(row.id) for row in budget.unended()] == [str(call.id)]


def test_a_picture_of_another_size_is_refused(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(256, 128)))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    assert "not the 128 x 128" in raised.value.message


def test_a_picture_larger_than_the_byte_cap_is_refused(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    # A cap the answer busts and nothing else needs: the call carries no
    # reference here, so only what the provider made meets the bound.
    settings.MAX_IMAGE_BYTES = 64
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip, references=())
    assert "larger than this build keeps" in raised.value.message


def test_a_decompression_bomb_is_refused(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(huge_declared_png()))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    assert raised.value.code == art.INVALID_OUTPUT
    # (made exact) The bomb's own refusal, and not the size rule the declared
    # 30000 x 30000 would trip anyway: the picture never decoded at all.
    assert "does not decode" in raised.value.message


@pytest.mark.parametrize(
    "mode,transparent,expected_alpha,expected_transparent",
    [
        ("RGB", False, False, False),
        ("RGBA", False, True, False),
        ("RGBA", True, True, True),
    ],
)
def test_the_alpha_of_what_was_made_is_reported_as_it_is(
    settings, tmp_path, trip, guard, mode, transparent, expected_alpha, expected_transparent
):
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE, mode=mode, transparent=transparent)))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    assert artwork.alpha_channel is expected_alpha
    assert artwork.transparent_pixels is expected_transparent


def test_what_the_road_returns_is_pixels_without_the_provider_s_metadata(
    settings, tmp_path, trip, guard
):
    """Ruling 5: the gateway stores nothing. The road hands the validated
    bytes back, and the caller stores them under the trip's prefix; the
    bytes are the pixels alone, nothing the provider put around them. (Made
    exact: the provider's answer itself carries text chunks and a profile,
    so the empty info of the returned bytes is the stripping, not an
    answer that had none.)"""
    configure(settings, tmp_path)
    marked = PillowImage.new("RGB", FLUX_SIZE)
    notes = PngImagePlugin.PngInfo()
    notes.add_text("Comment", "the provider put this here")
    buffer = io.BytesIO()
    marked.save(buffer, "PNG", pnginfo=notes, icc_profile=b"the profile the provider sent")
    scripted = ScriptedImages(answer(buffer.getvalue()))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    assert hashlib.sha256(artwork.png).hexdigest() == artwork.content_hash
    with PillowImage.open(io.BytesIO(artwork.png)) as read:
        assert read.format == "PNG" and read.size == FLUX_SIZE
        assert not read.info  # no comment, no profile, no text chunks
    key = LocalStorage(settings.MEDIA_ROOT_PRIVATE).save(trip.id, "art", artwork.png, "png")
    trip_id, category, _stem, suffix = parse_key(key)
    assert category == "art" and suffix == "png" and trip_id == str(trip.id)
    stored = [item for item in Path(settings.MEDIA_ROOT_PRIVATE).rglob("*") if item.is_file()]
    assert len(stored) == 1  # the one file the caller made, not the road


def test_the_alpha_is_not_claimed_where_there_is_none(settings, tmp_path, trip):
    """The road's own reading, without a provider: a plain RGB PNG has no
    alpha, whatever its format. A cutout stays with PR-20's segmentation."""
    plain = png_bytes(8, 8, mode="RGB")
    picture, facts = art.read_output(base64.b64encode(plain).decode("ascii"), width=8, height=8)
    assert facts == {"alpha_channel": False, "transparent_pixels": False}
    with PillowImage.open(io.BytesIO(picture)) as read:
        assert read.format == "PNG" and read.size == (8, 8)


@pytest.mark.parametrize("mode", ["RGB", "L"])
def test_a_colour_key_is_kept_as_the_alpha_it_names(mode):
    """L4: a colour-key tRNS on an L or an RGB picture is transparency -- the
    key names the pixels that show through. It is kept as the alpha it
    names, never dropped as if the picture had no alpha at all."""
    keyed = PillowImage.new(mode, (8, 8), 7 if mode == "L" else (40, 96, 160))
    buffer = io.BytesIO()
    keyed.save(buffer, "PNG", transparency=7 if mode == "L" else (40, 96, 160))
    picture, facts = art.read_output(
        base64.b64encode(buffer.getvalue()).decode("ascii"), width=8, height=8
    )
    assert facts == {"alpha_channel": True, "transparent_pixels": True}
    with PillowImage.open(io.BytesIO(picture)) as read:
        assert read.mode == "RGBA" and read.getpixel((0, 0))[3] == 0


def test_a_palette_picture_is_read_as_the_colours_it_carries(settings, tmp_path, trip):
    """M3: a PNG of mode ``P`` keeps its palette through the reading -- the
    bytes are built from the colours it carries, never from bare indices."""
    palette = PillowImage.new("P", (8, 8))
    palette.putpalette([40, 96, 160] * 256)
    buffer = io.BytesIO()
    palette.save(buffer, "PNG")
    picture, facts = art.read_output(
        base64.b64encode(buffer.getvalue()).decode("ascii"), width=8, height=8
    )
    assert facts == {"alpha_channel": False, "transparent_pixels": False}
    with PillowImage.open(io.BytesIO(picture)) as read:
        assert read.format == "PNG" and read.size == (8, 8)
        assert read.convert("RGB").getpixel((0, 0)) == (40, 96, 160)


# --- The gates of the road -----------------------------------------------------------------


@pytest.mark.parametrize("base", ["", "http://api.runware.ai/v1"])
def test_a_road_that_cannot_be_addressed_is_refused_before_the_row(
    settings, tmp_path, trip, guard, base
):
    """L3: a base the configuration cannot serve sends nothing and must not
    end a row UNKNOWN with the estimate held: the named refusal comes before
    the row is written, before anything is reserved. The transport here is
    the live one over a replaced HTTP step -- the road proves its address
    before its row."""
    configure(settings, tmp_path)
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = base

    def http(url, headers, body, timeout):
        raise AssertionError("nothing was sent: the road was refused before its row")

    transport = RunwareTransport(
        client=object(),
        http=http,
        submit_timeout=2.0,
        poll_timeout=1.0,
        poll_deadline=10.0,
        poll_interval=0.01,
    )
    with pytest.raises(config.ConfigError, match="RUNWARE_BASE_URL"):
        ask(road(transport, guard=guard), trip=trip)
    assert ModelCall.objects.count() == 0  # no row was written
    assert budget.unended() == []  # and nothing is held


def test_the_disabled_mode_makes_no_transport_and_no_socket(settings, tmp_path, monkeypatch):
    configure(settings, tmp_path)
    settings.LLM_MODE = "offline"
    settings.ART_PROVIDER = "local"
    settings.RUNWARE_API_KEY = ""

    def no_transport(*args, **kwargs):
        raise AssertionError("a transport was made in the disabled mode")

    def no_socket(*args, **kwargs):
        raise AssertionError("a socket was opened in the disabled mode")

    monkeypatch.setattr(gateway_transport, "RunwareTransport", no_transport)
    monkeypatch.setattr(budget, "BudgetGuard", no_transport)
    # The road's HTTP step is the module's own opener -- patching the global
    # ``urlopen`` would stand guard over nothing (made exact): the socket
    # alarm is the one that can fire.
    monkeypatch.setattr("socket.socket", no_socket)
    with pytest.raises(ApiError) as raised:
        art.make_art_caller()
    assert raised.value.code == art.ART_DISABLED
    assert raised.value.retryable is False


def test_a_live_mode_without_a_key_is_disabled(settings, tmp_path):
    configure(settings, tmp_path)
    settings.LLM_MODE = "live"
    settings.ART_PROVIDER = "runware"
    settings.RUNWARE_API_KEY = ""
    with pytest.raises(ApiError) as raised:
        art.make_art_caller()
    assert raised.value.code == art.ART_DISABLED


def test_the_qwen_route_is_refused_until_it_is_confirmed(settings, tmp_path, trip):
    configure(settings, tmp_path)
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(
            road(scripted),
            trip=trip,
            operation="art_scene",
            width=QWEN_SIZE[0],
            height=QWEN_SIZE[1],
            references=(),
        )
    assert raised.value.code == art.ROUTE_NOT_CONFIRMED
    assert raised.value.retryable is False
    assert scripted.requests == []  # the refusal never became a call
    assert ModelCall.objects.count() == 0  # and never a row


def test_the_confirmed_qwen_route_calls_qwen_and_never_another_model(
    settings, tmp_path, trip, guard
):
    configure(settings, tmp_path, RUNWARE_QWEN_ROUTE_CONFIRMED=True)
    scripted = ScriptedImages(answer(png_bytes(*QWEN_SIZE), cost="0.02000000"))
    artwork = ask(
        road(scripted, guard=guard),
        trip=trip,
        operation="art_scene",
        width=QWEN_SIZE[0],
        height=QWEN_SIZE[1],
        references=(),
    )
    assert artwork.model == QWEN  # no fallback, no automatic route
    assert artwork.mode == art.TEXT_TO_IMAGE and artwork.label == art.LABEL


def test_an_invalid_size_is_refused_before_a_row_is_written(settings, tmp_path, trip):
    configure(settings, tmp_path)
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted), trip=trip, width=100)  # not a multiple of 16
    assert raised.value.code == art.INVALID_REQUEST
    assert any("multiple of 16" in problem for problem in raised.value.details["problems"])
    assert scripted.requests == [] and ModelCall.objects.count() == 0


def test_flux_without_an_operator_ceiling_is_refused_before_a_row(settings, tmp_path, trip):
    configure(settings, tmp_path)
    settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(tmp_path / "empty.json", with_flux=False)
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted), trip=trip)
    error = raised.value
    assert error.code == art.PRICE_MISSING and error.retryable is False
    assert error.details["cause"] == "price_missing"
    assert scripted.requests == [] and ModelCall.objects.count() == 0


def test_flux_is_reserved_at_the_operator_s_ceiling(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused("timeout"))  # the attempt ends unknown
    with pytest.raises(ApiError):
        ask(road(scripted, guard=guard), trip=trip)
    (call,) = ModelCall.objects.all()
    assert call.estimated_cost_usd == FLUX_CEILING  # the ceiling is the bound
    assert BudgetLedger.objects.get(singleton=1).unknown_usd == budget.reserved_amount(FLUX_CEILING)


def test_a_malformed_ceilings_document_authorizes_nothing(settings, tmp_path, trip):
    configure(settings, tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"models": {FLUX: {"usd_per_image": "0.005"}}}), encoding="utf-8")
    settings.ART_COMPUTE_CEILINGS_PATH = bad
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted), trip=trip)
    assert raised.value.code == art.PRICE_MISSING
    assert scripted.requests == []


# --- The budget, the stage and the limiter -------------------------------------------------


def test_an_unset_project_budget_is_a_pausing_refusal(settings, tmp_path, trip):
    configure(settings, tmp_path)
    settings.PROJECT_BUDGET_USD = None
    scripted = ScriptedImages()
    made = road(scripted, guard=budget.BudgetGuard())
    with pytest.raises(ApiError) as raised:
        ask(made, trip=trip)
    error = raised.value
    assert error.code == budget.EXHAUSTED and error.retryable is False
    assert error.details["pause"] is True and error.details["cause"] == "unset"
    (call,) = ModelCall.objects.all()
    assert call.status == Status.FAILED and call.error_category == "budget"


def test_a_stage_cap_with_no_room_is_a_pausing_refusal(settings, tmp_path, trip):
    configure(settings, tmp_path)
    settings.DEV_STAGE_BUDGETS_PATH = stage_caps(tmp_path / "caps.json", **{"PR-22": "0.004"})
    scripted = ScriptedImages()
    made = road(scripted, guard=budget.BudgetGuard())
    with pytest.raises(ApiError) as raised, budget.stage("PR-22"):
        ask(made, trip=trip)
    error = raised.value
    assert error.code == budget.EXHAUSTED and error.details["cap"] == "stage:PR-22"
    assert error.details["pause"] is True


def test_a_call_under_its_stage_is_counted_on_the_stage(settings, tmp_path, trip):
    configure(settings, tmp_path)
    settings.DEV_STAGE_BUDGETS_PATH = stage_caps(tmp_path / "caps.json", **{"PR-22": "1.00"})
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost=None))
    with budget.stage("PR-22"):
        ask(road(scripted, guard=budget.BudgetGuard()), trip=trip)
    row = BudgetLedger.objects.get(singleton=1)
    assert row.stages["PR-22"]["unknown_usd"] == budget.text(budget.reserved_amount(FLUX_CEILING))
    (call,) = ModelCall.objects.all()
    assert call.stage == "PR-22"


def test_a_frozen_ledger_refuses_the_call(settings, tmp_path, trip):
    configure(settings, tmp_path)
    BudgetLedger.objects.create(singleton=1, frozen=True, frozen_reason="actual_above_reservation")
    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=budget.BudgetGuard()), trip=trip)
    assert raised.value.code == budget.FROZEN


def test_the_guard_is_not_told_of_an_attempt_it_refused(settings, tmp_path, trip):
    """L1: the guard reserved nothing for an attempt it refused -- so it is
    told nothing of the end. Telling it would ask it to settle a reservation
    that was never made."""
    configure(settings, tmp_path)
    told = []

    class Refusing(budget.BudgetGuard):
        def reserve(self, call):
            raise ApiError(
                budget.EXHAUSTED,
                budget.EXHAUSTED_MESSAGE,
                429,
                {"pause": True, "cause": "unset"},
                retryable=False,
            )

    class Watching(Refusing):
        def settle(self, call, outcome):
            told.append(outcome)
            return super().settle(call, outcome)

    scripted = ScriptedImages()
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=Watching()), trip=trip)
    assert raised.value.code == budget.EXHAUSTED
    assert scripted.requests == []
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category) == (Status.FAILED, "budget")
    assert told == []  # the guard settled nothing: it had nothing to settle


def test_the_road_holds_a_place_of_the_art_kind(settings, tmp_path, trip, guard):
    configure(settings, tmp_path)
    places = limiter.Limiter(vision=1, text=1, art=1)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))

    def watching(request):
        assert places.in_flight("art") == 1  # held around the attempt
        return ScriptedImages.infer_image(scripted, request)

    scripted.infer_image = watching
    ask(road(scripted, guard=guard, limiter_=places), trip=trip)
    assert places.in_flight("art") == 0  # released after it, however it ended


def test_a_busy_limiter_writes_nothing(settings, tmp_path, trip):
    configure(settings, tmp_path)
    places = limiter.Limiter(vision=1, text=1, art=1)
    scripted = ScriptedImages()
    with places.place("art", seconds=300.0), pytest.raises(ApiError) as raised:
        ask(road(scripted, limiter_=places), trip=trip)
    assert raised.value.code == "busy" and raised.value.retryable is True
    assert ModelCall.objects.count() == 0


# --- What each refusal means for the job runner --------------------------------------------


def verdict_of(error, *, attempts=1):
    """``_verdict`` of the runner for a refusal of the road."""
    job = Job(operation="produce_component", attempts=attempts, max_attempts=4, revision=1)
    return _verdict(job, error, timezone.now())


def test_a_delivery_of_a_job_whose_revision_moved_pays_nothing(settings, tmp_path, trip, guard):
    """L7: the caller's ``still_held`` check runs before the one paid
    attempt, as the completer's does -- the redelivery of a job whose
    revision moved, or that is no longer held, is refused by the caller's
    own fault and pays nothing: no row, no reservation, no request."""
    configure(settings, tmp_path)
    job = a_job(trip)

    def stale(job_):
        raise ValueError("the revision moved under the delivery")

    scripted = ScriptedImages()
    with pytest.raises(ValueError):
        ask(road(scripted, guard=guard), trip=trip, job=job, still_held=stale)
    assert scripted.requests == [] and ModelCall.objects.count() == 0
    assert budget.unended() == []


def test_still_held_runs_without_a_job_and_a_refusal_pays_nothing(settings, tmp_path, trip, guard):
    """L3: the caller's ``still_held`` check runs whenever one is given,
    with a job or without one, as the completer's does -- a refusal of it
    with ``job=None`` makes no request and writes no row and holds
    nothing."""
    configure(settings, tmp_path)

    def stale(job_):
        assert job_ is None
        raise ValueError("the revision moved under the delivery")

    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE)))
    with pytest.raises(ValueError, match="revision moved"):
        ask(road(scripted, guard=guard), trip=trip, job=None, still_held=stale)
    assert scripted.requests == [] and ModelCall.objects.count() == 0
    assert budget.unended() == []


def test_a_job_of_another_trip_is_refused_before_a_row(settings, tmp_path, trip):
    """L7, as the completer refuses: a job of another trip than the one
    given is a mistake of the caller, refused before any row is written and
    before anything is asked."""
    configure(settings, tmp_path)
    from django.contrib.auth import get_user_model

    from travelbook.trips import services

    other = services.create_trip(
        get_user_model().objects.create_user("another-owner"), language="en", consent=True
    )
    job = a_job(other)
    scripted = ScriptedImages()
    with pytest.raises(ValueError, match="another trip"):
        ask(road(scripted), trip=trip, job=job)
    assert scripted.requests == [] and ModelCall.objects.count() == 0


def test_the_runner_pauses_on_a_budget_refusal():
    error = ApiError(
        budget.EXHAUSTED,
        budget.EXHAUSTED_MESSAGE,
        429,
        {"pause": True, "cap": "stage:PR-22"},
        retryable=False,
    )
    verdict = verdict_of(error)
    assert verdict["status"] == "paused" and verdict["retryable"] is False
    assert verdict["finished_at"] is None and verdict["reason"]


def test_the_runner_fails_once_on_road_refusals():
    cases = [
        art.PRICE_MISSING,
        art.ROUTE_NOT_CONFIRMED,
        art.INVALID_REQUEST,
        art.INVALID_OUTPUT,
        art.ART_DISABLED,
    ]
    for code in cases:
        error = ApiError(code, "a refusal of the road", UNPROCESSABLE, {}, retryable=False)
        verdict = verdict_of(error)
        assert verdict["status"] == "failed", code
        assert verdict["retryable"] is False, code


def test_the_runner_never_retries_an_unknown_outcome():
    error = ApiError(
        "outcome_unknown", "unknown fate", 504, {"category": "timeout"}, retryable=False
    )
    verdict = verdict_of(error)
    assert verdict["status"] == "failed" and verdict["retryable"] is False


def test_the_runner_retries_a_rate_limit_after_the_named_wait():
    error = ApiError(
        "rate_limited",
        "busy",
        429,
        {"category": "rate_limited", "retry_after": 12, "retry_after_seconds": 14.0},
        retryable=True,
    )
    verdict = verdict_of(error)
    assert verdict["status"] == "failed" and verdict["retryable"] is True
    assert verdict["retry_after"] is not None  # the named wait, not the runner's backoff


# --- What the road raises for every transport category -------------------------------------


@pytest.mark.parametrize(
    "category,code,retryable",
    [
        ("rate_limited", "rate_limited", True),
        ("overloaded", "provider_overloaded", True),
        ("server_error", "outcome_unknown", False),
        ("protocol", "outcome_unknown", False),
        ("timeout", "outcome_unknown", False),
        ("connection", "outcome_unknown", False),
        ("refused", "provider_refused", False),
        ("bad_request", "provider_refused", False),
        ("no_fixture", "no_fixture", False),
    ],
)
def test_the_road_s_driving_to_the_runner_for_every_transport_category(
    settings, tmp_path, trip, guard, category, code, retryable
):
    """H1: the road is driven to its ApiError for every category of the
    transport, and the runner's verdict reads what it means. Every fate the
    road cannot know -- a 5xx and a form not documented among them -- is
    ``outcome_unknown``, never retryable: no paid task is resubmitted on its
    own."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(refused(category))
    with pytest.raises(ApiError) as raised:
        ask(road(scripted, guard=guard), trip=trip)
    error = raised.value
    assert (error.code, error.retryable) == (code, retryable)
    (call,) = ModelCall.objects.all()
    if code == "outcome_unknown":
        assert call.status == Status.UNKNOWN and call.actual_cost_usd is None
    else:
        assert call.status == Status.FAILED
    verdict = verdict_of(error)
    assert verdict["retryable"] is retryable, category
    if not retryable:
        assert verdict["status"] == "failed" and verdict["finished_at"] is not None


# --- The gate ------------------------------------------------------------------------------


class StubRoad:
    """A road stand-in for the gate: one scripted outcome per smoke, the
    arguments recorded. The road itself is tested above."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        step = self.outcomes.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def an_artwork(**changes):
    """One accepted artwork as the gate reads it: the record of a call that
    succeeded, with the bytes the caller stores."""
    values = {
        "model_call_id": uuid.uuid4(),
        "task_uuid": uuid.uuid4(),
        "model": FLUX,
        "attempt": 1,
        "mode": art.TEXT_TO_IMAGE,
        "label": art.LABEL,
        "png": png_bytes(8, 8),
        "content_hash": "b" * 64,
        "width": 1024,
        "height": 1024,
        "alpha_channel": False,
        "transparent_pixels": False,
        "seed": 5,
        "cost_usd": D("0.00600000"),
        "cost_source": "provider",
        "input_hash": "c" * 64,
        "reference_hashes": (),
        "prompt_version": "d" * 64,
        "config_version": "e" * 64,
        "provenance": {"producer": "runware"},
        "generator": {"model_call": str(uuid.uuid4()), "model_id": FLUX},
    }
    values.update(changes)
    return art.Artwork(**values)


def gated(settings, tmp_path, monkeypatch, road):
    """The paid configuration the gate refuses to start without, over the
    road of the test."""
    configure(settings, tmp_path)
    settings.LLM_MODE = "live"
    settings.ART_PROVIDER = "runware"
    settings.RUNWARE_API_KEY = SENTINEL
    settings.DEV_STAGE_BUDGETS_PATH = stage_caps(tmp_path / "caps.json", **{"PR-22": "1.00"})
    settings.RUNWARE_QWEN_ROUTE_CONFIRMED = False
    monkeypatch.setattr(art, "make_art_caller", lambda *args, **kwargs: road)
    return importlib.import_module("travelbook.gateway.management.commands.art_probe")


def test_the_gate_refuses_to_start_outside_the_paid_mode(settings, tmp_path):
    configure(settings, tmp_path)  # the local, disabled mode of the tests
    from django.core.management.base import CommandError

    with pytest.raises(CommandError):
        importlib.import_module("travelbook.gateway.management.commands.art_probe").run(
            stage="PR-22"
        )
    assert ModelCall.objects.count() == 0


def test_the_gate_stops_on_an_unknown_fate(settings, tmp_path, trip, monkeypatch):
    configure(settings, tmp_path)
    unknown = ApiError("outcome_unknown", "unknown fate", 504, {"category": "timeout"})
    road = StubRoad([unknown])
    art_probe = gated(settings, tmp_path, monkeypatch, road)
    result = art_probe.run(stage="PR-22")
    assert result["stopped"] == "outcome_unknown"
    assert [smoke["smoke"] for smoke in result["smokes"]] == ["flux_text"]
    assert len(road.calls) == 1  # the next smokes are not made


def test_the_gate_stops_on_a_refusal_of_the_credentials(settings, tmp_path, monkeypatch):
    """M7: an invalid key is refused by the provider itself; the gate stops
    instead of spending on the next smoke."""
    configure(settings, tmp_path)
    refusal = ApiError("provider_refused", "the credentials", 502, {"category": "refused"})
    road = StubRoad([refusal])
    art_probe = gated(settings, tmp_path, monkeypatch, road)
    result = art_probe.run(stage="PR-22")
    assert result["stopped"] == "provider_refused"
    assert len(road.calls) == 1


def test_the_gate_stops_on_a_refused_picture(settings, tmp_path, monkeypatch):
    """L6: a picture the build refuses was paid for and is no answer -- the
    gate stops instead of paying for the smokes that follow."""
    configure(settings, tmp_path)
    refusal = ApiError(
        art.INVALID_OUTPUT, "the picture was refused", UNPROCESSABLE, {}, retryable=False
    )
    road = StubRoad([refusal, refusal])
    art_probe = gated(settings, tmp_path, monkeypatch, road)
    result = art_probe.run(stage="PR-22")
    assert result["stopped"] == "invalid_output"
    assert [smoke["smoke"] for smoke in result["smokes"]] == ["flux_text"]
    assert len(road.calls) == 1  # the next smokes are not made


def test_the_gate_records_an_overload_and_goes_on(settings, tmp_path, monkeypatch):
    """A rate limit or an overload ran nothing: the smoke is recorded with
    its code and the gate goes on to the next one."""
    configure(settings, tmp_path)
    overload = ApiError("provider_overloaded", "full", 503, {"category": "overloaded"})
    road = StubRoad([overload] * 2)
    art_probe = gated(settings, tmp_path, monkeypatch, road)
    result = art_probe.run(stage="PR-22")
    assert result["stopped"] is None
    observed = [(smoke["smoke"], smoke["observed"]) for smoke in result["smokes"]]
    assert observed == [
        ("flux_text", "provider_overloaded"),
        ("flux_edit", "provider_overloaded"),
        ("qwen_text", "skipped: route not confirmed"),
        ("qwen_edit", "skipped: route not confirmed"),
    ]
    assert len(road.calls) == 2


def test_the_gate_stores_what_it_accepted_and_prints_its_facts(settings, tmp_path, monkeypatch):
    """The gate stores as the caller does (ruling 5): under the scope of its
    own, in the private store, and the line it prints names the key."""
    configure(settings, tmp_path)
    settings.MEDIA_ROOT_PRIVATE = tmp_path / "private"
    road = StubRoad([an_artwork(), an_artwork()])
    art_probe = gated(settings, tmp_path, monkeypatch, road)
    result = art_probe.run(stage="PR-22")
    assert result["stopped"] is None
    scope = result["scope"]
    first = result["smokes"][0]
    assert first["observed"] == "accepted"
    assert first["stored"] is True and first["model"] == FLUX
    assert first["key"] is not None and first["key"].startswith(f"{scope}/art/")
    stored = [item for item in (tmp_path / "private").rglob("*") if item.is_file()]
    assert len(stored) == 2  # one file per accepted smoke, stored by the gate
    assert first["cost_usd"] == budget.text(D("0.00600000"))
    line = json.dumps(first)
    assert "ink" not in line and "Synthetic" not in line  # no prompt text is printed
    assert SENTINEL not in line  # and nothing of the key


# --- What the core guarantees the road stands under ----------------------------------------


def test_a_transport_that_can_pay_is_never_wrapped_without_a_guard(settings, tmp_path):
    """H6, ruling 7: the road of a transport that can pay is not made
    without a budget guard. The wrapping itself is refused, before any call
    -- as ``make_completer`` refuses it (ruling D)."""
    configure(settings, tmp_path)
    transport = RunwareTransport(client=object())  # it reaches a provider that bills
    with pytest.raises(config.ConfigError) as raised:
        art.make_art_caller(transport=transport, guard=None)
    assert "budget guard" in str(raised.value)


def test_a_person_ends_a_succeeded_call_of_no_known_cost_once(settings, tmp_path, trip, guard):
    """H5, ruling 7: a succeeded attempt whose cost the provider never named
    is ended by a person at their figure -- the figure is written on the
    row, the hold becomes spent, and a second resolve of the same call is
    refused and moves nothing. The figure here is under the estimate, so
    nothing freezes."""
    configure(settings, tmp_path)
    scripted = ScriptedImages(answer(png_bytes(*FLUX_SIZE), cost=None))
    artwork = ask(road(scripted, guard=guard), trip=trip)
    (call,) = ModelCall.objects.all()
    assert call.status == Status.SUCCEEDED and call.actual_cost_usd is None
    decision, ledger = budget.resolve(
        call.id,
        actual_usd=D("0.004"),
        reason="the provider named the charge later",
        actor="a tester of the road",
    )
    call.refresh_from_db()
    assert D(call.actual_cost_usd) == D("0.004")
    assert decision.command == "resolved_at_figure"
    assert ledger.spent_usd == D("0.004") and ledger.unknown_usd == 0
    assert budget.unended() == []
    with pytest.raises(LookupError):
        budget.resolve(
            call.id, actual_usd=D("0.004"), reason="a second time", actor="a tester of the road"
        )
    call.refresh_from_db()
    assert D(call.actual_cost_usd) == D("0.004")  # the figure stands, nothing moved again
    assert BudgetLedger.objects.get(singleton=1).spent_usd == D("0.004")
    assert artwork.cost_usd is None  # the record of the call keeps what the provider said
