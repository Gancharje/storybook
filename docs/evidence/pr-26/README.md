# PR-26 — Deterministic slot matcher

Branch `tb/pr-26-slot-matcher` (lane W26), rebased in this round onto
PR-25's fourth-round head `16277b7` (the last foreign commit `88866d0`
left behind; the own commit `151d45b` of the earlier writer replayed onto
the new base). The decision record is ADR-0057 in `docs/decisions.md`.

## What is here

- `travelbook/publishing/matcher.py`, the deterministic slot matcher: one
  narrative unit against one template choice, a result per choice,
  `matched` / `no_fit` / `search_limit` / `skipped`, no model call, no
  coordinate search, no semantic score (the card's out-of-scope respected).
- `tests/test_templates_matcher.py`, the matcher's own 52 tests, run with
  the twelve-file battery of PR-25.
- No migration, no new runtime or dev dependency, no configuration change.
  Rollback: the two files above revert to the base state; nothing else on
  the tree is touched by this PR.

## The lane was moved first (step A)

`git stash` (the uncommitted `matcher.py` of the previous writer), `git
rebase --onto 16277b7 88866d0`, `git stash pop`. The rebased own commit is
`151d45b`; `git merge-base --is-ancestor 16277b7 HEAD` exits 0. No
conflict: the replayed commit touches only `travelbook/publishing/matcher.py`,
which no PR-25 round owns.

## What was kept, changed and dropped (the previous writer's work)

Kept, being true against the final library and the rulings: the data
model (`Candidate`, `Unit`, `Placement`, `DecorFill`, `MatchResult`), the
bounded backtracking with the fewest-candidates order and the
protected-first candidate order, the window groups of the panorama with
the covering/disjoint distinction and the sibling strip, the pinned-font
measurer (ReportLab's own `TTFont` objects, x 1.02), the ranking key, and
the uncommitted crop metric (`Placement.cut`, the share a `cover` crop
cuts) — it is the P05 crop record.

Changed, with the reason:

- The availability profile was threaded through `_feasible` and never
  consulted: a not-ready candidate was feasible whatever the build can
  make. Now `profile.can(production)` gates every not-ready candidate
  (the card's "ready vs producible"; the registry lifecycle's seam).
- `Unit` validated its script against `capacity.ADVANCES`, a table the
  pinned measurer no longer has — the matcher could not be constructed at
  all on this head. Now `capacity.CALIBRATIONS` (the current table of the
  same meaning).
- The decor pass called `placement` with `resolved.z_order` read from the
  catalogue again and reported the zero-extent branch as "a rule or a dot
  strip filled as a zone" — stale since PR-25's K1 (a typed decoration is
  an authored box; an untyped rule is no decor slot). Now the public
  `decor_fills` passes `z=decoration.z_index` (the loader already read the
  catalogue's z; the fourth review's form), and the docstrings say the
  authored-box truth.
- `_wrap` split words with `str.split()`, which breaks at a no-break
  space; the pinned measurer keeps the no-break space with its word (the
  review's L-h). Now the same separator discipline as `capacity`.
- The default profile was the literal `Profile(("text",))`; now
  `capabilities.current()`, the named origin.

Dropped: nothing whole. The str sentinel `_decorations` returned became a
`MatcherError` (`decor_unavailable`) raised by the public `decor_fills`
and caught at the match level — one code path, the same refusal.

Added in this round (the facts the reviews record for PR-26): the kind
gate (`unit_kind_refused` — P01 `opening`, P02 `closing`, one unit of
each, by kind; service and padding skipped by family), the fold-zone guard
(`fold_zone` — nothing within 14 mm of a spread's fold on either page),
and the callout text bound (`callout_text_budget`/`callout_fits` — I05 at
100 x 24 holds two lines of 22 characters by the renderer's own estimate,
which checks its slot, not its box; pinned against the renderer itself).

## The fill bound (ADR-0057, item 4)

`MIN_CONTRACT_FILL = 0.125` — one eighth of the slot's height. Origin: the
TOP of the line range the catalogue names for a bounded text type, times
the line height of the slot's style, against the slot's height. The
library's honest minimum: M01 `map_only`.`edition` — two meta lines at
21.6 % of their 36 mm band. The defective pair PR-25's second review
recorded: M01 `places_only`.`places` — one T09 line in the 150 mm band,
7.5 % even at the contract's top. The sweep over all 195 bounded pairs of
the library refuses exactly that pair (`test_the_fill_bound_refuses_
exactly_the_defective_places_band`).

## The panorama's crop record (computed, never typed)

One component through both windows is ONE use (a second feasible candidate
stays unused). `windows` is the disjoint choice — the 28 mm strip prints
nowhere, a subject it cuts is a `strip_cut` warning; `whole` is the
covering choice, admissible only for a centre-empty asset (the centre is
the sibling's strip), refused otherwise. At a 2:1 source the matcher's
`cover` crop keeps 65.1 % of each window's height (`whole`: 71.1 %); at
4:1, 76.9 % of its width (`whole`: 70.4 %) — PR-25's evidence numbers,
pinned by `test_the_windows_crop_cuts_what_the_evidence_records`.

## The benchmark (nodes, not wall-clock)

Every choice of every narrative template matched against a generous pool
of every pair it declares (four candidates per pair, ready), one pytest
process. No search reaches the cap (`MAX_MATCH_NODES`, 50 000 per
template choice — spec/04 line 36). The worst searches:

    10 nodes  A03 default          matched
     9 nodes  V02 four             matched
     9 nodes  C02 default          matched
     8 nodes  A02 default          matched
     8 nodes  A01 default          matched

The library's searches are shallow by design; the cap is headroom for the
planner's wider pools. A wall-clock benchmark is not run on this computer
(the load rule); CI times the suite.

## Commands and results (this round, one pytest process at a time)

From the working copy, fonts at `lanes/W26/.fonts`:

- `git stash && git rebase --onto 16277b7 88866d0 && git stash pop` —
  rebase clean, exit 0.
- `bash lanes/t.sh W26 tests/test_templates_matcher.py -q -p
  no:cacheprovider` — 52 passed, exit 0.
- `bash lanes/t.sh W26 tests/test_templates_library.py
  tests/test_templates_capacity.py tests/test_templates_topics.py
  tests/test_templates_book_pages.py
  tests/test_templates_contact_sheet.py
  tests/test_templates_reference_render.py tests/test_artwork.py
  tests/test_architecture.py tests/test_contracts.py
  tests/test_core_refs.py tests/test_migrations.py
  tests/test_editorial_apply.py tests/test_templates_matcher.py -q -p
  no:cacheprovider` — 854 passed, exit 0 (the battery of PR-25's evidence
  README, unchanged on this tree, plus the matcher's 52). The battery was
  run whole twice on the two code heads of the round; the final run is on
  the head of the records commit's parent.
- `python -m ruff check .` — exit 0 (after fixing two of the new tests'
  own lint findings: RUF005 concatenations, two long lines).
- `python -m ruff format --check .` — exit 0 (253 files).
- `DATABASE_URL=…lane_w26 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0 (a RuntimeWarning names the
  lane's own database as absent — the wrapper's tests run against
  `test_lane_w26`; the check itself is clean and no migration exists on
  this PR).
- `python -I tools/test_check_engineering_kit.py` — 35 tests OK, exit 0.
- `python -I tools/check_engineering_kit.py .` — PASS, exit 0.
- Full suite: not run locally, for CI (the rule of 2026-12-08 22:10).

Commits of this round: `4c99c35` (the matcher made true against the final
library, with its tests), `5d88128` (the callout bound), the records
commit last. The tree is clean at the end.

## Dependencies

`docs/dependencies.md` already carries row 26 — write 19, 23, 24, 25,
integrate none, merge order 25 — and the card's dependency list is exactly
that; nothing was added or changed by this PR.

## Left open (ADR-0057)

The callout mirror duplicates six constants of PR-21's `_callout`, guarded
by its cross-check test; `M01 places_only` stays a choice a bare T09
cannot fill (the plan carries the T02 fallback or replans); the mirrored
verso margin stays inexpressible in schema v2; no wall-clock benchmark on
this computer; `search_limit` recovery is the planner's (PR-27).
