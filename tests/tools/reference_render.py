"""Development-only reference render preview of the authored fixed geometry.

Adapted from the v0.3 reference (its paper and rule colours, its style
table, its running head and folio zones) and written anew in this
repository's idiom. This is NOT the production renderer and must never be
treated as one: it draws sample words and honest empty frames, never
content -- no image is placed, no vector graphic is drawn, nothing is
printed. What it does that the box-level contact sheets
(``tests/tools/contact_sheet.py``) do not: text slots are set with the
pinned fonts of the repository at their style's size and wrapped with the
measurer of PR-23, so the line breaks a person reviews are the real ones,
in both scripts the product serves (Cyrillic and Latin). Raster slots are
drawn as neutral frames that name the accepted types, the fit and the
print target -- never a placeholder photo. The running head and folio
zones are annotations for PR-28, which repeats every proof through the
production renderer.

The sample words are generic placeholders about the sheet itself, clearly
marked on every panel; nothing on them is anybody's experience.

The module lives under ``tests/tools`` on purpose: the build image carries
an allowlist (.dockerignore) that has never included ``tests/``, so
nothing ships this code, and nothing under ``travelbook/`` imports it.
The sheets go where the caller says; the committed evidence copies are
made with the documented command

    python -m tests.tools.make_reference_renders <out-dir> [pixels-per-mm] [script]

(from the root of the working copy; 2 pixels per millimetre for the
committed evidence copies, 3 for a working look; the script is ``cyrillic``,
``latin`` or ``both``).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from travelbook.publishing import capacity, library

MM_PER_PT = capacity.MM_PER_PT
PAGE_W_MM, PAGE_H_MM = library.PAGE_MM
PAPER = "#f6f0e2"  # the v0.3 paper
RULE = "#b79e75"  # the v0.3 rule colour
INK = (40, 40, 40)
SOFT = (150, 148, 140)
FRAME = (196, 192, 182)
FOLD = (120, 60, 40)
FOLD_BAND_MM = 8.0  # the paper between the facing pages of a spread panel

# Sample words per role and script: generic placeholders, measured nowhere,
# wrapped by the real measurer with the real fonts.
SAMPLES: dict[tuple[str, str], str] = {
    ("title", "cyrillic"): "Образец заглавия: сколько строк берёт страница",
    ("title", "latin"): "A sample title: how many lines the page takes",
    ("intro", "cyrillic"): (
        "Образец вводного текста: несколько строк, показывающих размер кегля и перенос "
        "целых слов на ширину этой страницы."
    ),
    ("intro", "latin"): (
        "A sample introduction: a few lines showing the size of the type and the wrapping "
        "of whole words on this page."
    ),
    ("caption", "cyrillic"): "Образец подписи к изображению на этой странице",
    ("caption", "latin"): "A sample caption for a picture on this page",
    ("impression", "cyrillic"): (
        "Образец личного комментария: строка о наборе, ничего не утверждает о путешествии."
    ),
    ("impression", "latin"): (
        "A sample comment: a line about the setting, claiming nothing about any journey."
    ),
    ("sensory", "cyrillic"): "Образец заметки: слова-заполнители, ничего личного.",
    ("sensory", "latin"): "A sample sensory note: filler words, nothing personal.",
    ("quote", "cyrillic"): (
        "«Образец цитаты: дословная фраза из ответов стоит здесь, если она там есть.»"
    ),
    ("quote", "latin"): (
        '"A sample quotation: a verbatim phrase from the answers stands here, if there is one."'
    ),
    ("story", "cyrillic"): (
        "Эти строки — образец набора: они показывают размер кегля, интерлиньяж и перенос "
        "целых слов на ширину этой страницы, и ничего не рассказывают. Ниже — ещё один "
        "абзац того же образца: пустых полос на странице быть не должно, а текст идёт до "
        "нижнего поля и обрывается там, где кончается площадь, отведённая этой странице. "
        "Если образец длиннее, чем страница, следующие строки переносятся на неё же, и "
        "набор продолжается без потерь и без сокращений, сколько бы строк ни потребовалось. "
        "Так читатель видит не придуманную историю, а саму страницу: её поля, её полосы и "
        "то, как ложатся слова."
    ),
    ("story", "latin"): (
        "These lines are a sample of the setting: they show the size of the type, the "
        "leading and the wrapping of whole words across the width of this page, and they "
        "tell no story at all. Below runs another paragraph of the same sample: no blank "
        "band should appear on the page, and the text runs to the bottom margin and stops "
        "where the area given to this page ends. If the sample runs longer than the page, "
        "the following lines wrap onto it, and the setting continues without loss and "
        "without cuts, however many lines it takes. So the reader sees not an invented "
        "story but the page itself: its margins, its bands and the way the words sit."
    ),
    ("speech", "cyrillic"): ("— Образец реплики: дословные слова стоят здесь, если они известны."),
    ("speech", "latin"): (
        '"A sample line of speech: the verbatim words stand here, if they are known."'
    ),
    ("meta", "cyrillic"): ("Место и дата: образец строки, значения приходят из данных поездки"),
    ("meta", "latin"): "Place and date: a sample line; the values come from the trip's data",
    ("pull", "cyrillic"): "Образец крупной фразы: строка редактора, не цитата.",
    ("pull", "latin"): "A sample pull phrase: an editor's line, not a quotation.",
}

ROLE_OF_PAIR = {
    "T01": "title",
    "T10": "title",
    "T02": "intro",
    "T03": "caption",
    "T04": "caption",
    "T05": "impression",
    "T06": "quote",
    "T07": "story",
    "T08": "speech",
    "T09": "meta",
}


def _script_roles(slot) -> tuple[str, ...]:
    """The sample roles a text slot can be set in, by its accepted pairs."""
    roles = []
    for pair_type, pair_role in slot.pairs:
        role = ROLE_OF_PAIR.get(pair_type, pair_role)
        if role not in roles:
            roles.append(role)
    return tuple(roles)


def sample_for(slot, script: str) -> str:
    """The sample words for one text slot, in the named script: the first
    sample role the slot accepts, its own pair roles first (a T10 slot in
    the pull role is set with the pull sample, not the title one)."""
    for _pair_type, pair_role in slot.pairs:
        found = SAMPLES.get((pair_role, script))
        if found is not None:
            return found
    for role in _script_roles(slot):
        found = SAMPLES.get((role, script))
        if found is not None:
            return found
    return SAMPLES[("caption", script)]


def _font(style, scale: int):
    entry = library.styles()[style]
    size = max(6, round(entry.pt * MM_PER_PT * scale))
    path = capacity.font_root() / entry.file
    # the pinned file, or the measurer's refusal: Pillow searches the
    # system's font directories BY FILE NAME when the given path is
    # absent, and would print the sheet in a substitute face (review J6;
    # at PR-08's merge the loads go through core.fonts.pinned_face)
    if not path.is_file():
        raise capacity.FontMissing(entry.file, capacity.font_root())
    return ImageFont.truetype(str(path), size=size, layout_engine=ImageFont.Layout.BASIC)


def _mm(value: float, scale: int) -> float:
    return value * scale


def _draw_sample_text(draw, slot, style, origin, scale: int, script: str) -> int:
    """Set the slot's sample words with the pinned font of its style, wrapped
    by the real measurer. Only the lines the slot holds are drawn; a sample
    that needs more lines than the slot takes is marked as an overflow at
    its last fitting line -- never drawn over a neighbouring slot, the way
    the production renderer would refuse it. Returns the y where the lines
    end (millimetres)."""
    entry = library.styles()[style]
    spec = library.text_spec(slot, style)
    lines = capacity.wrap(spec, sample_for(slot, script))
    holds = capacity.capacity(spec, script=script).lines
    font = _font(style, scale)
    color = entry.color
    left, top = origin
    x = left + _mm(slot.rect.x, scale)
    y = top + _mm(slot.rect.y, scale)
    for line in lines[:holds]:
        draw.text((x, y), line, fill=color, font=font)
        y += _mm(entry.leading * MM_PER_PT, scale)
    if len(lines) > holds:
        # beside the last fitting line, never over it (review L7)
        last_y = y - _mm(entry.leading * MM_PER_PT, scale)
        last_x = x + font.getlength(lines[holds - 1] if holds else "") + 4 * scale
        draw.text(
            (last_x, last_y),
            f"+{len(lines) - holds} lines overflow",
            fill=(170, 60, 40),
            font=_font("small", scale),
        )
    return (y - top) / scale


def _draw_empty_frame(draw, slot, origin, scale: int, script: str) -> None:
    """An honest empty frame for a raster or vector slot: no image, no
    placeholder photo -- the accepted types, the fit and the print target,
    in words."""
    left, top = origin
    x, y = left + _mm(slot.rect.x, scale), top + _mm(slot.rect.y, scale)
    w, h = _mm(slot.rect.w, scale), _mm(slot.rect.h, scale)
    draw.rectangle([x, y, x + w, y + h], outline=FRAME, width=max(1, scale))
    kinds = "vector" if slot.is_vector else "photo"
    details = " ".join(pair_type for pair_type, _ in slot.pairs)
    mode = f"fit={slot.fit}" if slot.fit else kinds
    note = "no image in preview" if script == "latin" else "без фото в превью"
    font = _font("small", scale)
    draw.text((x + 3 * scale, y + 2 * scale), f"{mode}: {details}", fill=SOFT, font=font)
    draw.text((x + 3 * scale, y + 2 * scale + _mm(4, scale)), note, fill=SOFT, font=font)


def _draw_label(draw, slot, origin, scale: int, script: str) -> None:
    """The words a template owns: the label of a generated scene, drawn on
    the slot's rect in the script's language, the way PR-28 will draw it."""
    entry = library.styles()[slot.style]
    font = _font(slot.style, scale)
    left, top = origin
    x = left + _mm(slot.rect.x, scale)
    y = top + _mm(slot.rect.y, scale)
    key = "ru" if script == "cyrillic" else "en"
    draw.text((x, y), slot.label[key], fill=entry.color, font=font)


def _draw_page(
    draw, template, page_index: int, variant_id: str, origin, scale: int, script: str
) -> None:
    """One physical page of one choice, at ``origin``, in millimetres times
    ``scale``."""
    left, top = origin
    draw.rectangle(
        [left, top, left + _mm(PAGE_W_MM, scale), top + _mm(PAGE_H_MM, scale)],
        fill=PAPER,
        outline=(90, 88, 84),
        width=max(1, scale),
    )
    box = template.content_box
    draw.rectangle(
        [
            left + _mm(box[0], scale),
            top + _mm(box[1], scale),
            left + _mm(box[2], scale),
            top + _mm(box[3], scale),
        ],
        outline=(205, 200, 188),
        width=1,
    )
    # the running head and folio zones: annotations for PR-28, never slots
    small = _font("small", scale)
    section = template.section.token if template.section else "book"
    draw.text(
        (left + _mm(box[0], scale), top + _mm(4, scale)),
        f"running head: {section}",
        fill=SOFT,
        font=small,
    )
    draw.text(
        (left + _mm(box[2], scale) - 10 * scale, top + _mm(box[3], scale) + 2 * scale),
        "folio",
        fill=SOFT,
        font=small,
    )
    page = template.page(page_index)
    for decoration in page.decorations:
        rect = decoration.rect
        if decoration.decor_type is not None:
            # a decor slot: the zone a catalogue decoration stands for
            # (review G5); the matcher of PR-26 fills it, never content
            draw.rectangle(
                [
                    left + _mm(rect.x, scale),
                    top + _mm(rect.y, scale),
                    left + _mm(rect.right, scale),
                    top + _mm(rect.bottom, scale),
                ],
                outline=RULE,
                width=max(1, round(scale * 0.6)),
            )
            draw.text(
                (left + _mm(rect.x, scale) + 2 * scale, top + _mm(rect.y, scale) + scale),
                decoration.decor_type,
                fill=RULE,
                font=_font("small", scale),
            )
        else:
            draw.line(
                [
                    left + _mm(rect.x, scale),
                    top + _mm(rect.y, scale),
                    left + _mm(rect.right, scale),
                    top + _mm(rect.bottom, scale),
                ],
                fill=RULE,
                width=max(1, round(scale * 0.6)),
            )
    chosen = template.variant_slots(variant_id, page_index)
    for slot in page.slots:
        if variant_id != library.DEFAULT_VARIANT and slot not in chosen:
            continue
        if slot.label is not None:
            _draw_label(draw, slot, origin, scale, script)
        elif slot.is_text:
            _draw_sample_text(draw, slot, slot.style, origin, scale, script)
        else:
            _draw_empty_frame(draw, slot, origin, scale, script)


def panel_size(template, scale: int) -> tuple[float, float]:
    """The pixel size of one choice's panel: its pages side by side, the
    fold band between the pages of a spread."""
    width = _mm(PAGE_W_MM * template.page_count, scale)
    if template.page_count > 1:
        width += _mm(FOLD_BAND_MM, scale)
    return width, 6 * scale + _mm(PAGE_H_MM, scale)


def draw_panel(
    image, template, variant_id: str, origin, scale: int, script: str
) -> tuple[float, float]:
    """One choice: the pages side by side, the fold marked on a spread;
    returns the panel's width and height in pixels."""
    draw = ImageDraw.Draw(image)
    left, top = origin
    width, height = panel_size(template, scale)
    caption = f"{template.id} - {variant_id} - {script} (sample words, preview)"
    draw.text((left, top), caption, fill=INK, font=_font("small", scale * 2))
    page_top = top + 6 * scale
    page_height = _mm(PAGE_H_MM, scale)
    x = left
    for page_index in range(template.page_count):
        _draw_page(draw, template, page_index, variant_id, (x, page_top), scale, script)
        x += _mm(PAGE_W_MM, scale)
        if page_index + 1 < template.page_count:
            fold_x = x + _mm(FOLD_BAND_MM, scale) / 2
            draw.line(
                [fold_x, page_top, fold_x, page_top + page_height], fill=FOLD, width=max(1, scale)
            )
            draw.text(
                (x, page_top + page_height / 2), "fold", fill=FOLD, font=_font("small", scale * 2)
            )
            x += _mm(FOLD_BAND_MM, scale)
    return width, height


def _rows(panels, scale: int) -> list[list]:
    """The panels of one sheet, wrapped into rows that fit four pages
    across."""
    rows: list[list] = []
    current: list = []
    width = 0.0
    limit = _mm(PAGE_W_MM * 4, scale)
    for template, variant_id in panels:
        panel_width, _height = panel_size(template, scale)
        if current and width + panel_width > limit:
            rows.append(current)
            current = []
            width = 0.0
        current.append((template, variant_id))
        width += panel_width + 10.0
    if current:
        rows.append(current)
    return rows


def family_panels() -> dict[str, list]:
    """The panels the sheets draw, by family: every declared choice of
    every template (J8 10 -- the count of the drawn panels is asked of the
    tool's own enumeration, never recomputed beside it)."""
    families: dict[str, list] = {}
    for template in library.templates().values():
        for variant_id in template.variant_ids():
            families.setdefault(template.family, []).append((template, variant_id))
    return families


def draw_sheets(out_dir: Path, script: str = "cyrillic", scale: int = 2) -> dict[str, Path]:
    """One preview sheet per family into ``out_dir``, every usable choice of
    the family on it; returns ``family -> path``."""
    families = family_panels()
    made = {}
    for family, panels in sorted(families.items()):
        rows = _rows(panels, scale)
        width = max(
            sum(panel_size(template, scale)[0] + 10.0 for template, _variant in row) for row in rows
        )
        header_px = 10 * scale  # the header band, clear of the first panel (review L7)
        height = header_px + sum(
            max(panel_size(template, scale)[1] for template, _variant in row) + 10.0 for row in rows
        )
        sheet = Image.new("RGB", (int(width), int(height)), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        draw.text(
            (10, 2),
            f"family {family} / {script}: {len(panels)} choices -- "
            "development preview, not the production renderer",
            fill=INK,
            font=_font("small", scale * 2),
        )
        y = float(header_px)
        for row in rows:
            x = 10.0
            tallest = 0.0
            for template, variant_id in row:
                panel_w, panel_h = draw_panel(sheet, template, variant_id, (x, y), scale, script)
                x += panel_w + 10.0
                tallest = max(tallest, panel_h)
            y += tallest + 10.0
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{family}-{script}.png"
        sheet.save(path, format="PNG")
        made[family] = path
    return made
