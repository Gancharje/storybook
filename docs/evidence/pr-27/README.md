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

## Second round, second part — the rulings M5-M8 (2026-12-10)

One commit per ruling on `tb/pr-27-page-planner`, from `2e938b7` (M8) to
`a8570da9` (M5), built in review order M8, M7, M6, M5. Every ruling was
seen RED before its fix (the fix and its tests run against the reverted
tree, then restored byte-for-byte, `git diff` printing nothing for the
stashed files).

- M8 `2e938b7` — a unit's L5-authorized form travels to the matcher:
  `service.planned_units` builds `matcher.Unit` with `preference` from
  `_REPRESENTATION_TEMPLATES` (the golden pages of spec/04, `auto` none).
  Test `test_the_units_preference_is_the_manuscripts_representation` — RED
  at `tests/test_publishing_service.py:507` (the unit's preference was
  `()`); GREEN: the service file 14 passed.
- M7 `08e91f58` — the planner honours a template's `page_side`: a spread
  starts on an odd (left-hand) index, a padding page is added when the
  next index is even, and the cap counts the service page (one page
  smaller while the units are planned; a unit whose every ranked choice
  crossed the reserve blocks with `book_cap`). Tests
  `test_a_spread_between_single_pages_starts_on_an_odd_index_with_a_padding_page`
  — RED at `tests/test_publishing_planner.py:149` (`[2, 3] == [3, 4]`
  under the pad rule removed); `test_a_book_that_fits_only_with_the_service_page_reserved`
  — RED at `tests/test_publishing_planner.py:178` (`book_cap` blocked the
  book, the reserve removed); GREEN: the planner file 19 passed.
- M6 `e1c7403d` — the plan's hash covers every input and the layout is
  capped by the revision: `input_hash` now hashes the availability profile
  and every `plan_book` parameter; the cap is `trips.limits_of(trip).
  max_book_pages` (the revision's limits snapshot, never today's setting);
  the profile is the deterministic build fact `Profile(capabilities.LOCAL)`
  — `capabilities.current()`'s segmentation cache read is gone. (The
  revision snapshot has no profile field — `trips/limits.py` schema 1 — so
  "the profile from the revision's snapshot" is built as that constant of
  the build and recorded here per rule 11.) Tests
  `test_input_hash_covers_the_profile_and_every_parameter`,
  `test_the_cap_comes_from_the_revision_not_from_the_settings`,
  `test_the_profile_of_the_layout_is_not_the_segmentation_cache` and
  `test_the_manifest_repeats_in_other_processes` — the determinism test
  runs the planner in TWO subprocesses with `PYTHONHASHSEED 0` and
  `314159` through `tests.process.run_process("travelbook.settings.test",
  env, "-c", code)` (the interpreter of the venv t2.sh runs, test settings
  as manage.py does, `django.setup()` in the code, no database) and pins
  the one literal manifest hash
  `ccf91020e36eff9341a26a2f0f202b4a352e891c36596ffe6dd540cde6947ad2`;
  RED: all four on the pre-fix tree (the old literal printed
  `62d61ec2…`); GREEN: planner + service files 37 passed.
- M5 `a8570da9` — the stale layout: `handle` checks
  `trips.services.revision_in_force(job.trip, expected_revision=job.revision)`
  FIRST; `prepare_layout` refreshes the trip (never a stale instance) and
  refuses the layout while the manuscript in force is not complete; a
  double delivery is one row — the race's `IntegrityError` is answered
  from the row in force, as `editorial.services.apply_plan` does (the row
  is written in its own atomic block so the collision rolls back to the
  savepoint); the identity of a layout is the manuscript it was built
  from: the row carries `manuscript_ids` (the writes in force in plan
  order) and answers exactly while they are in force — a repair plans
  again into a NEW row, the old one superseded (`supersedes` self-FK; the
  plan-unique became conditional on `supersedes IS NULL` and a
  one-successor chain unique was added, hand-edited into PR-27's own
  unmerged `publishing/migrations/0001_initial.py`;
  `makemigrations --check --dry-run` stays clean). Tests
  `test_a_job_for_a_revision_that_is_no_longer_in_force_is_refused` — RED
  "DID NOT RAISE ApiError"; `test_an_incomplete_manuscript_is_refused_the_layout`
  — RED (the layout proceeded and collided with `publishing_book_plan_pages`,
  page_count 0); `test_two_deliveries_of_the_layout_at_once_make_one_row`
  — RED (unhandled `publishing_bookplan_job_id_key` IntegrityError, `assert
  1 == 2`); `test_a_repair_of_the_manuscript_plans_the_layout_again_into_a_new_row`
  — RED `AttributeError: 'BookPlan' object has no attribute
  'manuscript_ids'`; GREEN: service + planner + migrations files 45 passed.

Commands, one pytest process each (`bash lanes/t2.sh X27 <selection> -q`):
M8 — RED 1 failed exit 1 (the preference was `()`), GREEN 14 passed exit 0
(service file); M7 — RED under each of the two mutations 1 failed exit 1,
GREEN 19 passed exit 0 (planner file); M6 — RED 4 failed exit 1 (all four
on the pre-fix tree), GREEN 4 passed exit 0 then 37 passed exit 0 (planner
+ service files); M5 — RED 4 failed exit 1, GREEN 4 passed exit 0 then 45
passed exit 0 (service + planner + migrations files). The final proof run
and the five static checks are run after this section's commit.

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
