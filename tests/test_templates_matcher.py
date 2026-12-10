"""The deterministic slot matcher of PR-26: one narrative unit against one
template choice, no model call, no coordinates chosen.

The scenes the tests set up are the library's own pages (the ten golden
templates and the pages PR-24 and PR-25 add), read the way the template
battery reads them. What is pinned here:

* feasibility -- a ready text is measured through the pinned fonts
  (ReportLab's own ``TTFont`` objects of the pinned files, never
  ``registerFont``/``getFont``) at the slot's one size; overflow is named,
  never shrunk; a no-break space belongs to its word; a missing font is the
  named ``capacity.FontMissing``. A ready raster is judged on its type's
  aspect range and, on ``cover``, on the subjects the crop keeps. A
  component that does not exist yet is producible only when the availability
  profile says a producer stands behind its production;
* bindings -- subject captions compare subject, scope and story; a memory
  headline shares its story; a binding whose template governs one role
  leaves the others free;
* obligations -- every slot of the choice is filled, a must-use id is
  placed or the unit is named ``must_use_unplaceable``, the protected hero
  is tried first, and one component bound to both panorama windows is ONE
  use of the asset;
* the P05 crop -- the real crop of the asset's aspect is computed, and a
  protected subject must sit inside the window that shows it: the covering
  ``whole`` choice (centre line in the fold) is refused when a subject
  reaches the strip the disjoint sibling leaves out, and the disjoint
  ``windows`` choice warns instead;
* the search is bounded and its two failures are distinct: ``no_fit`` (the
  search exhausted, zero nodes when the prepass already knew) against
  ``search_limit`` (the node cap stopped it mid-search);
* the book's own pages are skipped by family (service and padding), a
  template that declares kinds takes no unit of another kind, and nothing
  sits in the 14 mm of paper the binding eats on either side of a fold;
* the ranking is deterministic: the L5-authorized forms first, then no
  immediate repeat, then recent template and family occurrences, then a
  density other than the last choice's, then the stable id -- and, within
  one template, the covering panorama before the disjoint one and the
  declared variant order after it;
* the template's own decorations are filled from ``artwork.decor`` through
  the package's ``placement`` at the layer the loader already read from the
  catalogue -- the sixteen authored boxes, never from content, never a z of
  the matcher's own.

The fill bound that keeps a contract's line range from leaving a slot
mostly empty (the M01 ``places_only`` defect the second review of PR-25
recorded) is pinned with its sweep over the whole library: the bound
refuses exactly one bounded pair and no other.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from reportlab.pdfbase import pdfmetrics

from tests.test_templates_library import ALL_IDS, BOOK_IDS, NEW_IDS
from travelbook.artwork.capabilities import Profile
from travelbook.artwork.decor.library import DECORS
from travelbook.artwork.graphics import callout_budget
from travelbook.artwork.graphics.base import Refusal, Slot
from travelbook.artwork.graphics.renderers import render_family
from travelbook.catalog import registry
from travelbook.publishing import capacity, library, matcher
from travelbook.publishing.library import Rect

# Ready raster sizes by type: the aspect the type's contract asks for, big
# enough for every slot's dpi to be a warning at most. V07 is the panorama
# source: 2:1, the narrow end of its 2:1-4:1 range.
RASTER_PX = {
    "V07": (4000, 2000),
}
DEFAULT_PX = (3000, 2000)
# Sample texts, one per text type -- generic words about nothing, sized to
# fit the narrowest slot that takes the type (the battery's own discipline).
SAMPLE_TEXTS = {
    "T01": "Заголовок",
    "T02": "Вступление о поездке",
    "T03": "Подпись",
    "T04": "Описание кадра",
    "T05": "Впечатление о месте",
    "T06": "Точная цитата из ответа",
    "T07": "История этой дороги",
    "T08": "Реплика в кадре",
    "T09": "51.5311, 46.0319",
    "T10": "Формулировка без цитаты",
}


def a_candidate(candidate_id, component_type, role, **fields):
    """One ready candidate of the type: pixels for a raster production, the
    sample text for a text one, bare for a vector -- the callout carries its
    note, which the gate refuses a ready I05 without."""
    rule = library.slot_kind(component_type)
    if rule == "text":
        return matcher.Candidate(
            id=candidate_id,
            type=component_type,
            role=role,
            ready=True,
            text=SAMPLE_TEXTS[component_type],
            **fields,
        )
    if rule == "raster":
        return matcher.Candidate(
            id=candidate_id,
            type=component_type,
            role=role,
            ready=True,
            width_px=RASTER_PX.get(component_type, DEFAULT_PX)[0],
            height_px=RASTER_PX.get(component_type, DEFAULT_PX)[1],
            **fields,
        )
    if component_type == "I05":
        return matcher.Candidate(
            id=candidate_id,
            type=component_type,
            role=role,
            ready=True,
            text="Вода была холоднее всякого воображения.",
            **fields,
        )
    return matcher.Candidate(id=candidate_id, type=component_type, role=role, ready=True, **fields)


def pool_for(template, per_pair=2):
    """A generous pool for one template: ready candidates for every
    (type, role) pair any of its choices asks for. Candidates of pairs the
    choice does not use stay unused; nothing here is semantic."""
    pairs = []
    for variant_id in template.variant_ids():
        for page in range(template.page_count):
            for slot in template.variant_slots(variant_id, page=page):
                if slot.owned:
                    continue
                for pair in slot.pairs:
                    if pair not in pairs:
                        pairs.append(pair)
    found = []
    for order, (component_type, role) in enumerate(pairs):
        for index in range(per_pair):
            found.append(
                a_candidate(f"{component_type}-{role}-{order}-{index}", component_type, role)
            )
    return tuple(found)


def the_unit(template, **fields):
    """A unit of the template's first declared kind."""
    return matcher.Unit(id="unit", kind=template.kinds[0], **fields)


def matched(result):
    return result.status == matcher.MATCHED


# -- the text metrics -------------------------------------------------------


def test_a_ready_text_is_measured_at_its_one_size_and_overflow_is_named():
    slot = library.template("V01").slot("title")
    assert matcher.text_fits(slot, "title", "Зима на Байкале: лёд и ветер") == (True, None)
    assert matcher.text_fits(slot, "title", "слово " * 12) == (False, "too_many_lines")
    long_word = "Б" * 40
    assert matcher.text_fits(slot, "title", long_word) == (False, "word_too_wide")


def test_an_overflowing_text_is_no_fit_not_a_smaller_type():
    """Overflow no shrink: a quote that needs more lines than P02's quote
    band holds leaves the band unfillable -- the matcher never accepts the
    text at a reduced size, and there is no blank region to leave."""
    template = library.template("P02")
    overflowing = matcher.Candidate(
        id="quote", type="T06", role="quote", ready=True, text="слово " * 40
    )
    phrase = matcher.Candidate(id="pull", type="T10", role="pull", ready=True, text="Дорога домой")
    results = matcher.match_unit(the_unit(template), template, (overflowing, phrase))
    by_variant = {result.variant_id: result for result in results}
    assert by_variant["with_quote"].status == matcher.NO_FIT
    assert by_variant["with_quote"].reason == "slot_unfillable"
    assert by_variant["with_quote"].nodes == 0
    assert matched(by_variant["phrase_only"])


def test_a_no_break_space_belongs_to_its_word():
    """The matcher's wrap keeps the discipline of the pinned measurer (the
    review's L-h): a pair joined by a no-break space is ONE word -- too wide
    where the same pair with a plain space wraps into two lines."""
    slot = library.template("V01").slot("title")
    spec = library.text_spec(slot, "title")
    face = matcher._face(spec.font_file, str(capacity.font_root()))
    word = "м"
    while matcher._width_mm(face, word * 2, spec.size_pt) <= spec.width_mm:
        word += "м"
    assert matcher.text_fits(slot, "title", word + "\u00a0" + word) == (False, "word_too_wide")
    assert matcher.text_fits(slot, "title", f"{word} {word}") == (True, None)


def test_a_missing_font_is_the_named_refusal_never_a_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(matcher.capacity, "font_root", lambda: tmp_path)
    slot = library.template("V01").slot("title")
    with pytest.raises(capacity.FontMissing):
        matcher.text_fits(slot, "title", "Зима")


def test_a_candidate_repr_carries_no_text():
    """The candidate's ``repr`` names the id, the type and the role -- never
    the text: a person's words must not reach a log by accident. The field
    itself keeps its value."""
    candidate = matcher.Candidate(
        id="cap", type="T03", role="caption", ready=True, text="Личная заметка путешественника"
    )
    assert "Личная заметка путешественника" not in repr(candidate)
    assert candidate.text == "Личная заметка путешественника"


def test_the_pinned_face_is_measured_without_the_name_registry(monkeypatch):
    """The metrics go through ReportLab's own ``TTFont`` objects of the
    pinned files: the name registry of ReportLab is never touched."""

    def no_registration(name, font):
        raise AssertionError(f"registerFont was called with {name!r}")

    def no_lookup(name):
        raise AssertionError(f"getFont was called for {name!r}")

    monkeypatch.setattr(pdfmetrics, "registerFont", no_registration)
    monkeypatch.setattr(pdfmetrics, "getFont", no_lookup)
    slot = library.template("V01").slot("title")
    assert matcher.text_fits(slot, "title", "Зима на Байкале") == (True, None)


# -- the callout's text budget ----------------------------------------------


def test_the_callout_budget_is_the_fact_the_reviews_recorded():
    """I05 at 100 x 24 takes two lines, 44 characters -- the renderer's own
    estimate, which the matcher takes from ``callout_budget``. The renderer's
    word rule travels with it: a word longer than a line stands alone on its
    line and is refused there (``does_not_fit``), so a run of 44 ``a``s --
    one word -- is no fit."""
    slot = library.template("I03P").find_slot("callout")
    assert (slot.rect.w, slot.rect.h) == (100.0, 24.0)
    assert matcher.callout_text_budget(slot) == (22, 2)
    assert matcher.callout_fits(slot, "a" * 44) is False
    assert matcher.callout_fits(slot, "a" * 45) is False


def test_a_ready_callout_without_text_is_refused_at_the_gate():
    """A ready I05 carries its text: the renderer lays the note in its box,
    and the catalogue's contract has no textless callout -- the candidate
    gate refuses it before any slot is asked."""
    with pytest.raises(matcher.MatcherError):
        matcher.Candidate(id="call", type="I05", role="callout", ready=True)


@pytest.mark.parametrize("text", ["", "   ", "\n"])
def test_a_ready_callout_with_an_empty_text_is_refused_at_the_gate(text):
    with pytest.raises(matcher.MatcherError):
        matcher.Candidate(id="x", type="I05", role="callout", ready=True, text=text)


def test_the_callout_budget_is_pinned_against_the_renderer_itself():
    """What the matcher takes from the renderer is pinned against the
    renderer's drawing at the authored size: a note of the budget the
    renderer lays in two texts and the matcher accepts; a note past the
    budget the renderer refuses (``does_not_fit`` -- the final renderer
    checks its box, the K7 6 finding superseded by PR-25's catch-up) and
    the matcher refuses before anything is scheduled. The pin is prose: a
    run of one letter is wider than the style's prose the budget's unit
    counts, so the earlier synthetic run of ``a``s is not the budget's
    measure."""
    note = "Вода была холоднее всякого воображения."
    request = SimpleNamespace(
        payload={"subject_ref": "asset:a1", "text": note, "claim_ref": "claim:c1"},
        subject_ref="asset:a1",
    )
    drawn = render_family("I05", request, Slot(100.0, 24.0, "asset:a1"), None)
    assert len(drawn.texts) == 2
    slot = library.template("I03P").find_slot("callout")
    assert matcher.callout_fits(slot, note) is True
    past = note + " Вода была холоднее."
    long_request = SimpleNamespace(
        payload={"subject_ref": "asset:a1", "text": past, "claim_ref": "claim:c1"},
        subject_ref="asset:a1",
    )
    with pytest.raises(Refusal):
        render_family("I05", long_request, Slot(100.0, 24.0, "asset:a1"), None)
    assert matcher.callout_fits(slot, past) is False


def test_the_matcher_takes_the_renderer_budget_whole():
    """The budget is ``artwork.graphics.callout_budget`` taken whole, not a
    mirror kept beside it. The renderer's own numbers are pinned: at
    200 x 48 five lines, 230 characters -- 46 a line, where the old
    mirror's coarse per-letter count answered one character more -- and the
    matcher's take is that same quotient, so a change in the renderer's
    measure shows here. The no-mirror rule is that pin: a back-port of the
    mirror's per-letter count reds the 46 here before anything else."""
    big = library.Slot(
        id="call",
        rect=Rect(0.0, 0.0, 200.0, 48.0),
        pairs=(("callout", "I05"),),
        required=False,
        z_index=0,
    )
    budget = callout_budget(big.rect.w, big.rect.h)
    assert (budget.lines, budget.chars) == (5, 230)
    assert matcher.callout_text_budget(big) == (46, 5)


def test_a_ready_callout_with_a_text_past_the_budget_is_no_fit():
    template = library.template("I03P")
    unit = the_unit(template)
    profile = matcher.current_profile()
    slot = template.find_slot("callout")
    too_long = matcher.Candidate(
        id="call", type="I05", role="callout", ready=True, text="a" * 45, subject="asset:a1"
    )
    assert not matcher._feasible(slot, too_long, unit=unit, profile=profile)
    within = matcher.Candidate(
        id="call",
        type="I05",
        role="callout",
        ready=True,
        text="Вода была холоднее всякого воображения.",
        subject="asset:a1",
    )
    assert matcher._feasible(slot, within, unit=unit, profile=profile)
    pool = (
        a_candidate("t", "T01", "title"),
        a_candidate("sub", "V01", "detail", subject="asset:a1"),
        a_candidate("cap", "T03", "caption", subject="asset:a1"),
        within,
    )
    result = matcher.match_unit(unit, template, pool, variant_id="callout")[0]
    assert matched(result)
    long_pool = (*pool[:3], too_long)
    refused = matcher.match_unit(unit, template, long_pool, variant_id="callout")[0]
    assert refused.status == matcher.NO_FIT


def test_the_line_count_path_of_the_callout_budget_is_no_fit_at_match_unit():
    """``callout_fits`` refuses a past-the-budget note two ways and only the
    word rule was pinned at a full match: ``"a" * 45`` is ONE word, refused
    for its length, never for its lines. This pins the line-count path at
    ``match_unit``: three short paragraphs are three lines past the budget of
    two, every word within a line -- the note is refused by the count alone,
    and the same note in two paragraphs matches."""
    template = library.template("I03P")
    unit = the_unit(template)
    within_lines = matcher.Candidate(
        id="call",
        type="I05",
        role="callout",
        ready=True,
        text="строчка\nвторая строка",
        subject="asset:a1",
    )
    pool = (
        a_candidate("t", "T01", "title"),
        a_candidate("sub", "V01", "detail", subject="asset:a1"),
        a_candidate("cap", "T03", "caption", subject="asset:a1"),
        within_lines,
    )
    result = matcher.match_unit(unit, template, pool, variant_id="callout")[0]
    assert matched(result)
    three_lines = matcher.Candidate(
        id="call",
        type="I05",
        role="callout",
        ready=True,
        text="строчка\nвторая строка\nтретья",
        subject="asset:a1",
    )
    refused = matcher.match_unit(unit, template, (*pool[:3], three_lines), variant_id="callout")[
        0
    ]
    assert refused.status == matcher.NO_FIT


# -- feasibility of the whole choice ----------------------------------------


def test_a01_fills_every_slot_with_the_exact_hero_protected():
    template = library.template("A01")
    candidates = (
        a_candidate("title", "T01", "title"),
        a_candidate("head", "V06", "header_art"),
        a_candidate("imp", "T05", "impression"),
        a_candidate("hero", "V01", "hero", protected=True),
        a_candidate("d1", "V01", "detail"),
        a_candidate("d2", "V10", "detail"),
        a_candidate("c1", "T03", "caption"),
        a_candidate("c2", "T04", "caption"),
    )
    unit = the_unit(template, must_use=("hero",))
    result = matcher.match_unit(unit, template, candidates)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["hero"] == "hero"  # the exact hero, tried first
    assert result.unused == ()
    assert all(must in placed.values() for must in unit.must_use)


def test_the_protected_hero_beats_an_earlier_stable_id():
    """Two hero candidates: the protected one is tried first even though the
    unprotected id sorts before it -- the order key's protected term, and
    not the accident of the id, places the hero."""
    template = library.template("A01")
    candidates = (
        a_candidate("title", "T01", "title"),
        a_candidate("head", "V06", "header_art"),
        a_candidate("imp", "T05", "impression"),
        a_candidate("a-hero", "V01", "hero"),
        a_candidate("z-hero", "V01", "hero", protected=True),
        a_candidate("d1", "V01", "detail"),
        a_candidate("d2", "V10", "detail"),
        a_candidate("c1", "T03", "caption"),
        a_candidate("c2", "T04", "caption"),
    )
    result = matcher.match_unit(the_unit(template), template, candidates)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["hero"] == "z-hero"
    assert result.unused == ("a-hero",)


def test_a_must_use_that_sorts_last_is_still_placed():
    """zz is a must-use whose stable id sorts last of the details: the
    must-use joins the ordering key ahead of the id (the leaf check stands
    behind it), so zz is tried and placed first at ``d1`` -- p1 takes
    ``d2``, and p2 rests unused, never zz."""
    template = library.template("A01")
    candidates = (
        a_candidate("title", "T01", "title"),
        a_candidate("head", "V06", "header_art"),
        a_candidate("imp", "T05", "impression"),
        a_candidate("hero", "V01", "hero"),
        a_candidate("p1", "V01", "detail"),
        a_candidate("p2", "V10", "detail"),
        a_candidate("zz", "V01", "detail"),
        a_candidate("c1", "T03", "caption"),
        a_candidate("c2", "T04", "caption"),
    )
    unit = the_unit(template, must_use=("zz",))
    result = matcher.match_unit(unit, template, candidates)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["d1"] == "zz"
    assert result.unused == ("p2",)


def test_a01_and_a02_are_alternatives_for_one_unit():
    """The hero-based family keeps two genuinely different layouts; the same
    unit matches both choices (AC18's compatible variation) -- the same
    eight slots filled, in each template's own order, at the same search
    cost."""
    unit = matcher.Unit(id="unit", kind="topic")
    seen = []
    for template_id in ("A01", "A02"):
        template = library.template(template_id)
        candidates = pool_for(template, per_pair=3)
        result = matcher.match_unit(unit, template, candidates)[0]
        assert matched(result), (template_id, result.reason)
        seen.append(result)
    assert [result.template_id for result in seen] == ["A01", "A02"]
    assert [p.slot_id for p in seen[0].placements] == [
        "title",
        "header",
        "hero",
        "impression",
        "d1",
        "d2",
        "d1_caption",
        "d2_caption",
    ]
    assert [p.slot_id for p in seen[1].placements] == [
        "title",
        "header",
        "hero",
        "d1",
        "d1_caption",
        "d2",
        "d2_caption",
        "impression",
    ]
    assert [result.nodes for result in seen] == [8, 8]


def test_a_must_use_that_fits_nowhere_is_named():
    template = library.template("A01")
    candidates = (*pool_for(template), a_candidate("q", "T06", "quote"))
    unit = the_unit(template, must_use=("q",))
    result = matcher.match_unit(unit, template, candidates)[0]
    assert result.status == matcher.NO_FIT
    assert result.reason == "must_use_unplaceable"
    assert result.nodes == 0


def test_the_must_use_joins_the_order_of_a_wide_pool():
    """The must-use joins the candidates' ordering key, first of all: in a
    wide pool -- six captions, one of them the must-use zz, ten collection
    cells -- the leaf check no longer unwinds the whole caption band to
    place zz, and the node count stays small."""
    template = library.template("C02")
    pool = pool_for(template)
    unit = the_unit(template, must_use=("zz",))
    result = matcher.match_unit(unit, template, (*pool, a_candidate("zz", "T03", "caption")))[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert "zz" in placed.values()
    assert result.nodes <= 50


def test_a_producible_fill_follows_the_availability_profile():
    """A component that does not exist yet is producible only when the
    availability profile has a producer behind its production; a ready
    component exists regardless of the profile (the seam of the registry's
    lifecycle record)."""
    template = library.template("A01")
    pool = pool_for(template, per_pair=2)
    waiting = tuple(replace(candidate, ready=False) for candidate in pool)
    refused = matcher.match_unit(the_unit(template), template, waiting, profile=Profile(("text",)))
    assert refused[0].status == matcher.NO_FIT
    assert refused[0].reason == "slot_unfillable"
    producible = matcher.match_unit(
        the_unit(template), template, waiting, profile=Profile(("text", "photo", "montage"))
    )
    assert matched(producible[0])
    assert producible[0].nodes > 0
    for placement in producible[0].placements:
        assert placement.ready is False
        assert placement.ppi is None and placement.cut is None


def test_a_generator_of_candidates_is_materialized_once():
    """``match_unit`` consumes its candidates once: a generator is
    materialized before the duplicate-id walk, so the search sees every
    candidate."""
    template = library.template("A01")
    result = matcher.match_unit(the_unit(template), template, iter(pool_for(template)))[0]
    assert matched(result)


def test_a_ready_text_is_not_refused_by_the_profile_of_this_build():
    """The availability profile of this build makes text and nothing else;
    ready components are judged on what they are, never on the profile."""
    template = library.template("P02")
    result = matcher.match_unit(
        the_unit(template),
        template,
        pool_for(template),
        profile=Profile(("text",)),
    )[0]
    assert matched(result)


# -- the bindings -----------------------------------------------------------


def test_a_caption_of_another_subject_is_rejected():
    """The comparison the specification asks of a caption: subject, scope
    and story (AC17's wrong caption)."""
    template = library.template("A01")
    pool = pool_for(template)
    strangers = tuple(
        replace(candidate, subject="OTHER", scope="other", story="other")
        if candidate.type in ("T03", "T04", "T05")
        else candidate
        for candidate in pool
    )
    result = matcher.match_unit(the_unit(template), template, strangers)[0]
    assert result.status == matcher.NO_FIT
    assert result.reason == "exhausted"


def test_a_memory_headline_shares_its_story():
    template = library.template("S06")
    pool = pool_for(template)
    result = matcher.match_unit(the_unit(template), template, pool)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    stories = {
        "story": next(c for c in pool if c.id == placed["story"]),
        "story2": next(c for c in pool if c.id == placed["story2"]),
    }
    headlines = {
        "h1": next(c for c in pool if c.id == placed["h1"]),
        "h2": next(c for c in pool if c.id == placed["h2"]),
    }
    assert headlines["h1"].story == stories["story"].story
    assert headlines["h2"].story == stories["story2"].story
    strangers = tuple(
        replace(candidate, story="OTHER-STORY") if candidate.type == "T10" else candidate
        for candidate in pool
    )
    refused = matcher.match_unit(the_unit(template), template, strangers)[0]
    assert refused.status == matcher.NO_FIT


def test_a_subject_binding_governs_only_the_roles_its_template_names():
    """V00 binds its text band to the hero for captions alone: an impression
    may sit there without the hero's subject, a caption may not."""
    template = library.template("V00")
    hero = a_candidate("hero", "V01", "hero", subject="hero-1", scope="s", story="t")
    free = a_candidate("note", "T05", "impression")  # no subject ref: not governed
    result = matcher.match_unit(
        the_unit(template),
        template,
        (a_candidate("t", "T01", "title"), hero, free),
    )[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["cap"] == "note"
    governed = a_candidate("cap", "T03", "caption", subject="elsewhere", scope="s", story="t")
    refused = matcher.match_unit(
        the_unit(template),
        template,
        (a_candidate("t", "T01", "title"), hero, governed),
    )[0]
    assert refused.status == matcher.NO_FIT
    agreed = replace(governed, subject="hero-1")
    result = matcher.match_unit(
        the_unit(template),
        template,
        (a_candidate("t", "T01", "title"), hero, agreed),
    )[0]
    assert matched(result)


def test_the_subject_binding_isolates_scope():
    """The caption comparison is subject AND scope AND story, one at a time:
    a caption that agrees in subject and story but sits in another scope
    does not satisfy the binding."""
    template = library.template("V00")
    hero = a_candidate("hero", "V01", "hero", subject="hero-1", scope="s", story="t")
    governed = a_candidate("cap", "T03", "caption", subject="hero-1", scope="OTHER", story="t")
    refused = matcher.match_unit(
        the_unit(template), template, (a_candidate("t", "T01", "title"), hero, governed)
    )[0]
    assert refused.status == matcher.NO_FIT
    agreed = replace(governed, scope="s")
    result = matcher.match_unit(
        the_unit(template), template, (a_candidate("t", "T01", "title"), hero, agreed)
    )[0]
    assert matched(result)


def test_the_subject_binding_isolates_story():
    """The story field is compared on its own too: a caption that agrees in
    subject and scope but tells another story does not satisfy the
    binding."""
    template = library.template("V00")
    hero = a_candidate("hero", "V01", "hero", subject="hero-1", scope="s", story="t")
    governed = a_candidate("cap", "T03", "caption", subject="hero-1", scope="s", story="OTHER")
    refused = matcher.match_unit(
        the_unit(template), template, (a_candidate("t", "T01", "title"), hero, governed)
    )[0]
    assert refused.status == matcher.NO_FIT
    agreed = replace(governed, story="t")
    result = matcher.match_unit(
        the_unit(template), template, (a_candidate("t", "T01", "title"), hero, agreed)
    )[0]
    assert matched(result)


def test_a_scope_binding_compares_the_scope_alone():
    """No packaged template binds by scope yet; this record binds S04's
    story slot to its title with ``same_scope_as``: candidates of one scope
    take both slots whatever their subject and story, and another scope is
    refused."""
    template = library.template("S04")
    pages = tuple(
        replace(
            page,
            slots=tuple(
                replace(slot, same_scope_as="title") if slot.id == "story" else slot
                for slot in page.slots
            ),
        )
        for page in template.pages
    )
    bound = replace(template, pages=pages)
    unit = the_unit(bound)
    same = (
        a_candidate("t", "T01", "title", scope="s1", subject="x"),
        a_candidate("s", "T07", "story", scope="s1", subject="y", story="own"),
    )
    result = matcher.match_unit(unit, bound, same)[0]
    assert matched(result)
    other = (
        a_candidate("t", "T01", "title", scope="s1", subject="x"),
        a_candidate("s", "T07", "story", scope="s2", subject="y", story="own"),
    )
    refused = matcher.match_unit(unit, bound, other)[0]
    assert refused.status == matcher.NO_FIT


# -- the panorama: one asset, two windows, the fold -------------------------


def a_panorama(title_id="cap"):
    return (
        matcher.Candidate(
            id="pan", type="V07", role="scene", ready=True, width_px=4000, height_px=2000
        ),
        matcher.Candidate(id=title_id, type="T03", role="caption", ready=True, text="Панорама"),
    )


def test_the_panorama_is_one_use_of_one_asset_through_both_windows():
    template = library.template("P05")
    second = matcher.Candidate(
        id="pan2", type="V07", role="scene", ready=True, width_px=4000, height_px=2000
    )
    result = matcher.match_unit(
        the_unit(template), template, (*a_panorama(), second), variant_id="windows"
    )[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["pan_left"] == placed["pan_right"] == "pan"  # ONE use of the asset
    assert result.unused == ("pan2",)
    windows = {placement.slot_id: placement.window for placement in result.placements}
    assert windows["pan_left"] == (0.0, 0.0, 0.457831, 1.0)
    assert windows["pan_right"] == (0.542169, 0.0, 0.457831, 1.0)


@pytest.mark.parametrize(
    ("width_px", "height_px", "kept"),
    [
        (4000, 2000, "height"),  # a 2:1 source: cover keeps 65.1% of the window height
        (6000, 1500, "width"),  # a 4:1 source: cover keeps 76.9% of the window width
    ],
)
def test_the_windows_crop_cuts_what_the_evidence_records(width_px, height_px, kept):
    template = library.template("P05")
    source = matcher.Candidate(
        id="pan", type="V07", role="scene", ready=True, width_px=width_px, height_px=height_px
    )
    result = matcher.match_unit(
        the_unit(template), template, (source, a_panorama()[1]), variant_id="windows"
    )[0]
    assert matched(result)
    cut = {placement.slot_id: placement.cut for placement in result.placements}
    if kept == "height":
        assert cut["pan_left"][0] == cut["pan_right"][0] == pytest.approx(0.0, abs=1e-9)
        assert cut["pan_left"][1] == pytest.approx(0.3494, abs=5e-4)  # keeps 65.1% height
    else:
        assert cut["pan_left"][1] == cut["pan_right"][1] == pytest.approx(0.0, abs=1e-9)
        assert cut["pan_left"][0] == pytest.approx(0.2315, abs=5e-4)  # keeps 76.9% width


def test_each_protected_subject_sits_inside_the_window_that_shows_it():
    """A subject of the left half is shown by the left window alone, and the
    crop must keep it; a subject taller than the centre crop keeps is no
    fit -- never a smaller image."""
    template = library.template("P05")
    left = matcher.Candidate(
        id="pan",
        type="V07",
        role="scene",
        ready=True,
        width_px=4000,
        height_px=2000,
        subject_boxes=((0.05, 0.30, 0.25, 0.60),),
    )
    result = matcher.match_unit(
        the_unit(template), template, (left, a_panorama()[1]), variant_id="windows"
    )[0]
    assert matched(result)
    assert result.warnings == ()
    tall = matcher.Candidate(
        id="pan",
        type="V07",
        role="scene",
        ready=True,
        width_px=4000,
        height_px=2000,
        subject_boxes=((0.05, 0.00, 0.25, 1.00),),  # taller than the 65% the crop keeps
    )
    refused = matcher.match_unit(
        the_unit(template), template, (tall, a_panorama()[1]), variant_id="windows"
    )[0]
    assert refused.status == matcher.NO_FIT


def test_the_covering_choice_needs_a_centre_without_subjects():
    """``whole`` prints the source completely with the centre line in the
    fold: a subject reaching the strip is refused there; the disjoint
    ``windows`` choice takes the same asset and warns about the strip."""
    template = library.template("P05")
    centre = matcher.Candidate(
        id="pan",
        type="V07",
        role="scene",
        ready=True,
        width_px=4000,
        height_px=2000,
        subject_boxes=((0.44, 0.30, 0.56, 0.60),),
    )
    results = matcher.match_unit(the_unit(template), template, (centre, a_panorama()[1]))
    by_variant = {result.variant_id: result for result in results}
    assert by_variant["whole"].status == matcher.NO_FIT
    assert matched(by_variant["windows"])
    warned = {warning.slot_id for warning in by_variant["windows"].warnings}
    assert warned == {"pan_left", "pan_right"}
    assert all(warning.kind == "strip_cut" for warning in by_variant["windows"].warnings)
    edge = matcher.Candidate(
        id="pan",
        type="V07",
        role="scene",
        ready=True,
        width_px=4000,
        height_px=2000,
        subject_boxes=((0.05, 0.30, 0.25, 0.60),),
    )
    whole_ok = matcher.match_unit(
        the_unit(template), template, (edge, a_panorama()[1]), variant_id="whole"
    )[0]
    assert matched(whole_ok)


def test_the_whole_crop_shares_are_the_recorded_ones():
    """``whole``'s crop is pinned by test, not only by the README: at a 4:1
    source the covering choice cuts 29 % of the source's width (70.4 %
    kept); at 2:1, 28.9 % of its height (71.1 % kept)."""
    template = library.template("P05")
    unit = the_unit(template)
    cap = matcher.Candidate(id="cap", type="T03", role="caption", ready=True, text="Панорама")
    wide = matcher.Candidate(
        id="pan", type="V07", role="scene", ready=True, width_px=6000, height_px=1500
    )
    result = matcher.match_unit(unit, template, (wide, cap), variant_id="whole")[0]
    assert matched(result)
    cut = {p.slot_id: p.cut for p in result.placements}
    assert cut["pan_left_full"] == cut["pan_right_full"]
    assert cut["pan_left_full"][0] == pytest.approx(0.2963, abs=5e-4)
    assert cut["pan_left_full"][1] == pytest.approx(0.0, abs=1e-9)
    tall = matcher.Candidate(
        id="pan", type="V07", role="scene", ready=True, width_px=4000, height_px=2000
    )
    result = matcher.match_unit(unit, template, (tall, cap), variant_id="whole")[0]
    assert matched(result)
    cut = {p.slot_id: p.cut for p in result.placements}
    assert cut["pan_left_full"][0] == pytest.approx(0.0, abs=1e-9)
    assert cut["pan_left_full"][1] == pytest.approx(0.2895, abs=5e-4)


def test_a_fold_zone_is_no_content():
    """The matcher authors no placement, so the 14 mm the binding eats is the
    template's own guarantee; a slot that reaches into it is an honest
    ``no_fit`` on either page of the spread."""
    source = library.template("P05")
    assert matched(
        matcher.match_unit(the_unit(source), source, a_panorama(), variant_id="windows")[0]
    )

    def moved(record, slot_id, page, rect):
        pages = list(record.pages)
        slots = tuple(
            replace(slot, rect=rect) if slot.id == slot_id else slot for slot in pages[page].slots
        )
        pages[page] = replace(pages[page], slots=slots)
        return replace(record, pages=tuple(pages))

    verso = moved(source, "whole_cap", 0, Rect(170.0, 192.0, 152.0, 22.0))
    refused = matcher.match_unit(the_unit(verso), verso, a_panorama(), variant_id="whole")[0]
    assert (refused.status, refused.reason) == (matcher.NO_FIT, "fold_zone")
    assert refused.nodes == 0
    recto = moved(source, "pan_cap", 1, Rect(10.0, 192.0, 152.0, 22.0))
    refused = matcher.match_unit(the_unit(recto), recto, a_panorama(), variant_id="windows")[0]
    assert (refused.status, refused.reason) == (matcher.NO_FIT, "fold_zone")


# -- kinds, families, and the two failures of the search --------------------


def test_the_book_s_own_pages_take_no_unit_by_family():
    for template_id in ("P03", "P04"):
        template = library.template(template_id)
        for variant_id in template.variant_ids():
            result = matcher.match_unit(
                matcher.Unit(id="unit", kind="topic"), template, (), variant_id=variant_id
            )[0]
            assert (result.status, result.reason) == (matcher.SKIPPED, "service_family")
            assert result.nodes == 0
            # The renderer owns these pages, and the page's own decor fills
            # travel on the skipped result: every authored box placed, the
            # stamp carried unplaced on its missing inscription.
            fills = {fill.decoration_id: fill for fill in result.decorations}
            assert fills
            assert all(fill.placed for name, fill in fills.items() if name != "stamp")
            assert "stamp" not in fills or fills["stamp"].placed is False


def test_a_page_of_another_kind_refuses_the_unit():
    template = library.template("P01")
    refused = matcher.match_unit(matcher.Unit(id="unit", kind="topic"), template, ())[0]
    assert (refused.status, refused.reason) == (matcher.NO_FIT, "unit_kind_refused")
    assert refused.nodes == 0
    opening = matcher.match_unit(
        matcher.Unit(id="unit", kind="opening"),
        template,
        (
            a_candidate("t", "T01", "title"),
            a_candidate("s", "T02", "intro"),
            a_candidate("m", "T09", "meta"),
        ),
    )
    assert all(matched(result) for result in opening)


def test_no_fit_and_search_limit_are_distinct_outcomes():
    """A prepass refusal is ``no_fit`` at zero nodes; a bounded search that
    the cap stops mid-flight is ``search_limit`` -- the specification's two
    names are never mixed (AC18)."""
    template = library.template("C02")
    hopeless = (matcher.Candidate(id="q", type="T06", role="quote", ready=True, text="цитата"),)
    result = matcher.match_unit(the_unit(template), template, hopeless)[0]
    assert (result.status, result.reason, result.nodes) == (matcher.NO_FIT, "slot_unfillable", 0)

    wide = pool_for(template, per_pair=6)
    limited = matcher.match_unit(the_unit(template), template, wide, max_match_nodes=5)[0]
    assert limited.status == matcher.SEARCH_LIMIT
    assert limited.reason is None
    assert 0 < limited.nodes <= 6
    full = matcher.match_unit(the_unit(template), template, wide)[0]
    assert matched(full)
    assert full.nodes > limited.nodes


# -- the guards, the honest warning, and the prepass record ------------------


CANDIDATE_CASES = (
    ("no_id", lambda: matcher.Candidate(id="", type="T03", role="caption")),
    ("unknown_type", lambda: matcher.Candidate(id="x", type="T99", role="caption")),
    ("a_role_the_type_does_not_take", lambda: matcher.Candidate(id="x", type="T03", role="title")),
    (
        "a_ready_text_without_text",
        lambda: matcher.Candidate(id="x", type="T03", role="caption", ready=True),
    ),
    (
        "a_ready_callout_without_text",
        lambda: matcher.Candidate(id="x", type="I05", role="callout", ready=True),
    ),
    (
        "a_ready_raster_without_pixels",
        lambda: matcher.Candidate(id="x", type="V01", role="hero", ready=True),
    ),
    (
        "a_ready_raster_with_no_area",
        lambda: matcher.Candidate(
            id="x", type="V01", role="hero", ready=True, width_px=0, height_px=200
        ),
    ),
    (
        "a_subject_box_outside_the_source",
        lambda: matcher.Candidate(
            id="x",
            type="V01",
            role="hero",
            ready=True,
            width_px=10,
            height_px=10,
            subject_boxes=((0.5, 0.2, 1.2, 0.5),),
        ),
    ),
)


def test_an_empty_ready_text_is_refused_at_the_gate():
    """An empty or blank ready text is no component: the gate refuses it
    like a missing one."""
    with pytest.raises(matcher.MatcherError):
        matcher.Candidate(id="x", type="T03", role="caption", ready=True, text="   ")


@pytest.mark.parametrize(
    "make",
    [case for _name, case in CANDIDATE_CASES],
    ids=[name for name, _case in CANDIDATE_CASES],
)
def test_the_candidate_gate_refuses_bad_input(make):
    """Each guard of the candidate gate is the named ``MatcherError``: ids,
    types, roles, the ready components' own facts, the subject boxes."""
    with pytest.raises(matcher.MatcherError):
        make()


UNIT_CASES = (
    ("no_id", lambda: matcher.Unit(id="", kind="topic")),
    ("unknown_kind", lambda: matcher.Unit(id="u", kind="episode_group_2")),
    ("unknown_script", lambda: matcher.Unit(id="u", kind="topic", script="greek")),
    ("a_must_use_id_twice", lambda: matcher.Unit(id="u", kind="topic", must_use=("a", "a"))),
)


@pytest.mark.parametrize(
    "make",
    [case for _name, case in UNIT_CASES],
    ids=[name for name, _case in UNIT_CASES],
)
def test_the_unit_gate_refuses_bad_input(make):
    """Each guard of the unit gate is the named ``MatcherError``: the id,
    the plan contract's kind, the script the pinned measurer plans in, the
    must-use ids once each."""
    with pytest.raises(matcher.MatcherError):
        make()


def test_match_unit_refuses_its_own_bad_input():
    """The candidates name an id once, and the node cap is at least one
    node -- both refusals are the named ``MatcherError``, before any search."""
    template = library.template("A01")
    twin = a_candidate("t", "T01", "title")
    with pytest.raises(matcher.MatcherError):
        matcher.match_unit(the_unit(template), template, (twin, replace(twin, protected=True)))
    with pytest.raises(matcher.MatcherError):
        matcher.match_unit(the_unit(template), template, pool_for(template), max_match_nodes=0)


def test_a_resolution_under_min_dpi_is_a_warning_not_a_refusal():
    """The hard resolution gate is the proof's (PR-28); here an
    under-resolution fill is matched and named: the kind, the slot and the
    computed ppi travel on the warning."""
    template = library.template("A01")
    pool = (
        a_candidate("t", "T01", "title"),
        a_candidate("h", "V06", "header_art"),
        matcher.Candidate(
            id="hero", type="V01", role="hero", ready=True, width_px=300, height_px=200
        ),
        a_candidate("imp", "T05", "impression"),
        a_candidate("d1", "V01", "detail"),
        a_candidate("d2", "V10", "detail"),
        a_candidate("c1", "T03", "caption"),
        a_candidate("c2", "T04", "caption"),
    )
    result = matcher.match_unit(the_unit(template), template, pool)[0]
    assert matched(result)
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert (warning.kind, warning.slot_id) == ("low_dpi", "hero")
    assert warning.ppi == pytest.approx(50.13, abs=5e-3)


def test_seen_carries_the_prepass_counts_of_every_slot():
    """``seen`` is the prepass's record: for every slot of the choice, how
    many candidates were feasible for it before the search began."""
    template = library.template("A01")
    result = matcher.match_unit(the_unit(template), template, pool_for(template))[0]
    assert matched(result)
    assert result.seen == (
        ("title", 4),
        ("header", 2),
        ("hero", 2),
        ("impression", 4),
        ("d1", 10),
        ("d2", 10),
        ("d1_caption", 6),
        ("d2_caption", 6),
    )


# -- the fill bound ---------------------------------------------------------


def test_the_fill_bound_refuses_exactly_the_defective_places_band():
    """MIN_CONTRACT_FILL is one eighth. Its origin: the contract's TOP of the
    line range, times the line height of the slot's style, against the slot's
    height. The library's honest minimum is the map edition's two meta lines
    at 21.6% of their band (M01 `map_only.edition`); the defective pair the
    second review of PR-25 recorded -- one T09 line in the 150 mm places band
    of M01 `places_only` -- reaches 7.5% even at the contract's top. The
    eighth sits between them; the sweep asks the matcher itself -- a
    not-ready candidate of every bounded text pair against the text producer
    of this build -- instead of re-implementing the formula, and the
    matcher refuses exactly that one pair of the whole library and no
    other."""
    import re

    range_of = re.compile(r"(\d+)\s*[–-]\s*(\d+)")
    below = []
    for template_id in ALL_IDS + NEW_IDS + BOOK_IDS:
        template = library.template(template_id)
        unit = matcher.Unit(id="probe", kind=template.kinds[0] if template.kinds else "topic")
        profile = Profile(("text",))
        for variant_id in template.variant_ids():
            for page in range(template.page_count):
                for slot in template.variant_slots(variant_id, page=page):
                    if slot.owned or not slot.is_text:
                        continue
                    for component_type, role in slot.pairs:
                        if library.slot_kind(component_type) != "text":
                            continue
                        entry = registry.get(component_type)
                        if not range_of.search(entry.format_geometry or ""):
                            continue  # a budget type is never refused by the bound
                        candidate = matcher.Candidate(
                            id="probe", type=component_type, role=role, ready=False
                        )
                        if not matcher._feasible(slot, candidate, unit=unit, profile=profile):
                            below.append((template_id, variant_id, slot.id, component_type))
    assert below == [("M01", "places_only", "places", "T09")]


def test_the_places_band_refuses_the_meta_line_and_takes_a_whole_text():
    """The bound is the reason, not a missing type: on the places slot the
    T09 candidate is refused by the fill bound while the contract's own
    fallback (T02) fills the band."""
    template = library.template("M01")
    places = template.find_slot("places")
    unit = the_unit(template)
    profile = matcher.current_profile()
    assert not matcher._feasible(
        places, a_candidate("p", "T09", "meta"), unit=unit, profile=profile
    )
    assert matcher._feasible(places, a_candidate("p", "T02", "intro"), unit=unit, profile=profile)
    named = (
        a_candidate("t", "T01", "title"),
        a_candidate("p", "T02", "intro"),
    )
    result = matcher.match_unit(the_unit(template), template, named, variant_id="places_only")[0]
    assert matched(result)


def test_a_ready_vector_outside_its_aspect_range_is_no_fit():
    """The gate is live for a ready vector other than the callout: I02
    names 1:1-3:1, so pixels inside the range are feasible and 6:1 pixels
    are not -- a ready vector is judged on the pixel extents it carries
    (the callout's own geometry is its slot's; its bound is the budget)."""
    template = library.template("A03")
    slot = template.find_slot("sensory")
    unit = the_unit(template)
    profile = matcher.current_profile()
    inside = matcher.Candidate(
        id="sen", type="I02", role="sensory", ready=True, width_px=3000, height_px=2000
    )
    assert matcher._feasible(slot, inside, unit=unit, profile=profile)
    outside = matcher.Candidate(
        id="sen", type="I02", role="sensory", ready=True, width_px=6000, height_px=1000
    )
    assert not matcher._feasible(slot, outside, unit=unit, profile=profile)


def test_the_map_edition_still_takes_its_two_meta_lines():
    template = library.template("M01")
    pool = (
        a_candidate("t", "T01", "title"),
        a_candidate("m", "V11", "map"),
        a_candidate("c", "T03", "caption"),
        a_candidate("e", "T09", "meta"),
    )
    result = matcher.match_unit(the_unit(template), template, pool, variant_id="map_only")[0]
    assert matched(result)


# -- the decor pass ---------------------------------------------------------


# The sixteen authored boxes, as the fourth review of PR-25 lists them.
SIXTEEN = (
    ("S07", "arrow", "D01"),
    ("P05", "dots", "D02"),
    ("S08", "frame", "D03"),
    ("P02", "medallion", "D04"),
    ("P03", "stamp", "D05"),
    ("P04", "ribbon", "D06"),
    ("P01", "texture", "D07"),
    ("S07", "rule_1", "D08"),
    ("S08", "rule_1", "D08"),
    ("I02P", "rule_1", "D08"),
    ("I03P", "rule_1", "D08"),
    ("M01", "rule_1", "D08"),
    ("D01P", "rule_1", "D08"),
    ("P02", "rule_1", "D08"),
    ("P03", "rule_1", "D08"),
    ("P04", "rule_1", "D08"),
)


@pytest.mark.parametrize(("template_id", "decoration_id", "decor_type"), SIXTEEN)
def test_every_authored_decor_box_fills_at_the_catalogue_layer(
    template_id, decoration_id, decor_type
):
    """A decoration is an authored box, filled from ``artwork.decor`` through
    the package's ``placement`` at the layer the loader already read from the
    catalogue -- never a z of the template's or the matcher's own, never from
    content."""
    template = library.template(template_id)
    fills = matcher.decor_fills(template)
    found = [fill for fill in fills if fill.decoration_id == decoration_id]
    assert len(found) == 1, (template_id, decoration_id, fills)
    fill = found[0]
    assert fill.decor_type == decor_type
    assert fill.z == DECORS[decor_type].z_order
    # The stamp draws its template's word, which the producer hands at the
    # drawing (PR-28): the catalogue's contract skips the type without it,
    # and the fill records the box with placed False -- no word is invented
    # here. Every other type the package draws in its box at this pass.
    assert fill.placed is (decor_type != "D05")
    authored = next(
        decoration
        for page in template.pages
        for decoration in page.decorations
        if decoration.id == decoration_id
    )
    assert authored.z_index == DECORS[decor_type].z_order  # the loader's, not authored


def test_the_frame_is_the_authored_box_the_review_named():
    template = library.template("S08")
    authored = next(
        decoration
        for page in template.pages
        for decoration in page.decorations
        if decoration.id == "frame"
    )
    assert (pytest.approx(authored.rect.w, abs=1e-6), pytest.approx(authored.rect.h, abs=1e-6)) == (
        142.4,
        154.4,
    )
    fill = next(fill for fill in matcher.decor_fills(template) if fill.decoration_id == "frame")
    assert fill.z == DECORS["D03"].z_order == 40
    assert fill.placed is True


def test_an_untyped_rule_is_no_decor_slot():
    """V00's rule carries no decor_type: the page's furniture, the renderer's
    -- the decor pass asks nothing for it."""
    assert matcher.decor_fills(library.template("V00")) == ()


def test_the_unplaced_stamp_names_its_reason_in_the_skipped_result():
    """P03 is skipped by family, and its MatchResult still carries the
    page's own decor fills: the stamp names itself unplaced on
    ``missing_inscription`` -- PR-25's own pass records the same refusal --
    and the rule beside it placed."""
    template = library.template("P03")
    result = matcher.match_unit(matcher.Unit(id="unit", kind="topic"), template, ())[0]
    assert (result.status, result.reason) == (matcher.SKIPPED, "service_family")
    stamp = next(fill for fill in result.decorations if fill.decoration_id == "stamp")
    assert stamp.placed is False
    assert stamp.reason == "missing_inscription"
    assert stamp.z == DECORS["D05"].z_order
    rule = next(fill for fill in result.decorations if fill.decoration_id == "rule_1")
    assert rule.placed is True and rule.reason is None


def test_a_decoration_the_package_cannot_draw_is_no_fit():
    """A decoration naming a type the package does not know raises the named
    ``MatcherError`` from the pass, and the choice is an honest ``no_fit`` at
    zero nodes -- ``decor_unavailable``; the stamp's ``missing_inscription``
    is the one expected refusal, and it is not raised."""
    template = library.template("S08")
    pages = tuple(
        replace(
            page,
            decorations=(
                replace(page.decorations[0], decor_type="D99"),
                *page.decorations[1:],
            ),
        )
        if page.index == 0
        else page
        for page in template.pages
    )
    broken = replace(template, pages=pages)
    with pytest.raises(matcher.MatcherError):
        matcher.decor_fills(broken)
    result = matcher.match_unit(the_unit(broken), broken, pool_for(template))[0]
    assert (result.status, result.reason, result.nodes) == (
        matcher.NO_FIT,
        "decor_unavailable",
        0,
    )


def test_a_service_page_the_package_cannot_draw_raises():
    """A skipped result carries the page's own decor fills, so a service
    page the package cannot draw raises the named ``MatcherError`` out of
    ``match_unit``: no result stands for a page that cannot print. The
    narrative families make the same refusal an honest ``no_fit``
    (``decor_unavailable`` at zero nodes) because their choices stay
    matchable without the decorations; a skipped page has no choice to
    fall back on."""
    template = library.template("P03")
    pages = tuple(
        replace(
            page,
            decorations=(replace(page.decorations[0], decor_type="D99"), *page.decorations[1:]),
        )
        if page.index == 0
        else page
        for page in template.pages
    )
    broken = replace(template, pages=pages)
    with pytest.raises(matcher.MatcherError):
        matcher.match_unit(matcher.Unit(id="unit", kind="topic"), broken, ())


def test_a_zero_extent_decor_record_is_carried_unplaced():
    """A typed decoration is an authored box (both extents above zero, the
    loader's ``decor_needs_box``); a record that slipped past the loader
    with an empty box is carried ``placed`` False and no reason names it --
    the loader owns the defect, no refusal code does."""
    template = library.template("S08")
    page = template.pages[0]
    zero = replace(page.decorations[0], rect=replace(page.decorations[0].rect, w=0.0, h=0.0))
    pages = tuple(
        replace(p, decorations=(zero, *p.decorations[1:])) if p.index == 0 else p
        for p in template.pages
    )
    fills = matcher.decor_fills(replace(template, pages=pages))
    rule = next(fill for fill in fills if fill.decoration_id == "rule_1")
    assert rule.placed is False
    assert rule.reason is None


def test_the_decorations_that_print_in_every_book_are_resolved():
    """D07 on the opening page and D08 on the closing and service pages
    print in every book, and the decor pass resolves them whether or not the
    page is ever matched to a unit. D05, the stamp, resolves but does not
    print without the word its producer hands at the drawing: it is carried
    unplaced on ``missing_inscription`` -- the earlier wording here ("D05
    prints in every book") contradicted the placed pin of the parametrized
    box test above."""
    for template_id, decoration_id in (
        ("P03", "stamp"),
        ("P01", "texture"),
        ("P02", "rule_1"),
        ("P03", "rule_1"),
    ):
        fills = matcher.decor_fills(library.template(template_id))
        assert any(fill.decoration_id == decoration_id for fill in fills), template_id


# -- the ranking ------------------------------------------------------------


def an_a_pool(tag):
    """A pool that fills A01, A02 and (with the two inset types) A03: the
    hero and the details of the topic pages, the three collection cells of
    the collage, three captions, the impression, the favorite and the
    sensory inset."""
    return (
        a_candidate(f"{tag}-title", "T01", "title"),
        a_candidate(f"{tag}-imp", "T05", "impression"),
        a_candidate(f"{tag}-hero", "V01", "hero", protected=True),
        a_candidate(f"{tag}-head", "V06", "header_art"),
        a_candidate(f"{tag}-d1", "V01", "detail"),
        a_candidate(f"{tag}-d2", "V10", "detail"),
        a_candidate(f"{tag}-d3", "V02", "detail"),
        a_candidate(f"{tag}-k1", "V01", "collection"),
        a_candidate(f"{tag}-k2", "V10", "collection"),
        a_candidate(f"{tag}-k3", "V02", "collection"),
        a_candidate(f"{tag}-c1", "T03", "caption"),
        a_candidate(f"{tag}-c2", "T04", "caption"),
        a_candidate(f"{tag}-c3", "T05", "caption"),
        a_candidate(f"{tag}-fav", "I03", "favorite"),
        a_candidate(f"{tag}-sen", "I02", "sensory"),
    )


def ranked_all_units(history=(), preference=()):
    results = []
    for template_id in ("A01", "A02", "A03"):
        template = library.template(template_id)
        results.extend(matcher.match_unit(the_unit(template), template, an_a_pool(template_id)))
    order = matcher.ranked(tuple(results), history=history, preference=preference)
    return [result.template_id for result in order]


def ranked_templates(template_ids, history=(), preference=()):
    """The deduped template order ``ranked`` gives the matched results of
    whole templates matched against their generic pools."""
    results = []
    for template_id in template_ids:
        template = library.template(template_id)
        results.extend(matcher.match_unit(the_unit(template), template, pool_for(template)))
    order = matcher.ranked(tuple(results), history=history, preference=preference)
    return list(dict.fromkeys(result.template_id for result in order))


def test_the_ranking_is_stable_and_prefers_the_authorized_forms():
    assert ranked_all_units() == ["A01", "A02", "A03"]  # stable ids when all else ties
    assert ranked_all_units() == ranked_all_units()  # the same inputs, the same order
    assert ranked_all_units(preference=("A03",))[0] == "A03"  # L5-authorized forms first
    # The first assertion alone would not pin the stable-id TERM: a stable
    # sort keeps the handed order, which is this test's own A01-A02-A03, so
    # the term could vanish and the line stay green. Handed in another order
    # the same three results still come out ordered by the id -- red with
    # the id term deleted from the key.
    scrambled = []
    for template_id in ("A02", "A03", "A01"):
        template = library.template(template_id)
        scrambled.extend(matcher.match_unit(the_unit(template), template, an_a_pool(template_id)))
    assert [result.template_id for result in matcher.ranked(tuple(scrambled))] == [
        "A01",
        "A02",
        "A03",
    ]


def test_the_ranking_avoids_an_immediate_repeat_then_counts_recency():
    # No immediate repeat: with A02, A03 and A01 all recent, A01 rests behind
    # A02 although its stable id sorts first (red without the repeat term).
    assert ranked_all_units(history=("A02", "A03", "A01")) == ["A03", "A02", "A01"]
    twice_recently = ranked_all_units(history=("A03", "S07", "A01"))
    assert twice_recently == ["A02", "A03", "A01"]  # A01 repeats recently; A02 rests
    # Family recency: after the story page S07 the story-family S04 rests
    # behind the visual V00, against the stable ids (red without the family
    # term; without history the stable id puts S04 first).
    assert ranked_templates(("S04", "V00"), history=("S07",)) == ["V00", "S04"]


def test_the_ranking_alternates_density():
    """A03 is medium, A01 and A02 high: after a medium choice the high pages
    come first, with recency equal for all three."""
    order = ranked_all_units(history=("M01",))
    assert order == ["A01", "A02", "A03"]
    # After the high A01 the medium D01P comes first, against the stable id
    # (red without the density term; the pools give C02 high, D01P medium).
    assert ranked_templates(("C02", "D01P"), history=("A01",)) == ["D01P", "C02"]


def test_the_unit_carries_no_preference_the_caller_ranks():
    """``ranked`` takes the preference as its own keyword: a ``MatchResult``
    carries no unit, so the unit's ``preference`` field could only be read
    with a second definition of the ranking -- the field is gone, and the
    L5-authorized forms are the caller's word (the planner of PR-27)."""
    assert "preference" not in matcher.Unit.__dataclass_fields__


def test_ranked_names_an_unknown_template_id():
    """``ranked`` looks every id up in the table: a matched result or a
    history entry naming an id the table does not know is the named
    ``MatcherError``, never a bare ``KeyError``."""
    template = library.template("A01")
    results = matcher.match_unit(the_unit(template), template, pool_for(template))
    with pytest.raises(matcher.MatcherError):
        matcher.ranked(results, history=("NOPE",))
    ghost = (replace(results[0], template_id="GHOST"),)
    with pytest.raises(matcher.MatcherError):
        matcher.ranked(ghost)


def test_an_unknown_preference_id_is_a_warning_by_name():
    """``preference`` is the plan's L5-authorized template ids; an id that
    names no template the library holds is never a refusal of the page --
    the ranking still returns its order -- but it is named in the warnings
    of every ranked result (``unknown_preference``), so the plan's own
    evidence cannot miss the id it asked for."""
    results = []
    for template_id in ("A01", "A02", "A03"):
        template = library.template(template_id)
        results.extend(matcher.match_unit(the_unit(template), template, an_a_pool(template_id)))
    order = matcher.ranked(tuple(results), preference=("GHOST",))
    assert [result.template_id for result in order] == ["A01", "A02", "A03"]
    for result in order:
        assert any(
            warning.kind == "unknown_preference" and warning.template_id == "GHOST"
            for warning in result.warnings
        )


def test_the_covering_panorama_ranks_before_the_disjoint_one():
    template = library.template("P05")
    edge = matcher.Candidate(
        id="pan",
        type="V07",
        role="scene",
        ready=True,
        width_px=4000,
        height_px=2000,
        subject_boxes=((0.05, 0.30, 0.25, 0.60),),
    )
    results = matcher.match_unit(the_unit(template), template, (edge, a_panorama()[1]))
    assert [result.variant_id for result in results] == ["windows", "whole"]  # declared order
    order = [
        result.variant_id
        for result in matcher.ranked(results, history=(), templates=library.templates())
    ]
    assert order == ["whole", "windows"]  # the covering choice first


# -- the benchmark ----------------------------------------------------------


def test_every_choice_of_the_library_stays_under_the_node_cap():
    """The benchmark the card names, in the only currency that is
    deterministic here: nodes, not wall-clock. Every choice of every
    narrative template is matched against a generous pool of its own pairs;
    no search may hit the cap (the default is 50 000 nodes per choice), and
    the worst searches are named for the evidence record."""
    worst = []
    for template_id in ALL_IDS + NEW_IDS + BOOK_IDS:
        template = library.template(template_id)
        if template.family in library.SERVICE_FAMILIES:
            continue
        pool = pool_for(template, per_pair=4)
        for result in matcher.match_unit(the_unit(template), template, pool):
            assert result.status != matcher.SEARCH_LIMIT, (template_id, result.variant_id)
            worst.append((result.nodes, template_id, result.variant_id, result.status))
    worst.sort(reverse=True)
    print("\nworst searches (nodes, template, variant, status):")
    for row in worst[:8]:
        print("  ", row)
    assert worst[0][0] < matcher.MAX_MATCH_NODES


def test_the_bounded_scenario_pins_its_nodes():
    """The benchmark's bound scenario: candidates that carry subject, scope
    and story (the caption bindings hold), and a must-use zz. The pinned
    count is what one bounded descent of a binding-constrained choice costs
    when the must-use leads the order: zz takes ``d1``, the captions follow
    their subjects, and the bindings drop the S1 caption from the zz side
    and the S2 captions from the other. This measures a FIRST DESCENT --
    a first descent is not the worst case; the cap is headroom for the
    planner's wider pools, which this scenario does not reach."""
    template = library.template("A01")
    candidates = (
        a_candidate("t", "T01", "title"),
        a_candidate("h", "V06", "header_art"),
        a_candidate("imp", "T05", "impression"),
        a_candidate("hero", "V01", "hero"),
        a_candidate("dA", "V01", "detail", subject="S1", scope="s1", story="t1"),
        a_candidate("dB", "V10", "detail", subject="S2", scope="s2", story="t2"),
        a_candidate("zz", "V01", "detail", subject="S2", scope="s2", story="t2"),
        a_candidate("c1", "T03", "caption", subject="S1", scope="s1", story="t1"),
        a_candidate("c2", "T04", "caption", subject="S2", scope="s2", story="t2"),
        a_candidate("c3", "T05", "caption", subject="S2", scope="s2", story="t2"),
    )
    unit = the_unit(template, must_use=("zz",))
    result = matcher.match_unit(unit, template, candidates)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["d1"] == "zz"
    assert placed["d2_caption"] == "c1"  # the subject's own caption, not an S2 one
    assert result.unused == ("c3", "dB")
    assert result.nodes == 8


def test_a_first_descent_that_leaves_the_must_use_out_backtracks_to_place_it():
    """The leaf check's own bound, the one the re-pinned first descents no
    longer exercise: a binding-constrained pool whose first descent fills
    every slot and leaves the must-use zz out. The details of the first
    descent are the two S1 ones (dA, dB -- the stable id's order), both
    caption bands bind to their detail (A01: ``d1_caption`` to d1,
    ``d2_caption`` to d2), so zz (S2) is rejected at each and c2 takes the
    second band; at the leaf zz is still unused, and the check unwinds the
    descent: d2 takes the S2 detail, zz places at ``d2_caption``. This one
    backtracking bound the file lacked is F5's residue, pinned here: with
    the leaf check deleted the first descent stands at 8 nodes with zz
    unused."""
    template = library.template("A01")
    candidates = (
        a_candidate("t", "T01", "title"),
        a_candidate("h", "V06", "header_art"),
        a_candidate("imp", "T05", "impression"),
        a_candidate("hero", "V01", "hero"),
        a_candidate("dA", "V01", "detail", subject="S1", scope="s0", story="t0"),
        a_candidate("dB", "V10", "detail", subject="S1", scope="s0", story="t0"),
        a_candidate("dS2", "V02", "detail", subject="S2", scope="s0", story="t0"),
        a_candidate("zz", "T03", "caption", subject="S2", scope="s0", story="t0"),
        a_candidate("c1", "T03", "caption", subject="S1", scope="s0", story="t0"),
        a_candidate("c2", "T04", "caption", subject="S1", scope="s0", story="t0"),
    )
    unit = the_unit(template, must_use=("zz",))
    result = matcher.match_unit(unit, template, candidates)[0]
    assert matched(result)
    placed = {placement.slot_id: placement.candidate_id for placement in result.placements}
    assert placed["d2_caption"] == "zz"
    assert result.unused == ("c2", "dB")
    assert result.nodes == 13
