# PR-14 evidence

The lane `lanes/B14` held PR-14 through its reviews and fix rounds on
2026-12-09 (`tb/pr-14-adaptive-actions`, head `df7900dc`, its base
`921850eb`); this head is the move onto `main`, in `lanes/B14M` on
`tb/pr-14-on-main`. The lane's own evidence is inside this file as it was
read then, trued to the present tense of this head; section 8, "The move
onto `main`", is what holds on this head. Where an earlier passage and the
last one differ, the last one is the truth. Commands for the lane ran
through `lanes/t.sh` against its own database; the commands of section 8
run through the lane wrapper `lanes/t2.sh B14M` against `lane_b14m`
(PostgreSQL 16, pytest-django), always one pytest process at a time.
Nothing here contains secrets, server addresses or personal paths. No live
model call was made on either head: the gateway is stood in for by
`tests.l1.Gateway` and `tests.l3.Repairing`, which run the validators the
layer gave them, exactly as `gateway.complete` would; the branch's targeted
call is driven by the real runner (under `JOBS_EAGER` the delivery at the
commit claims the job, runs its handler and finishes it).

## 1. The lane (the rounds of 2026-12-09)

No dependency changed. The handoff's contracts of L3 and L4 and their
runtime prompts stand as they were copied in PR-03; their SHA-256 is
compared with the baseline by `tests/test_contracts.py`, which still
passes. Four migrations exist after the three rounds. On the lane they were
`travelbook/interview/migrations/0004_dispatch.py` (the rows
`interview.Dispatch` and `interview.Invite`, and the moments
`stopped_at`/`resumed_at` of the session, round 1);
`travelbook/interview/migrations/0005_answer_given_while_stopped.py` and
`travelbook/knowledge/migrations/0007_plan_branched_from_plan_kind_and_more.py`
(round 2: the mark where the words were given; the branch plan's `kind` and
`branched_from`); `travelbook/knowledge/migrations/0008_remove_plan_knowledge_plan_branch_and_more.py`
(round 3: the constraint `knowledge_plan_branch` admits a failed targeted
attempt, which is stamped as a branch and names no plan it departed from).
On this head they are the interview app's `0013_dispatch`,
`0014_answer_given_while_stopped`, `0015_plan_branched_from_plan_kind_and_more`
and `0016_remove_plan_interview_plan_branch_and_more` after main's `0012`,
with the same tables, columns, constraints and triggers; the constraint is
`interview_plan_branch`. The reversibility of `0013` is proven by
`tests/test_migrations.py`
(`test_the_dispatch_migration_goes_forward_and_back`). The lane's
regression of the rounds ran against its own numbers, kept in the lane's
history; the numbers that stand for this pull request are section 8's.

## 2. What the tests of the pull request prove

50 tests in `tests/test_interview_actions.py` and 28 in
`tests/test_l3_branch.py` on the lane (56 and 30 on this head, the later
counted in section 8). What they prove, beyond rounds 1 and 2 (AC11, AC12
-- kept unchanged): a prompt that waits is served before a branch says wait,
while the call is on its way and after it has answered, and what the
dispatch closed (a skipped stage, a finished interview) is not served; one
predicate of "an action that took effect" is used by every reader, and a
`create_funnel` refused `cap` or `after_stop` that named a replacement
leaves the root in the walk, a refused `close_topic` leaves the topic open;
a dead branch -- a job that has ended for good -- takes each kind of
fallback (switch, close, invitation, branch) once, with the counters back
and the refusal traced once; a fallback branch names a goal of its own, and
an identical fallback after a final failure is refused on the trace with no
new attempt (`jobs.retry` is asked only for a job a stop canceled -- Z4); a
branch paused for the budget, or failed with a retry already scheduled,
keeps the dispatch waiting, and the waiting 409 `branch_pending` carries
the job's status in its details (Z8); a branch funnel that already holds
interactions is never started again -- the identical ask gives up
`already_started`, its reservation given back (Z1); two branches about one
scope whose goals differ make two calls and two funnels, at the handler and
through the dispatch (Z1); the depth of a branch follows the execution
parent -- a real depth-2 branch is made from the extraction's own answers,
and a third level is refused `too_deep` with no row made by hand; a branch
plan is marked as a branch, with the plan it departed from, and `latest()`
and `overview()` read the plans of the whole trip only -- a failed targeted
attempt is stamped as a branch (a row without `branched_from`) and is not
the failure the page names (Z2); the caps hold at their defaults -- two
branches walked whole (four extra steps each), ten extra steps spent with
two clarifications, and the third clarification and the third branch refused
`cap`; the stop's order is forced in both directions (two sequential
scripts, each order proven -- the rows' locks take two transactions one
after the other); the words given while the interview was stopped carry the
mark written where they were stored, it survives another stop and resume,
and the words given while open carry none and propose freely; a re-plan
mid-branch releases the branch's unshown extra steps; the branch's refusal
is traced once, and every prompt of the branch -- the second as well as the
first -- names the branch and carries the state's `remaining` (Z5); a hero
whose photo is gone refuses the call with a name (`branch_input`, 422)
before anything is sent, the absence of the scope, the goal or the parent
is the same named 422 and the job fails once, not retried (Z6); a canceled
job pays nothing -- the lease before the call -- and a checkpointed
redelivery asks once (the answer kept with the job before the write -- Z3);
a branch funnel is refused the plan's local id (`branch_local_id`), and
`funnel:<id>` names the branch's own funnel even when a later plan takes
the same name; the call is sent the goal and the memory parent and refuses
their absence; every refusal of the dispatch has its test
(`unknown_action`, `unknown_target`, `already_started`, `shows_nothing`,
`not_in_progress`, `no_question`, `no_parent`); `resumed_at` is written
where the stop was; an invitation is written once and answered once. On the
branch job itself: the branch planned as its own plan (nobody's plan in
force, superseding nothing, marked as a branch), a redelivery that asks
once, the versions deciding what is asked again, a branch of another scope
refused (`branch_scope`), a branch funnel named like the plan's refused, no
backlog and no trip context in a branch, the answer checked against the
trip, the whole road through the real runner, the budget refusing the call
-> the job paused, a revision the trip left -> 409 and nothing kept, a
failure kept for the branch (stamped as a branch), a branch without the
plan it departed from refused with a name (`branch_without_plan`), and the
table's two constraints -- an accepted branch names the plan it departed
from, a root names none, a failed targeted attempt is the branch that names
none, and no third kind -- pinned by tests (Z9).

## 3. The lane's regression (its own selection)

The seventeen files of the move on the lane's head ran through `lanes/t.sh`:
431 passed in 421.85 seconds on the lane, exit 0 (the interview's own tests
unchanged). The lane's full suite was not run locally, for CI (the rule of
2026-12-08 22:10); the docker smoke's red first run of round 1 (CI run
48256466175, re-run green) was recorded as a timing flake. The static
commands of the lane ran clean on the lane's head: `ruff check`,
`ruff format --check`, `makemigrations --check --dry-run`, and the two
commands of the engineering kit.

## 4. The lows round (the lane, 2026-12-09, the Lead's rulings N1–N8)

One commit per ruling on the lane, records last. No code changed for N1
(its two tests only); N2, N5, N6 and N7 are small code changes with their
tests; N3 and N8 are the lane's records; N4 is a test and a record.

What was proven, and how it was seen red first:

- N1 (the stop path had no test): a stop cancels the paused job of a
  waiting branch, its reservation back, `after_stop` at the branch's own
  position on the trace; and the identical ask after the resume retries
  that one canceled row once, no second job row. Red first under the
  mutation the reviewer named -- `actions.py:581-585` and `:759-760`
  commented out: the job stayed `paused` and the re-ask was refused
  `branch_failed` -- then green restored.
- N2 (the residual of Z4): `jobs.retry` is asked only when the newest
  dispatch of that job in this session carries `after_stop` at its own
  position; a job canceled through the jobs API (PR-05's cancel writes the
  same status a stop's cancel writes) is refused `branch_failed`, one job
  row, no second paid call.
- N5 (Z6's remainder): `"scope"` joined the loop of the refused askings;
  and a scope that is there and names nothing -- the bare `ValueError` the
  runner retried -- is now the named 422 `branch_input`. Red: the
  `ValueError` escaped and the job was retried.
- N6 (a side effect of Z1): `branch_of_funnel`, `_funnel_of` and
  `_depth_of` all filter by `TOOK_EFFECT`; a re-ask that took no effect is
  not read as the branch of the funnel.
- N7 (`_switch`): a switch takes its funnel from the plan in force, never
  from a branch that shares the local id.
- N4 (the rollback): the migration that carries the looser constraint is
  proven reversible on an empty database, both ways with nothing left to
  run. Recorded: roll back the code, leave it in place -- its reverse would
  re-add the stricter constraint, which the failed targeted attempts the
  code writes violate, and such rows can neither be removed nor updated
  while the trip is active.

## 5. Known limitations (stated, not hidden)

- The dispatch acts only when the interview is fetched: an extraction's
  action that lands on a stopped or finished session is simply never taken
  (the dispatch runs in `interaction`, which shows nothing then) until a
  person explicitly resumes; nothing of the interview reopens on its own.
  Words given while the session was stopped carry the mark written where
  they were stored, and their action is refused `after_stop` at its
  dispatch -- whatever stops and resumes came between.
- An invitation is displayed once and never repeated: the person who misses
  the moment can still tell a story at any time (the story form is
  universal); a clarification is not a question of the plan and is not
  answered through the answer path -- its answer is the words that follow
  it.
- The 409 `branch_pending` is a new waiting state; the page learns it the
  way it learns the barriers (the integration item recorded in ADR-0043) --
  and it is answered only for a session with no prompt waiting. Its details
  carry the job's status: a paused job holds the interview on the waiting
  screen until a person resumes it.
- The targeted call is registered by the interview app through the MAKER of
  the completer (`l3_targeted.register_targeted_maker`); the completer is
  built once, at the first branch job, in a worker. On this head nothing
  live is called (offline it answers from fixtures), and the handlers of
  the initial `l3` plan are registered at integration, not here. The
  branch's handler lives in `travelbook.interview.l3_targeted` on this
  head, a module of its own, because it takes the fence of the runner
  (`lease_is_ours`, `checkpoint`) -- the rule that forbids `jobs.services`
  in `l3_job` stands unchanged (Z3).
- A branch whose payload names a hero whose photo has been removed ends its
  job failed and named (`branch_input`) and the dispatch takes its
  fallback; the same refusal names a scope that is no longer in force, and
  a payload without the scope, the goal or the parent.
- The reuse of an applied branch plan is keyed by the input manifest -- the
  grouping, the scope, the language, and, for a branch, the goal and the
  memory parent the dispatch asked it under (Z1) -- and the versions. Two
  branches about one scope whose goals differ ask two calls; a second,
  identical ask finds the one plan, and its funnel is never started twice.
- `skip_stage` gives no step back: the skipped prompt was displayed, and a
  prompt that was shown counts as shown. The steps that are released are
  the reserved ones that were never shown (a re-plan, a funnel's end). What
  a stop takes away is what the dispatch still held -- an invitation that
  waited is never displayed, and a branch that never started gives its
  reservation back: its slot and its extra steps -- and its job is
  canceled, nothing paid for a funnel nobody will be asked about.

## 6. The lane's codes and checks of the round

The lane's commands and its red-first counts are in the lane's history
(`lanes/B14/docs/evidence/pr-14/README.md`), kept whole: five red-first
mutation runs, one test renamed and widened (N5), one file reflowed by the
formatter, nothing weakened.

## 7. The seam of the branch's module

`tests/test_l3_architecture.py` pins the seam on this head as it did on the
lane: the branch's handler lives in a module of its own, the interview app
registers it (`register_targeted_maker`), and the module map of the base
still forbids `travelbook.jobs.services` and `travelbook.jobs.registry` in
`l3_job` -- the rule's text at the `jobs.services` line is unchanged byte
for byte; the differences on this head are the moved module's own
additions, not a loosening of the rule.

## 8. The move onto `main` (2026-12-11)

The lane's head `df7900dc` stood on its old base (from `921850eb` onward),
with the heads of `main` merged in as they came; a merge of `main`
(`d1152806`, PR-13's squash) into the lane would have conflicted broadly,
so the lane's own code and tests were applied on `main` instead, as one
commit, `aa164d2a` on `tb/pr-14-on-main`, 22 files, 5107 insertions, 74
deletions. The one edit point is `travelbook/interview/bridge.py`: every
module of the dispatch imports from the interview app there.
`interview/actions.py` is the lane head's verbatim (953 lines);
`l3_targeted.py` is moved into the interview app (the targeted call of L3
plans a branch, and the handler is the module's own); `planning`, `l3`,
`l3_job`, `l4`, `rules`, `apps`, `models` and `services` carry PR-14's
deltas onto main's versions; `jobs.services` gains `lease_is_ours`, the
fence the branch's handler asks before it pays. The lane's `interview/0004`
and `0005` and the knowledge app's `0007` and `0008` become the interview
app's `0013`–`0016` after main's `0012`, same tables, columns, constraints
and triggers; `interview_plan_branch` is the constraint of the branch plan
here. The start's `ready` of the interview app registers three operations:
`l3` the plan, `l4` the extraction, and since PR-14 `l3_targeted` the
branch, given the maker of the completer, never a built one.

Two rules of `main` the lane's base lacked were met on the move, and the
carry tests that named the lane's own rules were trued to them
(`0f6530e5`, `1fc39f2f`), nothing weakened:

1. The kit's paid calls run outside a transaction: the runs carry the
   start's registration (`apps.ready()`), and the handlers refuse a paid
   call inside one (`pytestmark` on the moved and the new tests;
   `stop()`'s moments were proven red first by removing the write of
   `stopped_at` and restoring it).
2. The budget of the revision in force bounds the plan itself: a plan over
   the cap of the revision in force is out of force (`stale_cause` ==
   `"cap"`), the interview refuses before it displays anything
   (`plan_stale`, 409, `details` with the cause), and a switch that names a
   funnel of the stale plan is refused for what this call was shown -- the
   test
   `test_a_switch_does_not_walk_the_funnel_of_a_branch_the_budget_refused`,
   which on the lane walked the branch's funnel unbounded, now asserts
   `main`'s rule instead.

The proof on this head, one pytest process at a time through the lane
wrapper (`bash lanes/t2.sh B14M ... -q`) against `lane_b14m`, each exit 0:

```
tests/test_interview_actions.py                        56 passed in 114.22s
tests/test_l3_branch.py                                30 passed in 38.68s
tests/test_interview_stop.py                           37 passed in 50.62s
tests/test_interview_actions.py::test_a_switch_...      1 passed (after formatting)
tests/test_l3_architecture.py                           9 passed in 0.61s
tests/test_l3_job.py tests/test_l4_start.py            56 passed in 48.93s
tests/test_l4_job.py                                   39 passed in 77.48s
tests/test_migrations.py                                8 passed in 23.71s
tests/test_interview_budget.py tests/test_interview_session.py
tests/test_interview_contract.py tests/test_l4_records.py
tests/test_architecture.py                            190 passed in 218.46s
```

(The later runs and their timings repeat a number already counted: the
trued actions test is inside its 56, and the registry-trued l3/l4 files
inside theirs. The counts that stand: 56 + 30 + 37 + 9 + 56 + 39 + 8 +
190 = 425 tests, all green.) Static checks on the head, all exit 0:

```
python -m ruff check .                          -> All checks passed!
python -m ruff format --check .                 -> 336 files already formatted
python manage.py makemigrations --check --dry-run -> No changes detected
```

The records of the head: ADR-0044 (this pull request's record, its last
passage the move), this file, and the PROGRESS.md row of the pull request.
The lane's backups (`tb/pr-14-adaptive-actions` at `df7900dc`) stand as
they were; nothing on `main` was touched by the move except the lane's own
commits.