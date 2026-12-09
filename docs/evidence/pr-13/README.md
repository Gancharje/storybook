# PR-13 evidence

Commands run on the development machine (Windows x64) on 2026-12-08 and
2026-12-09 against the lane's own database (`lane_b13`, PostgreSQL 16 on
`127.0.0.1:5433`), through the lane wrapper. Nothing here contains secrets,
server addresses or personal paths. No live model call was made: the gateway
is stood in for by `tests.l1.Gateway` and `tests.l2.Model`, which run the
validators the layer gave them, exactly as `gateway.complete` would.

The head before the records commit of the second round carries all code;
the records commit itself touches only `docs/` and `PROGRESS.md`.

## 1. Environment

No dependency changed. The handoff's contract of L4 (`l4.schema.json`) and
its runtime prompt (`prompts/l4.md`) stand as they were copied in PR-03;
their SHA-256 is compared with the baseline by `tests/test_contracts.py`,
which still passes. One database migration:
`travelbook/knowledge/migrations/0006_extraction.py` (depends only on
`knowledge 0005_plan_funnels` — the unneeded `trips 0002_asset`
dependency was removed in the second round).

## 2. The tests of this pull request (second-round state)

```
bash lanes/t.sh B13 tests/test_l4_job.py tests/test_l4_validate.py -q
35 passed in 80.47s                                   exit 0
bash lanes/t.sh B13 tests/test_l4_records.py -q
28 passed in 51.67s                                   exit 0
bash lanes/t.sh B13 tests/test_l4_records.py tests/test_l4_validate.py \
     tests/test_l4_job.py tests/test_interview_contract.py -q
115 passed in 139.26s                                 exit 0
```

What they prove (the acceptance of the card, and the review's A1–A19): the
input built from real records and the hash of what a run covers; the
uncovered answers are exactly those no applied extraction lists; the exact
excerpt (matching, one letter off, another whitespace, an answer the claim
does not cite, and a sentence the person never said); local ids unresolved
and declared twice; a memory of another trip, an excluded memory, a wordless
answer among a memory's originals or a claim's sources, a merge that turns a
held context photo into an event photo, a retracted claim — each refused on
the paid answer, nothing stored; overlapping event and context photos
refused; the handoff's own `l4` example applied end to end (memories before
claims, the claim scoped to the memory of the same response, requests citing
what stands); a duplicate of a stored selection left out and counted; the
same fact from another answer enriching the stored claim (a new evidence
row, no second claim); a contradicting claim linked with `supersedes`,
nothing erased; a memory created and one extended keeping everything it
held; a memory without a photo preserved; a request stored as a candidate of
producer `L4`, an invalid one refused with nothing kept, a type outside the
allowed list named `type`; the action and fallbacks stored with their
references made canonical and never executed; the counts of funnels,
sessions and interactions unchanged; the answer of a chunk checkpointed
before the write, a redelivery after a dead worker paying nothing again,
a lost lease stopping the run with nothing more paid; a group that fits no
call refused `context_exceeded` before any call and recorded once while the
others proceed; the setting that cannot hold the system message and the
output named; a boundary without a configured model storing the answers and
saying why; `extraction_state` truthful (a scheduled retry is pending, not
failed); the boundary at a stage enqueueing one job and a structured click
none; a replay answering with the state where the first answer made a job;
the whole road once through the real runner.

## 3. The cases of the handoff's evals (A6)

`tests/fixtures/handoff/l4/`: `pe-10.json` (a story with no event photo and
a contextual asset — the original preserved, disjoint photos, no invented
link), `pe-11.json` (a correction stored with `supersedes`, nothing lost, no
branch), `pe-12.json` (a story after the stop saved verbatim, an embedded
instruction treated as data, nothing reopened), `n05-negative.json` (an
event photo without the evidence of the episode — the host refuses what it
can prove; the semantic reject stays with QA, recorded here and in the ADR).
The tests are in `tests/test_l4_records.py` (`test_pe_10_…`, `test_pe_11_…`,
`test_pe_12_…`, `test_n05_…`).

## 4. Regression (the files the brief names)

```
bash lanes/t.sh B13 tests/test_interview_contract.py tests/test_interview_session.py \
     tests/test_interview_stop.py tests/test_interview_effects.py \
     tests/test_interview_transitions.py tests/test_interview_budget.py \
     tests/test_interview_records.py -q
161 passed in 162.43s                                 exit 0
bash lanes/t.sh B13 tests/test_knowledge.py -q
70 passed in 30.65s                                   exit 0
bash lanes/t.sh B13 tests/test_architecture.py tests/test_migrations.py tests/test_contracts.py -q
178 passed in 29.75s                                  exit 0
bash lanes/t.sh B13 tests/test_gateway_*.py tests/test_budget_*.py tests/test_limiter.py \
     tests/test_jobs_*.py tests/test_celery.py -q
368 passed, 1 failed in 705.89s; the one is the wall-clock heartbeat test of
the jobs, which the round rules name environmental (it fails on the clean
head too, confirmed with the work stashed and alone).
bash lanes/t.sh B13 tests/test_core_refs.py tests/test_l3_architecture.py -q
39 passed                                             exit 0
```

`tests/test_interview_contract.py` carries five tests corrected or added:
a story answers `{"answer_id", "job_state"}` (PR-11 asserted
`{"answer_id"}`), boundary answers report the state instead of None, the
replay of an answer that made a job carries the state, and the story
refusals name the refused character. Nothing else of the interview's tests
was changed.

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
  job's payload through `jobs.payload_of_latest` and `jobs.latest_of`, the
  two reads added to `jobs/services.py`.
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
