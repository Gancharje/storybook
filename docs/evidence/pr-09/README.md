# PR-09 evidence

Commands run on the development machine (Windows x64, the private PostgreSQL
cluster the repository names at `127.0.0.1:5433`) on 2026-12-09, on the
integration round of the lane onto the final PR-05, PR-06/07 and PR-08
(rebased onto `7605a96`; the head the records commit rides on is `65fc3b8`).
Nothing here contains secrets, credentials or personal paths.

## 1. Environment

No dependency changed, no live model call was made: L2 is written and tested
offline against the contracts of PR-03, the runtime prompts of the baseline,
and stand-ins for the assets service and the gateway (`tests/l1`,
`tests/l2`) — except two tests that drive the seam with PR-04 on real
uploaded rows (`tests/test_l2_with_photos.py`). The runtime prompts are the
v1.3 baseline byte for byte; `tests/test_l2_prompt.py` pins
`BASELINE_PROMPT_VERSION` to their SHA-256.

Every command below runs from the repository through the lane wrapper,
`PYTHONIOENCODING=utf-8 bash lanes/t.sh B <files> -q -p no:cacheprovider`,
against the lane's own database. One pytest process at a time; the full
suite is not run locally, for CI.

## 2. Targeted tests (final head, one process per command)

```
bash lanes/t.sh B tests/test_l2_grouping.py …
  55 passed                                            exit 0
bash lanes/t.sh B tests/test_l2_prompt.py tests/test_l2_records.py \
    tests/test_l2_scale.py tests/test_l2_topics.py tests/test_l2_validate.py \
    tests/test_l2_with_photos.py tests/test_contracts.py
  398 passed                                           exit 0
bash lanes/t.sh B tests/test_l2_job.py
  15 passed                                            exit 0
bash lanes/t.sh B tests/test_contracts.py tests/test_core.py \
    tests/test_l2_validate.py        (after the one-copy fix)
  329 passed, 2 skipped                                exit 0
bash lanes/t.sh B tests/test_l2_grouping.py tests/test_knowledge.py
  128 passed                                           exit 0
bash lanes/t.sh B tests/test_core_refs.py tests/test_surface.py \
    tests/test_architecture.py tests/test_jobs_services.py
  178 passed                                           exit 0
bash lanes/t.sh B tests/test_budget_guard.py tests/test_budget_commands.py \
    tests/test_limiter.py tests/test_gateway_completer.py \
    tests/test_l1_pipeline.py tests/test_gateway_config.py   (PR-07, PR-08)
  312 passed                                           exit 0
bash lanes/t.sh B tests/test_jobs_worker.py tests/test_jobs_services.py \
    tests/test_migrations.py
  141 passed, 1 failed                                 exit 1
bash lanes/t.sh B tests/test_settings.py
  136 passed, 1 skipped                                exit 0
```

The one failure is
`tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
— real threads and the real clock under this machine's load; it failed alone
twice after the batch, the same false failure the rounds of PR-07 and PR-08
recorded. It is environmental and not changed.

The full suite: not run locally, for CI — in CI on the head the Lead pushes
(the merge requires its six green checks).

Collected, per module of this pull request: `tests/test_l2_grouping.py` 55
tests; `tests/test_l2_job.py` 15; `tests/test_l2_records.py` 21;
`tests/test_l2_scale.py` 11; `tests/test_l2_topics.py` 19;
`tests/test_l2_validate.py` 103; `tests/test_l2_prompt.py` 36;
`tests/test_l2_with_photos.py` 2; `tests/test_contracts.py` carries the one
parametrized test of the shared rule of a storable text (84 rows: every
member of Cc the rule refuses, the nine bidi controls, a lone surrogate, the
kept line breaks and format characters, and `named`).

## 3. What the integration round changed (on top of the four reviews)

- The runner (PR-05) registers `l2` at the application's start and enters
  the handler outside any transaction; a blocked barrier
  (`analysis_incomplete`, `not_grouped`, `grouping_stale`) pauses the job
  with the layer's sentence, and a real `conflict` stays stale
  (`tests/test_l2_job.py`).
- The gateway (PR-06/07) binds the completion bound and the reserve of an
  `l2` call to `L2_OUTPUT_TOKENS`, and the input budget holds to the
  context the dated snapshot documents for the configured model when it is
  smaller (`runtime.documented_context`); the validator hands the gateway at
  most `MAX_REPORTED` problems.
- The gateway's pause codes are no failure of the grouping: a budget refusal
  ends the attempt paused, with no failed grouping and nothing paid.
- The checkpoint of PR-05 keeps the answer of every paid call with the job,
  keyed by the exact bytes of its prompt; an attempt that runs again answers
  what it paid for from the checkpoint — a prompt of one job is paid for
  once (PR-07's note (c)) — and a stored answer that cannot be read again
  pauses the job with the reason named, instead of a second paid call.
- PR-08's parity: one copy of the storable rule (`core.text.unstorable`
  handed on by `contracts.checks`; the rebase's auto-merge had carried a
  second local copy back into `checks.py` — removed, found by the round's
  lint), the validators' words the words of `services._text`, and the corpus
  is what `trips.services.assets_ready` hands over — a photo still being
  normalised is counted among the waiting, not grouped quietly without.
- The attempt of a job is kept only as the column holds it (1 < attempt ≤
  32767, else None) and a delivery past the runner's cap (`max_attempts`)
  pays for no new call.

## 4. What the tests show

- The corpus is grouped whole when it fits one call, and otherwise in chunks
  (oldest first, each photo in exactly one chunk, nothing cut) with one
  reconciliation call over the complete index; the fit of the index is
  estimated after every chunk, so a corpus that cannot be reconciled stops
  after the first chunk that proves it (PE-06 accepted and refused).
- Coverage: the union of the topics covers all 18 and all 200 photos; a
  photo in no topic, an object outside its topic's photos, a reference
  outside what the call was shown, an invented place, and an output too
  large to be complete are each refused whole, never cut (N02, PE-04,
  PE-05).
- Nothing is paid for a result that cannot be written: reuse before any
  call, the revision read again under the lock of the trip row before every
  call — the lock is still held while the grouping is looked for, proved by
  a `FOR UPDATE NOWAIT` probe from a third connection — the index checked
  between chunks, `L2_MAX_CHUNKS` refused before the first call, a plan or
  an index that fits no call refused with `context_exceeded`, a handler
  entered inside a transaction refusing to pay.
- The grouping is written once: one transaction under the advisory lock and
  the unique constraint of the database, duplicate delivery stores one
  grouping, a refused or conflicting answer stores nothing, the rows leave
  only with a deleted trip. The barrier reads the revision and looks for the
  grouping in one transaction under the trip row lock.
- The one rule of a storable text (`core.text.unstorable`, handed on by
  `contracts.checks`) refuses exactly a lone surrogate, a control character
  other than newline, tabulator and return, and the bidirectional controls,
  named by code point; every other format character — the zero-width joiner
  of a family emoji, the soft hyphen among them — and a CRLF ending are kept
  as typed, in a topic title, in an analysis description and in a component
  text. It is said by the validators of an answer with the words the writers
  say it with, and said again by the services when they write.
- Two tests drive the seam with PR-04 on real uploaded rows: the grouping
  reads the photos the trip really holds through `trips.services.assets_ready`
  and adds a member by the reference of a real row.
- The runner seam: the registration at the start, the blocked barrier paused
  and not stale, the budget refusal kept as no failure, the chunk answered
  from the checkpoint on the second attempt, the unreadable stored answer
  pausing the job.

## 5. Known limits

- Every size in the tests (the budget that splits a corpus into chunks) is
  derived from the same estimator the plan uses, so the chunking tests prove
  the splitting logic, not the real token bounds; the measured numbers come
  with the live gate of PR-32.
- Offline only: the live gate of PR-32 has not been run; no token of a
  provider was spent on this pull request.
- The full suite runs in CI on the head the Lead pushes; the targeted set
  above is what the development machine ran.

## 6. Records

`docs/decisions.md`, ADR-0038, amended with the integration (the runner's
registration and pause, the gateway's binding and pause codes, the
checkpoint and reuse, PR-08's parity) and with what still waits (the
enqueuer, the superseded grouping's requests in PR-19, the waits in PR-07's
sync, the measure of PR-32).
