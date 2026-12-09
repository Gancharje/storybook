# PR-09 evidence

Commands run on the development machine (Windows x64, the private PostgreSQL
cluster the repository names at `127.0.0.1:5433`) on 2026-12-08, unless
marked otherwise. Nothing here contains secrets, credentials or personal
paths.

## 1. Environment

No dependency changed, no live model call was made: L2 was written and tested
offline against the contracts of PR-03, the runtime prompts of the baseline,
and stand-ins for the assets service and the gateway (`tests/l1`,
`tests/l2`) — except two tests that drive the seam with PR-04 on real
uploaded rows (`tests/test_l2_with_photos.py`). The runtime prompts are the
v1.3 baseline byte for byte; `tests/test_l2_prompt.py` pins
`BASELINE_PROMPT_VERSION` to their SHA-256.

Every command below runs from the repository with the environment
`DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/<database>` and
`DJANGO_SETTINGS_MODULE=travelbook.settings.local`, as "Environment and run
commands" of `PROGRESS.md` names them; the round ran against the lane's own
database on the same cluster.

## 2. Targeted tests (final state of the branch)

```
DATABASE_URL=… DJANGO_SETTINGS_MODULE=travelbook.settings.local \
python -m pytest tests/test_l2_grouping.py tests/test_l2_records.py \
    tests/test_l2_scale.py tests/test_l2_topics.py tests/test_l2_validate.py \
    tests/test_l2_prompt.py tests/test_l1_with_photos.py \
    tests/test_l2_with_photos.py tests/test_architecture.py \
    tests/test_knowledge.py tests/test_settings.py tests/test_l1_pipeline.py -q
499 passed, 1 skipped                                 exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
205 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py         exit 0
python -I tools/check_engineering_kit.py .            exit 0
```

The full suite: not run locally, for CI — in CI on the head the Lead pushes
(the merge requires its six green checks).

Collected, per module of this pull request: `tests/test_l2_grouping.py` 53
tests; `tests/test_l2_records.py` 21; `tests/test_l2_scale.py` 11;
`tests/test_l2_topics.py` 19; `tests/test_l2_validate.py` 103;
`tests/test_l2_prompt.py` 36; `tests/test_l2_with_photos.py` 2. The branch
carries three fix rounds after independent reviews; every finding was fixed
with the test the fix names.

## 3. What the tests show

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
  call, the index checked between chunks, `L2_MAX_CHUNKS` refused before the
  first call, a plan or an index that fits no call refused with
  `context_exceeded`, a handler entered inside a transaction refusing to
  pay.
- The grouping is written once: one transaction under the advisory lock and
  the unique constraint of the database, duplicate delivery stores one
  grouping, a refused or conflicting answer stores nothing, the rows leave
  only with a deleted trip. The barrier reads the revision and looks for the
  grouping in one transaction under the trip row lock — a second connection
  that holds the row holds the barrier back.
- The one rule of a storable text (`contracts.checks.unstorable`) refuses
  exactly a lone surrogate, a control character other than newline, tabulator
  and return, and the bidirectional controls, named by code point; every
  other format character — the zero-width joiner of a family emoji, the soft
  hyphen among them — and a CRLF ending are kept as typed, in a title, in an
  analysis description and in a component text. It is said by the validators
  of an answer and again by the services when they write; the parity is
  compared with the writers of the records themselves.
- Two tests drive the seam with PR-04 on real uploaded rows: the grouping
  reads the photos the trip really holds through `trips.services.assets_ready`
  and adds a member by the reference of a real row.
- The tests that run the handler run it outside a transaction (one mark,
  `runs_the_handler`); the other tests of the modules keep the faster
  rolled-back database.

## 4. Known limits

- Every size in the tests (the budget that splits a corpus into chunks) is
  derived from the same estimator the plan uses, so the chunking tests prove
  the splitting logic, not the real token bounds; the measured numbers come
  with the live gate of PR-32.
- Offline only: the live gate of PR-32 has not been run; no token of a
  provider was spent on this pull request.
- Waiting for integration (ADR-0038, "Waiting for integration"): the
  enqueuer and the job payload, the registration of the `l2` handler, the
  meaning of a 409 for a blocked state, the component requests of a
  superseded grouping, the checkpoint between chunks and the reuse of chunk
  answers between attempts.

## 5. Records

`docs/decisions.md`, ADR-0038 (chunks and the manifest, one transaction
under the trip row lock, reuse before any call, superseding, the barrier
under the lock, the estimator and its limits, the one rule of a text with
its code points and its kept format characters, the versions, the reserve
and the gateway's maximum output, and what waits for integration).
