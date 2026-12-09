"""The story and book pages PR-25 adds: S07 (a story continuation), S08 (a
two-page story spread), I02P and I03P (number/chart/comparison and
palette/callout/process evaluation pages), M01 (a schematic map with notes),
D01P (an artifact/photo collage) and the book pages P01-P05 (opening,
closing, service, padding and the facing-page panorama).

The coverage rule they are written for (PR-25.md, spec/04 line 32): every
one of the 39 component types is reachable from some page when its provider
is available; every optional type has its gate -- a declared variant that
omits it -- and its slot; every deterministic type (the text the L5 layers
write and the vector graphics of PR-21) is reachable outright. The art-gated
scenes are explicit whole variants: a choice that asks for a generated type
always has a sibling choice on the same template that asks for none, so a
provider that cannot make art never blanks a chosen page. Two stories are
only linked on S06; a spread counts two pages; the padding choice of P04
selects nothing.

The named texts are measured with the pinned fonts in both scripts the
product serves. The proofs of geometry they give are preview proofs: the
development-only reference harness under ``tests/tools`` draws them, and
PR-28 repeats every proof through the production renderer.
"""

from itertools import pairwise
from types import SimpleNamespace

import pytest

from tests.test_templates_library import BOOK_IDS, codes_of
from tests.test_templates_topics import choice_ids, choices, contract_range
from travelbook.artwork.graphics import RENDERERS
from travelbook.catalog import registry
from travelbook.catalog import rules as catalog_rules
from travelbook.publishing import capacity, library

# The book pages with no section of their own: they are not scoped to a
# topic or an episode, and the running head above them is the book's own.
SCOPED_IDS = ("S07", "S08", "I02P", "I03P", "M01", "D01P", "P05")
# The two spreads, and the pages that carry no title band of their own.
SPREAD_IDS = ("S08", "P05")
HEADLESS_PAGES = {("S07", 0), ("S08", 1)}
# Content pages whose every choice must tile the page height with no blank
# band; the P-pages are authored sparse (a title page, a panorama, a
# padding page breathe on purpose).
TILED_IDS = ("S07", "S08", "I02P", "I03P", "M01", "D01P")
# What a provider must be able to make before the variant is choosable:
# the generated productions of PR-22 (art-gated), and everything else.
GENERATED_TYPES = frozenset(
    component_type
    for component_type, rule in catalog_rules.rules().items()
    if rule.production == "generated"
)
CONTENT_TYPES = frozenset(registry.entries()) - {
    "D01",
    "D02",
    "D03",
    "D04",
    "D05",
    "D06",
    "D07",
    "D08",
}
# The types a book may go without: the note and meta texts (T02, T09) and
# the art- and data-gated V05, V06, V11, V12, I06. The catalogue named them
# ``optional`` once; PR-19's final rules name no type optional of its own
# ("no type is required or optional of its own", ADR-0048) -- whether a book
# may go without a type is the chosen variant's business, so the set is
# pinned here. The assertions below still run against the live library: a
# lost choice or a changed slot fails them.
OPTIONAL_TYPES = frozenset({"T02", "T09", "V05", "V06", "V11", "V12", "I06"})
DETERMINISTIC_TYPES = frozenset(RENDERERS) | frozenset(
    component_type
    for component_type, rule in catalog_rules.rules().items()
    if rule.production == "text"
)

# Texts measured to fit, per slot, in the script named; the Cyrillic ones
# are the pins of the pages, the Latin ones prove the second script the
# product serves is measured by the same slots.
CYRILLIC_SAMPLES = (
    (
        "S07",
        "continuation_plain",
        "literary",
        "Дорога вела вниз длинными петлями, и с каждым поворотом долина открывалась шире: "
        "сначала просто зелёной полосой между двумя хребтами, потом целой страной с рекой, "
        "дорогами и крошечными домами, за которыми уже угадывалось море. Мы остановились у "
        "родника на последнем изгибе, где вода была холоднее всякого воображения, и пили "
        "долго, по очереди, молча, как пьют люди, которые знают, что впереди ещё много часов "
        "и никто не торопит. Потом ветер сменился, и запах сухой земли стал запахом соли; "
        "внизу, на конце серпантина, показался первый, похожий на игрушку автобус, и мы пошли "
        "дальше, уже не оглядываясь на перевал. К вечеру дорога выровнялась, и последние "
        "километры мы прошли почти бегом: за поворотом уже слышался шум прибоя, тот самый "
        "шум, который мы обещали друг другу услышать ещё зимой.",
    ),
    (
        "S07",
        "continuation_quote",
        "literary",
        "Дорога вела вниз длинными петлями, и с каждым поворотом долина открывалась шире: "
        "сначала просто зелёной полосой между двумя хребтами, потом целой страной с рекой, "
        "дорогами и крошечными домами, за которыми уже угадывалось море.",
    ),
    (
        "S07",
        "continuation_speech",
        "literary",
        "Дорога вела вниз длинными петлями, и с каждым поворотом долина открывалась шире: "
        "сначала просто зелёной полосой между двумя хребтами, потом целой страной с рекой, "
        "дорогами и крошечными домами, за которыми уже угадывалось море. Мы остановились у "
        "родника на последнем изгибе, где вода была холоднее всякого воображения, и пили "
        "долго, по очереди, молча.",
    ),
    (
        "S07",
        "continuation_narrow",
        "literary",
        "Дорога вела вниз длинными петлями, и с каждым поворотом долина открывалась шире: "
        "сначала просто зелёной полосой между двумя хребтами, потом целой страной с рекой, "
        "дорогами и крошечными домами, за которыми уже угадывалось море. Родник, тени "
        "каштанов, чужой разговор за спиной — и запах соли, который стал заметен только у "
        "самого обрыва.",
    ),
    (
        "S07",
        "quote",
        "quote",
        "Мы шли молча, и каждый шаг отдавался в памяти как первый: здесь мы свернули не "
        "туда, здесь кончился асфальт, а здесь мы впервые увидели море.",
    ),
    (
        "S07",
        "speech",
        "episode",
        "— Постойте, — сказал он, догоняя нас у самой кассы, — вы же прямо сейчас успеете, "
        "я сам видел, как сюда заходили с вещами за пять минут до отхода.",
    ),
    ("S07", "character_cap", "caption", "Попутчик, который показал нам дорогу и ушёл в туман."),
    ("S08", "title", "title", "Зима на Байкале: лёд, ветер и долгая дорога до самого льда"),
    (
        "S08",
        "story",
        "literary",
        "Дорога вела вниз длинными петлями, и с каждым поворотом долина открывалась шире: "
        "сначала просто зелёной полосой между двумя хребтами, потом целой страной с рекой, "
        "дорогами и крошечными домами, за которыми уже угадывалось море. Мы остановились у "
        "родника на последнем изгибе, где вода была холоднее всякого воображения, и пили "
        "долго, по очереди, молча, как пьют люди, которые знают, что впереди ещё много "
        "часов и никто не торопит.",
    ),
    (
        "S08",
        "context_label",
        "caption",
        "Пригород в семь утра: чужой дом за чужим забором, первый поезд за спиной.",
    ),
    (
        "I02P",
        "note",
        "body",
        "Восемь поездок на поезде вместо четырёх самолётов: медленнее на одиннадцать часов, "
        "дешевле на треть, и вид из окна — весь путь.",
    ),
    (
        "I03P",
        "source_cap",
        "caption",
        "Тропа к озеру в семь утра — до первой лодки и первого ветра",
    ),
    (
        "I03P",
        "palette_note",
        "body",
        "Цвета вынуты из самих кадров: остывший синий воды, тёплый песок дорожной пыли "
        "и красный брезент утреннего рынка.",
    ),
    (
        "I03P",
        "subject_cap",
        "caption",
        "Место, где начинается дорога: тихо, высоко, и до воды — рукой подать.",
    ),
    (
        "I03P",
        "proc_note",
        "body",
        "Шесть шагов, из которых сложился этот день: паром в шесть утра, рынок у пристани, "
        "дорога вдоль берега, обед в деревне у маяка, вечерний дождь под навесом и последний "
        "автобус, который мы всё-таки успели.",
    ),
    (
        "M01",
        "places",
        "body",
        "Маршрут: Владивосток — Находка — паром — Тояма — Канадзава — Киото. Все точки названы "
        "людьми, с которыми мы говорили по дороге.",
    ),
    (
        "M01",
        "notes",
        "body",
        "Маршрут мы не считали километрами: сначала паром, потом рынок у пристани, потом долгий "
        "подъезд к лагуне по единственной дороге вдоль берега.",
    ),
    ("D01P", "artifact_cap", "caption", "Билет на паром, купленный у пристани за час до отплытия."),
    (
        "D01P",
        "note",
        "body",
        "Место, где начинается дорога: тихо, высоко, и до воды — рукой подать.",
    ),
    ("P01", "subtitle", "intro", "Записки одного лета: дорога, вода и люди вдоль неё"),
    ("P01", "meta", "small", "Байкал, 12 августа 2024"),
    (
        "P02",
        "phrase",
        "literary",
        "Дорога была длинной, но каждый её километр мы выбрали сами — и ни одного из них мы "
        "не отдали бы обратно, даже самого дождливого.",
    ),
    (
        "P02",
        "final_quote",
        "quote",
        "Мы шли молча, и каждый шаг отдавался в памяти как первый: здесь мы свернули не "
        "туда, здесь кончился асфальт, а здесь мы впервые увидели море.",
    ),
    (
        "P03",
        "credits",
        "small",
        "Книга собрана из ответов, историй и фотографий одного путешествия. Текст написан по "
        "словам владельца альбома и сверён с ними дословно там, где приведены цитаты. Сцены, "
        "восстановленные как иллюстрация, помечены на своих страницах.",
    ),
    ("P03", "edition", "small", "Для семьи и друзей"),
    ("P04", "note", "small", "Между главами"),
    (
        "P05",
        "pan_cap",
        "caption",
        "Панорама лагуны на рассвете; снято с верхней террасы, пока первый автобус ещё спал "
        "в гараже.",
    ),
)

LATIN_SAMPLES = (
    (
        "S07",
        "continuation_plain",
        "literary",
        "The road wound down in long loops, and with every turn the valley opened wider: "
        "first a green strip between two ridges, then a whole country with a river, roads "
        "and tiny houses beyond which the sea was already guessed. We stopped at a spring on "
        "the last bend, where the water was colder than anything we had imagined, and drank "
        "for a long time, in turn, silently, the way people drink when they know many hours "
        "are still ahead and nobody is hurrying them. Then the wind changed, and the smell "
        "of dry earth became the smell of salt; below, at the end of the serpentine, a "
        "first, toy-like bus appeared, and we walked on, no longer looking back at the pass.",
    ),
    ("S08", "title", "title", "A Winter on Baikal: Ice, Wind, and the Long Road to the Water"),
    (
        "S08",
        "context_label",
        "caption",
        "A suburb at seven in the morning: a stranger's house behind a stranger's fence.",
    ),
    (
        "I02P",
        "note",
        "body",
        "Eight train rides instead of four flights: eleven hours slower, a third cheaper, "
        "and the window the whole way.",
    ),
    (
        "M01",
        "places",
        "body",
        "Route: Vladivostok - Nakhodka - ferry - Toyama - Kanazawa - Kyoto. Every point was named "
        "for us by people we spoke with along the way.",
    ),
    (
        "P01",
        "subtitle",
        "intro",
        "Notes from one summer: the road, the water, and the people along it",
    ),
    (
        "P02",
        "phrase",
        "literary",
        "The road was long, but we chose every kilometre of it ourselves, and would not give "
        "one of them back.",
    ),
    (
        "P03",
        "credits",
        "small",
        "This book is assembled from the answers, stories and photographs of one journey. "
        "The text is written from the owner's own words and checked against them verbatim "
        "wherever a quotation appears. Scenes recreated as illustrations are marked on their "
        "pages. Made for family and friends.",
    ),
    (
        "P05",
        "pan_cap",
        "caption",
        "The lagoon at dawn, taken from the upper terrace while the first bus was still asleep.",
    ),
)

# The contract's longest titles: one per script, measured to the full four
# lines T10 admits (the ruling of the lead: overflow no shrink, no
# truncation -- the title has a page that takes it whole).
FOUR_LINE_TITLES = {
    "cyrillic": "Путешествие через восемь стран, две зимы и одну долгую дорогу домой к морю",
    "latin": (
        "A Journey Across Eight Countries, Two Winters, and One Long Road Back Home to the Sea"
    ),
}
THREE_LINE_TITLE = "Зима на Байкале: лёд, ветер и долгая дорога до самого льда"

# The long continuation: it fills S07's plain continuation whole and does
# not fit the golden literary page -- the longer approved text goes on
# without loss, and the page that takes it exists.
LONG_CONTINUATION = CYRILLIC_SAMPLES[0][3]


# -- every new page loads, with the shape the card asks of it ---------------


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_book_page_loads_in_the_whole_library(template_id):
    assert library.problems() == ()
    template = library.template(template_id)
    assert template is not None
    assert template.version == library.VERSION
    assert template.style_version == "1"
    if template.family not in library.SERVICE_FAMILIES:
        assert template.kinds and set(template.kinds) <= set(library.UNIT_KINDS)
    wanted_pages = 2 if template_id in SPREAD_IDS else 1
    assert template.page_side == ("spread" if template_id in SPREAD_IDS else "either")
    assert template.page_count == wanted_pages == len(template.pages)


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_book_page_says_whether_the_plan_scopes_it(template_id):
    template = library.template(template_id)
    if template_id in SCOPED_IDS:
        assert template.section is not None
        assert template.section.token in library.SECTION_TOKENS
        assert template.section.style in library.styles()
    else:
        assert template.section is None  # the book's own pages carry no scope


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_book_page_declares_the_kinds_the_loader_accepts(template_id):
    """G6: the service and padding families declare no unit kind -- the
    book's own pages are counted separately from the narrative units
    (spec/04 line 39) -- and every other page declares at least one; the
    panorama takes a topic unit too, for V07 activates at L1-2."""
    template = library.template(template_id)
    if template.family in library.SERVICE_FAMILIES:
        assert template.kinds == (), template_id
    else:
        assert template.kinds, template_id
        assert set(template.kinds) <= set(library.UNIT_KINDS)


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_every_slot_of_a_book_page_lies_in_the_content_box(template_id):
    template = library.template(template_id)
    page_box = (0.0, 0.0, *library.PAGE_MM)
    for page in template.pages:
        for slot in page.slots:
            assert slot.rect.inside(page_box), (template_id, slot.id)
            assert slot.rect.inside(template.content_box), (template_id, slot.id)
        for decoration in page.decorations:
            assert decoration.rect.inside(page_box), (template_id, decoration.id)


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_no_two_slots_of_a_book_page_choice_overlap(template_id):
    """No two slots of one choice share area -- except the one permitted
    overlap the library knows, a caption or label riding over the lower
    edge of its own image (the golden S03 carries the precedent), which
    the loader checks for permit and z-order and this test pins by shape."""
    template = library.template(template_id)
    for variant_id in choice_ids(template):
        for page in range(template.page_count):
            slots = template.variant_slots(variant_id, page=page)
            for position, first in enumerate(slots):
                for second in slots[position + 1 :]:
                    if first.rect.overlaps(second.rect):
                        assert second.id in first.permits or first.id in second.permits, (
                            template_id,
                            variant_id,
                            page,
                            first.id,
                            second.id,
                        )


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_book_page_slot_carries_the_discipline_of_its_kind(template_id):
    """The rules PR-24 pins for its pages hold here too: a text slot is set
    in a style of the shared table and asks for no dpi; a raster slot crops
    or contains and carries the 300 ppi print target; a vector slot asks for
    neither; a slot that rides over a permitted image sits above it; and a
    slot of a page a typed decoration backs sits above that decoration's
    catalogue layer (P01 above its D07 texture at z 10, review v2 J2)."""
    template = library.template(template_id)
    for page in template.pages:
        # the one decoration meant to lie BENEATH slots is the texture
        # (D07, under everything by the catalogue's design): the slots of
        # its page sit above it (P01's slots are raised to 12, review v2 J2)
        page_backed = any(d.decor_type == "D07" for d in page.decorations)
        for slot in page.slots:
            rides_over = any(
                slot.rect.overlaps(other.rect) and slot.id in other.permits
                for other in page.slots
                if other.id != slot.id
            )
            expected = 11 if rides_over else (12 if page_backed else 10)
            assert slot.z_index == expected, (template_id, slot.id)
            if slot.is_text:
                assert slot.min_dpi is None
                assert slot.style in library.styles(), (template_id, slot.id)
            elif slot.is_raster:
                assert slot.min_dpi == 300
                assert slot.fit in library.FITS
            else:
                assert slot.is_vector
                assert slot.min_dpi is None
                if slot.fit is not None:
                    assert slot.fit in library.FITS


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_required_book_page_slot_is_in_every_variant(template_id):
    """A required slot of a book page is in every variant -- the label
    slots excepted, by the merge ruling MG2: a label rides its host, so a
    required label is in exactly the variants that carry one of the
    generated slots it sits over (S08's scene_label is in the scene
    variant alone; the photo variant has nothing for it to label)."""
    template = library.template(template_id)
    for page in template.pages:
        for slot in page.slots:
            if slot.owned:
                hosts = {
                    other.id
                    for other in page.slots
                    if other is not slot
                    and other.rect.overlaps(slot.rect)
                    and other.pairs
                    and all(
                        catalog_rules.rule(pair_type).production == "generated"
                        for pair_type, _ in other.pairs
                    )
                }
                demanded = {
                    variant.id for variant in template.variants if hosts & set(variant.slots)
                }
                assert all(
                    slot.id in variant.slots
                    for variant in template.variants
                    if variant.id in demanded
                ), (template.id, slot.id)
            else:
                everywhere = all(slot.id in variant.slots for variant in template.variants)
                assert slot.required is (not template.variants or everywhere)


# -- the coverage rule: 39 types, conditional on their provider -------------


def all_slots():
    """Every slot of the library, on every page."""
    for template in library.templates().values():
        for page in template.pages:
            yield from page.slots


def slots_taking(component_type):
    return [slot for slot in all_slots() if slot.takes_type(component_type)]


def test_every_content_type_reaches_a_slot_of_some_page():
    """39 types minus the eight template-owned decorations: each of the 31
    content types is accepted by some slot, and the coverage report the
    library derives names the variants that may go without it -- a type
    reaches the book through a slot and a choice, never by the provider
    alone."""
    missing = sorted(
        component_type
        for component_type in CONTENT_TYPES
        if not any(slot.takes_type(component_type) for slot in all_slots())
    )
    assert missing == []


def test_every_deterministic_type_is_reachable_outright():
    """The types this branch itself produces -- the text the L5 layers write
    and the vector graphics of PR-21 (I01-I09 and V11) -- all have slots;
    none of them waits on a provider."""
    for component_type in DETERMINISTIC_TYPES:
        assert slots_taking(component_type), component_type


@pytest.mark.parametrize(
    "component_type",
    sorted(
        OPTIONAL_TYPES
        - {"V05", "V06", "V11", "V12", "I06"}
        - {f"D0{index}" for index in range(1, 9)}
    ),
)
def test_an_optional_type_has_a_gate_and_a_slot(component_type):
    """Every optional content type takes at least one slot, and on each
    template that asks for it through an all-optional slot, some declared
    variant omits that slot: the book may go without the type, visibly and
    without a blank region. (V05, V06, V11, V12 and I06 carry their own
    named gates in the tests below; A01/A02 keep the golden header they
    were authored with, and A08 carries the header-free choice. The
    decorations D01-D08 are template-owned, and their activation is the
    template's own (K5): the stamp, the texture and the rules of the
    closing and service pages print in every book -- only the ribbon and
    the panorama's dotted line live on pages a book may skip.)"""
    taken = slots_taking(component_type)
    assert taken, component_type
    for slot in taken:
        types = {pair_type for pair_type, _ in slot.pairs}
        if not types <= OPTIONAL_TYPES:
            continue  # a slot that also takes required types is always fillable
        template = next(
            item
            for item in library.templates().values()
            if slot in [s for p in item.pages for s in p.slots]
        )
        if template.id not in BOOK_IDS:
            continue  # the golden pages keep their authored shape
        assert template.variants, (template.id, slot.id)
        assert any(slot.id not in variant.slots for variant in template.variants), (
            template.id,
            slot.id,
            component_type,
        )


def test_the_optional_art_and_map_types_carry_their_named_gates():
    """V05 (the character), V11 (the map), V12 (the artifact) and I06 (the
    palette) are optional and art- or data-gated: each sits only in a
    variant that the plan chooses when its provider can make it, and every
    gate has a sibling choice without the gated slot."""
    gated = {
        "V05": ("S07", "with_character", "plain"),
        "V11": ("M01", "with_notes", "places_only"),
        "V12": ("D01P", "with_artifact", "photos_only"),
        "I06": ("I03P", "palette", "callout"),
    }
    for component_type, (template_id, gate, sibling) in gated.items():
        template = library.template(template_id)
        slots = [
            slot
            for page in range(template.page_count)
            for slot in template.variant_slots(gate, page=page)
        ]
        assert any(slot.takes_type(component_type) for slot in slots), template_id
        brother = [
            slot
            for page in range(template.page_count)
            for slot in template.variant_slots(sibling, page=page)
        ]
        assert not any(slot.takes_type(component_type) for slot in brother), template_id


def test_a_generated_choice_always_has_a_brother_without_art():
    """The art-gated scenes: a choice with a slot that no photo can fill --
    every accepted type of the slot is generated (V03, V04, V05, V08, V09)
    -- has a sibling choice on the same template without such a slot, so a
    provider that cannot make art never blanks a chosen page. A collection
    or detail cell that also accepts the photo types is not gated: the
    planner fills it from the photo instead. The golden pages S03 and S05
    keep their single choices; their text-only and photo fallbacks are the
    templates beside them (S04, S02)."""
    for template, variant_id in choices():
        if template.id not in BOOK_IDS:
            continue
        art_only = [
            slot
            for page in range(template.page_count)
            for slot in template.variant_slots(variant_id, page=page)
            if {pair_type for pair_type, _ in slot.pairs} <= GENERATED_TYPES
        ]
        if not art_only:
            continue
        brothers = [
            other
            for other in choice_ids(template)
            if not [
                slot
                for page in range(template.page_count)
                for slot in template.variant_slots(other, page=page)
                if {pair_type for pair_type, _ in slot.pairs} <= GENERATED_TYPES
            ]
        ]
        assert brothers, (template.id, variant_id)


def test_the_decorations_are_template_owned_and_reach_no_content_slot():
    """D01-D08 are the drawings the templates own (the loader refuses them
    as accepted pairs of any slot); the pages of PR-25 author their
    placements and the loader reads the vocabulary from
    ``artwork.decor`` -- the deterministic fill of a decor slot is
    PR-26's. Their provider -- the template itself -- is always
    available."""
    for component_type in ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08"):
        rule = catalog_rules.rules()[component_type]
        assert rule.production == "template"
        assert not slots_taking(component_type), component_type


# -- the acceptance cases ----------------------------------------------------


def test_a_long_text_has_a_page_and_the_golden_page_refuses_it():
    """AC19: the longer approved continuation runs on without loss -- the
    nineteen-line continuation fills S07's plain page whole, and the golden
    literary page S04, sixteen lines deep, refuses the same text loudly
    instead of shrinking or truncating it."""
    slot = library.template("S07").slot("continuation_plain")
    spec = library.text_spec(slot, slot.style)
    assert capacity.fits(spec, LONG_CONTINUATION) == (True, None)
    assert len(capacity.wrap(spec, LONG_CONTINUATION)) == 19
    golden = library.template("S04").slot("story")
    with_golden = library.text_spec(golden, golden.style)
    assert capacity.fits(with_golden, LONG_CONTINUATION) == (False, "too_many_lines")


def test_a_portrait_photo_has_a_page_and_no_photo_has_a_page():
    """AC19: the portrait hero page (A07, its hero `contain`, so nothing is
    cropped away) and the literary page without any visual source (S04) are
    both in the library, side by side with S07/S08."""
    portrait = library.template("A07")
    assert portrait.slot("hero").fit == "contain"
    assert (portrait.slot("hero").rect.w, portrait.slot("hero").rect.h) == (96.0, 144.0)
    no_photo = library.template("S04")
    assert not any(slot.is_raster for slot in no_photo.page().slots)


def test_two_stories_are_only_linked_on_s06():
    """The second story role exists on S06 alone, and no other choice of the
    library asks for two stories at once: code cannot mix two memories onto
    one page or spread."""
    story_2_slots = [slot for slot in all_slots() if slot.takes_role("story_2")]
    assert {(slot.id) for slot in story_2_slots} == {"story2"}
    template = next(
        item
        for item in library.templates().values()
        if any(s in [x for p in item.pages for x in p.slots] for s in story_2_slots)
    )
    assert template.id == "S06"
    for other, variant_id in choices():
        if other.id == "S06":
            continue
        story_slots = [
            slot
            for page in range(other.page_count)
            for slot in other.variant_slots(variant_id, page=page)
            if slot.takes_role("story")
        ]
        assert len(story_slots) <= 1, (other.id, variant_id)


@pytest.mark.parametrize("template_id", SPREAD_IDS)
def test_a_two_page_unit_counts_two(template_id):
    """AC20: a spread is two physical pages, and a variant selects across
    both of them."""
    template = library.template(template_id)
    assert template.page_count == 2 == len(template.pages)
    for variant_id in choice_ids(template):
        verso = template.variant_slots(variant_id, page=0)
        recto = template.variant_slots(variant_id, page=1)
        assert verso or recto
        assert template.variant_slots(variant_id, page=1) is not None


def test_the_facing_pages_of_a_spread_hold_nothing_in_the_fold():
    """The gutter: on both spreads, every chosen page stops at the shared
    margin before the fold -- fourteen millimetres of paper on each side of
    the binding carry no content."""
    for template_id in SPREAD_IDS:
        template = library.template(template_id)
        verso = template.page(0)
        recto = template.page(1)
        assert max(slot.rect.right for slot in verso.slots) <= 180 - 14 + 1e-9
        assert min(slot.rect.x for slot in recto.slots) >= 14 - 1e-9


def test_the_panorama_is_one_asset_through_two_disjoint_windows():
    """G1: the facing-page panorama is ONE component seen through TWO
    authored windows. The windows are derived from the geometry: the
    source spans both content widths plus the two inner margins that the
    binding eats -- 152 + 14 + 14 + 152 = 332 mm -- so each page's window
    is 152/332 of the source wide, and the 28/332 strip in the middle is
    shown nowhere: gutter-safe by construction. The implied whole-source
    aspect, 332/108, sits inside the 2:1-4:1 the V07 contract gives. The
    windows are disjoint and bound to one asset; the loader refuses a
    windowed slot outside these rules with no exemption by id."""
    template = library.template("P05")
    left = template.slot("pan_left", page=0)
    right = template.slot("pan_right", page=1)
    assert right.same_asset_as == "pan_left"
    left_window, right_window = left.source_window, right.source_window
    assert left_window == (0.0, 0.0, 0.457831, 1.0)
    assert right_window == (0.542169, 0.0, 0.457831, 1.0)
    # the authored numbers are 152/332 and 1 - 152/332, to six decimals
    assert left_window[2] == pytest.approx(152 / 332, abs=1e-5)
    assert right_window[0] == pytest.approx(1 - 152 / 332, abs=1e-5)
    assert left_window[0] + left_window[2] < right_window[0]  # disjoint: the fold shows nowhere
    assert abs((right_window[0] - (left_window[0] + left_window[2])) - 28 / 332) < 1e-5
    implied = (left.rect.w / left.rect.h) * (left_window[3] / left_window[2])
    low, high = library.aspect_ranges()["V07"]
    assert low <= implied <= high


def test_the_whole_choice_shows_the_whole_source_and_says_so():
    """G1: the second variant takes the whole source -- two windows that
    cover it completely, the centre line landing in the fold, which is why
    the matcher of PR-26 may choose it only for an asset with no protected
    subject near the centre (an integration item of PR-26)."""
    template = library.template("P05")
    left = template.slot("pan_left_full", page=0)
    right = template.slot("pan_right_full", page=1)
    assert right.same_asset_as == "pan_left_full"
    assert left.source_window == (0.0, 0.0, 0.5, 1.0)
    assert right.source_window == (0.5, 0.0, 0.5, 1.0)
    implied = (left.rect.w / left.rect.h) * (left.source_window[3] / left.source_window[2])
    low, high = library.aspect_ranges()["V07"]
    assert low <= implied <= high
    for variant_id in choice_ids(template):
        verso = {slot.id for slot in template.variant_slots(variant_id, page=0)}
        recto = {slot.id for slot in template.variant_slots(variant_id, page=1)}
        if variant_id == "windows":
            assert verso == {"pan_left"} and recto == {"pan_right", "pan_cap"}
        else:
            assert verso == {"pan_left_full", "whole_cap"} and recto == {"pan_right_full"}


def test_the_padding_choice_of_p04_selects_nothing():
    """The schema names ``slots: []`` a padding page: the padding choice of
    P04 is a whole legal choice that asks for no component, beside the note
    choice that fills the same page."""
    template = library.template("P04")
    assert template.variant_ids() == ("padding", "note")
    assert template.variant_slots("padding") == ()
    assert [slot.id for slot in template.variant_slots("note")] == ["note"]


# -- the measured slots ------------------------------------------------------


@pytest.mark.parametrize("template_id", BOOK_IDS)
def test_a_text_slot_holds_its_role_contract_minimum_measured(template_id):
    for slot in (item for page in library.template(template_id).pages for item in page.slots):
        if not slot.is_text:
            continue
        ranges = [contract_range(pair_type) for pair_type, _ in slot.pairs]
        minimums = [low for low, _high in (item for item in ranges if item is not None)]
        if not minimums:
            continue  # budget types only: the named samples below carry the numbers
        found = capacity.capacity(library.text_spec(slot, slot.style), script="cyrillic")
        assert found.lines >= min(minimums), (template_id, slot.id, found, min(minimums))


@pytest.mark.parametrize(
    ("template_id", "slot_id", "style", "text"),
    [(template_id, slot_id, style, text) for template_id, slot_id, style, text in CYRILLIC_SAMPLES],
)
def test_a_named_cyrillic_text_of_the_role_fits_its_slot(template_id, slot_id, style, text):
    slot = library.template(template_id).find_slot(slot_id)
    assert slot is not None and slot.style == style, (template_id, slot_id)
    assert capacity.fits(library.text_spec(slot, slot.style), text) == (True, None)


@pytest.mark.parametrize(
    ("template_id", "slot_id", "style", "text"),
    [(template_id, slot_id, style, text) for template_id, slot_id, style, text in LATIN_SAMPLES],
)
def test_a_named_latin_text_of_the_role_fits_its_slot(template_id, slot_id, style, text):
    slot = library.template(template_id).find_slot(slot_id)
    assert slot is not None and slot.style == style, (template_id, slot_id)
    assert capacity.fits(library.text_spec(slot, slot.style), text) == (True, None)


@pytest.mark.parametrize("script", ("cyrillic", "latin"))
def test_the_contract_s_longest_title_has_a_page_that_takes_it_whole(script):
    """R1, overflow no shrink: T10 admits four lines, and the four-line
    title fits A08's high title band and the opening page whole -- and is
    named too_many_lines on the two-line bands instead of being shrunk or
    truncated. Every length the title contracts admit (1-4 lines) has a
    reachable slot."""
    title = FOUR_LINE_TITLES[script]
    high = library.template("A08").slot("title_high")
    opening = library.template("P01").slot("title_big")
    for slot in (high, opening):
        spec = library.text_spec(slot, slot.style)
        assert capacity.fits(spec, title) == (True, None), slot.id
        assert len(capacity.wrap(spec, title)) == 4
    for template_id, slot_id in (("A01", "title"), ("V00", "title"), ("S04", "title")):
        slot = library.template(template_id).slot(slot_id)
        spec = library.text_spec(slot, slot.style)
        assert capacity.fits(spec, title) == (False, "too_many_lines"), (template_id, slot_id)
    # the three-line maximum of T01 is reachable on the story pages
    three = library.template("S04").slot("title")
    spec = library.text_spec(three, three.style)
    assert capacity.fits(spec, THREE_LINE_TITLE) == (True, None)
    assert len(capacity.wrap(spec, THREE_LINE_TITLE)) == 3
    two = library.template("V00").slot("title")
    assert capacity.fits(library.text_spec(two, two.style), THREE_LINE_TITLE) == (
        False,
        "too_many_lines",
    )


def test_the_title_contracts_and_the_library_bands_agree():
    """The contract ranges of T01 (1-3 lines) and T10 (1-4 lines) are held
    by the library: the deepest title band holds at least the four lines
    T10 admits, and no title slot holds fewer than the two the golden pages
    pin."""
    deepest = max(
        capacity.capacity(library.text_spec(slot, slot.style), script="cyrillic").lines
        for slot in all_slots()
        if slot.takes_role("title")
    )
    assert deepest >= contract_range("T10")[1]
    assert deepest >= contract_range("T01")[1]


# -- the page design QA -------------------------------------------------------


def test_every_choice_of_the_tiled_pages_spans_its_page_without_a_blank_band():
    """A chosen page of a content page is a whole page, not a layout with a
    hole: its slots run from the title band (from the running head's rule,
    on the headless continuation) to at least the stated bottom, and no
    horizontal band of more than 20 mm inside that span is left without a
    slot. The P-pages are authored sparse and exempt -- a title page, a
    panorama and a padding page breathe on purpose."""
    TOP_HEADED, TOP_HEADLESS, BOTTOM, LARGEST_BAND = 21.0, 58.0, 214.0, 20.0
    for template_id in TILED_IDS:
        template = library.template(template_id)
        for variant_id in choice_ids(template):
            for page in range(template.page_count):
                slots = template.variant_slots(variant_id, page=page)
                top = TOP_HEADLESS if (template_id, page) in HEADLESS_PAGES else TOP_HEADED
                intervals = sorted((slot.rect.y, slot.rect.bottom) for slot in slots)
                merged: list[list[float]] = []
                for low, high in intervals:
                    if merged and low - merged[-1][1] <= LARGEST_BAND:
                        merged[-1][1] = max(merged[-1][1], high)
                    else:
                        merged.append([low, high])
                assert len(merged) == 1, (template_id, variant_id, page, merged)
                assert merged[0][0] <= top, (template_id, variant_id, page, merged[0][0])
                assert merged[0][1] >= BOTTOM, (template_id, variant_id, page, merged[0][1])


def test_no_decoration_of_the_book_pages_runs_over_a_slot():
    """The rules of the authored pages sit between slots, never across one:
    a line through set text would print through it. Every typed decor slot
    is an authored BOX (K1); the frame of S08 is the one decoration drawn
    AROUND content, so it is judged by the loader's clearance rule -- the
    story keeps 3.2 mm from every edge of its box -- and every other
    decoration keeps out of every slot's area; the texture of P01 ends
    6 mm above its title."""
    from travelbook.publishing.library import EPS, _crosses, _inside

    for template_id in BOOK_IDS:
        template = library.template(template_id)
        for page in template.pages:
            for decoration in page.decorations:
                for slot in page.slots:
                    if decoration.decor_type == "D03" and _inside(slot.rect, decoration.rect):
                        box = decoration.rect
                        clearance = min(
                            slot.rect.x - box.x,
                            box.right - slot.rect.right,
                            slot.rect.y - box.y,
                            box.bottom - slot.rect.bottom,
                        )
                        assert clearance >= 3.2 - EPS, (
                            template_id,
                            page.index,
                            decoration.id,
                            slot.id,
                            clearance,
                        )
                        continue
                    assert not _crosses(decoration.rect, slot.rect), (
                        template_id,
                        page.index,
                        decoration.id,
                        slot.id,
                    )


def _frame_document(template_id, slot_rect, decor=("frame", "D03")):
    """One typed decoration box (the frame D03 unless said otherwise) and
    one text slot at the given rect: the shapes the frame rule tells
    apart."""
    return {
        "version": "2",
        "id": template_id,
        "family": "test_case",
        "description": "SYNTHETIC TEST ONLY: one typed decoration box and one text slot.",
        "kinds": ["topic"],
        "page_side": "either",
        "page_count": 1,
        "density": "low",
        "style_version": "1",
        "pages": [
            {
                "slots": [
                    {
                        "id": "story",
                        "rect_mm": list(slot_rect),
                        "accepted_pairs": [["T07", "story"]],
                        "required": True,
                        "z_index": 10,
                        "style": "literary",
                    }
                ],
                "decorations": [
                    {
                        "id": decor[1].lower(),
                        "kind": decor[0],
                        "rect_mm": [20, 60, 160, 216],
                        "decor_type": decor[1],
                    }
                ],
            }
        ],
    }


def test_the_frame_is_judged_by_its_box(tmp_path):
    """K1 (3): the frame is the one decoration drawn AROUND content, and no
    other type gets the exception. A slot wholly inside its box keeps at
    least 3.2 mm from every edge -- less is refused `frame_too_tight`; a
    slot that crosses the box's edge is refused as any decoration is; a
    slot wholly outside it is free. The fifth round's N9: the exception is
    the frame's ALONE -- the same box drawn as a rule (D08) is judged by
    the ordinary rule, and the slot 2 mm inside it is refused
    `decor_over_text`, never `frame_too_tight`."""
    import json

    cases = [
        # (template id, the slot's rect, expected: None when it passes, the decor)
        ("F98", (23.2, 63.2, 133.6, 149.6), None, ("frame", "D03")),  # 3.2 mm from every edge
        ("F99", (22.0, 62.0, 136.0, 152.0), "frame_too_tight", ("frame", "D03")),  # 2 mm
        ("F93", (40.0, 50.0, 80.0, 50.0), "decor_over_text", ("frame", "D03")),  # straddles
        ("F94", (30.0, 20.0, 60.0, 20.0), None, ("frame", "D03")),  # wholly outside
        # the same position under a rule: the ordinary rule, not the frame's
        ("F95", (22.0, 62.0, 136.0, 152.0), "decor_over_text", ("rule", "D08")),
    ]
    for template_id, slot_rect, expected, decor in cases:
        path = tmp_path / f"{template_id.lower()}_frame.json"
        path.write_bytes(json.dumps(_frame_document(template_id, slot_rect, decor)).encode("utf-8"))
        if expected is None:
            assert library.problems([path]) == (), (template_id, library.problems([path]))
        else:
            assert codes_of(path) == [expected], (template_id, codes_of(path))


def test_the_panorama_crop_shares_are_computed_and_pinned():
    """K3 (M2): the shares a `cover` window keeps of its source are
    COMPUTED by one pure function, not typed in a table -- the numbers the
    evidence README and ADR-0056 carry are its answers. Pinned here for
    both choices of P05 at the ends of V07's contract range and at their
    implied aspects: at a 2:1 source `cover` keeps 65.1 % of the window's
    height for `windows` and 71.1 % for `whole`; at 4:1 it keeps 76.9 %
    of the window's width for `windows` and 70.4 % for `whole`; at the
    implied aspect there is no crop."""
    slot_w, slot_h = 152.0, 108.0  # each page's panorama slot
    windows_w = 152.0 / 332.0  # the window is 152/332 of the 332 mm source
    whole_w = 152.0 / 304.0  # half of the 304 mm source

    def percents(width_share, height_share, source_share):
        return (
            round(width_share * 100, 1),
            round(height_share * 100, 1),
            round(source_share * 100, 1),
        )

    # `windows`: implied whole-source aspect 332/108; the fold strip is
    # shown nowhere, so each page keeps 152/332 of the source uncropped
    assert percents(*library.cover_shares(windows_w, 1.0, slot_w, slot_h, 2.0)) == (
        100.0,
        65.1,
        29.8,
    )
    assert percents(*library.cover_shares(windows_w, 1.0, slot_w, slot_h, 332.0 / 108.0)) == (
        100.0,
        100.0,
        45.8,
    )
    assert percents(*library.cover_shares(windows_w, 1.0, slot_w, slot_h, 4.0)) == (
        76.9,
        100.0,
        35.2,
    )
    # `whole`: each page shows half the source, the centre in the fold
    assert percents(*library.cover_shares(whole_w, 1.0, slot_w, slot_h, 2.0)) == (100.0, 71.1, 35.5)
    assert percents(*library.cover_shares(whole_w, 1.0, slot_w, slot_h, 304.0 / 108.0)) == (
        100.0,
        100.0,
        50.0,
    )
    assert percents(*library.cover_shares(whole_w, 1.0, slot_w, slot_h, 4.0)) == (70.4, 100.0, 35.2)


def test_the_cover_slots_of_the_book_pages_accept_only_honest_crops():
    """The rule PR-24 pins for its pages holds here, with NO exemption by
    id (review G1): a plain cover slot crops what it is given, so it
    accepts only the original photo and, on a band inside 2:1-4:1, the
    wide photo producer. A windowed cover slot is judged by the aspect its
    window implies for the whole source -- the loader refuses a ranged type
    whose implied aspect leaves the contract range, and this test asserts
    the same number positively, beside the loader's refusal fixture."""
    for template, variant_id in choices():
        if template.id not in BOOK_IDS:
            continue
        for page in range(template.page_count):
            for slot in template.variant_slots(variant_id, page=page):
                if not slot.is_raster or slot.fit != "cover":
                    continue
                types = {pair_type for pair_type, _ in slot.pairs}
                assert types <= {"V01", "V07"}, (template.id, slot.id, sorted(types))
                if slot.source_window is not None:
                    window_x, _window_y, window_w, window_h = slot.source_window
                    implied = (slot.rect.w / slot.rect.h) * (window_h / window_w)
                    for pair_type in types:
                        low, high = library.aspect_ranges()[pair_type]
                        assert low <= implied <= high, (template.id, slot.id, pair_type)
                    assert window_x + window_w <= 1.0 + 1e-9
                    continue
                aspect = slot.rect.w / slot.rect.h
                if "V07" in types:
                    assert 2.0 <= aspect <= 4.0, (template.id, slot.id)


def test_the_ranged_vector_slots_hold_their_contract_aspects():
    """The contracts name an aspect range per vector type ("предложения для
    MVP", and the pages keep inside them): the chart band of I02P sits at
    1:1, inside I04, I07 and I09 at once; the palette band of I03P inside
    4:1-6:1; the process column inside the 1:2 shape I08 names; the map of
    M01 inside 1:1-3:2."""
    wanted = {
        ("I02P", "chart"): (1.0, 3.0),
        ("I03P", "palette"): (4.0, 6.0),
        ("I03P", "process"): (0.45, 0.55),  # the 1:2 shape, as the contract names it
        ("M01", "map"): (1.0, 1.5),
    }
    for (template_id, slot_id), (low, high) in wanted.items():
        slot = library.template(template_id).slot(slot_id)
        aspect = slot.rect.w / slot.rect.h
        assert low <= aspect <= high, (template_id, slot_id, aspect)


# -- the small surface around the pages ---------------------------------------


def test_the_book_page_pairs_reach_the_registry_and_the_roles_exist():
    for template_id in BOOK_IDS:
        for page in library.template(template_id).pages:
            for slot in page.slots:
                for pair_type, pair_role in slot.pairs:
                    entry = registry.get(pair_type)
                    assert entry is not None and pair_role in entry.slot_roles, (
                        template_id,
                        slot.id,
                        pair_type,
                        pair_role,
                    )


def test_the_spread_slots_are_pinned_in_the_library_tables():
    """The second page of each spread is pinned in the library-wide tables
    like every other slot: the panorama windows and their captions, and
    the scene labels of S08."""
    panorama = library.template("P05")
    assert [slot.id for slot in panorama.variant_slots("windows", page=0)] == ["pan_left"]
    assert [slot.id for slot in panorama.variant_slots("windows", page=1)] == [
        "pan_right",
        "pan_cap",
    ]
    assert [slot.id for slot in panorama.variant_slots("whole", page=0)] == [
        "pan_left_full",
        "whole_cap",
    ]
    assert [slot.id for slot in panorama.variant_slots("whole", page=1)] == ["pan_right_full"]
    story = library.template("S08")
    assert [slot.id for slot in story.variant_slots("scene", page=1)] == ["scene", "scene_label"]
    assert [slot.id for slot in story.variant_slots("context_photo", page=1)] == [
        "context",
        "context_label",
    ]


# -- the second review's rulings ---------------------------------------------


def test_every_map_and_artifact_slot_belongs_to_a_choice_without_a_note():
    """G4: a book without interview answers still carries its map and its
    artifact -- every slot holding V11 or V12 belongs to a choice that is
    fillable without T05 (no slot of the choice accepts T05 alone), and
    the note slots accept T02 as PR-24's lede slots do."""
    for component_type in ("V11", "V12"):
        for template in library.templates().values():
            free = []
            for variant_id in choice_ids(template):
                slots = [
                    slot
                    for page in range(template.page_count)
                    for slot in template.variant_slots(variant_id, page=page)
                ]
                t05_only = [
                    slot for slot in slots if all(pair_type == "T05" for pair_type, _ in slot.pairs)
                ]
                if any(slot.takes_type(component_type) for slot in slots) and not t05_only:
                    free.append(variant_id)
            for slot in (s for p in template.pages for s in p.slots):
                if slot.takes_type(component_type):
                    assert free, (component_type, template.id, slot.id)
    for slot_id, template_id in (
        ("notes", "M01"),
        ("note", "D01P"),
        ("note", "I02P"),
        ("palette_note", "I03P"),
        ("proc_note", "I03P"),
    ):
        slot = library.template(template_id).slot(slot_id)
        assert slot.takes_type("T02"), (template_id, slot_id)


def test_every_decoration_type_has_an_authored_decor_slot():
    """G5: all eight decoration types carry an authored decor slot -- a
    drawing the template owns, named by its catalogue type -- in at least
    one page; D03 and D04 sit on fixed or standard pages, since they are
    not optional. The matcher of PR-26 fills each decor slot
    deterministically from ``artwork.decor``, never from the person's
    content (an integration item of PR-26)."""
    for component_type in library.DECOR_TYPES:
        placed = [
            (template.id, page.index, decoration.id)
            for template in library.templates().values()
            for page in template.pages
            for decoration in page.decorations
            if decoration.decor_type == component_type
        ]
        assert placed, component_type
    # the two required decorations sit where every variant of their page
    # shows them: the frame of S08 on the verso both variants share, the
    # medallion of P02 in the band both its variants leave free
    frame_template = library.template("S08")
    verso_slots = {
        frozenset(slot.id for slot in frame_template.variant_slots(v, page=0))
        for v in choice_ids(frame_template)
    }
    assert verso_slots == {frozenset({"title", "story"})}
    medallion_template = library.template("P02")
    bands = [
        (slot.rect.y, slot.rect.bottom) for page in medallion_template.pages for slot in page.slots
    ]
    assert all(low >= 60 for low, _high in bands), bands


def test_the_optional_decorations_live_on_pages_a_book_may_skip():
    """J7 and J8 (2), completed by K5: the test asserts the placements
    first, so it fails on a tree that carries no decor_type, and it states
    the truth about the gates. A decoration's activation is the template's
    own (the contract rates every decoration "шаблон"), so a decoration
    prints where its template prints: D07 on the opening page, D05 on the
    service page and D08 on the closing AND the service pages print in
    EVERY book (spec/04 line 39: opening, closing and service appear
    exactly once) -- the catalogue's optional flag makes them optional
    types, not optional placements. The gate asserts the EXACT set of
    typed decorations on the three book pages and fails when one is
    added, moved or removed. The genuinely optional decorations are the
    ribbon of the padding page (parity may need it or not) and the dotted
    line of the panorama (only when a V07 exists): moving either of those
    onto a page every book holds fails this test."""
    exact = {
        "P01": {"texture": "D07"},
        "P02": {"rule_1": "D08", "medallion": "D04"},
        "P03": {"rule_1": "D08", "stamp": "D05"},
    }
    found = {
        template.id: {
            decoration.id: decoration.decor_type
            for page in template.pages
            for decoration in page.decorations
            if decoration.decor_type is not None
        }
        for template in library.templates().values()
        if template.id in exact
    }
    assert found == exact, found
    placements: dict[str, set[str]] = {decor_type: set() for decor_type in library.DECOR_TYPES}
    for template in library.templates().values():
        for page in template.pages:
            for decoration in page.decorations:
                if decoration.decor_type is not None:
                    placements[decoration.decor_type].add(template.family)
    for decor_type in library.DECOR_TYPES:
        assert placements[decor_type], decor_type  # placed: red on a tree without decor_type
    for decor_type in ("D01", "D02", "D06"):
        assert placements[decor_type], decor_type
        assert not placements[decor_type] & {"opening", "closing", "service"}, (
            decor_type,
            sorted(placements[decor_type]),
        )


def test_a_spread_page_that_loses_a_slot_leaves_a_hole_and_is_refused(tmp_path):
    """G2 (review v2, J1): the subset rule compares coverage per page, and
    ONLY that rule refuses this mutation. The third variant of P05 carries,
    on its verso, a caption rect that `windows` lacks, and drops the recto
    caption: flattened over the spread it is a proper subset of NEITHER
    choice, so a rule that flattens the spread lets it pass -- while on the
    recto alone it is a strict subset of `windows` whose omitted band
    nothing covers. The embedded flattened rule is PR-24's WHOLE one, the
    identical-geometry clause included (review v3, M1), and `bare_cap` is
    20 mm high -- `pan_cap` is 22 -- so the mutation differs in geometry
    and not only in presence: at 22 mm it duplicated `pan_cap`'s geometry
    and the flattened rule refused it as a duplicate, not as a hole."""
    import json

    document = json.loads((library.TEMPLATES / "P05.json").read_bytes())
    document["id"] = "F90"
    document["description"] = "SYNTHETIC TEST ONLY: P05 with a recto-hole variant."
    document["pages"][0]["slots"].append(
        {
            "id": "bare_cap",
            "rect_mm": [14, 192, 152, 20],
            "accepted_pairs": [["T03", "caption"], ["T04", "caption"], ["T05", "caption"]],
            "required": False,
            "z_index": 10,
            "style": "caption",
            "same_subject_as": "pan_left",
        }
    )
    document["variants"].append(
        {"id": "windows_bare", "slots": ["pan_left", "pan_right", "bare_cap"]}
    )
    path = tmp_path / "mutated_p05.json"
    try:
        path.write_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
        assert library.problems([path]) == ()  # the loader alone would take it
        loaded = library.load([path])
        record = loaded.get("F90")
        # the flattened reading of the old rule: neither choice is a subset
        # of the other over the spread flattened, so it refuses nothing --
        # the test is red against the mutated tree when this function is
        # swapped in for the per-page rule (proved before writing this)
        from tests.test_templates_topics import choice_ids, geometry_signature

        def flattened_problems(records):
            found = []
            for template in records:
                flat = {
                    variant_id: geometry_signature(
                        [
                            slot
                            for page in range(template.page_count)
                            for slot in template.variant_slots(variant_id, page=page)
                        ]
                    )
                    for variant_id in choice_ids(template)
                }
                names = sorted(flat)
                for position, first in enumerate(names):
                    for second in names[position + 1 :]:
                        first_set, second_set = set(flat[first]), set(flat[second])
                        # PR-24's identical-geometry clause, which the first
                        # embedding of this rule truncated (review v3, M1):
                        # two choices of one geometry are no two layouts
                        if first_set == second_set:
                            found.append((template.id, first, second))
                            continue
                        smaller, larger = (
                            (first, second)
                            if first_set < second_set
                            else ((second, first) if second_set < first_set else (None, None))
                        )
                        if smaller is None:
                            continue
                        larger_slots = [
                            slot
                            for page in range(template.page_count)
                            for slot in template.variant_slots(larger, page=page)
                        ]
                        smaller_slots = [
                            slot
                            for page in range(template.page_count)
                            for slot in template.variant_slots(smaller, page=page)
                        ]
                        covered = sorted((s.rect.y, s.rect.bottom) for s in smaller_slots)
                        for slot in larger_slots:
                            if slot not in smaller_slots and not any(
                                low <= slot.rect.y and slot.rect.bottom <= high
                                for low, high in covered
                            ):
                                found.append((template.id, smaller, larger, slot.rect.y))
            return found

        assert flattened_problems([record]) == [], (
            "the mutation must pass the flattened rule, so this test proves "
            "the per-page rule is what holds"
        )
        from tests.test_templates_topics import distinctness_problems

        found = distinctness_problems(loaded.templates.values())
        assert found and found[0][0] == "F90" and "windows_bare" in found[0], found
    finally:
        path.unlink()


def test_the_new_graphics_slots_are_drawn_by_the_real_producers():
    """G8: every graphics slot the pages add is rendered by PR-21's
    renderers at the slot's own size, with FULL payloads -- the process
    with its six confirmed steps, the map with several nodes and edges --
    and each slot's aspect is checked against the minimum its type's
    contract names. I05's contract names no aspect ("геометрия слота"),
    so its 100x24 slot has no contract minimum to miss (review v2, J8 7)."""
    from tests.test_graphics import _png_bytes, req
    from travelbook.artwork.graphics import Slot, render

    claim = "claim:c1"
    wanted = (
        (
            "I02P",
            "chart",
            "I04",
            {
                "claim_ref": claim,
                "label": "Поезда",
                "value": 8,
                "unit": "раз",
            },
        ),
        (
            "I02P",
            "chart",
            "I07",
            {
                "unit": "км",
                "period": "август 2024",
                "items": [
                    {"label": "Туда", "value": 931, "claim_ref": claim},
                    {"label": "Обратно", "value": 931, "claim_ref": claim},
                ],
            },
        ),
        (
            "I02P",
            "chart",
            "I09",
            {
                "basis": "поезд против самолёта",
                "unit": "часов",
                "items": [
                    {"label": "Поезд", "value": 11, "claim_ref": claim},
                    {"label": "Самолёт", "value": 3, "claim_ref": claim},
                ],
            },
        ),
        (
            "I03P",
            "palette",
            "I06",
            {
                "asset_ids": ["asset:album"],
                "count": 5,
                "_sources": {"asset:album": "png"},
            },
        ),
        (
            "I03P",
            "callout",
            "I05",
            {
                "subject_ref": "asset:album",
                "claim_ref": claim,
                # The final renderer of PR-21 lays the callout out with the
                # box's own budget and refuses a label that does not fit it;
                # at 100x24 two lines fit (the bound the matcher of PR-26
                # owns), so the sample note is the two-line one.
                "text": "Вода была холоднее всякого воображения.",
            },
        ),
        (
            "I03P",
            "process",
            "I08",
            {
                "steps": [
                    {"label": "Паром в шесть утра", "claim_ref": claim},
                    {"label": "Рынок у пристани", "claim_ref": claim},
                    {"label": "Дорога вдоль берега", "claim_ref": claim},
                    {"label": "Обед у маяка", "claim_ref": claim},
                    {"label": "Вечерний дождь", "claim_ref": claim},
                    {"label": "Последний автобус", "claim_ref": claim},
                ]
            },
        ),
        (
            "M01",
            "map",
            "V11",
            {
                "nodes": [
                    {"id": "a", "label": "Пристань", "source_refs": ["answer:a1"]},
                    {"id": "b", "label": "Рынок", "source_refs": ["answer:a1"]},
                    {"id": "c", "label": "Маяк", "source_refs": ["answer:a2"]},
                    {"id": "d", "label": "Лагуна", "source_refs": ["answer:a2"]},
                ],
                "edges": [
                    {"a": "a", "b": "b", "relation": "по дороге", "source_refs": ["answer:a1"]},
                    {"a": "b", "b": "c", "relation": "пешком", "source_refs": ["answer:a2"]},
                    {"a": "c", "b": "d", "relation": "на лодке", "source_refs": ["answer:a2"]},
                ],
                "schematic": True,
            },
        ),
    )
    sizes = {
        ("I02P", "chart"): (124.0, 124.0),
        ("I03P", "palette"): (152.0, 28.0),
        ("I03P", "callout"): (100.0, 24.0),
        ("I03P", "process"): (72.0, 144.0),
        ("M01", "map"): (120.0, 92.0),
    }
    for template_id, slot_id, component_type, payload in wanted:
        slot = library.template(template_id).slot(slot_id)
        assert (slot.rect.w, slot.rect.h) == sizes[(template_id, slot_id)]
        found_range = library.aspect_ranges().get(component_type)
        aspect = slot.rect.w / slot.rect.h
        if found_range is not None:
            assert found_range[0] <= aspect <= found_range[1], (
                template_id,
                slot_id,
                component_type,
                aspect,
            )
        elif component_type == "I08":
            # the contract names two shapes -- "3:1 или 1:2" -- not a range:
            # the slot is the 1:2 shape
            assert aspect == pytest.approx(0.5), (template_id, slot_id, aspect)
        else:
            # I05: "геометрия слота" -- the contract gives no range, the
            # slot's own geometry is the contract
            assert component_type == "I05"
        sources = payload.pop("_sources", None) or {}
        subject = payload.get("subject_ref", claim)
        request = req(
            component_type,
            payload,
            producer="L1" if sources else "L3",
            subject=subject,
        )
        graphic = render(
            request,
            Slot(slot.rect.w, slot.rect.h, subject),
            sources={asset: _png_bytes() for asset in sources},
        )
        assert graphic.svg and "viewBox" in graphic.svg, (template_id, slot_id, component_type)


def test_every_template_text_is_storable():
    """L5: the words the templates own -- each description and each
    template-owned label, both languages -- hold no character that fails
    on the way to the database. The rule is the contracts'; publishing
    imports nothing of them, so the test applies it here, reading every
    template file."""
    import json

    from travelbook.contracts.checks import unstorable

    for path in sorted(library.TEMPLATES.glob("*.json")):
        if path.name in ("library.schema.json", "styles.schema.json", "styles.json"):
            continue
        document = json.loads(path.read_bytes())
        assert not unstorable(document["description"]), path.name
        for page in document["pages"]:
            for slot in page["slots"]:
                for _language, words in (slot.get("label") or {}).items():
                    assert not unstorable(words), (path.name, slot["id"])


# -- the fillability tables of the book pages (review G7) --------------------

_TITLE = ("T01", "T10")
_CAPTION = ("T03", "T04", "T05")
_LEDE = ("T02", "T05")
_NOTE = ("T02", "T05")
_EMPTY: tuple[str, ...] = ()

# What this branch produces per slot of every choice, same derivation as
# PR-24's tables: the text types and the vector renderers of PR-21.
_EXPECTED_BOOK_PRODUCED = {
    "S07": {
        "plain": {"continuation_plain": ("T07",)},
        "with_quote": {"continuation_quote": ("T07",), "quote": ("T06",)},
        "with_speech": {"continuation_speech": ("T07",), "speech": ("T08",)},
        "with_character": {
            "continuation_narrow": ("T07",),
            "character": _EMPTY,
            "character_cap": _CAPTION,
        },
    },
    "S08": {
        "context_photo": {
            "title": _TITLE,
            "story": ("T07",),
            "context": _EMPTY,
            "context_label": _CAPTION,
        },
        "scene": {"title": _TITLE, "story": ("T07",), "scene": _EMPTY, "scene_label": _EMPTY},
    },
    "I02P": {
        "chart_note": {
            "title": _TITLE,
            "chart": ("I04", "I07", "I09"),
            "note": ("T02", "T05"),
        },
        "chart_meta": {"title": _TITLE, "chart": ("I04", "I07", "I09"), "edition": ("T09",)},
    },
    "I03P": {
        "palette": {
            "title": _TITLE,
            "source": _EMPTY,
            "source_cap": _CAPTION,
            "palette": ("I06",),
            "palette_note": _NOTE,
        },
        "callout": {
            "title": _TITLE,
            "subject": _EMPTY,
            "subject_cap": _CAPTION,
            "callout": ("I05",),
        },
        "process": {"title": _TITLE, "process": ("I08",), "proc_note": _NOTE},
    },
    "M01": {
        "with_notes": {"title": _TITLE, "map": ("V11",), "map_cap": _CAPTION, "notes": _NOTE},
        "map_only": {"title": _TITLE, "map": ("V11",), "map_cap": _CAPTION, "edition": ("T09",)},
        "places_only": {"title": _TITLE, "places": ("T02", "T09")},
    },
    "D01P": {
        "with_artifact": {
            "title": _TITLE,
            "artifact": _EMPTY,
            "artifact_cap": _CAPTION,
            "photo": _EMPTY,
            "photo_cap": _CAPTION,
            "note": ("T02", "T05"),
        },
        "artifact_meta": {
            "title": _TITLE,
            "artifact": _EMPTY,
            "artifact_cap": _CAPTION,
            "photo": _EMPTY,
            "photo_cap": _CAPTION,
            "edition": ("T09",),
        },
        "photos_only": {
            "title": _TITLE,
            "photo1": _EMPTY,
            "photo1_cap": _CAPTION,
            "photo2": _EMPTY,
            "photo2_cap": _CAPTION,
            "note": ("T02", "T05"),
        },
        "photos_meta": {
            "title": _TITLE,
            "photo1": _EMPTY,
            "photo1_cap": _CAPTION,
            "photo2": _EMPTY,
            "photo2_cap": _CAPTION,
            "edition": ("T09",),
        },
    },
    "P01": {
        "full": {"title_big": _TITLE, "subtitle": ("T02",), "meta": ("T09",)},
        "simple": {"title_center": _TITLE},
    },
    "P02": {
        "with_quote": {"phrase": ("T10",), "final_quote": ("T06",)},
        "phrase_only": {"phrase_center": ("T10",)},
    },
    "P03": {"colophon": {"credits": ("T05",)}, "imprint": {"edition": ("T09",)}},
    "P04": {"padding": {}, "note": {"note": ("T05",)}},
    "P05": {
        "windows": {"pan_left": _EMPTY, "pan_right": _EMPTY, "pan_cap": _CAPTION},
        "whole": {
            "pan_left_full": _EMPTY,
            "pan_right_full": _EMPTY,
            "whole_cap": _CAPTION,
        },
    },
}

# The waiting rows: the slots whose producers wait, per template (derived
# from the code, as PR-24's tables are).
_WAITING_PHOTOS = ("V01", "V02", "V03", "V04", "V10")
_EXPECTED_BOOK_WAITING = {
    "S07": {"character": ("V05",)},
    "S08": {"context": ("V01",), "scene": ("V08",)},
    "I02P": {},
    "I03P": {"source": ("V01",), "subject": ("V01",)},
    "M01": {},
    "D01P": {
        "artifact": ("V12",),
        "photo": _WAITING_PHOTOS,
        "photo1": _WAITING_PHOTOS,
        "photo2": _WAITING_PHOTOS,
    },
    "P01": {},
    "P02": {},
    "P03": {},
    "P04": {},
    "P05": {
        "pan_left": ("V07",),
        "pan_left_full": ("V07",),
        "pan_right": ("V07",),
        "pan_right_full": ("V07",),
    },
}


def test_the_book_fillability_tables_name_the_producers_of_every_slot():
    """G7: the fillability tables cover the book pages too -- what this
    branch produces and what waits, derived from the code, per choice."""
    from tests.test_templates_topics import produced_table, waiting_table

    assert produced_table(BOOK_IDS) == _EXPECTED_BOOK_PRODUCED
    assert waiting_table(BOOK_IDS) == _EXPECTED_BOOK_WAITING


# -- the third review's rulings ----------------------------------------------


def test_every_typed_decor_slot_places_on_the_catalogue_s_layer():
    """J2: the catalogue owns the layer. PR-21's own ``placement`` takes
    every AUTHORED typed decor slot of the library, ungrouped -- a
    decoration is an authored box (K1), nothing derives one -- at the
    catalogue's fixed z for its type, and refuses any other layer, so no
    template can raise a frame over a photo by authoring a number. The
    fifth round's N9: what is asserted is what is measured, PER SLOT --
    placed against the library's typed decor slots, z against the
    catalogue's. The catch-up round's P8 (a): the placed z is the one the
    placement USED, read off the graphic it returned -- the value the test
    itself passed could not fail the comparison."""
    from travelbook.artwork.decor.library import DECORS
    from travelbook.artwork.decor.placement import placement
    from travelbook.artwork.graphics.base import Refusal, Slot

    placed: dict[tuple[str, str], int] = {}
    for template_id in BOOK_IDS:
        template = library.template(template_id)
        for page in template.pages:
            for decoration in page.decorations:
                if decoration.decor_type is None:
                    continue
                slot = Slot(
                    decoration.rect.w,
                    decoration.rect.h,
                    f"decor:{template_id}.{decoration.id}",
                )
                z = DECORS[decoration.decor_type].z_order
                # The stamp draws its template's word, per language -- the
                # producer that reads the template record hands it (PR-28);
                # the test stands in for it, as PR-21's own tests do.
                inscription = "Прага" if decoration.decor_type == "D05" else None
                graphic = placement(decoration.decor_type, slot, z, None, inscription=inscription)
                assert graphic.svg, (template_id, decoration.id)
                with pytest.raises(Refusal):
                    placement(decoration.decor_type, slot, z + 1, None, inscription=inscription)
                placed[(template_id, decoration.id)] = graphic.z
    # what is measured, per slot (the fifth round's N9): the placed keys
    # against the library's typed decor slots, each with the catalogue's z
    # for its type. A slot the loop skips fails the key set; a slot placed
    # at another z fails the value -- a counted sum could hide both. The
    # placed z is the graphic's own (the z the placement used, whatever the
    # call handed it), the expected z the catalogue's: the comparison can
    # fail (the catch-up round's P8 (a), red first under a temporary
    # mutation of the placement's recorded layer).
    expected = {
        (template_id, decoration.id): DECORS[decoration.decor_type].z_order
        for template_id in BOOK_IDS
        for page in library.template(template_id).pages
        for decoration in page.decorations
        if decoration.decor_type is not None
    }
    assert placed == expected, sorted(set(placed.items()) ^ set(expected.items()))


def _ink_of(element, inherited_stroke=None):
    """The ink one drawn element carries, in the canvas's millimetres: the
    border edges of stroked rectangles, the regions of filled shapes, the
    points of a path, the edges of a line, and -- read since the fourth
    review (K6, they were a blind spot: the seal, the ribbon folds, the
    arrow head and the divider's diamond are polygons) -- the closed edges
    of a polygon and the open edges of a polyline; since the catch-up onto
    the merged PR-21, the glyph box of a ``text`` element (the stamp's
    word, the box the drawing itself measures). Every edge is a centre
    line; the stroke width is judged by ``_edges_cross_slot``, and may
    live on a parent group, so it is inherited. The strict reader expands
    namespaces, so the attributes are read under their local names. A tag
    the reader does not know RAISES: an unread tag is unread ink, never
    silence."""
    import re

    tag = element.tag.split("}", 1)[-1]
    attrs = {key.rsplit("}", 1)[-1]: value for key, value in element.attrib.items()}
    edges: list[tuple[float, float, float, float]] = []
    regions: list[tuple[float, float, float, float]] = []
    points: list[tuple[float, float]] = []

    def number(name, default=0.0):
        return float(attrs[name]) if name in attrs else default

    stroke_attr = attrs.get("stroke-width", inherited_stroke)
    stroke = float(stroke_attr) if stroke_attr is not None else 0.0

    if tag == "rect":
        x, y, rw, rh = number("x"), number("y"), number("width"), number("height")
        if attrs.get("fill") == "none":
            edges.extend(
                [
                    (x, y, x + rw, y),
                    (x, y + rh, x + rw, y + rh),
                    (x, y, x, y + rh),
                    (x + rw, y, x + rw, y + rh),
                ]
            )
        else:
            regions.append((x, y, rw, rh))
    elif tag == "circle":
        cx, cy, r = number("cx"), number("cy"), number("r")
        if attrs.get("fill") == "none":
            edges.extend(
                [
                    (cx - r, cy - r, cx + r, cy - r),
                    (cx - r, cy + r, cx + r, cy + r),
                    (cx - r, cy - r, cx - r, cy + r),
                    (cx + r, cy - r, cx + r, cy + r),
                ]
            )
        else:
            regions.append((cx - r, cy - r, 2 * r, 2 * r))
    elif tag == "line":
        edges.append((number("x1"), number("y1"), number("x2"), number("y2")))
    elif tag in ("polygon", "polyline"):
        nums = [float(part) for part in re.findall(r"-?\d+\.?\d*", attrs.get("points", ""))]
        corners = list(zip(nums[0::2], nums[1::2], strict=False))
        if len(corners) < 2:
            return edges, regions, points, stroke
        for (x1, y1), (x2, y2) in pairwise(corners):
            edges.append((x1, y1, x2, y2))
        if tag == "polygon":  # a polygon is closed; a polyline is not
            edges.append((corners[-1][0], corners[-1][1], corners[0][0], corners[0][1]))
        if attrs.get("fill", "none") != "none":
            # the region a filled polygon covers, bounded by its hull
            xs = [point[0] for point in corners]
            ys = [point[1] for point in corners]
            regions.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    elif tag == "path":
        nums = [float(part) for part in re.findall(r"-?\d+\.?\d*", attrs.get("d", ""))]
        points.extend(zip(nums[0::2], nums[1::2], strict=False))
    elif tag == "image":
        regions.append((number("x"), number("y"), number("width"), number("height")))
    elif tag == "text":
        # The stamp's word (the final D05 draws it): real ink, judged by the
        # box the drawing itself measures -- the advance of the string in
        # the pinned font, eight tenths of a size above the baseline to two
        # tenths below it.
        from travelbook.artwork.graphics.measure import text_width

        size = number("font-size")
        content = "".join(element.itertext())
        width = text_width(content, size, bold=attrs.get("font-weight") == "bold")
        left = (
            number("x")
            - {"start": 0.0, "middle": width / 2, "end": width}[attrs.get("text-anchor", "start")]
        )
        regions.append((left, number("y") - size * 0.8, width, size))
    else:
        raise AssertionError(f"the ink reader does not know the tag {tag!r}")
    return edges, regions, points, stroke


def _edges_cross_slot(edge, slot, stroke=0.0):
    """Whether one ink edge -- carrying half its stroke width on each side
    -- passes strictly through the slot's area. Horizontal and vertical
    edges are judged as before; a DIAGONAL edge (K6: they were judged by
    nothing) is clipped to the slot's box (Liang-Barsky), and the slot's
    box is grown by half the stroke width on every side, so a stroke that
    reaches into the slot is a crossing even when its centre line is not."""
    x1, y1, x2, y2 = edge
    half = stroke / 2.0
    rect = slot.rect
    low_x, high_x = rect.x - half, rect.right + half
    low_y, high_y = rect.y - half, rect.bottom + half
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    boundaries = ((-dx, x1 - low_x), (dx, high_x - x1), (-dy, y1 - low_y), (dy, high_y - y1))
    for direction, distance in boundaries:
        if abs(direction) < 1e-9:
            if distance <= 0.0:
                return False  # parallel and outside the open slab
            continue
        boundary = distance / direction
        if direction < 0:
            if boundary > t1:
                return False
            if boundary > t0:
                t0 = boundary
        else:
            if boundary < t0:
                return False
            if boundary < t1:
                t1 = boundary
    return t1 - t0 > 1e-9


def _region_enters_slot(region, slot):
    """Whether one filled ink region shares area with the slot."""
    x, y, w, h = region
    return (
        min(x + w, slot.rect.right) - max(x, slot.rect.x) > 1e-9
        and min(y + h, slot.rect.bottom) - max(y, slot.rect.y) > 1e-9
    )


def _document_ink(root, zone):
    """The ink of one parsed drawing, in the page's millimetres: the edges
    (each carried with the stroke width it is judged by), the filled
    regions and the path points, all offset into the decoration's zone. A
    stroke width that lives on a group is carried down to the shapes the
    group draws, and is read under the attribute's LOCAL name -- the
    strict parser keeps every attribute name in the SVG namespace, so the
    fifth round's N2: a bare ``stroke-width`` lookup found nothing and the
    divider's lines (0.4 mm) and the arrow's shaft (0.72 mm) were judged
    as zero-width centre lines."""
    edges: list[tuple[tuple[float, float, float, float], float]] = []
    regions: list[tuple[float, float, float, float]] = []
    points: list[tuple[float, float]] = []

    def walk(element, stroke):
        tag = element.tag.split("}", 1)[-1]
        if tag in ("svg", "g"):
            own = next(
                (
                    value
                    for name, value in element.attrib.items()
                    if name.rsplit("}", 1)[-1] == "stroke-width"
                ),
                None,
            )
            here = float(own) if own is not None else stroke
            for child in element:
                walk(child, here)
            return
        found_edges, found_regions, found_points, resolved = _ink_of(element, stroke)
        edges.extend(
            ((zone.x + x1, zone.y + y1, zone.x + x2, zone.y + y2), resolved)
            for x1, y1, x2, y2 in found_edges
        )
        regions.extend((zone.x + x, zone.y + y, rw, rh) for x, y, rw, rh in found_regions)
        points.extend((zone.x + px, zone.y + py) for px, py in found_points)

    walk(root, None)
    return edges, regions, points


def test_the_typed_decor_ink_lies_outside_every_slot():
    """J3: the drawn INK of each typed decor slot, at its authored size and
    through PR-21's drawing functions, lies outside every slot of every
    variant of its page. A decoration is an authored box (K1): the ink is
    drawn in the box the template authors, no grouping and no derived
    zone. The one exception is the texture of P01 (D07), which the
    catalogue puts beneath the slots it backs -- named here."""
    from tests.svg import parse as parse_svg
    from travelbook.artwork.decor.library import DECORS
    from travelbook.artwork.graphics.svg import Document

    for template_id in BOOK_IDS:
        template = library.template(template_id)
        for page in template.pages:
            for decoration in page.decorations:
                if decoration.decor_type is None:
                    continue
                zone = decoration.rect
                found = DECORS[decoration.decor_type]
                w, h = zone.w, zone.h
                document = Document(w, h)
                # the stamp draws its word; the test stands in for it (the
                # producer that reads the template record hands the real one)
                found.draw(document, w, h, "Прага" if decoration.decor_type == "D05" else None)
                root = parse_svg(document.finish(decor=found.id, z=decoration.z_index).svg)
                ink_edges, ink_regions, ink_points = _document_ink(root, zone)
                for variant_id in choice_ids(template):
                    for slot in template.variant_slots(variant_id, page=page.index):
                        if decoration.decor_type == "D07":
                            continue  # the named exception: the texture backs
                        for edge, stroke in ink_edges:
                            assert not _edges_cross_slot(edge, slot, stroke), (
                                template_id,
                                page.index,
                                decoration.id,
                                slot.id,
                                edge,
                            )
                        for region in ink_regions:
                            assert not _region_enters_slot(region, slot), (
                                template_id,
                                page.index,
                                decoration.id,
                                slot.id,
                                region,
                            )
                        for point in ink_points:
                            assert not (
                                slot.rect.x < point[0] < slot.rect.right
                                and slot.rect.y < point[1] < slot.rect.bottom
                            ), (template_id, page.index, decoration.id, slot.id, point)


def test_the_ink_reader_inherits_a_group_s_stroke_width():
    """N2 of the fifth round: the reader reads ``stroke-width`` under the
    attribute's LOCAL name. The strict parser keeps every attribute name in
    the SVG namespace, so a bare lookup found nothing on a group that
    carries the width, and the shapes it draws -- the divider's lines
    (0.4 mm) and the arrow's shaft (0.72 mm) among them -- were judged as
    zero-width centre lines. Read on a literal SVG: a diagonal line whose
    centre line misses a box and whose 0.4 mm stroke reaches it, and a
    horizontal line whose 0.72 mm stroke reaches a band above it. The sixth
    round's P4 pins both halves of the walk, which the two top-level groups
    never separated: a NESTED group carries its own width, overriding the
    inherited one for its children (1.2 inside the 0.4), and a shape's own
    attribute beats the group's (0.2 inside the 0.4)."""
    from tests.svg import parse as parse_svg

    text = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
        '<g stroke-width="0.4" fill="none">'
        '<line x1="2" y1="10" x2="10" y2="2"/>'
        '<g stroke-width="1.2" fill="none">'
        '<line x1="14" y1="2" x2="18" y2="6"/>'
        "</g>"
        '<line x1="4" y1="14" x2="12" y2="14" stroke-width="0.2"/>'
        "</g>"
        '<g stroke-width="0.72" fill="none">'
        '<line x1="2" y1="18" x2="18" y2="18"/>'
        "</g>"
        "</svg>"
    )
    edges, regions, points = _document_ink(parse_svg(text), library.Rect(0.0, 0.0, 20.0, 20.0))
    assert regions == [] and points == []
    assert len(edges) == 4
    by_width = {width: edge for edge, width in edges}
    assert set(by_width) == {0.2, 0.4, 0.72, 1.2}, sorted(by_width)

    def judged(rect):
        """The box as ``_edges_cross_slot`` reads it: a slot's rect."""
        return SimpleNamespace(rect=rect)

    # the diagonal line: its centre line misses the box, its stroke does not
    diagonal = by_width[0.4]
    box = judged(library.Rect(6.0, 6.15, 1.0, 1.0))
    assert _edges_cross_slot(diagonal, box, 0.4)
    assert not _edges_cross_slot(diagonal, box, 0.0)
    # the horizontal line: only its stroke reaches the band above it
    shaft = by_width[0.72]
    band = judged(library.Rect(6.0, 18.05, 2.0, 0.3))
    assert _edges_cross_slot(shaft, band, 0.72)
    assert not _edges_cross_slot(shaft, band, 0.0)
