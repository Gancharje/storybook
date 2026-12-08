# PR-13 evidence

Commands run on the development machine (Windows x64) on 2026-12-08 against
the lane's own database (`lane_b13`, PostgreSQL 16 on `127.0.0.1:5433`),
through the lane wrapper. Nothing here contains secrets, server addresses or
personal paths. No live model call was made: the gateway is stood in for by
`tests.l1.Gateway` and `tests.l2.Model`, which run the validators the layer
gave them, exactly as `gateway.complete` would.

## 1. Environment

No dependency changed. The handoff's contract of L4 (`l4.schema.json`) and
its runtime prompt (`prompts/l4.md`) stand as they were copied in PR-03;
their SHA-256 is compared with the baseline by `tests/test_contracts.py`,
which still passes. One database migration was added:
`travelbook/knowledge/migrations/0006_extraction.py`.

## 2. The tests of this pull request (final state of the branch)

```
bash lanes/t.sh B13 tests/test_l4_job.py tests/test_l4_validate.py -q
35 passed in 80.47s                                   exit 0
bash lanes/t.sh B13 tests/test_l4_records.py -q
9 passed in 42.33s                                    exit 0
```

What they prove, in the order of the card's acceptance: the input built from
real records (an answer of each kind, a claim the interview itself stored, a
memory, the descriptions of the photos) and the hash of what a run covers;
the uncovered answers are exactly those no applied extraction lists; the
exact excerpt (matching, one letter off, another whitespace, an answer the
claim does not cite, and a sentence the person never said); local ids
unresolved and declared twice; a memory of another trip and an excluded
memory refused; overlapping event and context photos refused; a duplicate of
a stored structured selection left out and counted; a contradicting claim
linked to the one it corrects with nothing erased; a memory created, and one
extended so that its earlier answers, claims and photos are kept and the new
ones added; a memory without a photo preserved; a request stored as a
candidate of producer `L4` and an invalid one refused with nothing kept; the
action and its fallbacks stored and nothing executed; the budget refusing
the call -> the job paused with its reason and the answers still pending;
the attempts ending -> failed and still pending; the same input asked twice
-> one call; a redelivered job -> one call; a moved revision -> 409 and
nothing kept; the input too large -> chunks by funnel, nothing cut, a corpus
that fits no chunk refused; a boundary enqueues one job and a structured
click none; `extraction_state` and `job_state` at every step; the whole road
once through the real runner (`JOBS_EAGER`) against the stand-in gateway.

## 3. Regression (the files the brief names)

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
368 passed, 1 failed in 705.89s; the one, the wall-clock heartbeat test of
the jobs, passes and fails with the machine's load and fails on the clean
head too -- environmental (see 6).
bash lanes/t.sh B13 tests/test_core_refs.py tests/test_l3_architecture.py \
     "tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs" -q
39 passed, 1 failed; the heartbeat test alone: 1 failed
```

`tests/test_interview_contract.py`, `..._session.py` and `..._stop.py` carry
four corrected assertions: a story now answers `{"answer_id", "job_state"}`
(PR-11 asserted `{"answer_id"}`), and the answers that end a boundary report
the state of the extractions instead of None. Nothing else of the
interview's tests was changed.

## 4. The full suite, once, under the shared lock

```
bash lanes/t.sh B13 -q -p no:cacheprovider
3 failed, 2426 passed, 10 skipped, 184 subtests passed in 798.64s     exit 0
```

- `tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
  -- the wall-clock test the round rules name; fails on the clean head
  `6520bff` too (confirmed with the work stashed); environmental.
- `tests/test_core_refs.py::test_the_owners_of_the_kinds_are_registered_...`
  and `tests/test_l3_architecture.py::test_the_seam_for_the_runner_is_...`
  -- two stale tests of the base (the kinds with owners, last updated at
  PR-04; the seam of the knowledge app, written before any handler was
  registered), corrected in commit `d714049`; they pass with it.

## 5. Checks

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 289 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK                 exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS exit 0
```

## 6. Known limitations (stated, not hidden)

- The pending count of `extraction_state` is what the newest boundary named:
  an answer stored after the last boundary is counted at the boundary that
  ends its stage. `knowledge` may not import the interview (the module map
  of `tests/test_architecture.py`), so the count is read from the newest
  job's payload through `jobs.payload_of_latest`, the one read added to
  `jobs/services.py`.
- A response whose request cannot be stored refuses the whole output (the
  answers stay uncovered for the next boundary) -- the same rule PR-11
  applies to a chosen option, not a partial application.
- If another run covered part of a chunk while the call was in the air, this
  run records only what the trip still leaves uncovered of that chunk; the
  model's answer about the covered part is refused then (it is no longer
  shown), and the rest waits for the next boundary. The race of two
  boundaries at once loses nothing: each run re-reads the store before it
  writes.
- The action and its fallbacks are stored, never dispatched (PR-14). The
  handlers of L1, L2 and L3 are not registered on this lane.
