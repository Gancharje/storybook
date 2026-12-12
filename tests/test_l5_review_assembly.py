"""Whole-manuscript review admission, over synthetic evidence and scripted calls."""

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tests import handoff
from tests.test_gateway_completer import GOOD, SNAPSHOT, Scripted, a_job
from tests.test_gateway_transport import answer
from tests.test_l5_plan_prompt import HIDDEN, INJECTION, request_size
from tests.test_l5_write_prompt import frozen, output, plan, unit
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_review
from travelbook.gateway import runtime
from travelbook.gateway.budget import BudgetGuard, Caps
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import Usage
from travelbook.jobs import clock, runner
from travelbook.jobs import services as jobs


@pytest.fixture
def budget(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L5 = "deepseek:v4@flash"
    return runtime.text_budget("l5_review")


def draft(count=2):
    kept = frozen(count)
    accepted = plan(
        kept,
        unit("z_first", "asset:p0"),
        unit("a_empty", "asset:p0", empty=True),
        unit("m_last", "answer:story"),
    )
    accepted.revision = kept.revision.number
    accepted.trip_id = "trip-1"
    outputs = [
        output("z_first", "Камень 😀"),
        {"unit_ref": "unit:a_empty", "blocks": []},
        output("m_last", "The last passage.", "answer:story"),
    ]
    units = []
    for planned, written in zip(accepted.document["units"], outputs, strict=True):
        blocks = [
            {
                **block,
                **{
                    key: spec[key]
                    for key in ("type", "role", "subject_ref", "scope_ref", "word_band")
                },
            }
            for spec, block in zip(planned["texts"], written["blocks"], strict=True)
        ]
        units.append({"unit_ref": written["unit_ref"], "blocks": blocks})
    return SimpleNamespace(
        pk="manuscript-1",
        trip_id=accepted.trip_id,
        plan_id=accepted.pk,
        plan=accepted,
        version=1,
        input_hash="a" * 64,
        acceptance={"structural_status": "accepted", "units": units},
    )


def test_review_frozen_baselines(budget):
    expected = {
        "l5_review": "b07eab182c1c766fc251f04ab84bf61c0603bfc6e52de7c05472c0a38b3f65e8",
        "common": "a69d27a27f5da7b4fa61dc163d709383e579d7a0c1a3eaca98b6fa62a93bba8a",
    }
    baseline = handoff.baseline()
    for name, digest in expected.items():
        assert baseline[f"prompts/runtime/{name}.md"] == digest
        assert handoff.sha256(loader.PROMPT_DIR / f"{name}.md") == digest
        assert loader.prompt(name)[1] == digest
    assert loader.digest("l5_review") == baseline["contracts/l5_review.schema.json"]
    built = l5_review.build_prompt(draft(), budget=budget)
    assert built.system == loader.prompt("common")[0] + loader.prompt("l5_review")[0]
    assert built.prompt_version == hashlib.sha256(built.system.encode("utf-8")).hexdigest()
    assert json.loads(built.user)["output_schema"] == json.loads(
        (loader.SCHEMA_DIR / "l5_review.schema.json").read_bytes()
    )


def test_whole_review_keeps_order_and_all_selectable_evidence(budget):
    written = draft(200)
    kept = written.plan.snapshot
    before = deepcopy(written.acceptance)
    built = l5_review.build_prompt(written, budget=budget)
    data = json.loads(built.user)
    assert data["drafted_units"] == before["units"]
    assert data["global_plan"] == written.plan.document
    assert data["manifest"]["drafted_units"] == [
        {
            "unit_ref": item["unit_ref"],
            "spec_local_ids": [b["spec_local_id"] for b in item["blocks"]],
        }
        for item in before["units"]
    ]
    assert len(data["photo_descriptions"]) == 200
    assert data["photo_descriptions"][-1]["ref"] == "asset:p199"
    assert data["manifest"]["sources"] == {
        ref: entry["status"] for ref, entry in kept.source_index.items()
    }
    assert data["manifest"]["evidence"] == {"old": "diagnostic"}
    assert data["manifest"]["topic_links"] == {"relation:old": "diagnostic"}
    assert data["protected_refs"] == kept.document["protected_refs"]
    assert data["excluded_refs"] == kept.document["excluded_refs"]
    assert INJECTION in built.user and HIDDEN not in built.user
    assert written.acceptance == before
    assert built.images == ()
    assert built == l5_review.build_prompt(written, budget=budget)


@pytest.mark.parametrize("damage", ["unit", "block", "source"])
def test_review_refuses_incomplete_input(budget, damage):
    written = draft()
    if damage == "unit":
        written.acceptance["units"].pop()
    elif damage == "block":
        written.acceptance["units"][0]["blocks"].clear()
    else:
        written.plan.snapshot.document["photo_descriptions"].pop()
    with pytest.raises(ApiError) as caught:
        l5_review.build_prompt(written, budget=budget)
    assert caught.value.code == "conflict"


def test_review_identity_pins_manuscript_plan_snapshot_and_execution(budget):
    written = draft()
    built = l5_review.build_prompt(written, budget=budget)
    pin = json.loads(built.user)["request_identity"]
    assert pin == l5_review.identity_of(written, budget=budget)
    assert pin["manuscript_id"] == str(written.pk)
    assert pin["manuscript_version"] == written.version
    assert pin["plan_id"] == str(written.plan.pk)
    assert pin["snapshot_id"] == str(written.plan.snapshot.pk)
    assert pin["snapshot_digest"] == written.plan.snapshot.digest
    assert pin["corpus_generation"] == written.plan.snapshot.corpus_generation
    assert pin["revision"] == written.plan.revision
    assert pin["model_id"] == budget.model
    assert pin["config_version"] == budget.config_version
    assert pin["prompt_version"] == built.prompt_version
    assert pin["schema_digest"] == loader.digest("l5_review")
    assert pin["output_tokens"] == budget.output_tokens

    def fingerprint(prompt):
        return runtime.request_fingerprint(
            prompt, schema="l5_review", response_format=l5_review.REQUEST_FORMAT
        )

    original = fingerprint(built)
    for field, value in (("pk", "manuscript-2"), ("version", 2), ("input_hash", "b" * 64)):
        changed = deepcopy(written)
        setattr(changed, field, value)
        assert fingerprint(l5_review.build_prompt(changed, budget=budget)) != original
    written.acceptance["units"][0]["blocks"][0]["text"] += " Changed."
    assert fingerprint(l5_review.build_prompt(written, budget=budget)) != original
    tighter = replace(built, text_budget=replace(budget, context_tokens=900000))
    assert fingerprint(tighter) == original


@pytest.mark.django_db
def test_review_complete_budget_preflight_and_gateway_mandatory_admission(budget):
    written = draft()
    built = l5_review.build_prompt(written, budget=budget)
    required = request_size(built, format_=l5_review.REQUEST_FORMAT)
    exact = replace(budget, context_tokens=required)
    assert l5_review.build_prompt(written, budget=exact).user == built.user
    with pytest.raises(ApiError) as caught:
        l5_review.build_prompt(written, budget=replace(exact, context_tokens=required - 1))
    assert caught.value.code == "no_fit"
    script = Scripted(answer(GOOD))
    complete = make_completer(transport=script)
    with l5_review.request_frame():
        for limits in (None, replace(exact, context_tokens=required - 1)):
            with pytest.raises(ApiError) as caught:
                complete(replace(built, text_budget=limits), trip=None, schema="l5_review")
            assert caught.value.code == "no_fit"
    assert not script.requests and not ModelCall.objects.exists()


def guard():
    return BudgetGuard(
        caps=Caps(
            project_usd=Decimal("1.00"),
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )


@pytest.mark.django_db(transaction=True)
def test_review_post_reservation_fence_rolls_back(budget, trip, monkeypatch):
    job = runner.claim(a_job(trip).pk, "reviewer")
    assert job is not None
    built = l5_review.build_prompt(draft(), budget=budget)
    script = Scripted(answer(GOOD))
    reserve = BudgetGuard.reserve

    def expire(self, call):
        reserve(self, call)
        expired = job.lease_expires_at + timedelta(seconds=1)
        monkeypatch.setattr(clock, "now", lambda: expired)

    monkeypatch.setattr(BudgetGuard, "reserve", expire)

    def still_held(acquisition):
        with jobs.lease_fence(acquisition):
            pass

    with l5_review.request_frame(), pytest.raises(ApiError):
        make_completer(transport=script, guard=guard())(
            built, trip=trip, job=job, schema="l5_review", still_held=still_held
        )
    assert not script.requests and not ModelCall.objects.exists()
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()


@pytest.mark.django_db
def test_review_digest_history_and_accepted_retry_refusal(budget, trip, monkeypatch):
    job = a_job(trip)
    built = l5_review.build_prompt(draft(), budget=budget)
    script = Scripted(answer("not JSON"), answer(GOOD, usage=Usage(100, 20)))
    complete = make_completer(transport=script, guard=guard())
    with l5_review.request_frame():
        result = complete(built, trip=trip, job=job, schema="l5_review")
        digest = runtime.response_digest(result.data)
        first, second = ModelCall.objects.order_by("attempt")
        assert not first.response_digest
        assert second.response_digest == digest
        assert first.request_fingerprint == second.request_fingerprint
        with pytest.raises(ApiError) as duplicate:
            complete(built, trip=trip, job=job, schema="l5_review")
        assert duplicate.value.code == "result_accepted"
        assert len(script.requests) == 2
        monkeypatch.setattr(
            runtime, "text_budget", lambda operation: replace(budget, context_tokens=1)
        )

        def verify(response_hash):
            runtime.require_successful_calls(
                job.pk,
                built,
                schema="l5_review",
                model_call_ids=[str(result.model_call_id)],
                response_hash=response_hash,
                historical=True,
            )

        verify(digest)
        with pytest.raises(ApiError) as substituted:
            verify(runtime.response_digest({"issues": [], "summary": "Substituted."}))
        assert substituted.value.code == "invalid_response_digest"
