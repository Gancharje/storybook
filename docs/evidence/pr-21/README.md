# PR-21 — Information graphics I01–I09 and decor D01–D08: evidence

Branch `tb/pr-21-info-graphics` (lane U), base `d9098a5`. Implemented, seven
independent review rounds, every finding fixed with regression tests. The
branch is pushed after this report; the pull request, CI and the squash merge
follow.

## What is on the branch

- `travelbook/artwork/graphics/` — one renderer per family (I01–I09, V11),
  the fixed icon vocabulary, the measured palette, the exact number
  formatter, the SVG writer (whitelist elements and attributes, escaped
  text, validated caller-supplied id prefix, embedded PNG only).
- `travelbook/artwork/graphics/measure.py` — the width of every string is
  the measured advance in the pinned Lato through ReportLab's own metrics
  (`pdfmetrics.stringWidth`, the engine the PDF is drawn with), scaled by
  the size with a safety margin of 2 %; ReportLab measures and draws
  without kerning by default, so what is measured is what is drawn
  (kerning recorded for PR-28). Without the font files the per-character
  bound `LETTER_MAX = 0.76 em` (ADR-0004 measurement, the fallback) is
  used. A character the face does not carry and a corrupt font file are
  typed refusals; a system check (`artwork.E001`) errors under the
  production settings when the measure cannot be had.
- `travelbook/artwork/decor/` — the eight template-owned decorations, the
  placement gate (fixed z-order, clip rule, template id, the stamp's word,
  the page's id prefix), the paper-grain tile at the print scale; the
  stamp's word steps down until its box lies inside the outline.
- Typed `Refusal` codes for everything the package will not draw; text
  boxes, `min_font_mm` and `overflow` on every `Graphic` for PR-27/28.
- Contract gaps, product rulings and the slot minima for PR-27:
  `docs/decisions.md` ADR-0050.

## Commits

First round (review v1): `70736b4`, `f80f737`, `75d84c7`, `22ced51`,
`e5c5bfb`, `57fa639`, `2accfbd`. Second round (review v2 and the follow-up):
`9addec2`, `8ce1f46`, `bd31982`, `bfd80a1`, `899c680`, `c867e4d`, `b959869`.
Third round (review v4): `4d242ff`, `003a7ba`, `f194852`, `f6f27c3`,
`c040f13`. Fifth review, sixth round (rulings U1–U6): `ca63644`, `1a1df5c`,
`64aef14`, `c71e673`, `7434f15`. Sixth review, seventh round (rulings
W1–W7): `acd0ea8` (the widths measured as the PDF draws them; the CI test
job fetches the fonts), `cd133a4` (uncovered characters refused by name),
`9541d67` (the map refusal tests name their own reasons), `85a0513` (the
stamp's word steps down inside the outline), `16af93e` (records). Seventh
review, eighth round (rulings H1–H6): `643dba5` (the measure holds its own
fonts; the stamp draws by the bound without them), and the records commit
at the head.

## Commands and results (development machine, Windows, Git Bash)

The full suite is not run on this computer (rule amended 2026-12-08 22:10):
the Lead pushes the head and the six CI jobs run it on GitHub's runner; the
workflow's `test` job fetches the pinned fonts before the tests, so the
measure runs there too. CI was green with the font fetch step on the
sixth-round head (run 48140074064); the seventh-round head runs the same
jobs.

Local runs at the records head, one pytest process at a time:

- `bash lanes/t.sh U tests/test_measure.py tests/test_graphics.py
  tests/test_decor.py tests/test_graphics_samples.py
  tests/test_svg_reader.py tests/test_artwork.py
  tests/test_architecture.py -q` — 273 passed, exit 0. The PNG claim
  below holds with the pinned fonts: set
  `TRAVELBOOK_FONT_ROOT=<repo>/.fonts` (the settings' default is the
  repository's `.fonts`, where this lane's fonts live), or the text
  renders by the fallback bound and the samples skip.
- The reviewers' probes: `var/test_pr21_probe.py` — 5 passed, exit 0;
  `var/test_pr21_probe5.py` — 3 passed, exit 0; `var/test_pr21_probe6.py`
  — 5 passed, exit 0 (scratch files, git-ignored, never committed;
  probe6's source references corrected to the `claim:` form so the tests
  reach the renderer).
- `ruff check .` — exit 0. `ruff format --check .` — exit 0.
- `manage.py makemigrations --check --dry-run` — exit 0.
- `python -I tools/test_check_engineering_kit.py` and
  `python -I tools/check_engineering_kit.py .` — exit 0.

## Visual evidence (AC16)

`tests/test_graphics_samples.py` renders every family and all eight
decorations into `var/samples/` (git-ignored): one SVG, one PDF (svglib +
reportlab, the lock's own) and one PNG (pypdfium2) each. The PNGs are drawn
in the pinned fonts of ADR-0004 from `lanes/U/.fonts` — the Lato regular and
bold files for the style's sans families and the Noto Serif files for the
serif family — so bold text is really bold and the serif fallback is real
Noto Serif; the SVGs always carry the family names as text and never embed
or fetch a font. The stamp sample (`d05-stamp.png`) shows the template's
word inside one slightly irregular, tilted outline; whether it reads as an
official mark is a human visual check (G4).

## Left open

Recorded in ADR-0050 §6, §7 and §9: the contract's missing fields (per-item
unit of I07/I09, period of I04/I09, the stamp's inscription, D04's mask
geometry), the payload `unit` compared with nothing, D07's tile repetition
for PR-28 to measure, the D02/D04/D05 placement rules for PR-27, the slot
minima per family for PR-27 (re-measured with the real widths), kerning
off by default in measure and draw (PR-28 decides), a fallback face or a
refusal for uncovered characters (W2 refuses; PR-28 decides), the I03 draft
question passed to PR-10's review, and `Slot`'s style token for PR-28.
