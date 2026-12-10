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
work at the rebase; the rebase has happened (2026-12-09, onto `d8634b2`, the
APPROVED head of PR-17) and the items the Lead ordered are done as the last
section records. Commands were run on the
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

## Fourth round: the rulings T1–T10 (the fourth review said FIX FIRST)

The fourth review found 2 high, 3 medium and 12 low; the round applies the
Lead's rulings T1–T10, one commit per group, on the same branch. The Bandit
finding of CI on `8d67da6` (run 48223679508, the `security` job): B613 —
`_BIDI_CONTROLS` held the nine bidirectional controls as LITERAL characters
in `travelbook/contracts/checks.py:29`. Fixed by `5a06ed1`: the nine
controls written as escapes, exactly PR-08's rule (the lane's copy had held
eight — U+202C was missing and is added there). CI on `5a06ed1`: run
48228633075.

- T1 (H1, two workers overlap and the round never gets its review): the
  write handler re-reads `manuscripts_in_force(plan)` after its own write
  and decides the round's end on that view. Committed by the interrupted
  round as `8385823` and verified against the ruling by this round. Tests:
  `test_two_overlapping_first_writes_still_ask_for_the_review`,
  `test_two_overlapping_repairs_still_ask_for_the_round_s_review` (the
  `on_call` interleaving, a repair finishing during the other's call).
- T2 (H2, the way out of a proven block does not work): `still_missing` is
  the review of the words in force. Committed as `ffef8ba`, verified.
  Test: `test_the_protection_removed_the_block_does_not_follow_to_the_next_revision`.
- T3 (M1, another layer's job becomes the state): `flow_status` filters
  `running`, `failed` and `latest` by this layer's `OPERATIONS` and reads
  the queue through `jobs_of(trip)`. Committed as `4e82d88`, verified.
  Test: `test_another_operation_s_jobs_are_not_the_manuscript_s`.
- T4 (M2, a same-words repair that changes citations): every block's
  `source_refs` enter `text_hash`, so a citation-only change gets its own
  review; `approve` opens only for `ready` or `blocked`; ADR-0047 records
  that this reverses the second review's note. Commit `ec07c7d`. Test:
  `test_a_repair_that_only_adds_its_citation_gets_its_own_review`
  (seen red without the fix: only one review row existed).
- T5 (M3): `normalize` drops every character of the category Cf before the
  comparison. Commit `ad75413`. Tests: the soft hyphen in
  `test_what_an_exact_quote_is` and the joiner case of
  `test_an_invented_quote_is_proven_when_the_quote_is_not_in_the_original`
  (both seen red without the fix).
- T8 (the stand-in replays per job, not per run): `job.attempts` enters the
  replay key. Commit `6850551`. Test:
  `test_a_retry_of_a_job_is_answered_anew_even_when_a_run_stored_an_answer`
  (seen red without the fix: the retry replayed the stored answer); the
  missing-protected page test feeds its answers per run now.
- T9 (the lows), commit `fe29e54`: L1 one filter (`_open_remarks`) is the
  gate's list and the page names the same ids; L2 a bare float
  `acknowledge_issues=1.5` is 400 (service and API, red seen); L3 `approve`
  and the state take the review of the words (`review_of_words`), the state
  settles a text back to earlier words on that review's decision read with
  every repair made (red seen:
  `test_the_approval_of_a_text_back_to_earlier_words_binds_that_review`);
  L4 a same-words second repair does not stall with
  `L5_MAX_REPAIRS_PER_UNIT` of 2 (`test_a_same_words_second_repair_does_not_stall_the_round`);
  L5 the constraint checks an array of STRINGS (model and migration 0003
  through `db.json_array_of_strings` — `jsonb_path_exists`, for a CHECK of
  PostgreSQL holds no subquery), tests forward and reverse (red seen: the
  first version of the test tripped the trip+revision uniqueness, so the
  reverse row is made for another trip);
  L8 `error.details` guarded where a 409 may carry no details; L9 the words
  of an answer another unit cites are no invention — the comparison is with
  every `source.originals` (red seen:
  `test_a_quote_of_an_answer_another_unit_cites_is_no_invention`);
  L11 the nine bidirectional controls, one test for each
  (`test_each_bidirectional_control_is_refused`); L12 `flow_status`
  honours `revision` (test), a paused step is named with its action (test,
  red seen), the round's ask tolerates a 409 of a retry another step won
  and re-reads the job (test), the local `named` that shadowed the import
  is renamed.
- T6 (E6, the construction test cannot fail): a title set in quotation
  marks is written through the writer's road and the test demands the
  refusal at the write or a naming issue of the review — it fails were the
  writer to store it and the code to say nothing. Commit `d6711c1`.
- T7 (E4, the stand-in pinned to main, as far as this lane can): the
  stand-in pinned by literals copied from main — the values of `Status` in
  their order, `FIELDS` in its order, `retry` per status, `enqueue`
  answering the same job with `made` false in every status. Commit
  `f2e93c3`. Known-not-done on this lane: the real-runner flow test (plan,
  write, review, approve through `travelbook.jobs.runner`), the T1 race on
  the real runner, and the shape test `tests/test_jobs_standin_shape.py`
  parametrized over the real services and the stand-in.
- T10: the records — ADR-0047 trued (the payload and the result are no
  hook; `flow_status` reads `jobs_of(trip)` and counts from its rows; the
  integration item 2 is done on this lane; the ask of a round tolerates the
  409 of a retry another step won), the stale-review comments of `flow.py`
  trued, this README and `PROGRESS.md`. This records commit is the head of
  the round.

## Fifth round: the rulings U1–U11 (the fifth review said FIX FIRST, small)

The fifth review found 0 high, 2 medium and 9 low; the round applies the
Lead's rulings U1–U11, one commit per ruling, on the same branch, each test
written first and seen red where a code change or a missing proof is the
point.

- U1 `2103ce2` (MEDIUM 1, a ready text could not be approved from the page
  when a protected source is cited): `_open_remarks` excludes the cured rows
  — what a repair has since cited, or what the words of the text answer —
  and the gate reads the state's own list, so the page and the gate name the
  same places by one filter. Test:
  `test_a_text_ready_while_the_review_remarked_a_source_the_book_cites_is_approved`
  (red seen: the remark stood in `remarks` while the state was ready).
- U2 `adfd760` (MEDIUM 2, the records sent the rebase astray): ADR-0047's
  integration item 8 and this README's "What is left open" say the person's
  retry is never taken from the runner's `retryable` for a 422 — on main a
  422 is `retryable: False`.
- U3 `2dc77cc` (LOW 1, the stall): `decide` takes `in_force`, and a unit
  whose write answers the review has no room for a second repair of that
  same review — the job would exist already and nothing would run; the
  review's own `missing` list is re-read from the rows (`_still_missing`)
  at every deciding. Tests: `test_a_same_words_second_repair_does_not_stall_the_round`
  rewritten to meet the stall (red seen: the round stood `waiting` with
  nothing left to run) and
  `test_a_repair_that_moves_the_words_brings_the_round_its_own_review`
  (the round's other shape, kept green before and after).
- U4 `c2b4f8d` (LOW 2): `text_hash` sorts what each block cites — their
  order is no part of what the text says. Test:
  `test_a_reordering_of_a_block_s_citations_costs_no_review` (red seen: a
  second paid review).
- U5 `b7a3cb1` (LOW 3): the re-read of the round's ask answers the job as
  the enqueue held it when the runner no longer reports it (a 409 for a
  moved revision), instead of a `StopIteration`. Test:
  `test_the_round_s_ask_is_answered_when_the_revision_moved_under_the_retry`
  (red seen: the `StopIteration` at the re-read).
- U6 `aca1cb9` (LOW 4): `flow_status(trip, revision=N)` keeps the runner's
  running rows — main's carry no revision, for what runs now runs for the
  revision in force. Test: `test_a_running_job_counts_for_the_revision_the_ask_names`
  (red seen: `('done', None, 0)`).
- U7 `c95bf4f` (LOW 5): the state's ask of the jobs is narrowed in the
  question — the stand-in's `jobs_of` takes `operation`, `flow_status`
  passes this layer's `OPERATIONS`, and ADR-0047 records that a filter by
  operation is asked for of PR-05's `jobs_of` at the rebase. Test:
  `test_the_ask_of_the_jobs_is_narrowed_to_this_layer_s_steps`.
- U8 `d867b05` (LOW 6): the failing insert of the acknowledgement
  constraint test runs in its own `transaction.atomic()`; the unapply of
  0003 is tested (`test_0003_unapplies_and_applies_again` — back to
  `0002_manuscript`, the acknowledgement constraint gone, at the head
  again). The unapply test was green immediately: it proves the reverse
  migration, it changes no code.
- U10 `f253006` (LOW 8, two proofs of what the page holds): a confirmation
  whose list of places was tampered into what is no whole number ("²")
  reads as none named, approves nothing and records nothing
  (`test_the_confirmation_that_names_what_is_no_place_approves_nothing`);
  a conflict that carries no details at all is read as the trip having
  changed, in the page's own words
  (`test_a_conflict_that_says_nothing_is_read_as_the_trip_having_changed`).
  Both green immediately: proofs, no code change.
- U11 `3ffe123` (LOW 9): ADR-0047's integration item 9 says the truth of
  today — a review call whose storing failed is paid again on a retry; the
  checkpoint is main's `jobs.checkpoint` and is built at the rebase onto
  the real runner.
- U9 (LOW 7, the records, last): ADR-0047 item 4's first half trued (the
  ask is under the same key while the words and their citations are the
  ones read, under the round's own key once a repair has moved them), the
  second review's note named by its own answer (3), the counts of the
  reviews and this round's proof (369 passed on the nine files) in the
  Consequences, the comment of `review_flow_handler` trued (a citing
  repair changes the hash of words and citations, and these words may be
  an earlier review's), `PROGRESS.md` (the fourth round's two claims
  trued, this round added), this section.

## The rebase onto PR-17 (`d8634b2`) and the integration round (2026-12-09)

The 47 own commits of the lane were replayed onto the approved head of
PR-17 (`git rebase --onto d8634b2 94bbe19`); in every conflict PR-17's
final code won and PR-18's own edit was re-applied by hand. What the merge
had silently lost and the round restored: PR-17's text version of a part on
the page (`07881c2`); the writer's map of the evidence names, the
observation read and the `Iterable` import (`e427f08`); the flow's plan and
unit handlers stamp the snapshot as PR-17's handlers do (`069e295`). PR-17's
own test files carry additions only — no assertion of PR-17's was changed.

The integration items, one commit each, in the order of the review:

- Item 1 `2efa013`: T7's three owed tests, the shape test first
  (`tests/test_jobs_standin_shape.py`), with the stand-in mirroring main
  where it drifted — the `failed` rows newest finished first with ties in
  the order the rows were made (a creation sequence stands in for the pk;
  `dcab9f8`), the runner's automatic retry of a retryable failure until the
  attempts are used up, `revision_advanced` leaving a running row to the
  fence of the runner, and `retry` of another trip's job a 404. The
  flow and page tests that stood on the old behaviour were trued
  (`4fbce56`, `cbdec2d`).
- Item 4 `dea41bf`: `contracts/quotes.py` whole from PR-17, pinned by a
  contract test (Cf dropped in `normalize`, one word with a letter is a
  quotation, the four signatures).
- Item 5 `dec6581`: the writer's next version never reaches the review; the
  review's version stays two SHA-256 hashes joined by a `+` (the CHECK of
  the record).
- Item 6 `e427f08`: the review's own next version, `l5_review.v2.md`, one
  line in the versions baseline; its identity is hashed over the copied
  text, the separator and the next version and still matches the CHECK.
- Item 7 `eb60173`: the fixtures that stored an invented quotation through
  the writer became hand-built rows (the writer refuses such words at the
  write now) — PE-19 and the flow's quotation case, `a_failed_review` on
  the page, whose repair keeps the words by hand before the round's own
  review proves them again; T6's second half takes the refusal branch.
- Item 9 `459fa1a`: one copy of `unstorable` and `named` in
  `contracts/checks.py` — the early duplicate the merge carried is gone
  (`core.text` is its home when PR-08 lands).
- Item 10 `df49bca`: R2 — a review is keyed on the words and the citations,
  never on `Manuscript.id`; the changed-text check compares the hash of the
  text in force, and the same words written again from another input are
  answered by the kept review (seen red against the row check).
- Item 8 (`write_validation.py:197` under S1 with
  `tests/test_editorial_write.py:672-680` flipped) came with the base: the
  file stands as PR-17's lows round left it — no separate commit.
- The Lead's order of the round: items 2, 3, 11 and 12 are NOT done here.
  They are ruled against the REAL runner of main (PR-05) in the next round;
  the stand-in holds the paths until then.

The proof of this final head, one pytest process at a time: the review's
six files — 296 passed, exit 0; PR-17's six files unchanged (`test_editorial_write`,
`test_editorial_written`, `test_editorial_apply`, `test_editorial_plan`,
`test_editorial_input`, `test_editorial_write_input`) — 391 passed, exit 0;
`test_jobs_standin_shape.py test_surface.py test_architecture.py
test_migrations.py` — 60 passed, exit 0 (twice); ruff check, ruff format
--check, `makemigrations --check --dry-run` ("No changes detected"), the two
engineering-kit commands — exit 0 each, kit PASS. `tests/test_jobs_worker.py`
and `tests/test_jobs_services.py` are main's files and are not on this lane.
Full suite: not run locally, for CI. The head after the round: `cca19cf`
(62 own commits on `d8634b2`).

## The move onto PR-17's final head `361572a` (2026-12-10)

The lane stood on `809f259` (the catch-up head of 2026-12-09) at `02be1cb`
with 68 own commits (the handoff said 67 — the count is 68, all `PR-18:`,
no merge in the range). Backup first: branch `tb/backup-pr-18-pre-c17-final`
at `02be1cb`. Then
`git -c core.attributesFile=<workspace>/zcode-env/union-attributes.txt rebase --onto 361572a 809f259`:
68 picks replayed, 68 after — no pick became empty, none skipped, no
conflict stopped the rebase. New head `04b04e9`; `361572a` an ancestor;
every subject in `361572a..HEAD` carries `PR-18:`.

Why nothing stopped: PR-18's own commits never touched `handlers.py`,
`write_handlers.py`, `tests/test_editorial_jobs.py` — and on the new head
those files, with `tests/test_editorial_written.py`,
`tests/test_editorial_apply.py` and `docs/evidence/pr-17/README.md`, are
byte-identical to `361572a` (`git diff 361572a HEAD` over each empty). So
PR-17's fix round stands whole: the plan handler without the transaction
guard (the guard was PR-16's to carry), `still_held` the lease and the
revision in the writing handler, the checkpoint under the prompt version.
`manuscript.py` carries both sides: PR-17's fence and `_kept_answer`
(a kept answer of another input or another prompt version is not kept) and
PR-18's `answers` parameter of `apply_write`/`write_unit` and
`manuscript_view_of`.

The union attributes merged `PROGRESS.md` and `docs/decisions.md` silently;
by hand afterwards: the Completed-PRs table had kept both sides' rows (two
PR-17 rows, two PR-18 rows) and the Decisions/deviations section a stale
copy of the summary paragraph — the base's final PR-17 row and its amended
paragraph stay, the lane's carried copies are dropped, the lane's own PR-18
row stays: one row per PR, ADR-0046 once, no duplicated heading, no
duplicated `lanes/` row.

The names PR-18's own modules import from `travelbook.editorial`,
`travelbook.jobs`, `travelbook.gateway`, `travelbook.contracts` were
checked against `361572a` — all exist with the same spelling (`assembly`,
`handlers.SnapshotSource/plan_handler`, `models`' plan rows, `refs`,
`services.current_plan/plan_in_force/…`, `snapshot`, `texts`,
`write_validation`, `validation`, `writing`'s inputs and `prompt_version`,
`jobs.interface.Handler/Job`, `jobs.services.checkpoint/lease_is_ours`,
`jobs.registry.register`, `catalog.registry.entries`,
`gateway.interface.Completer/Prompt`, `gateway.runtime.default_completer/mode`,
`contracts.checks/loader/problems/quotes` whole). The six names the base
lacks are this PR's own additions, present here: `models.Review`,
`models.Approval`, `writing.citable_of`, `writing.EVIDENCE_NAMES`,
`writing.NEXT_SEPARATOR`, `writing.observation_record`.
`manage.py check` — exit 0.

The two tests of `tests/test_editorial_jobs.py` that were red on the old
lane state (`test_a_budget_refusal_pauses_the_job_and_keeps_no_failure_of_the_plan`,
`test_in_live_mode_the_process_starts_and_pays_nothing` —
`RuntimeError: A handler of the plan runs outside a transaction.`,
`handlers.py:70`) are green on the new base: the file was seen red (2
failed, `lanes/t2.sh`) before the move and passed whole after. The proof of
the final state, one pytest process: the four files of the move
(`test_editorial_jobs`, `test_editorial_written`, `test_editorial_review`,
`test_editorial_apply`) → 184 passed, exit 0; `ruff check .`, `ruff format
--check .` (265 files), `makemigrations --check --dry-run` ("No changes
detected") and the two engineering-kit commands (35 tests OK; kit PASS,
305 files hygiene-scanned) — exit 0 each. Full suite: not run locally,
for CI.

## What is left open

- Owed to the next round, against the real runner of main (PR-05), by the
  Lead's order: item 2 — the paused job (a status of the manuscript's own,
  the runner's reason, `resume(trip, job_id)`, the stand-in's `resume`
  mirroring main); item 3 — the checkpoint of the review's paid call (main's
  `jobs.checkpoint`; today a review call whose storing failed is paid again
  on a retry) and the person's retry never taken from the runner's flag for
  a 422; item 11 — `register_handlers` from the app's `ready()`; item 12 —
  `jobs_of` filtered by operation.
- The hooks shaped for the stand-ins that remain until that round:
  `services._close_interview`, `flow.jobs()`, `editorial.idempotency`;
  `retryable` read from the runner for the runner's own automatic retry
  alone -- the person's retry of a refused output is never taken from it,
  for on main a 422 is `retryable: False` (`UNRETRYABLE` of this lane
  stands until then).
- Known-not-done on this lane (T7): the real-runner flow test and the T1
  race on the real runner (`tests/test_jobs_standin_shape.py` exists and is
  green; the three paths it holds run against the mirrored stand-in).
- PR-17's rebase ledger, all done: `contracts/quotes.py` whole; the writer's
  refusal rule with the lane fixtures hand-built; `write_validation.py:197`
  under S1 with the write test flipped (with the base); one copy of
  `unstorable` and `named`.
- PE-21 stays `not_run` for the model (offline orchestration test only).
- No live call was made; nothing here proves factual truth of a text.
