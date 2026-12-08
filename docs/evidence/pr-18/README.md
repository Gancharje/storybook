# PR-18 evidence (fix round)

The first independent review of PR-18 (L5 review of the manuscript, generate
and approval) found 3 high, 5 medium and 12 low findings. This round fixes
them on `tb/pr-18-manuscript-review`, stacked on the lanes for PR-16 and
PR-17, against the stand-ins for the jobs runner, the request record and the
gateway (an older `main`); the review's ten integration items are the Lead's
work at the rebase and are not part of this round. Commands were run on the
development machine (Windows x64) against the lane's own PostgreSQL database
(`lane_c2`, tests against `test_lane_c2`). No live model call, no network
call, no spend. No dependency changed, no migration beyond 0003 (edited in
place; it is not on `main`).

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

## Commands (final state of the branch)

```
bash W/lanes/t.sh C2 tests/test_editorial_flow.py -q -p no:cacheprovider
31 passed                                            exit 0
bash W/lanes/t.sh C2 tests/test_editorial_review.py -q -p no:cacheprovider
21 passed                                            exit 0
bash W/lanes/t.sh C2 tests/test_editorial_generation_api.py tests/test_editorial_page.py \
     -q -p no:cacheprovider
32 passed (13 + 19)                                  exit 0
bash W/lanes/t.sh C2 tests/test_manuscript_preview.py -q -p no:cacheprovider
19 passed                                            exit 0
bash W/lanes/t.sh C2 tests/test_editorial_written.py tests/test_editorial_apply.py \
     tests/test_editorial_plan.py tests/test_editorial_write.py \
     tests/test_editorial_input.py tests/test_migrations.py -q -p no:cacheprovider
270 passed                                           exit 0
python -m ruff check .                               exit 0
python -m ruff format --check .                      exit 0  (197 files)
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
