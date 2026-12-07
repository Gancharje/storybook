"""Role length guidance is complete, deterministic and not a layout plan."""

import pytest

from tests.test_editorial_corrections import ready
from travelbook.catalog import registry
from travelbook.editorial import capacity, snapshot


def test_capacity_covers_every_registered_text_role_without_geometry():
    result = capacity.manifest()
    expected = {
        (row.id, role)
        for row in registry.entries().values()
        if row.id.startswith("T")
        for role in row.slot_roles
    }
    assert {(row["type"], row["role"]) for row in result["roles"]} == expected
    assert len(result["roles"]) == len(expected)
    assert result["estimated_only"]
    assert result["exact_quotes_must_not_be_shortened"]
    assert result == capacity.manifest()
    for row in result["roles"]:
        assert not {"rect_mm", "template_id", "page_count"} & row.keys()
        if row["supported_in_baseline"]:
            maximum = max(row["estimated_slot_word_limits"])
            assert all(1 <= lo <= hi <= maximum for lo, hi in row["bands"].values())
        else:
            assert not row["bands"]
            assert not row["estimated_slot_word_limits"]


def test_capacity_distinguishes_titles_stories_and_uncovered_roles():
    rows = {(row["type"], row["role"]): row for row in capacity.manifest()["roles"]}
    assert rows["T01", "title"]["bands"] == {"micro": [1, 7]}
    assert rows["T07", "story"]["bands"]["long"] == [45, 81]
    assert rows["T07", "story_2"]["bands"]["medium"] == [21, 44]
    assert not rows["T06", "quote"]["supported_in_baseline"]
    assert not rows["T02", "intro"]["supported_in_baseline"]
    assert not rows["T10", "pull"]["supported_in_baseline"]


@pytest.mark.django_db
def test_snapshot_freezes_estimated_capacity_guidance(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    assert base.data["text_capacity_bands"] == capacity.manifest()
    assert base.content_hash == snapshot.digest(base.data)
    altered = capacity.manifest()
    altered["roles"].clear()
    assert base.data["text_capacity_bands"]["roles"]
