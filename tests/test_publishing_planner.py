"""The page planner of PR-27: the whole book, in the plan's order.

The scenes are the library's own pages, with the pools the matcher's own
tests build (``tests.test_templates_matcher``): what is pinned here --

* the plan's order is the book's order: no unit is sorted again, and the
  layouts come out in the order the plan stored (AC13, AC18: no reorder);
* the opening and the closing are units of their kinds, placed once, and a
  plan without exactly one of each is refused (AC20: no duplicate opening,
  real service pages);
* the count of the book is the physical pages: a spread counts its two,
  the colophon prints once after the units, the padding closes the book to
  an even number (AC20), and the regression profile plans 20 topics + 4
  story units + the four pages of the book itself = 28 pages, none blocked;
* a cap no choice stays under blocks the plan with ``book_cap`` and
  schedules no production (AC18: no unbounded generation);
* a protected hero is exact across the whole book: the unit whose plan
  carries it places it, a later unit passes the choice that would repeat it
  over (the omission recorded) and takes another, and a required unit
  (``must_use``) whose every choice repeats the hero blocks the book
  (AC18: hero protection, mandatory failed item blocks);
* a ``search_limit`` -- the node cap, distinct from ``no_fit`` -- is a
  block of its own name, and the planner recovered by passing the choice
  over where another choice existed (AC18; the recovery of the bounded
  search is this planner's);
* an optional unit whose scene is not producible plans as the literary
  page (AC19: story without photo -> S04), its scene request recorded in
  the omissions; a comic without confirmed panels plans as the literary
  page too (AC19: comic requires confirmed panels);
* the same inputs give the same manifest and the same hashes in any
  process (AC18: same input repeatability), and the manifest carries the
  page indices, the templates, the exact slots with candidate ids, the
  produce orders with the target pixels the slot's rect and dpi give,
  the omissions and the blocks.
"""

import textwrap

from tests.process import last_line, run_process
from tests.test_templates_matcher import a_candidate, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.publishing import library, matcher, planner

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))


def topic(index: str) -> planner.PlannedUnit:
    """A topic unit with the pool of A04 (hero, impression, detail,
    captions, title): the A-family pages it fits, all one page."""
    return planner.PlannedUnit(
        unit=matcher.Unit(id=f"unit:topic-{index}", kind="topic"),
        candidates=pool_for(library.template("A04")),
    )


def episode(index: str) -> planner.PlannedUnit:
    """A story unit with a literary pool (title, story): the one-page
    literary pages, never a spread and never a comic."""
    return planner.PlannedUnit(
        unit=matcher.Unit(id=f"unit:episode-{index}", kind="episode"),
        candidates=(
            a_candidate(f"ep-{index}-title", "T01", "title"),
            a_candidate(f"ep-{index}-story", "T07", "story"),
        ),
    )


def the_book() -> list[planner.PlannedUnit]:
    """The regression profile: an opening, twenty topics, four story units,
    a closing -- the units of AC20's arithmetic, in the plan's order."""
    units = [
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=pool_for(library.template("P01")),
        )
    ]
    units.extend(topic(str(index)) for index in range(20))
    units.extend(episode(str(index)) for index in range(4))
    units.append(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=pool_for(library.template("P02")),
        )
    )
    return units


def test_the_regression_profile_plans_twenty_plus_four_plus_four_pages():
    """AC20: 20 topics + 4 story units + the four pages of the book itself
    (the opening, the closing, the colophon, the padding) = 28 physical
    pages, all planned, none blocked."""
    book = planner.plan_book(the_book(), cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    assert book.page_count == 28
    roles = [page.role for page in book.pages]
    assert roles.count("service") == 1 and roles.count("padding") == 1
    templates = [page.template_id for page in book.pages]
    assert templates[0] == "P01" and templates.count("P01") == 1
    assert templates.count("P02") == 1 and templates.count("P03") == 1
    assert book.pages[-1].role == "padding"


def test_a_spread_counts_two_pages():
    """AC20: a spread is two physical pages of one unit -- a story with a
    panorama wide enough for P05 makes its unit two pages long. The
    panorama's windows take the V07 scene role and one caption; the title
    and the story keep the literary pages honest beside it."""
    story = episode("p05")
    panorama = matcher.Candidate(
        id="ep-p05-photo", type="V07", role="scene", width_px=4000, height_px=2000
    )
    wide = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-p05", kind="episode", preference=("P05",)),
        candidates=(
            *story.candidates,
            a_candidate("ep-p05-cap", "T03", "caption"),
            panorama,
        ),
    )
    units = [the_book()[0], wide, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    spread = [page for page in book.pages if page.unit_id == "unit:episode-p05"]
    assert len(spread) == 2
    # the opening, the two pages of the spread, the closing, the colophon,
    # the padding that closes the odd count
    assert book.page_count == 1 + 2 + 1 + 1 + 1


def test_a_spread_between_single_pages_starts_on_an_odd_index_with_a_padding_page():
    """M7: the planner honours a template's ``page_side``. A spread opens
    the fold between its pages: its first page must be a left-hand one, an
    odd index. When the count stands even (the opening and one topic have
    placed), the page at it is a right-hand one and the padding page is
    added first -- the P05 spread lands at indices three and four, and the
    padding page at index two records the alignment."""
    story = episode("m7")
    wide = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-m7", kind="episode", preference=("P05",)),
        candidates=(
            *story.candidates,
            a_candidate("ep-m7-cap", "T03", "caption"),
            matcher.Candidate(
                id="ep-m7-photo", type="V07", role="scene", width_px=4000, height_px=2000
            ),
        ),
    )
    units = [the_book()[0], topic("p"), wide, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    spread = [page for page in book.pages if page.unit_id == "unit:episode-m7"]
    assert [page.index for page in spread] == [3, 4]
    padded = [page for page in book.pages if page.role == "padding"]
    assert padded and padded[0].index == 2, "the even count is padded before the spread"
    assert [page.unit_id for page in book.pages[:3]] == [
        "unit:opening",
        "unit:topic-p",
        None,
    ]


def test_a_book_that_fits_only_with_the_service_page_reserved():
    """M7: the cap counts the service page -- while the units are planned it
    is one page smaller, the colophon's (spec/04 line 39: the book's own
    pages included exactly once). The book of an opening, a topic, a
    spread-ready episode and a closing fits a cap of five ONLY because the
    spread (with the padding the even count demands) is passed over for the
    single page, and the colophon takes the last page; without the reserve
    the spread fills the cap and the colophon is refused."""
    story = episode("m7b")
    wide = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-m7b", kind="episode", preference=("P05",)),
        candidates=(
            *story.candidates,
            a_candidate("ep-m7b-cap", "T03", "caption"),
            matcher.Candidate(id="ep-m7b-photo", type="V07", role="scene"),
        ),
    )
    units = [the_book()[0], topic("p"), wide, the_book()[-1]]
    book = planner.plan_book(units, cap=5, profile=PROFILE, even_pages=False)
    assert book.blocked is False, [block.reason for block in book.blocks]
    assert book.page_count == 5
    ep_layout = next(layout for layout in book.layouts if layout.unit_id == "unit:episode-m7b")
    assert ep_layout.template_id != "P05" and ep_layout.page_count == 1, (
        "the spread was passed over for the single page"
    )
    assert book.pages[-1].role == "service"
    cap_hits = [o for o in book.omissions if o.reason.startswith("book_cap:")]
    assert cap_hits, "the passed-over spread is recorded as a cap omission"


def test_input_hash_covers_the_profile_and_every_parameter():
    """M6: the plan is reproducible from its recorded hash -- the hash
    covers the availability profile and every parameter the plan was made
    with, so a change of any of them is a different plan: the cap, the
    even-pages switch, the profile, the matcher's node cap and the service
    and padding templates."""
    units = the_book()
    base = planner.plan_book(units, cap=80, profile=PROFILE)
    assert base.input_hash
    assert planner.plan_book(units, cap=79, profile=PROFILE).input_hash != base.input_hash
    assert (
        planner.plan_book(units, cap=80, profile=Profile(("text",))).input_hash != base.input_hash
    )
    assert (
        planner.plan_book(units, cap=80, profile=PROFILE, even_pages=False).input_hash
        != base.input_hash
    )
    assert (
        planner.plan_book(units, cap=80, profile=PROFILE, max_match_nodes=123).input_hash
        != base.input_hash
    )
    assert (
        planner.plan_book(units, cap=80, profile=PROFILE, service_template="P05").input_hash
        != base.input_hash
    )
    assert (
        planner.plan_book(units, cap=80, profile=PROFILE, padding_template="P04X").input_hash
        != base.input_hash
    )


# The pure planner is run in two separate processes with different hash
# seeds; both must print the one literal manifest hash (M6, AC18 "same
# input repeatability"). The book is the pool of the library's pages: the
# opening, a topic, a story unit and the closing, planned with the service
# page and the padding -- the manifest the book's own colophon closes.
_DETERMINISM_CODE = """
import django
django.setup()

from tests.test_templates_matcher import a_candidate, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.publishing import library, matcher, planner

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))

units = [
    planner.PlannedUnit(
        unit=matcher.Unit(id="unit:opening", kind="opening"),
        candidates=pool_for(library.template("P01")),
    ),
    planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic", kind="topic"),
        candidates=pool_for(library.template("A04")),
    ),
    planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode", kind="episode"),
        candidates=(
            a_candidate("ep-title", "T01", "title"),
            a_candidate("ep-story", "T07", "story"),
        ),
    ),
    planner.PlannedUnit(
        unit=matcher.Unit(id="unit:closing", kind="closing"),
        candidates=pool_for(library.template("P02")),
    ),
]
book = planner.plan_book(units, cap=80, profile=PROFILE)
print(book.as_manifest()["manifest_hash"])
"""

# The one literal hash the two processes must print: the SHA-256 of the
# canonical manifest of the book above, planned under the profile, the cap
# and the node limit above. It is a constant of the inputs, not of the run.
_DETERMINISM_MANIFEST_HASH = "ccf91020e36eff9341a26a2f0f202b4a352e891c36596ffe6dd540cde6947ad2"


def test_the_manifest_repeats_in_other_processes():
    """M6, AC18: the same inputs give the same manifest and the same hashes
    in any process -- the planner, run in two processes whose hash seeds
    differ, prints the one literal manifest hash."""
    code = textwrap.dedent(_DETERMINISM_CODE)
    first = last_line(run_process("travelbook.settings.test", {"PYTHONHASHSEED": "0"}, "-c", code))
    second = last_line(
        run_process("travelbook.settings.test", {"PYTHONHASHSEED": "314159"}, "-c", code)
    )
    assert first == second, "different hash seeds built different manifests"
    assert first == _DETERMINISM_MANIFEST_HASH


def test_no_reorder_and_no_hidden_loss():
    """The units are laid out in the plan's order, whatever the ranking
    would prefer: the layouts' pages strictly increase with the plan."""
    book = planner.plan_book([*reversed(the_book()[:6]), *the_book()[6:]], cap=80, profile=PROFILE)
    assert book.blocked is False
    first = [layout.page_index for layout in book.layouts]
    assert first == sorted(first)
    # the reversed opening lands last among the first six units, not first
    assert book.layouts[0].unit_id.startswith("unit:closing") or (
        book.layouts[0].unit_id != "unit:opening"
    )


def test_no_duplicate_opening_is_refused():
    """AC20: two units of the opening kind are no book -- the planner
    refuses before anything is planned."""
    units = the_book()[:1]
    units.append(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening-2", kind="opening"),
            candidates=pool_for(library.template("P01")),
        )
    )
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is True
    assert book.blocks[0].reason == "opening_missing"


def test_a_cap_no_choice_stays_under_blocks_the_book():
    """AC18/AC20: the cap conflict blocks and reports -- the numbers, and
    no production is scheduled for a blocked plan. Six unit pages plus the
    colophon the book must carry cross a cap of six."""
    units = [*the_book()[:5], the_book()[-1]]
    book = planner.plan_book(units, cap=6, profile=PROFILE)
    assert book.blocked is True
    assert book.blocks[-1].reason == "book_cap"
    assert book.produce == ()


def test_the_hero_of_the_book_is_exact():
    """AC18: the protected hero is placed once in the whole book. The first
    unit takes it (protected candidates try first); the second passes the
    choice that would repeat it over -- the omission recorded -- and plans
    with its other hero."""
    hero_a = a_candidate("hero-a", "V01", "hero", protected=True)
    hero_b = a_candidate("hero-b", "V01", "hero")
    first = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-first", kind="topic"),
        candidates=(hero_a, hero_b, *pool_for(library.template("A04"))[2:]),
    )
    second_pool = [
        pool_for(library.template("A04"))[0],
        hero_a,
        *pool_for(library.template("A04"))[2:],
    ]
    second = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-second", kind="topic"),
        candidates=tuple(second_pool),
    )
    units = [the_book()[0], first, second, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    placed = [p.candidate_id for layout in book.layouts for p in layout.placements]
    assert placed.count("hero-a") == 1
    second_layout = next(layout for layout in book.layouts if layout.unit_id == "unit:topic-second")
    assert "hero-a" not in {p.candidate_id for p in second_layout.placements}
    assert "hero-b" in {p.candidate_id for p in second_layout.placements} or second_layout.unused


def test_a_required_unit_whose_hero_is_taken_blocks():
    """AC18: mandatory failed item blocks. A unit that must use the hero
    the book already placed has no choice left: the plan is blocked and
    schedules nothing."""
    hero = a_candidate("hero-a", "V01", "hero", protected=True)
    first = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-first", kind="topic"),
        candidates=(hero, *pool_for(library.template("A04"))[1:]),
    )
    second = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-second", kind="topic", must_use=("hero-a",)),
        candidates=(hero, *pool_for(library.template("A04"))[1:]),
    )
    book = planner.plan_book([first, second], cap=80, profile=PROFILE)
    assert book.blocked is True
    assert any(block.unit_id == "unit:topic-second" for block in book.blocks)
    assert book.produce == ()


def test_a_taken_subject_is_omitted_not_lost():
    """The pool of a later unit loses every candidate whose subject an
    earlier unit placed -- protected or not -- and each loss is recorded:
    the omission names the candidate and the key that took it (spec/01:
    "record omissions + reasons"; nothing is lost silently)."""
    hero_a = a_candidate("hero-a", "V01", "hero", subject="asset:hero", protected=True)
    hero_b = a_candidate("hero-b", "V01", "hero", subject="asset:hero")
    first = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-first", kind="topic"),
        candidates=(hero_a, hero_b, *pool_for(library.template("A04"))[2:]),
    )
    second_pool = [
        pool_for(library.template("A04"))[0],
        hero_a,
        hero_b,
        *pool_for(library.template("A04"))[2:],
    ]
    second = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-second", kind="topic"),
        candidates=tuple(second_pool),
    )
    book = planner.plan_book(
        [the_book()[0], first, second, the_book()[-1]], cap=80, profile=PROFILE
    )
    assert book.blocked is False, [block.reason for block in book.blocks]
    losses = {
        (omission.ref, omission.reason)
        for omission in book.omissions
        if omission.reason.startswith("exact_used_elsewhere:")
    }
    assert ("hero-b", "exact_used_elsewhere:asset:hero") in losses


def test_a_search_limit_is_named_apart_from_no_fit():
    """AC18: the node cap stops a search and the planner names it
    ``search_limit``, never ``no_fit``."""
    tiny = 1  # every search stops at the first node
    book = planner.plan_book(the_book(), cap=80, profile=PROFILE, max_match_nodes=tiny)
    assert book.blocked is True
    assert any(block.reason == "search_limit" for block in book.blocks)


def test_an_optional_unit_with_no_candidate_content_is_omitted_and_recorded():
    """A unit no candidate stands behind and no template can place is
    omitted: the omission is recorded, with the reason, and the book
    continues without it -- nothing is lost and nothing is falsely
    blocked (AC18)."""
    empty = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-empty", kind="topic"),
        candidates=(),
    )
    units = [the_book()[0], empty, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    recorded = [o for o in book.omissions if o.ref == "unit:topic-empty"]
    assert recorded and recorded[0].reason.startswith("unit_omitted:")
    assert not any(block.unit_id == "unit:topic-empty" for block in book.blocks)


def test_a_unit_with_content_no_choice_can_place_blocks():
    """A unit WITH content that no choice can place blocks the book: the
    story must not vanish -- the scene is the unit's only content, and no
    template of its kind can take it in this build (AC18; "required fail
    blocks")."""
    alone = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-alone", kind="episode"),
        candidates=(matcher.Candidate(id="ep-alone-scene", type="V08", role="scene"),),
    )
    units = [the_book()[0], alone, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=Profile(("text", "photo", "montage")))
    assert book.blocked is True
    assert any(block.unit_id == "unit:episode-alone" for block in book.blocks)
    assert book.produce == ()


def test_an_optional_scene_falls_to_the_literary_page():
    """AC19: a story without a photo -- its scene request not producible in
    this build -- plans as the literary page, and the scene is recorded as
    an omission of the unit, never silently lost."""
    scene = matcher.Candidate(id="ep-s1-scene", type="V08", role="scene")  # not ready, and
    # the profile the planner is given cannot produce a generated picture
    unit = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-s1", kind="episode"),
        candidates=(
            a_candidate("ep-s1-title", "T01", "title"),
            a_candidate("ep-s1-story", "T07", "story"),
            scene,
        ),
    )
    units = [the_book()[0], unit, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=Profile(("text", "photo", "montage")))
    assert book.blocked is False, [block.reason for block in book.blocks]
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:episode-s1")
    chosen = library.template(layout.template_id)
    assert chosen.family == "story"
    assert any(omission.ref == "ep-s1-scene" for omission in book.omissions)


def test_a_comic_without_confirmed_panels_plans_as_literary():
    """AC19: the comic needs its confirmed panels; without them the unit
    plans as the literary page (the same candidates, the same book)."""
    unit = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-c1", kind="episode"),
        candidates=(
            a_candidate("ep-c1-title", "T01", "title"),
            a_candidate("ep-c1-story", "T07", "story"),
        ),
    )
    units = [the_book()[0], unit, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:episode-c1")
    assert layout.template_id in ("S04", "S07")


def test_the_same_inputs_plan_the_same_book():
    """AC18: same input repeatability -- the manifest and its hash are the
    same in any process, and the input hash pins what was planned."""
    first = planner.plan_book(the_book(), cap=80, profile=PROFILE)
    second = planner.plan_book(the_book(), cap=80, profile=PROFILE)
    assert first.input_hash == second.input_hash
    assert first.as_manifest() == second.as_manifest()


def test_the_manifest_carries_the_pages_slots_and_orders():
    """The manifest of the card's deliverable: page indices, template,
    exact slots with the candidate ids, the produce orders with the target
    pixels the slot's rect and dpi give, warnings, omissions, hashes."""
    photo = matcher.Candidate(id="hero", type="V01", role="hero", width_px=3000, height_px=2000)
    unit = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-px", kind="topic"),
        candidates=(
            photo,
            a_candidate("imp", "T05", "impression"),
            a_candidate("cap", "T03", "caption"),
            a_candidate("ttl", "T01", "title"),
        ),
    )
    book = planner.plan_book([unit], cap=80, profile=PROFILE)
    manifest = book.as_manifest()
    assert manifest["page_count"] == book.page_count
    assert manifest["pages"][0]["index"] == 0
    assert manifest["layouts"][0]["placements"], "the hero's slot is named"
    placement = manifest["layouts"][0]["placements"][0]
    assert placement["candidate"] and placement["slot"]
    assert manifest["manifest_hash"] and len(manifest["manifest_hash"]) == 64
    assert manifest["input_hash"] == book.input_hash
    slots = {placement["slot"]: placement for placement in manifest["layouts"][0]["placements"]}
    assert "hero" in "".join(placement["candidate"] for placement in slots.values())
    # a not-ready candidate makes a produce order at the slot's own dpi:
    # the hero is there (ready), the detail is what production must make
    fresh = matcher.Candidate(id="detail-fresh", type="V01", role="detail")
    unit2 = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:topic-px2", kind="topic"),
        candidates=(
            a_candidate("hero2", "V01", "hero"),
            fresh,
            a_candidate("imp2", "T05", "impression"),
            a_candidate("cap2", "T03", "caption"),
            a_candidate("ttl2", "T01", "title"),
        ),
    )
    book2 = planner.plan_book([the_book()[0], unit2, the_book()[-1]], cap=80, profile=PROFILE)
    assert len(book2.produce) >= 1
    order = book2.produce[0]
    slot = library.template(order.template_id).find_slot(order.slot_id)
    dpi = slot.min_dpi or planner.DEFAULT_DPI
    assert order.width_px == int(-(-slot.rect.w * dpi / 25.4 // 1))
    assert order.height_px == int(-(-slot.rect.h * dpi / 25.4 // 1))


def test_one_panorama_is_one_order_at_the_size_its_window_implies():
    """One order per candidate per layout, not one per placement: the
    not-ready panorama of P05 is ONE component seen through two windows
    (``same_asset_as``), and the layout asks for it once, at the size of
    the whole source the window implies -- the slot's pixels at its dpi
    divided by the window's shares, a place the V07 type takes (a page's
    own share would be refused). A text fill asks for no production."""
    from travelbook.artwork import photos

    story = episode("m2")
    panorama = matcher.Candidate(id="ep-m2-photo", type="V07", role="scene")
    wide = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:episode-m2", kind="episode", preference=("P05",)),
        candidates=(
            *story.candidates,
            matcher.Candidate(id="ep-m2-cap", type="T03", role="caption"),
            panorama,
        ),
    )
    units = [the_book()[0], wide, the_book()[-1]]
    book = planner.plan_book(units, cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    orders = [order for order in book.produce if order.candidate_id == "ep-m2-photo"]
    assert len(orders) == 1, "one component through two windows is one order"
    order = orders[0]
    photos.place_of("V07", (order.width_px, order.height_px))
    # the whole source the window implies, never one window's share of a page
    assert order.width_px > 2 * order.height_px
    assert not [order for order in book.produce if order.candidate_id == "ep-m2-cap"]


def test_a_book_without_opening_or_closing_is_refused():
    """The opening and the closing are included exactly once: a plan of
    topics alone is blocked with the missing kind named."""
    book = planner.plan_book([topic("only")], cap=80, profile=PROFILE)
    assert book.blocked is True
    assert {block.reason for block in book.blocks} >= {"opening_missing", "closing_missing"}
