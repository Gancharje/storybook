# PR-18 evidence (fix rounds)

The first independent review of PR-18 (L5 review of the manuscript, generate
and approval) found 3 high, 5 medium and 12 low findings; the first fix round
(commits `f54dc84` … `d230422`) fixed them. The second independent review
found 3 high, 2 medium and 12 low — the highs N1–N3 closed against the lane's
STAND-IN of the jobs runner — and the second round of fixes (commits
`6be3f44`, `263c2a5`, `f9e6cca`, `1116bea`, `aac554b`, `30271a2` + the
records commit) applies the second review's E-rulings in order. Both rounds
run on `tb/pr-18-manuscript-review`, stacked on the lanes for PR-16 and
PR-17, against the stand-ins for the jobs runner, the request record and the
gateway (an older `main`); the review's ten integration items are the Lead's
work at the rebase and are not part of either round. Commands were run on the
development machine (Windows x64) against the lane's own PostgreSQL database
(`lane_c2`, tests against `test_lane_c2`; the lane database was rebuilt from
zero with `createdb` + `migrate` — never `--fake` — after migration 0003 was
edited in place). No live model call, no network call, no spend. No dependency
changed, no migration beyond 0003 (edited in place; it is not on `main`).

## Second round: the E-rulings, where each was fixed

- E1: the round's review is asked for by the step that ends it (every repair
  of the round complete, none pending); the 409 guard stays; an enqueue
  answered with a stale job is asked for with the runner's retry. Test:
  `test_a_review_delivered_before_its_round_is_over_ends_stale_and_the_round_reaches_it`.
- E2: `blocked_of` is gone; the state's block comes from the second decision
  read from the rows; the deciding failed write is the newest failed write
  made after the plan in force while a unit has no text or a repair is
  pending — all from main's shape of `progress`. Test:
  `test_the_state_reads_a_block_from_the_rows_when_the_runner_reports_as_main_does`.
- E3: `UNRETRYABLE = ("invalid_input",)`; a refused output is the person's to
  ask again, and the retry makes a new paid call (PR-06 numbers the attempts
  of a logical call per run). Test: `test_a_repair_refused_for_its_words_is_the_person_s_to_ask_again`.
- E4: the stand-in mirrors main's runner where the lane depends on it — an
  ended job holds its key, `progress` is `{revision, counts, running, failed,
  latest}` newest first, the status names are main's, a refused output is
  not asked again on its own. NOT done as written: the two tests against the
  real runner of main — the lane's checkout holds only the PR-05 interface
  (`travelbook/jobs/interface.py`), the runner lives in `storybook/`, which
  the lane may not import and CI does not hold; the paths stand on the
  mirrored stand-in and land in CI at the rebase.
- E5/E8d: a code-origin issue's explanation shown as the check wrote it; the
  hint of the round for `missing_protected` alone; what a repair cured stays
  visible, labelled. Tests: the blocked-fault page test and
  `test_a_missing_protected_source_is_shown_with_its_hint`.
- E6: one threshold for a quotation — a word with a letter — in
  `contracts/quotes.py`, the writer's and the review's. Tests:
  `test_a_manuscript_the_writer_stored_has_no_code_origin_quotation_issue`
  (the construction) and `test_quoted_runs_are_what_a_text_sets_in_quotation_marks`
  (the threshold, flipped as the review lists).
- E7: the shared rule of what a record keeps, verbatim in
  `contracts/checks.py` (`unstorable`, `named`), taken by `reviewing`.
  Tests flipped: `\r`, the zero-width joiner of a family emoji and the soft
  hyphen are kept as typed (`test_a_review_holding_a_control_character_or_a_bidi_control_is_refused`).
  NOT done as written: the flip of `tests/test_editorial_write.py:672-680` —
  `write_validation.py:197` belongs to PR-17's head at the rebase, as the
  ruling itself orders.
- E8: strict parsing of the acknowledgement places, in the service and on
  the page (a); "latest" by `created_at` (c); one filter written once for the
  displayed list and the confirmed count (d); a text that returns to earlier
  words is the text its review read, and the round ends with it (e, f); a
  409 nothing-to-retry says so, on the API and the page (g); the H2 guard
  keys on what the lane's `Job` protocol has (`job.trip.pk`) (h); a block
  citing no answer is compared with the answers of its unit (i);
  `acknowledged_issues` is a JSON array tied to `acknowledged_review` by a
  database constraint (j); the stale words and names of the module, the
  test, and the `Scripted` docstring corrected, PROGRESS naming heads (k);
  the lane database rebuilt from zero (l).

## Findings and where each was fixed

- H1 invented quotation: the code reads every passage a text gives as a
  quotation against the answers it cites (`code_issues`); `quoted_runs`
  moved to `travelbook/contracts/quotes.py`. Regression:
  `test_a_quotation_nobody_said_is_found_by_the_code_when_the_reviewer_reports_nothing`;
  PE-19 rewritten so the reviewer reports nothing. For the rebase: the
  second review of PR-17 rules that the one shared `quoted_runs` helper will
  live in `travelbook/contracts/quotes.py` on PR-17's lane (five mark pairs,
  newlines allowed inside a straight-quoted run, a one-word run counts when
  it has a letter, an unclosed mark takes the rest of the block), and PR-18
  imports it there. Where PR-18's reader calls it today:
  `travelbook/editorial/reviewing.py` — `_quote_proof` (the proof of a
  model-reported `invented_quote`) and `code_issues` (the code's own scan of
  every block that cites an answer with an original text) — plus the
  re-export `reviewing.quoted_runs` that
  `tests/test_editorial_review.py::test_quoted_runs_are_what_a_text_sets_in_quotation_marks`
  reads.
- H2 plan job twice: found by its input before the completer is asked
  (`flow._plan_already_made`), only missing writes enqueued. Regression:
  `test_a_plan_job_that_runs_again_pays_for_no_second_plan`,
  `test_a_replan_job_that_runs_again_makes_no_third_plan`, and the
  redelivery of the main flow test now runs against a completer that answers
  anew (it fails without the guard).
- H3 approval once ever: per revision (`filter(trip_id, revision)`).
  Regression: the approve test walks a second revision through the flow and
  expects two `Approval` rows.
- M1 one review per round: the job keyed `{"plan_id", "after"}`; a delivery
  before its round is over ends stale. Regression:
  `test_the_review_is_one_job_for_one_text_and_a_text_is_reviewed_once` and
  the round tests (one review call per round, whatever finished first).
- M2 write-step done check: `Manuscript.objects.filter(unit, answers)`.
  Regression: `test_a_first_write_delivered_after_the_repair_is_done_and_asks_nothing`
  (with a completer that answers anew — it fails without the fix).
- M3 repair on critical and major only (`REPAIR_SEVERITIES`). Regression:
  `test_a_review_with_minor_issues_alone_buys_no_rewrite_and_one_review`.
- M4 block the flow, not the person: `blocked` state (proven/unproven),
  approve with `acknowledge_review` and `acknowledge_issues`, the page
  confirmation. Regression: `test_a_second_critical_issue...ends_the_review_done_and_the_text_blocked`,
  `test_a_text_blocked_on_the_remarks_of_the_model_is_approved_only_when_they_are_named`,
  `test_a_text_blocked_on_a_proven_fault_names_the_rule_and_the_way_out`,
  `test_a_text_blocked_on_the_remarks_of_the_model_is_approved_on_one_confirmation`,
  the API blocked-approve test, PE-21 and the missing-protected round test
  rewritten to the succeeded/blocked behaviour.
- M5 control characters refused in `read_review` (Cc, Cs, Cf). Regression:
  `test_a_review_holding_a_control_character_or_a_bidi_control_is_refused`.
- L1 approver checked under the lock (`approve(..., user=...)`); L2 replay
  read under the trip lock; L3 `approved` only while the text hashes to
  `Approval.input_hash`; L4 the latest job of each step decides and retry is
  offered only for a curable failure; L6 the oversize review message names
  the size, not the contract; L11 Generate only from the empty state and no
  action for `stopped`. L5, L7, L9 and the stand-in hooks are recorded in
  ADR-0047. L8 (`text_hash` without the manuscript id) and L12 (writer's
  side) as the rulings place them.

## Commands (final state of the branch, second round)

```
bash W/lanes/t.sh C2 tests/test_editorial_flow.py tests/test_editorial_review.py \
     tests/test_editorial_generation_api.py tests/test_editorial_page.py \
     tests/test_manuscript_preview.py -q -p no:cacheprovider
110 passed                                           exit 0
bash W/lanes/t.sh C2 tests/test_editorial_written.py tests/test_editorial_apply.py \
     tests/test_editorial_plan.py tests/test_editorial_write.py \
     tests/test_editorial_input.py tests/test_migrations.py -q -p no:cacheprovider
270 passed                                           exit 0
python -m ruff check .                               exit 0
python -m ruff format --check .                      exit 0
python manage.py makemigrations --check --dry-run    exit 0  (no changes detected)
python -I tools/test_check_engineering_kit.py        exit 0  (35 tests)
python -I tools/check_engineering_kit.py .           exit 0  (PASS)
```

Full suite: not run locally, for CI (the rule of 22:10: the six CI jobs on
GitHub's runner are where the merge requires it). One local full suite ran
under the shared lock before that rule: 1260 passed, 10 skipped, 184
subtests passed, 3 failed — all three in one fixture of
`tests/test_manuscript_preview.py` that did not know the new `blocked` key
of the state; fixed with that key, the file green.

Eleven commits on the branch for the round, one per group, each green in the
tests it touched; the counts per group are in `PROGRESS.md`.

## What is left open

- The ten integration items of the review (the Lead, at the rebase), and the
  hooks shaped for the stand-ins: `services._close_interview`, `flow.jobs`,
  the payload/result in the runner's `progress`, `editorial.idempotency`.
- PE-21 stays `not_run` for the model (offline orchestration test only).
- No live call was made; nothing here proves factual truth of a text.
