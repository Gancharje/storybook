"""What a request of I01–I09 or V11 draws, and what it refuses to.

For every family a schema-valid request renders an SVG that parses back,
carries only the texts and numbers of the request, and is safe by
construction: no script, no foreignObject, no external reference, no event
attribute, unique ids. Every invariant of the contract is refused with its
own code: units that cannot be compared, a missing unit or period, an unknown
icon, a favorite that is nobody's explicit preference, a callout anchored to
another subject, too many process steps, a route that is not confirmed, and
a palette named without its pixels. Nothing is inferred: a description that
says "about three hundred kilometres" draws no number, and the same request
and slot draw the same bytes twice.
"""

import io
import math
import os
import re
import struct
import zlib
from itertools import combinations
from math import sqrt
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tests import svg as strict
from tests.test_decor import SLOT, assert_safe
from travelbook.artwork.graphics import Refusal, Slot, callout_budget, render
from travelbook.artwork.graphics.base import (
    ACCENT,
    HAIRLINE,
    LETTER_MAX,
    MIN_TYPE_MM,
    PAPER,
    Graphic,
)
from travelbook.artwork.graphics.icons import ICONS
from travelbook.artwork.graphics.quantity import text as quantity_text
from travelbook.artwork.graphics.svg import Document


def req(component_type: str, payload: dict, *, producer: str = "L3", subject: str = "claim:c1"):
    """A request as the renderers read it: type, payload, producer, subject."""
    return SimpleNamespace(
        type=component_type, payload=payload, producer=producer, subject_ref=subject
    )


# A slot of its own for the families the shared one cannot take: the callout
# anchors to another subject; the favorite's contract ratio is 3:1 to 5:1;
# the process is drawn at 3:1 or 1:2, the shapes its contract names.
SLOTS = {
    "I03": Slot(70.0, 14.0, "claim:c1"),  # 5:1
    "I05": Slot(69.0, 30.0, "asset:a1"),
    "I08": Slot(90.0, 30.0, "topic:t1"),  # 3:1
}


def slot_for(component_type: str) -> Slot:
    return SLOTS.get(component_type, SLOT)


# -- valid requests, one per family -----------------------------------------

# (payload, the texts that must be drawn, how the request is made). Wrapped
# lines are what the drawing holds, so a long label is expected in its pieces.
CASES = {
    "I01": (
        {
            "claim_ref": "claim:c1",
            "label": "Впечатление: тепло",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
        ("Впечатление:", "тепло"),
        {},
    ),
    "I02": (
        {"claim_ref": "claim:c1", "icon_key": "sun", "label": "Солнечно"},
        ("Солнечно",),
        {},
    ),
    "I03": (
        {"claim_ref": "claim:c1", "label": "Любимое место!"},
        ("Любимое место!",),
        {},
    ),
    "I04": (
        {"claim_ref": "claim:c2", "value": 412.5, "unit": "km", "label": "Дорога"},
        ("Дорога", "412.5 km"),
        {},
    ),
    "I05": (
        {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": "Здесь был наш костёр"},
        ("Здесь был наш", "костёр"),
        {"subject": "asset:a1"},
    ),
    "I07": (
        {
            "unit": "km",
            "period": "Дни 1–7",
            "items": [
                {"label": "Пешком", "value": 42, "claim_ref": "claim:c4a"},
                {"label": "Машиной", "value": 210, "claim_ref": "claim:c4b"},
                {"label": "Поездом", "value": 160, "claim_ref": "claim:c4c"},
            ],
        },
        ("Дни 1–7", "km", "Пешком", "42", "Машиной", "210", "Поездом", "160"),
        {},
    ),
    "I08": (
        {
            "steps": [
                {"label": "Собрали рюкзак", "claim_ref": "claim:s1"},
                {"label": "Пришли к реке", "claim_ref": "claim:s2"},
                {"label": "Поставили палатку", "claim_ref": "claim:s3"},
            ],
        },
        ("1", "Собрали рюкзак", "2", "Пришли к реке", "3", "Поставили палатку"),
        {"producer": "L4"},
    ),
    "I09": (
        {
            "basis": "Цена за ночь",
            "unit": "EUR",
            "items": [
                {"label": "Хостел", "value": 18, "claim_ref": "claim:c5a"},
                {"label": "Гестхаус", "value": 34, "claim_ref": "claim:c5b"},
            ],
        },
        ("Цена за ночь", "EUR", "Хостел", "18", "Гестхаус", "34"),
        {},
    ),
    "V11": (
        {
            "nodes": [
                {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
                {"id": "n2", "label": "Вена", "source_refs": ["claim:n2"]},
                {"id": "n3", "label": "Будапешт", "source_refs": ["claim:n3"]},
            ],
            "edges": [
                {"a": "n1", "b": "n2", "relation": "поезд", "source_refs": ["claim:e1"]},
                {"a": "n2", "b": "n3", "relation": "автобус", "source_refs": ["claim:e2"]},
            ],
            "schematic": True,
        },
        ("Прага", "Вена", "Будапешт", "поезд", "автобус"),
        {},
    ),
}


@pytest.mark.parametrize("component_type", sorted(CASES))
def test_a_valid_request_renders_only_what_it_was_given(component_type):
    payload, expected_texts, kwargs = CASES[component_type]
    made = render(req(component_type, payload, **kwargs), slot_for(component_type))
    assert isinstance(made, Graphic)
    assert (made.width_mm, made.height_mm) == (
        slot_for(component_type).width_mm,
        slot_for(component_type).height_mm,
    )
    assert_safe(made)
    for text in expected_texts:
        assert text in made.contents, f"{text!r} is not drawn: {made.contents}"


@pytest.mark.parametrize("component_type", sorted(CASES))
def test_two_renders_are_byte_identical(component_type):
    payload, _expected, kwargs = CASES[component_type]
    first = render(req(component_type, payload, **kwargs), slot_for(component_type))
    second = render(req(component_type, payload, **kwargs), slot_for(component_type))
    assert first.svg == second.svg


def test_the_rating_draws_the_exact_scale_not_a_conversion():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 10,
        "unit": "из 10",
    }
    made = render(req("I01", payload), SLOT)
    assert made.contents == ("Дорога", "8 из 10", "1", "10")
    assert "8/10" not in made.svg and "of 10" not in made.svg


def test_the_qualitative_rating_draws_no_number_at_all():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Впечатление: тепло",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    made = render(req("I01", payload), SLOT)
    assert not any(char.isdigit() for text in made.contents for char in text)
    assert not any(char.isdigit() for text in _text_nodes(made) for char in text)


def test_a_number_is_written_exactly():
    payload = {"claim_ref": "claim:c2", "value": 412.5, "unit": "km", "label": "Дорога"}
    made = render(req("I04", payload), SLOT)
    assert "412.5 km" in made.contents
    whole = render(req("I04", {**payload, "value": 7}), SLOT)
    assert "7 km" in whole.contents


def test_the_callout_is_anchored_to_the_subject_of_its_slot():
    payload = {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": "Костёр"}
    slot = Slot(50.0, 30.0, "asset:a1")
    made = render(req("I05", payload, subject="asset:a1"), slot)
    assert_safe(made)
    assert "Костёр" in made.contents
    assert HAIRLINE in made.svg  # the callout sits on the same card as the rest
    for value in _numbers_of_first_path(made):  # the leader stays inside the slot
        assert 0 <= value <= 50


def test_the_chart_draws_every_value_of_its_period():
    payload = CASES["I07"][0]
    made = render(req("I07", payload), SLOT)
    assert made.contents == CASES["I07"][1]
    assert made.sources == ("claim:c4a", "claim:c4b", "claim:c4c")


def test_the_process_numbers_its_confirmed_steps():
    made = render(req("I08", CASES["I08"][0], producer="L4"), slot_for("I08"))
    assert "1" in made.contents and "2" in made.contents and "3" in made.contents
    assert "Собрали рюкзак" in made.contents and "Пришли к реке" in made.contents
    assert made.sources == ("claim:s1", "claim:s2", "claim:s3")


def test_the_comparison_is_a_table_of_what_was_given():
    made = render(req("I09", CASES["I09"][0]), SLOT)
    assert made.contents == CASES["I09"][1]
    assert made.sources == ("claim:c5a", "claim:c5b")


def test_a_two_line_cell_keeps_to_its_row():
    # The top of a block follows its lines: a cell of two lines is centred
    # on its own row, so no text box spans a row separator.
    payload = {
        "basis": "Маршрут",
        "unit": None,
        "items": [
            {"label": "День первый", "value": "пешком через лес", "claim_ref": "claim:c8a"},
            {"label": "День второй", "value": "на байдарках", "claim_ref": "claim:c8b"},
        ],
    }
    made = render(req("I09", payload), SLOT)
    assert_safe(made)
    root = strict.parse(made.svg)
    separators = [
        float(element.attrib["y1"]) for element in root.iter("{http://www.w3.org/2000/svg}line")
    ]
    assert len(separators) >= 2  # the row rules of two rows
    for text in made.texts:
        for separator in separators:
            spans = text.y < separator < text.y + text.height
            assert not spans, f"{text.content!r} crosses the row rule at {separator}"


def test_a_qualitative_comparison_is_allowed_and_labeled():
    payload = {
        "basis": "Нужна ли виза",
        "unit": None,
        "items": [
            {"label": "Грузия", "value": "no", "claim_ref": "claim:c6a"},
            {"label": "Япония", "value": "yes", "claim_ref": "claim:c6b"},
        ],
    }
    made = render(req("I09", payload), SLOT)
    assert "Нужна ли виза" in made.contents and "Грузия" in made.contents
    assert not any(char.isdigit() for text in made.contents for char in text)


def test_a_boolean_comparison_cell_is_refused():
    # The contract allows a boolean in a cell of I09 and no wording of this
    # build draws one (a contract gap, recorded in docs/decisions.md): the
    # renderer refuses rather than write English words onto the page.
    payload = {
        "basis": "Нужна ли виза",
        "unit": None,
        "items": [
            {"label": "Грузия", "value": True, "claim_ref": "claim:c6a"},
            {"label": "Япония", "value": False, "claim_ref": "claim:c6b"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "payload"


# -- what is written, exactly and cleanly -------------------------------------


def test_a_number_is_written_without_an_exponent():
    assert quantity_text(1e-05) == "0.00001"
    assert quantity_text(1e16) == "10000000000000000"
    assert quantity_text(1.5e-07) == "0.00000015"
    assert quantity_text(-0.5) == "-0.5"
    assert quantity_text(412.5) == "412.5"
    for value in (1e-05, 1e16, 412.5, 0.1, 7):
        assert float(quantity_text(value)) == value


def test_a_character_no_xml_text_node_carries_is_refused():
    # A C0 control other than tab, newline and carriage return, a lone
    # surrogate, U+FFFE: refused, so the document always parses.
    for broken in ("a\x0bb", "a\x00b", "a\x01b", "a\ud800b", "a\ufffeb"):
        payload = {"claim_ref": "claim:c1", "icon_key": "sun", "label": f"До{broken}рога"}
        with pytest.raises(Refusal) as raised:
            render(req("I02", payload), SLOT)
        assert raised.value.code == "payload"


def test_the_line_breaks_of_a_label_stay_allowed():
    payload = {"claim_ref": "claim:c1", "icon_key": "sun", "label": "Доро\nга"}
    made = render(req("I02", payload), SLOT)
    assert_safe(made)
    assert "Доро" in made.contents and "га" in made.contents


def test_an_image_is_embedded_as_a_png_of_this_package_only():
    from travelbook.artwork.graphics.svg import Document

    doc = Document(10.0, 10.0)
    with pytest.raises(ValueError):
        doc.image_png(0, 0, 10.0, 10.0, "data:image/svg+xml;base64,PHN2Zy8+")


def test_the_map_draws_the_confirmed_nodes_and_their_relations():
    made = render(req("V11", CASES["V11"][0]), SLOT)
    # The relations are drawn before the boxes (a label never erases a
    # border), so the draw order differs from the payload's; the set is what
    # the map says.
    assert sorted(made.contents) == sorted(CASES["V11"][1])
    assert made.sources == ("claim:n1", "claim:n2", "claim:n3", "claim:e1", "claim:e2")
    assert_safe(made)


def test_the_map_puts_every_relation_on_the_free_part_of_its_edge():
    # Nine nodes and a back edge: a relation belongs to its own edge -- each
    # label's centre is nearer its own edge than any other -- and no label
    # rectangle meets a node box or another label.
    names = (
        "Прага",
        "Вена",
        "Будапешт",
        "Любляна",
        "Загреб",
        "Братислава",
        "Краков",
        "Дрезден",
        "Варшава",
    )
    relations = ("поезд", "машиной", "обратно", "автобус", "пешком")
    payload = {
        "nodes": [
            {"id": f"n{index}", "label": name, "source_refs": [f"claim:n{index}"]}
            for index, name in enumerate(names, start=1)
        ],
        "edges": [
            {"a": "n1", "b": "n2", "relation": "поезд", "source_refs": ["claim:e1"]},
            {"a": "n4", "b": "n5", "relation": "машиной", "source_refs": ["claim:e2"]},
            {"a": "n5", "b": "n4", "relation": "обратно", "source_refs": ["claim:e3"]},
            {"a": "n2", "b": "n3", "relation": "автобус", "source_refs": ["claim:e4"]},
            {"a": "n8", "b": "n9", "relation": "пешком", "source_refs": ["claim:e5"]},
        ],
        "schematic": True,
    }
    slot = Slot(120.0, 90.0, "topic:t1")
    made = render(req("V11", payload), slot)
    assert_safe(made)
    for relation in relations:
        assert relation in made.contents
    boxes = _node_boxes(made)
    assert len(boxes) == 9
    halos = _label_halos(made)
    assert len(halos) == 5
    for halo in halos:
        for box in boxes:
            assert not _meet(halo, box), f"the label {halo} meets a node box {box}"
    for first, second in combinations(halos, 2):
        assert not _meet(first, second), f"two labels share one place: {first} {second}"
    for halo in halos:
        assert halo[0] >= 0 and halo[2] <= slot.width_mm
        assert halo[1] >= 0 and halo[3] <= slot.height_mm
    # The relations are drawn in the order of the payload, so line i is the
    # edge of relation i: each label sits nearer its own edge than any other.
    # The two relations of one pair share their geometry; the test compares
    # against every distinct geometry.
    lines = _edge_lines(made)
    assert len(lines) == len(relations)
    centres = _label_centres(made)
    for index, relation in enumerate(relations):
        own = _distance_to_segment(centres[relation], lines[index])
        for other, segment in enumerate(lines):
            if other == index or _same_segment(segment, lines[index]):
                continue
            assert own < _distance_to_segment(centres[relation], segment), (
                f"{relation!r} sits nearer another edge than its own"
            )


@pytest.mark.parametrize("height", [55.0, 58.0, 60.0, 62.0])
def test_each_label_of_the_four_node_sample_is_nearer_its_own_edge(height):
    # The sample payload of the visual review, over the slot heights the
    # schematic's shapes allow: 'поезд' belongs to Прага–Вена and 'машина'
    # to Будапешт–Любляна, at every one of them -- the walk of a label stops
    # where the next occupied band begins, so none lands beside a stranger.
    payload = {
        "nodes": [
            {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
            {"id": "n2", "label": "Вена", "source_refs": ["claim:n2"]},
            {"id": "n3", "label": "Будапешт", "source_refs": ["claim:n3"]},
            {"id": "n4", "label": "Любляна", "source_refs": ["claim:n4"]},
        ],
        "edges": [
            {"a": "n1", "b": "n2", "relation": "поезд", "source_refs": ["claim:e1"]},
            {"a": "n2", "b": "n3", "relation": "автобус", "source_refs": ["claim:e2"]},
            {"a": "n3", "b": "n4", "relation": "машина", "source_refs": ["claim:e3"]},
        ],
        "schematic": True,
    }
    slot = Slot(80.0, height, "topic:t1")
    made = render(req("V11", payload), slot)
    assert_safe(made)
    baseline = next(text.y for text in made.texts if text.content == "поезд")
    assert baseline < 12  # above its own edge, never down by the bottom row
    relations = ("поезд", "автобус", "машина")
    lines = _edge_lines(made)
    assert len(lines) == 3
    centres = _label_centres(made)
    for index, relation in enumerate(relations):
        own = _distance_to_segment(centres[relation], lines[index])
        for other, segment in enumerate(lines):
            if other == index:
                continue
            assert own < _distance_to_segment(centres[relation], segment), (
                f"{relation!r} sits nearer another edge than its own"
            )


def test_an_edge_to_itself_is_refused():
    # A route from a node to itself is not a relation the map can draw; it
    # carries its own refusal, not the fit refusal of a label without room.
    payload = {
        "nodes": [
            {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
            {"id": "n2", "label": "Вена", "source_refs": ["claim:n2"]},
        ],
        "edges": [{"a": "n1", "b": "n1", "relation": "поезд", "source_refs": ["claim:e1"]}],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), SLOT)
    assert raised.value.code == "self_route"


def test_the_flattest_contract_shape_without_room_refuses_its_node_labels():
    # A card at the flattest shape the contract gives V11 (3:2) and too
    # small for anything: the relations are placed first and place here,
    # the node labels draw last -- and the label of Прага does not fit its
    # tight box, so the drawing refuses (probe6 test 1 pins it).
    payload = {
        "nodes": [
            {"id": "n0", "label": "Прага", "source_refs": ["claim:n0"]},
            {"id": "n1", "label": "Вена", "source_refs": ["claim:n1"]},
        ],
        "edges": [{"a": "n0", "b": "n1", "relation": "поезд", "source_refs": ["claim:e"]}],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), Slot(30.0, 20.0))
    assert raised.value.code == "does_not_fit"
    assert "does not fit its box" in raised.value.message


def test_a_dense_map_outside_the_contract_range_refuses_too_small_type():
    # The slot is 2:1 -- outside V11's contract range of 1:1 to 3:2 -- and
    # too tight for the node labels: the relations are placed first and
    # place here, the node labels draw last at 2.5 mm type -- below the
    # minimum of spec/04 -- and the finished drawing refuses.
    payload = {
        "nodes": [
            {"id": f"n{index}", "label": "Город", "source_refs": [f"claim:n{index}"]}
            for index in range(8)
        ],
        "edges": [
            {"a": "n0", "b": "n1", "relation": "поезд", "source_refs": ["claim:e"]},
            {"a": "n1", "b": "n2", "relation": "автобус", "source_refs": ["claim:e"]},
        ],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), Slot(80.0, 40.0))
    assert raised.value.code == "does_not_fit"
    assert "below the minimum" in raised.value.message


def test_a_relation_with_no_free_band_at_a_contract_shape():
    # Ten nodes in the flattest contract shape (3:2): the relations are
    # placed first and the first two place, but the THIRD relation -- the
    # bottom row's машина -- finds no free band on either ray (measured),
    # and refuses the drawing by its own message; the node labels would
    # draw last.
    names = ["Город"] * 10
    payload = {
        "nodes": [
            {"id": f"n{index}", "label": name, "source_refs": [f"claim:n{index}"]}
            for index, name in enumerate(names)
        ],
        "edges": [
            {
                "a": "n0",
                "b": "n1",
                "relation": "путешественниками",
                "source_refs": ["claim:e"],
            },
            {"a": "n2", "b": "n9", "relation": "автобус", "source_refs": ["claim:e"]},
            {"a": "n3", "b": "n8", "relation": "машина", "source_refs": ["claim:e"]},
        ],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), Slot(80.0, 53.4))
    assert raised.value.code == "does_not_fit"
    assert "has no free place" in raised.value.message
    assert "машина" in raised.value.message


@pytest.mark.parametrize("height", [40.0, 49.0, 54.0])
def test_the_four_node_map_keeps_to_its_edges_at_80_mm_wide(height):
    # With the measured widths the four-node map keeps every relation beside
    # its own edge at 80 mm wide, from 40 mm tall up -- heights at and below
    # the contract's flat limit of 3:2, where the earlier rounds worried.
    payload = {
        "nodes": [
            {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
            {"id": "n2", "label": "Вена", "source_refs": ["claim:n2"]},
            {"id": "n3", "label": "Будапешт", "source_refs": ["claim:n3"]},
            {"id": "n4", "label": "Любляна", "source_refs": ["claim:n4"]},
        ],
        "edges": [
            {"a": "n1", "b": "n2", "relation": "поезд", "source_refs": ["claim:e1"]},
            {"a": "n2", "b": "n3", "relation": "автобус", "source_refs": ["claim:e2"]},
            {"a": "n3", "b": "n4", "relation": "машина", "source_refs": ["claim:e3"]},
        ],
        "schematic": True,
    }
    slot = Slot(80.0, height, "topic:t1")
    made = render(req("V11", payload), slot)
    assert_safe(made)
    relations = ("поезд", "автобус", "машина")
    lines = _edge_lines(made)
    centres = _label_centres(made)
    for index, relation in enumerate(relations):
        own = _distance_to_segment(centres[relation], lines[index])
        for other, segment in enumerate(lines):
            if other == index:
                continue
            assert own < _distance_to_segment(centres[relation], segment), (
                f"{relation!r} sits nearer another edge than its own at {height}"
            )


def test_a_node_label_that_cannot_fit_its_box_is_refused():
    # Twelve nodes in the small schematic leave one node a box 13 mm wide;
    # 'Братислава' needs more than the minimum type allows for it -- the map
    # is refused, the word is never drawn over the borders.
    names = ["Братислава"] + ["Город"] * 11
    payload = {
        "nodes": [
            {"id": f"n{index}", "label": name, "source_refs": [f"claim:n{index}"]}
            for index, name in enumerate(names)
        ],
        "edges": [{"a": "n0", "b": "n1", "relation": "рядом", "source_refs": ["claim:e"]}],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), Slot(80.0, 55.0))
    assert raised.value.code == "does_not_fit"


def test_a_portrait_step_label_that_cannot_fit_is_refused():
    # Six steps of one to two: a step label too long for its row is refused,
    # never run into the next label.
    payload = {
        "steps": [
            {
                "label": (
                    "Шли лесом к реке и к вечеру дошли до лагеря" if index == 1 else f"Шаг {index}"
                ),
                "claim_ref": f"claim:s{index}",
            }
            for index in range(1, 7)
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I08", payload), Slot(30.0, 60.0))  # 1:2
    assert raised.value.code == "does_not_fit"


def test_the_chart_draws_bars_proportional_to_their_values():
    payload = {
        "unit": "km",
        "period": "Дни 1–3",
        "items": [
            {"label": "Пешком", "value": 8, "claim_ref": "claim:c4a"},
            {"label": "Машиной", "value": 4, "claim_ref": "claim:c4b"},
            {"label": "Поездом", "value": 2, "claim_ref": "claim:c4c"},
        ],
    }
    made = render(req("I07", payload), SLOT)
    bars = _accent_bars(made)
    assert len(bars) == 3
    assert bars[0] == pytest.approx(2 * bars[1])
    assert bars[0] == pytest.approx(4 * bars[2])


def test_a_value_of_zero_draws_no_bar():
    payload = {
        "unit": "km",
        "period": "Дни 1–2",
        "items": [
            {"label": "Пешком", "value": 0, "claim_ref": "claim:c4a"},
            {"label": "Машиной", "value": 6, "claim_ref": "claim:c4b"},
        ],
    }
    made = render(req("I07", payload), SLOT)
    assert len(_accent_bars(made)) == 1
    assert "0" in made.contents  # the value is named exactly as it was given


def test_a_negative_value_is_refused():
    base = CASES["I07"][0]
    payload = {**base, "items": [{**base["items"][0], "value": -5}, base["items"][1]]}
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), SLOT)
    assert raised.value.code == "negative_value"


def test_every_icon_of_the_vocabulary_renders():
    # wide enough for the longest name at its measured width
    slot = Slot(50.0, 30.0)
    for name in ICONS:
        made = render(
            req("I02", {"claim_ref": "claim:c1", "icon_key": name, "label": name}),
            slot,
        )
        assert_safe(made)


def test_the_palette_is_measured_from_the_pixels():
    sources = {"asset:a1": _png_bytes()}
    slot = Slot(60.0, 20.0)
    made = render(
        req("I06", {"asset_ids": ["asset:a1"], "count": 4}, producer="L1"),
        slot,
        sources=sources,
    )
    assert_safe(made)
    assert made.sources == ("asset:a1",)
    assert made.texts == ()  # a palette draws colors, never names them
    assert 'fill="#' in made.svg

    # the swatches stand inside the card, so its hairline stays visible
    def a_swatch(element) -> bool:
        fill = element.attrib.get("fill", "")
        return fill.startswith("#") and fill != PAPER

    swatches = _rects(made, a_swatch)
    assert swatches
    assert min(swatch[0] for swatch in swatches) >= 0.6
    assert max(swatch[2] for swatch in swatches) <= slot.width_mm - 0.6


def test_the_palette_of_the_same_image_is_the_same_twice():
    slot = Slot(60.0, 20.0)
    sources = {"asset:a1": _png_bytes(), "asset:a2": _png_bytes((30, 90, 160))}
    payload = {"asset_ids": ["asset:a1", "asset:a2"], "count": 6}
    request = req("I06", payload, producer="L1")
    first = render(request, slot, sources=sources)
    second = render(request, slot, sources=sources)
    assert first.svg == second.svg
    swatches = [line for line in first.svg.splitlines() if 'fill="#' in line]
    assert len(swatches) >= 3


def test_a_palette_with_bytes_for_only_some_of_its_assets_is_refused():
    # All of the named assets, or nothing: a palette of the subset would
    # quietly show colors the request never asked for.
    payload = {"asset_ids": ["asset:a1", "asset:a2"], "count": 4}
    sources = {"asset:a1": _png_bytes()}  # asset:a2 is named and not given
    with pytest.raises(Refusal) as raised:
        render(req("I06", payload, producer="L1"), Slot(60.0, 20.0), sources=sources)
    assert raised.value.code == "missing_sources"
    assert "asset:a2" in raised.value.message


def test_a_source_that_declares_more_pixels_than_this_build_decodes_is_refused():
    # A well-formed PNG whose header alone declares more pixels than the
    # decompression limit of Pillow; the bytes stay tiny.
    with pytest.raises(Refusal) as raised:
        render(
            req("I06", {"asset_ids": ["asset:a1"], "count": 3}, producer="L1"),
            Slot(60.0, 20.0),
            sources={"asset:a1": _oversized_header()},
        )
    assert raised.value.code == "unreadable_source"


# -- refusals, one per invariant ---------------------------------------------


def test_units_that_cannot_be_compared_are_refused():
    # Honest about the contract: the items of I09 have no unit field in the
    # schema (a contract gap, ADR-0050), so a payload that carries one did
    # not pass the contract. The check guards the renderer when it is called
    # with such a payload; an accepted request can never reach it.
    payload = {
        "basis": "Расстояние",
        "unit": "km",
        "items": [
            {"label": "Туда", "value": 120, "claim_ref": "claim:c7a", "unit": "km"},
            {"label": "Обратно", "value": 75, "claim_ref": "claim:c7b", "unit": "mi"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "incomparable_units"


def test_a_chart_with_another_units_axis_is_refused():
    # As above: the schema gives the items of I07 no unit field (ADR-0050);
    # the renderer refuses the unit a request may not carry, before drawing.
    payload = {
        "unit": "km",
        "period": "Дни 1–7",
        "items": [
            {"label": "Пешком", "value": 4, "claim_ref": "claim:c4a"},
            {"label": "Мили", "value": 3, "claim_ref": "claim:c4b", "unit": "mi"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), SLOT)
    assert raised.value.code == "incomparable_units"


def test_numbers_without_a_shared_unit_are_refused():
    payload = {
        "basis": "Расстояние",
        "unit": None,
        "items": [
            {"label": "Туда", "value": 120, "claim_ref": "claim:c7a"},
            {"label": "Обратно", "value": 75, "claim_ref": "claim:c7b"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_number_without_a_unit_is_refused():
    payload = {"claim_ref": "claim:c2", "value": 5, "unit": "", "label": "Дни"}
    with pytest.raises(Refusal) as raised:
        render(req("I04", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_rating_value_without_a_unit_is_refused():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 10,
        "unit": None,
    }
    with pytest.raises(Refusal) as raised:
        render(req("I01", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_chart_without_its_period_is_refused():
    payload = {**CASES["I07"][0], "period": ""}
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), SLOT)
    assert raised.value.code == "missing_period"


def test_an_unknown_icon_is_refused():
    payload = {"claim_ref": "claim:c1", "icon_key": "dragon", "label": "Дракон"}
    with pytest.raises(Refusal) as raised:
        render(req("I02", payload), SLOT)
    assert raised.value.code == "unknown_icon"


def test_a_favorite_that_is_not_an_explicit_preference_is_refused():
    payload = {"claim_ref": "claim:c1", "label": "Любимое место!"}
    with pytest.raises(Refusal) as raised:
        render(req("I03", payload, producer="L1"), SLOT)  # inferred from a photo choice
    assert raised.value.code == "not_explicit_preference"


def test_a_favorite_is_refused_for_every_producer_but_l3():
    # One rule in both places: the renderer demands a request of L3 (an
    # explicit preference exists only after the person chose), the same rule
    # the availability of ``artwork`` applies before the drawing.
    payload = {"claim_ref": "claim:c1", "label": "Любимое место!"}
    for producer in ("L1", "L2", "L4", "L5", "host"):
        with pytest.raises(Refusal) as raised:
            render(req("I03", payload, producer=producer), SLOT)
        assert raised.value.code == "not_explicit_preference"


def test_a_callout_anchored_to_another_subject_is_refused():
    payload = CASES["I05"][0]
    slot = Slot(50.0, 30.0, "asset:a2")  # the slot belongs to another subject
    with pytest.raises(Refusal) as raised:
        render(req("I05", payload, subject="asset:a1"), slot)
    assert raised.value.code == "anchor_subject"


def test_a_callout_whose_request_disagrees_is_refused():
    slot = Slot(50.0, 30.0, "asset:a1")
    with pytest.raises(Refusal) as raised:
        render(req("I05", CASES["I05"][0], subject="asset:a9"), slot)
    assert raised.value.code == "anchor_subject"


def test_more_process_steps_than_the_maximum_are_refused():
    payload = {
        "steps": [
            {"label": f"Шаг {index}", "claim_ref": f"claim:s{index}"} for index in range(1, 8)
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I08", payload), SLOT)
    assert raised.value.code == "too_many_steps"


def test_an_edge_to_a_node_the_request_does_not_carry_is_refused():
    payload = {
        **CASES["V11"][0],
        "edges": [{"a": "n1", "b": "nowhere", "relation": "поезд", "source_refs": ["claim:e1"]}],
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), SLOT)
    assert raised.value.code == "no_route"


def test_a_map_that_does_not_declare_itself_schematic_is_refused():
    with pytest.raises(Refusal) as raised:
        render(req("V11", {**CASES["V11"][0], "schematic": False}), SLOT)
    assert raised.value.code == "not_schematic"


def test_a_palette_without_its_pixels_is_refused():
    payload = {"asset_ids": ["asset:a1"], "count": 4}
    with pytest.raises(Refusal) as raised:
        render(req("I06", payload, producer="L1"), Slot(60.0, 20.0))
    assert raised.value.code == "missing_sources"


def test_a_decoration_id_that_is_not_one_of_the_eight_is_refused():
    from travelbook.artwork.decor import decor, placement

    with pytest.raises(Refusal) as raised:
        decor("D09")
    assert raised.value.code == "unknown_decor"
    with pytest.raises(Refusal) as raised:
        placement("D99", SLOT, 10, None)
    assert raised.value.code == "unknown_decor"


def test_a_payload_that_does_not_hold_the_contract_is_refused():
    payload = {"claim_ref": "claim:c2", "value": 5, "unit": "km"}  # the label is missing
    with pytest.raises(Refusal) as raised:
        render(req("I04", payload), SLOT)
    assert raised.value.code == "payload"


def test_a_type_no_renderer_draws_is_refused():
    with pytest.raises(Refusal) as raised:
        render(req("T07", {}), SLOT)
    assert raised.value.code == "unknown_type"


def test_a_number_of_the_request_that_is_no_number_is_refused():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": "восемь",
        "scale_min": 1,
        "scale_max": 10,
        "unit": "из 10",
    }
    with pytest.raises(Refusal) as raised:
        render(req("I01", payload), SLOT)
    assert raised.value.code == "value"


def test_an_inverted_scale_is_refused():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 5,
        "scale_min": 10,
        "scale_max": 1,
        "unit": "из 10",
    }
    with pytest.raises(Refusal) as raised:
        render(req("I01", payload), SLOT)
    assert raised.value.code == "scale"


def test_a_value_outside_its_scale_is_refused():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 5,
        "unit": "из 5",
    }
    with pytest.raises(Refusal) as raised:
        render(req("I01", payload), SLOT)
    assert raised.value.code == "range"


def test_a_node_named_twice_is_refused():
    payload = {
        "nodes": [
            {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
            {"id": "n1", "label": "Прага снова", "source_refs": ["claim:n1"]},
        ],
        "edges": [],
        "schematic": True,
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), SLOT)
    assert raised.value.code == "duplicate"


# -- the drawing fits, or it is refused ---------------------------------------


def test_every_text_carries_its_box_and_the_smallest_type_is_named():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 10,
        "unit": "из 10",
    }
    slot = Slot(70.0, 26.0)
    made = render(req("I01", payload), slot)
    assert made.texts and made.min_font_mm == min(text.height for text in made.texts)
    for text in made.texts:
        assert text.x >= 0 and text.x + text.width <= slot.width_mm + 1e-9
        assert text.y >= 0 and text.y + text.height <= slot.height_mm + 1e-9
    assert made.overflow == ()
    assert made.min_font_mm >= MIN_TYPE_MM


def test_the_scale_value_is_clamped_inside_the_slot():
    # An end-of-scale value sits over the marker at nine tenths of the slot;
    # the label is clamped inside, the marker stays where the scale says.
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 10,
        "scale_min": 1,
        "scale_max": 10,
        "unit": "из 10",
    }
    slot = Slot(70.0, 26.0)
    made = render(req("I01", payload), slot)
    value = next(text for text in made.texts if text.content == "10 из 10")
    assert value.x >= 0 and value.x + value.width <= slot.width_mm
    assert made.overflow == ()
    marker_x = 70.0 * 0.1 + 70.0 * 0.8  # where the scale puts it: past the label
    assert value.x + value.width / 2 < marker_x


def test_a_callout_that_cannot_fit_is_refused():
    # Three hundred characters in a 50 x 30 slot: refused, never wrapped past
    # the box.
    payload = {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": "слово " * 50}
    with pytest.raises(Refusal) as raised:
        render(req("I05", payload, subject="asset:a1"), Slot(50.0, 30.0, "asset:a1"))
    assert raised.value.code == "does_not_fit"


def test_the_callout_budget_pins_the_box_the_reviews_recorded():
    # The budget is one function of the box's size (ADR-0050): the reviews
    # recorded that a callout of 100 x 24 holds two lines, 44 characters,
    # and the function answers exactly that -- the renderer lays the same
    # box out with the same numbers, so the two cannot drift.
    budget = callout_budget(100.0, 24.0)
    assert (budget.lines, budget.chars) == (2, 44)
    # Below the smallest type of spec/04 nothing is drawn: the box holds
    # nothing, as the renderer refuses.
    empty = callout_budget(20.0, 8.0)
    assert (empty.lines, empty.chars) == (0, 0)


def test_the_callout_draws_what_the_budget_holds_at_and_past_the_bound():
    # At the bound: the budget's characters over the budget's lines render in
    # exactly that many lines. Past it: a line wider than the budget's unit
    # holds refuses the drawing -- what the budget says the box cannot hold,
    # the renderer does not draw.
    budget = callout_budget(100.0, 24.0)
    at_bound = "abcdefghijklmnopqrstu" + " " + "efghijklmnopqrstuvwxyz"  # 44 characters
    assert len(at_bound) == budget.chars
    made = render(
        req(
            "I05",
            {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": at_bound},
            subject="asset:a1",
        ),
        Slot(100.0, 24.0, "asset:a1"),
    )
    drawn = [text.content for text in made.texts]
    assert len(drawn) == budget.lines
    assert "".join(drawn) == at_bound.replace(" ", "")
    past = "0123456789abcdefghijklm" + " " + "0123456789abcdefghijklm"  # 46, past the bound
    with pytest.raises(Refusal) as raised:
        render(
            req(
                "I05",
                {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": past},
                subject="asset:a1",
            ),
            Slot(100.0, 24.0, "asset:a1"),
        )
    assert raised.value.code == "does_not_fit"


def test_common_slots_take_the_maximum_of_steps():
    # The step's number is sized by the step's pitch, so the shapes the
    # contract names (3:1 and 1:2) take all six steps at or above the minimum
    # type of spec/04.
    payload = {
        "steps": [
            {"label": f"Шаг {index}", "claim_ref": f"claim:s{index}"} for index in range(1, 7)
        ],
    }
    wide = render(req("I08", payload), Slot(90.0, 30.0))  # 3:1
    assert_safe(wide)
    assert wide.min_font_mm >= MIN_TYPE_MM
    tall = render(req("I08", payload), Slot(30.0, 60.0))  # 1:2
    assert_safe(tall)
    assert tall.min_font_mm >= MIN_TYPE_MM
    # what even the smallest honest type cannot place is refused
    with pytest.raises(Refusal) as raised:
        render(req("I08", payload), Slot(20.0, 12.0))
    assert raised.value.code == "does_not_fit"


def test_chart_labels_below_the_minimum_type_are_refused():
    payload = {
        "unit": "km",
        "period": "Дни 1–8",
        "items": [
            {"label": f"День {index}", "value": 10 + index, "claim_ref": f"claim:c4{index}"}
            for index in range(1, 9)
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), Slot(80.0, 40.0))
    assert raised.value.code == "does_not_fit"


def test_the_fit_bound_is_the_measured_figure():
    # The bound was measured in the pinned Lato of ADR-0004: the widest
    # average advance per character over the Cyrillic and Latin letters and
    # the digits, in both weights the styles use (the Cyrillic capitals in
    # the bold weight, 0.7508 em), rounded up to 0.01 em.
    assert LETTER_MAX == 0.76


def test_a_label_with_a_character_the_font_does_not_carry_is_refused():
    # A character the pinned face does not carry is a typed refusal, by
    # name -- never a silent bound of the whole string. PR-28 decides on a
    # fallback face.
    for label in ("路线", "🚇"):
        with pytest.raises(Refusal) as raised:
            render(req("I02", {"claim_ref": "claim:c1", "icon_key": "sun", "label": label}), SLOT)
        assert raised.value.code == "payload"
        assert "no glyph" in raised.value.message


def test_the_pinned_fonts_measure_to_the_bound():
    default = Path(__file__).resolve().parents[1] / ".fonts"
    fonts = Path(os.environ.get("TRAVELBOOK_FONT_ROOT", default))
    files = (fonts / "lato" / "Lato-Regular.ttf", fonts / "lato" / "Lato-Bold.ttf")
    if not all(file.exists() for file in files):
        pytest.skip("the pinned fonts are not fetched on this machine")
    from fontTools.ttLib import TTFont

    classes = (
        "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ",
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "abcdefghijklmnopqrstuvwxyz",
        "0123456789",
    )
    widest = 0.0
    for file in files:
        font = TTFont(str(file))
        upm = font["head"].unitsPerEm
        cmap = font.getBestCmap()
        hmtx = font["hmtx"]
        for text in classes:
            advances = [hmtx[cmap[ord(char)]][0] for char in text]
            widest = max(widest, sum(advances) / len(advances) / upm)
    assert math.ceil(widest * 100) / 100 == LETTER_MAX


def test_the_fit_check_refuses_by_the_measured_width_with_no_step_down():
    # The width is the measured advance of the string in the pinned Lato
    # (with its safety margin), and the style is fixed: a line wider than
    # its box at the style's size is refused -- there is no smaller size to
    # step down to.
    too_wide = "а" * 16  # wider than the box at the style's size
    with pytest.raises(Refusal) as raised:
        render(req("I02", {"claim_ref": "claim:c1", "icon_key": "sun", "label": too_wide}), SLOT)
    assert raised.value.code == "does_not_fit"
    fits = "а" * 14  # at the style's size, measured
    made = render(req("I02", {"claim_ref": "claim:c1", "icon_key": "sun", "label": fits}), SLOT)
    assert fits in made.contents
    assert made.min_font_mm == 4.4  # the style's size, not stepped down
    for text in made.texts:
        assert text.x + text.width <= SLOT.width_mm + 0.2


@pytest.mark.parametrize(
    ("icon_key", "radius"),
    [("heat", "0.7"), ("bus", "0.6"), ("train", "0.9"), ("photo", "0.5")],
)
def test_an_icon_keeps_the_corner_radius_of_its_rects(icon_key, radius):
    payload = {"claim_ref": "claim:c1", "icon_key": icon_key, "label": "Транспорт"}
    made = render(req("I02", payload), SLOT)
    assert f'rx="{radius}"' in made.svg


def test_ids_are_named_by_the_prefix_the_caller_gave():
    # The page pull request inlines several graphics into one document and
    # hands each one its own prefix; the same document makes the same ids --
    # no clock, no random, no count of the documents that came before.
    one = Document(10.0, 10.0, "page-one")
    two = Document(10.0, 10.0, "page-two")
    assert one.uid("clip") == "page-one-clip-1"
    assert two.uid("clip") == "page-two-clip-1"
    assert one.uid("clip") == "page-one-clip-2"
    assert Document(10.0, 10.0).uid("clip") == "g-clip-1"


# -- no inference ------------------------------------------------------------


def test_no_number_is_inferred_from_a_description():
    payload = {
        "claim_ref": "claim:c1",
        "label": "about three hundred kilometres",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    # a taller card: the long label wraps to four lines at its measured width
    made = render(req("I01", payload), Slot(60.0, 44.0))
    for text in (*made.contents, *_text_nodes(made)):
        assert not any(char.isdigit() for char in text)


def test_a_label_is_drawn_verbatim_not_read():
    # markup, quotes and a number-like phrase pass through as text only
    payload = {
        "claim_ref": "claim:c1",
        "icon_key": "cloud",
        "label": '<b>& "300 km"</b> onclick=',
    }
    made = render(req("I02", payload), SLOT)
    assert_safe(made)
    assert '<b>& "300 km"</b> onclick=' in " ".join(made.contents)
    assert "<b>" not in made.svg.replace("&lt;b&gt;", "")


# -- helpers -----------------------------------------------------------------


def _png_bytes(color=(200, 60, 30)) -> bytes:
    image = Image.new("RGB", (24, 24), color)
    for x in range(8):
        image.putpixel((x, 0), (30, 120, 90))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _oversized_header() -> bytes:
    """A well-formed PNG whose header declares more pixels than this build
    decodes (Pillow's decompression limit); the bytes stay tiny."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 22000, 20000, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" + b"\x00" * (22000 * 3))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _text_nodes(graphic: Graphic) -> list[str]:
    root = strict.parse(graphic.svg)
    return [element.text or "" for element in root.iter("{http://www.w3.org/2000/svg}text")]


def _rects(graphic: Graphic, where) -> list[tuple[float, float, float, float]]:
    """The drawn rectangles as ``(left, top, right, bottom)``, in order."""
    root = strict.parse(graphic.svg)
    found = []
    for element in root.iter("{http://www.w3.org/2000/svg}rect"):
        if not where(element):
            continue
        x, y = float(element.attrib["x"]), float(element.attrib["y"])
        width, height = float(element.attrib["width"]), float(element.attrib["height"])
        found.append((x, y, x + width, y + height))
    return found


def _node_boxes(graphic: Graphic) -> list[tuple[float, float, float, float]]:
    def a_box(element) -> bool:
        return element.attrib.get("stroke") == ACCENT and element.attrib.get("fill") == PAPER

    return _rects(graphic, a_box)


def _label_halos(graphic: Graphic) -> list[tuple[float, float, float, float]]:
    return _rects(graphic, lambda e: e.attrib.get("opacity") == "0.92")


def _edge_lines(graphic: Graphic) -> list[tuple[float, float, float, float]]:
    root = strict.parse(graphic.svg)
    return [
        (
            float(element.attrib["x1"]),
            float(element.attrib["y1"]),
            float(element.attrib["x2"]),
            float(element.attrib["y2"]),
        )
        for element in root.iter("{http://www.w3.org/2000/svg}line")
    ]


def _label_centres(graphic: Graphic) -> dict[str, tuple[float, float]]:
    """The relation labels of a map as ``{content: centre}``: each halo is
    followed by its text, whose centre the code puts a fixed share of the
    type size above the baseline."""
    root = strict.parse(graphic.svg)
    centres = {}
    after_halo = False
    for element in root.iter():
        tag = element.tag.split("}")[-1]
        if tag == "rect" and element.attrib.get("opacity") == "0.92":
            after_halo = True
        elif tag == "text" and after_halo:
            size = float(element.attrib["font-size"])
            centres[element.text] = (
                float(element.attrib["x"]),
                float(element.attrib["y"]) - size * 0.36,
            )
            after_halo = False
    return centres


def _distance_to_segment(point, segment) -> float:
    px, py = point
    x1, y1, x2, y2 = segment
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return sqrt((px - x1) ** 2 + (py - y1) ** 2)
    share = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
    share = max(0.0, min(1.0, share))
    return sqrt((px - x1 - share * dx) ** 2 + (py - y1 - share * dy) ** 2)


def _same_segment(first, second) -> bool:
    """Whether two drawn lines are one geometry, as the two relations of one
    pair of nodes are."""

    def close(pair) -> bool:
        return abs(pair[0] - pair[1]) < 1e-6

    straight = all(close(pair) for pair in zip(first, second, strict=False))
    flipped = second[2:] + second[:2]
    reversed_ = all(close(pair) for pair in zip(first, flipped, strict=False))
    return straight or reversed_


def _accent_bars(graphic: Graphic) -> list[float]:
    root = strict.parse(graphic.svg)
    return [
        float(element.attrib["width"])
        for element in root.iter("{http://www.w3.org/2000/svg}rect")
        if element.attrib.get("fill") == ACCENT
    ]


def _meet(first, second) -> bool:
    """Whether two rectangles overlap at all."""
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _numbers_of_first_path(graphic: Graphic) -> list[float]:
    match = re.search(r'<path[^>]*d="([^"]+)"', graphic.svg)
    assert match, "the callout draws a leader path"
    return [abs(float(value)) for value in re.findall(r"-?\d+\.?\d*", match.group(1))]
