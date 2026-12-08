"""The pages PR-24 adds around the ten golden templates: V01, V02, A04-A08,
C01 and C02 and the evaluation page I01P, with their variants.

The coverage rule they are written for (PR-24.md, spec/04 line 32): a sparse
root topic -- a hero and a title and nothing else -- has a page whose chosen
variant asks for nothing more, and a full one -- hero, impression, details,
captions -- has a page every slot of which can be filled; no slot accepts a
type the catalogue gives no such role; the protected hero stays exact (one
hero slot per choice, and it accepts the original photo); optional content is
a separate variant, never a blank region.

The fillability table names, for every new template and variant, which
component type can fill each slot from the set this lane can produce today:
the photo producers of PR-20 (V01, V06, V07, V10, V12) and the vector
renderers of PR-21 (V11, I01-I09), plus every text type (L5 writes text and
the catalog stores it). A slot whose only pairs name types nobody produces
yet is named here by its table row -- V02/V03/V04 stay out until PR-22.
"""

import pytest

from tests.test_templates_library import ALL_IDS
from travelbook.catalog import registry
from travelbook.publishing import capacity, library

NEW_IDS = ("V01", "V02", "A04", "A05", "A06", "A07", "A08", "C01", "C02", "I01P")

# What this lane can produce today (the PR-19 lifecycle, PR-20 photos,
# PR-21 graphics); the generated types arrive with PR-22.
TEXT_TYPES = frozenset(f"T{number:02d}" for number in range(1, 11))
PRODUCIBLE = (
    TEXT_TYPES
    | {"V01", "V06", "V07", "V10", "V11", "V12"}
    | {f"I0{number}" for number in range(1, 10)}
)

# The floors the shared type table must hold, per style token, measured with
# the Cyrillic estimate of PR-23's capacity() over the narrowest slot each
# style is set in on these pages. A pin of today's pages, not yet a role
# contract: M3 of the review derives the floors from the contracts.
MINIMUM_HOLD = {
    "title": (2, 50),
    "caption": (2, 78),
    "body": (4, 130),
    "intro": (5, 291),
    "small": (5, 152),
}

# Texts measured to fit, one for the narrowest slot of each kind a page asks
# for; a drifted font or a shrunk slot breaks the named case loudly.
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

# The fillability table: for every new template and declared variant, the
# types this lane produces that can fill each slot of the choice.
_TITLE = ("T01", "T10")
_CAPTION = ("T03", "T04", "T05")
_PICTURE = ("V01", "V10")  # V02/V03/V04 wait for PR-22, the table says so
_EXPECTED_FILLERS = {
    "V01": {
        "no_caption": {"title": _TITLE, "hero_full": ("V01", "V07")},
        "captioned": {
            "title": _TITLE,
            "hero_cap": ("V01", "V07"),
            "cap": ("T02", "T03", "T04", "T05"),
        },
    },
    "V02": {
        "two": {
            "title": _TITLE,
            "p1w": _PICTURE,
            "p1w_cap": _CAPTION,
            "p2w": _PICTURE,
            "p2w_cap": _CAPTION,
        },
        "three": {
            "title": _TITLE,
            "p1": _PICTURE,
            "p1_cap": _CAPTION,
            "p2": _PICTURE,
            "p2_cap": _CAPTION,
            "p3_wide": _PICTURE,
            "p3w_cap": _CAPTION,
        },
        "four": {
            "title": _TITLE,
            "p1": _PICTURE,
            "p1_cap": _CAPTION,
            "p2": _PICTURE,
            "p2_cap": _CAPTION,
            "p3": _PICTURE,
            "p3_cap": _CAPTION,
            "p4": _PICTURE,
            "p4_cap": _CAPTION,
        },
    },
    "A04": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "impression": ("T02", "T05"),
            "hero": ("V01",),
            "d1": _PICTURE,
            "d1_caption": _CAPTION,
        }
    },
    "A05": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "hero": ("V01",),
            "impression": ("T02", "T05"),
        }
    },
    "A06": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "hero": ("V01",),
            "d1": _PICTURE,
            "d1_caption": _CAPTION,
            "d2": _PICTURE,
            "d2_caption": _CAPTION,
        }
    },
    "A07": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "hero": ("V01",),
            "cap": _CAPTION,
            "note": ("T02", "T05"),
            "meta": ("T09",),
        }
    },
    "A08": {
        "with_header": {"header": ("V06",), "title": _TITLE, "hero": ("V01",)},
        "no_header": {"title": _TITLE, "hero": ("V01",)},
    },
    "C01": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "i1": _PICTURE,
            "i1_cap": _CAPTION,
            "i2": _PICTURE,
            "i2_cap": _CAPTION,
        }
    },
    "C02": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "i1": _PICTURE,
            "c1": _CAPTION,
            "i2": _PICTURE,
            "c2": _CAPTION,
            "i3": _PICTURE,
            "c3": _CAPTION,
            "i4": _PICTURE,
            "c4": _CAPTION,
        }
    },
    "I01P": {
        library.DEFAULT_VARIANT: {
            "title": _TITLE,
            "subject": ("V01",),
            "subject_cap": _CAPTION,
            "rating": ("I01", "I02", "I03"),
            "impression": ("T05",),
        }
    },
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


def fillers_of(slot):
    """The produced types that can fill one slot, sorted."""
    return tuple(sorted({pair_type for pair_type, _ in slot.pairs if pair_type in PRODUCIBLE}))


def fillability_table():
    found = {}
    for template in library.templates().values():
        if template.id not in NEW_IDS:
            continue
        rows = {}
        for variant_id in choice_ids(template):
            rows[variant_id] = {
                slot.id: fillers_of(slot) for slot in template.variant_slots(variant_id)
            }
        found[template.id] = rows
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
def test_no_choice_of_a_pr24_template_overlaps_or_leaves_a_slot_unfilled(template_id):
    """A chosen variant is a whole page: its slots stay apart (no permits are
    needed on these pages), and every slot of the template belongs to a
    declared variant, so no choice carries a blank region."""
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
    # every choice fills the page downward from the title band: no grid hole
    # is left for a photo the unit does not have
    for variant_id in choice_ids(template):
        pictures = [slot for slot in template.variant_slots(variant_id) if slot.is_raster]
        assert pictures
        assert all(slot.rect.y >= 58 for slot in pictures)
        assert max(slot.rect.bottom for slot in pictures) >= 200, variant_id


def test_a08_gives_the_no_header_choice_so_no_page_forces_a_header_asset():
    template = library.template("A08")
    assert choice_ids(template) == ("with_header", "no_header")
    assert [slot.id for slot in template.variant_slots("with_header")] == [
        "header",
        "title",
        "hero",
    ]
    assert [slot.id for slot in template.variant_slots("no_header")] == ["title", "hero"]
    header = template.slot("header")
    assert header.required is False
    assert header.pairs == (("V06", "header_art"),)


# -- what fills the slots: the table ----------------------------------------


def test_the_fillability_table_names_a_producer_for_every_new_slot():
    found = fillability_table()
    assert found == _EXPECTED_FILLERS


def test_no_new_slot_waits_for_a_type_outside_the_table():
    for template_id in NEW_IDS:
        for slot in library.template(template_id).page().slots:
            assert fillers_of(slot), (template_id, slot.id, slot.pairs)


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


def test_a_sparse_topic_of_hero_and_title_reaches_a_whole_page():
    """A unit that carries only a title and a hero fills a declared variant
    that asks for nothing else; the page shows no blank region for a missing
    caption."""
    matches = []
    for template, variant_id in choices():
        slots = template.variant_slots(variant_id)
        roles = {role for slot in slots for _, role in slot.pairs}
        if roles == {"title", "hero"}:
            matches.append((template.id, variant_id))
    assert ("V01", "no_caption") in matches
    assert ("A08", "no_header") in matches


def test_a_full_topic_of_hero_impression_details_and_captions_reaches_a_page():
    """A unit with a title, a hero, an impression, details and captions fills
    every slot of a page that asks for nothing beyond those roles -- no slot
    waits for a component the unit does not have, and the page still uses the
    whole unit."""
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
def test_a_text_slot_holds_its_role_minimum_measured(template_id):
    for slot in library.template(template_id).page().slots:
        if not slot.is_text:
            continue
        spec = library.text_spec(slot, slot.style)
        minimum_lines, minimum_characters = MINIMUM_HOLD[slot.style]
        found = capacity.capacity(spec, script="cyrillic")
        assert found.lines >= minimum_lines, (template_id, slot.id, found)
        assert found.characters >= minimum_characters, (template_id, slot.id, found)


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


def test_the_library_holds_24_distinct_usable_layouts():
    """One layout per declared variant (the implicit single variant where a
    template declares none): the ten golden pages of PR-23 and the fourteen
    choices of PR-24 -- no padding. The specification's target of 24 is for
    PR-23, PR-24 and PR-25 together; PR-25 raises this number."""
    signatures = {}
    for template, variant_id in choices():
        signatures[(template.id, variant_id)] = tuple(
            (slot.id, slot.rect, slot.pairs) for slot in template.variant_slots(variant_id)
        )
    golden = sum(1 for template_id, _ in signatures if template_id in ALL_IDS)
    assert golden == 10
    assert signatures[("V01", "no_caption")] != signatures[("V01", "captioned")]
    assert len(signatures) == 24, sorted(signatures)
    # genuinely distinct pages: no two choices share a geometry
    assert len(set(signatures.values())) == 24
