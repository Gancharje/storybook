"""The image transport of PR-22: the native ``imageInference`` submit and
the ``getResponse`` polling, over an HTTP step the test replaces, so that
nothing opens a socket.

What is checked here is what would be sent -- the exact body per model, the
header, the UUID -- and how what comes back is read: ``data`` and ``errors``
independently and matched by UUID, a task still processing answered by
another poll, a conflict answered by polling the original instead of a
second submit, and every failure in one of the transport's fixed categories.
A mock here is never live evidence."""

import base64
import io
import json
import struct
import urllib.error
import zlib
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured
from PIL import Image as PillowImage
from PIL import PngImagePlugin

from travelbook.gateway import transport
from travelbook.gateway.interface import Image
from travelbook.gateway.transport import (
    Fixture,
    FixtureTransport,
    ImageRequest,
    RunwareTransport,
    TransportError,
    Usage,
    image_request_problems,
    image_task,
)

# A stand-in for the provider credential in tests: constant, uniform, not a key.
SENTINEL = "sentinel-" + "x" * 16
# The address the road posts to (F3): the host of the snapshot's api_base --
# the one host the road may post to. The HTTP step is a callable the test
# replaces, so nothing opens a socket to it.
BASE = "https://api.runware.ai/v1"

FLUX = transport.FLUX_AIR
QWEN = transport.QWEN_AIR
FLUX_TASK = "00000000-0000-4000-8000-000000000001"
QWEN_TASK = "00000000-0000-4000-8000-000000000002"
OTHER_TASK = "00000000-0000-4000-8000-000000000009"


def png_bytes(width: int = 8, height: int = 8) -> bytes:
    """A real picture made here: a plain square of one colour, as a PNG. The
    transport reads what a reference's bytes claim, so a stand-in that is not
    a picture is refused before it travels."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    row = b"\x00" + bytes((40, 96, 160)) * width
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def flux_request(**changes) -> ImageRequest:
    """A valid FLUX request; what a test changes is its business."""
    values = {
        "model": FLUX,
        "task_uuid": FLUX_TASK,
        "positive_prompt": "a synthetic ink study",
        "width": 128,
        "height": 128,
    }
    values.update(changes)
    return ImageRequest(**values)


def qwen_request(**changes) -> ImageRequest:
    values = {
        "model": QWEN,
        "task_uuid": QWEN_TASK,
        "positive_prompt": "a synthetic vignette",
        "width": 512,
        "height": 512,
    }
    values.update(changes)
    return ImageRequest(**values)


class FakeHttp:
    """The HTTP step with a script: each call is answered with the next
    ``(status, body)`` step, or raises what the step holds. A step that is
    handed twice is the answer for every call after the script runs out.
    Every call is recorded -- the address, the headers, the parsed body, the
    timeout."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append(
            {"url": url, "headers": headers, "body": json.loads(body), "timeout": timeout}
        )
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, BaseException):
            raise step
        return step


def made(http, **changes) -> RunwareTransport:
    """A live transport over ``http``, with the polling of a test: short
    waits and a small deadline."""
    values = {
        "client": object(),
        "http": http,
        "submit_timeout": 2.0,
        "poll_timeout": 1.0,
        "poll_deadline": 0.05,
        "poll_interval": 0.01,
    }
    values.update(changes)
    return RunwareTransport(**values)


def ok(payload) -> tuple[int, bytes]:
    return 200, json.dumps(payload).encode()


def processing_of(uuid: str) -> tuple[int, bytes]:
    return ok({"data": [{"taskType": "imageInference", "taskUUID": uuid, "status": "processing"}]})


def answer_of(payload: str, uuid: str, **extra) -> dict:
    return {
        "taskType": "imageInference",
        "taskUUID": uuid,
        "status": "success",
        "imageUUID": "eeeeeeee-1111-4111-8111-111111111111",
        "imageBase64Data": payload,
        "seed": 7,
        "cost": 0.0011,
        **extra,
    }


def acknowledged() -> dict:
    """What an async submit answers while the task is on its way."""
    return {"data": [], "errors": []}


@pytest.fixture(autouse=True)
def quiet_sleep(monkeypatch):
    """No test waits: the pauses of the poll loop pass in no time, and the
    jitter is the low end of its range."""
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travelbook.jobs.clock.uniform", lambda low, high: low)


@pytest.fixture
def live_settings(settings):
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = BASE
    return settings


# --- What is sent --------------------------------------------------------------------------


def test_the_body_of_a_flux_task_is_exactly_the_documented_fields():
    """One task, one array: the graphic transport's fields and nothing else
    -- ``steps`` four, for this model alone."""
    task = image_task(flux_request())
    assert task == {
        "taskType": "imageInference",
        "taskUUID": FLUX_TASK,
        "model": FLUX,
        "positivePrompt": "a synthetic ink study",
        "width": 128,
        "height": 128,
        "numberResults": 1,
        "includeCost": True,
        "deliveryMethod": "async",
        "outputType": "base64Data",
        "outputFormat": "PNG",
        "steps": 4,
    }


def test_the_body_of_a_qwen_task_carries_no_steps():
    task = image_task(qwen_request())
    assert "steps" not in task
    assert task["model"] == QWEN


def test_a_seed_and_the_references_travel_when_asked():
    reference = Image(data=b"\x89PNG\r\n\x1a\n one-stripped-proxy", media_type="image/png")
    task = image_task(flux_request(seed=11, reference_images=(reference,)))
    assert task["seed"] == 11
    encoded = task["inputs"]["referenceImages"]
    assert encoded == [f"data:image/png;base64,{base64.b64encode(reference.data).decode('ascii')}"]


def test_one_submit_of_one_array_with_the_bearer_header(live_settings):
    """The submit is one POST of one array to the configured base, with the
    key in the Authorization header and nowhere else."""
    http = FakeHttp(ok({"data": [answer_of("aaaa", FLUX_TASK)]}))
    made(http).infer_image(flux_request())
    (call,) = http.calls
    assert call["url"] == BASE
    assert call["headers"] == {
        "Authorization": f"Bearer {SENTINEL}",
        "Content-Type": "application/json",
    }
    assert call["body"] == [image_task(flux_request())]
    assert SENTINEL not in json.dumps(call["body"])


# --- How the answer is read ----------------------------------------------------------------


def test_an_inline_answer_is_read_with_its_cost_and_seed(live_settings):
    payload = "aaaa"
    http = FakeHttp(ok({"data": [answer_of(payload, FLUX_TASK)]}))
    response = made(http).infer_image(flux_request())
    assert response.content == payload
    assert response.cost_usd == Decimal("0.0011")
    assert response.seed == 7
    assert response.provider_request_id == "eeeeeeee-1111-4111-8111-111111111111"
    assert response.finish_reason == "stop"
    assert response.usage == Usage()


def test_an_async_submit_is_polled_until_the_answer(live_settings):
    http = FakeHttp(
        ok(acknowledged()),
        processing_of(FLUX_TASK),
        ok({"data": [answer_of("bbbb", FLUX_TASK)]}),
    )
    response = made(http).infer_image(flux_request())
    assert response.content == "bbbb"
    submit, first, second = http.calls
    assert submit["body"] == [image_task(flux_request())]
    assert first["body"] == [{"taskType": "getResponse", "taskUUID": FLUX_TASK}]
    assert second["body"] == [{"taskType": "getResponse", "taskUUID": FLUX_TASK}]


def test_data_and_errors_are_read_independently(live_settings):
    """An error about this task beside an answer about another: an error
    that names this task's UUID says the task was accepted and then failed;
    the answer of another task is not this one's."""
    http = FakeHttp(
        ok(acknowledged()),
        ok(
            {
                "data": [answer_of("cccc", OTHER_TASK)],
                "errors": [{"code": "failedGeneration", "message": "x", "taskUUID": FLUX_TASK}],
            }
        ),
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "server_error"


def test_an_answer_about_another_task_is_a_mismatch_and_polling_continues(live_settings):
    http = FakeHttp(
        ok(acknowledged()),
        ok({"data": [answer_of("dddd", OTHER_TASK)]}),
        ok({"data": [answer_of("eeee", FLUX_TASK)]}),
    )
    response = made(http).infer_image(flux_request())
    assert response.content == "eeee"
    assert len(http.calls) == 3


def test_a_conflict_says_the_task_exists_and_the_original_is_polled(live_settings):
    """``conflictTaskUUID``: never a second submit -- the task that exists
    already is polled under its own UUID."""
    http = FakeHttp(
        ok({"errors": [{"code": "taskConflict", "conflictTaskUUID": FLUX_TASK}]}),
        ok({"data": [answer_of("ffff", FLUX_TASK)]}),
    )
    response = made(http).infer_image(flux_request())
    assert response.content == "ffff"
    assert len(http.calls) == 2
    assert http.calls[1]["body"] == [{"taskType": "getResponse", "taskUUID": FLUX_TASK}]


def test_a_conflict_that_names_the_task_by_its_code_is_polled(live_settings):
    """M1: the conflict may name the task in its ``taskUUID`` field under the
    code ``conflictTaskUUID`` -- read as the conflict it is, answered by
    polling, never as a failure and never by a second submit."""
    http = FakeHttp(
        ok({"errors": [{"code": "conflictTaskUUID", "taskUUID": FLUX_TASK}]}),
        processing_of(FLUX_TASK),
        ok({"data": [answer_of("iiii", FLUX_TASK)]}),
    )
    response = made(http).infer_image(flux_request())
    assert response.content == "iiii"
    assert http.calls[1]["body"] == [{"taskType": "getResponse", "taskUUID": FLUX_TASK}]
    assert len(http.calls) == 3


def test_an_error_that_names_the_task_is_read_by_its_code(live_settings):
    """M1: an error of the body that names this task under a code the
    catalog names is read as what that code says -- an overload with its
    wait, a refusal of the credentials, a refusal of the request -- and only
    a code no catalog names is a task that was accepted and then failed."""
    http = FakeHttp(
        ok({"errors": [{"code": "serviceOverloaded", "taskUUID": FLUX_TASK, "retryAfter": 5}]})
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "rate_limited"
    assert ended.value.retry_after == 5.0

    http = FakeHttp(
        ok({"errors": [{"code": "invalidApiKey", "taskUUID": FLUX_TASK, "message": "see docs"}]})
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "refused"
    assert "see docs" not in str(ended.value)

    http = FakeHttp(
        ok({"errors": [{"code": "someUnheardOfCode", "taskUUID": FLUX_TASK, "message": "x"}]})
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "server_error"


def test_an_error_about_another_task_is_not_this_task_s(live_settings):
    http = FakeHttp(
        ok({"errors": [{"code": "someUnheardOfCode", "taskUUID": OTHER_TASK, "message": "x"}]}),
        ok({"data": [answer_of("kkkk", FLUX_TASK)]}),
    )
    assert made(http).infer_image(flux_request()).content == "kkkk"


def test_a_status_answer_with_a_body_names_its_wait(live_settings):
    """M1: a 429 the provider answered with keeps the wait its body names,
    so the runner may honour it."""
    http = FakeHttp(
        (429, json.dumps({"errors": [{"code": "tooManyRequests", "retryAfter": 30}]}).encode())
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "rate_limited"
    assert ended.value.retry_after == 30.0


def test_a_task_still_processing_is_not_a_failure(live_settings):
    http = FakeHttp(
        ok(acknowledged()),
        processing_of(FLUX_TASK),
        processing_of(FLUX_TASK),
        ok({"data": [answer_of("gggg", FLUX_TASK)]}),
    )
    assert made(http).infer_image(flux_request()).content == "gggg"


def test_the_deadline_ends_the_polling_with_an_unknown_fate(live_settings):
    step = processing_of(FLUX_TASK)
    http = FakeHttp(step, step)
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "timeout"
    assert all(call["body"][0]["taskType"] == "getResponse" for call in http.calls[1:])


def test_a_url_instead_of_the_asked_bytes_is_refused(live_settings):
    """An address instead of the inline bytes is ``protocol``, and nothing
    is fetched from the host the answer names."""
    http = FakeHttp(
        ok(
            {
                "data": [
                    {
                        "taskType": "imageInference",
                        "taskUUID": FLUX_TASK,
                        "imageUUID": "e2",
                        "imageURL": "https://im.provider.invalid/picture.png",
                    }
                ]
            }
        )
    )
    with pytest.raises(TransportError) as refused:
        made(http).infer_image(flux_request())
    assert refused.value.category == "protocol"
    assert len(http.calls) == 1


# --- How a failure is categorised ----------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (400, "bad_request"),
        (401, "refused"),
        (403, "refused"),
        (429, "rate_limited"),
        (500, "server_error"),
        (503, "overloaded"),
    ],
)
def test_a_status_of_the_submit_is_one_category(live_settings, status, category):
    """The exact category a submit's status ends the attempt with, named
    here and not compared with the function that produces it: the pin is on
    the rule, never on the spelling of the code that holds it."""
    http = FakeHttp((status, b'{"errors": [{"code": "whatever"}]}'))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == category


def test_the_provider_s_body_never_reaches_the_error(live_settings):
    provider_words = "PROVIDER-BODY-WORDS do not show"
    http = FakeHttp((500, json.dumps({"errors": [{"message": provider_words}]}).encode()))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert provider_words not in str(ended.value)


def test_an_authentication_error_of_the_body_is_a_refusal(live_settings):
    http = FakeHttp(ok({"errors": [{"code": "invalidApiKey", "message": "see runware.ai"}]}))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "refused"
    assert "runware.ai" not in str(ended.value)


def test_an_overload_of_the_body_names_its_wait(live_settings):
    http = FakeHttp(
        ok({"errors": [{"code": "serviceOverloaded", "message": "full", "retryAfter": 12}]})
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "rate_limited"
    assert ended.value.retry_after == 12.0


def test_a_wait_that_is_no_number_of_seconds_names_none(live_settings):
    """L2, as a pin: a body that names an endless wait -- ``1e400`` -- names
    no wait. The transport keeps a wait only as a finite number of seconds
    (``_seconds``), and the road of this PR makes no wait of its own any
    more: the wait of a pre-queue refusal is the runner's, bounded there."""
    http = FakeHttp(
        ok({"errors": [{"code": "serviceOverloaded", "message": "full", "retryAfter": 1e400}]})
    )
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "rate_limited"
    assert ended.value.retry_after is None


def test_a_connection_lost_on_the_submit_ends_the_attempt(live_settings):
    http = FakeHttp(urllib.error.URLError("connection reset"))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "connection"
    assert len(http.calls) == 1  # one submit; a second is never made here


def test_a_timeout_of_the_submit_is_a_timeout(live_settings):
    http = FakeHttp(TimeoutError())
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "timeout"


def test_bytes_that_are_not_json_are_a_form_not_documented(live_settings):
    http = FakeHttp((200, b"<html>not the api</html>"))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "protocol"


def test_a_body_with_neither_data_nor_errors_is_not_documented(live_settings):
    http = FakeHttp(ok({"nothing": True}))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "protocol"


def test_a_poll_that_cannot_be_sent_is_retried_a_few_times(live_settings):
    http = FakeHttp(
        ok(acknowledged()),
        urllib.error.URLError("reset"),
        urllib.error.URLError("reset"),
        ok({"data": [answer_of("hhhh", FLUX_TASK)]}),
    )
    assert made(http).infer_image(flux_request()).content == "hhhh"


@pytest.mark.parametrize("seed", [2**32, -1, 10**30])
def test_a_reported_seed_outside_the_provider_s_bound_names_none(live_settings, seed):
    """L5: the seed a picture carries is read under the bound the profile
    asks of a request -- a whole number from 0 to 4294967295. Anything else
    the provider reports is no seed, never an unbounded number on the
    record."""
    http = FakeHttp(ok({"data": [answer_of("llll", FLUX_TASK, seed=seed)]}))
    assert made(http).infer_image(flux_request()).seed is None


def test_a_reported_seed_at_the_bound_stands(live_settings):
    http = FakeHttp(ok({"data": [answer_of("llll", FLUX_TASK, seed=2**32 - 1)]}))
    assert made(http).infer_image(flux_request()).seed == 2**32 - 1


def test_polls_that_never_connect_end_in_the_last_category(live_settings):
    http = FakeHttp(ok(acknowledged()), TimeoutError(), TimeoutError(), TimeoutError())
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "timeout"


def test_the_poll_asks_with_the_time_it_has_left(live_settings):
    """L1: one bound. A poll takes at most what is left of the deadline --
    not its own timeout -- so an attempt runs no longer than the submit and
    the deadline the limiter and the recovery count."""
    http = FakeHttp(ok(acknowledged()), ok({"data": [answer_of("hhhh", FLUX_TASK)]}))
    made_ = made(http, poll_timeout=100.0, poll_deadline=5.0, poll_interval=0.01)
    made_.infer_image(flux_request())
    _submit, poll = http.calls
    assert 0 < poll["timeout"] <= 5.0


def test_the_poll_makes_no_call_past_its_deadline(live_settings):
    """L1: the deadline is checked before any wait and before any request --
    a poll past it is never built."""
    http = FakeHttp(ok(acknowledged()))
    made_ = made(http, poll_deadline=0.0, poll_interval=0.01)
    with pytest.raises(TransportError) as ended:
        made_.infer_image(flux_request())
    assert ended.value.category == "timeout"
    assert len(http.calls) == 1  # the submit alone; no poll past the deadline


def test_the_deadline_ends_the_polling_even_when_the_polls_keep_failing(live_settings):
    """The failures of the polls do not outlive the deadline of the
    attempt: the deadline given here has already passed when the first poll
    would be built, so the polling makes no request of its own and the
    attempt ends with the deadline's unknown -- never the 5xx the scripted
    poll would have answered."""
    step = (500, b"{}")
    http = FakeHttp(ok(acknowledged()), step)
    with pytest.raises(TransportError) as ended:
        made(http, poll_interval=0.01, poll_deadline=0.0).infer_image(flux_request())
    assert ended.value.category == "timeout"


@pytest.mark.parametrize(
    "steps",
    [
        [(429, b"{}"), (429, b"{}"), (429, b"{}")],
        [
            ok({"errors": [{"code": "serviceOverloaded", "message": "full"}]}),
            ok({"errors": [{"code": "serviceOverloaded", "message": "full"}]}),
            ok({"errors": [{"code": "serviceOverloaded", "message": "full"}]}),
        ],
        [(401, b"{}"), (401, b"{}"), (401, b"{}")],
    ],
    ids=["three-http-429", "overloaded-bodies", "three-http-401"],
)
def test_after_a_submit_nothing_not_run_escapes_the_poll(live_settings, steps):
    """H2: the task was accepted -- the submit answered. A poll that cannot
    finish, whatever it answers with, leaves the fate of the task unknown:
    it never comes out as a rate limit or a refusal that ran nothing. The
    categories are driven directly -- the deadline here is one the three
    failures cannot outlive, so what maps them to the deadline's unknown is
    the conversion itself, on any machine."""
    http = FakeHttp(ok(acknowledged()), *steps)
    with pytest.raises(TransportError) as ended:
        made(http, poll_deadline=10.0).infer_image(flux_request())
    assert ended.value.category == "timeout"
    # The polls were the only requests after the submit: never a second one.
    assert all(
        call["body"] == [{"taskType": "getResponse", "taskUUID": FLUX_TASK}]
        for call in http.calls[1:]
    )


# --- The rules of the profiles, before any transmission ------------------------------------


def test_a_model_that_is_not_one_of_the_two_profiles_is_refused():
    problems = image_request_problems(flux_request(model="openai:gpt-image@1"))
    assert problems == ["the model is not one of the two art profiles of this build"]


def test_a_flux_side_must_be_a_multiple_of_16_within_the_bounds():
    assert image_request_problems(flux_request(width=1024, height=2048)) == []
    assert any("width" in problem for problem in image_request_problems(flux_request(width=1000)))
    assert any("height" in problem for problem in image_request_problems(flux_request(height=112)))
    assert any("width" in problem for problem in image_request_problems(flux_request(width=2064)))


def test_flux_takes_at_most_four_references():
    reference = Image(data=png_bytes(), media_type="image/png")
    assert image_request_problems(flux_request(reference_images=(reference,) * 4)) == []
    problems = image_request_problems(flux_request(reference_images=(reference,) * 5))
    assert any("4 references" in problem for problem in problems)


def test_a_qwen_side_within_its_bounds_area_and_aspect():
    assert image_request_problems(qwen_request(width=512, height=512)) == []
    assert any("width" in problem for problem in image_request_problems(qwen_request(width=100)))
    assert any("height" in problem for problem in image_request_problems(qwen_request(height=5000)))
    # An area above the 4.19 megapixels of the profile.
    assert any(
        "area" in problem
        for problem in image_request_problems(qwen_request(width=4096, height=2048))
    )
    # An aspect wider than 8:1 (8:1 itself is the bound, and stands).
    assert image_request_problems(qwen_request(width=4096, height=512)) == []
    too_wide = qwen_request(width=4096, height=400)
    assert any("aspect" in problem for problem in image_request_problems(too_wide))


def test_qwen_takes_at_most_ten_references():
    reference = Image(data=png_bytes(), media_type="image/png")
    assert image_request_problems(qwen_request(reference_images=(reference,) * 10)) == []
    problems = image_request_problems(qwen_request(reference_images=(reference,) * 11))
    assert any("10 references" in problem for problem in problems)


def test_an_empty_prompt_and_more_than_one_result_are_refused():
    assert any(
        "prompt" in problem
        for problem in image_request_problems(flux_request(positive_prompt="  "))
    )
    assert any(
        "one result" in problem
        for problem in image_request_problems(flux_request(number_results=2))
    )


def test_a_qwen_side_that_is_not_a_whole_number_in_its_bounds_is_refused():
    """M5: the sides are read as whole numbers within the bounds of the
    profile before any arithmetic -- a zero height names a problem, never an
    error of the reading."""
    problems = image_request_problems(qwen_request(height=0))
    assert problems  # refused, and by words about the request
    assert image_request_problems(qwen_request(height=10000)) != []


def test_a_seed_is_a_whole_number_from_zero_to_the_provider_s_bound():
    assert any("seed" in problem for problem in image_request_problems(flux_request(seed=-1)))
    assert any("seed" in problem for problem in image_request_problems(flux_request(seed=True)))
    assert any("seed" in problem for problem in image_request_problems(flux_request(seed="42")))
    assert any("seed" in problem for problem in image_request_problems(flux_request(seed=2**32)))
    assert image_request_problems(flux_request(seed=0)) == []
    assert image_request_problems(flux_request(seed=2**32 - 1)) == []


def test_a_prompt_beyond_its_byte_bound_is_refused():
    """M5, ruling 8: the prompt has a byte bound."""
    assert any(
        "prompt" in problem
        for problem in image_request_problems(flux_request(positive_prompt="ink " * 3000))
    )
    assert image_request_problems(flux_request(positive_prompt="ink " * 100)) == []


def test_a_reference_that_still_carries_exif_is_refused():
    """M5, ruling 8: a reference is a stripped proxy -- a picture with no
    EXIF and no XMP. One that still carries either is refused here, so no
    metadata of a user's photo travels to the provider."""
    marked = PillowImage.new("RGB", (8, 8))
    exif = PillowImage.Exif()
    exif[0x0112] = 1  # the orientation a camera writes
    buffer = io.BytesIO()
    marked.save(buffer, "PNG", exif=exif)
    reference = Image(data=buffer.getvalue(), media_type="image/png")
    problems = image_request_problems(flux_request(reference_images=(reference,)))
    assert any("EXIF" in problem for problem in problems)


def test_a_reference_that_still_carries_xmp_is_refused():
    marked = PillowImage.new("RGB", (8, 8))
    info = PngImagePlugin.PngInfo()
    info.add_itxt("XML:com.adobe.xmp", '<x:xmpmeta xmlns:x="adobe:ns:meta/"></x:xmpmeta>')
    buffer = io.BytesIO()
    marked.save(buffer, "PNG", pnginfo=info)
    reference = Image(data=buffer.getvalue(), media_type="image/png")
    problems = image_request_problems(flux_request(reference_images=(reference,)))
    assert any("XMP" in problem for problem in problems)


def test_a_clean_reference_still_passes():
    reference = Image(data=png_bytes(), media_type="image/png")
    assert image_request_problems(flux_request(reference_images=(reference,))) == []


def test_a_reference_that_is_not_a_picture_of_an_allowed_type_is_refused():
    wrong = Image(data=b"gif-bytes", media_type="image/gif")
    problems = image_request_problems(flux_request(reference_images=(wrong,)))
    assert any("reference" in problem for problem in problems)


def test_an_invalid_request_is_refused_before_the_key_is_even_read(live_settings):
    """A request that breaks its profile's rules is refused before anything
    is built; the HTTP step would fail the test if it were asked."""
    http = FakeHttp()
    with pytest.raises(TransportError) as refused:
        made(http).infer_image(flux_request(width=1000))
    assert refused.value.category == "bad_request"
    assert http.calls == []


def test_without_a_key_the_attempt_is_refused_before_any_request(settings):
    settings.RUNWARE_API_KEY = ""
    settings.RUNWARE_BASE_URL = BASE
    http = FakeHttp()
    with pytest.raises(TransportError) as refused:
        made(http).infer_image(flux_request())
    assert refused.value.category == "refused"
    assert http.calls == []


def test_check_refuses_a_blank_key_by_name(settings):
    """M2: ``check()`` raises the named refusal -- ``ConfigError``, as its
    docstring promises -- for a blank key: a road that cannot be paid is
    refused before anything is held or written. Inside an attempt the blank
    key stays what it is, a refusal of the transport (the test above)."""
    settings.RUNWARE_API_KEY = ""
    settings.RUNWARE_BASE_URL = BASE
    with pytest.raises(
        ImproperlyConfigured,
        match="RUNWARE_API_KEY is not set: the image road has no credential",
    ):
        made(FakeHttp()).check()


def test_a_key_with_a_trailing_newline_is_trimmed_from_the_header(settings):
    """L1: the key is stripped as the base is -- a key that rides a trailing
    newline posts no CR/LF inside the Authorization header, so nothing a
    header may not carry reaches the write of the header."""
    settings.RUNWARE_API_KEY = SENTINEL + "\n"
    settings.RUNWARE_BASE_URL = BASE
    http = FakeHttp(ok({"data": [answer_of("nnnl", FLUX_TASK)]}))
    made(http).infer_image(flux_request())
    (call,) = http.calls
    header = call["headers"]["Authorization"]
    assert header == f"Bearer {SENTINEL}"
    assert "\r" not in header and "\n" not in header


def test_a_key_that_still_holds_a_control_character_is_refused_by_name(settings):
    """L1: a key that still holds a control character after the strip is the
    named refusal -- a ``ConfigError`` naming the setting, before any request
    is built. Without it the character would reach ``http.client.putheader``,
    whose ``ValueError`` text carries the whole header value."""
    settings.RUNWARE_API_KEY = "sentinel-" + "x" * 8 + "\n" + "x" * 8
    settings.RUNWARE_BASE_URL = BASE
    http = FakeHttp()
    with pytest.raises(
        ImproperlyConfigured,
        match="RUNWARE_API_KEY",
    ):
        made(http).infer_image(flux_request())
    assert http.calls == []


def test_a_value_error_of_the_step_leaves_no_cause(live_settings):
    """L1(b): every other failure of the http step is the category
    ``connection``, and the raw error -- the ``ValueError`` of
    ``http.client.putheader``, whose text carries the whole header value --
    is not kept as the cause."""
    http = FakeHttp(ValueError("a header value with " + SENTINEL))
    with pytest.raises(TransportError) as ended:
        made(http).infer_image(flux_request())
    assert ended.value.category == "connection"
    assert ended.value.__cause__ is None
    assert SENTINEL not in str(ended.value)


@pytest.mark.parametrize(
    "address",
    [
        "http://api.runware.ai/v1",
        "https://localhost/v1",
        "https://sub.localhost/v1",
        "https://127.0.0.1/v1",
        "https://[::1]/v1",
        "https://0.0.0.0/v1",
        "https://10.0.0.1/v1",
        "https://172.16.0.1/v1",
        "https://192.168.1.1/v1",
        "https://169.254.1.1/v1",
        "https://100.64.0.1/v1",
        "https://192.0.2.1/v1",
        "https://224.0.0.1/v1",
        # The spellings that pass the address rule alone (F3): a name that
        # resolves into a private range, and the integer and hex spellings of
        # the loop-back. The road posts to the host of the snapshot's
        # api_base and to no other.
        "https://127.0.0.1.nip.io/v1",
        "https://10.0.0.1.nip.io/v1",
        "https://127.1/v1",
        "https://0x7f.0.0.1/v1",
        "https://2130706433/v1",
    ],
)
def test_the_road_posts_now_but_the_documented_address(settings, address):
    """L4, the rule the process holds wherever it requests a URL: the host
    of the snapshot's api_base, and behind it only https and no localhost,
    loopback, private or reserved address -- validated before any request is
    built. The configuration cannot serve such a call."""
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = address
    http = FakeHttp(ok({"data": [answer_of("llll", FLUX_TASK)]}))
    with pytest.raises(ImproperlyConfigured):
        made(http).infer_image(flux_request())
    assert http.calls == []  # nothing was posted, to anything


def test_a_foreign_host_is_refused_before_any_request(settings, monkeypatch):
    """F3: the road posts to the host of the snapshot's api_base and to no
    other -- one comparison of hosts, no resolver, no spelling of an address
    that could pass it -- refused before any request is built, in the check
    the configuration serves and again in the step that posts."""
    settings.RUNWARE_BASE_URL = BASE

    class NoRequest:
        def open(self, request, timeout=None):
            raise AssertionError("the step must refuse before any request is built")

    monkeypatch.setattr(transport, "_opener", NoRequest())
    with pytest.raises(ImproperlyConfigured, match="api_base"):
        transport.check_image_endpoint("https://mirror.provider.invalid/v1")
    with pytest.raises(ValueError, match="api_base"):
        transport._urllib_post("https://mirror.provider.invalid/v1", {}, b"{}", 1.0)


class _SilentAnswer:
    """What the step's opener answers when a fence let a request through: a
    plain 200 with no body. The green code never asks it -- the fences
    refuse first -- so a test reaches it only when a fence opened."""

    status = 200

    def read(self, amount: int = -1) -> bytes:
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _SilentOpener:
    def open(self, request, timeout=None):
        return _SilentAnswer()


@pytest.mark.parametrize(
    "snapshot",
    [
        pytest.param("", id="the-empty-answer"),
        pytest.param("config-error", id="the-config-error"),
    ],
)
def test_the_fence_fails_closed_when_the_snapshot_names_no_api_base(
    settings, monkeypatch, snapshot
):
    """M1: the first fence fails CLOSED. When the snapshot names no
    readable ``api_base`` -- the empty answer, or the ``ConfigError`` of a
    snapshot that cannot be read -- the image road is refused by name: a
    base the address rule alone would pass (a name that resolves into a
    private range) is refused through the check the configuration serves
    and again in the step that posts. Both uses of the fences answer
    through the one fence, and nothing is posted to such a base."""
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = "https://127.0.0.1.nip.io/v1"

    def no_base():
        if snapshot == "config-error":
            raise transport.config.ConfigError("the snapshot cannot be read")
        return ""

    monkeypatch.setattr(transport.config, "api_base", no_base)
    monkeypatch.setattr(transport, "_opener", _SilentOpener())
    with pytest.raises(ImproperlyConfigured, match="snapshot names none"):
        transport.check_image_endpoint(settings.RUNWARE_BASE_URL)
    with pytest.raises(ValueError, match="snapshot names none"):
        transport._urllib_post(settings.RUNWARE_BASE_URL, {}, b"{}", 1.0)


def test_a_forbidden_snapshot_base_is_still_refused_by_the_address_fence(settings, monkeypatch):
    """M1 (c): the host fence agrees when the snapshot's own ``api_base``
    names the forbidden address itself -- and the address fence refuses it
    behind it: the one host the snapshot names is still asked the rule the
    process holds wherever it requests a URL, and no spelling of a
    forbidden address is ever posted to."""
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = "https://127.0.0.1/v1"
    monkeypatch.setattr(transport.config, "api_base", lambda: "https://127.0.0.1/v1")
    with pytest.raises(ImproperlyConfigured, match="no local, private or reserved"):
        transport.check_image_endpoint(settings.RUNWARE_BASE_URL)


def test_the_http_step_itself_refuses_an_address_of_no_public_https(settings):
    """The last defence is the step that posts: whatever a caller hands it,
    it opens no socket to a local, private or reserved address."""
    settings.RUNWARE_API_KEY = SENTINEL
    settings.RUNWARE_BASE_URL = BASE
    for address in (
        "http://api.runware.ai/v1",
        "https://127.0.0.1/v1",
        "https://169.254.169.254/v1",
    ):
        with pytest.raises(ValueError):
            transport._urllib_post(address, {}, b"{}", 1.0)


# --- The offline adapter for images --------------------------------------------------------


def test_a_fixture_answers_the_image_call_by_fingerprint_then_in_order():
    keyed = Fixture("art_edit", base64.b64encode(b"by-fingerprint").decode(), fingerprint="f" * 64)
    first = Fixture("art_scene", base64.b64encode(b"in-order-1").decode())
    second = Fixture("art_scene", base64.b64encode(b"in-order-2").decode())
    offline = FixtureTransport([first, keyed, second])

    request = flux_request(operation="art_edit", fingerprint="f" * 64)
    assert offline.infer_image(request).content == base64.b64encode(b"by-fingerprint").decode()
    # The keyed fixture answers the same request every time it is asked.
    assert offline.infer_image(request).content == base64.b64encode(b"by-fingerprint").decode()

    other = flux_request(operation="art_scene", fingerprint="0" * 64)
    assert offline.infer_image(other).content == base64.b64encode(b"in-order-1").decode()
    assert offline.infer_image(other).content == base64.b64encode(b"in-order-2").decode()
    # The queue of the operation is empty now.
    with pytest.raises(TransportError) as refused:
        offline.infer_image(flux_request(operation="art_scene", fingerprint="1" * 64))
    assert refused.value.category == "no_fixture"
