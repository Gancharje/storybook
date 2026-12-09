# PR-21 — Information graphics I01–I09 and decor D01–D08: evidence

Branch `tb/pr-21-info-graphics` (lane U), base `d9098a5`. Implemented, eight
independent review rounds, every finding fixed with regression tests. The
branch is pushed after this report; the pull request, CI and the squash merge
follow.

## What is on the branch

- `travelbook/artwork/graphics/` — one renderer per family (I01–I09, V11),
  the fixed icon vocabulary, the measured palette, the exact number
  formatter, the SVG writer (whitelist elements and attributes, escaped
  text, validated caller-supplied id prefix, embedded PNG only).
- `travelbook/artwork/graphics/measure.py` — the width of every string is
  the measured advance in the pinned Lato, read through the measure's own
  ReportLab `TTFont` objects (`face.stringWidth`, the engine the PDF is
  drawn with), scaled by the size with a safety margin of 2 %; the
  measure never touches ReportLab's process-wide registry, so a stolen
  name cannot change a width, and the font root resolves absolute.
  ReportLab measures and draws without kerning by default, so what is
  measured is what is drawn (kerning recorded for PR-28). Without the
  font files the per-character bound `LETTER_MAX = 0.76 em` (ADR-0004
  measurement, the fallback) is used. A character the face does not
  carry and a corrupt font file are typed refusals; a system check
  (`artwork.E001`) errors under the production settings when the measure
  cannot be had.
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
fonts; the stamp draws by the bound without them), `55f7231` (the
production check measures both faces; the samples draw pinned type only),
`2e83f7e` (records). Eighth review, ninth round (rulings H7–H12): `6e1ffad`
(the test registries are restored; the samples assert the face behind each
name against a fresh `TTFont`), `619fc1c` (the samples run on all the
pinned families, never a partial set), `69c98c5` (the with-fonts tests
skip with a named reason), `4940b44` (the bold face proven against a
fresh font; the check run through the checks registry), `cf4074c` (the map
refusals named by measurement; the ADR figures measured), `ccf9aba` (the
font root resolves absolute; the fit-check test named for its proof), and
the records commit at the head.

## Commands and results (development machine, Windows, Git Bash)

The full suite is not run on this computer (rule amended 2026-12-08 22:10):
the Lead pushes the head and the six CI jobs run it on GitHub's runner; the
workflow's `test` job fetches the pinned fonts before the tests, so the
measure runs there too. CI was green with the font fetch step on the
eighth-round head `2e83f7e` (run 48218345204); the ninth-round head runs
the same jobs after the Lead's push.

Local runs at the records head, one pytest process at a time:

- `bash lanes/t.sh U tests/test_measure.py tests/test_graphics.py
  tests/test_decor.py tests/test_graphics_samples.py
  tests/test_svg_reader.py tests/test_artwork.py
  tests/test_architecture.py -q` — 275 passed, exit 0, with
  `TRAVELBOOK_FONT_ROOT` set to the repository's `.fonts` (the settings'
  default is the same directory, where this lane's fonts live); without
  the fonts the with-fonts tests and the samples skip with a named
  reason and the text renders by the fallback bound.
- The reviewers' probes: `var/test_pr21_probe.py` — 5 passed, exit 0;
  `var/test_pr21_probe5.py` — 3 passed, exit 0; `var/test_pr21_probe6.py`
  — 5 passed, exit 0; `var/test_pr21_probe8.py` — 3 passed, exit 0 (the
  eighth-round probe behind the ADR's measured figures of §9 (f) and (g);
  scratch files, git-ignored, never committed; probe6's source references
  corrected to the `claim:` form so the tests reach the renderer).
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
serif family — and the fixture asserts, after registering, that the face
behind each style name is the pinned file (against a fresh `TTFont`), so
"bold text is really bold" is proven, not assumed: the six PNGs that draw
bold text (`i01-rating-scale`, `i04-number`, `i07-chart`, `i08-process`,
`i09-comparison`, `d05-stamp`) were regenerated in the ninth round after
the registry-leak fix, the other thirteen byte-identical. The SVGs always
carry the family names as text and never embed or fetch a font. The stamp
sample (`d05-stamp.png`) shows the template's word in bold sans-serif
inside one slightly irregular, tilted outline; whether it reads as an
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
