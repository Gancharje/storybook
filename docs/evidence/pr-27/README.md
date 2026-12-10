# PR-27 — Page planner and selective asset scheduling: evidence

Lane `lanes/X27`, branch `tb/pr-27-page-planner`. Step 0 merged the four
dependency lanes in order, one merge commit each, hash recorded in the
subject: `tb/pr-18-manuscript-review` (dec6581, then the lane's newer head
cbdec2d), `tb/pr-20-artifact-production` (36edf96), `tb/pr-21-info-graphics`
(5b10d5e), `tb/pr-22-art-provider` (433b1d2). `git merge-base --is-ancestor`
exits 0 for all five (b2a94ad, the PR-26 head, included).

## What proves the card

- `tests/test_publishing_planner.py` — 13 tests, one pytest process:
  `bash lanes/t.sh X27 tests/test_publishing_planner.py -q -p no:cacheprovider`
  → 13 passed, exit 0. Covers: the 20+4+4=28 regression profile of AC20 (20
  topic units, 4 story units, the opening, the closing, the colophon, the
  padding — 28 physical pages, none blocked); a spread counts two pages
  (P05); no reorder (layouts strictly increase with the plan's order); no
  duplicate opening (two opening units → `opening_missing`); the cap blocks
  (`book_cap`, no production scheduled); the hero of the book is exact
  across units (placed once, the later unit takes its other hero, the
  required case blocks); `search_limit` named apart from `no_fit` (AC18);
  the optional scene falls to the literary page and is recorded in the
  omissions, the comic without confirmed panels plans as literary (AC19);
  an optional unit with NO candidate content is omitted with the reason
  recorded, and a unit with content that no choice can place blocks the
  book (AC18, no hidden loss of a story);
  same input repeatability (the same manifest and hashes); the manifest
  carries pages, slots, candidate ids, produce orders with the target
  pixels the slot's rect at its `min_dpi` gives.
- `tests/test_publishing_service.py` — 7 tests: the layout stored once (a
  second ask answers from the row); a job delivered twice answered from the
  row; a blocked plan schedules no `produce_component` job; the replan
  budget predicate; a trip without a plan refused 422 before anything is
  read; the operation registered at start-up; a catalog request row lands
  in its unit's pool with the row's type and role, not ready until a
  component stands behind it. All passed in the same run, exit 0.
- Step 0 battery (before the resume, one pytest process over the five PRs'
  own test files plus the matcher's): run A (publishing/artwork/graphics/
  catalog, 18 files) → 1062 passed after the integration fixes; run B
  (editorial six files + architecture/contracts/core_refs/migrations) →
  130 passed, 9 failed — all nine with one root cause (`hand_said` plants a
  quotation by mutating a stored component, which PR-19/20's written-once
  contract refuses); gateway/settings/trips files → 432 passed, 1 fixed
  (the settings-name set gained `MAX_ART_ATTEMPTS`).
- Checks on the final head: `python -m ruff check .` exit 0;
  `python -m ruff format --check .` exit 0; `DATABASE_URL=…lane_x27 python
  manage.py makemigrations --check --dry-run` → "No changes detected",
  exit 0; `python -I tools/test_check_engineering_kit.py` exit 0;
  `python -I tools/check_engineering_kit.py .` → PASS, exit 0.
- The migrations apply on an empty database: the lane's test database is
  rebuilt by every pytest run through the wrapper (the publishing 0001
  applies with it). Full suite: not run locally, for CI.

## Tests changed and why (the re-truings)

`tests/test_templates_matcher.py` (PR-26's): the callout mirror re-trued to
PR-21's final renderer, which measures with the pinned Lato, refuses
overflow in its own `_fit_lines` and wraps words whole — the recorded fact
is now 23 characters, two lines, and the pin asserts the refusal instead of
the old defect (K7 6). `tests/test_catalog.py` (PR-20's): the two tests
that pinned the interim no-necessity stance are re-trued to the flags that
PR-23/25 arrived with. `tests/test_templates_book_pages.py` (PR-25's): the
decor tests pass the template's word to the stamp and bound the word's ink;
the I05 sample text is one the final renderer lays. `tests/
test_editorial_written.py`: the stored text request is `ready` (the writer
takes it in through the lifecycle). `tests/test_trips_services.py`: the
settings-name set gained `MAX_ART_ATTEMPTS`. `tests/handoff.py`: the plain
`_answer` lookup of the earlier lanes kept beside the wrapping resolver.
Everything else of the five PRs' test files stands as merged.

## Not done / blocked

- The nine editorial tests above are BLOCKED on PR-17/18's recorded
  integration item ("PR-17 selects its own text requests into the
  lifecycle"): the review's planted-quote helper needs the corrected-text
  road the lifecycle does not give a written-once component. Not done
  here.
- The production-failure retry loop that walks a unit's recorded ordered
  alternatives after a failed produce is not built (the alternatives are
  recorded in the manifest; the door is `artwork.production.retry`).
- No live call, no spend ($0.00); ADR-0058.
