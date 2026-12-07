"""PR-17 fixture writing, exact quotation and immutable manuscript."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tests.test_editorial_corrections import edit
from tests.test_literary_plan import plan_for, rich, run_plan
from travelbook.catalog.models import Component, ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.editorial import literary, writing
from travelbook.editorial.models import ManuscriptVersion, UnitWriting
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State

pytestmark = pytest.mark.django_db


def planned(trip, monkeypatch):
    source = rich(trip, monkeypatch)
    job = run_plan(trip, source, plan_for(source.data), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    plan = literary.current(trip.owner, trip.pk, revision=2)
    ref = plan.unit_refs["unit:story"]
    spec = plan.data["units"][0]["texts"][0]
    return plan, ref, {
        "unit_ref": ref,
        "blocks": [
            {
                "spec_local_id": spec["local_id"],
                "text": "Продавец предложил самому приготовить блинчик.",
                "source_refs": spec["source_refs"],
                "visual_links": [],
                "exact_quote": False,
            }
        ],
    }


def test_written_components_and_complete_ordered_manuscript(trip, monkeypatch):
    plan, ref, output = planned(trip, monkeypatch)
    assert not writing.problems(plan, ref, output)
    before = writing.preview(trip.owner, trip.pk, revision=2)
    assert not before["complete"] and before["units"][1]["complete"]
    receipt = writing.enqueue(trip.owner, trip.pk, revision=2)
    assert writing.enqueue(trip.owner, trip.pk, revision=2) == receipt
    assert len(receipt["jobs"]) == 1
    job = Job.objects.get(pk=receipt["jobs"][0]["job_id"])
    fixture = FixtureCompleter(trip.pk, {("l5_write", ref): output})

    def adapter(prompt, **kwargs):
        data = json.loads(prompt.user)
        assert data["global_plan"] == plan.data
        assert data["neighbor_intents"][0]["unit_ref"] == plan.unit_refs["unit:chosen_frame"]
        assert data["evidence"][output["blocks"][0]["source_refs"][0]]["text"]
        assert "Never invent feelings, actions" in prompt.system or any(
            "Never invent feelings, actions" in item for item in data["constraints"]
        )
        return fixture(prompt, **kwargs)

    monkeypatch.setitem(
        jobs._HANDLERS, "l5_write", lambda row: writing.prepare(row, completer=adapter)
    )
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED, job.error_code
    version = ManuscriptVersion.objects.get(plan=plan)
    manuscript = writing.preview(trip.owner, trip.pk, revision=2)
    assert manuscript["complete"] and manuscript["manuscript_id"] == str(version.pk)
    assert [row["unit_ref"] for row in manuscript["units"]] == [
        ref,
        plan.unit_refs["unit:chosen_frame"],
    ]
    block = manuscript["units"][0]["blocks"][0]
    assert block["text"] == output["blocks"][0]["text"] and block["type"] == "T07"
    request = ComponentRequest.objects.get(pk=block["request_ref"].split(":")[1])
    component = Component.objects.get(pk=block["component_ref"].split(":")[1])
    assert request.producer == "L5" and request.payload["text"] == block["text"]
    assert request.source_refs == block["source_refs"]
    assert component.request_id == request.pk and component.text == block["text"]
    assert manuscript["units"][1]["blocks"] == []
    count = ModelCall.objects.count()
    jobs.run(job.pk)
    assert ModelCall.objects.count() == count and UnitWriting.objects.count() == 1


@pytest.mark.parametrize("damage", ["missing", "duplicate", "foreign", "too_long", "visual", "quote"])
def test_writing_refuses_invalid_blocks(trip, monkeypatch, damage):
    plan, ref, output = planned(trip, monkeypatch)
    block = output["blocks"][0]
    if damage == "missing":
        output["blocks"] = []
    elif damage == "duplicate":
        output["blocks"].append(deepcopy(block))
    elif damage == "foreign":
        block["source_refs"] = ["answer:foreign"]
    elif damage == "too_long":
        block["text"] = "word " * 21
    elif damage == "visual":
        block["visual_links"] = ["asset:unselected"]
    else:
        block["exact_quote"] = True
        block["text"] = "He said a sentence that never occurred."
    assert writing.problems(plan, ref, output)
    assert not UnitWriting.objects.exists() and not ManuscriptVersion.objects.exists()


def test_quote_is_verbatim_and_not_a_superseded_original(trip, monkeypatch):
    plan, ref, output = planned(trip, monkeypatch)
    data = deepcopy(plan.source.data)
    block = output["blocks"][0]
    original = next(row for row in data["raw_answers"] if row["answer_ref"] in block["source_refs"])
    block["text"] = original["text"]
    block["exact_quote"] = True
    assert not writing.problems(plan, ref, output)
    original["superseded_claim_refs"] = ["claim:old"]
    projected = SimpleNamespace(
        data=plan.data, unit_refs=plan.unit_refs, source=SimpleNamespace(data=data)
    )
    assert writing.problems(projected, ref, output)


def test_late_writing_cannot_publish_after_source_change(trip, monkeypatch):
    plan, ref, output = planned(trip, monkeypatch)
    receipt = writing.enqueue(trip.owner, trip.pk, revision=2)
    job = jobs.claim(receipt["jobs"][0]["job_id"])
    fixture = FixtureCompleter(trip.pk, {("l5_write", ref): output})
    result = writing.prepare(job, completer=fixture)
    original = plan.data["units"][0]["texts"][0]["source_refs"][0]
    preview = edit(trip, revision=2, protect=[original])
    edit(trip, revision=2, protect=[original], preview_hash=preview["preview_hash"], key="new")
    assert not jobs.complete(job.pk, job.lease_token, result)
    assert not UnitWriting.objects.exists() and not ManuscriptVersion.objects.exists()
    assert not ComponentRequest.objects.filter(producer="L5").exists()
    with pytest.raises(ApiError):
        writing.preview(trip.owner, trip.pk, revision=2)
