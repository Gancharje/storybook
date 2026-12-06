"""PR-13 initial structural PE-10/12 fixtures; no model inference."""

from tests.handoff import example
from travelbook.interview import extraction


def context():
    return extraction.ExtractionContext(
        originals={"answer:a05": "Продавец предложил самому приготовить блинчик."},
        allowed_refs=frozenset({"answer:a05", "object:vendor", "topic:food", "asset:p02"}),
    )


def test_pe10_no_event_photo_and_exact_original():
    response = example("l4")
    assert not extraction.problems(context(), response)
    response["memories"][0]["event_asset_ids"] = ["asset:p02"]
    response["memories"][0]["context_asset_ids"] = []
    assert any(p.code == "photo" for p in extraction.problems(context(), response))


def test_invented_excerpt_rejected():
    response = example("l4")
    response["claims"][0]["exact_excerpt"] = "Я приготовил блинчик."
    assert any(p.code == "excerpt" for p in extraction.problems(context(), response))


def test_unknown_reference_rejected_even_with_valid_syntax():
    response = example("l4")
    response["claims"][0]["subject_ref"] = "object:unknown"
    assert any(p.code == "ref" for p in extraction.problems(context(), response))
