# PR-25 — Template coverage expansion: stories and book pages

Branch `tb/pr-25-template-coverage` (lane W25), on top of the fixed
PR-23 and PR-24 (base `d6201cf`). The decision record is ADR-0056 in
`docs/decisions.md`, amended after each independent review: rulings
G1–G9 (the first), J1–J8 (the second), K1–K7 and MG1–MG3 (the third,
with the merge of PR-24) and N1–N10 (the fourth); P1–P8 of the sixth
round close the fifth review (records and tests only).

## What is here

- Eleven template documents under `travelbook/publishing/templates/`
  (schema version "2", style version "1"):
  - S07, the story continuation: `plain`, `with_quote` (a T06 band sized
    for the contract's full 1–5 lines), `with_speech` (T08),
    `with_character` (V05; the art gate);
  - S08, the two-page story spread: verso title and story, recto
    `context_photo` (V01; its caption sits on paper below it, as S02's
    does) or `scene` (V08 with the template's own label riding it, the
    golden S03 pattern);
  - I02P (I04, I07 and I09 in one 1:1 band): `chart_note` / `chart_meta`;
  - I03P: `palette` (I06), `callout` (I05 anchored on its photo, beneath
    no text), `process` (I08 at the contract's 1:2 shape);
  - M01: `with_notes`, `map_only`, `places_only` — the map prints
    without notes, and the page without a map carries the textual place
    names; `places` takes T09, the contract's type for a confirmed place,
    with T02 recorded as the fallback for an unknown geography;
  - D01P: `with_artifact`, `artifact_meta`, `photos_only`, `photos_meta`
    — the artifact prints without notes;
  - P01 opening (`full`/`simple`), P02 closing
    (`with_quote`/`phrase_only`), P03 service (`colophon`/`imprint`),
    P04 padding (`padding`/`note`) — the service and padding families
    declare NO unit kind, and the loader refuses one there;
  - P05, the facing-page panorama: ONE component seen through TWO
    authored windows (`windows`), and a second choice showing the whole
    source with the centre in the fold (`whole`), for assets with no
    protected subject near the centre — the matcher of PR-26 chooses
    (integration); originals of at least 3921×1276 px for `windows` and
    3590×1276 px for `whole` — the exact minima are 3921.26 and 3590.55 px
    wide at 300 ppi, the integers rounded — are PR-28's.
- Schema v2 gains, for a slot, `source_window` (fractions 0..1) and
  `same_asset_as`, and for a decoration `decor_type` (D01..D08). The
  loader refuses a window outside the source, overlapping windows of one
  asset, a dangling `same_asset_as`, and a ranged type on a window whose
  implied whole-source aspect leaves the contract range — with no
  exemption by id.
- The gutter-safe derivation: the source spans both content widths plus
  the two inner margins the binding eats — 152 + 14 + 14 + 152 = 332 mm —
  so each page's window is 152/332 of it wide and the 28/332 strip in the
  middle is shown nowhere.
- All eight decoration types carry an authored decor slot (a drawing the
  template owns, named by its catalogue type; PR-26 fills it
  deterministically, never from the person's content): D01 arrow (S07),
  D02 dots (P05), D03 frame (S08 — the ONE decoration drawn AROUND
  content: ONE slot with the box [18.8, 62.8, 161.2, 217.2], the story
  keeping 3.2 mm from every edge), D04
  medallion (P02), D05 stamp (P03), D06 ribbon (P04), D07 texture (P01),
  D08 the rules of the authored pages (boxes of 4 mm, centred on their
  centre lines, since the fourth round's K1). A decoration prints where its
  template prints (the contract rates every decoration "шаблон"), so the
  stamp (D05), the texture (D07) and the rules of the closing (P02) and
  service (P03) pages print in EVERY book; the genuinely optional
  placements are the ribbon of the padding page and the panorama's
  dotted line.
- The note slots of M01, D01P, I02P and I03P accept T02 as PR-24's lede
  slots do, and each of the four templates carries a choice without a
  note: a book without interview answers still carries its map, its place
  names and its artifact.
- The library holds 52 distinct usable layouts (10 golden + 15 of PR-24 +
  27 of PR-25); six of them are one-slot pages (S07 `plain`, P01
  `simple`, P02 `phrase_only`, P03 `colophon` and `imprint`, P04 `note`),
  and the specification's target of 24 holds without them (46).
- The four-line title (ruling R1): A08 `title_high` and P01 `title_big`
  hold T10's four lines; the proof is measured in both scripts.

## Coverage report

`coverage-report.txt` is the output of the production module
`travelbook/publishing/slot_coverage` (one line per type: status,
pages/slots, gates, note); `python -m tests.tools.slot_coverage` prints
it, and tests compare the production report with this file line by line,
so neither drifts. All 31 content types reach a slot; the eight D-types
carry the placements above. Gates are declared variants that omit a type:
T02 (M01 `map_only`, P01 `simple`, V01 `no_caption`, and the note-free
choices), T09 (A07 `no_meta`, P01 `simple`, P03 `colophon`, D01P
`with_artifact`/`photos_only`, I02P `chart_note`, M01 `with_notes`), V05
(S07 omits in `plain`, `with_quote`, `with_speech`), V06 (A08
`no_header`), V11 (M01 `places_only`), V12 (D01P `photos_only`,
`photos_meta`), I06 (I03P omits in `callout`, `process`), V08 (S08
`context_photo`), T06 (P02 `phrase_only`, S07's other choices), T08
(S07's other choices). The art-gated cutout and generated cells that
also take the photo types carry the contract's photo fallback as their
gate; V09's fallbacks are V08 and T07.

## Evidence: contact sheets and previews

- The box-level sheets of every family (`<family>.png`): boxes and
  labels only, as PR-24's; spreads drawn on both pages; decor slots
  drawn as labelled zones.
- The reference render previews (`<family>-<script>.png`, Cyrillic and
  Latin): sample words set with the pinned fonts and wrapped by the real
  measurer; honest empty frames for image and vector slots — never a
  placeholder photo; a slot draws only the lines it holds and marks an
  overflow beside its last line; the running head, folio and fold are
  annotated. The samples are about the sheet itself — no first-person
  narrative, no date or place stated as a fact, no print claim.

Commands (from the repository root, fonts at `lanes/W25/.fonts`):

    python -m tests.tools.make_contact_sheets docs/evidence/pr-25 2
    python -m tests.tools.make_reference_renders docs/evidence/pr-25 2 both
    python -m tests.tools.slot_coverage > docs/evidence/pr-25/coverage-report.txt

Made with the pinned font files of ADR-0004 (`lato/Lato-Regular.ttf`,
`noto/NotoSerif-Regular.ttf`, `noto/NotoSerif-Italic.ttf` — pinned
upstream commits, checksums in `docs/image-pins.json`) and
Pillow 13.0.0, the version the lock file pins.

The proofs are preview-only: PR-28 repeats every proof through the
production renderer, and nothing here claims print readiness (no POD
claim, no bleed or printer profile).

## The cover slots and their worst-case crops

The share of a source a subject-safe cover crop may cut, worst case per
slot (a 3:2 landscape and a 3:4 portrait source). The `contain` slots cut
nothing: D01P's photo cells (72×90 and 74×100) and every collection and
map cell are `contain`.

| Slot | Aspect | 3:2 cut | 3:4 cut |
|---|---|---|---|
| S08 `context` 132×142 | 0.93 | 38.0% | 19.3% |
| I03P `source` 152×84 | 1.81 | 17.1% | 58.5% |
| I03P `subject` 152×126 | 1.21 | 19.6% | 37.8% |

## The panorama's crop record (review v2, J4)

Both P05 choices are `cover` inside an authored window of one source:

- `windows`: the source spans 332×108 mm — implied aspect **3.07:1**;
  originals of at least **3921×1276 px** at 300 ppi. By authoring, only
  the 28 mm fold strip — **8.4 %** of the source — is shown on no page;
  each window shows 45.8 % of it.
- `whole`: the source spans 304×108 mm — implied aspect **2.81:1**;
  originals of at least **3590×1276 px** at 300 ppi. The complete source
  is shown; the centre line lands in the fold, so the matcher of PR-26
  chooses `whole` only for an asset with no protected subject near the
  centre.

At the ends of V07's contract range (`travelbook/catalog`, read by the
loader) `cover` keeps, of each page's window, the full width and 65.1 %
of its height at a 2:1 source — 29.8 % of the whole source per page —
and 76.9 % of its width at 4:1 — 35.2 % of the source per page. For
`whole` the height share is 71.1 % at 2:1 (35.5 % of the source per
page) and the width share 70.4 % at 4:1 (35.2 %). The shares are
computed by `library.cover_shares` and pinned by test
(`test_the_panorama_crop_shares_are_computed_and_pinned`); at the
implied aspects there is no crop. The loader checks the implied aspect
against the type's range and never the asset (it knows none); the real
crop and each protected subject inside its window (spec/04 line 38) is
the matcher's of PR-26.

## Commands and results (the fourth round, on the merge of PR-24)

The rounds and their commits: the first round to `2c694ad`, the second
to `88866d0`, the third to `2ab6791`; the fourth round merges PR-24's
head `3b9d69f` (merge base `d6201cf`) and applies the merge rulings
MG1-MG3 and the review rulings K1-K7. From the working copy, fonts at
`lanes/W25/.fonts`, one pytest process at a time:

- `git merge --no-ff 3b9d69f`, resolved by MG3 — merge commit `f93bb58`;
  MG1 `79c4054`; MG2 `9e5c240`; the regenerated report `21a7a20`.
- `bash lanes/t.sh W25 tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_book_pages.py
  tests/test_templates_contact_sheet.py
  tests/test_templates_reference_render.py tests/test_artwork.py
  tests/test_architecture.py tests/test_contracts.py
  tests/test_core_refs.py tests/test_migrations.py
  tests/test_editorial_apply.py -q` — 802 passed, exit 0 (the review's
  nine files plus PR-24's own files on the merged tree).
- `python -m ruff check .` — exit 0; `python -m ruff format --check .` —
  exit 0.
- `DATABASE_URL=…lane_w25 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0.
- `python -I tools/test_check_engineering_kit.py` — OK, exit 0;
  `python -I tools/check_engineering_kit.py .` — PASS.
- `python -m tests.tools.slot_coverage | diff -
  docs/evidence/pr-25/coverage-report.txt` — no difference.
- Full suite: not run locally, for CI (the rule change of 2026-12-08
  22:10).

## Commands and results (the fifth round, rulings N1–N10)

One commit per ruling, on `16277b7`: N1 `df7cf3d` (the must-carry list
of all thirty-one documents), N2 `e26e801`, N3 `1fd2d0b`, N4 `bbf796f`,
N6 `535ee2a`, N7 `73cb68a`, N8 `8954e3f`, N9 `396f385` (amended once for
a reformatting of its own lines), N10 `efcffeb` (the regenerated report
rides with it: one line, the singular form), and the records `N5` last.
Red first, seen on the code before each change: N1's test — a package
without `S08.json` produced no refusal (the old constant held twenty);
N2's reader with the old bare-name lookup — the lines judged 0.0 wide
against the expected {0.4, 0.72}; N3's fixture row — the duplicate of an
allowed empty variant loaded (`DID NOT RAISE`); N4's fixture — both
variants refused `variant_dangling_target` on the page-wide hosts. The
two tests of N9 assert more than the code changed; each was seen red
under a temporary mutation (a skipped decor slot; the frame exception
handed to every type), reverted before the commit. From the working
copy, one pytest process at a time:

- `bash lanes/t.sh W25 tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_book_pages.py
  tests/test_templates_contact_sheet.py
  tests/test_templates_reference_render.py tests/test_artwork.py
  tests/test_architecture.py tests/test_contracts.py
  tests/test_core_refs.py tests/test_migrations.py
  tests/test_editorial_apply.py -q` — 817 passed, exit 0 (802 before
  the round, +15: the parametrized must-carry test runs thirty-one ids,
  and the new tests of N1–N4).
- `python -m ruff check .` — exit 0; `python -m ruff format --check .` —
  exit 0.
- `DATABASE_URL=…lane_w25 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0.
- `python -I tools/test_check_engineering_kit.py` — OK, exit 0 (35
  tests); `python -I tools/check_engineering_kit.py .` — PASS.
- `python -m tests.tools.slot_coverage | diff -
  docs/evidence/pr-25/coverage-report.txt` — no difference.
- Full suite: not run locally, for CI (the rule change of 2026-12-08
  22:10).

## Commands and results (the sixth round, rulings P1–P8)

One commit per ruling, on the fifth-round records `2acc8f2`, records
last: P4 `65580f2` (the ink reader test pins a nested group's width,
1.2 inside the 0.4, and a line with its own width, 0.2 — expected
{0.2, 0.4, 0.72, 1.2}), P5 `ac8e034` (the palette test pins
`MUST_CARRY_IDS` to the whole palette), P6 `13941cf` (the dedicated
refusal-case map is true and resolved — every value is looked up, so a
renamed test fails it; its `missing_template_file` row had named a
golden-only test that existed nowhere), P7 `ebd81f5` (the
duplicate-of-empty fixture carries no orphan slot; the orphan rule is
open for PR-28, one line in "Left open" above and in ADR-0056), P8
`0914d4d` (the pixel minima of the panorama section above stand exact —
3921.26 and 3590.55 px wide at 300 ppi, the integers named as rounded;
the must-carry comment names PR-25's reviews; the placed-decor z of P8
was found already the passed-in one since N9 — no change), and the
records P1–P3 last (this README, PROGRESS and ADR-0056 true for the
final head: the `no_map` passage marked superseded by amendment 2 item
4, amendment 5 item 1 naming ADR-0052 §9 as superseded). Red first for
P4: the new literal SVG failed under each temporary mutation of the
reader — the group's own-name lookup dropped, then the pass-down
dropped ({0.0, 0.2} against {0.2, 0.4, 0.72, 1.2} both times) — both
reverted before the commit. P6 was seen red with its resolution alone
(`KeyError` on the dangling name) before the name was corrected. From
the working copy, one pytest process at a time:

- `bash lanes/t.sh W25 tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_book_pages.py
  tests/test_templates_contact_sheet.py
  tests/test_templates_reference_render.py tests/test_artwork.py
  tests/test_architecture.py tests/test_contracts.py
  tests/test_core_refs.py tests/test_migrations.py
  tests/test_editorial_apply.py -q` — 817 passed, exit 0 (817 before
  the round; P4–P6 extended existing tests, added none).
- `python -m ruff check .` — exit 0; `python -m ruff format --check .`
  — exit 0 (251 files).
- `DATABASE_URL=…lane_w25 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0.
- `python -I tools/test_check_engineering_kit.py` — OK, exit 0;
  `python -I tools/check_engineering_kit.py .` — PASS.
- `python -m tests.tools.slot_coverage | diff -
  docs/evidence/pr-25/coverage-report.txt` — no difference.
- `docs/dependencies.md`: nothing added (the merge order 21, 24 of N7
  stands).
- Full suite: not run locally, for CI (the rule change of 2026-12-08
  22:10).

## Commands and results (the catch-up onto PR-24's head, and the item P8 (a))

The lane caught up with the merged head: PR-24's head `6c13009` (PR-16,
PR-19 final, PR-20, PR-21, PR-23 and `main` `df872d1` with it) merged
no-ff as `d6fa903`, one merge, not a rebase — the lane's history already
merges PR-24's old head `3b9d69f`. The git conflicts: the import block of
`tests/test_artwork.py` (both imports kept), and the records under the
union driver — the merged head's final rows kept, PR-25's own rows
re-applied, every section once (no duplicated heading, no duplicated
`| lanes/` row, no duplicated long line). `docs/decisions.md` keeps
ADR-0053 before ADR-0052 — the order both sides already carried (the Lead
reorders at the integration). No migration of PR-25 exists, none
renumbered; no migration the merge brings shares a number with one of
this lane. The stale adaptations of this PR's own file to the merged
finals, one commit (`f46563c`): the may-go-without set
{T02, T09, V05, V06, V11, V12, I06} is pinned where the catalogue's
`optional` flag stood (PR-19's final rules name no type optional of its
own, ADR-0048; the assertions still run against the live library); the
stamp draws its word — the final D05 refuses a missing inscription, the
test stands in for the per-language word as PR-21's own tests do, and the
ink reader reads the `text` tag's glyph box; the I05 callout's sample
note is the two-line one at 100x24 (the final renderer lays out with the
box's own budget and refuses the rest — the K7 6 finding is superseded on
the merged tree: the lines are refused now, not drawn outside the box;
the matcher of PR-26 still owns the bound). The item P8 (a), owed from
the sixth round, one commit (`8e0d81b`): the placed-decor test's placed z
is the one the placement USED, read off the graphic it returned
(`graphic.z`), against the catalogue's z — the value the test itself
passed could not fail the comparison. Red first under a temporary
mutation that made the placement record another layer
(`finish(..., z=z + 1)`): the old check passed green under it (161
passed — the tautology), the new check failed on every slot
(`('S07', 'arrow'): 31 != 30` and the rest, 1 failed); the mutation
reverted before the commit. From the working copy, one pytest process at
a time:

- `bash lanes/t.sh W25 tests/test_templates_book_pages.py -q -p
  no:cacheprovider` — 161 passed, exit 0 (the file the round touches,
  with the item's test and the re-pins); `bash lanes/t.sh W25
  tests/test_artwork.py -q -p no:cacheprovider` — 79 passed, exit 0 (the
  merge resolves its reachability region: this PR's three coverage tests
  stand on the merged services). The first test command of the round
  segfaulted once at the runner (exit 139, no test output); the re-run
  collected normally — environmental, not a test result.
- `python -m tests.tools.slot_coverage | diff -
  docs/evidence/pr-25/coverage-report.txt` — no difference, exit 0.
- `python -m ruff check .` — exit 0; `python -m ruff format --check .`
  — exit 0 (297 files).
- `DATABASE_URL=…lane_w25 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0.
- `python -I tools/test_check_engineering_kit.py` — OK, 35 tests, exit 0;
  `python -I tools/check_engineering_kit.py .` — PASS, exit 0.
- `docs/dependencies.md`: nothing added this round (the merged head's
  rows stand, and this PR's row 25 of N7 stands with them).
- Full suite: not run locally, for CI (the rule change of 2026-12-08
  22:10); only the two files the round touches ran here, the wider
  battery is CI's.

## Dependencies

`docs/dependencies.md` row 25 names 23 and — since the fourth round
(K7 7: the loader imports `artwork.decor` at start-up,
`publishing/apps.py`) — 21 as write dependencies, 20 and 24 as integrate
dependencies (the photo producers the fillability tables wait on, and
PR-24's pages), and — since the fifth round (N7) — 21, 24 as merge
order; the write kind waits for 21, so the merge order is 21 before 25.
No new runtime or dev dependency: the harness uses Pillow and the
settings the application already pins.

## Left open (recorded in ADR-0056 and its amendment)

The matcher of PR-26/PR-27 weighs what a role set cannot (photo count,
aspect, providers, P05's `whole` choice, the service and padding pages
counted separately, whether a required T06 quote must land in every
book); the decor pass of PR-26 fills the decor slots; the mirrored
margin of a spread's verso is inexpressible in schema v2; the colophon's
credits are produced by no layer today (PR-27/PR-28 make them from the
trip's data); every visual proof is PR-28's to repeat. The 0.45 mm
between S08's frame inner hairline and the story column (the fifth
round's N5, recorded in ADR-0056): the inner hairline's near edge to the
story column, by ink — acceptable for print (about five pixels at
300 ppi, wider than the line itself), tight as typography; the two legal
moves are the story slot inset 2 mm on each side, at the cost of about
one line of capacity, or a smaller inner inset from PR-21's lane; the
frame cannot grow (the divider `rule_1`'s box overlaps its top edge by
0.2 mm). Nothing moves here; PR-28's proof settles the call. The orphan
rule is open for PR-28 (the sixth round's P7): a slot the page lists that
no variant carries is refused by no code today — the duplicate-of-empty
fixture's `note` slot is no longer an orphan (the schema gives a page no
empty slot list, so its first variant carries it now), and the rule
itself is PR-28's to add.
