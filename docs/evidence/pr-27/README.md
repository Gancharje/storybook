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

## Second round, first part — the rulings M1-M4 (2026-12-10)

One commit per ruling on `tb/pr-27-page-planner`, from `e4ae6e3` to `67d50bc`.

- M1 `55e3321` — only the requests in force are pooled and ready means a
  component in force: `service.planned_units` asks the catalog's refs
  whether a request is in force before pooling it, and
  `lifecycle.component_in_force` before marking a candidate ready (the
  interrupted edit of the earlier engineer finished, its `IndentationError`
  at `service.py:83` repaired; the dead `components` dict removed). Test
  `test_an_excluded_request_and_a_switched_off_component_are_neither_pooled_nor_ready`
  — RED under the pre-M1 mutation at `tests/test_publishing_service.py:500`
  (the excluded request remained pooled); GREEN 1 passed.
- M2 `07f6545` — one production order per candidate per layout, sized by
  the window the slot asks: `planner._order_for` divides the slot's pixels
  at its dpi by the `source_window` shares, the produce loop dedupes per
  candidate and skips text and vector fills. Test
  `test_one_panorama_is_one_order_at_the_size_its_window_implies`
  (a not-ready V07 on P05) — RED at `tests/test_publishing_planner.py:376`
  (two orders at 1796×1276, an aspect V07 refuses); GREEN 1 passed, the
  manifest-orders and spread tests beside it.
- M3 `f6238f1` — an optional unit with no candidate content is OMITTED and
  the omission recorded; a unit with content no choice can place BLOCKS
  (`plan_book` no longer keeps the failure of an empty unit as a block).
  Tests `test_an_optional_unit_with_no_candidate_content_is_omitted_and_recorded`
  — RED under the pre-M3 mutation at `tests/test_publishing_planner.py:268`
  (`no_fit:slot_unfillable` blocked the book); GREEN; and
  `test_a_unit_with_content_no_choice_can_place_blocks` — GREEN both ways
  (a pin). The planner docstring, ADR-0058, this README and the PROGRESS
  row say exactly that (the round's only decisions/PROGRESS edits).
- M4 `67d50bc` — a ready component's size is its own geometry:
  `_pixel_size` reads `lifecycle.component_of(request).geometry`, not the
  source photo (the `core_refs` read goes away). Test
  `test_a_ready_raster_candidate_is_sized_by_the_components_own_geometry`
  (the crop) — RED at `tests/test_publishing_service.py:382` (3000×2000
  from the source, expected the crop's 1800×1200); GREEN.

Commands, one pytest process each (`bash lanes/t2.sh X27 <selection> -q`):
M1 — 1 passed exit 0, RED 1 failed exit 1 under the mutation, restored
1 passed exit 0; M2 — RED 1 failed exit 1, GREEN 3 passed exit 0 with the
produce/spread neighbours; M3 — GREEN 2 passed exit 0, RED 1 failed exit 1
under the mutation, the whole `tests/test_publishing_planner.py` green
17 passed exit 0; M4 — RED 1 failed exit 1, GREEN 3 passed exit 0 with the
ready/pixels neighbours. The final proof and the static checks are run
after this section's commit.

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
