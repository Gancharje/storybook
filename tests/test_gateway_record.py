"""The record of a model call (PR-06): its columns, what its constraints
refuse, and that it leaves only with its job -- and so with its trip."""

from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.db.models import CharField, JSONField, TextField
from django.utils import timezone

from travelbook.gateway import runtime
from travelbook.gateway.models import ErrorCategory, ModelCall, Status
from travelbook.gateway.transport import CATEGORIES
from travelbook.jobs.models import Job

# The columns the contract of PR-06 names, with later explicit additions.
THE_COLUMNS = {
    "id",
    "job",
    "operation",
    "attempt",
    "model",
    "request_fingerprint",
    "prompt_version",
    "config_version",
    "status",
    "input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "input_bound",
    "output_bound",
    "price_snapshot",
    "estimated_cost_usd",
    "actual_cost_usd",
    "provider_cost_usd",
    "cost_source",
    "duration_ms",
    "provider_request_id",
    "error_category",
    "created_at",
    "started_at",
    "finished_at",
    # PR-07: the stage of development, and when the budget reserved and settled.
    "stage",
    "reserved_at",
    "settled_at",
    # PR-16: a hash of the accepted JSON response, never the response itself.
    "response_digest",
    "photo_identity",
    "repair_until",
}

# What may hold text: fixed vocabularies, ids, digests, versions -- and one
# JSON object of prices. Nothing here can hold a prompt, an answer, an image
# or a key.
TEXT_COLUMNS = {
    "operation",
    "model",
    "request_fingerprint",
    "prompt_version",
    "config_version",
    "status",
    "stage",
    "provider_request_id",
    "error_category",
    "cost_source",
    "price_snapshot",
    "response_digest",
    "photo_identity",
}


def fields():
    """A row that violates no constraint, as ``ModelCall.objects.create`` takes it."""
    return {
        "operation": "l5_review",
        "attempt": 1,
        "model": "deepseek:v4@flash",
        "request_fingerprint": "a" * 64,
        "prompt_version": "b" * 64,
        "config_version": "1.1-candidate-synthetic",
        "price_snapshot": {"version": "1.1-candidate-synthetic"},
        "estimated_cost_usd": Decimal("0.00000001"),
    }


def refused(**changes):
    """``ModelCall.objects.create`` refuses these fields with ``IntegrityError``."""
    with pytest.raises(IntegrityError), transaction.atomic():
        ModelCall.objects.create(**{**fields(), **changes})


@pytest.mark.django_db
def test_the_record_has_exactly_the_agreed_columns():
    assert {field.name for field in ModelCall._meta.get_fields()} == THE_COLUMNS
    key = ModelCall._meta.get_field("job")
    assert key.related_model is Job and key.null is True
    assert key.remote_field.on_delete.__name__ == "CASCADE"


@pytest.mark.django_db
def test_no_column_can_hold_a_prompt_an_answer_an_image_or_a_key():
    for field in ModelCall._meta.get_fields():
        if isinstance(field, CharField | TextField | JSONField):
            assert field.name in TEXT_COLUMNS, field.name
    # The key is not a column at all, and nothing is named after content.
    names = " ".join(THE_COLUMNS)
    for word in (
        "key",
        "secret",
        "prompt_text",
        "system",
        "user",
        "content",
        "answer",
        "image",
        "header",
        "body",
    ):
        assert word not in names, word


@pytest.mark.django_db
def test_the_states_a_row_may_have():
    prepared = ModelCall.objects.create(**fields())
    assert (prepared.status, prepared.attempt, prepared.error_category) == ("prepared", 1, "")
    assert prepared.actual_cost_usd is None and prepared.started_at is None

    succeeded = ModelCall.objects.create(
        **fields(),
        status=Status.SUCCEEDED,
        input_tokens=10,
        output_tokens=5,
        reasoning_tokens=2,
        actual_cost_usd=Decimal("0.00000002"),
    )
    assert succeeded.error_category == ""
    assert succeeded.response_digest == ""

    # PR-16: only a canonical digest of a successful response may be stored.
    bound = ModelCall.objects.create(
        **{**fields(), "operation": "l5_plan"},
        status=Status.SUCCEEDED,
        response_digest="d" * 64,
    )
    assert bound.response_digest == "d" * 64

    failed = ModelCall.objects.create(
        **fields(), status=Status.FAILED, error_category=ErrorCategory.REFUSED, actual_cost_usd=0
    )
    unknown = ModelCall.objects.create(
        **fields(), status=Status.UNKNOWN, error_category=ErrorCategory.TIMEOUT
    )
    assert failed.actual_cost_usd == 0 and unknown.actual_cost_usd is None
    assert unknown.estimated_cost_usd == Decimal("0.00000001")  # kept as what the budget counts

    # Both figures of cost, with where the actual one comes from (ruling F).
    priced = ModelCall.objects.create(
        **fields(),
        status=Status.SUCCEEDED,
        actual_cost_usd=Decimal("0.00080000"),
        provider_cost_usd=Decimal("9"),
        cost_source="usage",
    )
    assert priced.cost_source == "usage" and priced.provider_cost_usd == Decimal("9")
    stated = ModelCall.objects.create(
        **fields(),
        status=Status.SUCCEEDED,
        actual_cost_usd=Decimal("0.00012345"),
        provider_cost_usd=Decimal("0.00012345"),
        cost_source="provider",
    )
    assert stated.cost_source == "provider"


@pytest.mark.parametrize(
    ("constraint", "changes"),
    [
        ("gateway_call_attempt", {"attempt": 0}),
        ("gateway_call_cost", {"estimated_cost_usd": Decimal("-0.00000001")}),
        (
            "gateway_call_cost",
            {"status": "failed", "error_category": "timeout", "actual_cost_usd": Decimal("-1")},
        ),
        # The figure the provider stated is bounded like the rest.
        ("gateway_call_cost", {"provider_cost_usd": Decimal("-0.00000001")}),
        # Where an actual cost comes from, of a fixed vocabulary.
        ("gateway_call_cost_source", {"cost_source": "guessed"}),
        ("gateway_call_cost_source", {"cost_source": "computed"}),
        # No error category with a succeeded attempt, and none with a prepared one.
        ("gateway_call_error", {"status": "succeeded", "error_category": "timeout"}),
        ("gateway_call_error", {"error_category": "timeout"}),
        # An attempt that gave no accepted answer keeps a category.
        ("gateway_call_error", {"status": "failed", "error_category": ""}),
        ("gateway_call_error", {"status": "unknown", "error_category": ""}),
        # A call of unknown fate has no actual cost; a prepared one has neither.
        (
            "gateway_call_actual_cost",
            {"status": "unknown", "error_category": "timeout", "actual_cost_usd": Decimal("0.1")},
        ),
        ("gateway_call_actual_cost", {"actual_cost_usd": Decimal("0")}),
        ("gateway_call_fingerprint", {"request_fingerprint": "not-a-digest"}),
        ("gateway_response_digest", {"response_digest": "d" * 64}),
        (
            "gateway_response_digest",
            {"status": "succeeded", "response_digest": "not-a-digest"},
        ),
        (
            "gateway_response_digest",
            {"status": "succeeded", "response_digest": "D" * 64},
        ),
        (
            "gateway_response_digest",
            {
                "status": "failed",
                "error_category": "invalid_output",
                "response_digest": "d" * 64,
            },
        ),
        ("gateway_call_prices", {"price_snapshot": []}),
        ("gateway_call_named", {"model": ""}),
        ("gateway_call_named", {"operation": ""}),
    ],
)
@pytest.mark.django_db
def test_what_the_constraints_refuse(constraint, changes):
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        ModelCall.objects.create(**{**fields(), **changes})
    assert constraint in str(caught.value)


@pytest.mark.parametrize("column", ["input_tokens", "output_tokens", "reasoning_tokens"])
@pytest.mark.django_db
def test_no_negative_token_count(column):
    refused(**{column: -1})
    row = ModelCall.objects.create(**fields(), **{column: 0})
    assert getattr(row, column) == 0


@pytest.mark.django_db
def test_a_row_that_exists_is_changed_field_by_field():
    row = ModelCall.objects.create(**fields())
    with pytest.raises(RuntimeError, match="update_fields"):
        row.status = Status.SUCCEEDED
        row.save()
    ModelCall.objects.filter(pk=row.pk).update(status=Status.SUCCEEDED)
    assert ModelCall.objects.get(pk=row.pk).status == "succeeded"


@pytest.mark.django_db
def test_a_record_leaves_with_its_job_and_its_trip(trip):
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=1,
    )
    of_the_job = ModelCall.objects.create(**fields(), job=job)
    of_no_job = ModelCall.objects.create(**fields())
    assert ModelCall.objects.count() == 2

    trip.delete()

    assert not Job.objects.filter(pk=job.pk).exists()
    assert not ModelCall.objects.filter(pk=of_the_job.pk).exists()
    # A record without a job is kept: nothing deletes it on its own.
    assert ModelCall.objects.filter(pk=of_no_job.pk).exists()


@pytest.mark.django_db
def test_a_record_leaves_with_its_job_alone(trip):
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l2",
        input_hash="0" * 64,
        max_attempts=1,
    )
    kept = ModelCall.objects.create(**fields())
    gone = ModelCall.objects.create(**fields(), job=job)
    Job.objects.filter(pk=job.pk).delete()
    assert not ModelCall.objects.filter(pk=gone.pk).exists()
    assert ModelCall.objects.filter(pk=kept.pk).exists()
    assert trip.__class__.objects.filter(pk=trip.pk).exists()


def test_every_transport_category_is_a_category_of_the_record():
    # A transport raises only categories the record can keep, so that a
    # failure is always written where the budget and the person read it.
    assert set(CATEGORIES) <= set(ErrorCategory.values)
    assert {"invalid_output", "budget", "internal"} <= set(ErrorCategory.values)


def test_unknown_fate_and_nothing_run_are_kept_apart():
    """A 503 says the provider never ran the request: failed, nothing owed,
    and it may be asked again. Every other 5xx and an unreadable answer are
    of unknown fate: the estimate stays charged and nothing is retried."""
    from travelbook.gateway.models import UNKNOWN_FATE
    from travelbook.gateway.transport import NOT_RUN

    assert set(CATEGORIES) <= UNKNOWN_FATE | NOT_RUN
    assert UNKNOWN_FATE.isdisjoint(NOT_RUN)
    assert ErrorCategory.OVERLOADED in NOT_RUN and ErrorCategory.OVERLOADED not in UNKNOWN_FATE
    assert {ErrorCategory.SERVER_ERROR, ErrorCategory.PROTOCOL} <= UNKNOWN_FATE
    assert {ErrorCategory.RATE_LIMITED, ErrorCategory.REFUSED, ErrorCategory.NO_FIXTURE} <= NOT_RUN


@pytest.mark.django_db
def test_photo_identity_is_a_digest_only_for_a_job_scoped_l1_attempt():
    refused(photo_identity="a" * 64)
    refused(operation="l1", photo_identity="not-a-digest")


@pytest.mark.django_db
def test_photo_prepared_reservation_is_unique_across_jobs(trip):
    first = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="1" * 64,
        max_attempts=1,
    )
    second = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="2" * 64,
        max_attempts=1,
    )
    values = fields() | {"operation": "l1", "photo_identity": "a" * 64}
    row = ModelCall.objects.create(**values, job=first)
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        ModelCall.objects.create(**values, job=second)
    assert caught.value.__cause__.diag.constraint_name == "gateway_photo_one_prepared"
    ModelCall.objects.filter(pk=row.pk).update(status="failed", error_category="overloaded")
    assert ModelCall.objects.create(**values, job=second).pk


def test_photo_identity_binds_trip_upload_and_original_not_versions():
    trip, asset = uuid4(), uuid4()
    digest = runtime.photo_identity(trip, f"asset:{asset}", "a" * 64)
    assert digest == runtime.photo_identity(trip, f"asset:{asset.hex.upper()}", "a" * 64)
    assert digest != runtime.photo_identity(uuid4(), f"asset:{asset}", "a" * 64)
    assert digest != runtime.photo_identity(trip, f"asset:{uuid4()}", "a" * 64)
    assert digest != runtime.photo_identity(trip, f"asset:{asset}", "b" * 64)


@pytest.mark.django_db
def test_pending_photo_repair_retains_database_admission_slot(trip):
    first = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="1" * 64,
        max_attempts=1,
    )
    second = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="2" * 64,
        max_attempts=1,
    )
    values = fields() | {"operation": "l1", "photo_identity": "a" * 64}
    row = ModelCall.objects.create(**values, job=first)
    now = timezone.now()
    ModelCall.objects.filter(pk=row.pk).update(
        status="failed",
        error_category="invalid_output",
        started_at=now,
        finished_at=now,
        repair_until=now,
    )
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        ModelCall.objects.create(**values, job=second)
    assert caught.value.__cause__.diag.constraint_name == "gateway_photo_one_prepared"
    ModelCall.objects.filter(pk=row.pk).update(repair_until=None)
    assert ModelCall.objects.create(**values, job=second).pk
