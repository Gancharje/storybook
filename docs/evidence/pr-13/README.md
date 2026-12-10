# PR-13 evidence

Commands run on the development machine (Windows x64) on 2026-12-08 and
2026-12-09 against the lane's own database (`lane_b13`, PostgreSQL 16 on
`127.0.0.1:5433`), through the lane wrapper. Nothing here contains secrets,
server addresses or personal paths. No live model call was made: the gateway
is stood in for by `tests.l1.Gateway` and `tests.l2.Model`, which run the
validators the layer gave them, exactly as `gateway.complete` would.

Sections 1–6 are the pre-integration lane: its base carried PR-05, PR-06 and
PR-07 as their contracts only, so the runner, the gateway and the budget
those sections speak of are not on this head. The passage at the end --
section 7, the integration onto PR-11's head -- is what holds on this head.

The code of the four fix rounds stands in the commits up to `68f945c` (the
third round runs `9a36e45` … `9c77e32`: one commit per ruling N1–N14 of the
second review, then the lint of the round's own files, then those records;
the fourth runs `d5b3cc7` … `68f945c`: one commit per ruling X1–X7 of the
Lead's rulings on the third review, then the lint of the round's own files,
then these records). The third round changed `travelbook/knowledge/l4.py`,
`l4_job.py`, one docstring of `models.py`, `travelbook/jobs/services.py`,
`jobs/interface.py`, `jobs/runner.py` and the tests. The fourth changed
`knowledge/l4_job.py`, `jobs/services.py`, `jobs/interface.py`,
`jobs/runner.py`, the stand-in `tests/l4.py` and the tests. No module moved
and no migration number changed (A21 stays its own round). Nothing was added
to `docs/dependencies.md`: the dependencies of PR-13 (base, PR-11, PR-07)
are what they were.

## 1. Environment

No dependency changed. The handoff's contract of L4 (`l4.schema.json`) and
its runtime prompt (`prompts/l4.md`) stand as they were copied in PR-03;
their SHA-256 is compared with the baseline by `tests/test_contracts.py`,
which still passes. One database migration:
`travelbook/knowledge/migrations/0006_extraction.py` (depends only on
`knowledge 0005_plan_funnels` — the unneeded `trips 0002_asset`
dependency was removed in the second round).

## 2. The tests of this pull request (final head)

```
bash lanes/t.sh B13 tests/test_l4_job.py tests/test_l4_validate.py \
     tests/test_l4_records.py -q -p no:cacheprovider
85 passed in 135.68s                                  exit 0
```

(`test_l4_job.py` 30, `test_l4_validate.py` 21, `test_l4_records.py` 34.)

What they prove (the acceptance of the card, and the review's A1–A19 with
the third review's N1–N14 and the fourth round's X1–X7): the input built
from real records and the hash
of what a run covers; the uncovered answers are exactly those no applied
extraction lists; the exact excerpt (matching, one letter off, another
whitespace, an answer the claim does not cite, and a sentence the person
never said); local ids unresolved and declared twice; a memory of another
trip, an excluded memory, a wordless answer among a memory's originals or a
claim's sources, a merge that turns a held context photo into an event
photo, a retracted claim — each refused on the paid answer, nothing stored;
the retracted claim linked to a memory refused by the validator, where the
one repair sees it, and not by the store after it (N2); overlapping event
and context photos refused; the handoff's own `l4` example applied end to
end (memories before claims, the claim scoped to the memory of the same
response, requests citing what stands); a duplicate of a stored selection
left out and counted; the same fact from another answer enriching the
stored claim (a new evidence row, no second claim); a contradicting claim
linked with `supersedes`, nothing erased; a correction back to an earlier
value following `supersedes` to the claim in force, never enriching the
claim it stands behind (N13); a memory created and one extended keeping
everything it held; a memory without a photo preserved; a request stored as
a candidate of producer `L4`, an invalid one refused with nothing kept, a
type outside the allowed list named `type`; the action and fallbacks stored
with their references made canonical and never executed; the counts of
funnels, sessions and interactions unchanged; the answer of a chunk
checkpointed before the write, a redelivery after a dead worker paying
nothing again; two overlapping jobs — a funnel end and a story — paying for
the shared answers once: the younger job defers while the older live one
runs, the deferral is queued again with its attempts unchanged, and when it
runs its pending set is recomputed, the story answer applying after the
twin (N1); an answer the twin covered validated against the chunk as the
call was shown it, applied for what is new alone, never refused (N1); the
lease lost with a checkpoint present writing nothing, a lost lease
recording no refused group and no row of a failure (N3); a failure row true
— a refused checkpointed answer keeping its hash and its call, a refused
group carrying no call and its own hash as its identity (N6); a twin that
inserted between the check and the insert answered with what it wrote, and
a foreign integrity error raised as the defect it is (N4); a group that
fits no call refused `context_exceeded` before any call and recorded once
while the others proceed; the setting that cannot hold the system message
and the output named; a boundary without a configured model storing the
answers and saying why; `extraction_state` truthful (a scheduled retry is
pending, not failed; a stale newest job leaves what it named waiting behind
the failure that stands (N12)); the newest job of the state read once and
the claims of the memories in force read in one query (N12); the split of
the answers into chunks computed once for a run (N10); a boundary at a
stage enqueueing one job and a structured click none; a replay answering
with the state where the first answer made a job, the two members only, no
`next` among them (N11); the whole road once through the real runner. The
fourth round adds: a refused call keeping the id the gateway answered — the
failure row names it as it names a call that was answered (X1, N6c); a
request that is right except for its type refused with the one code `type`
(X2, A4); the road of an extraction held by the RUNNING attempt, whichever
job was made first — the older job re-delivered while a younger one is
mid-call defers, the road is free when the running lease has expired,
another operation or another trip never holds it (X4); the deferred outcome
pinned at the runner — the fence wins over the verdict, the checkpoint
survives a deferral, a handler that defers always consumes no attempt (X5);
the lease held on the run's first ask and lost on the ask before the write
(X6).

## 3. The cases of the handoff's evals (A6)

`tests/fixtures/handoff/l4/`: `pe-10.json` (a story with no event photo and
a contextual asset — the original preserved verbatim, the exact text
asserted, disjoint photos, no invented link), `pe-11.json` (a correction
stored with `supersedes`, nothing lost, no branch), `pe-12.json` (a story
after the stop saved verbatim, an embedded instruction treated as data,
nothing reopened — the example's own output run through the validator and
the store (N8)), `n05-negative.json` (an event photo without the evidence
of the episode — the host refuses what it can prove; the semantic reject
stays with QA, recorded here and in the ADR). The tests are in
`tests/test_l4_records.py` (`test_pe_10_…`, `test_pe_11_…`, `test_pe_12_…`,
`test_n05_…`).

## 4. Regression (the files the brief names)

```
bash lanes/t.sh B13 tests/test_interview_contract.py tests/test_settings.py \
     tests/test_contracts.py tests/test_l3_architecture.py \
     tests/test_architecture.py tests/test_migrations.py -q -p no:cacheprovider
368 passed, 1 skipped in 118.14s                      exit 0
bash lanes/t.sh B13 tests/test_jobs_services.py tests/test_jobs_worker.py \
     -q -p no:cacheprovider
1 failed, 137 passed in 185.07s                       exit 1
```

The one failure of the jobs files is
`test_the_heartbeat_keeps_the_lease_while_the_handler_runs`, the wall-clock
heartbeat test the round rules name environmental: it failed alone on the
clean head of the second round as well (confirmed there with the work
stashed), and it failed alone again on this round's final head (1 failed in
9.80s). It is never changed; it joins the integration list with N14 (the
jobs sync after PR-07 and a small fix pull request from main). Full suite:
not run locally, for CI.

## 5. Checks

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 291 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK                 exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS exit 0
```

## 6. Known limitations (stated, not hidden)

- The pending count of `extraction_state` is what the newest boundary named:
  an answer stored after the last boundary is counted at the boundary that
  ends its stage. `knowledge` may not import the interview (the module map
  of `tests/test_architecture.py`), so the count is read from the newest
  job's payload through `jobs.latest_with_payload`, the row read once.
- A response whose request cannot be stored refuses the whole output (the
  answers stay uncovered for the next boundary) -- the same rule PR-11
  applies to a chosen option, not a partial application.
- The semantic part of N05 (whether a photo belongs to the episode) is not
  built here: it stays with QA, recorded in the fixtures' README and in
  ADR-0042. The host refuses what it can prove (a photo that is not of the
  trip, an overlap with the held context photos).
- The action is stored, never dispatched (PR-14). The handlers of L1, L2
  and L3 are not registered on this lane. The rebase onto PR-10's and
  PR-11's moved layout is the Lead's (A21): this branch imports
  `knowledge.planning` (for the plan in force of the context) and
  `knowledge.l3` (interview/services, the plan barrier) on the two lines
  named in the report, and adds `knowledge/0006_extraction.py`.
- What is still paid for twice, told plainly (N5, told in ADR-0042 as
  well): a death while the call runs, or between its return and the
  checkpoint, pays the chunk again on the redelivery; the checkpoint is
  kept with the job, so a chunk a cancelled or terminal job paid for is
  paid again by the next boundary. Only a provider-side key for the same
  answers closes this.

## 7. The integration onto PR-11's head (2026-12-09)

The lane's 40 own commits after the last foreign commit `8c58134` were moved
onto `40b84a9`, the head PR-11 had when the round began, by cherry-pick (the
lane's history after `8c58134` holds two merge commits of other lanes'
heads, which a rebase would replay as its own): 39 applied, one --
`d4a1cd95` (the lint of the fourth round) -- became empty, its only file
being
`tests/test_jobs_services.py`, which the base does not carry. The
dropped-before-the-move commits: two merges (the heads of PR-07 and of the
early PR-11), one PR-05, two PR-06, six PR-07, two PROGRESS records commits
and one CI commit of other lanes. Records were re-told after each pick where
the two histories met, the base's records standing for its sections.

The base carries PR-05, PR-06 and PR-07 only as far as their contracts
(`jobs/interface.py`, `gateway/interface.py`): the runner, the gateway and
the budget are not in it, as PR-10's and PR-11's records say of their own
heads. On it the planner lives in `travelbook.interview`, and the module map
lets `interview` read `knowledge`, never the reverse -- so L4 moved with the
planner: `interview/l4.py`, `interview/l4_job.py`, the row
`interview.Extraction`, the migration `interview/0012_extraction` after the
session's `0011` (the table `interview_extraction`, its constraints and
index `interview_extraction_*`, the written-once trigger this app's own
function of `0002`). The trip's records are read through `knowledge.services`
(`claims_standing`, `claims_of_subject`, `memories_standing`,
`object_inputs`); what a resolved reference names is told by the reference's
kind; the output bound of one call and its repair is `OUTPUT_RESERVE`
(8000, PR-06's bound) until the gateway is integrated. The job asking of a
boundary, the checkpoint, the lease, the deferral and `job_deferred` are the
jobs sync's, with the runner; their tests run there. The X-rulings that are
this branch's own hold: X1 (the refused call's id) and X2 (the T10 test)
pass on the moved modules; X3 is this section; X4, X5, X6 and X7 belong to
the jobs sync, as ADR-0042's integration passage says; X9 answered: the
`F("memories")` of the one-query read resolves to the `memories` column of
the through table of `Claim` (the link of the claim to its memory), and the
grouping by it is what the one-query test reads.

The deferral, as an exact list. What is not on this head stands on the branch
`tb/backup-pr-13-pre-integration` at `bc6ff86`; the jobs sync brings each
item back when it wires the runner at the move onto `main`'s lineage, and
none of it may still be open when PR-14 and PR-15 are accepted. By subject:

- the job asking itself at boundaries (enqueue after commit): the boundary
  asked `jobs.enqueue` for the one job of the operation `l4` inside the
  transaction that stored the answer -- the spec and the project's own rules
  demand it, so it is "implemented, waiting for integration", not done. On
  this head `boundary` answers the state alone, and its test was rewritten
  to the naming form
  (`test_a_boundary_names_its_answers_and_a_structured_click_names_none`);
- the checkpoint of a paid call, with its 3 tests
  (`test_a_worker_that_dies_between_the_call_and_the_apply_pays_nothing_again`,
  `test_a_refused_checkpointed_answer_keeps_its_hash_and_its_call`,
  `test_a_lost_lease_writes_nothing_a_checkpoint_kept`);
- the lease asked before every call and write, with its 4 tests
  (`test_a_lost_lease_stops_the_run`,
  `test_a_lost_lease_writes_nothing_a_checkpoint_kept`,
  `test_a_lost_lease_records_no_refused_group`,
  `test_a_lost_lease_keeps_no_failure_row`);
- the stale and newest-job reads of the state, with their 2 tests
  (`test_the_newest_job_of_the_state_is_read_once`,
  `test_the_state_when_the_newest_job_went_stale`);
- the runner-section tests: the budget refusing the call, the attempts
  ending, the deferral behind an older live one, the redelivery asking once,
  the whole road through the real runner
  (`test_the_budget_refusing_the_call_pauses_the_job_and_the_answers_stay_pending`,
  `test_the_attempts_ending_fails_the_job_and_the_answers_stay_pending`,
  `test_a_younger_job_defers_while_an_older_one_runs_and_keeps_its_attempts`,
  `test_a_redelivered_job_asks_once`, `test_the_whole_road_through_the_real_runner`);
- the maker's lazy build, with its test
  (`test_the_maker_builds_the_completer_once_lazily`) -- `register_maker`
  itself is restored on this head (the app config points at it again, and
  the seam test of the round of 2026-12-10 covers the import), and the test
  of the behaviour stands beside it since the re-check round of 2026-12-10:
  it needs only what this head has -- a local `Registry` stand-in,
  `Gateway(mine.response())`, `mine.Job`, the `book` fixture;
- the fence `l4_job` itself takes of the runner: when the jobs sync lands,
  the handler asks `jobs.services` -- `lease_is_ours` before a call,
  `checkpoint` before the write -- and the seam tests of
  `tests/test_l3_architecture.py`, which until then forbid every pair under
  `travelbook.jobs` but `jobs.interface`, are narrowed to exactly that take
  at the same move.

14 tests of `tests/test_l4_job.py` were dropped at the move -- not 12 and
not 18: 13 subject tests + the maker's lazy-build test = 14 (the maker's is
back on this head since the re-check round of 2026-12-10, the bullet above;
the checkpoint and the lease share one test, which is why the subjects count
3 and 4 over 13 distinct tests). The files hold 17 + 21 + 35 = 73 without
it -- 16 survivors + the rewritten boundary test (the enqueuing boundary
became the naming one, the first bullet above) in `test_l4_job.py`, the 21
of `test_l4_validate.py`, and the 35 of `test_l4_records.py` (one records
test added by review v4 over the 34 of the move); 74 with the maker's back.
The 71 this section ran were the files of the move. What the fifth round --
the code items of review v4, 2026-12-10 -- changed on top is told in
`PROGRESS.md`.

The round's runs, one pytest process at a time, from the working copy:

```
bash lanes/t.sh B13 tests/test_l4_job.py tests/test_l4_records.py
     tests/test_l4_validate.py -q -p no:cacheprovider
     -> 71 passed in 136.71s                              exit 0
bash lanes/t.sh B13 tests/test_interview_contract.py
     tests/test_interview_stop.py tests/test_interview_session.py
     tests/test_settings.py tests/test_contracts.py
     tests/test_core_refs.py tests/test_knowledge.py -q -p no:cacheprovider
     -> 476 passed, 1 skipped in 201.74s                  exit 0
bash lanes/t.sh B13 tests/test_l3_architecture.py
     tests/test_architecture.py tests/test_migrations.py -q -p no:cacheprovider
     -> 64 passed in 46.17s                               exit 0
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 254 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> 35 passed, OK      exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS exit 0
```

Six of the seven files of PR-10 (`tests/test_l3_*.py`, all but
`tests/test_l3_architecture.py`) and PR-11's own test files
(`test_interview_kit`, `test_interview_records`, `test_interview_transitions`,
`test_interview_effects`, `test_interview_budget`, `test_migrations`) are
byte-identical to the base on this head (compared against `40b84a9`);
`tests/test_l3_architecture.py` is not -- the interview's L4 seam is said
there, added by the fifth round (`bd64801`,
`test_the_modules_of_l4_keep_the_same_seam`) and said on pairs by the
re-check round of 2026-12-10. The
PR-11 test files PR-13 edits are three, not one:
`tests/test_interview_session.py` (the boundary's state in the answer of the
last question, PR-13's own commit `ddbd0847`), and
`tests/test_interview_contract.py` and `tests/test_interview_stop.py` (the
one-text rule and the refusals of the rounds). Beside the tests, PR-13
changes PR-11's own refusal detail once: `interview/services.py` names the
refused character in `details["text"]` (the unstorable character is told as
`TEXT_UNSTORABLE ({named})`). PR-12's lane needs the same two edits of its
stop test (`lanes/E/tests/test_interview_stop.py:430, 466`) when its base
takes this head. Full suite: not run locally, for CI.
