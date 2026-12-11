# PR-13 evidence

Commands run on the development machine (Windows x64) on 2026-12-08,
2026-12-09, 2026-12-10 and 2026-12-11 against the lane's own databases (`lane_b13`, and
`lane_b13m` for section 10; PostgreSQL 16 on `127.0.0.1:5433`), through the
lane wrapper. Nothing here contains secrets, server addresses or personal
paths. No live model call was made: the gateway is stood in for by
`tests.l1.Gateway` and `tests.l2.Model`, which run the validators the layer
gave them, exactly as `gateway.complete` would.

Sections 1–6 are the pre-integration lane, and the commit hashes they name
(`9a36e45` … `9c77e32`, `d5b3cc7` … `68f945c`, and `68f945c` before them) are
that lane's, preserved on `tb/backup-pr-13-pre-integration`. The sentence
that the base carried PR-05, PR-06 and PR-07 as their contracts only was
true of one head alone -- `40b84a9`, PR-11's, the base of section 7 --:
neither of that lane (its base had the gateway and the budget merged in,
and its section 4 runs the jobs files) nor of this head, where the runner,
the gateway and the budget are real commits of `main` and what those
sections defer "to the jobs sync" is built (section 10). Sections 7 and 9
are two moves that happened -- onto PR-11's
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
  that started later waits -- one wait costs ten to eighty seconds, at the
  reconciler's own period of sixty -- and asks nothing (one road of the
  extraction for a trip); while it waits, the job shows `failed` with a
  retry on the clock. A job that waits twenty times is paused with a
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

## 10. The move onto `main` and the jobs sync (2026-12-10, 2026-12-11)

What holds on the head this pull request is merged from. The move was made
on PR-12's squash `bdcb55a1`; `main`'s next head `27886ea4` (PR-00 … PR-12,
the fix pull requests #44, #47, #48 and the changes of CI #49, #50) was
merged into the lane before the proof. The database
of this section is the lane's own (`lane_b13m`, `lane_b13t` for the fixes,
`lane_b13u` for the tests of the fix round), through the lane wrapper; no
live model call was made.

**The move (`4db3c848`).** The lane's head `7a0e4ee4` stood on PR-12's old
head `f72bbaa9`; a merge of `main` into it would have conflicted in 123
paths. So the lane's own code and tests were applied on `main` instead:

```
git diff --binary f72bbaa9...7a0e4ee4 -- <the 26 own files that are not records> \
    | git apply --3way
25 files changed, 6046 insertions(+), 45 deletions(-)        # 4db3c848, on bdcb55a1
```

25 of the 26 applied cleanly; the one conflict was a comment of
`travelbook/interview/apps.py`, resolved as `main`'s registration of the
plan. The old history is kept whole: `tb/backup-pr-13-pre-main` at
`7a0e4ee4` and `tb/backup-pr-13-pre-integration` at `bc6ff86e`, both pushed
to `origin` on 2026-12-11. The proof on `4db3c848` (the three test files of L4, the files
the move touches, the migrations and the architecture): 656 passed, 1
skipped, 1 failed — `tests/test_l3_architecture.py::test_the_module_of_l3_reaches_the_model_only_through_the_interfaces`,
the seam said on pairs forbidding what `main`'s `l3_job` legitimately takes
of the runner; J2-3 gave the seam its exact allowance.

**The jobs sync, in four parts on files that do not overlap, joined by
merges.** J1, the handler, in `lanes/B13M`: `8f4a5840` (the checkpoint of a
paid call), `58f1a851` (the boundary asks for the one job of `l4` through
`jobs.services.enqueue`), `60ee660b` (a refused call that pauses or waits
keeps no failure), `1d463b54` (the whole road through the real runner, a
job delivered twice), `c9b2986c` (a section header), `6f6f9819` (the Lead's:
one name of the runner's services, `enqueue`). J2, the state with the
start-up and the seam, in `lanes/B13J`: `8cf1870f`, `38ed759a` (the state
narrowed by the newest job of the boundary), `ada09df5` (the output reserve
stays in the layer), `0459aa08` (the start registers the extraction beside
the plan), `133a70a9` (ruff), `3d4d9e67`; merged as `00d3d8df`. On
`00d3d8df` 13 tests were red, because the two parts were built apart: on
the joined head a boundary enqueues AND the start registers the handler, so
under the eager test profile every walk of the interview ran the app's
handler, found no fixture, and left `failed` rows no test asked for. J3,
one road of a trip, in `lanes/B13R`: `057ef871`, `53e5832f`, `6617dcdf`,
`0992030a`, `8819c26a`; merged as `bbef1b64`. J4, the round of the tests
the joined head needed, in `lanes/B13S`: `d6db0d18`, `82f817cd`, `553e4c02`,
`b9732a93`, `0b83070a`; merged as `34d1681e`.

**The proof of the joined head (`34d1681e`)** — the selection of the files
PR-13 touches and of the modules that walk the interview, one process,
through the lane wrapper (`bash lanes/t2.sh B13M … -q`), while another
program held the processor of the machine:

```
9 failed, 786 passed, 1 skipped in 1930.61s (0:32:10)         exit 1
```

The nine, by cause. The module map of the base —
`tests/test_architecture.py::test_no_violation_of_the_module_map`: `l4`
and `l4_job` imported `travelbook.jobs.models`, and on `main` another
module's models are reached only through its services. Four expectations of
`tests/test_l3_job.py` that the registry holds `["l3"]` alone —
`test_the_plan_is_registered_at_the_worker_start`,
`test_in_live_mode_the_start_registers_the_plan_without_asking_for_the_completer`,
`test_an_l3_job_runs_through_the_real_runner_on_the_registered_handler`,
`test_the_checkpoint_of_a_plan_is_proved_on_the_road_the_runner_runs`. And
four of the base in which a story is answered twice and the second answer
read `job_state` as the eager profile had left it, `failed` —
`tests/test_interview_contract.py::test_a_replay_is_marked_and_a_first_result_is_not`,
`::test_a_second_story_under_the_same_key_is_one_story`,
`tests/test_interview_stop.py::test_a_story_sent_again_under_its_key_is_one_story_and_another_body_under_it_is_409`,
`::test_a_key_is_one_key_for_the_whole_trip_whatever_it_was_used_for`.

**Trued (`13dbe5ba`, the Lead's hand).** Two public reads of the jobs
(`travelbook/jobs/services.py`): `newest_of(trip, operation)` — the newest
job of an operation, whatever its revision, with its payload; and
`running_before(trip, operation, job_id)` — whether a job of the operation
on the trip that started before the job named did is `running` under a
lease that has not run out. `interview/l4.py` and `interview/l4_job.py`
import `jobs.services` and never `jobs.models`. The four expectations of
`tests/test_l3_job.py` read `["l3", "l4"]`. And one rule of the whole suite
(`tests/conftest.py`, `HELD_BACK = {"l4"}`): the message of a job of `l4`
that a test's command queues is handed to the fixture `handed_over` and not
to a worker — in production the profile delivers it at the commit —; a test
hands it on itself (`tests/l4.deliver(handed_over)`), or takes the fixture
`road_at_the_commit` to have it delivered as production does. The two
module-level recording brokers of J4 are gone. Smoke on `13dbe5ba` (six
files: `tests/test_jobs_services.py`, `tests/test_l3_architecture.py`,
`tests/test_architecture.py`, `tests/test_l4_start.py`,
`tests/test_interview_contract.py`, `tests/test_interview_stop.py`): 251
passed in 326.62 s, exit 0.

**Two read-only reviews before the push, on `34d1681e` (2026-12-11 00:18
and 00:23).** The code: FIX FIRST — H1 the paid call was made without the
gateway's frame for a JSON output (the one handler on `main` without it; in
live mode every job would pay two attempts and extract nothing); M2 no
`still_held` handed to the completer; M4 the mutual wait was not parted by
the runner's jitter and the times named were not the runner's; L5 the
checkpoint was not bound to the versions; L6 the handler did not refuse to
run inside a transaction; L7 a blank model id was not refused when the
handler was made; L8 a sentence that promised more than the code does, and
no cross-check of the budget of one call; L9 "stage" for "funnel"; L10 a
stale docstring. The tests: FIX FIRST — H1 to H3 the proof's nine; M1 the
checkpoint never proved on the road the runner runs (dropping the argument
in `apps.py` passed every test); M2 the narrowing of the state and its
`retry_after` untested; M3 the stopped-story test could not fail; M4 the
replay test could not tell "now" from "first"; eleven lows.

**Built (`43698766`, the Lead's hand; seven files, +207 −111).** The frame
(`JSON_OUTPUT`, `response_format`) in `_ask`; `still_held(job)` =
`trips.revision_in_force(trip, expected_revision=job.revision)`; the
checkpoint bound to the versions (each kept entry carries the three; an
entry under other versions is not used and its chunk is asked again); the
transaction guard at the top of `extract`; the blank model refused when the
handler is made; `l4.context_budget()` called from `apps.ready()` (there
and not in `core.config`: the reserve is the layer's and `core` may import
nothing above it); the road by the order of the starts
(`jobs.services.running_before`: `started_at`, ties by `pk`) in the place of
"any other running job", under which two jobs could wait on each other; the
three sentences that named the wrong times trued; the seam table exact
(`==`); the two reads of the jobs with a test each. Quick run on
`43698766`: the two reads 2 passed; the seams, the start, the module map and
the file of the L4 job 98 passed and 2 failed — the two tests of the road
that state the rule that was replaced (they ran the handler on stand-in
rows; the tests of the fix round true them).

**Read a second time (2026-12-11 01:10).** The code of `43698766`: nothing
left at HIGH or MEDIUM in the production files; FIX FIRST on the tests only
— the two tests of the old rule, and the twins of the frame and of
`still_held` not yet written. Three lows: the order of the starts rests on
one clock and an unstalled claim; a sentence said the lease was asked
before a call (the revision is; the lease is fenced at the checkpoint and
at the finish), the two costs of a wait were named the wrong way round, and
three stale sentences of the tests. Built in `164fc142`: the docstrings of
the road say that the workers are taken to share one clock and that a job
claimed again takes the last place; the comment of the wait names ten to
twenty seconds when a pass of the reconciler follows the wait at once and up
to eighty when the next pass is nearly a minute behind it;
`tests/conftest.py`, `tests/l4.py` and `tests/test_jobs_support.py` trued;
and `test_two_jobs_that_started_at_one_moment_are_ordered_by_their_id`
(`tests/test_jobs_services.py`) — RED under the mutation that drops the tie
by `pk` (1 failed, 1 passed), green restored (2 passed).

**The tests of the fix round (`b3d21a93`, `cf0ae6cb`; `lanes/B13U`, the
branch `tb/pr-13-fix-tests`).** One agent wrote them against the contract
of the fixes (`zcode-env/reviews/pr-13-fix-round.md`), on the head before
the fixes (`13dbe5ba`), in the files of the tests alone — nothing under
`travelbook/` in either commit, read in the diffs. Seen RED there, each
for the reason its ruling named (one run per test through the lane
wrapper, `bash lanes/t2.sh B13U <file> -q -k "<test>"`; the lines as the
files stood at `b3d21a93`):

```
tests/test_l4_job.py
  test_the_output_format_is_asked_of_every_attempt_of_a_call     :1005  assert script.requests[0].response_format == asked
  test_a_moved_revision_pays_for_no_repair                       :1060  assert 2 == 1
  test_an_answer_kept_under_other_versions_is_asked_again        :1114  assert 0 == 1
  test_the_handler_refuses_to_run_inside_a_transaction                 Failed: DID NOT RAISE RuntimeError
  test_a_blank_model_is_refused_when_the_handler_is_made               Failed: DID NOT RAISE ValueError
  test_only_another_live_extraction_of_the_same_trip_holds_the_road :1276 assert … is False
tests/test_l4_start.py
  test_a_budget_that_leaves_no_room_ends_the_start                 :61   Failed: DID NOT RAISE ValueError
```

Three that pin what the code already does were seen RED under a mutation
of a production file, the file restored byte for byte and the test green
again: `test_the_checkpoint_is_proved_on_the_road_the_runner_runs` (the
start registering the handler without its checkpoint — `assert len(kept)
== 1` read `0 == 1`), `test_a_two_funnel_walk_names_each_funnel_s_answers_and_the_state_reads_the_newest`
(the state reading no job — `(4, 0) == (3, 0)`),
`test_a_story_is_a_boundary_while_the_interview_stands_stopped` (the
boundary enqueueing nothing — not one job to unpack). The rest were green
on the head before the fixes and pin what the runner does:
`test_an_extraction_of_the_trip_in_flight_makes_the_job_wait_and_nothing_is_asked`
(trued), `test_a_job_that_waits_for_an_extraction_in_flight_costs_no_attempt_through_the_real_runner`,
`test_a_job_that_waits_past_the_bound_is_paused_with_the_reason_of_the_runner`,
`test_a_retryable_gateway_error_fails_the_job_and_the_state_names_the_retry`,
`test_a_replay_answers_with_the_state_where_the_first_answer_made_a_job`
(`tests/test_interview_contract.py`) and `test_a_retracted_claim_cannot_be_linked_again`
(`tests/test_l4_records.py`). The fixes were merged into the lane
(`58ce6a79`: no file of the tests and no file of the fixes meet), and the
four files ran in ONE process:

```
bash lanes/t2.sh B13U tests/test_l4_job.py tests/test_l4_start.py \
     tests/test_l4_records.py tests/test_interview_contract.py -q
134 passed in 265.77s (0:04:25)                                exit 0
```

Then the docstrings were trued for the head that merges into the lane (`cf0ae6cb`, four
files, +41 −51: the labels of the round and the notes "RED on this head"
dropped; no assertion, fixture or flow changed), and the five static
commands ran clean on that head. The branch was merged into the lane
(`7c98dae7`).

**The counts on the code head that merges (`dc88ebe7`; the records
commit stands on it).** By the runner's collection: `tests/test_l4_job.py`
39, `tests/test_l4_records.py` 37, `tests/test_l4_validate.py` 21,
`tests/test_l4_start.py` 3 — the four files of L4 hold 100 (77 before the
move, section 2); `tests/test_jobs_services.py` 88;
`tests/test_interview_contract.py` 57; `tests/test_interview_stop.py` 36
— 281 in the seven files (`--collect-only -q` through the lane wrapper,
in `lanes/B13U` on the same files at `2556c809`).

**The first two partial runs, one process at a time.** The first over the ten
files the tests of the round do not touch, on the head that holds the
fixes and not yet those tests (`48765111`: `main` `27886ea4` with the
fixes merged):

```
bash lanes/t2.sh B13M tests/test_jobs_services.py tests/test_jobs_worker.py \
     tests/test_l3_architecture.py tests/test_l3_job.py tests/test_architecture.py \
     tests/test_contracts.py tests/test_core_refs.py tests/test_settings.py \
     tests/test_migrations.py tests/test_knowledge.py -q
749 passed, 1 skipped in 252.41s (0:04:12)                    exit 0
```

The second over the six files of L4 and of the interview's contract and
stop, on the head of that moment (`7c98dae7`):

```
bash lanes/t2.sh B13M tests/test_l4_job.py tests/test_l4_records.py \
     tests/test_l4_validate.py tests/test_l4_start.py \
     tests/test_interview_contract.py tests/test_interview_stop.py -q
191 passed in 369.84s (0:06:09)                                exit 0
```

940 passed and 1 skipped over the sixteen files, in 622 s.

**The third run found what a clean apply had hidden (`670f0b58`).** The other
nine files that walk the interview — the list of the full proof below
without the sixteen; they collect 295 — on the same head:

```
bash lanes/t2.sh B13M tests/test_interview_session.py tests/test_interview_effects.py \
     tests/test_interview_transitions.py tests/test_interview_budget.py \
     tests/test_api_interview.py tests/test_api_interview_real.py \
     tests/test_web_interview.py tests/test_web_interview_real.py tests/test_surface.py -q
1 failed, 294 passed in 177.52s (0:02:57)                    exit 1
```

The red: `tests/test_web_interview_real.py::test_invisible_characters_are_stripped_on_the_page_and_refused_by_the_session`
— `DID NOT RAISE ApiError`. The cause was in the move: the lane's own hunk
of `_text_problems` (`travelbook/interview/services.py`), written on PR-11's
base, replaced the rule PR-12 had put on `main` — the page strips every
format character before it sends, and the session refused every `Cs`, every
`Cf` and every `Cc` but newline, tabulator and return — by the
softer shared rule of `core.text`; a story holding a soft hyphen and a
zero-width space was accepted where the page expects a refusal. The apply had
been clean (the hunk touched no line of PR-12), and the first two runs did
not walk the page. Built: the set of the base again — every `Cs`, every `Cf`,
every `Cc` but newline, tabulator and return — with the naming of the first
character refused, which the lane adds; the test of the family emoji, whose
joiners are format characters, expects the refusal; `named` is imported from
`core.text`. On `670f0b58`, the four files that read the rule: 70 passed in
133.94 s. The lesson is kept in the last passage of ADR-0043: a hunk that
applies cleanly can still undo the base; the proof below is one process over
every module that walks the interview, on the head that merges.

**The proof, in one process, on the head that merges (`dc88ebe7`, 13:22–13:32
MSK, a test database made new for it).** Twenty-five files
— every file this pull request touches and every module that walks the
interview, the nine of the third run among them:

```
bash lanes/t2.sh B13M tests/test_jobs_services.py tests/test_jobs_worker.py \
     tests/test_l4_job.py tests/test_l4_records.py tests/test_l4_validate.py \
     tests/test_l4_start.py tests/test_l3_architecture.py tests/test_l3_job.py \
     tests/test_architecture.py tests/test_contracts.py tests/test_core_refs.py \
     tests/test_settings.py tests/test_migrations.py tests/test_knowledge.py \
     tests/test_interview_contract.py tests/test_interview_session.py \
     tests/test_interview_stop.py tests/test_interview_effects.py \
     tests/test_interview_transitions.py tests/test_interview_budget.py \
     tests/test_api_interview.py tests/test_api_interview_real.py \
     tests/test_web_interview.py tests/test_web_interview_real.py tests/test_surface.py -q
1237 passed, 1 skipped in 621.08s (0:10:21)                  exit 0
```

The static commands, on `dc88ebe7` from the working copy:

```
python -m ruff check .                                  All checks passed!
python -m ruff format --check .                         327 files already formatted
python manage.py makemigrations --check --dry-run       No changes detected
python -I tools/test_check_engineering_kit.py           OK
python -I tools/check_engineering_kit.py .              engineering kit: PASS
python tools/check_pins.py                              pins: OK
python tools/check_licenses.py                          91 packages, 54 runtime, 37 dev, all licences allowed
```

The migration, on a clean database (`lane_b13x`, made for this):
`manage.py migrate` — exit 0, `Applying interview.0012_extraction... OK`;
`manage.py migrate interview 0011` — exit 0, `Unapplying
interview.0012_extraction... OK`; `manage.py migrate` again — exit 0.

**The readings after the fix, all before the push.** *The tests, read a
second time on the fix (2026-12-11 01:10, the stronger model):* FIX FIRST
— one medium, the trip filter of `running_before` pinned by no test (the
handler-level test asked about an id that was no row, and hand-made rows
had no `started_at`), and nine lows of the tests of the job and of the
start. Built by one agent on the fast model in `lanes/B13U` (`05b04895`,
`5bb0e998`; three files, +234 −105, nothing under `travelbook/`): rows
claimed by the runner with explicit moments after one reading of the
clock, a stranger's trip with a live job among them, and two tests —
`test_a_job_whose_boundary_has_nothing_left_to_cover_reads_no_road`,
`test_a_blank_runware_model_l4_ends_the_start_with_nothing_registered_for_l4`.
The trip filter seen RED by the Lead under the mutation that deletes
`trip_id=trip.pk,` (`1 failed, 87 deselected`: the stranger's live job
held the road), the file restored, green.

*The same round, read by ChatGPT in the in-app browser (the trial of the
browser as the reviewer; model "6.2 High", 13:02, the diff attached
whole):* FIX FIRST — "F1 is closed at both service and handler levels";
one medium: both rewrites of the road had lost the job that starts AFTER
the asked one (it was claimed last in both), so `Q(started_at__gt=started)`
added to the production predicate would have survived; four lows — an
existing row that was never claimed no longer covered, the leases read on
the clock of the machine, the first job's state under its expired lease
not asserted before the second runs, and a test of the start whose
assertion also passes with an empty registry. Built by the Lead in
`72d09a5c` and `2556c809` (tests only): the row that starts after the
asked one and the unclaimed asked job in both tables of the road; the
first seen `running` under its expired lease, before the second runs and
after it ran; `sorted(job_registry.registered()) == ["l3"]`. Seen RED
under the mutation that lets a job that started later hold the road too —
both tests of the road (`2 failed, 125 deselected`), the file restored,
green. The clock is not frozen: said below among the lows. Read again by
ChatGPT on that delta (13:11): MERGE — "M1, L1, L3 and L4 are closed".

*The rule of a storable text, read by ChatGPT (12:00, "6.2 High", the diff
inline):* MERGE, three lows — the docstring promised the first refused
character named always (he is named when a character is the reason:
`751b810e`); the page keeps a lone surrogate that the session refuses
(inherited from PR-12, a follow-up); the test of the family emoji alone
cannot tell the first refused character from the last (`fec89027`: the
soft hyphen, the zero-width space and the non-joiner named, and of two
refused in one text the first, in both orders — RED under the mutation
that reads a text from its end, `1 failed, 1 passed`).

**CI.** The full suite runs on the head that merges — once, after this
record is written; its run and its counts are in the body of the pull
request and in the row of `PROGRESS.md` that the records of the next pull
request add.

**Known lows — stated, not hidden.** The reason the runner writes on a
job paused after twenty waits names the gateway, and a job of this layer
that waited for the road of its trip shares it. A job that waits shows
`failed` with a retry on the clock until it is asked again. A job that
ends `stale` loses its checkpoint with its result. `jobs.services` reads
`lease_owner` through `getattr`. The order of the starts rests on the
workers' clocks: the workers are taken to share one, and a job claimed
again takes the last place. The tables of the road read the leases on the
clock of the machine: sixty seconds, and the tests take seconds; a frozen
clock is not built. Two rules of a storable text stand — the page strips
format characters before it sends and says so, the session refuses them
naming the first; a lone surrogate passes the page and is refused by the
session, and the joiners that hold a family emoji together are format
characters; one rule for the two is a follow-up. No live model call was
made for this pull request: L4's prompt and contract have met no real
model. (The live demonstration of `main` of 2026-12-11, outside this pull
request, found the model of L1 accepting 30 of 48 photographs and refusing
18 — a refused analysis is final, two paid attempts for one request — and
the answer of L2 cut off at its output bound — PR-32's calibration.)
