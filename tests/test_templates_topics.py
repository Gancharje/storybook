"""The pages PR-24 adds around the ten golden templates: V01, V02, A04-A08,
C01 and C02 and the evaluation page I01P, with their variants.

The coverage rule they are written for (PR-24.md, spec/04 line 32): a sparse
root topic -- a hero and a title and nothing else -- is shown reachable by
role set: a page whose chosen variant asks for nothing beyond the unit's
roles; and a full one -- hero, impression, details, captions -- likewise.
No slot accepts a type the catalogue gives no such role; the protected hero
occurs once per choice and accepts the original photo; optional content is a
separate variant, never a blank region. The matcher that really plans these
pages is PR-26.

The fillability tables say what fills each slot of every new template and
variant, split by what this branch really makes and what waits. What the
branch makes is derived from code, never typed by hand: every text type (L5
writes text, the catalog stores it) and the graphics renderers of PR-21
(``graphics.RENDERERS``, I01-I09 and V11). What waits is derived the same
way: every type whose declared production has no producer on this branch --
today the photo, cutout and montage types (V01, V06, V07, V10, V12 of
PR-20) and the generated types of PR-22 (V02, V03, V04 among them).
"""

import re
from itertools import pairwise

import pytest

from tests.test_templates_library import ALL_IDS, BOOK_IDS
from travelbook.artwork.graphics import RENDERERS
from travelbook.catalog import registry
from travelbook.catalog import rules as catalog_rules
from travelbook.publishing import capacity, library

NEW_IDS = ("V01", "V02", "A04", "A05", "A06", "A07", "A08", "C01", "C02", "I01P")

# What this branch produces, derived from the code: the types the catalogue
# makes as text, and the families a renderer of PR-21 draws.
PRODUCIBLE = frozenset(RENDERERS) | frozenset(
    component_type
    for component_type, rule in catalog_rules.rules().items()
    if rule.production == "text"
)

# What waits, derived the same way: every type whose declared production has
# no producer on this branch. Today that is the photo, cutout and montage
# productions of PR-20 (V01, V06, V07, V10, V12) and the generated types of
# PR-22 (V02, V03, V04 among them). A slot that names one of these says so
# in its waiting row of the table below.
WAITING = frozenset(
    component_type
    for component_type, rule in catalog_rules.rules().items()
    if rule.production not in ("text", "vector", "template")
)

# The role floors come from the contracts, not from today's pages: the
# catalogue names a line range per text type in ``format_geometry`` ("1–3
# строки" and kin); the role's contract minimum is the lowest bottom of the
# ranges its accepted types name. Where the contract gives no number ("по
# бюджету") there is no floor from the contract, and what today's pages
# hold is pinned as a pin, in the named samples below -- nothing here is
# silently a pin.
CONTRACT_RANGE = re.compile(r"(\d+)–(\d+)\s*строк")


def contract_range(component_type):
    """The line range the catalogue names for one text type: (minimum,
    maximum), or None where the budget is the slot's own."""
    found = CONTRACT_RANGE.search(registry.get(component_type).format_geometry)
    return (int(found.group(1)), int(found.group(2))) if found else None


# Texts measured to fit, one for the narrowest slot of each kind a page asks
# for; a drifted font or a shrunk slot breaks the named case loudly. These
# are pins of today's pages, not contract floors.
FITS_SAMPLES = (
    ("V01", "title", "Зима на Байкале: лёд, ветер и три часа до заката"),
    ("V02", "p1_cap", "Утро на перевале, до тумана"),
    ("A04", "impression", "Место, где начинается дорога: тихо, высоко, и до воды — рукой подать."),
    (
        "A05",
        "impression",
        "Тише места я не встречал: только ветер, вода и наше собственное дыхание.",
    ),
    ("A07", "cap", "Тропа к озеру в семь утра — до первой лодки и первого ветра"),
    ("A07", "meta", "Байкал, 12 августа 2024"),
    (
        "A07",
        "note",
        "Сто метров до воды — и столько же обратно в гору. Мы сидели до заката и ушли последними.",
    ),
    ("C02", "c1", "Кружка, прошедшая с нами три страны и две починки."),
    (
        "I01P",
        "impression",
        "Дорога стоила каждого километра: восемь из десяти и ни одного сожаления.",
    ),
)

# The fillability tables: for every new template and declared variant, the
# types this branch produces that can fill each slot of the choice; and, per
# slot of these pages, the types whose producers wait (PR-20 photos, PR-22
# generated). The pairs themselves are pinned for the whole library in
# tests/test_templates_library.py.
_TITLE = ("T01", "T10")
_CAPTION = ("T03", "T04", "T05")
_LEDE = ("T02", "T05")
_EMPTY: tuple[str, ...] = ()
_EXPECTED_PRODUCED = {
    "V01": {
        "no_caption": {"title": _TITLE, "hero_full": _EMPTY},
        "captioned": {"title": _TITLE, "hero_cap": _EMPTY, "cap": ("T02", "T03", "T04", "T05")},
    },
    "V02": {
        "two": {
            "title": _TITLE,
            "p1w": _EMPTY,
            "p1w_cap": _CAPTION,
            "p2w": _EMPTY,
            "p2w_cap": _CAPTION,
        },
        "three": {
            "title": _TITLE,
            "p1": _EMPTY,
            "p1_cap": _CAPTION,
            "p2": _EMPTY,
            "p2_cap": _CAPTION,
            "p3_wide": _EMPTY,
            "p3w_cap": _CAPTION,
        },
        "four": {
            "title": _TITLE,
            "p1": _EMPTY,
            "p1_cap": _CAPTION,
            "p2": _EMPTY,
            "p2_cap": _CAPTION,
            "p3": _EMPTY,
            "p3_cap": _CAPTION,
            "p4": _EMPTY,
            "p4_cap": _CAPTION,
        },
    },
    "A04": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "impression": _LEDE,
            "hero": _EMPTY,
            "d1": _EMPTY,
            "d1_caption": _CAPTION,
        }
    },
    "A05": {library.DEFAULT_VARIANT: {"title": _TITLE, "hero": _EMPTY, "impression": _LEDE}},
    "A06": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "hero": _EMPTY,
            "d1": _EMPTY,
            "d1_caption": _CAPTION,
            "d2": _EMPTY,
            "d2_caption": _CAPTION,
        }
    },
    "A07": {
        "with_meta": {
            "title": _TITLE,
            "hero": _EMPTY,
            "cap": _CAPTION,
            "note": _LEDE,
            "meta": ("T09",),
        },
        "no_meta": {"title": _TITLE, "hero": _EMPTY, "cap": _CAPTION, "note": _LEDE},
    },
    "A08": {
        "with_header": {"header": _EMPTY, "title": _TITLE, "hero": _EMPTY},
        "no_header": {"title_high": _TITLE, "hero_tall": _EMPTY},
    },
    "C01": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "i1": _EMPTY,
            "i1_cap": _CAPTION,
            "i2": _EMPTY,
            "i2_cap": _CAPTION,
        }
    },
    "C02": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "i1": _EMPTY,
            "c1": _CAPTION,
            "i2": _EMPTY,
            "c2": _CAPTION,
            "i3": _EMPTY,
            "c3": _CAPTION,
            "i4": _EMPTY,
            "c4": _CAPTION,
        }
    },
    "I01P": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "subject": _EMPTY,
            "subject_cap": _CAPTION,
            "rating": ("I01", "I02", "I03"),
            "impression": ("T05",),
        }
    },
}

# The waiting rows, per slot that names a waiting type: the photo producers
# of PR-20 and the generated types of PR-22.
_WAITING_PHOTOS = ("V01", "V02", "V03", "V04", "V10")  # collection/detail cells
_EXPECTED_WAITING = {
    "V01": {"hero_full": ("V01",), "hero_cap": ("V01",)},
    "V02": {
        "p1w": _WAITING_PHOTOS,
        "p2w": _WAITING_PHOTOS,
        "p1": _WAITING_PHOTOS,
        "p2": _WAITING_PHOTOS,
        "p3_wide": _WAITING_PHOTOS,
        "p3": _WAITING_PHOTOS,
        "p4": _WAITING_PHOTOS,
    },
    "A04": {"hero": ("V01",), "d1": _WAITING_PHOTOS},
    "A05": {"hero": ("V01",)},
    "A06": {"hero": ("V01", "V07"), "d1": _WAITING_PHOTOS, "d2": _WAITING_PHOTOS},
    "A07": {"hero": ("V01",)},
    "A08": {"header": ("V06",), "hero": ("V01",), "hero_tall": ("V01",)},
    "C01": {"i1": _WAITING_PHOTOS, "i2": _WAITING_PHOTOS},
    "C02": {
        "i1": _WAITING_PHOTOS,
        "i2": _WAITING_PHOTOS,
        "i3": _WAITING_PHOTOS,
        "i4": _WAITING_PHOTOS,
    },
    "I01P": {"subject": ("V01",)},
}

# The fit of every hero slot of the new pages, pinned so a change either way
# is a deliberate edit (H2). The precedent of the golden family holds: the
# golden visual page V00 keeps its hero whole (`contain`), the golden topic
# pages A01/A02 and the story page S01 crop theirs to the band (`cover`).
# V01's two heroes are the declared full-bleed photo page and stay `cover`;
# A06's hero is the one panorama-shaped hero (2.0:1) and takes the wide
# photo producer. "Exact" means the exact asset, once, never replaced by
# art, cropped only by a subject-safe crop that keeps the protected subject
# -- the producer's job, verified by PR-25 and PR-28, with the worst-case
# shares recorded in ADR-0053.
HERO_FITS = {
    ("V01", "hero_full"): "cover",
    ("V01", "hero_cap"): "cover",
    ("A04", "hero"): "cover",
    ("A05", "hero"): "cover",
    ("A06", "hero"): "cover",
    ("A07", "hero"): "contain",
    ("A08", "hero"): "cover",
    ("A08", "hero_tall"): "cover",
}


def choice_ids(template):
    """The usable choices of one template: its declared variants, or the one
    implicit variant of a template that declares none."""
    if template.variants:
        return tuple(variant.id for variant in template.variants)
    return (library.DEFAULT_VARIANT,)


def choices():
    """Every usable (template, variant) choice of the whole library."""
    for template in library.templates().values():
        for variant_id in choice_ids(template):
            yield template, variant_id


def produced_fillers(slot):
    """The types this branch produces that can fill one slot, sorted."""
    return tuple(sorted({pair_type for pair_type, _ in slot.pairs if pair_type in PRODUCIBLE}))


def waiting_fillers(slot):
    """The accepted types whose producer waits, sorted."""
    return tuple(sorted({pair_type for pair_type, _ in slot.pairs if pair_type in WAITING}))


def produced_table(ids):
    found = {}
    for template_id in ids:
        template = library.template(template_id)
        rows = {}
        for variant_id in choice_ids(template):
            rows[variant_id] = {
                slot.id: produced_fillers(slot)
                for page in range(template.page_count)
                for slot in template.variant_slots(variant_id, page=page)
            }
        found[template_id] = rows
    return found


def waiting_table(ids):
    found = {}
    for template_id in ids:
        template = library.template(template_id)
        rows = {}
        for variant_id in choice_ids(template):
            for page in range(template.page_count):
                for slot in template.variant_slots(variant_id, page=page):
                    if waiting_fillers(slot):
                        rows[slot.id] = waiting_fillers(slot)
        found[template_id] = rows
    return found


# -- every new page loads, inside the content box, without overlaps ---------


@pytest.mark.parametrize("template_id", NEW_IDS)
def test_a_pr24_template_loads_in_the_whole_library(template_id):
    assert library.problems() == ()
    template = library.template(template_id)
    assert template is not None
    assert template.version == library.VERSION
    assert template.style_version == "1"
    assert template.page_side == "either"
    assert template.page_count == 1 == len(template.pages)
    assert template.kinds and set(template.kinds) <= set(library.UNIT_KINDS)
    assert set(template.kinds) <= {"topic", "episode"}


@pytest.mark.parametrize("template_id", NEW_IDS)
def test_every_slot_of_a_pr24_page_lies_in_the_content_box(template_id):
    template = library.template(template_id)
    page_box = (0.0, 0.0, *library.PAGE_MM)
    for slot in template.page().slots:
        assert slot.rect.inside(page_box), (template_id, slot.id)
        assert slot.rect.inside(template.content_box), (template_id, slot.id)
    for decoration in template.page().decorations:
        assert decoration.rect.inside(page_box), (template_id, decoration.id)


@pytest.mark.parametrize("template_id", NEW_IDS)
def test_no_two_slots_of_a_choice_overlap(template_id):
    """A chosen variant keeps its slots apart: no two slots of one choice
    share area, and no permit is needed on these pages. That every choice is
    a whole page with no blank band is the span test's own assertion; that
    every slot belongs to a variant is the loader's."""
    template = library.template(template_id)
    for variant_id in choice_ids(template):
        slots = template.variant_slots(variant_id)
        for position, first in enumerate(slots):
            for second in slots[position + 1 :]:
                assert not first.rect.overlaps(second.rect), (
                    template_id,
                    variant_id,
                    first.id,
                    second.id,
                )


def test_every_choice_spans_its_page_without_a_blank_band():
    """M1: a chosen variant is a whole page, not a layout with a hole. The
    slots of every choice of every new page begin at or above the stated
    top (21mm; the header strip of A08 reaches 14) and run to at least the
    stated bottom (214mm), and no horizontal band of more than the stated
    20mm inside that span is left without a slot. It measures the slot
    rectangles of the library -- the authored geometry --, not rendered
    content; the printed page is the production renderer's proof (PR-28,
    the fourth round's D5)."""
    TOP, BOTTOM, LARGEST_BAND = 21.0, 214.0, 20.0
    for template, variant_id in choices():
        if template.id not in NEW_IDS:
            continue
        intervals = sorted(
            (slot.rect.y, slot.rect.bottom) for slot in template.variant_slots(variant_id)
        )
        merged: list[list[float]] = []
        for low, high in intervals:
            if merged and low - merged[-1][1] <= LARGEST_BAND:
                merged[-1][1] = max(merged[-1][1], high)
            else:
                merged.append([low, high])
        assert len(merged) == 1, (template.id, variant_id, merged)
        assert merged[0][0] <= TOP, (template.id, variant_id, merged[0][0])
        assert merged[0][1] >= BOTTOM, (template.id, variant_id, merged[0][1])


def test_a_template_id_is_not_a_component_type_and_the_pairs_reach_the_registry():
    """The namespaces are separate tables: ``V01`` names a template here and
    the photo type in the catalogue; the loader checks a slot's pairs against
    the catalogue, never a template id against it."""
    assert library.template("V01") is not None
    assert registry.get("V01") is not None
    for template_id in NEW_IDS:
        for slot in library.template(template_id).page().slots:
            for pair_type, pair_role in slot.pairs:
                entry = registry.get(pair_type)
                assert entry is not None and pair_role in entry.slot_roles


def test_a_pr24_template_says_the_scope_the_plan_fills():
    for template_id in NEW_IDS:
        section = library.template(template_id).section
        assert section is not None
        assert section.token in library.SECTION_TOKENS
        assert section.style in library.styles()


# -- the variants the card names -------------------------------------------


def test_v01_carries_the_no_caption_and_the_captioned_choice():
    template = library.template("V01")
    assert choice_ids(template) == ("no_caption", "captioned")
    # the sparse choice fills the page with a full-height hero; the captioned
    # choice keeps the shorter hero and its caption band -- the two heroes
    # overlap on the page and live in different variants
    assert [slot.id for slot in template.variant_slots("no_caption")] == ["title", "hero_full"]
    assert [slot.id for slot in template.variant_slots("captioned")] == [
        "title",
        "hero_cap",
        "cap",
    ]
    assert template.slot("hero_full").rect.overlaps(template.slot("hero_cap").rect)
    assert template.slot("hero_full").rect.bottom == template.content_box[3]
    # the caption is bound to the hero's subject for the caption role only, so
    # the slot may still carry an impression or an intro of its own
    cap = template.slot("cap")
    assert cap.same_subject_as == "hero_cap"
    assert cap.same_subject_roles == ("caption",)


def test_v02_carries_the_two_three_and_four_photo_choices():
    template = library.template("V02")
    assert choice_ids(template) == ("two", "three", "four")
    assert [slot.id for slot in template.variant_slots("two")] == [
        "title",
        "p1w",
        "p1w_cap",
        "p2w",
        "p2w_cap",
    ]
    assert [slot.id for slot in template.variant_slots("three")] == [
        "title",
        "p1",
        "p1_cap",
        "p2",
        "p2_cap",
        "p3_wide",
        "p3w_cap",
    ]
    assert [slot.id for slot in template.variant_slots("four")] == [
        "title",
        "p1",
        "p1_cap",
        "p2",
        "p2_cap",
        "p3",
        "p3_cap",
        "p4",
        "p4_cap",
    ]
    # every choice tiles the picture area below the title band in full-width
    # rows: no grid cell of the choice is left as a hole for a photo the unit
    # does not have
    for variant_id in choice_ids(template):
        rows = grid_rows(template.variant_slots(variant_id))
        assert rows, variant_id
        for low, high, spans in rows:
            assert low >= 52, (variant_id, low)  # below the title band
            assert spans, (variant_id, low, high)


def grid_rows(slots, gutter: float = 4.0):
    """The full-width rows the slots of a choice tile: y-bands in which the
    covered x-union runs across the content width (the authored gutters
    excepted). A band whose pictures stop short of one side is a grid hole;
    returns ``[(low, high, spans)]`` for every band below y 52."""
    bands = []
    for slot in sorted((item for item in slots if item.rect.y >= 52), key=lambda s: s.rect.y):
        for row in bands:
            if slot.rect.y - row["high"] <= gutter:
                row["high"] = max(row["high"], slot.rect.bottom)
                row["intervals"].append((slot.rect.x, slot.rect.right))
                break
        else:
            bands.append(
                {
                    "low": slot.rect.y,
                    "high": slot.rect.bottom,
                    "intervals": [(slot.rect.x, slot.rect.right)],
                }
            )
    rows = []
    for row in bands:
        intervals = sorted(row["intervals"])
        merged: list[list[float]] = []
        for low, high in intervals:
            if merged and low - merged[-1][1] <= gutter:
                merged[-1][1] = max(merged[-1][1], high)
            else:
                merged.append([low, high])
        spans = (
            len(merged) == 1
            and merged[0][0] <= 14 + gutter / 2
            and merged[0][1] >= 166 - gutter / 2
        )
        rows.append((row["low"], row["high"], spans))
    return rows


def test_a_four_that_leaves_one_cell_empty_is_a_grid_hole(tmp_path):
    """M5, the mutation: the real property of the grid check is full-width
    rows. A `four` whose bottom row keeps only the bottom-left cell passes
    the loader but leaves the bottom-right cell empty, and the row check
    names it."""
    import json

    document = json.loads((library.TEMPLATES / "V02.json").read_bytes())
    document["id"] = "F82"
    document["description"] = "SYNTHETIC TEST ONLY: V02 with a grid-hole variant."
    # the bottom-right cell and the wide third row leave with the mutation,
    # so every remaining slot is carried by a variant
    names = {"p4", "p4_cap", "p3_wide", "p3w_cap"}
    document["pages"][0]["slots"] = [
        slot for slot in document["pages"][0]["slots"] if slot["id"] not in names
    ]
    document["variants"] = [variant for variant in document["variants"] if variant["id"] != "three"]
    document["variants"][1]["slots"] = [
        "title",
        "p1",
        "p1_cap",
        "p2",
        "p2_cap",
        "p3",
        "p3_cap",
    ]
    path = tmp_path / "grid_hole.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert library.problems([path]) == ()
    record = library.load([path]).get("F82")
    rows = grid_rows(record.variant_slots("four"))
    assert any(not spans for _low, _high, spans in rows), rows


def test_a08_gives_the_no_header_choice_so_no_page_forces_a_header_asset():
    template = library.template("A08")
    assert choice_ids(template) == ("with_header", "no_header")
    # the two choices are two layouts, not one layout and its remainder: the
    # sparse choice carries its own higher title and its taller hero, the way
    # V01 carries two heroes
    assert [slot.id for slot in template.variant_slots("with_header")] == [
        "header",
        "title",
        "hero",
    ]
    assert [slot.id for slot in template.variant_slots("no_header")] == [
        "title_high",
        "hero_tall",
    ]
    header = template.slot("header")
    assert header.required is False
    assert header.pairs == (("V06", "header_art"),)
    assert template.slot("hero_tall").rect.overlaps(template.slot("hero").rect)
    assert template.slot("hero_tall").rect.bottom == template.content_box[3]


def test_a07_carries_the_no_meta_choice_so_the_optional_type_stays_optional():
    """M4: T09 is optional in the catalogue, so the only portrait-hero page
    does not force a date or a place: the choice without the meta slot is a
    whole page."""
    template = library.template("A07")
    assert choice_ids(template) == ("with_meta", "no_meta")
    assert [slot.id for slot in template.variant_slots("no_meta")] == [
        "title",
        "hero",
        "cap",
        "note",
    ]
    assert [slot.id for slot in template.variant_slots("with_meta")] == [
        "title",
        "hero",
        "cap",
        "note",
        "meta",
    ]
    assert template.slot("meta").required is False


def test_a_slot_a_variant_omits_is_not_required():
    """M4: no choice of these pages forces a type the book may go without.
    The catalogue names no optional type since PR-19's final rules ("no
    type is required or optional of its own", ADR-0048): whether a book may
    go without a slot is the chosen variant's business, and the loader
    already refuses a required slot outside a variant
    (`missing_required_slot`). What is this PR's own to pin: over the ten
    new pages, a slot a declared choice omits (A07's `no_meta`, V01's
    `no_caption`, A08's `no_header` among them) is never required."""
    for template_id in NEW_IDS:
        template = library.template(template_id)
        for slot in template.page().slots:
            if template.variants and any(
                slot.id not in variant.slots for variant in template.variants
            ):
                assert slot.required is False, (template_id, slot.id)


# -- what fills the slots: the tables ----------------------------------------


def test_the_fillability_table_names_the_producers_of_every_new_slot():
    found = produced_table(NEW_IDS)
    assert found == _EXPECTED_PRODUCED


def test_the_waiting_rows_name_the_types_without_a_producer():
    found = waiting_table(NEW_IDS)
    assert found == _EXPECTED_WAITING


def test_producible_names_only_types_the_branch_makes():
    """H1: the set is derived from the code, so it cannot quietly claim a
    producer this branch does not have. A member is either a family a
    renderer of PR-21 draws or a type the catalogue makes as text; nothing
    whose producer waits is inside."""
    for component_type in PRODUCIBLE:
        rule = catalog_rules.rules()[component_type]
        assert rule.production == "text" or component_type in RENDERERS, component_type
    assert PRODUCIBLE.isdisjoint(WAITING)
    # and the waiting side is the complement over the pairs these pages name
    for template_id in NEW_IDS:
        for slot in library.template(template_id).page().slots:
            for pair_type, _ in slot.pairs:
                assert pair_type in PRODUCIBLE or pair_type in WAITING, (
                    template_id,
                    slot.id,
                    pair_type,
                )


def test_the_evaluation_slot_is_drawn_by_the_real_graphics_producer():
    """H1, the wiring: the I01P rating slot is drawn into by the graphics
    producer of PR-21, for every family it accepts, at the slot's own size."""
    from tests.test_graphics import req
    from travelbook.artwork.graphics import Slot, render

    slot = library.template("I01P").slot("rating")
    width, height = slot.rect.w, slot.rect.h
    assert (width, height) == (152.0, 32.0)
    assert 3.0 <= width / height <= 5.0  # the contract of I01 and I03 (M6)
    target = Slot(width, height, "claim:c1")
    made = (
        render(
            req(
                "I01",
                {
                    "claim_ref": "claim:c1",
                    "label": "Дорога",
                    "numeric_value": 8,
                    "scale_min": 1,
                    "scale_max": 10,
                    "unit": "из 10",
                },
            ),
            target,
        ),
        render(
            req(
                "I01",
                {
                    "claim_ref": "claim:c1",
                    "label": "Тихо и тепло",
                    "numeric_value": None,
                    "scale_min": None,
                    "scale_max": None,
                    "unit": None,
                },
            ),
            target,
        ),
        render(
            req("I02", {"claim_ref": "claim:c1", "icon_key": "mountain", "label": "Горы"}), target
        ),
        render(req("I03", {"claim_ref": "claim:c1", "label": "Любимое место!"}), target),
    )
    assert len(made) == 4
    for graphic in made:
        assert graphic.svg
        assert "viewBox" in graphic.svg


# -- the hero stays exact, sparse and full topics stay reachable -------------


def test_the_hero_stays_exact_wherever_a_choice_asks_for_one():
    """A choice carries at most one hero slot, and it accepts the original
    photo: the protected hero is exact and occurs once (a collection page
    asks for no hero at all)."""
    for template_id in NEW_IDS:
        template = library.template(template_id)
        for variant_id in choice_ids(template):
            heroes = [
                slot for slot in template.variant_slots(variant_id) if slot.takes_role("hero")
            ]
            assert len(heroes) <= 1, (template_id, variant_id)
            for hero in heroes:
                assert hero.takes_type("V01"), (template_id, variant_id)


def test_the_fit_of_every_hero_slot_is_pinned():
    found = {
        (template.id, slot.id): slot.fit
        for template, variant_id in choices()
        if template.id in NEW_IDS
        for slot in template.variant_slots(variant_id)
        if slot.takes_role("hero")
    }
    assert found == HERO_FITS


def test_a_cover_slot_of_the_new_pages_accepts_only_the_photo_or_the_wide_photo():
    """M7: a `cover` slot crops what it is given, so it accepts only the
    original photo (whose contract names no aspect) and, on a strip or hero
    between 2:1 and 4:1, the wide photo producer. The cutouts, illustrations
    and detail crops (V02, V03, V04, V10) are `contain` only on these pages,
    as the golden A03 and C01 keep them; no ranged type sits on a `cover`
    slot whose aspect its contract excludes."""
    ranged = {"V04": (2 / 3, 3 / 2), "V07": (2 / 1, 4 / 1), "V10": (1 / 1, 3 / 2)}
    for template_id in NEW_IDS:
        for slot in library.template(template_id).page().slots:
            if not slot.is_raster or slot.fit != "cover":
                continue
            types = {pair_type for pair_type, _ in slot.pairs}
            assert types <= {"V01", "V07"}, (template_id, slot.id, sorted(types))
            aspect = slot.rect.w / slot.rect.h
            if "V07" in types:
                assert ranged["V07"][0] <= aspect <= ranged["V07"][1], (template_id, slot.id)
            for pair_type, (low, high) in ranged.items():
                if pair_type in types:
                    assert low <= aspect <= high, (template_id, slot.id, pair_type)


def test_a_sparse_topic_of_hero_and_title_is_reachable_by_role_set():
    """A unit that carries only a title and a hero has a declared variant
    whose role set is exactly the unit's: every slot of the choice takes one
    of the unit's roles and no other. This is the role-set reading of
    reachability, the part a table can know; the matcher of PR-26 weighs
    photo count, aspect, fit and producers, and decides the real fit."""
    matches = []
    for template, variant_id in choices():
        slots = template.variant_slots(variant_id)
        roles = {role for slot in slots for _, role in slot.pairs}
        if roles == {"title", "hero"}:
            matches.append((template.id, variant_id))
    assert ("V01", "no_caption") in matches
    assert ("A08", "no_header") in matches


def test_a_full_topic_of_hero_impression_details_and_captions_is_reachable_by_role_set():
    """A unit with a title, a hero, an impression, details and captions has
    a declared variant whose every slot takes one of the unit's roles, and
    whose page uses the whole unit. Reachable by role set; the matcher of
    PR-25 decides the real fit."""
    unit_roles = {"title", "hero", "impression", "detail", "caption"}
    wanted = {"hero", "impression", "detail", "caption"}
    matches = []
    for template, variant_id in choices():
        slots = template.variant_slots(variant_id)
        fillable = all(
            any(pair_role in unit_roles for _, pair_role in slot.pairs) for slot in slots
        )
        page_roles = {role for slot in slots for _, role in slot.pairs}
        if fillable and wanted <= page_roles:
            matches.append((template.id, variant_id))
    assert matches == [("A04", library.DEFAULT_VARIANT)]


# -- the measured slots ------------------------------------------------------


@pytest.mark.parametrize("template_id", NEW_IDS)
def test_a_text_slot_holds_its_role_contract_minimum_measured(template_id):
    """M3: the floor is read per slot for the slot's own type -- the most
    demanding contract minimum among the types the slot accepts, parsed
    from the catalogue's ``format_geometry`` -- and the lines are measured
    per script through PR-23's estimate. The fourth round's D3: the ``min``
    this test took before left the floor at one line for every slot that
    accepts a one-line type. The most demanding accepted type's full range
    is sampled where it matters, in the test below."""
    for slot in library.template(template_id).page().slots:
        if not slot.is_text:
            continue
        ranges = [contract_range(pair_type) for pair_type, _ in slot.pairs]
        minimums = [low for low, _high in (item for item in ranges if item is not None)]
        if not minimums:
            continue  # budget types only: the pins below carry the numbers
        found = capacity.capacity(library.text_spec(slot, slot.style), script="cyrillic")
        assert found.lines >= max(minimums), (template_id, slot.id, found, max(minimums))


def test_the_narrowest_caption_slot_holds_its_full_contract_range():
    """M3, the sample: A04.d1_caption is the narrowest caption slot of these
    pages (48mm), and it holds the full 1–3 line range of T04, its most
    demanding accepted type, at the pinned caption size, per script."""
    slot = library.template("A04").slot("d1_caption")
    assert (slot.rect.w, slot.rect.h) == (48.0, 24.0)
    assert slot.pairs == (("T03", "caption"), ("T04", "caption"), ("T05", "caption"))
    found = capacity.capacity(library.text_spec(slot, slot.style), script="cyrillic")
    assert found.lines >= 3  # T04: 1–3 строки
    # the origin of 65 (the fourth round's D3): the Cyrillic estimate gives
    # 20 characters a line at this 48 mm and the pinned caption size -- the
    # slot measures 100 over the five lines it holds -- so T04's three lines
    # are 60, and the pin keeps a margin above them
    assert found.characters >= 65


def test_v02s_caption_bands_hold_two_lines_against_t04s_three():
    """D3, the named shortfall, asserted: T04's contract range runs to three
    lines, and V02's caption bands (12 mm) hold exactly two. The A04 sample
    above holds the full range; V02's bands do not, and the deficit is
    pinned here and recorded in ADR-0053, not papered over."""
    for slot_id in ("p1w_cap", "p2w_cap", "p1_cap", "p2_cap", "p3w_cap", "p3_cap", "p4_cap"):
        slot = library.template("V02").slot(slot_id)
        assert slot.rect.h == 12.0, (slot_id, slot.rect)
        found = capacity.capacity(library.text_spec(slot, slot.style), script="cyrillic")
        assert found.lines == 2, (slot_id, found)


@pytest.mark.parametrize(
    ("template_id", "slot_id", "text"),
    [(template_id, slot_id, text) for template_id, slot_id, text in FITS_SAMPLES],
)
def test_a_named_text_of_the_role_fits_its_slot(template_id, slot_id, text):
    slot = library.template(template_id).slot(slot_id)
    assert capacity.fits(library.text_spec(slot, slot.style), text) == (True, None)


def test_a_title_longer_than_the_slot_holds_is_named_too_many_lines():
    slot = library.template("V01").slot("title")
    spec = library.text_spec(slot, "title")
    assert capacity.fits(spec, "слово " * 12) == (False, "too_many_lines")


# -- the count the specification asks for -----------------------------------


def geometry_signature(slots):
    """The geometry of one page of a choice: rectangle, roles and source
    window per slot, the slot ids left out. Two pages with the same
    signature show the same layout with different names; a window is part
    of the geometry, for two choices may show one asset through different
    windows."""
    return tuple(
        sorted(
            (
                (slot.rect.x, slot.rect.y, slot.rect.w, slot.rect.h),
                tuple(sorted({role for _, role in slot.pairs})),
                slot.source_window,
            )
            for slot in slots
        )
    )


def choice_signature(template, variant_id):
    """The signature over every page of the choice, page by page (since the
    review's second round, G2: the subset rule compares coverage per page
    of a spread, never the spread flattened)."""
    return tuple(
        geometry_signature(template.variant_slots(variant_id, page=page))
        for page in range(template.page_count)
    )


# The bound of the amended D2, square millimetres: a pure-subset choice
# stays a distinct usable layout while the area it leaves uncovered is at
# most this. Its origin: the largest block a template of this library omits
# by design is A07's meta block in `no_meta` -- 52 x 20 mm = 1,040 mm2 --
# and the bound is that block rounded up to a 60 x 20 one.
UNCOVERED_AREA_BOUND_MM2 = 1200.0


def uncovered_area(larger_slots, smaller_slots):
    """The 2D area the larger choice's slots cover and the smaller choice's
    do not: the union of the other variant's slots minus this variant's
    slots, in square millimetres (the amended D2). Exact: the cells between
    the larger choice's slot edges are counted whole, and a cell centre can
    only sit strictly inside or strictly outside a rectangle."""
    big = [slot.rect for slot in larger_slots]
    small = [slot.rect for slot in smaller_slots]
    xs = sorted({value for rect in big for value in (rect.x, rect.right)})
    ys = sorted({value for rect in big for value in (rect.y, rect.bottom)})
    found = 0.0
    for x0, x1 in pairwise(xs):
        for y0, y1 in pairwise(ys):
            middle_x, middle_y = (x0 + x1) / 2, (y0 + y1) / 2
            in_big = any(
                rect.x <= middle_x <= rect.right and rect.y <= middle_y <= rect.bottom
                for rect in big
            )
            in_small = any(
                rect.x <= middle_x <= rect.right and rect.y <= middle_y <= rect.bottom
                for rect in small
            )
            if in_big and not in_small:
                found += (x1 - x0) * (y1 - y0)
    return found


def distinctness_problems(records):
    """The distinctness rule of PR-24 over the given records, per page since
    the review's second round (G2): no two choices of one record share the
    geometry of every page, and where one choice is a subset of another ON
    A PAGE, the slots it omits there must be covered by the bands of the
    slots it keeps on that page (a subset that leaves the omitted band
    uncovered pads the count and is refused), and the area the removal
    leaves uncovered on that page must stay at most the bound (the amended
    D2, measured in 2D -- the union of the other choice's slots minus this
    choice's; the message names the variant, that area and the bound).
    Since PR-25 a choice with no slots is a padding page (the schema names
    ``slots: []`` a padding choice): it is skipped here -- it covers
    nothing, so it can neither collide with a geometry nor pad the count."""
    found = []
    for template in records:
        page_sets: dict[str, dict[int, set]] = {}
        page_slots: dict[str, dict[int, list]] = {}
        for variant_id in choice_ids(template):
            per_page_slots = {
                page: template.variant_slots(variant_id, page=page)
                for page in range(template.page_count)
            }
            if not any(per_page_slots.values()):
                continue
            page_slots[variant_id] = per_page_slots
            page_sets[variant_id] = {
                page: set(geometry_signature(slots)) for page, slots in per_page_slots.items()
            }
        names = sorted(page_sets)
        for position, first in enumerate(names):
            for second in names[position + 1 :]:
                pages = sorted(page_sets[first])
                if all(page_sets[first][page] == page_sets[second][page] for page in pages):
                    found.append((template.id, first, second))
                    continue
                for page in pages:
                    first_set, second_set = page_sets[first][page], page_sets[second][page]
                    smaller, larger = (
                        (first, second)
                        if first_set < second_set
                        else ((second, first) if second_set < first_set else (None, None))
                    )
                    if smaller is None:
                        continue
                    # a pure removal on this page: the omitted slots must be
                    # covered by the bands of the slots the smaller choice
                    # keeps on the same page (G2), and what the removal
                    # leaves uncovered there must stay at most the bound
                    # (the amended D2, in 2D)
                    smaller_slots = page_slots[smaller][page]
                    larger_slots = page_slots[larger][page]
                    smaller_tuples = page_sets[smaller][page]
                    covered = sorted((slot.rect.y, slot.rect.bottom) for slot in smaller_slots)
                    removed = [
                        slot
                        for slot in larger_slots
                        if geometry_signature([slot]) not in smaller_tuples
                    ]
                    uncovered = uncovered_area(larger_slots, smaller_slots)
                    if uncovered > UNCOVERED_AREA_BOUND_MM2:
                        found.append(
                            (template.id, smaller, larger, uncovered, UNCOVERED_AREA_BOUND_MM2)
                        )
                    for slot in removed:
                        rect = slot.rect
                        if not any(low <= rect.y and rect.bottom <= high for low, high in covered):
                            found.append((template.id, smaller, larger, page, rect.y))
    return found


def test_the_library_holds_52_distinct_usable_layouts():
    """One layout per declared variant (the implicit single variant where a
    template declares none): the ten golden pages of PR-23, the fifteen
    choices of PR-24 and the twenty-seven usable choices of PR-25 -- the
    empty padding choice of P04 is not a layout and is not counted. The
    specification's target of 24 is long passed; the count is pinned once,
    here; the distinctness is geometry per page (rectangles, roles and
    source windows, ids left out), and the subset rule of the review holds
    over the library, page by page."""
    signatures = {}
    for template, variant_id in choices():
        signatures[(template.id, variant_id)] = choice_signature(template, variant_id)
    signatures = {name: sig for name, sig in signatures.items() if any(sig)}
    golden = sum(1 for template_id, _ in signatures if template_id in ALL_IDS)
    pr24 = sum(1 for template_id, _ in signatures if template_id in NEW_IDS)
    pr25 = sum(1 for template_id, _ in signatures if template_id in BOOK_IDS)
    assert golden == 10
    assert pr24 == 15
    assert pr25 == 27
    assert len(signatures) == 52, sorted(signatures)
    assert len(set(signatures.values())) == 52
    assert distinctness_problems(library.templates().values()) == []


def test_a_subset_variant_of_a05_is_rejected_by_the_distinctness_rule(tmp_path):
    """M2, the mutation: a variant that only removes a slot -- here `bare`,
    an A05 without its impression -- pads the count and leaves the omitted
    band uncovered, and the rule refuses it. A07's `no_meta` passes the same
    rule, because the hero still spans the band the meta slot omits."""
    import json

    document = json.loads((library.TEMPLATES / "A05.json").read_bytes())
    document["id"] = "F81"
    document["description"] = "SYNTHETIC TEST ONLY: A05 with a padding variant."
    for slot in document["pages"][0]["slots"]:
        slot["required"] = False  # the loader refuses a variant of required slots
    document["variants"] = [
        {"id": "bare", "slots": ["title", "hero"]},
        {"id": "full", "slots": ["title", "hero", "impression"]},
    ]
    path = tmp_path / "subset_a05.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert library.problems([path]) == ()  # the loader alone would take it
    found = distinctness_problems(library.load([path]).templates.values())
    assert found and found[0][0] == "F81" and "bare" in found[0], found


def test_a_variant_that_leaves_a_blank_column_is_not_a_distinct_layout(tmp_path):
    """D2, the mutation: a variant whose slots leave a blank column is not a
    distinct usable layout. A04 `bare` -- title, impression and hero --
    leaves the column beside the hero that d1 and d1_caption fill in `full`;
    the union of `full`'s slots minus `bare`'s is 4,512 mm2, over the bound,
    and the rule's message names the variant, that area and the bound."""
    import json

    document = json.loads((library.TEMPLATES / "A04.json").read_bytes())
    document["id"] = "F87"
    document["description"] = "SYNTHETIC TEST ONLY: A04 with a blank-column variant."
    for slot in document["pages"][0]["slots"]:
        slot["required"] = False  # the loader refuses a variant of required slots
    document["variants"] = [
        {"id": "bare", "slots": ["title", "impression", "hero"]},
        {"id": "full", "slots": ["title", "impression", "hero", "d1", "d1_caption"]},
    ]
    path = tmp_path / "blank_column_a04.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert library.problems([path]) == ()  # the loader alone would take it
    found = distinctness_problems(library.load([path]).templates.values())
    assert found and found[0][0] == "F87" and "bare" in found[0], found
    assert found[0][3] == 4512.0 and found[0][4] == UNCOVERED_AREA_BOUND_MM2, found


def test_no_meta_leaves_the_block_at_most_and_stays_a_distinct_layout():
    """D2, the bound's own case: A07's `no_meta` omits the meta block,
    52 x 20 mm = 1,040 mm2 of the `with_meta` area -- at most the bound, a
    block the library omits by design -- so it stays a distinct usable
    layout, and the rule finds nothing over the real library."""
    template = library.template("A07")
    assert (
        uncovered_area(template.variant_slots("with_meta"), template.variant_slots("no_meta"))
        == 1040.0
    )
    assert UNCOVERED_AREA_BOUND_MM2 >= 1040.0  # the block is at most the bound
    assert distinctness_problems([template]) == []


def _a07_with_meta_rect(tmp_path, template_id, rect):
    """A copy of A07 whose meta slot carries the given rect; the variants
    stay `with_meta`/`no_meta`, so the copy is a pure-subset pair whose
    uncovered area is exactly the meta block's own."""
    import json

    document = json.loads((library.TEMPLATES / "A07.json").read_bytes())
    document["id"] = template_id
    document["description"] = "SYNTHETIC TEST ONLY: A07 with a resized meta block."
    for slot in document["pages"][0]["slots"]:
        if slot["id"] == "meta":
            slot["rect_mm"] = list(rect)
    path = tmp_path / f"{template_id.lower()}_meta.json"
    path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert library.problems([path]) == ()  # the loader alone would take it
    return library.load([path]).templates[template_id]


def test_a_block_just_under_the_bound_stays_a_distinct_layout(tmp_path):
    """D2, under the bound: a meta block of 52 x 23 mm = 1,196 mm2 -- just
    under the 1,200 mm2, clear of the note above and the hero beside it --
    is at most the bound, so the choice stays."""
    template = _a07_with_meta_rect(tmp_path, "F88", (114, 179, 52, 23))
    assert (
        uncovered_area(template.variant_slots("with_meta"), template.variant_slots("no_meta"))
        == 1196.0
    )
    assert distinctness_problems([template]) == []


def test_a_block_just_over_the_bound_is_not_a_distinct_layout(tmp_path):
    """D2, over the bound: a meta block of 52 x 24 mm = 1,248 mm2 -- just
    over the 1,200 mm2 -- is not a distinct usable layout, and the rule's
    message names the variant, that area and the bound."""
    template = _a07_with_meta_rect(tmp_path, "F89", (114, 178, 52, 24))
    assert (
        uncovered_area(template.variant_slots("with_meta"), template.variant_slots("no_meta"))
        == 1248.0
    )
    found = distinctness_problems([template])
    assert found and found[0][0] == "F89" and "no_meta" in found[0], found
    assert found[0][3] == 1248.0 and found[0][4] == UNCOVERED_AREA_BOUND_MM2, found
