# PR-21 — Information graphics I01–I09 and decor D01–D08: evidence

Branch `tb/pr-21-info-graphics` (lane U), base `d9098a5`. Implemented, three
independent review rounds, every finding fixed with regression tests. The
branch is pushed after this report; the pull request, CI and the squash merge
follow.

## What is on the branch

- `travelbook/artwork/graphics/` — one renderer per family (I01–I09, V11),
  the fixed icon vocabulary, the measured palette, the exact number
  formatter, the SVG writer (whitelist elements and attributes, escaped
  text, validated caller-supplied id prefix, embedded PNG only).
- `travelbook/artwork/decor/` — the eight template-owned decorations, the
  placement gate (fixed z-order, clip rule, template id, the stamp's word,
  the page's id prefix), the paper-grain tile at the print scale.
- Typed `Refusal` codes for everything the package will not draw; text
  boxes, `min_font_mm` and `overflow` on every `Graphic` for PR-27/28; the
  fit bound `LETTER_MAX = 0.76 em`, measured in the pinned Lato (ADR-0004)
  over the Cyrillic and Latin letters and the digits in both weights
  (PR-28 measures real glyphs per label).
- Contract gaps, product rulings and the slot minima for PR-27:
  `docs/decisions.md` ADR-0050.

## Commits (the head carries the third round)

First round (review v1): `70736b4`, `f80f737`, `75d84c7`, `22ced51`,
`e5c5bfb`, `57fa639`, `2accfbd`. Second round (review v2 and the follow-up):
`9addec2`, `8ce1f46`, `bd31982`, `bfd80a1`, `899c680`, `c867e4d`, `b959869`.
Third round (review v4): `4d242ff` (a map label's walk stops at the next
occupied band), `003a7ba` (a label that cannot fit its box is never drawn),
`f194852` (the page names each placement's ids; the prefix is validated),
`f6f27c3` (the fit bound measured in the pinned Lato), `c040f13` (records at
the head of that round). Fifth review, sixth round (rulings U1–U6):
`ca63644` (the text widths measured in the pinned Lato; no step-down; the
CI test job fetches the fonts), `1a1df5c` (the stamp test compares with the
outline), `64aef14` (sample slots are contract shapes), `c71e673` (the
relation refusals have their tests; a two-line cell keeps to its row), and
the records commit at the head. The full suite runs in CI at the pushed
head.

## Commands and results (development machine, Windows, Git Bash)

The full suite is not run on this computer (rule amended 2026-12-08 22:10):
the Lead pushes the head and the six CI jobs run it on GitHub's runner; the
workflow's `test` job fetches the pinned fonts before the tests, so the
measurement test pins `LETTER_MAX` there as well.

Local runs at the records head, one pytest process at a time:

- `bash lanes/t.sh U tests/test_graphics.py tests/test_decor.py
  tests/test_graphics_samples.py tests/test_svg_reader.py
  tests/test_artwork.py tests/test_architecture.py -q` — 257 passed, exit 0.
- The reviewers' probes: `var/test_pr21_probe.py` — 5 passed, exit 0;
  `var/test_pr21_probe5.py` — 3 passed, exit 0 (scratch files, git-ignored,
  never committed).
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
or fetch a font. Whether the stamp reads as an official mark is a human
visual check (G4): `var/samples/d05-stamp.png` (the template's word inside
one slightly irregular, tilted outline; the sample's word is not a place
name with a date).

## Left open

Recorded in ADR-0050 §6 and §9: the contract's missing fields (per-item
unit of I07/I09, period of I04/I09, the stamp's inscription, D04's mask
geometry), the payload `unit` compared with nothing, D07's tile repetition
for PR-28 to measure, the D02/D04/D05 placement rules for PR-27, the slot
minima per family for PR-27, runs of nothing but wide capitals passing the
per-character bound until PR-28 measures real glyphs, the I03 draft question
passed to PR-10's review, and `Slot`'s style token for PR-28.
