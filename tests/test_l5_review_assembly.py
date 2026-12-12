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
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import PROVENANCE
from tests.test_editorial_corpus import expected_refs, selectable_document_refs
from tests.test_editorial_corrections import apply, flag, original_answer, ref
from tests.test_gateway_completer import GOOD, SNAPSHOT, Scripted, a_job
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_manuscript import checkpointed
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_l5_plan_prompt import HIDDEN, INJECTION, request_size
from tests.test_l5_write_prompt import frozen, output, plan, unit
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_review, manuscripts, plans, snapshot
from travelbook.gateway import runtime
from travelbook.gateway.budget import BudgetGuard, Caps
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import Usage
from travelbook.jobs import clock, runner
from travelbook.jobs import services as jobs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Evidence, Relation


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
def test_review_complete_budget_preflight_and_gateway_mandatory_admission(budget, trip):
    written = draft()
    built = l5_review.build_prompt(written, budget=budget)
    required = request_size(built, format_=l5_review.REQUEST_FORMAT)
    exact = replace(budget, context_tokens=required)
    assert l5_review.build_prompt(written, budget=exact).user == built.user
    with pytest.raises(ApiError) as caught:
        l5_review.build_prompt(written, budget=replace(exact, context_tokens=required - 1))
    assert caught.value.code == "no_fit"
    script = Scripted(answer(GOOD))
    job = a_job(trip)
    complete = make_completer(transport=script, guard=guard())
    with l5_review.request_frame():
        for limits in (None, replace(exact, context_tokens=required - 1)):
            with pytest.raises(ApiError) as caught:
                complete(
                    replace(built, text_budget=limits), trip=trip, job=job, schema="l5_review"
                )
            assert caught.value.code == "no_fit"
    assert not script.requests and not ModelCall.objects.exists()
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()
    assert not BudgetLedger.objects.filter(reserved_usd__gt=0).exists()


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
    injected = []
    checked = []

    def expire(self, call):
        reserve(self, call)
        call.refresh_from_db()
        assert call.reserved_at is not None
        assert BudgetLedger.objects.get().paid_attempts == 1
        assert BudgetLedger.objects.get().reserved_usd > 0
        expired = job.lease_expires_at + timedelta(seconds=1)
        monkeypatch.setattr(clock, "now", lambda: expired)
        injected.append(expired)

    monkeypatch.setattr(BudgetGuard, "reserve", expire)

    def still_held(acquisition):
        checked.append(acquisition.pk)
        with jobs.lease_fence(acquisition):
            pass

    with l5_review.request_frame(), pytest.raises(ApiError) as caught:
        make_completer(transport=script, guard=guard())(
            built, trip=trip, job=job, schema="l5_review", still_held=still_held
        )
    assert injected == [job.lease_expires_at + timedelta(seconds=1)]
    assert checked == [job.pk, job.pk]
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.message == jobs.LOST_MESSAGE
    assert caught.value.details == {"job_id": str(job.pk)}
    assert not script.requests and not ModelCall.objects.exists()
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()
    assert not BudgetLedger.objects.filter(reserved_usd__gt=0).exists()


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


def canonical_digest(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def test_review_content_digests_are_canonical_and_sensitive(budget):
    written = draft()

    def pins():
        return l5_review.identity_of(written, budget=budget)

    def expected():
        return (
            canonical_digest({"units": written.acceptance["units"]}),
            canonical_digest(written.plan.document),
        )

    def digests():
        identity = pins()
        actual = identity["manuscript_digest"], identity["plan_digest"]
        assert actual == expected()
        return actual

    original = digests()
    written.acceptance["units"][0]["blocks"][0]["text"] += " Another sentence."
    prose = digests()
    assert prose[0] != original[0] and prose[1] == original[1]
    written.plan.document["concept"] += " A different intent."
    changed_plan = digests()
    assert changed_plan[0] == prose[0] and changed_plan[1] != prose[1]
    before = pins()
    written.version += 1
    written.input_hash = "b" * 64
    written.plan.input_hash = "c" * 64
    assert digests() == changed_plan
    assert pins() != before
    # Insertion order of JSON object keys is not content.
    written.plan.document = dict(reversed(list(written.plan.document.items())))
    assert digests() == changed_plan


def material_rows(document):
    for photo in document["photo_descriptions"]:
        yield photo
        yield photo["analysis"]
        yield from photo["observations"]
        yield from photo["objects"]
    for section in ("topics", "raw_answers", "memories", "claims", "available_component_requests"):
        yield from (row for row in document[section] if row.get("selectable", True))


@pytest.mark.django_db(transaction=True)
@runs_the_handler
def test_review_assembly_from_persisted_manuscript(prepared, book, budget):
    trip, _, document = prepared
    document = deepcopy(document)
    story, photo = document["units"]
    answer_ref = story["texts"][0]["source_refs"][0]
    memory_ref = story["scope_ref"]
    claim = knowledge.record_claim(
        trip,
        subject_ref="funnel:trip_context",
        scope_ref="funnel:trip_context",
        predicate="waiting",
        value="Waiting.",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    hidden = original_answer(trip, HIDDEN)
    hidden_ref = ref("answer", hidden)
    apply(trip, flag(trip, hidden_ref, "exclude", True))
    apply(trip, flag(trip, answer_ref, "protect", True))
    left, right = book.topics
    link = Relation.objects.create(
        trip=trip,
        revision=left.revision,
        grouping=left.grouping,
        kind="shared_subject",
        left_ref=ref("topic", left),
        right_ref=ref("topic", right),
        source_refs=[book.uploads[1]],
        description="A synthetic shared subject.",
    )
    kept = snapshot.materialize(trip)
    plan_job, identity, _ = ready((trip, kept, document))
    accepted = plans.apply_checkpoint(plan_job, identity)
    write_job, write_identity, _ = checkpointed((trip, kept, accepted))
    written = manuscripts.publish(write_job, write_identity)
    assert manuscripts.current(trip).pk == written.pk

    # Compare against persisted rows, not a second run of prompt assembly.
    models = (type(kept), type(accepted), type(written))
    records = (kept, accepted, written)

    def stored():
        return [
            model.objects.values().get(pk=record.pk)
            for model, record in zip(models, records, strict=True)
        ]

    before = stored()
    blocks = list(written.blocks.values())
    calls = list(ModelCall.objects.order_by("pk").values())
    source_ids = expected_refs(trip)
    material = {
        row["ref"]: row
        for row in material_rows(kept.document)
        if kept.source_index[row["ref"]]["status"] == "material"
    }
    assert {answer_ref, memory_ref, ref("claim", claim)} <= material.keys()
    assert {ref("topic", left), ref("topic", right)} <= material.keys()
    assert set(photo["visual_request_refs"]) <= material.keys()
    assert answer_ref in kept.document["protected_refs"]
    assert hidden_ref not in material
    evidence = {
        (row["ref"], edge["evidence_id"], edge["source_ref"])
        for row in material.values()
        for edge in row.get("evidence", [])
    }
    story_edges = Evidence.objects.filter(trip=trip, target_ref=memory_ref)
    assert story_edges.exists()
    assert {
        (edge.target_ref, str(edge.pk), edge.source_ref) for edge in story_edges
    } <= evidence
    links = {row["ref"]: row for row in kept.document["topic_links"]}
    assert ref("relation", link) in links

    built = l5_review.build_prompt(written, budget=budget)
    data = json.loads(built.user)
    assert selectable_document_refs(data) == set(material)
    assert set(data["manifest"]["sources"]) == source_ids
    assert {
        key for key, status in data["manifest"]["sources"].items() if status == "material"
    } == set(material)
    supplied = {row["ref"]: row for row in material_rows(data)}
    assert set(supplied) == set(material)
    # Photo containers may omit diagnostic children; compare their own
    # description and all material child rows independently.
    for ident, expected in material.items():
        actual = supplied[ident]
        if ident.startswith("asset:"):
            nested = {"analysis", "observations", "objects"}
            actual = {key: value for key, value in actual.items() if key not in nested}
            expected = {key: value for key, value in expected.items() if key not in nested}
        assert actual == expected
    assert {
        (row["ref"], edge["evidence_id"], edge["source_ref"])
        for row in supplied.values()
        for edge in row.get("evidence", [])
    } == evidence
    assert {
        key for key, status in data["manifest"]["evidence"].items() if status == "material"
    } == {ident for _, ident, _ in evidence}
    assert {row["ref"]: row for row in data["topic_links"]} == links
    assert {
        key for key, status in data["manifest"]["topic_links"].items() if status == "material"
    } == set(links)
    assert data["protected_refs"] == kept.document["protected_refs"]
    assert data["excluded_refs"] == kept.document["excluded_refs"]
    assert data["manifest"]["sources"][hidden_ref] == "diagnostic"
    assert HIDDEN not in built.user
    assert supplied[answer_ref]["original_text"] == "A synthetic recollection of waiting."
    assert data["global_plan"] == accepted.document
    assert data["drafted_units"] == [
        {"unit_ref": item["unit_ref"], "blocks": item["blocks"]}
        for item in written.acceptance["units"]
    ]
    assert [row["unit_ref"] for row in data["drafted_units"]] == ["unit:z_story", "unit:a_photo"]
    assert stored() == before
    assert list(written.blocks.values()) == blocks
    assert list(ModelCall.objects.order_by("pk").values()) == calls
