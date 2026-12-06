"""The offline adapter is explicit; all other application paths fail closed."""

from decimal import Decimal

import pytest

from tests.handoff import example
from travelbook.contracts.problems import Problem
from travelbook.gateway import complete
from travelbook.gateway.model_policy import candidate
from travelbook.gateway.models import ModelCall
from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import FixtureCompleter
from travelbook.jobs.interface import JobFailure


def test_prompt_version_and_input_hash():
    first = build_prompt("l2", {"language": "ru", "photos": []})
    again = build_prompt("l2", {"photos": [], "language": "ru"})
    other = build_prompt("l2", {"language": "en", "photos": []})
    assert len(first.prompt_version) == 64
    assert "Output JSON schema:" in first.system
    assert first.prompt_version == other.prompt_version
    assert input_digest(first) == input_digest(again)
    assert input_digest(first) != input_digest(other)
    assert first.user != other.user


def test_candidate_never_promoted_by_configuration():
    vision = candidate("l1", output_limit=1024)
    text = candidate("l5_plan", output_limit=4096)
    assert vision.route.model == "google:gemma@4-31b"
    assert text.route.model == "deepseek:v4@flash"
    assert vision.input_price == Decimal("0.102")
    assert vision.snapshot_hash == text.snapshot_hash
    assert not vision.route.verified and not text.route.verified
    with pytest.raises(ValueError):
        candidate("l1", output_limit=1000, model=text.route.model)
    with pytest.raises(ValueError):
        candidate("l2", output_limit=1000, model="openai:gpt-oss@120b")


@pytest.mark.django_db
def test_offline_fixture_records_zero_network_and_cost(trip, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline adapter must not construct an HTTP client.")

    monkeypatch.setattr("travelbook.gateway.transport.make_client", forbidden)
    fixture = example("l2")
    request = build_prompt("l2", {"private": "do not log"}, selector="fixture")
    adapter = FixtureCompleter(trip.pk, {("l2", "fixture"): fixture})
    result = adapter(request, trip=trip, schema="l2")
    assert result.data == fixture
    assert result.cost_usd == Decimal("0")
    row = ModelCall.objects.get(pk=result.model_call_id)
    assert (row.mode, row.model, row.status) == ("offline", "synthetic-fixture", "accepted")
    assert row.usage == {} and row.provider_id == ""
    assert row.input_hash == input_digest(request)
    assert row.cost_usd == Decimal("0")
    assert "do not log" not in str(row.__dict__)


@pytest.mark.django_db
def test_missing_invalid_or_rejected_fixture_cannot_fallback(trip):
    adapter = FixtureCompleter(trip.pk, {("l2", "fixture"): example("l2")})
    request = build_prompt("l2", {}, selector="fixture")
    with pytest.raises(JobFailure, match="invalid_contract"):
        adapter(
            request,
            trip=trip,
            schema="l2",
            validate=lambda _: [Problem("$", "bad", "semantic rejection")],
        )
    with pytest.raises(JobFailure, match="invalid_contract"):
        adapter(build_prompt("l2", {}), trip=trip, schema="l2")
    assert set(ModelCall.objects.values_list("error_code", flat=True)) == {
        "semantic_violation",
        "missing_fixture",
    }
    assert not ModelCall.objects.filter(status="accepted").exists()


@pytest.mark.django_db
def test_live_and_default_offline_entrypoints_are_closed(trip, settings):
    request = build_prompt("l2", {})
    with pytest.raises(JobFailure, match="missing_handler"):
        complete(request, trip=trip, schema="l2")
    settings.LLM_MODE = "live"
    with pytest.raises(JobFailure, match="budget_paused") as failure:
        complete(request, trip=trip, schema="l2")
    assert failure.value.paused
    with pytest.raises(JobFailure, match="invalid_contract"):
        FixtureCompleter(trip.pk, {})(request, trip=trip, schema="l2")
    assert ModelCall.objects.count() == 0
