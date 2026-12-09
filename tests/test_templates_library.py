"""The fixed template library: the ten v0.3 pages, their migration, and what
is refused.

The ten golden geometries are pinned here in millimetres, slot by slot and
rule by rule, exactly as the handoff's ``contracts/templates.json`` carries
them. That reference file is copied byte for byte beside the synthetic
examples (``fixtures/handoff/templates.json``, registered in
``tests/handoff.py`` against ``docs/handoff-baseline.sha256``) and compared
always, CI included: geometry, the style and the mode of every slot, and the
accepted pairs. The migrations of ``contracts/MIGRATION_NOTES.md`` and the
one slot this pull request adds are pinned in the explicit ``MIGRATED_PAIRS``
and ``ADDED_SLOTS`` tables; the target of every binding is pinned in
``GOLDEN_BINDINGS``. A rectangle that drifts, a pair that widens, a label
that returns -- each is its own test.

The refusal cases are synthetic templates under ``fixtures/templates``, each
labelled as test-only and each broken in exactly one place, so the validator's
code is isolated.
"""

import json
import re
import shutil
from pathlib import Path

import pytest

from tests import handoff
from travelbook.publishing import library
from travelbook.publishing.library import LibraryError

FIXTURES = Path(__file__).parent / "fixtures" / "templates"
TEMPLATES_DIR = library.TEMPLATES

ALL_IDS = ("A01", "A02", "A03", "S01", "S02", "S03", "S04", "S05", "S06", "V00")
# The pages PR-24 adds around the ten golden ones (PR-24.md; spec/04 line 32).
NEW_IDS = ("V01", "V02", "A04", "A05", "A06", "A07", "A08", "C01", "C02", "I01P")
# The story and book pages PR-25 adds (PR-25.md; spec/04 line 32): the story
# continuation S07 and the two-page story S08, the evaluation pages I02P and
# I03P, the map page M01, the artifact collage D01P and the book pages
# P01-P05 (opening, closing, service, padding, facing-page panorama).
BOOK_IDS = (
    "S07",
    "S08",
    "I02P",
    "I03P",
    "M01",
    "D01P",
    "P01",
    "P02",
    "P03",
    "P04",
    "P05",
)
LIBRARY_IDS = ALL_IDS + NEW_IDS + BOOK_IDS
GOLDEN_IDS = library.GOLDEN_IDS


def golden_templates():
    """The ten golden records, in the order of `GOLDEN_IDS`: the golden
    tests speak of these alone, so a lane that carries more documents than
    the ten breaks none of them (L-c, Z1)."""
    return [library.template(template_id) for template_id in GOLDEN_IDS]


# The v0.3 rectangles, millimetres, top-left origin, (x, y, width, height).
GOLDEN_RECTS = {
    ("V00", "title"): (14, 23, 152, 29),
    ("V00", "hero"): (14, 59, 152, 116),
    ("V00", "cap"): (14, 184, 152, 36),
    ("A01", "title"): (14, 21, 152, 28),
    ("A01", "header"): (20, 49, 140, 36),
    ("A01", "hero"): (14, 90, 152, 67),
    ("A01", "impression"): (14, 161, 152, 19),
    ("A01", "d1"): (15, 182, 70, 26),
    ("A01", "d1_caption"): (15, 210, 70, 12),
    ("A01", "d2"): (95, 182, 70, 26),
    ("A01", "d2_caption"): (95, 210, 70, 12),
    ("A02", "title"): (14, 21, 152, 28),
    ("A02", "header"): (30, 50, 120, 31),
    ("A02", "hero"): (14, 88, 91, 107),
    ("A02", "d1"): (111, 91, 55, 34),
    ("A02", "d1_caption"): (111, 127, 55, 15),
    ("A02", "d2"): (111, 146, 55, 34),
    ("A02", "d2_caption"): (111, 182, 55, 15),
    ("A02", "impression"): (14, 201, 152, 21),
    ("A03", "title"): (14, 23, 152, 29),
    ("A03", "d1"): (15, 60, 74, 45),
    ("A03", "c1"): (95, 64, 70, 32),
    ("A03", "d2"): (93, 111, 72, 48),
    ("A03", "c2"): (15, 115, 72, 23),
    ("A03", "favorite"): (15, 140, 11, 10),
    ("A03", "d3"): (15, 162, 72, 40),
    ("A03", "c3"): (95, 166, 70, 34),
    ("A03", "impression"): (30, 207, 135, 15),
    ("A03", "sensory"): (15, 205, 11, 13),
    ("S01", "title"): (14, 23, 152, 29),
    ("S01", "hero"): (14, 58, 152, 84),
    ("S01", "story"): (14, 153, 95, 67),
    ("S01", "detail"): (116, 157, 49, 41),
    ("S01", "caption"): (116, 201, 49, 20),
    ("S02", "title"): (14, 23, 152, 29),
    ("S02", "context"): (14, 61, 152, 72),
    ("S02", "context_label"): (14, 137, 152, 14),
    ("S02", "story"): (14, 157, 152, 65),
    ("S03", "title"): (14, 23, 152, 29),
    ("S03", "scene"): (14, 61, 152, 88),
    ("S03", "scene_label"): (14, 133, 152, 14),
    ("S03", "story"): (14, 158, 152, 64),
    ("S04", "title"): (14, 30, 152, 38),
    ("S04", "story"): (22, 81, 136, 135),
    ("S05", "title"): (14, 21, 152, 29),
    ("S05", "panel1"): (14, 58, 87, 48),
    ("S05", "beat1"): (108, 63, 58, 40),
    ("S05", "panel2"): (14, 111, 87, 48),
    ("S05", "beat2"): (108, 116, 58, 40),
    ("S05", "panel3"): (14, 164, 87, 48),
    ("S05", "beat3"): (108, 169, 58, 40),
    ("S06", "title"): (14, 23, 152, 29),
    ("S06", "h1"): (14, 62, 152, 20),
    ("S06", "story"): (14, 86, 152, 49),
    ("S06", "h2"): (14, 146, 152, 20),
    ("S06", "story2"): (14, 170, 152, 52),
    # The authored pages of PR-24: pinned like the golden ones, so a drifted
    # rectangle fails here and not only in the renderer.
    ("V01", "title"): (14, 21, 152, 30),
    ("V01", "hero_full"): (14, 61, 152, 161),
    ("V01", "hero_cap"): (14, 61, 152, 133),
    ("V01", "cap"): (14, 198, 152, 18),
    ("V02", "title"): (14, 21, 152, 28),
    ("V02", "p1w"): (14, 58, 152, 70),
    ("V02", "p1w_cap"): (14, 130, 152, 12),
    ("V02", "p2w"): (14, 148, 152, 54),
    ("V02", "p2w_cap"): (14, 204, 152, 12),
    ("V02", "p1"): (14, 58, 75, 62),
    ("V02", "p1_cap"): (14, 122, 75, 12),
    ("V02", "p2"): (91, 58, 75, 62),
    ("V02", "p2_cap"): (91, 122, 75, 12),
    ("V02", "p3_wide"): (14, 146, 152, 58),
    ("V02", "p3w_cap"): (14, 206, 152, 12),
    ("V02", "p3"): (14, 146, 75, 58),
    ("V02", "p3_cap"): (14, 206, 75, 12),
    ("V02", "p4"): (91, 146, 75, 58),
    ("V02", "p4_cap"): (91, 206, 75, 12),
    ("A04", "title"): (14, 21, 152, 28),
    ("A04", "impression"): (14, 58, 152, 34),
    ("A04", "hero"): (14, 96, 100, 126),
    ("A04", "d1"): (118, 96, 48, 70),
    ("A04", "d1_caption"): (118, 168, 48, 24),
    ("A05", "title"): (14, 21, 152, 28),
    ("A05", "hero"): (14, 58, 152, 116),
    ("A05", "impression"): (14, 182, 152, 38),
    ("A06", "title"): (14, 21, 152, 28),
    ("A06", "hero"): (14, 58, 152, 76),
    ("A06", "d1"): (14, 142, 74, 56),
    ("A06", "d1_caption"): (14, 200, 74, 20),
    ("A06", "d2"): (92, 142, 74, 56),
    ("A06", "d2_caption"): (92, 200, 74, 20),
    ("A07", "title"): (14, 21, 152, 28),
    ("A07", "hero"): (14, 58, 96, 144),
    ("A07", "cap"): (14, 206, 96, 16),
    ("A07", "note"): (114, 58, 52, 116),
    ("A07", "meta"): (114, 182, 52, 20),
    ("A08", "header"): (30, 14, 120, 26),
    ("A08", "title"): (14, 50, 152, 30),
    ("A08", "title_high"): (14, 21, 152, 56),
    ("A08", "hero"): (14, 92, 152, 130),
    ("A08", "hero_tall"): (14, 88, 152, 134),
    ("C01", "title"): (14, 21, 152, 28),
    ("C01", "i1"): (14, 58, 70, 120),
    ("C01", "i1_cap"): (14, 182, 70, 32),
    ("C01", "i2"): (96, 58, 70, 120),
    ("C01", "i2_cap"): (96, 182, 70, 32),
    ("C02", "title"): (14, 21, 152, 28),
    ("C02", "i1"): (14, 58, 100, 36),
    ("C02", "c1"): (118, 58, 48, 36),
    ("C02", "i2"): (14, 100, 100, 36),
    ("C02", "c2"): (118, 100, 48, 36),
    ("C02", "i3"): (14, 142, 100, 36),
    ("C02", "c3"): (118, 142, 48, 36),
    ("C02", "i4"): (14, 184, 100, 36),
    ("C02", "c4"): (118, 184, 48, 36),
    ("I01P", "title"): (14, 21, 152, 28),
    ("I01P", "subject"): (14, 58, 152, 78),
    ("I01P", "subject_cap"): (14, 138, 152, 14),
    ("I01P", "rating"): (14, 156, 152, 32),
    ("I01P", "impression"): (14, 192, 152, 28),
    # The authored pages of PR-25: pinned like the golden ones, page 0 and
    # page 1 of a spread alike.
    ("S07", "continuation_plain"): (22, 58, 136, 156),
    ("S07", "continuation_quote"): (22, 58, 136, 84),
    ("S07", "continuation_speech"): (22, 58, 136, 108),
    ("S07", "continuation_narrow"): (22, 58, 90, 156),
    ("S07", "quote"): (22, 152, 136, 62),
    ("S07", "speech"): (22, 174, 136, 40),
    ("S07", "character"): (118, 70, 48, 72),
    ("S07", "character_cap"): (118, 146, 48, 24),
    ("S08", "title"): (14, 21, 152, 38),
    ("S08", "story"): (22, 66, 136, 148),
    ("S08", "context"): (24, 58, 132, 142),
    ("S08", "context_label"): (24, 204, 132, 14),
    ("S08", "scene"): (24, 58, 132, 156),
    ("S08", "scene_label"): (24, 196, 132, 14),
    ("I02P", "title"): (14, 21, 152, 28),
    ("I02P", "chart"): (28, 58, 124, 124),
    ("I02P", "note"): (14, 190, 152, 24),
    ("I02P", "edition"): (14, 190, 152, 24),
    ("I03P", "title"): (14, 21, 152, 28),
    ("I03P", "source"): (14, 58, 152, 84),
    ("I03P", "source_cap"): (14, 144, 152, 14),
    ("I03P", "palette"): (14, 164, 152, 28),
    ("I03P", "palette_note"): (14, 196, 152, 18),
    ("I03P", "subject"): (14, 58, 152, 126),
    ("I03P", "subject_cap"): (14, 188, 152, 26),
    ("I03P", "callout"): (60, 156, 100, 24),
    ("I03P", "process"): (14, 58, 72, 144),
    ("I03P", "proc_note"): (92, 58, 74, 156),
    ("M01", "title"): (14, 21, 152, 38),
    ("M01", "map"): (30, 64, 120, 92),
    ("M01", "map_cap"): (30, 158, 120, 14),
    ("M01", "notes"): (14, 176, 152, 38),
    ("M01", "edition"): (14, 178, 152, 36),
    ("M01", "places"): (30, 64, 120, 150),
    ("D01P", "title"): (14, 21, 152, 38),
    ("D01P", "artifact"): (14, 64, 72, 90),
    ("D01P", "artifact_cap"): (14, 156, 72, 24),
    ("D01P", "photo"): (94, 64, 72, 90),
    ("D01P", "photo_cap"): (94, 156, 72, 24),
    ("D01P", "photo1"): (14, 64, 74, 100),
    ("D01P", "photo1_cap"): (14, 166, 74, 14),
    ("D01P", "photo2"): (92, 64, 74, 100),
    ("D01P", "photo2_cap"): (92, 166, 74, 14),
    ("D01P", "note"): (14, 186, 152, 28),
    ("D01P", "edition"): (14, 186, 152, 28),
    ("P01", "title_big"): (14, 64, 152, 64),
    ("P01", "subtitle"): (14, 140, 152, 30),
    ("P01", "meta"): (14, 178, 152, 14),
    ("P01", "title_center"): (14, 96, 152, 56),
    ("P02", "phrase"): (22, 84, 136, 60),
    ("P02", "final_quote"): (22, 152, 136, 52),
    ("P02", "phrase_center"): (22, 100, 136, 60),
    ("P03", "credits"): (22, 128, 136, 76),
    ("P03", "edition"): (22, 168, 136, 14),
    ("P04", "note"): (67, 114, 46, 14),
    ("P05", "pan_left"): (14, 76, 152, 108),
    ("P05", "pan_left_full"): (14, 76, 152, 108),
    ("P05", "pan_right"): (14, 76, 152, 108),
    ("P05", "pan_right_full"): (14, 76, 152, 108),
    ("P05", "pan_cap"): (14, 192, 152, 22),
    ("P05", "whole_cap"): (14, 192, 152, 22),
}

# The v0.3 rules (two corners); a line is one zero extent.
GOLDEN_DECOR = {
    ("V00", "rule_1"): (14, 54, 166, 54),
    ("A01", "rule_1"): (14, 87, 166, 87),
    ("A02", "rule_1"): (14, 84, 166, 84),
    ("A03", "rule_1"): (14, 53, 166, 53),
    ("A03", "rule_2"): (14, 108, 166, 108),
    ("A03", "rule_3"): (14, 158, 166, 158),
    ("S01", "rule_1"): (14, 148, 166, 148),
    ("S02", "rule_1"): (14, 153, 166, 153),
    ("S03", "rule_1"): (14, 153, 166, 153),
    ("S04", "rule_1"): (22, 73, 71, 73),
    ("S05", "rule_1"): (14, 54, 166, 54),
    ("S05", "rule_2"): (14, 108, 166, 108),
    ("S05", "rule_3"): (14, 161, 166, 161),
    ("S06", "rule_1"): (14, 139, 166, 139),
    # The authored rules of PR-24's pages, pinned like the golden ones.
    ("V01", "rule_1"): (14, 55, 166, 55),
    ("V02", "rule_1"): (14, 52, 166, 52),
    ("A04", "rule_1"): (14, 52, 166, 52),
    ("A05", "rule_1"): (14, 52, 166, 52),
    ("A06", "rule_1"): (14, 52, 166, 52),
    ("A07", "rule_1"): (14, 52, 166, 52),
    ("A08", "rule_1"): (14, 86, 166, 86),
    ("C01", "rule_1"): (14, 52, 166, 52),
    ("C02", "rule_1"): (14, 52, 166, 52),
    ("I01P", "rule_1"): (14, 52, 166, 52),
    # The authored rules and decor slots of PR-25's pages (G5): a decor slot
    # names the catalogue's decoration type it stands for and authors a BOX
    # (K1) -- the rules keep their centre line and are 4 mm high; the frame
    # of S08 is ONE slot with the box [18.8, 62.8, 161.2, 217.2], 3.2 mm
    # clear of the story it surrounds (review v2, J3).
    ("S07", "rule_1"): (14, 50, 166, 54),
    ("S07", "arrow"): (128, 28, 160, 44),
    ("S08", "rule_1"): (14, 59, 166, 63),
    ("S08", "frame"): (18.8, 62.8, 161.2, 217.2),
    ("I02P", "rule_1"): (14, 50, 166, 54),
    ("I03P", "rule_1"): (14, 50, 166, 54),
    ("M01", "rule_1"): (14, 59, 166, 63),
    ("D01P", "rule_1"): (14, 59, 166, 63),
    ("P02", "rule_1"): (22, 76, 94, 80),
    ("P02", "medallion"): (80, 40, 100, 60),
    ("P03", "rule_1"): (22, 118, 158, 122),
    ("P03", "stamp"): (130, 60, 158, 88),
    ("P04", "rule_1"): (67, 106, 113, 110),
    ("P04", "ribbon"): (40, 60, 140, 76),
    ("P01", "texture"): (14, 14, 166, 58),
    ("P05", "dots"): (30, 186, 150, 190),
}

# Family and density as the v0.3 reference carries them.
GOLDEN_META = {
    "V00": ("visual", "low"),
    "A01": ("topic", "high"),
    "A02": ("topic", "high"),
    "A03": ("collection", "medium"),
    "S01": ("topic_story", "medium"),
    "S02": ("story", "medium"),
    "S03": ("story", "medium"),
    "S04": ("story", "low"),
    "S05": ("comic", "high"),
    "S06": ("two_stories", "medium"),
}

DETAIL_TYPES = ("V01", "V02", "V03", "V04", "V10")

# The narrative unit kinds of the ten templates, pinned per template (L-d).
GOLDEN_KINDS = {
    "V00": ("topic", "episode"),
    "A01": ("topic",),
    "A02": ("topic",),
    "A03": ("topic",),
    "S01": ("topic", "episode"),
    "S02": ("episode",),
    "S03": ("episode",),
    "S04": ("episode",),
    "S05": ("episode",),
    "S06": ("episode_group",),
}

# The section of each template: the token the plan fills and the style it
# is set in (L-d).
GOLDEN_SECTIONS = {
    "V00": ("topic", "small"),
    "A01": ("topic", "small"),
    "A02": ("topic", "small"),
    "A03": ("topic", "small"),
    "S01": ("topic", "small"),
    "S02": ("episode", "small"),
    "S03": ("episode", "small"),
    "S04": ("episode", "small"),
    "S05": ("episode", "small"),
    "S06": ("episode", "small"),
}


def slots_of(template_id):
    return library.template(template_id).page().slots


def rect_of(template_id, slot_id):
    slot = library.template(template_id).slot(slot_id)
    return (slot.rect.x, slot.rect.y, slot.rect.w, slot.rect.h)


def codes_of(path, styles=None):
    problems = library.problems([path], styles_path=styles) if styles else library.problems([path])
    return sorted({problem.code for problem in problems})


# -- the ten load, and are the v0.3 pages ----------------------------------


def test_the_packaged_library_loads_with_no_problems():
    assert library.problems() == ()


def test_the_library_is_validated_when_the_application_starts(monkeypatch):
    """Start-up reads the library through the cached packaged loader: it is
    validated once and the validated copy is the one every reader gets. The
    count is asserted after the first read through it (L-a of the third
    review), so the test fails against a ``ready`` that merely validated
    and threw the library away."""
    from django.apps import apps

    real_load = library.load
    calls = []
    monkeypatch.setattr(library, "load", lambda *a, **k: (calls.append(1), real_load(*a, **k))[1])
    library._packaged.cache_clear()
    try:
        apps.get_app_config("publishing").ready()
        assert library.template("V00") is not None
        assert calls == [1]
    finally:
        library._packaged.cache_clear()


def test_a_broken_packaged_library_stops_the_start(tmp_path, monkeypatch):
    """Found by the second independent review (L6): a start-up that merely
    validated and threw away would leave a broken packaged library to be
    met at the first use. ``ready`` fills the cached packaged loader, so a
    broken library raises there and then."""
    from django.apps import apps

    for template_id in library.MUST_CARRY_IDS:
        shutil.copy(TEMPLATES_DIR / f"{template_id}.json", tmp_path / f"{template_id}.json")
    (tmp_path / "V00.json").write_bytes(b"{ not json")
    monkeypatch.setattr(library, "TEMPLATES", tmp_path)
    library._packaged.cache_clear()
    try:
        with pytest.raises(LibraryError) as raised:
            apps.get_app_config("publishing").ready()
        assert {problem.code for problem in raised.value.problems} == {"unreadable_json"}
    finally:
        library._packaged.cache_clear()


def test_the_library_holds_the_ten_golden_and_the_pr24_templates():
    assert library.templates().keys() == set(LIBRARY_IDS)
    # the sixth round's P5: the must-carry list is the whole palette -- an
    # id dropped from PR25_IDS cannot shorten the parametrized must-carry
    # test in silence.
    assert set(library.MUST_CARRY_IDS) == set(LIBRARY_IDS)
    assert len(library.load()) == len(LIBRARY_IDS)
    for template_id in ALL_IDS:
        assert library.template(template_id) is not None
    assert library.template("A99") is None
    assert library.template(3) is None


@pytest.mark.parametrize("template_id", library.MUST_CARRY_IDS)
def test_a_library_that_lacks_any_must_carry_file_stops_the_start(
    tmp_path, monkeypatch, template_id
):
    """L-k, and the fourth round's D1: the packaged library is the whole
    palette, so the must-carry list is all thirty-one documents -- the
    golden ten, the pages of PR-24 and the pages of PR-25 alike. A file
    that fell away, A04.json among them (the refusal covered the golden
    ten only, so a package without A04.json started and ``template("A04")``
    was None), is a refusal at load with its own code, and the start
    stops."""
    for must_id in library.MUST_CARRY_IDS:
        shutil.copy(TEMPLATES_DIR / f"{must_id}.json", tmp_path / f"{must_id}.json")
    (tmp_path / f"{template_id}.json").unlink()
    monkeypatch.setattr(library, "TEMPLATES", tmp_path)
    found = library.problems()
    assert {problem.code for problem in found} == {"missing_template_file"}
    assert found[-1].message.endswith(repr(template_id))
    library._packaged.cache_clear()
    try:
        with pytest.raises(LibraryError):
            library.load()
    finally:
        library._packaged.cache_clear()


def test_a_library_that_lacks_the_spread_file_stops_the_start(tmp_path, monkeypatch):
    """The fifth round's N1: the must-carry list covers the pages of PR-25
    too, S08 among them. The list held the golden ten and PR-24's ten, so a
    package without S08.json started and ``template("S08")`` was None --
    the defect PR-24's D1 closed for its own pages, reopened by the eleven
    documents this pull request adds."""
    for must_id in (*library.MUST_CARRY_IDS, "S08"):
        shutil.copy(TEMPLATES_DIR / f"{must_id}.json", tmp_path / f"{must_id}.json")
    (tmp_path / "S08.json").unlink()
    monkeypatch.setattr(library, "TEMPLATES", tmp_path)
    found = library.problems()
    assert {problem.code for problem in found} == {"missing_template_file"}
    assert found[-1].message.endswith(repr("S08"))
    library._packaged.cache_clear()
    try:
        with pytest.raises(LibraryError):
            library.load()
    finally:
        library._packaged.cache_clear()


def test_a_file_that_holds_another_id_than_its_name_is_refused(tmp_path, monkeypatch):
    """Z3: the file of a must-carry id holds that id. A document renamed
    inside its file leaves that id without a file under a false name, and
    the packaged library is refused for it."""
    for template_id in library.MUST_CARRY_IDS:
        shutil.copy(TEMPLATES_DIR / f"{template_id}.json", tmp_path / f"{template_id}.json")
    renamed = json.loads((TEMPLATES_DIR / "V00.json").read_bytes())
    renamed["id"] = "V99"
    (tmp_path / "V00.json").write_bytes(json.dumps(renamed, ensure_ascii=False).encode("utf-8"))
    monkeypatch.setattr(library, "TEMPLATES", tmp_path)
    found = library.problems()
    assert {problem.code for problem in found} == {"missing_template_file"}
    assert "V99" in found[-1].message and "'V00'" in found[-1].message


def test_a_start_without_the_fonts_is_refused(tmp_path, monkeypatch):
    """Z5: the owned labels are measured at load, so the start needs the
    pinned fonts: without them ``ready`` raises ``FontMissing`` there and
    then, it does not start to substitute later."""
    from django.apps import apps
    from django.conf import settings

    from travelbook.publishing import capacity

    monkeypatch.setattr(settings, "TRAVELBOOK_FONT_ROOT", str(tmp_path), raising=False)
    library._packaged.cache_clear()
    try:
        with pytest.raises(capacity.FontMissing):
            apps.get_app_config("publishing").ready()
    finally:
        library._packaged.cache_clear()


def test_the_golden_set_holds_exactly_the_ten_templates():
    """The golden set, not the whole library: a lane that carries more
    documents than the ten breaks none of these tests (L-c, Z1)."""
    assert set(GOLDEN_IDS) <= set(library.templates())
    assert len(GOLDEN_IDS) == 10
    assert library.template("A01") is not None
    assert library.template("A99") is None
    assert library.template(3) is None


def test_the_package_directory_holds_one_file_per_template():
    expected = {f"{tid}.json" for tid in LIBRARY_IDS} | {
        "styles.json",
        "styles.schema.json",
        "library.schema.json",
    }
    assert {path.name for path in TEMPLATES_DIR.glob("*.json")} == expected


def test_the_package_directory_holds_one_file_per_golden_template():
    found = {path.name for path in TEMPLATES_DIR.glob("*.json")}
    assert {f"{tid}.json" for tid in GOLDEN_IDS} <= found
    assert {"styles.json", "styles.schema.json", "library.schema.json"} <= found


@pytest.mark.parametrize("template_id", GOLDEN_IDS)
def test_each_template_says_its_v03_family_density_and_one_page(template_id):
    template = library.template(template_id)
    assert (template.family, template.density) == GOLDEN_META[template_id]
    assert template.page_count == 1 == len(template.pages)
    assert template.page_side == "either"
    assert template.version == "2"
    assert template.style_version == "1"
    assert template.owner == f"{template_id}@1"
    assert template.content_box == (14.0, 14.0, 166.0, 222.0)
    # kinds and sections are pinned per template (L-d): the v0.3 reference
    # carries neither
    assert template.kinds == GOLDEN_KINDS[template_id]
    assert (template.section.token, template.section.style) == GOLDEN_SECTIONS[template_id]


def test_the_golden_rectangles_are_the_v03_millimetres():
    # The golden scoping of PR-23 (L-c, Z1) on the merged tree: the pinned
    # table also names the authored pages of PR-24, so the golden view of it
    # is what the ten golden geometries are compared against.
    golden_rects = {key: rect for key, rect in GOLDEN_RECTS.items() if key[0] in GOLDEN_IDS}
    found = {
        (template.id, slot.id): (slot.rect.x, slot.rect.y, slot.rect.w, slot.rect.h)
        for template in golden_templates()
        for slot in template.page().slots
    }
    assert found == golden_rects


def test_the_library_rectangles_are_the_pinned_millimetres():
    """The ten golden geometries, the authored pages of PR-24 and, since
    PR-25, the story and book pages: every rectangle of the library is
    pinned here, on every page of a template (the second page of a spread
    included)."""
    found = {
        (template.id, slot.id): (slot.rect.x, slot.rect.y, slot.rect.w, slot.rect.h)
        for template in library.templates().values()
        for page in template.pages
        for slot in page.slots
    }
    assert found == GOLDEN_RECTS


# The pairing of a decor slot's kind and its catalogue type is the LOADER's
# (K7 5): a kind that disagrees with its decor_type is refused at load, and
# the tests read the pairing from there instead of pinning their own copy.
KIND_DECOR_TYPES = library.KIND_DECOR_TYPES


def test_the_golden_rules_are_the_v03_lines_of_the_template():
    # The golden scoping of PR-23 (L-c, Z1) on the merged tree: the pinned
    # table also names the authored pages of PR-24, so the golden view of it
    # is what the ten golden rules are compared against.
    golden_decor = {key: line for key, line in GOLDEN_DECOR.items() if key[0] in GOLDEN_IDS}
    found = {
        (template.id, decoration.id): (
            decoration.rect.x,
            decoration.rect.y,
            decoration.rect.right,
            decoration.rect.bottom,
        )
        for template in golden_templates()
        for decoration in template.page().decorations
    }
    assert found == golden_decor
    for template in golden_templates():
        for decoration in template.page().decorations:
            assert decoration.kind == "rule"
            assert decoration.z_index == 5
            assert decoration.owner == template.owner


def test_the_rules_are_the_pinned_lines_of_their_templates():
    found = {
        (template.id, decoration.id): (
            decoration.rect.x,
            decoration.rect.y,
            decoration.rect.right,
            decoration.rect.bottom,
        )
        for template in library.templates().values()
        for page in template.pages
        for decoration in page.decorations
    }
    assert found == GOLDEN_DECOR
    for template in library.templates().values():
        for decoration in template.page().decorations:
            assert decoration.owner == template.owner
            if template.id in ALL_IDS:
                assert decoration.kind == "rule" and decoration.decor_type is None
                assert decoration.z_index == 5
            elif decoration.kind == "rule":
                # the plain rules of PR-24's pages name no type; the pages
                # of PR-25 name D08
                assert decoration.decor_type in (None, "D08"), (template.id, decoration.id)
            else:
                assert KIND_DECOR_TYPES.get(decoration.kind) == decoration.decor_type, (
                    template.id,
                    decoration.id,
                )
            # the layer (review v2, J2): a typed decor slot sits on the
            # catalogue's fixed z; an untyped rule keeps its authored one
            if decoration.decor_type is not None:
                from travelbook.artwork.decor.library import DECORS

                assert decoration.z_index == DECORS[decoration.decor_type].z_order


def test_every_golden_slot_is_required_at_z_ten_and_raster_slots_carry_dpi():
    for template_id in ALL_IDS:
        for slot in library.template(template_id).page().slots:
            assert slot.required is True
            if slot.label is not None:
                # the one authored exception: the label of the generated
                # scene rides above the scene it labels (ruling C)
                assert slot.z_index == 11
            else:
                assert slot.z_index == 10
            if slot.is_text:
                assert slot.min_dpi is None
            elif slot.is_raster:
                assert slot.min_dpi == 300
                assert slot.fit in library.FITS
            else:
                assert slot.is_vector
                assert slot.min_dpi is None  # a warning target, not demanded of vectors
                if slot.fit is not None:
                    assert slot.fit in library.FITS


def test_every_content_slot_is_required_at_z_ten_and_raster_slots_carry_dpi():
    for template in golden_templates():
        for slot in template.page().slots:
            assert slot.required is True
            if slot.label is not None:
                # the one authored exception: the label of the generated
                # scene rides above the scene it labels (ruling C)
                assert slot.z_index == 11
            else:
                assert slot.z_index == 10
            if slot.is_text:
                assert slot.min_dpi is None
            elif slot.is_raster:
                assert slot.min_dpi == 300
                assert slot.fit in library.FITS
            else:
                assert slot.is_vector
                assert slot.min_dpi is None  # a warning target, not demanded of vectors
                if slot.fit is not None:
                    assert slot.fit in library.FITS


def test_a_pr24_slot_is_required_when_every_variant_carries_it():
    """The variant rule of PR-24: a slot a declared variant omits is optional
    content that lives in the variants naming it; the loader refuses a slot
    no variant carries and a variant missing a required slot at load."""
    for template_id in NEW_IDS:
        template = library.template(template_id)
        for slot in template.page().slots:
            if slot.label is not None:
                assert slot.z_index == 11
            else:
                assert slot.z_index == 10
            if slot.is_text:
                assert slot.min_dpi is None
                assert slot.style in library.styles()
            elif slot.is_raster:
                assert slot.min_dpi == 300
                assert slot.fit in library.FITS
            else:
                assert slot.is_vector
                assert slot.min_dpi is None
                if slot.fit is not None:
                    assert slot.fit in library.FITS
            everywhere = all(slot.id in variant.slots for variant in template.variants)
            assert slot.required is (not template.variants or everywhere)


def test_the_style_tokens_of_v03_are_the_shared_table():
    expected = {
        "title": ("Serif", "noto/NotoSerif-Regular.ttf", 30.0, 34.0, "#263f35"),
        "title_small": ("Serif", "noto/NotoSerif-Regular.ttf", 24.0, 29.0, "#263f35"),
        "body": ("Serif", "noto/NotoSerif-Regular.ttf", 11.0, 16.0, "#383e36"),
        "intro": ("SerifI", "noto/NotoSerif-Italic.ttf", 13.0, 18.0, "#69573e"),
        "caption": ("Sans", "lato/Lato-Regular.ttf", 9.5, 13.0, "#4b5549"),
        "quote": ("SerifI", "noto/NotoSerif-Italic.ttf", 23.0, 29.0, "#965e42"),
        "literary": ("Serif", "noto/NotoSerif-Regular.ttf", 15.0, 23.0, "#383e36"),
        "episode": ("Serif", "noto/NotoSerif-Regular.ttf", 13.0, 19.0, "#383e36"),
        "small": ("Sans", "lato/Lato-Regular.ttf", 8.5, 11.0, "#756a58"),
    }
    found = {
        token: (style.font, style.file, style.pt, style.leading, style.color)
        for token, style in library.styles().items()
    }
    assert found == expected


def test_every_style_token_a_slot_names_is_the_pinned_typography():
    """Over the whole library, not the golden ten only (the fourth round's
    D6): every slot of every document names a token the shared table
    carries."""
    for template_id in LIBRARY_IDS:
        for slot in library.template(template_id).page().slots:
            if slot.style is not None:
                assert slot.style in library.styles()


def test_the_v03_pairs_that_needed_no_migration_stay_the_cartesian_truth():
    assert library.template("V00").slot("title").pairs == (("T01", "title"), ("T10", "title"))
    assert library.template("V00").slot("hero").pairs == (("V01", "hero"), ("V07", "hero"))
    assert library.template("A01").slot("hero").pairs == (("V01", "hero"),)
    assert library.template("A01").slot("d1").pairs == tuple(
        (component_type, "detail") for component_type in DETAIL_TYPES
    )
    assert library.template("A03").slot("d1").pairs == tuple(
        (component_type, "collection") for component_type in DETAIL_TYPES
    )
    assert library.template("S05").slot("panel2").pairs == (("V09", "panel_2"),)
    assert library.template("S02").slot("context").pairs == (("V01", "context"),)
    assert library.template("S02").slot("context_label").pairs == (("T04", "caption"),)
    assert library.template("S03").slot("scene").pairs == (("V08", "scene"),)
    assert library.template("A03").slot("favorite").pairs == (("I03", "favorite"),)
    assert library.template("A03").slot("sensory").pairs == (("I02", "sensory"),)
    assert library.template("S01").slot("caption").pairs == (
        ("T03", "caption"),
        ("T04", "caption"),
        ("T05", "caption"),
    )
    assert library.template("S05").slot("beat1").pairs == (("T04", "caption"), ("T05", "caption"))


def test_the_fits_and_styles_of_v03_are_kept():
    assert library.template("V00").slot("hero").fit == "contain"
    assert library.template("A01").slot("hero").fit == "cover"
    assert library.template("A01").slot("header").fit == "contain"
    assert library.template("V00").slot("title").style == "title"
    assert library.template("V00").slot("cap").style == "body"
    assert library.template("S04").slot("story").style == "literary"
    assert library.template("S06").slot("h1").style == "title_small"
    assert library.template("A03").slot("impression").style == "caption"
    assert library.template("S06").slot("story").style == "episode"


def test_a_caption_is_bound_to_the_slot_it_captions():
    """Over the whole library, not the golden ten only (the fourth round's
    D6): every caption slot of every document is bound to its subject."""
    for template_id in LIBRARY_IDS:
        for slot in library.template(template_id).page().slots:
            if slot.takes_role("caption"):
                assert slot.same_subject_as is not None


def test_the_label_of_the_generated_scene_is_a_slot_the_template_owns():
    """Ruling C and N2: the specification says "S03 scene labeled", and the
    label is a slot of the page that the template itself fills -- both
    languages of its words, no accepted pairs, no binding, nothing a
    component must fill. The renderer of PR-28 draws it."""
    template = library.template("S03")
    slot = template.slot("scene_label")
    assert slot is not None
    assert slot.owned is True
    assert slot.pairs == ()
    assert slot.same_subject_as is None
    assert slot.label == {
        "ru": "Сцена восстановлена как иллюстрация",
        "en": "Scene recreated as an illustration",
    }
    assert slot.style == "small"  # the meta style, small
    assert slot in template.variant_slots()
    scene = template.slot("scene")
    # it sits over the lower edge of the scene, permitted, the text on top
    assert slot.rect.overlaps(scene.rect)
    assert scene.permits == ("scene_label",)
    assert slot.z_index > scene.z_index
    assert library.problems() == ()


def test_a_label_without_one_language_is_a_schema_violation(tmp_path):
    document = json.loads((TEMPLATES_DIR / "S03.json").read_bytes())
    document["id"] = "F61"
    del document["pages"][0]["slots"][2]["label"]["en"]  # scene_label is the third slot
    path = tmp_path / "label.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert codes_of(path) == ["schema_violation"]


@pytest.mark.parametrize("value", [None, "words", 3])
def test_a_label_that_is_not_an_object_is_a_schema_violation(tmp_path, value):
    """Found by the third review (N1): without a type, the schema ignored a
    label that is not an object and the loader crashed on it instead of
    reporting. The null, the string and the number are named at the member,
    and nothing raises."""
    document = json.loads((TEMPLATES_DIR / "S03.json").read_bytes())
    document["id"] = "F76"
    document["pages"][0]["slots"][2]["label"] = value
    path = tmp_path / "label.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    (problem,) = library.problems([path])
    assert problem.code == "schema_violation"
    assert problem.path == "$.pages[0].slots[2].label"


def test_an_owned_slot_declares_no_pairs_and_no_binding(tmp_path):
    """N2: ownership is exclusive. A labelled slot that also asks for a
    component, binds itself by subject, scope or memory, scopes its roles,
    or would be droppable is a schema violation (Z2 adds the three binding
    members of the third round's ruling)."""
    base = json.loads((TEMPLATES_DIR / "S03.json").read_bytes())
    broken = {
        "with_pairs": lambda slot: slot.__setitem__("accepted_pairs", [["T04", "caption"]]),
        "with_binding": lambda slot: slot.__setitem__("same_subject_as", "scene"),
        "with_scope": lambda slot: slot.__setitem__("same_scope_as", "scene"),
        "with_memory": lambda slot: slot.__setitem__("same_memory_as", "scene"),
        "with_roles": lambda slot: slot.__setitem__("same_subject_roles", ["caption"]),
        "droppable": lambda slot: slot.__setitem__("required", False),
    }
    for name, change in broken.items():
        document = json.loads(json.dumps(base))
        document["id"] = f"F8{len(name)}"
        change(document["pages"][0]["slots"][2])
        path = tmp_path / f"{name}.json"
        path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
        assert codes_of(path) == ["schema_violation"], name


def test_an_owned_slot_carrying_a_fit_without_a_dpi_is_refused(tmp_path):
    """Z2: a fit names a raster or a vector slot, with or without a dpi
    beside it -- the label slot of S03 carries neither. F78 carries both;
    this is the fit-alone shape."""
    document = json.loads((TEMPLATES_DIR / "S03.json").read_bytes())
    document["id"] = "F86"
    document["pages"][0]["slots"][2]["fit"] = "contain"
    path = tmp_path / "fit_alone.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert codes_of(path) == ["label_not_text"]


def test_the_label_closure_runs_both_ways():
    """L-j: a variant that carries the generated slot a label sits over
    carries the label, and a label is never carried without its slot."""
    codes = codes_of(FIXTURES / "case_label_variants.json")
    assert codes == ["missing_required_slot", "variant_dangling_target"]


def test_the_label_rule_holds_per_variant_of_the_label():
    """The merge ruling MG2: a labelled slot's hosts and strangers are the
    slots of the VARIANTS that carry it, never all the slots of the page.
    A label over a non-generated slot of its own variant is refused; a
    non-generated slot that is only an alternate on the page (S08's
    `context` against `scene`) is no stranger, and the spread loads. The
    label sits over the same rect on both variants here, so the page-level
    view alone cannot tell the two cases apart."""
    assert codes_of(FIXTURES / "case_label_alternate.json") == ["label_not_over_generated"]
    template = library.template("S08")
    label = template.slot("scene_label", page=1)
    context = template.slot("context", page=1)
    assert label.owned is True
    assert label.rect.overlaps(context.rect)  # the page-level stranger
    assert library.problems() == ()  # and yet the spread loads
    scene_variant = template.variant_slots("scene", page=1)
    assert sorted(slot.id for slot in scene_variant) == ["scene", "scene_label"]


def test_a_label_may_live_in_no_variant_when_its_slot_is_nowhere():
    path = FIXTURES / "case_label_closure_positive.json"
    assert library.problems([path]) == ()
    template = library.load([path]).get("F82")
    assert [slot.id for slot in template.variant_slots("with_scene")] == [
        "title",
        "scene",
        "scene_label",
    ]
    assert [slot.id for slot in template.variant_slots("text_only")] == ["title"]


def test_a_label_over_two_alternate_generated_slots_loads():
    """The fifth round's N4: a label's hosts are the slots of the VARIANTS
    that carry it -- the merge ruling MG2's own rule -- never all the slots
    of the page. A label that rides one generated slot of each of two
    alternate variants (each variant carries exactly one of its hosts)
    loads; the refused half of the same rule, a label over a non-generated
    slot of its own variant, is the ``label_alternate`` case of the refusal
    table."""
    path = FIXTURES / "case_label_alternate_generated.json"
    assert library.problems([path]) == ()
    template = library.load([path]).get("F97")
    assert [slot.id for slot in template.variant_slots("scene_choice")] == [
        "scene",
        "scene_label",
    ]
    assert [slot.id for slot in template.variant_slots("panel_choice")] == [
        "panel",
        "scene_label",
    ]


def test_the_free_area_of_a_slot_excludes_the_band_of_the_text_over_it():
    """N5: a text a raster slot permits reserves its rectangle. On S03 the
    label band is at the bottom, so the scene keeps its upper part; where a
    band crosses the middle, what is left is above and below it."""
    template = library.template("S03")
    upper, sliver = library.free_area(template, "scene")
    # the label band stops 2 mm short of the scene's lower edge: what is
    # left is the upper part and that sliver
    assert (upper.x, upper.y, upper.w, upper.h) == (14.0, 61.0, 152.0, 72.0)
    assert (sliver.x, sliver.y, sliver.w, sliver.h) == (14.0, 147.0, 152.0, 2.0)
    (whole,) = library.free_area(template, "story")
    assert (whole.x, whole.y, whole.w, whole.h) == (14.0, 158.0, 152.0, 64.0)
    loaded = library.load([FIXTURES / "case_text_over_image.json"])
    above, below = library.free_area(loaded.get("F74"), "hero")
    assert (above.x, above.y, above.w, above.h) == (14.0, 50.0, 100.0, 60.0)
    assert (below.x, below.y, below.w, below.h) == (14.0, 140.0, 100.0, 10.0)


def test_the_free_area_answers_for_the_variant_asked():
    """Z4: the bands are the text slots the variant chooses. In the variant
    that carries no label, the scene of the F82-like template keeps its
    whole rect; where the label is chosen, the band is reserved."""
    loaded = library.load([FIXTURES / "case_label_closure_positive.json"])
    template = loaded.get("F82")
    (whole,) = library.free_area(template, "scene", variant_id="text_only")
    assert (whole.x, whole.y, whole.w, whole.h) == (14.0, 61.0, 152.0, 88.0)
    banded = library.free_area(template, "scene", variant_id="with_scene")
    assert [(piece.y, piece.h) for piece in banded] == [(61.0, 72.0), (147.0, 2.0)]
    with pytest.raises(library.UnknownVariant):
        library.free_area(template, "scene", variant_id="nowhere")


# -- the migrations of contracts/MIGRATION_NOTES.md ------------------------


def test_v00_cap_takes_t02_only_as_intro_and_the_impression_stays_t05():
    cap = library.template("V00").slot("cap")
    assert cap.pairs == (
        ("T03", "caption"),
        ("T04", "caption"),
        ("T05", "caption"),
        ("T05", "impression"),
        ("T02", "intro"),
    )
    # the v0.3 binding is role-scoped: the cap shares the hero's subject for
    # the caption role only, as the reference carries it
    assert cap.same_subject_roles == ("caption",)
    assert cap.takes_role("caption")


def test_a01_and_a02_impression_take_t05_or_explicit_t02_intro():
    expected = (("T05", "impression"), ("T02", "intro"))
    assert library.template("A01").slot("impression").pairs == expected
    assert library.template("A02").slot("impression").pairs == expected


def test_a03_impression_is_an_actual_t05_and_no_rating_is_added():
    assert library.template("A03").slot("impression").pairs == (("T05", "impression"),)
    for slot in slots_of("A03"):
        assert not slot.takes_type("I01")
        assert not slot.takes_type("T02")


def test_an_impression_is_never_taken_from_anything_but_t05():
    """Over the whole library, not the golden ten only (the fourth round's
    D6): no document takes an impression from any type but T05."""
    for template_id in LIBRARY_IDS:
        for slot in library.template(template_id).page().slots:
            for component_type, role in slot.pairs:
                if role == "impression":
                    assert component_type == "T05"


def test_s06_episode_titles_keep_t10_title_and_bind_to_the_two_memory_scopes():
    h1 = library.template("S06").slot("h1")
    h2 = library.template("S06").slot("h2")
    assert h1.pairs == (("T10", "title"),)
    assert h2.pairs == (("T10", "title"),)
    # the first episode title is bound to the first memory scope (its story),
    # the second to the second, and the two are distinct
    assert h1.same_memory_as == "story"
    assert h2.same_memory_as == "story2"
    assert library.template("S06").slot("story").pairs == (("T07", "story"),)
    assert library.template("S06").slot("story2").pairs == (("T07", "story_2"),)
    assert h1.same_memory_as != h2.same_memory_as


def test_no_generic_episode_title_role_was_introduced():
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        assert "episode_title" not in path.read_text(encoding="utf-8")


def test_no_gastronomy_label_is_left_anywhere_in_the_package():
    for path in sorted((Path(library.__file__).parent).rglob("*")):
        if path.is_file():
            text = path.read_bytes().decode("utf-8", errors="replace").casefold()
            assert "гастрон" not in text
            assert "gastron" not in text


def test_a_section_is_a_token_for_the_plan_not_a_label():
    for template_id in GOLDEN_IDS:
        section = library.template(template_id).section
        assert section is not None
        assert section.token in library.SECTION_TOKENS
        assert section.style in library.styles()


# -- what the validator refuses (synthetic fixtures) -----------------------


def test_the_refusal_fixtures_are_labelled_synthetic():
    fixtures = sorted(FIXTURES.glob("case_*.json"))
    assert len(fixtures) >= 18
    for path in fixtures:
        document = json.loads(path.read_bytes())
        # case_description_missing.json is the one fixture that may not carry
        # the label: the missing description is the refusal under test
        if path.name != "case_description_missing.json":
            assert document["description"].startswith("SYNTHETIC TEST ONLY"), path.name


# Every refusal case: the fixture stem and the one code the validator names.
REFUSED_CASES = (
    ("unknown_type", "unknown_type"),
    ("role_not_allowed", "role_not_allowed"),
    ("outside_page", "slot_outside_page"),
    ("outside_content_box", "slot_outside_content_box"),
    ("bad_rect", "bad_rect"),
    ("unpermitted_overlap", "unpermitted_overlap"),
    ("z_conflict", "z_conflict"),
    ("text_overlap", "text_overlap_refused"),
    ("text_obscured", "text_obscured"),
    ("decor_over_text", "decor_over_text"),
    ("decor_over_subject", "decor_over_subject"),
    ("caption_missing", "caption_target_missing"),
    ("caption_not_image", "caption_target_not_image"),
    ("caption_without_subject", "caption_without_subject"),
    ("same_subject_missing", "same_subject_target_missing"),
    ("same_scope_missing", "same_scope_target_missing"),
    ("same_memory_missing", "same_memory_target_missing"),
    ("same_subject_cycle", "same_subject_cycle"),
    ("memory_conflict", "memory_group_conflict"),
    ("page_count", "page_count_mismatch"),
    ("bad_page_side", "bad_page_side"),
    ("missing_required_slot", "missing_required_slot"),
    ("slot_in_no_variant", "slot_in_no_variant"),
    ("variant_dangling", "variant_dangling_target"),
    ("schema_violation", "schema_violation"),
    ("duplicate_slot_id", "duplicate_slot_id"),
    ("style_missing", "style_missing"),
    ("unknown_style_token", "unknown_style_token"),
    ("permit_target_missing", "permit_target_missing"),
    ("bad_unit_kind", "bad_unit_kind"),
    ("bad_density", "bad_density"),
    ("bad_section", "bad_section"),
    ("bad_margins", "bad_margins"),
    ("decor_outside_page", "decor_outside_page"),
    ("bad_decor_rect", "bad_decor_rect"),
    ("duplicate_variant_id", "duplicate_variant_id"),
    ("duplicate_variant_of_empty", "duplicate_variant_id"),
    ("reserved_variant_id", "reserved_variant_id"),
    ("unknown_variant_slot", "unknown_variant_slot"),
    ("bad_fit", "bad_fit"),
    ("bad_binding_role", "bad_binding_role"),
    ("fit_missing", "fit_missing"),
    ("dpi_missing", "dpi_missing"),
    ("description_missing", "schema_violation"),
    ("duplicate_slot_across_pages", "duplicate_slot_id"),
    ("bad_fit_text", "bad_fit"),
    ("memory_subject_conflict", "memory_subject_conflict"),
    ("bad_source_window", "bad_source_window"),
    ("overlapping_source_windows", "overlapping_source_windows"),
    ("same_asset_missing", "same_asset_target_missing"),
    ("same_asset_bound_without_window", "same_asset_needs_window"),
    ("same_asset_target_without_window", "same_asset_needs_window"),
    ("source_window_aspect", "source_window_aspect"),
    ("service_kind", "service_kind_refused"),
    ("kinds_missing", "kinds_missing"),
    ("bad_decor_type", "bad_decor_type"),
    ("bad_decor_kind", "bad_decor_kind"),
    ("decor_z_authored", "decor_z_authored"),
    ("decor_z_missing", "decor_z_missing"),
    ("decor_needs_box", "decor_needs_box"),
    ("frame_too_tight", "frame_too_tight"),
    ("memory_swapped", "memory_subject_conflict"),
    ("label_on_raster", "label_not_text"),
    ("label_over_photo", "label_not_over_generated"),
    ("label_alternate", "label_not_over_generated"),
    ("label_too_long", "label_does_not_fit"),
    ("empty_variant", "empty_variant"),
    ("style_on_raster", "wrong_kind_member"),
    ("dpi_on_text", "wrong_kind_member"),
)

# Codes whose one test stands outside the table, with the test that covers them.
DEDICATED_CASES = {
    "decoration_pair_refused": "test_a_decoration_pair_is_refused_and_alone",
    "mixed_slot_kinds": "test_a_slot_of_two_kinds_is_refused_and_alone",
    "bad_style_table": "test_a_broken_style_table_is_refused_with_its_own_code",
    "bad_style_entry": "test_a_broken_style_entry_is_refused_with_its_own_code",
    "duplicate_template_id": "test_a_duplicate_template_id_is_refused",
    "unreadable_json": "test_an_unreadable_file_is_refused",
    "missing_template_file": "test_a_library_that_lacks_any_must_carry_file_stops_the_start",
}


@pytest.mark.parametrize("case,code", REFUSED_CASES)
def test_a_refused_case_is_refused_with_exactly_its_code(case, code):
    path = FIXTURES / f"case_{case}.json"
    with pytest.raises(LibraryError) as raised:
        library.load([path])
    assert {problem.code for problem in raised.value.problems} == {code}
    assert codes_of(path) == [code]


def test_every_code_the_module_docstring_names_has_its_own_test():
    """The module docstring claims each backticked refusal code has its own
    test. Found by the second independent review (M2): the claim named
    ``fit_missing`` and ``dpi_missing`` while no test covered them. The
    claim checks itself here: the codes the docstring names must be exactly
    the codes these tests cover, so a new code without a test fails. The
    sixth round's P6: the dedicated map is true AND resolved -- its values
    are looked up below, and a renamed test fails this one (the map's
    ``missing_template_file`` row named a golden-only test that existed
    nowhere)."""
    doc = library.__doc__ or ""
    claimed = doc.partition("The codes, each with its own test:")[2]
    claimed = claimed.partition("An id no variant declares")[0]
    found = set(re.findall(r"``([a-z0-9_]+)``", claimed))
    covered = {code for _case, code in REFUSED_CASES} | set(DEDICATED_CASES)
    assert found == covered
    # the sixth round's P6: the dedicated map is RESOLVED -- every value is
    # looked up by name, so a test renamed or deleted away fails here
    # instead of leaving the map pointing into the void.
    for name in DEDICATED_CASES.values():
        assert callable(globals()[name]), name


def test_a_decoration_pair_is_refused_and_alone():
    codes = codes_of(FIXTURES / "case_decoration_pair.json")
    assert codes == ["decoration_pair_refused"]


def test_a_slot_of_two_kinds_is_refused_and_alone():
    codes = codes_of(FIXTURES / "case_mixed_slot_kinds.json")
    assert codes == ["mixed_slot_kinds"]


def test_the_kind_of_a_slot_follows_the_declared_production_not_the_prefix():
    """Found by the second independent review (L7): whether a slot demands
    ``min_dpi`` followed the first letter of the type id. It follows the
    production the catalogue declares: V11 is a vector map, though its id
    starts with V, and asks for neither a fit nor a dpi."""
    path = FIXTURES / "case_vector_map.json"
    assert library.problems([path]) == ()
    slot = library.load([path]).get("F60").slot("map")
    assert slot.is_vector and not slot.is_raster and not slot.is_text
    assert slot.min_dpi is None and slot.fit is None
    # the declaration, not the letter, decides for every type
    from travelbook.catalog import rules as catalog_rules

    for component_type, rule in catalog_rules.rules().items():
        kind = library.slot_kind(component_type)
        if rule.production == "text":
            assert kind == "text", component_type
        elif rule.production in library.RASTER_PRODUCTIONS:
            assert kind == "raster", component_type
        elif rule.production == "vector":
            assert kind == "vector", component_type
        else:
            assert kind == "template", component_type


def test_a_broken_style_table_is_refused_with_its_own_code():
    codes = codes_of(FIXTURES / "case_image_only.json", styles=FIXTURES / "bad_styles_table.json")
    assert codes == ["bad_style_table"]


def test_a_broken_style_entry_is_refused_with_its_own_code():
    codes = codes_of(FIXTURES / "case_image_only.json", styles=FIXTURES / "bad_styles_entry.json")
    assert codes == ["bad_style_entry"]


def test_a_style_table_of_another_generation_is_refused(tmp_path):
    """L-k: the version of styles.json was read by nothing. The table the
    documents are set against is of the pinned generation or of none."""
    table = json.loads(library.STYLES.read_bytes())
    table["version"] = "2"
    path = tmp_path / "styles.json"
    path.write_bytes(json.dumps(table, ensure_ascii=False).encode("utf-8"))
    assert codes_of(FIXTURES / "case_image_only.json", styles=path) == ["bad_style_table"]


def test_a_boolean_is_no_size_and_an_unknown_member_is_named_where_it_is(tmp_path):
    """L-g: ``pt: true`` passed as a number (a boolean is an int), and the
    schema paths of the style table lacked their ``.styles``."""
    table = json.loads(library.STYLES.read_bytes())
    body = table["styles"]["body"] | {"pt": True}
    document = {"version": "1", "styles": table["styles"] | {"body": body}}
    path = tmp_path / "styles.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert codes_of(FIXTURES / "case_image_only.json", styles=path) == ["bad_style_entry"]
    unknown = {
        "version": "1",
        "styles": table["styles"] | {"body": table["styles"]["body"] | {"colour": "#111111"}},
    }
    path.write_bytes(json.dumps(unknown, ensure_ascii=False).encode("utf-8"))
    (problem,) = library.problems([FIXTURES / "case_image_only.json"], styles_path=path)
    assert problem.code == "schema_violation"
    assert problem.path == "$.styles.body"
    assert "'colour'" in problem.message


def test_a_style_entry_of_a_wrong_shape_is_named_and_never_raised(tmp_path):
    """Found by the second independent review (M3): a string entry, an entry
    without a file and a non-numeric size crashed the validator instead of
    reporting. Each is reported as one ``bad_style_entry`` and the table is
    built from the well-formed entries only."""
    table = json.loads((library.STYLES).read_bytes())
    broken = {
        "a_string_instead_of_an_entry": "Serif",
        "an_entry_without_a_file": {
            name: value for name, value in table["styles"]["body"].items() if name != "file"
        },
        "a_size_that_is_no_number": table["styles"]["body"] | {"pt": "big"},
    }
    for name, entry in broken.items():
        document = {"version": "1", "styles": table["styles"] | {name: entry}}
        path = tmp_path / f"{name}.json"
        path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
        # `problems` reports the entry and builds no Style from it; before the
        # fix it raised instead of reporting
        assert codes_of(FIXTURES / "case_image_only.json", styles=path) == ["bad_style_entry"]


def test_a_permitted_overlap_loads_and_keeps_its_z_order():
    path = FIXTURES / "case_permitted_overlap.json"
    assert library.problems([path]) == ()
    loaded = library.load([path])
    hero = loaded.get("F08").slot("hero")
    inset = loaded.get("F08").slot("inset")
    assert hero.permits == ("inset",)
    assert hero.z_index != inset.z_index
    assert hero.rect.overlaps(inset.rect)


def test_a_box_decoration_below_a_slot_loads_and_above_it_is_refused():
    """A decoration lies below every slot it crosses (ruling for L5): the
    same box below the text slot loads, above it is refused."""
    below = FIXTURES / "case_decor_box_below.json"
    assert library.problems([below]) == ()
    above = FIXTURES / "case_decor_box_above.json"
    assert codes_of(above) == ["decor_over_text"]


def test_a_vertical_rule_through_a_slot_is_refused_and_a_rule_on_a_border_loads():
    """A rule that runs strictly inside a slot crosses it; a rule on the
    border of a slot covers nothing and crosses nothing (ruling for L5)."""
    assert codes_of(FIXTURES / "case_decor_rule_vertical.json") == ["decor_over_subject"]
    path = FIXTURES / "case_decor_rule_on_border.json"
    assert library.problems([path]) == ()
    template = library.load([path]).get("F73")
    rule = template.page().decorations[0]
    assert rule.rect.y == template.slot("hero").rect.y


def test_text_above_a_permitted_image_loads():
    """The one way a text may share area with an image: a permit, and the
    text on top (ruling for L5)."""
    path = FIXTURES / "case_text_over_image.json"
    assert library.problems([path]) == ()
    loaded = library.load([path]).get("F74")
    text, image = loaded.slot("caption"), loaded.slot("hero")
    assert text.rect.overlaps(image.rect)
    assert image.permits == ("caption",)
    assert text.z_index > image.z_index


def test_an_empty_variant_is_refused_at_load():
    """Found by the second independent review (L9) and ruled by the third
    (L-i): an empty variant was accepted as a choice that selects nothing.
    It is refused with its own code -- a padding page is PR-25's own
    template kind, not a variant."""
    assert codes_of(FIXTURES / "case_empty_variant.json") == ["empty_variant"]


def test_an_empty_variant_is_a_choice_that_selects_nothing():
    """The merge ruling MG1 decides the collision of the two lanes: an
    empty variant is the PADDING FAMILY's alone. P04's `padding` choice
    loads and selects nothing -- a book page that carries nothing is a
    real choice -- and the same empty variant on a content template (this
    fixture, family `test_case`) is still refused `empty_variant` at
    load, PR-24's rule unchanged."""
    padding = library.template("P04")
    assert "padding" in padding.variant_ids()
    assert padding.variant_slots("padding") == ()
    assert codes_of(FIXTURES / "case_empty_variant.json") == ["empty_variant"]


def test_a_template_without_variants_keeps_the_one_implicit_default():
    template = library.template("V00")
    assert template.variants == ()
    assert template.variant_ids() == ("default",)
    assert [slot.id for slot in template.variant_slots()] == [
        slot.id for slot in template.page().slots
    ]


def test_declared_variants_replace_the_default_entirely():
    """Found by the second independent review (M1): a template that declares
    variants offered the implicit ``default`` too, and ``default`` was never
    validated as a layout."""
    template = library.load([FIXTURES / "case_variant_split_overlap.json"]).get("F32")
    assert template.variant_ids() == ("a_only", "b_only")
    with pytest.raises(library.UnknownVariant) as raised:
        template.variant_slots("default")
    assert raised.value.code == "unknown_variant"
    # the bare call asks for the same non-existent choice
    with pytest.raises(library.UnknownVariant):
        template.variant_slots()


def test_a_complete_variant_loads_and_selects_its_slots():
    path = FIXTURES / "case_variant_complete.json"
    assert library.problems([path]) == ()
    loaded = library.load([path])
    template = loaded.get("F21")
    assert template.variant_ids() == ("wide",)
    assert [slot.id for slot in template.variant_slots("wide")] == ["title", "hero"]
    with pytest.raises(library.UnknownVariant):
        template.variant_slots("default")


def test_an_unknown_variant_id_is_an_error_not_an_empty_choice():
    path = FIXTURES / "case_variant_complete.json"
    template = library.load([path]).get("F21")
    with pytest.raises(library.UnknownVariant) as raised:
        template.variant_slots("narrow")
    assert raised.value.code == "unknown_variant"
    assert "F21" in str(raised.value)


def test_a_spread_has_two_pages_and_a_side_has_one(tmp_path):
    spread = FIXTURES / "case_two_page.json"
    assert library.problems([spread]) == ()
    template = library.load([spread]).get("F30")
    assert len(template.pages) == template.page_count == 2
    # a spread that claims one page is refused, as a side that claims two is
    document = json.loads(spread.read_bytes())
    document["page_count"] = 1
    with pytest.raises(LibraryError) as raised:
        library.load([_write_tmp(document, tmp_path)])
    assert {p.code for p in raised.value.problems} == {"page_count_mismatch"}


def test_a_side_with_two_pages_is_refused(tmp_path):
    """Found by the second independent review (L13): the spread test's
    comment promised the case of a side that carries two pages, and no test
    ran it."""
    document = json.loads((FIXTURES / "case_two_page.json").read_bytes())
    document["id"] = "F69"
    document["page_side"] = "either"
    path = _write_tmp(document, tmp_path, "side_two_pages.json")
    assert codes_of(path) == ["page_count_mismatch"]


def _write_tmp(document, directory, name="broken.json"):
    """A mutated document, written into the test's own temporary directory
    and nowhere else."""
    path = directory / name
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    return path


def test_a_variant_selects_slots_across_the_pages_of_a_spread():
    template = library.load([FIXTURES / "case_two_page_variant.json"]).get("F31")
    assert library.problems([FIXTURES / "case_two_page_variant.json"]) == ()
    assert [slot.id for slot in template.variant_slots("main", page=1)] == ["verso_title"]
    assert [slot.id for slot in template.variant_slots("rich", page=1)] == [
        "verso_title",
        "verso_hero",
    ]
    assert [slot.id for slot in template.variant_slots("main", page=0)] == ["title", "hero", "cap"]


def test_overlapping_slots_may_live_in_different_variants():
    path = FIXTURES / "case_variant_split_overlap.json"
    assert library.problems([path]) == ()
    template = library.load([path]).get("F32")
    assert template.slot("a").rect.overlaps(template.slot("b").rect)
    assert [slot.id for slot in template.variant_slots("a_only")] == ["title", "a"]
    assert [slot.id for slot in template.variant_slots("b_only")] == ["title", "b"]


def test_a_variant_is_closed_under_its_bound_targets():
    codes = codes_of(FIXTURES / "case_variant_dangling.json")
    assert codes == ["variant_dangling_target"]


def test_every_slot_belongs_to_at_least_one_variant():
    codes = codes_of(FIXTURES / "case_slot_in_no_variant.json")
    assert codes == ["slot_in_no_variant"]


def test_a_refusal_names_the_file_and_the_json_path():
    problems = library.problems([FIXTURES / "case_unknown_type.json"])
    (problem,) = problems
    assert problem.file.endswith("case_unknown_type.json")
    assert problem.path.startswith("$.pages[0].slots[0]")
    assert problem.as_json()["code"] == "unknown_type"


def test_a_refusal_names_no_absolute_path(tmp_path):
    """Found by the second independent review (L10): the file of a problem
    is named from the root of the repository, never absolutely."""
    (problem,) = library.problems([FIXTURES / "case_unknown_type.json"])
    assert problem.file == "tests/fixtures/templates/case_unknown_type.json"
    assert not problem.file.startswith(("/", "C:"))
    assert library.template("V00").path == "travelbook/publishing/templates/V00.json"
    # a file outside the repository is named, not placed
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{ not json")
    (problem,) = library.problems([outside])
    assert problem.file == "outside.json"


def test_a_document_of_another_version_is_refused(tmp_path):
    """L-e: the schema pins the version as a constant; a v1 document is a
    schema violation, never read as current."""
    document = json.loads((TEMPLATES_DIR / "V00.json").read_bytes())
    document["id"] = "F86"
    document["version"] = "1"
    path = tmp_path / "v1.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert codes_of(path) == ["schema_violation"]


def test_a_document_that_names_a_member_twice_is_refused(tmp_path):
    """Found by the second independent review (L11): a duplicate key was
    read silently as its last value."""
    bad = tmp_path / "twice.json"
    bad.write_bytes(b'{"id": "F64", "id": "F65", "version": "2"}')
    assert codes_of(bad) == ["unreadable_json"]
    # a duplicate nested two levels deep is refused as well
    nested = tmp_path / "nested.json"
    nested.write_bytes(
        b'{"version": "2", "pages": [{"slots": [], "slots": []}], "id": "F67",'
        b' "family": "test_case", "description": "SYNTHETIC TEST ONLY",'
        b' "kinds": ["topic"], "page_side": "either", "page_count": 1,'
        b' "density": "low", "style_version": "1"}'
    )
    assert codes_of(nested) == ["unreadable_json"]


def test_a_library_error_carries_its_problems():
    paths = [FIXTURES / "case_unknown_type.json", FIXTURES / "case_bad_rect.json"]
    with pytest.raises(LibraryError) as raised:
        library.load(paths)
    assert len(raised.value.problems) == 2
    assert "2 problems" in str(raised.value)
    # the string carries the sentences, so a broken start-up says why (L-f)
    assert "is not a component type" in str(raised.value)
    assert "no positive width and height" in str(raised.value)


def test_a_duplicate_template_id_is_refused(tmp_path):
    document = json.loads((TEMPLATES_DIR / "V00.json").read_bytes())
    document["description"] = "SYNTHETIC TEST ONLY: a copy of V00 with the same id."
    copy = tmp_path / "copy.json"
    copy.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    codes = {problem.code for problem in library.problems([TEMPLATES_DIR / "V00.json", copy])}
    assert "duplicate_template_id" in codes


def test_an_unreadable_file_is_refused(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"{ not json")
    codes = {problem.code for problem in library.problems([bad])}
    assert codes == {"unreadable_json"}


def test_an_unreadable_path_names_nothing_of_the_machine(tmp_path):
    """L-f: the sentence of a refusal carries no OS error and no path of the
    machine it ran on."""
    (problem,) = library.problems([tmp_path])
    assert problem.code == "unreadable_json"
    assert problem.file == tmp_path.name
    assert str(tmp_path) not in problem.message
    assert "\\" not in problem.message and ":\\" not in problem.message


def test_a_nonfinite_number_is_refused(tmp_path):
    document = json.loads((TEMPLATES_DIR / "V00.json").read_bytes())
    document["pages"][0]["slots"][0]["rect_mm"][2] = float("nan")
    bad = tmp_path / "nan.json"
    bad.write_text(json.dumps(document), encoding="utf-8")  # writes a NaN literal
    assert codes_of(bad) == ["unreadable_json"]


# -- the golden comparison against the copied reference (always, CI too) ----

REFERENCE = handoff.FIXTURES / "templates.json"

# The accepted type-role pairs, template by template and slot by slot: the
# complete table of what every slot of the library takes.
TITLE_PAIRS = (("T01", "title"), ("T10", "title"))
CAPTION_PAIRS = (("T03", "caption"), ("T04", "caption"), ("T05", "caption"))
DETAIL_PAIRS = tuple((component_type, "detail") for component_type in DETAIL_TYPES)
COLLECTION_PAIRS = tuple((component_type, "collection") for component_type in DETAIL_TYPES)

GOLDEN_PAIRS = {
    ("V00", "title"): TITLE_PAIRS,
    ("V00", "hero"): (("V01", "hero"), ("V07", "hero")),
    ("V00", "cap"): (*CAPTION_PAIRS, ("T05", "impression"), ("T02", "intro")),
    ("A01", "title"): TITLE_PAIRS,
    ("A01", "header"): (("V06", "header_art"),),
    ("A01", "hero"): (("V01", "hero"),),
    ("A01", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A01", "d1"): DETAIL_PAIRS,
    ("A01", "d1_caption"): CAPTION_PAIRS,
    ("A01", "d2"): DETAIL_PAIRS,
    ("A01", "d2_caption"): CAPTION_PAIRS,
    ("A02", "title"): TITLE_PAIRS,
    ("A02", "header"): (("V06", "header_art"),),
    ("A02", "hero"): (("V01", "hero"),),
    ("A02", "d1"): DETAIL_PAIRS,
    ("A02", "d1_caption"): CAPTION_PAIRS,
    ("A02", "d2"): DETAIL_PAIRS,
    ("A02", "d2_caption"): CAPTION_PAIRS,
    ("A02", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A03", "title"): TITLE_PAIRS,
    ("A03", "d1"): COLLECTION_PAIRS,
    ("A03", "c1"): CAPTION_PAIRS,
    ("A03", "d2"): COLLECTION_PAIRS,
    ("A03", "c2"): CAPTION_PAIRS,
    ("A03", "favorite"): (("I03", "favorite"),),
    ("A03", "d3"): COLLECTION_PAIRS,
    ("A03", "c3"): CAPTION_PAIRS,
    ("A03", "impression"): (("T05", "impression"),),
    ("A03", "sensory"): (("I02", "sensory"),),
    ("S01", "title"): TITLE_PAIRS,
    ("S01", "hero"): (("V01", "hero"),),
    ("S01", "story"): (("T07", "story"),),
    ("S01", "detail"): DETAIL_PAIRS,
    ("S01", "caption"): CAPTION_PAIRS,
    ("S02", "title"): TITLE_PAIRS,
    ("S02", "context"): (("V01", "context"),),
    ("S02", "context_label"): (("T04", "caption"),),
    ("S02", "story"): (("T07", "story"),),
    ("S03", "title"): TITLE_PAIRS,
    ("S03", "scene"): (("V08", "scene"),),
    # the template's own label slot: it declares no pairs and no binding
    ("S03", "scene_label"): (),
    ("S03", "story"): (("T07", "story"),),
    ("S04", "title"): TITLE_PAIRS,
    ("S04", "story"): (("T07", "story"),),
    ("S05", "title"): TITLE_PAIRS,
    ("S05", "panel1"): (("V09", "panel_1"),),
    ("S05", "beat1"): (("T04", "caption"), ("T05", "caption")),
    ("S05", "panel2"): (("V09", "panel_2"),),
    ("S05", "beat2"): (("T04", "caption"), ("T05", "caption")),
    ("S05", "panel3"): (("V09", "panel_3"),),
    ("S05", "beat3"): (("T04", "caption"), ("T05", "caption")),
    ("S06", "title"): TITLE_PAIRS,
    ("S06", "h1"): (("T10", "title"),),
    ("S06", "story"): (("T07", "story"),),
    ("S06", "h2"): (("T10", "title"),),
    ("S06", "story2"): (("T07", "story_2"),),
    # The authored pages of PR-24, in the same complete table.
    ("V01", "title"): TITLE_PAIRS,
    ("V01", "hero_full"): (("V01", "hero"),),
    ("V01", "hero_cap"): (("V01", "hero"),),
    ("V01", "cap"): (*CAPTION_PAIRS, ("T05", "impression"), ("T02", "intro")),
    ("V02", "title"): TITLE_PAIRS,
    ("V02", "p1w"): COLLECTION_PAIRS,
    ("V02", "p1w_cap"): CAPTION_PAIRS,
    ("V02", "p2w"): COLLECTION_PAIRS,
    ("V02", "p2w_cap"): CAPTION_PAIRS,
    ("V02", "p1"): COLLECTION_PAIRS,
    ("V02", "p1_cap"): CAPTION_PAIRS,
    ("V02", "p2"): COLLECTION_PAIRS,
    ("V02", "p2_cap"): CAPTION_PAIRS,
    ("V02", "p3_wide"): COLLECTION_PAIRS,
    ("V02", "p3w_cap"): CAPTION_PAIRS,
    ("V02", "p3"): COLLECTION_PAIRS,
    ("V02", "p3_cap"): CAPTION_PAIRS,
    ("V02", "p4"): COLLECTION_PAIRS,
    ("V02", "p4_cap"): CAPTION_PAIRS,
    ("A04", "title"): TITLE_PAIRS,
    ("A04", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A04", "hero"): (("V01", "hero"),),
    ("A04", "d1"): DETAIL_PAIRS,
    ("A04", "d1_caption"): CAPTION_PAIRS,
    ("A05", "title"): TITLE_PAIRS,
    ("A05", "hero"): (("V01", "hero"),),
    ("A05", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A06", "title"): TITLE_PAIRS,
    ("A06", "hero"): (("V01", "hero"), ("V07", "hero")),
    ("A06", "d1"): DETAIL_PAIRS,
    ("A06", "d1_caption"): CAPTION_PAIRS,
    ("A06", "d2"): DETAIL_PAIRS,
    ("A06", "d2_caption"): CAPTION_PAIRS,
    ("A07", "title"): TITLE_PAIRS,
    ("A07", "hero"): (("V01", "hero"),),
    ("A07", "cap"): CAPTION_PAIRS,
    ("A07", "note"): (("T05", "impression"), ("T02", "intro")),
    ("A07", "meta"): (("T09", "meta"),),
    ("A08", "header"): (("V06", "header_art"),),
    ("A08", "title"): TITLE_PAIRS,
    ("A08", "title_high"): TITLE_PAIRS,
    ("A08", "hero"): (("V01", "hero"),),
    ("A08", "hero_tall"): (("V01", "hero"),),
    ("C01", "title"): TITLE_PAIRS,
    ("C01", "i1"): COLLECTION_PAIRS,
    ("C01", "i1_cap"): CAPTION_PAIRS,
    ("C01", "i2"): COLLECTION_PAIRS,
    ("C01", "i2_cap"): CAPTION_PAIRS,
    ("C02", "title"): TITLE_PAIRS,
    ("C02", "i1"): COLLECTION_PAIRS,
    ("C02", "c1"): CAPTION_PAIRS,
    ("C02", "i2"): COLLECTION_PAIRS,
    ("C02", "c2"): CAPTION_PAIRS,
    ("C02", "i3"): COLLECTION_PAIRS,
    ("C02", "c3"): CAPTION_PAIRS,
    ("C02", "i4"): COLLECTION_PAIRS,
    ("C02", "c4"): CAPTION_PAIRS,
    ("I01P", "title"): TITLE_PAIRS,
    ("I01P", "subject"): (("V01", "detail"),),
    ("I01P", "subject_cap"): CAPTION_PAIRS,
    ("I01P", "rating"): (("I01", "rating"), ("I02", "sensory"), ("I03", "favorite")),
    ("I01P", "impression"): (("T05", "impression"),),
    # The authored pages of PR-25, in the same complete table.
    ("S07", "continuation_plain"): (("T07", "story"),),
    ("S07", "continuation_quote"): (("T07", "story"),),
    ("S07", "continuation_speech"): (("T07", "story"),),
    ("S07", "continuation_narrow"): (("T07", "story"),),
    ("S07", "quote"): (("T06", "quote"),),
    ("S07", "speech"): (("T08", "speech"),),
    ("S07", "character"): (("V05", "detail"),),
    ("S07", "character_cap"): CAPTION_PAIRS,
    ("S08", "title"): TITLE_PAIRS,
    ("S08", "story"): (("T07", "story"),),
    ("S08", "context"): (("V01", "context"),),
    ("S08", "context_label"): CAPTION_PAIRS,
    ("S08", "scene"): (("V08", "scene"),),
    ("S08", "scene_label"): (),
    ("I02P", "title"): TITLE_PAIRS,
    ("I02P", "chart"): (("I04", "number"), ("I07", "chart"), ("I09", "comparison")),
    ("I02P", "note"): (("T05", "impression"), ("T02", "intro")),
    ("I02P", "edition"): (("T09", "meta"),),
    ("I03P", "title"): TITLE_PAIRS,
    ("I03P", "source"): (("V01", "detail"),),
    ("I03P", "source_cap"): CAPTION_PAIRS,
    ("I03P", "palette"): (("I06", "palette"),),
    ("I03P", "palette_note"): (("T05", "sensory"), ("T02", "intro")),
    ("I03P", "subject"): (("V01", "detail"),),
    ("I03P", "subject_cap"): CAPTION_PAIRS,
    ("I03P", "callout"): (("I05", "callout"),),
    ("I03P", "process"): (("I08", "process"),),
    ("I03P", "proc_note"): (("T05", "impression"), ("T02", "intro")),
    ("M01", "title"): TITLE_PAIRS,
    ("M01", "map"): (("V11", "map"),),
    ("M01", "map_cap"): CAPTION_PAIRS,
    ("M01", "notes"): (("T05", "impression"), ("T02", "intro")),
    ("M01", "edition"): (("T09", "meta"),),
    ("M01", "places"): (("T02", "intro"), ("T09", "meta")),
    ("D01P", "title"): TITLE_PAIRS,
    ("D01P", "artifact"): (("V12", "artifact"),),
    ("D01P", "artifact_cap"): CAPTION_PAIRS,
    ("D01P", "photo"): COLLECTION_PAIRS,
    ("D01P", "photo_cap"): CAPTION_PAIRS,
    ("D01P", "photo1"): COLLECTION_PAIRS,
    ("D01P", "photo1_cap"): CAPTION_PAIRS,
    ("D01P", "photo2"): COLLECTION_PAIRS,
    ("D01P", "photo2_cap"): CAPTION_PAIRS,
    ("D01P", "note"): (("T05", "impression"), ("T02", "intro")),
    ("D01P", "edition"): (("T09", "meta"),),
    ("P01", "title_big"): TITLE_PAIRS,
    ("P01", "subtitle"): (("T02", "intro"),),
    ("P01", "meta"): (("T09", "meta"),),
    ("P01", "title_center"): TITLE_PAIRS,
    ("P02", "phrase"): (("T10", "pull"),),
    ("P02", "final_quote"): (("T06", "quote"),),
    ("P02", "phrase_center"): (("T10", "pull"),),
    ("P03", "credits"): (("T05", "impression"),),
    ("P03", "edition"): (("T09", "meta"),),
    ("P04", "note"): (("T05", "impression"),),
    ("P05", "pan_left"): (("V07", "scene"),),
    ("P05", "pan_left_full"): (("V07", "scene"),),
    ("P05", "pan_right"): (("V07", "scene"),),
    ("P05", "pan_right_full"): (("V07", "scene"),),
    ("P05", "pan_cap"): CAPTION_PAIRS,
    ("P05", "whole_cap"): CAPTION_PAIRS,
}

# The target of every binding a slot of the library carries:
# (same_subject_as, same_subject_roles, same_memory_as, same_scope_as).
GOLDEN_BINDINGS = {
    ("V00", "cap"): ("hero", ("caption",), None, None),
    ("A01", "d1_caption"): ("d1", (), None, None),
    ("A01", "d2_caption"): ("d2", (), None, None),
    ("A02", "d1_caption"): ("d1", (), None, None),
    ("A02", "d2_caption"): ("d2", (), None, None),
    ("A03", "c1"): ("d1", (), None, None),
    ("A03", "c2"): ("d2", (), None, None),
    ("A03", "c3"): ("d3", (), None, None),
    ("A03", "favorite"): ("d2", (), None, None),
    ("A03", "sensory"): ("impression", (), None, None),
    ("S01", "caption"): ("detail", (), None, None),
    ("S02", "context_label"): ("context", (), None, None),
    ("S05", "beat1"): ("panel1", (), None, None),
    ("S05", "beat2"): ("panel2", (), None, None),
    ("S05", "beat3"): ("panel3", (), None, None),
    ("S06", "h1"): (None, (), "story", None),
    ("S06", "h2"): (None, (), "story2", None),
    ("S06", "story"): ("h1", (), None, None),
    ("S06", "story2"): ("h2", (), None, None),
    # The authored bindings of PR-24's pages, in the same complete table.
    ("V01", "cap"): ("hero_cap", ("caption",), None, None),
    ("V02", "p1w_cap"): ("p1w", (), None, None),
    ("V02", "p2w_cap"): ("p2w", (), None, None),
    ("V02", "p1_cap"): ("p1", (), None, None),
    ("V02", "p2_cap"): ("p2", (), None, None),
    ("V02", "p3w_cap"): ("p3_wide", (), None, None),
    ("V02", "p3_cap"): ("p3", (), None, None),
    ("V02", "p4_cap"): ("p4", (), None, None),
    ("A04", "d1_caption"): ("d1", (), None, None),
    ("A06", "d1_caption"): ("d1", (), None, None),
    ("A06", "d2_caption"): ("d2", (), None, None),
    ("A07", "cap"): ("hero", (), None, None),
    ("C01", "i1_cap"): ("i1", (), None, None),
    ("C01", "i2_cap"): ("i2", (), None, None),
    ("C02", "c1"): ("i1", (), None, None),
    ("C02", "c2"): ("i2", (), None, None),
    ("C02", "c3"): ("i3", (), None, None),
    ("C02", "c4"): ("i4", (), None, None),
    ("I01P", "subject_cap"): ("subject", (), None, None),
    ("I01P", "rating"): ("subject", (), None, None),
    ("I01P", "impression"): ("subject", (), None, None),
    # The authored bindings of PR-25's pages, in the same complete table.
    ("S07", "character_cap"): ("character", (), None, None),
    ("S08", "context_label"): ("context", (), None, None),
    ("I02P", "note"): ("chart", (), None, None),
    ("I03P", "source_cap"): ("source", (), None, None),
    ("I03P", "palette_note"): ("source", (), None, None),
    ("I03P", "subject_cap"): ("subject", (), None, None),
    ("I03P", "callout"): ("subject", (), None, None),
    ("M01", "map_cap"): ("map", (), None, None),
    ("D01P", "artifact_cap"): ("artifact", (), None, None),
    ("D01P", "photo_cap"): ("photo", (), None, None),
    ("D01P", "photo1_cap"): ("photo1", (), None, None),
    ("D01P", "photo2_cap"): ("photo2", (), None, None),
    ("P05", "pan_cap"): ("pan_right", (), None, None),
    ("P05", "whole_cap"): ("pan_left_full", (), None, None),
}

# The asset bindings: the slots that show another slot's component, with
# the slot they show -- the two windows of each panorama variant.
GOLDEN_ASSET_BINDINGS = {
    ("P05", "pan_right"): "pan_left",
    ("P05", "pan_right_full"): "pan_left_full",
}

# The six slots that contracts/MIGRATION_NOTES.md moves away from the
# reference's type x role reading, and what the migration accepts instead.
MIGRATED_PAIRS = {
    ("V00", "cap"): (*CAPTION_PAIRS, ("T05", "impression"), ("T02", "intro")),
    ("A01", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A02", "impression"): (("T05", "impression"), ("T02", "intro")),
    ("A03", "impression"): (("T05", "impression"),),
    ("S06", "h1"): (("T10", "title"),),
    ("S06", "h2"): (("T10", "title"),),
}

# The slots this pull request adds to the reference geometry (ruling C):
# the label of the generated scene of S03, an authored addition.
ADDED_SLOTS: dict[str, tuple[str, ...]] = {"S03": ("scene_label",)}


def test_the_copied_reference_is_the_handoff_file():
    """The copy the comparison reads is the registered copy: byte for byte
    the handoff's contracts/templates.json, its hash pinned in the baseline."""
    digest = handoff.sha256(REFERENCE)
    assert digest == handoff.baseline()["contracts/templates.json"]
    assert handoff.COPIES["contracts/templates.json"] == ("tests/fixtures/handoff/templates.json")


def test_the_ten_documents_match_the_copied_reference():
    """Found by the second independent review (M4): the comparison with the
    reference ran only where a developer had set TRAVELBOOK_HANDOFF_DIR. The
    registered copy is compared always: geometry, the style and the mode of
    every slot, and the accepted pairs, with the migrated and the added
    slots in explicit tables. The reference carries the ten v0.3 pages; the
    documents PR-24 added are additions the comparison does not judge."""
    reference = json.loads(REFERENCE.read_bytes())
    assert reference["page_mm"] == [180, 240]
    assert reference["safe_mm"] == [14, 14, 166, 222]
    assert len(reference["templates"]) == 10 == len(GOLDEN_IDS)
    assert {tref["id"] for tref in reference["templates"]} == set(ALL_IDS)
    assert set(ALL_IDS) <= set(library.templates())
    assert len(library.templates()) == len(LIBRARY_IDS)
    for tref in reference["templates"]:
        template = library.template(tref["id"])
        assert template is not None, tref["id"]
        assert (template.family, template.density, template.page_count) == (
            tref["family"],
            tref["density"],
            tref["page_count"],
        )
        added = ADDED_SLOTS.get(tref["id"], ())
        assert {slot.id for slot in template.page().slots} == (
            {slot["id"] for slot in tref["slots"]} | set(added)
        ), tref["id"]
        for ref in tref["slots"]:
            slot = template.slot(ref["id"])
            assert slot is not None, (tref["id"], ref["id"])
            assert (slot.rect.x, slot.rect.y, slot.rect.w, slot.rect.h) == tuple(ref["rect_mm"]), (
                tref["id"],
                ref["id"],
            )
            # the v0.3 reference carries a style token or a mode per slot
            assert slot.style == ref.get("style"), (tref["id"], ref["id"])
            assert slot.fit == ref.get("mode"), (tref["id"], ref["id"])
            if (tref["id"], ref["id"]) in MIGRATED_PAIRS:
                assert slot.pairs == MIGRATED_PAIRS[(tref["id"], ref["id"])], ref["id"]
            else:
                assert slot.pairs == tuple(
                    (component_type, ref["role"]) for component_type in ref["types"]
                ), (tref["id"], ref["id"])
            # the subject bindings are the reference's own (L-d): every
            # target and its role scope is the v0.3 file's
            assert slot.same_subject_as == ref.get("same_subject_as"), (tref["id"], ref["id"])
            only_for = ref.get("same_subject_as_only_for_role")
            assert slot.same_subject_roles == ((only_for,) if only_for else ()), (
                tref["id"],
                ref["id"],
            )
        rules = {d.id: d for d in template.page().decorations}
        assert len(rules) == len(tref.get("decor", []))
        for index, corners in enumerate(tref.get("decor", []), start=1):
            rule = rules[f"rule_{index}"]
            assert (rule.rect.x, rule.rect.y, rule.rect.right, rule.rect.bottom) == tuple(
                corners
            ), (tref["id"], index)


def test_golden_pairs_name_the_accepted_pairs_of_every_slot():
    """The complete table: no slot of the library takes a pair that
    GOLDEN_PAIRS does not name, and it names no slot that does not exist.
    Every page of a template is read, the second page of a spread
    included. The golden scoping (L-c, Z1) compares the ten golden slots
    against the golden view of the table, which on the merged tree also
    names the authored pages of PR-24."""
    golden_found = {
        (template.id, slot.id): slot.pairs
        for template in golden_templates()
        for slot in template.page().slots
    }
    assert golden_found == {
        key: pairs for key, pairs in GOLDEN_PAIRS.items() if key[0] in GOLDEN_IDS
    }
    found = {
        (template.id, slot.id): slot.pairs
        for template in library.templates().values()
        for page in template.pages
        for slot in page.slots
    }
    assert found == GOLDEN_PAIRS


def test_golden_bindings_name_the_target_of_every_binding():
    """Every slot that binds itself to another slot, to a memory scope or to
    a scope is in the table, and the table names no unbound slot. Every page
    of a template is read, the second page of a spread included. The asset
    bindings (``same_asset_as``, the windows of one panorama) are pinned
    beside them, in their own table. The golden scoping (L-c, Z1) compares
    the ten golden slots against the golden view of the table, which on the
    merged tree also names the authored pages of PR-24."""
    golden_found = {}
    for template in golden_templates():
        for slot in template.page().slots:
            if (
                slot.same_subject_as is not None
                or slot.same_memory_as is not None
                or slot.same_scope_as is not None
                or slot.same_subject_roles
            ):
                golden_found[(template.id, slot.id)] = (
                    slot.same_subject_as,
                    slot.same_subject_roles,
                    slot.same_memory_as,
                    slot.same_scope_as,
                )
    assert golden_found == {
        key: binding for key, binding in GOLDEN_BINDINGS.items() if key[0] in GOLDEN_IDS
    }
    found = {}
    assets = {}
    for template in library.templates().values():
        for page in template.pages:
            for slot in page.slots:
                if (
                    slot.same_subject_as is not None
                    or slot.same_memory_as is not None
                    or slot.same_scope_as is not None
                    or slot.same_subject_roles
                ):
                    found[(template.id, slot.id)] = (
                        slot.same_subject_as,
                        slot.same_subject_roles,
                        slot.same_memory_as,
                        slot.same_scope_as,
                    )
                if slot.same_asset_as is not None:
                    assets[(template.id, slot.id)] = slot.same_asset_as
    assert found == GOLDEN_BINDINGS
    assert assets == GOLDEN_ASSET_BINDINGS


def test_the_schema_ranges_agree_with_the_loader():
    """Found by the second independent review (L4): the schema let a
    page_count up to 400 and eight pages through while the loader refuses
    anything but one page, or the two of a spread. The two shapes a
    ``rect_mm`` can take -- a slot box and the corners of a decoration --
    are documented where they differ."""
    schema = json.loads((TEMPLATES_DIR / "library.schema.json").read_bytes())
    assert schema["$id"] == f"urn:travelbook:template:v{library.VERSION}"
    assert schema["properties"]["version"]["const"] == library.VERSION
    page_count = schema["properties"]["page_count"]
    assert (page_count["minimum"], page_count["maximum"]) == (1, 2)
    assert schema["properties"]["pages"]["maxItems"] == 2
    assert "width, height" in schema["$defs"]["slot"]["properties"]["rect_mm"]["description"]
    assert "two corners" in schema["$defs"]["decoration"]["properties"]["rect_mm"]["description"]


# -- the small surface around the library ----------------------------------


def test_the_memory_bindings_of_s06_form_two_distinct_scopes():
    template = library.template("S06")
    groups = {
        slot.id: slot.same_memory_as
        for slot in template.page().slots
        if slot.same_memory_as is not None
    }
    assert groups == {"h1": "story", "h2": "story2"}
    story, story2 = template.slot("story"), template.slot("story2")
    assert story.takes_role("story") and story2.takes_role("story_2")
    assert story.same_subject_as == "h1"
    assert story2.same_subject_as == "h2"
