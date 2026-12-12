"""PR-17 A: frozen writing context, unit admission and payment identity.

Offline synthetic evidence tests, not a verdict on generated literary quality.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from tests import handoff
from tests.test_gateway_completer import SNAPSHOT, Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_l5_plan_prompt import HIDDEN, INJECTION, frozen, request_size
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_write
from travelbook.gateway import runtime
from travelbook.gateway.completer import logical_key, make_completer
from travelbook.gateway.models import ModelCall


@pytest.fixture
def budget(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L5 = "deepseek:v4@flash"
    return runtime.text_budget("l5_write")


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
                "local_id": "prose",
                "type": "T05",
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
    return SimpleNamespace(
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
                "spec_local_id": "prose",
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
    assert manifest["sources"] == {
        ref: entry["status"] for ref, entry in kept.source_index.items()
    }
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


@pytest.mark.parametrize("source", ["answer:old", "answer:missing"])
def test_required_original_cannot_disappear(budget, source):
    kept = original_chain()
    kept.document["claims"][0]["source_refs"] = [source]
    with pytest.raises(ApiError) as caught:
        l5_write.preflight(plan(kept, unit("story", "memory:story")), budget=budget)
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
    assert after == l5_write.preflight(
        accepted, budget=budget, accepted_outputs=deepcopy(outputs)
    )
    unused = l5_write.preflight(
        accepted, budget=budget, accepted_outputs={"unit:first": output("first", "Water.")}
    )
    assert json.loads(unused[1].prompt.user)["motif_history"][0]["state"] == "none"
    assert request_size(unused[1].prompt, format_=l5_write.REQUEST_FORMAT) == request_size(
        before[1].prompt, format_=l5_write.REQUEST_FORMAT
    )


@pytest.mark.django_db
def test_all_units_preflight_before_first_reservation(budget):
    kept = original_chain()
    kept.document["raw_answers"][1]["original_text"] = "界" * 4000
    accepted = plan(kept, unit("first", "asset:p0"), unit("large", "memory:story"))
    prepared = l5_write.preflight(accepted, budget=budget)
    small, large = (
        request_size(item.prompt, format_=l5_write.REQUEST_FORMAT) for item in prepared
    )
    assert large > small
    assert runtime.check_text_request(
        prepared[1].prompt, response_format=l5_write.REQUEST_FORMAT
    ) == large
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
    assert key(first) != key(
        replace(first, text_budget=replace(budget, config_version="f" * 64))
    )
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
    assert l5_write.preflight(only_empty, budget=replace(budget, context_tokens=1))[0].prompt is None
