# PR-24 — Template coverage expansion: themes and collections

Branch `tb/pr-24-topic-templates` (lane W), on top of the fixed PR-23
(merge `1b1eb86`). The second review's round starts from the reviewed head
`1e1716b`. The decision record is ADR-0053 in `docs/decisions.md`.

## What is here

- Ten template documents under `travelbook/publishing/templates/`:
  V01, V02, A04, A05, A06, A07, A08, C01, C02, I01P (schema version "2"),
  with the variants the card names: V01 `no_caption`/`captioned`, V02
  `two`/`three`/`four`, A08 `with_header`/`no_header`, A07
  `with_meta`/`no_meta`.
- `tests/test_templates_topics.py`: the fillability tables (produced here
  versus waiting, derived from the code), the geometry and span rules, the
  hero-fit pins, the cover-shape rule, the contract floors with the sampled
  narrow caption slot, the distinctness rule with its A05 mutation, the
  grid-hole mutation, the count of distinct usable layouts (25), and the
  render of I01/I02/I03 through the real graphics producer into the I01P
  rating slot.
- Adaptations of `tests/test_templates_library.py`: the library-wide pins
  (every rectangle, rule, pair, binding) learn the ten new documents; the
  golden pins stay asserted of the ten; the comparison with the copied
  handoff reference treats the PR-24 documents as additions.

## Evidence: contact sheets

The reduced contact sheets of every family are committed in this directory
(`collection.png`, `comic.png`, `evaluation.png`, `story.png`, `topic.png`,
`topic_story.png`, `two_stories.png`, `visual.png`; each under 200 KB;
`python -I tools/check_engineering_kit.py .` passes with them present).

They are drawn by the development-only harness `tests/tools/contact_sheet.py`
with the documented command (from the repository root):

    python -m tests.tools.make_contact_sheets docs/evidence/pr-24 2

The harness is NOT the production renderer: it draws boxes and labels only,
never content. Each panel is one usable template choice; a label shows the
slot id, the accepted type-role pairs, the slot's `fit` (or style, for a
text slot), `*` when every declared variant carries the slot and `(opt)`
when only some do. What was seen on them, reviewed page by page: every
choice of every family spans its page with no blank band (A08/`no_header`
carries its own higher title and a taller hero); the collection pages tile
full-width rows (no grid hole); the evaluation page's rating band sits
inside the 3:1–5:1 the I01/I03 contracts give. PR-28 repeats every proof
through the production renderer.

## Commands and results (the fix round)

From the working copy, fonts at `lanes/W/.fonts` (no environment override).
The lane's test wrapper is `lanes/t.sh` at the workspace root (one level
above the lane directories; the commands below run from there):

- Targeted set after each group:
  `bash lanes/t.sh W tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_contact_sheet.py -q` — 210 passed, exit 0 at the
  final head of the fix round (started at 8 + 29 failures after the merge
  of the fixed PR-23, before step 0).
- Full suite: not run on this computer since the rule of 2026-12-08 22:10;
  CI runs it on the head the Lead pushes (the fix round's full suite and
  its one environmental wall-clock failure are named in `PROGRESS.md`,
  section "Test results").
- `python -m ruff check .` and `python -m ruff format --check .` — clean.
- `python manage.py makemigrations --check --dry-run` — no changes
  detected.
- `python -I tools/test_check_engineering_kit.py` and
  `python -I tools/check_engineering_kit.py .` — OK / PASS (with the PNGs
  of this directory present).

## Commands and results (the second review's fourth round)

At the round's head `c8f7b93` (the records commit follows it), from the
workspace root, one pytest process at a time:

- `bash lanes/t.sh W tests/test_templates_library.py
  tests/test_core_refs.py tests/test_contracts.py
  tests/test_architecture.py tests/test_migrations.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_contact_sheet.py tests/test_editorial_apply.py
  -q -p no:cacheprovider` — 547 passed, exit 0.
- Red first for the amended rule's refusals: before the rule changed, the
  blank-column variant of A04 (`bare`) and the over-bound meta block of
  A07 were accepted — `2 failed, 2 passed` with
  `-k "distinct_layout or no_meta_leaves"`; the bound's own case (`no_meta`,
  1,040 mm2) and the under-bound block passed throughout.
- `python -m ruff check .` and `python -m ruff format --check .` — clean,
  exit 0 (244 files).
- `python manage.py makemigrations --check --dry-run` — no changes
  detected, exit 0.
- The full suite is not run on this computer (the rule of
  2026-12-08 22:10); CI runs it on the head the Lead pushes.

## Commands and results (the catch-up onto the three merged heads)

The second integration round, 2026-12-09, from the workspace root, one
pytest process at a time. The lane merged, in this order, each dry-run
first (`git merge-tree --write-tree`):

- `git -c core.attributesFile=W/zcode-env/union-attributes.txt merge
  --no-ff a32bc8f` — PR-21's lane head (PR-19's final head `7aec832`,
  PR-20's work, PR-21's integration round) → merge `5bc58c9`; 24
  conflicted files, all early copies of the merged PRs' own files: the
  final version won, PR-24's only edit to one of them (a ruff-format
  join in `tests/test_graphics.py`) is obsolete in PR-21's final
  parametrized test, and PR-16's early wording of the gateway rule in
  `tests/test_architecture.py` is superseded by PR-16's own final
  (`GATEWAY_PUBLIC`), which the third merge brought;
- `merge --no-ff d4795c7` — PR-23's lane head (PR-23 with `main`
  `df872d1`) → merge `6e6b04e`; five conflicted catalog/artwork files
  where the merged head's copies are byte-identical to PR-19's final
  `7aec832` while this lane already holds PR-20's and PR-21's work on
  top: this lane's versions kept, nothing of PR-23's own touched;
- `merge --no-ff d5e0acb` — PR-16's lane head (PR-16 on `main`
  `df872d1`) → merge `a629348`; PR-16's final files taken for
  `travelbook/editorial/` and its tests (its final `OWNED_KINDS` already
  answers PR-24's stand-in owner fix `1e1716b`), and in
  `travelbook/catalog/services.py` PR-16's own `unstorable`/`named`
  rule of `text_problems` re-applied by hand on top of the PR-19/20/21
  state.

No migration of this PR exists, none was renumbered; after every merge
the records kept every section once (no duplicated `## ` heading, no
duplicated `| \`lanes/\`` row, no duplicated ADR heading or long line).

The items: the reviews' lists for PR-24 were all applied in the fourth
round (D1–D8) and the golden-scoping item of PR-23's third review in the
lane's earlier work — nothing new left to this lane (PR-21's integration
lists name PR-19, PR-22, PR-23, PR-27, PR-28 and PR-35). PR-21's
`callout_budget` needs no import: no slot of the ten pages is a callout,
and the producer sets derive from `graphics.RENDERERS` and the catalogue
rules, from no copied constant. The one place adapted to an old state:
`tests/test_templates_topics.py` read `Rule.optional`, which PR-19's
final rules no longer carry ("no type is required or optional of its
own", ADR-0048) — the pin now asserts, over the ten pages, that a slot a
declared choice omits is never required (commit `1a34379`; red before as
`AttributeError: 'Rule' object has no attribute 'optional'`). PR-24 has
no paid job, so the runner item does not arise.

Counts on the merged head `1a34379`, every list one pytest process,
`-q -p no:cacheprovider`, exit 0:

- this PR's nine files (`test_templates_library.py`, `test_core_refs.py`,
  `test_contracts.py`, `test_architecture.py`, `test_migrations.py`,
  `test_templates_capacity.py`, `test_templates_topics.py`,
  `test_templates_contact_sheet.py`, `test_editorial_apply.py`) —
  559 passed (128.66 s);
- PR-16's seven review files (its five plus `test_editorial_plan.py`,
  `test_architecture.py`, `test_migrations.py`) — 417 passed;
- PR-19's five named files — 306 passed;
- PR-20's eight named files — 460 passed;
- PR-21's seven files (`test_measure.py` and its six) — 300 passed;
- PR-23's four review files — 372 passed;
- `python -m ruff check .` — "All checks passed!", exit 0;
  `python -m ruff format --check .` — 290 files already formatted, exit 0;
- `python manage.py makemigrations --check --dry-run` — no changes
  detected, exit 0;
- `python -I tools/test_check_engineering_kit.py` — OK, exit 0;
  `python -I tools/check_engineering_kit.py .` — PASS, exit 0.

Full suite: not run on this computer (the rule of 2026-12-08 22:10); CI
runs it on the head the Lead pushes. The environmental wall-clock test
(`tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs`)
is not in any of the lists above and did not run.

## Left open (recorded in ADR-0053)

The photo producers of PR-20 and the generated types of PR-22: every image
slot's produced row stays empty until they land, and the waiting rows name
them. V11, V12 and I04–I09 reach no slot of this library. The matcher and
the reachability report are PR-25; the pages S07, S08, I02P, I03P, M01,
D01P and P01–P05 are PR-25's; the decorations stay plain rules until
PR-26; every visual proof through the production renderer is PR-28.
