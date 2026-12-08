# PR-25 — Template coverage expansion: stories and book pages

Branch `tb/pr-25-template-coverage` (lane W25), on top of the fixed
PR-23 and PR-24 (base `d6201cf`). The decision record is ADR-0056 in
`docs/decisions.md`.

## What is here

- Eleven template documents under `travelbook/publishing/templates/`
  (schema version "2", style version "1", no schema or loader change):
  S07 (story continuation: `plain`, `with_quote`, `with_speech`,
  `with_character`), S08 (the two-page story spread: `context_photo`
  or `scene`), I02P (number/chart/comparison in one 1:1 band), I03P
  (`palette`, `callout`, `process`), M01 (schematic map with notes;
  `no_map` carries the textual place names), D01P (artifact and photo;
  `photos_only`), P01 opening (`full`/`simple`), P02 closing
  (`with_quote`/`phrase_only`), P03 service (`colophon`/`imprint`),
  P04 padding (`padding`/`note`) and P05 (the facing-page panorama:
  `with_meta`/`plain`; one V07 across the fold as two same-subject
  halves, each page stopping at the shared margin).
- `tests/test_templates_book_pages.py`: the coverage rule (all 31 content
  types reach a slot; the eight D-types are template-owned; every
  optional type gate and slot; a choice whose slot only art can fill has
  a sibling choice without art), the acceptance cases (long text, portrait
  photo, no photo, two stories only on S06, spread counts two, the
  padding choice selects nothing), the measured slots (named texts in
  Cyrillic and Latin), the four-line title proof, and the page design QA
  (blank bands, decorations, honest cover crops, contract aspects, the
  clear fold).
- `tests/test_templates_library.py` and `tests/test_templates_topics.py`
  adapted to the larger library, not weakened: the golden pins stay
  asserted of the ten; the library-wide tables (rectangles, rules, pairs,
  bindings) learn the new documents, both pages of a spread included; the
  count is 48 distinct usable layouts (10 + 15 + 23; the empty padding
  choice of P04 is not a layout); the signature and the subset rule now
  read every page of a choice.
- The development-only preview harness `tests/tools/reference_render.py`
  with the documented command `python -m tests.tools.make_reference_renders
  <dir> [pixels-per-mm] [script]`, and the coverage report tool
  `tests/tools/coverage_report.py`
  (`python -m tests.tools.coverage_report`). The box-level
  `tests/tools/contact_sheet.py` draws both pages of a spread since this
  PR.

## Coverage report

`coverage-report.txt` in this directory is the tool's output: one line per
component type -- the pages and slots that take it, under which gate. All
31 content types reach a slot. The eight D01-D08 decorations are
template-owned drawings; the loader refuses them as content pairs, and
their kind vocabulary and placements are authored in PR-26. Gates are
declared variants: T02 (M01 `no_map`, P01 `simple`, P03 `imprint`, P04
`padding`, V01 `no_caption`), T09 (A07 `no_meta`, P01 `simple`, P03
`colophon`, P05 `plain`), V05 (S07 omits in `plain`, `with_quote`,
`with_speech`), V06 (A08 `no_header`), V11 (M01 `no_map`), V12 (D01P
`photos_only`), I06 (I03P omits in `callout`, `process`). The art-gated
types V02/V03/V04 share the collection and detail cells with the photo
types (the planner fills them from the photo -- the contract's fallback);
V08 (S03 golden, and S08 `scene` beside `context_photo`), V09 (S05 golden,
its text fallback T07 on the story pages) and V05 are gated as above.

## Evidence: contact sheets and previews

- The box-level sheets of every family (`<family>.png`): boxes and labels
  only, as PR-24's; spreads drawn on both pages.
- The reference render previews (`<family>-<script>.png`, Cyrillic and
  Latin): sample words set with the pinned fonts and wrapped by the real
  measurer; honest empty frames for image and vector slots -- never a
  placeholder photo; a slot draws only the lines it holds and marks an
  overflow; the running head, folio and fold are annotated.

Command (from the repository root, fonts at `lanes/W25/.fonts`):

    python -m tests.tools.make_contact_sheets docs/evidence/pr-25 2
    python -m tests.tools.make_reference_renders docs/evidence/pr-25 2 both
    python -m tests.tools.coverage_report > docs/evidence/pr-25/coverage-report.txt

What the page-by-page review of the previews saw: every choice of the
content families tiles its page with no blank band (S07's continuation
runs to the bottom margin in all four variants); the S08 spread carries
title and story on the verso and the labelled image on the recto, the
label riding the lower edge of the image as the golden S03 does; the P05
halves face each other across the marked fold with the meta line only in
`with_meta`; the P-pages are sparse by design (a title page, a closing
phrase, a colophon, a padding page with its rule). The proofs are
preview-only: PR-28 repeats every proof through the production renderer,
and nothing here claims print readiness (no POD claim, no bleed or
printer profile).

## Dependencies

`docs/dependencies.md` already carries the PR-25 row ("25 Stories, book
pages | 23 | 24 | 24 | -"); nothing was added to it. No new runtime or
dev dependency: the harness uses Pillow and the settings the
application already pins.

## Commands and results

From the working copy, fonts at `lanes/W25/.fonts` (no environment
override), one pytest process at a time:

- `bash lanes/t.sh W25 tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_book_pages.py
  tests/test_templates_contact_sheet.py
  tests/test_templates_reference_render.py -q` — 354 passed, exit 0.
- `bash lanes/t.sh W25 tests/test_architecture.py tests/test_contracts.py
  -q` — 170 passed, exit 0.
- `python -m ruff check .` — exit 0 ("All checks passed!").
- `python -m ruff format --check .` — exit 0 (236 files already formatted).
- `DATABASE_URL=…lane_w25 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0.
- `python -I tools/test_check_engineering_kit.py` — 35 tests OK, exit 0.
- `python -I tools/check_engineering_kit.py .` — PASS (366 files
  hygiene-scanned, with the PNGs and the coverage report of this directory
  present).
- The full suite is not run locally: it is the Lead's, in CI, on the head
  the Lead pushes (the rule change of 2026-12-08 22:10). A full-suite run
  of this lane started before the amendment was stopped by the lane
  itself; its partial output is not counted.

## Left open (recorded in ADR-0056)

The decor pass of PR-26 (the D01-D08 vocabulary and placements); the
matcher of PR-26/PR-27, which weighs photo count, aspect and providers
and owns the real reachability decision (including whether a required
T06 quote must find its slot in every book); the kinds of P03/P04 await
the plan contract's word (P03 declares `closing`, P04 declares
`topic`+`episode` until then); every visual proof through the production
renderer is PR-28.
