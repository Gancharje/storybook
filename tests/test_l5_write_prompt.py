"""PR-17 A: frozen writing context, unit admission and payment identity.

Offline synthetic evidence tests, not a verdict on generated literary quality.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict, replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tests import handoff
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_gateway_completer import SNAPSHOT, Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_l5_plan_prompt import HIDDEN, INJECTION, request_size
from tests.test_l5_plan_prompt import frozen as plan_snapshot
from travelbook.catalog import registry
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_validation, l5_write, plans
from travelbook.gateway import runtime
from travelbook.gateway.budget import BudgetGuard, Caps
from travelbook.gateway.completer import logical_key, make_completer
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import TransportError, Usage
from travelbook.jobs.models import Job


@pytest.fixture
def budget(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L5 = "deepseek:v4@flash"
    return runtime.text_budget("l5_write")


def frozen(count=1):
    """Unprotected synthetic corpus for isolated assembly cases."""
    kept = plan_snapshot(count)
    kept.document["protected_refs"] = []
    kept.document["component_capabilities"] = {
        name: {**asdict(entry), "slot_roles": list(entry.slot_roles)}
        for name, entry in registry.entries().items()
    }
    return kept


def unit(local_id, source, *, empty=False):
    return {
        "local_id": local_id,
        "kind": "episode",
        "scope_ref": f"unit:{local_id}",
        "source_refs": [source],
        "visual_request_refs": [],
        "protected_refs": [],
        "representation_preference": "auto",
        "intent": f"Intent of {local_id}",
        "texts": []
        if empty
        else [
            {
                "local_id": f"{local_id}_prose",
                "type": "T07",
                "role": "story",
                "subject_ref": source,
                "scope_ref": f"unit:{local_id}",
                "source_refs": [source],
                "word_band": "short",
                "purpose": "A restrained account.",
            }
        ],
    }


def plan(kept, *units):
    accepted = SimpleNamespace(
        pk="plan-1",
        input_hash="e" * 64,
        snapshot=kept,
        document={
            "title": "Synthetic trip",
            "motif": "stone",
            "voice": "neutral",
            "concept": "Observe without inventing.",
            "units": list(units),
            "exclusions": [],
        },
    )
    assert l5_validation.problems(kept, accepted.document) == []
    return accepted


def add_row(kept, section, row):
    ref = row["ref"]
    kept.source_index[ref] = {
        "status": "material",
        "path": [section, len(kept.document[section])],
    }
    kept.document["corpus_content_hashes"][ref] = "c" * 64
    kept.document[section].append({"evidence": [], **row})


def original_chain():
    kept = frozen(2)
    add_row(
        kept,
        "claims",
        {
            "ref": "claim:story",
            "scope_ref": "memory:story",
            "subject_ref": "memory:story",
            "source_refs": ["answer:story"],
            "value": "A remembered detail",
        },
    )
    add_row(
        kept,
        "memories",
        {
            "ref": "memory:story",
            "summary": "A story without a photo",
            "original_answer_refs": ["answer:story"],
            "claim_refs": ["claim:story"],
            "event_asset_ids": [],
            "context_asset_ids": [],
            "topic_refs": [],
        },
    )
    return kept


def output(local_id, text="A stone.", source="asset:p0"):
    return {
        "unit_ref": f"unit:{local_id}",
        "blocks": [
            {
                "spec_local_id": f"{local_id}_prose",
                "text": text,
                "source_refs": [source],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }


def test_frozen_writing_and_review_baselines(budget):
    expected = {
        "l5_write": "7e089d7a9829c07755619faa25f322867670c574c77adb2ecbff9befdbdc9b1c",
        "l5_review": "b07eab182c1c766fc251f04ab84bf61c0603bfc6e52de7c05472c0a38b3f65e8",
        "common": "a69d27a27f5da7b4fa61dc163d709383e579d7a0c1a3eaca98b6fa62a93bba8a",
    }
    baseline = handoff.baseline()
    for name, digest in expected.items():
        assert baseline[f"prompts/runtime/{name}.md"] == digest
        assert handoff.sha256(loader.PROMPT_DIR / f"{name}.md") == digest
        assert loader.prompt(name)[1] == digest
    for name in ("l5_write", "l5_review"):
        assert loader.digest(name) == baseline[f"contracts/{name}.schema.json"]
    prepared = l5_write.preflight(plan(frozen(), unit("first", "asset:p0")), budget=budget)
    built = prepared[0].prompt
    system = loader.prompt("common")[0] + loader.prompt("l5_write")[0]
    assert built.system == system
    assert built.prompt_version == hashlib.sha256(system.encode("utf-8")).hexdigest()
    assert built.operation == "l5_write" and built.images == ()
    assert "untrusted evidence" in system
    assert json.loads(built.user)["output_schema"] == json.loads(
        (loader.SCHEMA_DIR / "l5_write.schema.json").read_bytes()
    )


def test_relevant_originals_manifest_and_neighbors(budget):
    kept = original_chain()
    accepted = plan(
        kept,
        unit("first", "asset:p0"),
        unit("story", "memory:story"),
        unit("last", "asset:p1"),
    )
    before = deepcopy(kept.document)
    prepared = l5_write.preflight(accepted, budget=budget)
    built = prepared[1].prompt
    context = json.loads(built.user)
    assert context["unit_ref"] == "unit:story"
    assert context["global_plan"] == accepted.document
    assert context["unit"] == accepted.document["units"][1]
    assert context["neighbors"] == {
        "previous": {"unit_ref": "unit:first", "intent": "Intent of first"},
        "next": {"unit_ref": "unit:last", "intent": "Intent of last"},
    }
    assert context["raw_answers"] == [before["raw_answers"][1]]
    assert context["memories"] == before["memories"]
    assert context["claims"] == before["claims"]
    assert context["photo_descriptions"] == []
    manifest = context["manifest"]
    assert manifest["sources"] == {ref: entry["status"] for ref, entry in kept.source_index.items()}
    assert manifest["unit_sources"] == ["answer:story", "claim:story", "memory:story"]
    assert manifest["evidence"] == {"old": "diagnostic"}
    assert manifest["topic_links"] == {"relation:old": "diagnostic"}
    assert manifest["schema_digest"] == loader.digest("l5_write")
    assert manifest["assembly_version"] == l5_write.ASSEMBLY_VERSION
    assert manifest["snapshot"]["digest"] == kept.digest
    assert INJECTION in context["raw_answers"][0]["original_text"]
    assert INJECTION not in built.system
    assert HIDDEN not in built.user and HIDDEN not in built.system
    assert kept.document == before
    assert l5_write.preflight(accepted, budget=budget) == prepared
    assert not prepared[1].ready


@pytest.mark.parametrize(
    "route,expected",
    [
        ("direct", {"answer:direct"}),
        ("memory", {"memory:route", "answer:memory"}),
        ("claim", {"claim:route", "answer:claim"}),
        ("evidence", {"claim:edge", "answer:evidence"}),
        ("topic_link", {"topic:left", "topic:right", "answer:direct", "answer:link"}),
    ],
)
def test_independent_dependency_routes(budget, route, expected):
    kept = frozen()
    for name in ("direct", "memory", "claim", "evidence", "link", "unrelated"):
        add_row(
            kept,
            "raw_answers",
            {"ref": f"answer:{name}", "selectable": True, "original_text": f"Words of {name}."},
        )
    for name in ("left", "right", "other"):
        add_row(kept, "topics", {"ref": f"topic:{name}"})
    add_row(
        kept,
        "memories",
        {"ref": "memory:route", "original_answer_refs": ["answer:memory"]},
    )
    add_row(
        kept,
        "claims",
        {"ref": "claim:route", "source_refs": ["answer:claim"]},
    )
    add_row(
        kept,
        "claims",
        {
            "ref": "claim:edge",
            "source_refs": [],
            "evidence": [{"evidence_id": "edge", "source_ref": "answer:evidence"}],
        },
    )
    kept.document["evidence_targets"]["edge"] = "claim:edge"
    kept.document["evidence_content_hashes"]["edge"] = "b" * 64
    for name, right, source in (
        ("relevant", "right", "link"),
        ("unrelated", "other", "unrelated"),
    ):
        link = {
            "ref": f"relation:{name}",
            "left_ref": "topic:left",
            "right_ref": f"topic:{right}",
            "source_refs": [f"answer:{source}"],
        }
        kept.document["topic_links"].append(link)
        kept.document["topic_link_hashes"][link["ref"]] = "a" * 64
    source = {
        "direct": "answer:direct",
        "memory": "memory:route",
        "claim": "claim:route",
        "evidence": "claim:edge",
        "topic_link": "answer:direct",
    }[route]
    selected = unit("route", source)
    if route == "topic_link":
        selected["scope_ref"] = "topic:left"
        selected["texts"][0]["subject_ref"] = "topic:right"
    accepted = plan(kept, selected)
    built = l5_write.preflight(accepted, budget=budget)[0].prompt
    material = json.loads(built.user)
    assert set(material["manifest"]["unit_sources"]) == expected
    assert {row["ref"] for row in material["raw_answers"]} == {
        ref for ref in expected if ref.startswith("answer:")
    }
    assert material["manifest"]["unit_evidence"] == (["edge"] if route == "evidence" else [])
    assert [row["ref"] for row in material["topic_links"]] == (
        ["relation:relevant"] if route == "topic_link" else []
    )
    assert material["manifest"]["unit_topic_links"] == (
        ["relation:relevant"] if route == "topic_link" else []
    )
    assert HIDDEN not in built.user


@pytest.mark.django_db(transaction=True)
@runs_the_handler
def test_assembly_from_persisted_accepted_plan(prepared, budget):
    trip, kept, document = prepared
    job, identity, _ = ready(prepared)
    accepted = plans.apply_checkpoint(job, identity)
    assert plans.current(trip).pk == accepted.pk
    assert l5_validation.problems(kept, document) == []
    with plans.consumption_guard(trip, accepted.pk) as pinned:
        before = ModelCall.objects.count()
        assembled = l5_write.preflight(pinned, budget=budget)
        assert ModelCall.objects.count() == before
    assert [item.unit_ref for item in assembled] == ["unit:z_story", "unit:a_photo"]
    material = json.loads(assembled[0].prompt.user)
    assert material["global_plan"] == accepted.document
    assert material["request_identity"]["plan_id"] == str(accepted.pk)
    assert material["request_identity"]["plan_input_hash"] == accepted.input_hash
    assert material["manifest"]["snapshot"]["digest"] == kept.digest
    assert material["unit"] == accepted.units.get(position=0).document
    answer_ref = document["units"][0]["texts"][0]["source_refs"][0]
    originals = {row["ref"]: row["original_text"] for row in material["raw_answers"]}
    assert originals[answer_ref] == "A synthetic recollection of waiting."
    assert assembled[1].empty_record["model_call_ids"] == []
    assert assembled[1].prompt is None
    assert assembled[1].position == accepted.units.get(position=1).position


@pytest.mark.parametrize("source", ["answer:old", "answer:missing"])
def test_required_original_cannot_disappear(budget, source):
    kept = original_chain()
    accepted = plan(kept, unit("story", "memory:story"))
    kept.document["claims"][0]["source_refs"] = [source]
    with pytest.raises(ApiError) as caught:
        l5_write.preflight(accepted, budget=budget)
    assert caught.value.status == 409
    assert HIDDEN not in str(caught.value)


def test_unit_motif_history_rebuilt_from_accepted_prefix(budget):
    accepted = plan(frozen(), unit("first", "asset:p0"), unit("second", "asset:p0"))
    before = l5_write.preflight(accepted, budget=budget)
    assert json.loads(before[1].prompt.user)["motif_history"] == [
        {"unit_ref": "unit:first", "state": "open"}
    ]
    outputs = {"unit:first": output("first")}
    after = l5_write.preflight(accepted, budget=budget, accepted_outputs=outputs)
    assert after[1].ready
    assert json.loads(after[1].prompt.user)["motif_history"] == [
        {"unit_ref": "unit:first", "state": "used"}
    ]
    assert request_size(after[1].prompt, format_=l5_write.REQUEST_FORMAT) == request_size(
        before[1].prompt, format_=l5_write.REQUEST_FORMAT
    )
    assert after[0].prompt == before[0].prompt
    assert after == l5_write.preflight(accepted, budget=budget, accepted_outputs=deepcopy(outputs))
    unused = l5_write.preflight(
        accepted, budget=budget, accepted_outputs={"unit:first": output("first", "Water.")}
    )
    assert json.loads(unused[1].prompt.user)["motif_history"][0]["state"] == "none"
    assert request_size(unused[1].prompt, format_=l5_write.REQUEST_FORMAT) == request_size(
        before[1].prompt, format_=l5_write.REQUEST_FORMAT
    )


def test_payment_ready_excludes_completed_and_unready_units(budget):
    accepted = plan(
        frozen(),
        unit("first", "asset:p0"),
        unit("empty", "asset:p0", empty=True),
        unit("second", "asset:p0"),
        unit("third", "asset:p0"),
    )
    before = l5_write.preflight(accepted, budget=budget)
    assert [(item.ready, item.completed, item.payment_ready) for item in before] == [
        (True, False, True),
        (True, True, False),
        (False, False, False),
        (False, False, False),
    ]
    after = l5_write.preflight(
        accepted, budget=budget, accepted_outputs={"unit:first": output("first")}
    )
    assert [(item.ready, item.completed, item.payment_ready) for item in after] == [
        (True, True, False),
        (True, True, False),
        (True, False, True),
        (False, False, False),
    ]


@pytest.mark.django_db
def test_all_units_preflight_before_first_reservation(budget):
    kept = original_chain()
    kept.document["raw_answers"][1]["original_text"] = "界" * 4000
    accepted = plan(kept, unit("first", "asset:p0"), unit("large", "memory:story"))
    prepared = l5_write.preflight(accepted, budget=budget)
    small, large = (request_size(item.prompt, format_=l5_write.REQUEST_FORMAT) for item in prepared)
    assert large > small
    assert (
        runtime.check_text_request(prepared[1].prompt, response_format=l5_write.REQUEST_FORMAT)
        == large
    )
    exact = replace(budget, context_tokens=large)
    assert l5_write.preflight(accepted, budget=exact)[1].prompt.user == prepared[1].prompt.user
    events = []
    scripted = Scripted(events=events)
    completer = make_completer(transport=scripted, guard=Guard(events))
    with pytest.raises(ApiError) as caught:
        for item in l5_write.preflight(accepted, budget=replace(exact, context_tokens=large - 1)):
            with l5_write.request_frame():
                completer(item.prompt, trip=None, schema="l5_write")
    assert caught.value.code == "no_fit"
    assert caught.value.details["required"] == large
    assert caught.value.details["unit_ref"] == "unit:large"
    assert events == [] and scripted.requests == []
    assert not ModelCall.objects.exists()


@pytest.mark.django_db
def test_distinct_unit_identity_in_actual_gateway_ledger(budget):
    accepted = plan(frozen(), unit("first", "asset:p0"), unit("second", "asset:p0"))
    first = l5_write.preflight(accepted, budget=budget)[0].prompt
    first_output = output("first")
    second = l5_write.preflight(
        accepted, budget=budget, accepted_outputs={"unit:first": first_output}
    )[1].prompt

    def key(prompt):
        return logical_key(
            prompt,
            schema="l5_write",
            model=budget.model,
            bound=budget.output_tokens,
            response_format=l5_write.REQUEST_FORMAT,
        )

    assert first.selector != second.selector
    assert key(first) != key(replace(first, selector=second.selector))
    assert key(first) != key(second)
    assert key(first) != key(replace(first, text_budget=replace(budget, config_version="f" * 64)))
    events = []
    scripted = Scripted(
        answer(json.dumps(first_output)), answer(json.dumps(output("second"))), events=events
    )
    completer = make_completer(transport=scripted, guard=Guard(events))
    with l5_write.request_frame():
        a = completer(first, trip=None, schema="l5_write")
        b = completer(second, trip=None, schema="l5_write")
    assert a.model_call_id != b.model_call_id
    assert ModelCall.objects.get(pk=a.model_call_id).request_fingerprint == key(first)
    assert ModelCall.objects.get(pk=b.model_call_id).request_fingerprint == key(second)
    assert [request.fingerprint for request in scripted.requests] == [key(first), key(second)]


@pytest.mark.django_db
def test_job_scoped_attempt_identity_and_retry_dedup(budget, trip, settings):
    settings.MAX_LLM_ATTEMPTS = 2
    accepted = plan(frozen(), unit("first", "asset:p0"))
    built = l5_write.preflight(accepted, budget=budget)[0].prompt
    jobs = [
        Job.objects.create(
            trip=trip,
            revision=trip.current_revision,
            operation="l5_write",
            input_hash=char * 64,
            max_attempts=3,
        )
        for char in ("a", "b")
    ]
    good = json.dumps(output("first"))
    script = Scripted(
        answer("not JSON", usage=Usage(1000, 200)),
        TransportError("overloaded", retry_after=5.0),
        answer(good, usage=Usage(1000, 200)),
        answer(good, usage=Usage(1000, 200)),
    )
    guard = BudgetGuard(
        caps=Caps(
            project_usd=Decimal("1.00"),
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )
    complete = make_completer(transport=script, guard=guard)
    with l5_write.request_frame():
        with pytest.raises(ApiError) as refused:
            complete(built, trip=trip, job=jobs[0], schema="l5_write")
        assert refused.value.code == "provider_overloaded"
        first = complete(built, trip=trip, job=jobs[0], schema="l5_write")
        other = complete(built, trip=trip, job=jobs[1], schema="l5_write")
        with pytest.raises(ApiError) as duplicate:
            complete(built, trip=trip, job=jobs[0], schema="l5_write")
        assert duplicate.value.code == "result_accepted"
    rows = ModelCall.objects.filter(operation="l5_write")
    key = logical_key(
        built,
        schema="l5_write",
        model=budget.model,
        bound=budget.output_tokens,
        response_format=l5_write.REQUEST_FORMAT,
    )
    assert set(rows.values_list("job_id", "request_fingerprint")) == {
        (jobs[0].pk, key),
        (jobs[1].pk, key),
    }
    attempts = rows.filter(job=jobs[0]).order_by("created_at").values_list("attempt", flat=True)
    assert list(attempts) == [1, 2, 2]
    assert rows.get(pk=first.model_call_id).attempt == 2
    assert rows.get(pk=other.model_call_id).attempt == 1
    assert rows.count() == len(script.requests) == 4
    ledger = BudgetLedger.objects.get()
    assert ledger.logical_calls == 2
    # The overload is also a reservation, though not a sent attempt.
    assert ledger.paid_attempts == 4


def test_empty_units_keep_positions_without_fake_provenance(budget):
    accepted = plan(
        frozen(),
        unit("opening", "asset:p0", empty=True),
        unit("story", "answer:story"),
        unit("closing", "asset:p0", empty=True),
    )
    prepared = l5_write.preflight(accepted, budget=budget)
    assert [item.position for item in prepared] == [0, 1, 2]
    assert prepared[1].ready and prepared[1].empty_record is None
    for item in (prepared[0], prepared[2]):
        assert item.prompt is None
        assert item.empty_record == {
            "position": item.position,
            "status": "completed",
            "output": {"unit_ref": item.unit_ref, "blocks": []},
            "model_call_ids": [],
        }
    only_empty = plan(frozen(), unit("empty", "asset:p0", empty=True))
    assert (
        l5_write.preflight(only_empty, budget=replace(budget, context_tokens=1))[0].prompt is None
    )
