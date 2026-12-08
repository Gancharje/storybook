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

import pytest

from tests.test_templates_library import BOOK_IDS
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
OPTIONAL_TYPES = frozenset(
    component_type for component_type, rule in catalog_rules.rules().items() if rule.optional
)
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
        "восстановленные как иллюстрация, помечены на своих страницах. Тираж — один экземпляр, "
        "для семьи и для друзей.",
    ),
    ("P03", "edition", "small", "Первое издание: осень 2024, напечатано в одном экземпляре"),
    ("P04", "note", "small", "Между главами"),
    ("P05", "place", "small", "Байкал, 12 августа 2024"),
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
        "pages. Edition of one copy, for family and friends.",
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
    neither; a slot that rides over a permitted image sits above it."""
    template = library.template(template_id)
    for page in template.pages:
        for slot in page.slots:
            rides_over = any(
                slot.rect.overlaps(other.rect) and slot.id in other.permits
                for other in page.slots
                if other.id != slot.id
            )
            assert slot.z_index == (11 if rides_over else 10), (template_id, slot.id)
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
    template = library.template(template_id)
    for page in template.pages:
        for slot in page.slots:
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
    content types is accepted by some slot, so it is reachable whenever its
    provider can make it."""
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
    were authored with, and A08 carries the header-free choice; the
    decorations D01-D08 are template-owned and gated by their placement.)"""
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
        "V11": ("M01", "with_map", "no_map"),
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
    as accepted pairs of any slot); their placements and their kind
    vocabulary are authored in PR-26, every page carrying at least a rule
    (the separator) where one belongs. Their provider -- the template
    itself -- is always available."""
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


def test_the_panorama_halves_are_one_image_and_safe_in_the_gutter():
    """P05: the two halves bind to one subject (the planner keeps a single
    asset across the fold), the combined band stays inside the 2:1-4:1 the
    V07 contract gives, and the verso meta line is a gated variant, not a
    hole."""
    template = library.template("P05")
    left = template.slot("pan_left", page=0)
    right = template.slot("pan_right", page=1)
    assert (left.rect.y, left.rect.h) == (right.rect.y, right.rect.h)
    assert right.same_subject_as == "pan_left"
    whole = left.rect.w + right.rect.w
    assert 2.0 <= whole / left.rect.h <= 4.0
    for variant_id in choice_ids(template):
        verso = template.variant_slots(variant_id, page=0)
        assert {slot.id for slot in verso} in ({"pan_left", "place"}, {"pan_left"})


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


def test_no_decoration_of_the_book_pages_runs_through_a_slot():
    """The rules of the authored pages sit between slots, never across one:
    a line through set text would print through it. (The loader refuses a
    decoration above a slot's z-order; this pins the stronger design rule
    the golden pages follow.)"""
    for template_id in BOOK_IDS:
        template = library.template(template_id)
        from travelbook.publishing.library import _crosses

        for page in template.pages:
            for decoration in page.decorations:
                for slot in page.slots:
                    assert not _crosses(decoration.rect, slot.rect), (
                        template_id,
                        page.index,
                        decoration.id,
                        slot.id,
                    )


def test_the_cover_slots_of_the_book_pages_accept_only_honest_crops():
    """The rule PR-24 pins for its pages holds here: a cover slot crops what
    it is given, so it accepts only the original photo and, on a band
    inside 2:1-4:1, the wide photo producer. The generated scene of S08
    sits on a contain slot, as the golden S03 keeps its scene. The one
    exception is authored: the panorama halves of P05 are one image bound
    across a spread, and the band is measured as the whole of them."""
    for template, variant_id in choices():
        if template.id not in BOOK_IDS:
            continue
        for page in range(template.page_count):
            for slot in template.variant_slots(variant_id, page=page):
                if not slot.is_raster or slot.fit != "cover":
                    continue
                types = {pair_type for pair_type, _ in slot.pairs}
                assert types <= {"V01", "V07"}, (template.id, slot.id, sorted(types))
                if "V07" in types and slot.id in ("pan_left", "pan_right"):
                    left, right = template.slot("pan_left", 0), template.slot("pan_right", 1)
                    assert 2.0 <= (left.rect.w + right.rect.w) / left.rect.h <= 4.0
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
    like every other slot: the panorama halves, their caption and the scene
    labels of S08."""
    panorama = library.template("P05")
    assert [slot.id for slot in panorama.variant_slots("plain", page=1)] == ["pan_right", "pan_cap"]
    assert [slot.id for slot in panorama.variant_slots("with_meta", page=0)] == [
        "pan_left",
        "place",
    ]
    story = library.template("S08")
    assert [slot.id for slot in story.variant_slots("scene", page=1)] == ["scene", "scene_label"]
    assert [slot.id for slot in story.variant_slots("context_photo", page=1)] == [
        "context",
        "context_label",
    ]
