# PR-21 — Information graphics I01–I09 and decor D01–D08: evidence

Branch `tb/pr-21-info-graphics` (lane U), base `d9098a5`. Implemented, two
independent review rounds, both rounds' findings fixed with regression
tests. Not pushed; the pull request, CI and squash merge are the Lead's.

## What is on the branch

- `travelbook/artwork/graphics/` — one renderer per family (I01–I09, V11),
  the fixed icon vocabulary, the measured palette, the exact number
  formatter, the SVG writer (whitelist elements and attributes, escaped
  text, caller-supplied id prefix, embedded PNG only).
- `travelbook/artwork/decor/` — the eight template-owned decorations, the
  placement gate (fixed z-order, clip rule, template id, the stamp's word),
  the paper-grain tile at the print scale.
- Typed `Refusal` codes for everything the package will not draw; text
  boxes, `min_font_mm` and `overflow` on every `Graphic` for PR-27/28.
- Contract gaps and product rulings: `docs/decisions.md` ADR-0050.

## Commits

First round (review v1 fixes): `70736b4` typed refusals, `f80f737` strict
test reader, `75d84c7` text boxes and the fit refusal, `22ced51` format and
the ADR number, `e5c5bfb` map labels and chart bars, `57fa639` decor
contract and D05, `2accfbd` the self-edge refusal.
Second round (review v2 fixes): `9addec2` map labels belong to their own
edge, `8ce1f46` the stamp draws its template's word, `bd31982` caller-
supplied id prefix, `bfd80a1` fit checks at the 0.70 em bound, `899c680`
process numbers by step pitch, and the closing commit of the records.

## Commands and results (development machine, Windows, Git Bash)

- `bash lanes/t.sh U -q` — the full suite: 1109 passed, 10 skipped,
  184 subtests passed, exit 0 (before the second round's last commit).
- `bash lanes/t.sh U tests/test_graphics.py tests/test_decor.py
  tests/test_graphics_samples.py tests/test_artwork.py
  tests/test_architecture.py -q` — 232 passed, exit 0.
- `ruff check .` — exit 0. `ruff format --check .` — exit 0.
- `manage.py makemigrations --check --dry-run` — exit 0.
- `python -I tools/test_check_engineering_kit.py` and
  `python -I tools/check_engineering_kit.py .` — exit 0.

## Visual evidence (AC16)

`tests/test_graphics_samples.py` renders every family and all eight
decorations into `var/samples/` (git-ignored): one SVG, one PDF (svglib +
reportlab, the lock's own) and one PNG (pypdfium2) each. The pinned Lato and
Noto Serif of ADR-0004 are registered from `TRAVELBOOK_FONT_ROOT` when the
variable is set, so bold is really bold; the machine falls back to system
fonts without it. Whether the stamp reads as an official mark is a human
visual check (G4): `var/samples/d05-stamp.png`.

## Left open

Recorded in ADR-0050 §6 and §9: the contract's missing fields (per-item
unit of I07/I09, period of I04/I09, the stamp's inscription, D04's mask
geometry), the payload `unit` compared with nothing, D07's tile repetition
for PR-28 to measure, D02's placement rule for PR-27, the I03 draft question
passed to PR-10's review, and `Slot`'s style token for PR-28.
