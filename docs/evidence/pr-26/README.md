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
- `tests/test_templates_matcher.py`, the matcher's own tests (86 after the
  fix round of 2026-12-10; 52 at the first round, 53 after the catch-up),
  run with the twelve-file battery of PR-25.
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
by its cross-check test (taken back by the catch-up item above);
`M01 places_only` stays a choice a bare T09 cannot fill (the plan carries
the T02 fallback or replans); the mirrored verso margin stays
inexpressible in schema v2; the stamp's word cannot be carried by schema v2
either (`additionalProperties: false`) — the unplaced stamp is named by
`DecorFill.reason`, and the decision to carry the word in the library is
the Lead's, with PR-23's and PR-28's lanes in view; the cover crop's
protected-subjects rule has no flag to honour on the matcher's input
(`Candidate.subject_boxes` carry no protected mark on this head) — the
input contract is the Lead's, with PR-27 in view; no wall-clock benchmark
on this computer; `search_limit` recovery is the planner's (PR-27).

## The catch-up onto PR-25's head `d98b110` (2026-12-10)

PR-25's `d98b110` merged no-ff, one merge, not a rebase; the amended merge
commit `a288eb3` carries the records dedup — the merged side's final rows
kept for the other PRs, this lane's own rows kept, every section once (no
duplicated heading, no duplicated `lanes/` row, no duplicated ADR heading,
no duplicated long line). The rename trap was real twice, both seen red at
the merge head: `LETTER` is gone from `travelbook.artwork.graphics.base`
(the mirrored budget's import broke, `ImportError` at `matcher.py:101`),
and the final D05 refuses a stamp without its word (the decor pass raised
`decor_unavailable` on P03; with the import repaired: 7 failed, 46 passed).

Commit `539c6bb` takes the merged stamp rule in: `decor_fills` records the
word-less stamp `placed` False on `missing_inscription`. Its word is the
template's and the producer hands it at the drawing (PR-28); the catalogue's
contract skips the type without it; no word is invented here. Every other
refusal stays `decor_unavailable`. The parametrized box test asserts
`placed is (decor_type != "D05")`.

Commit `94e49f3` is the item (the ruling of PR-21's review v2, item 2): the
callout budget is `travelbook.artwork.graphics.callout_budget` taken whole,
the six mirrored constants deleted (`_CALLOUT_BOX_W`, `_CALLOUT_BOX_H`,
`_CALLOUT_MARGIN`, `_CALLOUT_PAD`, `_CALLOUT_SIZE_CAP_MM`, `_CALLOUT_TYPE`;
the gate inlines `"I05"`). `callout_text_budget` returns the function's
`.chars // .lines` characters a line and `.lines` lines; a box too small for
the type holds nothing (`0, 0`). This resolves the first left-open clause
above. The new test pins the take at a second size — at 200 x 48 the
mirror's coarse per-letter count answered 47 a line against the renderer's
measured 46 — and pins that the module defines no private `_CALLOUT*` name.
Red first, seen: that test failed on the standing mirror with
`NameError: name 'LETTER' is not defined` at `matcher.py:440`.

The cross-check test is rewritten to prose: the final renderer's fit check
refuses the synthetic run of `a`s (a letter run is wider than the style's
prose the budget's unit counts). PR-25's own two-line sample note ("Вода
была холоднее всякого воображения.") is drawn in two texts and accepted by
the matcher; the note past the budget is refused `does_not_fit` by the
renderer and refused by the matcher before anything is scheduled.

Commands and exit codes, one pytest process at a time, from the working copy:

- `bash lanes/t.sh W26 tests/test_templates_matcher.py -q -p
  no:cacheprovider` — 53 passed, exit 0.
- `bash lanes/t.sh W26 tests/test_architecture.py tests/test_migrations.py
  -q -p no:cacheprovider` — 63 passed, exit 0.
- `git diff d98b110 HEAD -- <the ten test files of PR-24 and PR-25>` —
  empty: the test files of the PRs below are unchanged on this tree; the
  full battery is CI's (not run locally).
- `python -m ruff check .` — "All checks passed!", exit 0.
- `python -m ruff format --check .` — 300 files already formatted, exit 0.
- `DATABASE_URL=…lane_w26 python manage.py makemigrations --check
  --dry-run` — "No changes detected", exit 0 (the same RuntimeWarning names
  the lane database as absent; no migration exists on this PR).
- `python -X utf8 tools/test_check_engineering_kit.py` — OK, exit 0.
- `python -X utf8 tools/check_engineering_kit.py .` — PASS, exit 0.
- Full suite: not run locally, for CI (the rule of 2026-12-08 22:10).

Commits of the catch-up: `a288eb3` (the merge, the records dedup included),
`539c6bb` (the merged stamp rule), `94e49f3` (the callout budget), the
records commit last. `docs/dependencies.md` is unchanged: the matcher
already imports PR-21's modules; the item swaps the lane's own mirror for
one more public function of the same package.

## The fix round of 2026-12-10 (the review's rulings, one commit per ruling)

The reviewer deleted rules in reading and the suite stayed green; the round
gives every ruled test its red line (each through
`lanes/t2.sh W26 tests/test_templates_matcher.py -k <name> -q`, red once
under the mutation the ruling names — or, where the ruling changes
behaviour, before the fix — then green once) and the final green run of the
whole file. Only `travelbook/publishing/matcher.py` and
`tests/test_templates_matcher.py` carry code; the records close it.

- F1 (protected hero, last-sorting must-use): red under the ruled
  mutations — the `protected` term deleted from `order()`,
  `AssertionError: assert 'a-hero' == 'z-hero'`; the leaf must-use check
  deleted, `AssertionError: assert 'p2' == 'zz'`. Green: 2 passed.
- F2 (the ranking's terms): red — repeat term deleted,
  `['A03', 'A01', 'A02'] != ['A03', 'A02', 'A01']`; family term deleted,
  `['S04', 'V00'] != ['V00', 'S04']`; density term deleted,
  `['C02', 'D01P'] != ['D01P', 'C02']`. Green: 2 passed.
- F3 (the callout gate fails open): red before the fix — `DID NOT RAISE
  MatcherError` on a ready I05 without text; `assert True is False` on
  `callout_fits(slot, "a" * 44)`. Green: 4 passed.
- F4 (the stamp's word): red before the fix — `StopIteration` over the
  skipped result's empty `decorations`. Green: 4 passed.
- F5 (the benchmark): red under the leaf-check mutation —
  `assert 'dB' == 'zz'`. Green: 1 passed. Re-pinned after L3 (below): the
  must-use now leads the order, so the pinned descent is a first descent,
  8 nodes — the test docstring says what it measures.
- F6 (`Unit.preference` dead): red before the removal —
  `'preference' not in Unit.__dataclass_fields__` fails. Green: 4 passed.
- L3 (must-use out of `order()`): red before the fix —
  `assert 17592 <= 50`; after the one-line change: 9 nodes. Green: 4 passed
  (the F1/F5 scenarios re-pinned to the new order — a ruling-mandated
  behaviour change, their placements re-pinned, not weakened).
- L1 (isolated bindings): red — `_SUBJECT_FIELDS` cut to `("subject",)`:
  both isolation tests `assert 'matched' == 'no_fit'`; `_SCOPE_FIELDS` set
  to `("subject", "scope")`: the `same_scope_as` test fails `matched`.
  Green: 3 passed.
- L2 (guards, warning, refusal, record, box): red under one mutation per
  area — the candidate and unit gates early-returned (8 + 4 cases
  `DID NOT RAISE`), the duplicate-id guard disabled, the `low_dpi` warning
  not appended (`assert 0 == 1`), the decor refusal swallowed
  (`DID NOT RAISE`), `seen` emptied (`Right contains 8 more items`), the
  empty box called placed (`assert True is False`). Green: 17 passed.
- L4 (the sweep asks the matcher; failable pins): red — the bound disabled,
  the sweep finds nothing (`Right contains one more item`); the budget +1,
  `At index 0 diff: 47 != 46`; the slot order key swapped,
  `At index 1 diff: 'hero' != 'header'`. Green: 3 passed.
- L5 (the ready-vector gate): red under the ruled mutation (the gate
  deleted) — `assert not True`. Green: 1 passed.
- L7 (`whole`'s crop shares): red under the mutation (the crop computes
  nothing) — `Obtained: 0.0, Expected: 0.2963 ± 5.0e-04`. Green: 1 passed.
- L9 (the named errors, one consumption): red before the fixes —
  `KeyError: 'NOPE'` out of `ranked`; the generator test failed on
  `matched`. Green: 2 passed.
- L10 (an empty ready text): red before the fix — `DID NOT RAISE`. Green:
  1 passed.
- L11 (the repr): red before the fix — the repr carried the text. Green:
  1 passed.

Decisions taken. F4: `DecorFill.reason` carries PR-25's vocabulary
(`missing_inscription` for the word-less stamp, no reason for an empty box)
and the skipped result carries its page's own fills — a page the package
cannot draw raises `MatcherError` out of `match_unit` there (it never fires
on a packaged template); the word itself stays out of the schema (the
Lead's decision, with PR-23's and PR-28's lanes in view; ADR-0057's
left-open). L6: no flag for a protected subject box exists on the matcher's
input on this head — `Candidate.subject_boxes` are bare fraction boxes and
nothing produces them yet; `artwork.images.Region.protected` lives upstream
with no producer into the matcher — so nothing changed and the open item is
recorded in ADR-0057's left-open. L8: the three font measurers are named in
the ADR with why there are three, and `FOLD_ZONE_MM` cannot fire on any
packaged template (the two spreads, P05 and S08, stop their slots on the
zone's edge) — said there too.

Commands and exit codes on the final head: the whole file once —
`bash lanes/t2.sh W26 tests/test_templates_matcher.py -q`: 86 passed,
exit 0; `python -m ruff check .`: "All checks passed!", exit 0;
`python -m ruff format --check .`: 300 files already formatted, exit 0;
`DATABASE_URL=…lane_w26 python manage.py makemigrations --check --dry-run`:
"No changes detected", exit 0 (the same RuntimeWarning names the absent
lane database; no migration exists on this PR); `python -I
tools/test_check_engineering_kit.py`: OK, exit 0; `python -I
tools/check_engineering_kit.py .`: PASS, exit 0. Full suite: not run
locally, for CI. `PROGRESS.md` is untouched: its truthing is the lane's
final move.
