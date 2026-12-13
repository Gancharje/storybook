"""I04–I09 local rendering contracts and geometry pins."""

import pytest

from travelbook.artwork.graphics import callouts, diagrams, svg


def test_number_requires_exact_measurement_contract():
    measurement = {
        "value": 4.5,
        "unit": "km",
        "period": "morning",
        "basis": "distance",
        "label": "Walk",
    }
    result = diagrams.number(measurement, width=120, height=45)
    assert result.data
    _, root = svg.parse(result.data)
    text = [e.text for e in root.iter("text")]
    assert "4.5 km" in text and "morning" in " ".join(text)
    with pytest.raises(svg.GraphicUnavailable):
        diagrams.number(measurement | {"period": None}, width=120, height=45)


def test_signed_chart_zero_equal_and_extreme():
    payload = {
        "unit": "m",
        "period": "morning",
        "items": [
            {"label": "A", "value": -2, "claim_ref": "claim:a"},
            {"label": "B", "value": 0, "claim_ref": "claim:b"},
            {"label": "C", "value": 2, "claim_ref": "claim:c"},
            {"label": "D", "value": 2, "claim_ref": "claim:d"},
        ],
    }
    result = diagrams.render(
        "I07", payload, facts={"basis": "height", "predicate": "height"}, width=160, height=100
    )
    assert result.data
    _, root = svg.parse(result.data)
    bars = [e.attrib for e in root.iter("rect")]
    assert len(bars) == 3
    assert float(bars[0]["x"]) < float(bars[1]["x"])
    assert bars[0]["width"] == bars[1]["width"] == bars[2]["width"]
    assert bars[1]["x"] == bars[2]["x"]
    zeros = payload | {"items": [entry | {"value": 0} for entry in payload["items"]]}
    zero_result = diagrams.render(
        "I07", zeros, facts={"basis": "height", "predicate": "height"}, width=160, height=100
    )
    assert zero_result.data
    assert not list(svg.parse(zero_result.data)[1].iter("rect"))
    for value in (1e13, 1e-13, 1e-12):
        extreme = payload | {"items": [payload["items"][0], payload["items"][1] | {"value": value}]}
        assert (
            diagrams.render(
                "I07",
                extreme,
                facts={"basis": "height", "predicate": "height"},
                width=160,
                height=100,
            ).fallback
            == "T05"
        )


def test_displayed_anchor_uses_actual_crop_and_clip():
    anchor = {
        "bbox": [0.4, 0.4, 0.6, 0.6],
        "subject_ref": "object:a",
        "asset_ref": "asset:a",
        "source_dimensions": [100, 100],
        "source_rectangle": [25, 25, 75, 75],
        "destination_rectangle": [0, 0, 100, 100],
        "output_dimensions": [100, 100],
        "rect_um": [0, 0, 80000, 80000],
        "clip_um": [0, 0, 80000, 80000],
    }
    result = callouts.project(anchor, width=100, height=100)
    assert result == [40000, 40000]
    for altered in ({"source_rectangle": [0, 0, 50, 50]}, {"clip_um": [0, 0, 40000, 80000]}):
        with pytest.raises(svg.GraphicUnavailable):
            callouts.project(anchor | altered, width=100, height=100)
