"""The preflight of PR-28: every rule a NAMED finding, and the findings
are facts the caller decides on.

The rules are exercised one by one, on small plans the planner itself
built (so the stored plan walks like a real one):

* the plan itself: a blocked plan is ``plan_blocked``;
* the slots: a required slot of the chosen variant without a placement is
  ``slot_missing``, a placement whose candidate has no content is
  ``component_missing``, two slots of the choice overlapping unpermitted
  are ``slot_overlap`` -- and S03's permitted pair (the label over the
  scene) draws none;
* the glyphs: a character the pinned face carries no glyph for is
  ``missing_glyph``;
* the long words: ``word_too_wide`` and ``too_many_lines``, in the
  renderer's own measurement, in Russian and in English;
* the resolution: a source below its slot's ``min_dpi`` is a ``low_ppi``
  warning, and a ``ppi_below_min`` refusal where the hard gate is on;
* after the render: ``page_count_mismatch``, ``page_size_mismatch`` and
  ``unembedded_font`` name a result that lies about the plan;
* ``refuse`` raises on the first refusal and never on a warning.
"""

import pytest
from PIL import Image

from tests.test_templates_matcher import SAMPLE_TEXTS, a_candidate, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.publishing import library, matcher, planner, preflight, render

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))


def whole_book(units: tuple[planner.PlannedUnit, ...]):
    """A whole book of the units asked, with every placed candidate filled
    from the sample texts (a raster from one plain picture)."""
    {unit.unit.id: unit.candidates for unit in units}
    wrapped = (
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=pool_for(library.template("P01")),
        ),
        *units,
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=pool_for(library.template("P02")),
        ),
    )
    book = planner.plan_book(wrapped, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    everything = {candidate.id: candidate for unit in wrapped for candidate in unit.candidates}
    fills: dict[str, render.Fill] = {}
    for layout in book.layouts:
        template = library.template(layout.template_id)
        for placement in layout.placements:
            if placement.candidate_id in fills:
                continue
            slot = template.find_slot(placement.slot_id)
            assert slot is not None
            if slot.is_raster:
                fills[placement.candidate_id] = render.Fill(
                    kind="raster", image=Image.new("RGB", (3000, 2000))
                )
            else:
                candidate = everything[placement.candidate_id]
                fills[placement.candidate_id] = render.Fill(
                    kind="text", text=SAMPLE_TEXTS[candidate.type]
                )
    return book, fills


def story_unit(story_candidate=None) -> planner.PlannedUnit:
    pool = (
        (a_candidate("story-1", "T07", "story"), a_candidate("title-1", "T01", "title"))
        if story_candidate is None
        else (story_candidate, a_candidate("title-1", "T01", "title"))
    )
    return planner.PlannedUnit(
        unit=matcher.Unit(id="unit:story", kind="episode", preference=("S04",)),
        candidates=pool,
    )


def codes(findings) -> set[str]:
    return {finding.code for finding in findings}


def refusals(findings) -> list:
    return [finding for finding in findings if finding.severity == preflight.REFUSAL]


# -- the plan itself ---------------------------------------------------------


def test_a_blocked_plan_is_a_refusal():
    book = planner.plan_book(
        (
            planner.PlannedUnit(
                unit=matcher.Unit(id="unit:topic", kind="topic"),
                candidates=pool_for(library.template("A01")),
            ),
        ),
        cap=80,
        profile=PROFILE,
    )
    assert book.blocked is True  # no opening, no closing
    findings = preflight.check(book, fills={}, language="ru")
    assert "plan_blocked" in codes(findings)
    assert refusals(findings)


# -- the slots ---------------------------------------------------------------


def a_story_book():
    """The whole book of one story unit pinned to S04."""
    return whole_book((story_unit(),))


def _without_placement(book: planner.BookPlan, slot_id: str):
    """The plan as the service rebuilds it, with one placement taken away:
    the shape a lie about the layout would take."""

    class _StoredPlacement:
        def __init__(self, placement):
            self.slot_id = placement.slot_id
            self.page = placement.page
            self.candidate_id = placement.candidate_id
            self.ready = placement.ready
            self.window = placement.window
            self.cut = placement.cut
            self.ppi = placement.ppi

    class _StoredLayout:
        def __init__(self, layout):
            self.unit_id = layout.unit_id
            self.template_id = layout.template_id
            self.variant_id = layout.variant_id
            self.page_index = layout.page_index
            self.page_count = layout.page_count
            self.placements = tuple(
                _StoredPlacement(placement)
                for placement in layout.placements
                if placement.slot_id != slot_id
            )

    class _StoredPage:
        def __init__(self, page):
            self.index = page.index
            self.template_id = page.template_id
            self.variant_id = page.variant_id
            self.unit_id = page.unit_id
            self.role = page.role

    class _Stored:
        def __init__(self):
            self.pages = [_StoredPage(page) for page in book.pages]
            self.layouts = [_StoredLayout(layout) for layout in book.layouts]
            self.blocked = book.blocked
            self.page_count = book.page_count
            self.input_hash = book.input_hash
            self.cap = book.cap

    return _Stored()


def test_a_required_slot_without_a_placement_is_a_refusal():
    book, fills = a_story_book()
    stored = _without_placement(book, "title")
    findings = preflight.check(stored, fills=fills, language="ru")
    assert "slot_missing" in codes(findings)


def test_an_unfilled_optional_content_slot_is_a_refusal_too():
    """Every content slot of the chosen variant that carries no placement is
    ``slot_missing``, whatever its ``required`` flag says: optional content
    means a separate variant, not a blank region (spec/04; F3a). S08's
    ``scene`` slot is ``required: false``; a choice that leaves it empty is
    refused all the same."""
    from tests.test_publishing_pages import fills_of, single_choice_plan

    plan = single_choice_plan("S08", "scene")
    stored = _without_placement(plan, "scene")
    findings = preflight.check(stored, fills=fills_of(plan), language="ru")
    assert "slot_missing" in codes(findings)
    assert refusals(findings)


def test_a_placement_without_content_is_a_refusal():
    book, fills, story = a_story_book_with_story_id()
    del fills[story]
    findings = preflight.check(book, fills=fills, language="ru")
    assert "component_missing" in codes(findings)


def a_story_book_with_story_id():
    book, fills = a_story_book()
    story = next(
        placement.candidate_id
        for layout in book.layouts
        if layout.unit_id == "unit:story"
        for placement in layout.placements
        if library.template(layout.template_id).find_slot(placement.slot_id).id == "story"
    )
    return book, fills, story


# -- the overlap rule --------------------------------------------------------


class _NoPermitSlot:
    """The slot as it would be authored without its permit."""

    def __init__(self, slot):
        self.id = slot.id
        self.rect = slot.rect
        self.pairs = slot.pairs
        self.required = slot.required
        self.z_index = slot.z_index
        self.style = slot.style
        self.label = slot.label
        self.owned = slot.owned
        self.source_window = slot.source_window
        self.fit = slot.fit
        self.min_dpi = slot.min_dpi
        self.is_text = slot.is_text
        self.is_raster = slot.is_raster
        self.is_vector = slot.is_vector
        self.permits = ()


class _NoPermitTemplate:
    """The template record with the permit taken off the scene slot."""

    def __init__(self, record):
        self._record = record

    def variant_ids(self):
        return self._record.variant_ids()

    def variant_slots(self, variant_id, page=0):
        return tuple(
            _NoPermitSlot(slot) if slot.id == "scene" else slot
            for slot in self._record.variant_slots(variant_id, page)
        )

    def page(self, index=0):
        return self._record.page(index)

    def find_slot(self, slot_id):
        return self._record.find_slot(slot_id)


def test_the_permitted_pair_draws_no_overlap_and_the_unpermitted_one_is_named(monkeypatch):
    """S03 draws the label over the scene with an explicit permit; the rule
    sees the permit and stays silent. With the permit taken off the same
    choice, the ACTUAL layout is refused."""
    scene = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:scene", kind="episode", preference=("S03",)),
        candidates=(
            a_candidate("title-1", "T01", "title"),
            a_candidate("scene-1", "V08", "scene"),
            a_candidate("story-1", "T07", "story"),
        ),
    )
    book, fills = whole_book((scene,))
    assert "slot_overlap" not in codes(preflight.check(book, fills=fills, language="ru"))
    original = library.template

    def without_permit(template_id):
        record = original(template_id)
        return _NoPermitTemplate(record) if template_id == "S03" else record

    monkeypatch.setattr(library, "template", without_permit)
    findings = preflight.check(book, fills=fills, language="ru")
    assert "slot_overlap" in codes(findings)


# -- the glyphs and the long words -------------------------------------------


def test_a_missing_glyph_in_a_text_is_a_refusal():
    book, fills, story = a_story_book_with_story_id()
    fills[story] = render.Fill(kind="text", text=f"{SAMPLE_TEXTS['T07']} 中")
    findings = preflight.check(book, fills=fills, language="ru")
    assert "missing_glyph" in codes(findings)


def test_the_template_s_own_words_set_in_both_languages():
    """S03's authored label and P03's stamp word exist in RU and EN: no
    ``label_missing`` either way (a language the template did not author is
    the renderer's own refusal, tested there)."""
    scene = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:scene", kind="episode", preference=("S03",)),
        candidates=(
            a_candidate("title-1", "T01", "title"),
            a_candidate("scene-1", "V08", "scene"),
            a_candidate("story-1", "T07", "story"),
        ),
    )
    book, fills = whole_book((scene,))
    for language in ("ru", "en"):
        assert "label_missing" not in codes(preflight.check(book, fills=fills, language=language))


def test_a_word_wider_than_its_box_is_named_in_both_scripts():
    book, fills, story = a_story_book_with_story_id()
    fills[story] = render.Fill(kind="text", text="Д" * 90)
    assert "word_too_wide" in codes(preflight.check(book, fills=fills, language="ru"))
    fills[story] = render.Fill(kind="text", text="D" * 120)
    assert "word_too_wide" in codes(preflight.check(book, fills=fills, language="en"))


def test_too_many_lines_is_named_in_both_scripts():
    book, fills, story = a_story_book_with_story_id()
    fills[story] = render.Fill(kind="text", text=" ".join(["слово слово слово"] * 120))
    assert "too_many_lines" in codes(preflight.check(book, fills=fills, language="ru"))
    fills[story] = render.Fill(kind="text", text=" ".join(["word word word"] * 120))
    assert "too_many_lines" in codes(preflight.check(book, fills=fills, language="en"))


# -- the resolution ----------------------------------------------------------


def a_hero_book() -> tuple[planner.BookPlan, dict[str, render.Fill], str]:
    """A book whose topic unit carries the A-family pool; the id of the
    hero's candidate."""
    a_candidate("hero-1", "V01", "hero")
    unit = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic", kind="topic"),
        candidates=pool_for(library.template("A01")),
    )
    book, fills = whole_book((unit,))
    hero_id = next(
        placement.candidate_id
        for layout in book.layouts
        if layout.unit_id == "unit:topic"
        for placement in layout.placements
        if placement.slot_id == "hero"
    )
    return book, fills, hero_id


def test_low_ppi_warns_in_the_proof_profile():
    book, fills, hero = a_hero_book()
    # A01's hero slot is 152 mm wide at min_dpi 300: 300 px is far below it
    fills[hero] = render.Fill(kind="raster", image=Image.new("RGB", (300, 200)))
    findings = preflight.check(book, fills=fills, language="ru", hard_ppi=False)
    assert "low_ppi" in codes(findings)
    assert "ppi_below_min" not in codes(findings)
    assert any(finding.severity == preflight.WARNING for finding in findings)


def test_the_hard_gate_makes_low_ppi_a_refusal():
    book, fills, hero = a_hero_book()
    fills[hero] = render.Fill(kind="raster", image=Image.new("RGB", (300, 200)))
    findings = preflight.check(book, fills=fills, language="ru", hard_ppi=True)
    assert "ppi_below_min" in codes(findings)


def test_a_source_at_its_slot_s_dpi_draws_no_finding():
    book, fills, hero = a_hero_book()
    # 152 mm at 300 ppi wants 1795 px; 1800 px is above it
    fills[hero] = render.Fill(kind="raster", image=Image.new("RGB", (1800, 1200)))
    findings = preflight.check(book, fills=fills, language="ru")
    assert "low_ppi" not in codes(findings)
    assert "ppi_below_min" not in codes(findings)


# -- after the render --------------------------------------------------------


def test_a_result_that_lies_about_the_plan_is_named():
    book, fills, _story = a_story_book_with_story_id()
    result = render.render_book(book, fills=fills, language="ru")
    assert preflight.check_result(result, book) == ()
    short = render.RenderResult(
        pdf=result.pdf,
        pages=result.pages[:-1],
        fonts=result.fonts,
        language=result.language,
        input_hash=result.input_hash,
    )
    assert "page_count_mismatch" in codes(preflight.check_result(short, book))
    resized = render.RenderResult(
        pdf=result.pdf,
        pages=(
            render.RenderedPage(
                index=result.pages[0].index,
                template_id=result.pages[0].template_id,
                variant_id=result.pages[0].variant_id,
                width_mm=210.0,
                height_mm=297.0,
                placements=(),
                texts=(),
            ),
        ),
        fonts=result.fonts,
        language=result.language,
        input_hash=result.input_hash,
    )
    findings = preflight.check_result(resized, book)
    assert {"page_size_mismatch", "page_count_mismatch"} <= codes(findings)
    stranger = render.RenderResult(
        pdf=result.pdf,
        pages=result.pages,
        fonts=("system/TimesNewRoman.ttf",),
        language=result.language,
        input_hash=result.input_hash,
    )
    assert "unembedded_font" in codes(preflight.check_result(stranger, book))


def test_refuse_raises_on_a_refusal_and_not_on_a_warning():
    warning = preflight.Finding(
        "low_ppi", 1, "hero", "the source shows 72.0 ppi", preflight.WARNING
    )
    preflight.refuse([warning])  # a warning is no refusal
    refusal = preflight.Finding("word_too_wide", 1, "story", "a word", preflight.REFUSAL)
    with pytest.raises(render.RenderRefusal) as caught:
        preflight.refuse([warning, refusal])
    assert caught.value.code == "word_too_wide"
