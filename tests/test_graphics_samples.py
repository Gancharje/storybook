"""Rendered samples of every family, for the visual review (AC16).

One sample per family is drawn into ``var/samples/`` (git-ignored), turned
into PDF by svglib and reportlab -- the two of the lock -- and rasterized to
PNG by pypdfium2 (also of the lock; ``renderPM`` needs the ``rlPyCairo``
backend, which the lock does not carry). The test asserts each sample
produced a nonempty PNG; a person reads the pictures and judges them.

For the raster only, the pinned Lato and Noto Serif of ADR-0004 are
registered under the style's family names so the sample shows text, not
boxes; without them the samples skip -- a system font is never registered
under a pinned style's name. The SVG itself always carries the family
names as text and never embeds or fetches a font.
"""

from pathlib import Path

import pytest
from django.conf import settings

from tests.test_graphics import req
from travelbook.artwork.decor import decor, placement
from travelbook.artwork.graphics import Slot, render

SAMPLES = Path(__file__).resolve().parents[1] / "var" / "samples"

# The pinned files of ADR-0004, below TRAVELBOOK_FONT_ROOT, per family:
# (regular, bold).
PINNED_FONTS = {
    "Lato": ("lato/Lato-Regular.ttf", "lato/Lato-Bold.ttf"),
    "Noto Serif": ("noto/NotoSerif-Regular.ttf", "noto/NotoSerif-Bold.ttf"),
    "sans-serif": ("lato/Lato-Regular.ttf", "lato/Lato-Bold.ttf"),
    "serif": ("noto/NotoSerif-Regular.ttf", "noto/NotoSerif-Bold.ttf"),
}


def _register_raster_font() -> str | None:
    """Register the pinned fonts of ADR-0004 under the style's family
    names. A system font is never registered under a pinned style's name:
    without the pinned files the samples skip, so a stranger's shapes can
    never pass for the style's type."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from svglib.svglib import register_font

    # The root is the settings' ``TRAVELBOOK_FONT_ROOT`` -- what the measure
    # reads, the environment included -- never a second derivation here.
    pinned = str(settings.TRAVELBOOK_FONT_ROOT)
    registered = 0
    for family, (regular, bold) in PINNED_FONTS.items():
        regular_path = Path(pinned) / regular
        bold_path = Path(pinned) / bold
        if regular_path.exists() and bold_path.exists():
            register_font(family, str(regular_path), weight="normal")
            register_font(family, str(bold_path), weight="bold")
            # The face behind each style name is the pinned file: a fresh
            # TTFont of the pinned file carries the same internal name --
            # svglib's find_font never guesses a name that another
            # registration took.
            for face_name, file in (
                (family, regular_path),
                (family + "-Bold", bold_path),
            ):
                fresh = TTFont("probe-" + face_name, str(file))
                assert pdfmetrics.getFont(face_name).face.name == fresh.face.name, (
                    f"the face behind {face_name!r} is not the pinned file {file}"
                )
            registered += 1
    # Every pinned family registers, or none does: a partial set would
    # leave a style name unregistered and svglib's find_font guessing --
    # a stranger's face under the style's name.
    return pinned if registered == len(PINNED_FONTS) else None


def test_the_samples_run_on_the_pinned_fonts():
    if _register_raster_font() is None:
        pytest.skip("the pinned fonts are not fetched on this machine (TRAVELBOOK_FONT_ROOT)")


def _rasterize(name: str, svg: str) -> Path:
    from reportlab.graphics import renderPDF
    from svglib.svglib import svg2rlg

    SAMPLES.mkdir(parents=True, exist_ok=True)
    svg_path = SAMPLES / f"{name}.svg"
    svg_path.write_text(svg, encoding="utf-8")
    drawing = svg2rlg(str(svg_path))
    assert drawing is not None, f"{name}: svglib made no drawing"
    pdf_path = SAMPLES / f"{name}.pdf"
    renderPDF.drawToFile(drawing, str(pdf_path))
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    png_path = SAMPLES / f"{name}.png"
    pdf[0].render(scale=6).to_pil().save(png_path)
    assert png_path.stat().st_size > 0
    return png_path


@pytest.fixture(scope="module", autouse=True)
def raster_font():
    """The pinned fonts, registered under the style's family names. A
    system font is never registered under a pinned style's name: without
    the pinned files the samples skip, so a stranger's shapes can never
    pass for the style's type in a PNG."""
    pinned = _register_raster_font()
    if pinned is None:
        pytest.skip("the pinned fonts are not fetched on this machine (TRAVELBOOK_FONT_ROOT)")
    return pinned


# The slot of every sample family, a shape the type's contract names
# (contracts/01_components.md): the ratio of each is asserted against its
# range, so the samples cannot drift out of the shapes again.
SAMPLE_SLOTS = {
    "I01": Slot(70, 20),  # 3.5:1, within 3:1-5:1
    "I02": Slot(70, 26),  # 2.7:1, within 1:1-3:1
    "I03": Slot(70, 18),  # 3.9:1, within 3:1-5:1
    "I04": Slot(60, 40),  # 1.5:1, within 1:1-3:1
    "I06": Slot(60, 12),  # 5:1, within 4:1-6:1
    "I07": Slot(80, 54),  # 1.48:1, not above 3:2
    "I08": Slot(90, 30),  # 3:1, the shape the contract names
    "I09": Slot(70, 47),  # 1.49:1, not above 3:2
    "V11": Slot(80, 62),  # 1.29:1, within 1:1-3:2
}
SLOT_RANGES = {
    "I01": ((3, 5),),
    "I02": ((1, 3),),
    "I03": ((3, 5),),
    "I04": ((1, 3),),
    "I06": ((4, 6),),
    "I07": ((1, 1.5),),
    "I08": ((3, 3), (0.5, 0.5)),  # the contract names 3:1 or 1:2
    "I09": ((1, 1.5),),
    "V11": ((1, 1.5),),
}


def test_every_sample_slot_is_a_contract_shape():
    for kind, slot in SAMPLE_SLOTS.items():
        ratio = slot.width_mm / slot.height_mm
        assert any(low <= ratio <= high for low, high in SLOT_RANGES[kind]), (
            f"{kind}: {ratio:.2f} is outside the shapes of its contract"
        )


def test_samples_of_every_family_are_rasterized():
    made = {}
    made["i01-rating-scale"] = render(
        req(
            "I01",
            {
                "claim_ref": "claim:c1",
                "label": "Оценка дороги",
                "numeric_value": 8,
                "scale_min": 1,
                "scale_max": 10,
                "unit": "из 10",
            },
        ),
        SAMPLE_SLOTS["I01"],
    )
    made["i01-rating-category"] = render(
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
        SAMPLE_SLOTS["I01"],
    )
    made["i02-pictogram"] = render(
        req(
            "I02",
            {
                "claim_ref": "claim:c1",
                "icon_key": "mountain",
                "label": "Горы",
            },
        ),
        SAMPLE_SLOTS["I02"],
    )
    made["i03-favorite"] = render(
        req(
            "I03",
            {
                "claim_ref": "claim:c1",
                "label": "Любимое место!",
            },
        ),
        SAMPLE_SLOTS["I03"],
    )
    made["i04-number"] = render(
        req(
            "I04",
            {
                "claim_ref": "claim:c2",
                "value": 412,
                "unit": "km",
                "label": "Дорога",
            },
            producer="L1",
        ),
        SAMPLE_SLOTS["I04"],
    )
    made["i05-callout"] = render(
        req(
            "I05",
            {
                "subject_ref": "asset:a1",
                "claim_ref": "claim:c3",
                "text": "Наш костёр у реки",
            },
            subject="asset:a1",
        ),
        Slot(55, 40, "asset:a1"),
    )
    made["i07-chart"] = render(
        req(
            "I07",
            {
                "unit": "km",
                "period": "Дни 1–7",
                "items": [
                    {"label": "Пешком", "value": 42, "claim_ref": "claim:c4a"},
                    {"label": "Машиной", "value": 210, "claim_ref": "claim:c4b"},
                    {"label": "Поездом", "value": 160, "claim_ref": "claim:c4c"},
                ],
            },
        ),
        SAMPLE_SLOTS["I07"],
    )
    made["i08-process"] = render(
        req(
            "I08",
            {
                "steps": [
                    {"label": "Собрали рюкзак", "claim_ref": "claim:s1"},
                    {"label": "Пришли к реке", "claim_ref": "claim:s2"},
                    {"label": "Поставили палатку", "claim_ref": "claim:s3"},
                ],
            },
            producer="L4",
        ),
        SAMPLE_SLOTS["I08"],
    )
    made["i09-comparison"] = render(
        req(
            "I09",
            {
                "basis": "Цена за ночь",
                "unit": "EUR",
                "items": [
                    {"label": "Хостел", "value": 18, "claim_ref": "claim:c5a"},
                    {"label": "Гестхаус", "value": 34, "claim_ref": "claim:c5b"},
                    {"label": "Отель", "value": 76, "claim_ref": "claim:c5c"},
                ],
            },
        ),
        SAMPLE_SLOTS["I09"],
    )
    made["v11-map"] = render(
        req(
            "V11",
            {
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
            },
        ),
        SAMPLE_SLOTS["V11"],  # one row pitch of headroom, per ADR-0050 9(h)
    )
    # all eight decorations, for the visual review of the review round; the
    # stamp draws its template's word, which the library of PR-23 hands over
    # -- never a place name with a date, the idiom of a forged document
    decor_slot = Slot(60, 40, "topic:t1")
    for decor_id in ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08"):
        item = decor(decor_id)
        name = item.name.lower().replace(" ", "-")
        inscription = "Путешествие" if decor_id == "D05" else None
        made[f"{decor_id.lower()}-{name}"] = placement(
            item, decor_slot, item.z_order, None, inscription=inscription
        )

    # the palette sample: pixels of a real image, measured
    import io as _io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (60, 40), (196, 118, 66))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 30, 40], fill=(42, 84, 110))
    draw.rectangle([0, 20, 60, 40], fill=(226, 202, 158))
    buffer = _io.BytesIO()
    image.save(buffer, format="PNG")
    made["i06-palette"] = render(
        req("I06", {"asset_ids": ["asset:a1"], "count": 4}, producer="L1"),
        SAMPLE_SLOTS["I06"],
        sources={"asset:a1": buffer.getvalue()},
    )

    assert len(made) == 19  # ten families of information graphics, one per
    # kind on the page, and all eight decorations
    for name, graphic in made.items():
        png = _rasterize(name, graphic.svg)
        assert png.name == f"{name}.png"
