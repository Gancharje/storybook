# PR-13 evidence

Commands run on the development machine (Windows x64) on 2026-12-08,
2026-12-09 and 2026-12-10 against the lane's own databases (`lane_b13`, and
`lane_b13m` for section 10; PostgreSQL 16 on `127.0.0.1:5433`), through the
lane wrapper. Nothing here contains secrets, server addresses or personal
paths. No live model call was made: the gateway is stood in for by
`tests.l1.Gateway` and `tests.l2.Model`, which run the validators the layer
gave them, exactly as `gateway.complete` would.

Sections 1–6 are the pre-integration lane, and the commit hashes they name
(`9a36e45` … `9c77e32`, `d5b3cc7` … `68f945c`, and `68f945c` before them) are
that lane's, preserved on `tb/backup-pr-13-pre-integration`. The sentence
that the base carried PR-05, PR-06 and PR-07 as their contracts only was
true of the base the lane had when those sections were written -- not of
this head: the runner, the gateway and the budget are on this head, as real
commits of `main`, and what those sections defer "to the jobs sync" is built
(section 10). Sections 7 and 9 are two moves that happened -- onto PR-11's
head, onto PR-12's head --, kept as they happened. Section 10, the move onto
`main` and the jobs sync, is what holds on this head: where an earlier
section and it differ, section 10 is the truth.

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

(This section is the pre-integration lane's record. Its one migration,
`travelbook/knowledge/migrations/0006_extraction.py`, is that lane's: on this
head the extraction moved with the planner into `interview` as
`0012_extraction`, after the session's `0011` -- section 7. The contracts'
sentence holds on this head too: `tests/test_contracts.py` still compares the
SHA-256 of the handoff's contract and prompt with the baseline, and passes.)

No dependency changed. The handoff's contract of L4 (`l4.schema.json`) and
its runtime prompt (`prompts/l4.md`) stand as they were copied in PR-03;
their SHA-256 is compared with the baseline by `tests/test_contracts.py`,
which still passes. One database migration:
`travelbook/knowledge/migrations/0006_extraction.py` (depends only on
`knowledge 0005_plan_funnels` — the unneeded `trips 0002_asset`
dependency was removed in the second round).

## 2. The tests of this pull request (this head)

(The count and the two commands below are the truthing round's head, before
the moves: the lane's answer then. The tests of the head this pull request
is merged from, their count and their run, are in section 10; what the
paragraph "What they prove" lists still holds of the validator and the
records, and its last sentences say where the rest went.)

```
bash lanes/t2.sh B13 tests/test_l4_job.py tests/test_l4_validate.py \
     tests/test_l4_records.py --collect-only -q
77 tests collected in 0.64s                           exit 0
```

The three files hold 21 + 21 + 35 = 77 at this head: the count read with the
runner's collection at the truthing round's head (2026-12-10), the command
and its output above -- this round's count, not the re-check's reading (18
in `test_l4_job.py` with the maker's test), and not the move's 71. The run
of the round:

```
bash lanes/t2.sh B13 tests/test_l4_job.py tests/test_l4_records.py \
     tests/test_l4_validate.py -q -p no:cacheprovider
77 passed in 100.07s                                  exit 0
```

What they prove (the acceptance of the card, on the moved modules, with the
rounds' fixes that stand here): the input built from real records and the
hash of what a run covers; the uncovered answers are exactly those no applied
extraction lists; a photo's objects are what the accepted analyses in force
located -- a candidate of an analysis out of force is no object of the
input, and a photo whose analyses exist but none accepted in force brings
none; the exact excerpt (matching, one letter off, another whitespace, an
answer the claim does not cite, and a sentence the person never said);
references outside what the call was shown, an observation among them;
local ids unresolved and declared twice; a memory of another trip, an
excluded memory, a wordless answer among a memory's originals or a claim's
sources, a merge that turns a held context photo into an event photo, a
retracted claim -- each refused on the paid answer, nothing stored; a claim
of another person's trip -- the stranger a second owner -- never standing
behind a memory of this one, the claims of the memories in force read in one
query; overlapping event and context photos refused; the handoff's own `l4`
example applied end to end (memories before claims, the claim scoped to the
memory of the same response, requests citing what stands); a duplicate of a
stored selection left out and counted; the same fact from another answer
enriching the stored claim (a new evidence row, no second claim); a
contradicting claim linked with `supersedes`, nothing erased; a correction
back to an earlier value following `supersedes` to the claim in force,
never enriching the claim it stands behind (N13); a memory created and one
extended keeping everything it held; a memory without a photo preserved; a
request stored as a candidate of producer `L4`, an invalid one refused with
nothing kept, a type outside the allowed list named `type` (X2, A4); the
action and fallbacks stored with their references made canonical and never
executed; the counts of funnels, sessions and interactions unchanged; a
twin that inserted between the check and the insert answered with what it
wrote, and a foreign integrity error raised as the defect it is (N4); a
group that fits no call refused `context_exceeded` before any call and
recorded once while the others proceed, a refused group carrying no call
and its own hash as its identity (N6); the setting that cannot hold the
system message and the output named; a boundary without a configured model
storing the answers and saying why; the split of the answers into chunks
computed once for a run (N10); the boundary naming its answers -- the
entries of the session, references only -- and a structured click naming
none, a story a boundary while the interview stands stopped; a moved
revision 409 and keeps nothing; the handler using the completer it was
given and keeping the calls' ids, a refused call keeping the id the gateway
answered (X1); `extraction_state` truthful -- pending, failed, the last
row -- read in three queries, its newest-row reads ordering by created_at
with the pk tie-break, so two rows of one moment are broken by the id. (The
maker is gone on this head: the start hands the handler `_LazyCompleter`,
as it does the plan -- section 10.) What that round moved to the jobs sync
-- the job asking at boundaries, the checkpoint of a paid call, one road of
the extraction for a trip, the newest-job read of the state, the
runner-section ends -- is built on this head, and its tests are counted in
section 10. Full suite: not run locally, for CI.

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

(This section is the pre-integration lane's record: the jobs files it ran --
`tests/test_jobs_services.py`, `tests/test_jobs_worker.py` -- are not on this
head, the runner being the jobs sync's, and the counts are that lane's. The
shared files of this head ran with section 7's commands.)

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

(This section is the pre-integration lane's record: its counts -- the 291
files, the `0006` migration -- are that lane's. The checks of this head stand
in section 7, and the truthing round's test run is recorded in section
2.)

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 291 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK                 exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS exit 0
```

## 6. Known limitations (stated, not hidden)

Told of this head (trued at the jobs sync; what the pre-integration lane
told of a runner "not in this base" is history in sections 1–5).

- The pending count of `extraction_state` counts what the newest boundary
  named: an answer stored after the last boundary is not counted until the
  boundary that ends its stage names it. A trip whose boundary asked for no
  job yet is counted from the store alone.
- A response whose request cannot be stored refuses the whole output (the
  answers stay uncovered for the next boundary) -- the same rule PR-11
  applies to a chosen option, not a partial application.
- The semantic part of N05 (whether a photo belongs to the episode) is not
  built here: it stays with QA, recorded in the fixtures' README and in
  ADR-0043. The host refuses what it can prove (a photo that is not of the
  trip, an overlap with the held context photos).
- The action is stored, never dispatched (PR-14). The handler of `l4` is
  registered at the start beside the plan's; no model is called by the
  tests -- the gateway is stood in for by the tests' stand-ins, which run
  the validators the layer gave them.
- What is still paid for twice, told plainly (N5, told in ADR-0043 as
  well): a death while the call runs, or between its return and the
  checkpoint, pays the chunk again on the redelivery; and the checkpoint
  belongs to the job that paid for it, so a chunk a cancelled or terminal
  job paid for is paid again by the next boundary. Only a provider-side key
  for the same answers closes this.
- Two boundaries of one trip delivered to two workers at once: the job
  claimed later waits fifteen seconds and asks nothing (one road of the
  extraction for a trip); a job that waits twenty times is paused with a
  reason the runner wrote for the gateway's waits -- "The gateway answered
  'busy' …" is true of the wait and not quite of its cause. The sentence is
  the jobs' to true from `main`: a small follow-up, named in ADR-0043.
- A job that ends `stale` (the trip moved on to another revision) loses the
  answers it checkpointed: the runner clears the result of a stale job.
  Right for a result, and for a checkpoint with it; the next boundary of
  the new revision pays for those answers again.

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
function of `0002`, which forbids every UPDATE of a row -- and its DELETE;
the INSERT alone is free). The lanes of PR-14 and PR-15 still carry the old
layout on their own branches -- the extraction in `knowledge`
(`knowledge/0005…0008`, `knowledge/0006_extraction`) -- and wait for their
moves. The trip's records are read through `knowledge.services`
(`claims_standing`, `claims_of_subject`, `memories_standing`,
`object_inputs`); what a resolved reference names is told by the reference's
kind; the output bound of one call and its repair is `OUTPUT_RESERVE`
(8000, PR-06's bound) until the gateway is integrated. The job asking of a
boundary, the checkpoint, the lease, the deferral and `job_deferred` are the
jobs sync's, with the runner; their tests run there. The X-rulings that are
this branch's own hold: X1 (the refused call's id) and X2 (the T10 test)
pass on the moved modules; X3 is this section; X4, X5, X6 and X7 belong to
the jobs sync, as ADR-0043's integration passage says; X9 answered: the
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
  this head `boundary` (`interview/l4_job.py:104`) answers the state alone,
  asked today only at the boundary sites `interview/services.py:1093` and
  `:1217`, and its test was rewritten from the enqueuing
  `test_a_boundary_enqueues_one_job_and_a_structured_click_enqueues_none`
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
  `test_the_state_when_the_newest_job_went_stale`) -- the state itself is
  `extraction_state` at `interview/l4.py:1496`, read from the store alone
  on this head; the narrowing by the newest job's payload is the jobs
  sync's;
- the runner-section tests: the budget refusing the call, the attempts
  ending, the deferral behind an older live one, the redelivery asking once,
  the whole road through the real runner
  (`test_the_budget_refusing_the_call_pauses_the_job_and_the_answers_stay_pending`,
  `test_the_attempts_ending_fails_the_job_and_the_answers_stay_pending`,
  `test_a_younger_job_defers_while_an_older_one_runs_and_keeps_its_attempts`,
  `test_a_redelivered_job_asks_once`, `test_the_whole_road_through_the_real_runner`);
- the maker's lazy build, with its test
  (`test_the_maker_builds_the_completer_once_lazily`) -- `register_maker`
  (`interview/l4_job.py:412`) is restored on this head (the app config
  points at it again, `interview/apps.py:19`, and the seam test of the round
  of 2026-12-10 covers the import), and the test
  of the behaviour stands beside it since the re-check round of 2026-12-10:
  it needs only what this head has -- a local `Registry` stand-in,
  `Gateway(mine.response())`, `mine.Job`, the `book` fixture;
- the fence `l4_job` itself takes of the runner: when the jobs sync lands,
  the handler (`interview/l4_job.py:283`, `make_handler`) asks
  `jobs.services` -- `lease_is_ours` before a call,
  `checkpoint` before the write -- and the seam tests of
  `tests/test_l3_architecture.py`, which until then forbid every pair under
  `travelbook.jobs` but `jobs.interface`, are narrowed to exactly that take
  at the same move.

Beside the jobs sync's items, one item is carried on another lane's record:
a retracted claim stands among a memory's claims in what the input reads
(`knowledge.services.memories_standing` takes the links as they stand) --
PR-16's recorded item, not this deferral's.

14 tests of `tests/test_l4_job.py` were dropped at the move -- not 12 and
not 18: 13 subject tests + the maker's lazy-build test = 14 (the maker's is
back on this head since the re-check round of 2026-12-10, the bullet above;
the checkpoint and the lease share one test, which is why the subjects count
3 and 4 over 13 distinct tests). The files hold 17 + 21 + 35 = 73 without
it -- 16 survivors + the rewritten boundary test (the enqueuing boundary
became the naming one, the first bullet above) in `test_l4_job.py`, the 21
of `test_l4_validate.py`, and the 35 of `test_l4_records.py` (one records
test added by review v4 over the 34 of the move); 74 with the maker's back
-- the re-check's reading, one short of the files' own count: with the
maker's back `test_l4_job.py` held 19, not 18, and the three files 75
(counted at the re-check's own head, `47ac2af`). The 71 this section ran
were the files of the move. What the fifth round -- the code items of
review v4, 2026-12-10 -- changed on top is told in `PROGRESS.md`. The count
at the truthing round's head is read with the runner's collection: 21 + 21
+ 35 = 77 -- this round's two tests (the tie of one moment, the photo with
no analysis in force) over the 75 -- the command and its output in section
2.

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
byte-identical to the base on this head (compared against `40b84a9`) and
green on it by CI: run 48437860566 on `47ac2af`, all six jobs;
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

## 8. The round of the rulings L7–L12 (2026-12-10)

The round's five commits are the four rulings below and the reflow `5657b37`
(`PR-13: ruff`) of the round's last edit in `tests/test_l4_job.py`.

- L7, `66fff69`: the newest-row reads of the state order by `(created_at,
  pk)` as the project's newest-row reads do (`interview/l4.py`: the
  `applied` rows and the `last` row of `extraction_state`), so two rows of
  one moment are broken by the id. The red on the line as it stood gave the
  tie to the first-inserted row; now the greater id stands behind. The test
  `test_two_rows_of_one_moment_the_id_breaks_the_tie`
  (`tests/test_l4_job.py`) stages its two rows by INSERT with the moment
  and the ids pinned -- the written-once trigger leaves the insert free.
  The green count is not recorded.
- L8, `48834df`: the stranger of
  `test_a_claim_of_another_trip_never_stands_behind_a_memory` is a second
  owner, not the same owner's second trip -- the cross-person leak the
  docstring implies is the one the test truly refuses; it stands green, no
  production change, no red to show (`tests/test_l4_records.py`). The
  green count is not recorded.
- L9, `dcabf19`: the new
  `test_a_photo_whose_analyses_exist_but_none_in_force_brings_no_object`
  (`tests/test_l4_job.py`): a photo whose analyses exist but none is
  accepted in force contributes no object to the input (the deleted
  `photo_objects` returned any active candidate); no red to show, the
  behaviour stood. The green count is not recorded.
- L12, `485094f`: the objects of the context are read with the form the
  planner passes -- `list(kept.values())` in `interview/l4.py`, not the
  view, so `__in` never receives one; no red to show (the same read the
  objects test `test_the_objects_of_a_photo_are_what_the_analyses_in_force_saw`
  stands on). The green count is not recorded.

The round's commands, one pytest process at a time:

```
bash lanes/t2.sh B13 tests/test_l4_job.py tests/test_l4_validate.py \
     tests/test_l4_records.py --collect-only -q
77 tests collected in 0.64s                           exit 0
bash lanes/t2.sh B13 tests/test_l4_job.py tests/test_l4_records.py \
     tests/test_l4_validate.py -q -p no:cacheprovider
77 passed in 100.07s                                  exit 0
```

The collection and the run of section 2, at the truthing round's head: the
counts and exit codes the record carries. The per-ruling red and green runs
went through `bash lanes/t2.sh B13 <the test or the file> -q` per this
lane's rule, one process at a time; their counts and exit codes are not
recorded.

## 9. The move onto PR-12's head (2026-12-10)

The lane's head `3f6f77b` was merged onto the base PR-12's head `f72bbaa9`
(the new base: PR-09, PR-10, PR-11 and PR-12 as real commits, on main's
PR-08); the merge base of the two sides is `40b84a9`. Seven files conflicted;
every resolution keeps the incoming content plus PR-13's own changes on top,
nothing of the base's behaviour undone, nothing of PR-13's own lost:

- `docs/dependencies.md` -- both hunks: the base's table rows (row 08's
  auto-merged change, row 14 with the replan note) and PR-12's paragraph stay
  as the incoming side has them; PR-13's own row 13 (the `05 (the jobs sync,
  with the runner)` Integrate) and PR-13's own paragraph are the lane's text,
  PR-12's paragraph before PR-13's.
- `tests/test_contracts.py` -- both sides added parametrized tests of
  `unstorable`/`named` at the same spot; kept both: the incoming's
  `test_the_one_rule_of_a_storable_text` block and PR-13's three
  `test_unstorable_l4_*` tests after it.
- `tests/test_knowledge.py` -- the same assertion line, rewritten differently
  on both sides: the incoming wording wins; the incoming's added U+202E
  assertion stays.
- `tests/test_settings.py` -- both sides added parametrize rows; PR-13's own
  `L4_INPUT_TOKENS` row stays in place, the incoming's `L2_*` rows after it.
- `travelbook/catalog/services.py` -- both sides rewrote the same refusal
  message differently: the incoming wording wins (`a character that cannot be
  stored`); the import change was identical on both sides.
- `travelbook/core/config.py` -- PR-13's own `L4_INPUT_TOKENS` cap row stays
  in place, the incoming's `JOBS_*`, `L2_*` rows and the validation additions
  after it.
- `travelbook/knowledge/services.py` -- the incoming's `members` joins the
  import (the base's `request_problems` reads it); the `_text` docstring and
  the refusal message, rewritten differently on both sides, take the incoming
  wording; PR-13's own `merge_memory`, `claims_standing`, `claims_of_subject`,
  `memories_standing`, the `F` import and the `_evidence` read were
  unconflicted and stand.

After the merge (`0e3decd`, "PR-13: the move onto PR-12's head f72bbaa, the
merge resolved"), the proof of the seven files was red at setup: 76 errors,
all in PR-13's own three files, one cause -- the base's `l1_job.py` now
refuses to run a paid call inside a transaction (`travelbook/knowledge/
l1_job.py:333`, `connection.in_atomic_block`), a guard the base (PR-08) had
landed and that PR-13's head never carried; the base had adapted its own
interview tests with `runs_the_handler` (`tests/l2.py`), PR-13's three files
predate it. Ruled: the three files get the base's own adaptation. Under the
ruling, `tests/test_l4_validate.py`, `tests/test_l4_job.py` and
`tests/test_l4_records.py` now carry the two `tests.l2` imports and
`pytestmark = [pytest.mark.django_db, runs_the_handler]`, with the same
three-line comment the base's file carries (`902f2f7`); no production code
changed, no bound's number changed.

The proof, once, after the adaptation:

```
bash lanes/t2.sh B13 tests/test_knowledge.py tests/test_contracts.py \
     tests/test_settings.py tests/test_architecture.py tests/test_migrations.py \
     tests/test_l4_job.py tests/test_l4_records.py tests/test_core_refs.py \
     tests/test_interview_contract.py tests/test_interview_session.py \
     tests/test_interview_stop.py tests/test_l3_architecture.py \
     tests/test_l4_validate.py -q
730 passed, 1 skipped in 513.76s          exit 0
```

(`tests/test_catalog.py` does not exist on this head and was not run.)
