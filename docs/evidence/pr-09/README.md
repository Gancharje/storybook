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
  once (PR-07's note (c)). On the moved head the key carries the versions in
  force (model, prompt, configuration — W3), and a stored answer that cannot
  be read again is not kept: the call is asked again, and what a committed
  answer that could not be written is, the gateway's own `result_accepted`
  pause says (W4).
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
  not kept and its call asked again.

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
enqueuer, the superseded grouping's requests in PR-19, the measure of
PR-32). The waits of the gateway and the unreadable stored answer are said
by what holds on the moved head (W1, W4), not as deferrals.

## 7. The move onto PR-08's final head, and the seven rulings (2026-12-10)

The lane moved onto PR-08's eighth-round head `70354c6`:
`git rebase --onto 70354c6 7605a96` over the 34 own commits, with the union
driver for `PROGRESS.md` and `docs/decisions.md`. Three conflicts:
`docs/dependencies.md` twice (the base's rows for PR-08 and PR-09 kept —
they describe this head), `travelbook/knowledge/l1_job.py` (the base's
`_LazyCompleter` kept; PR-09's own docstring sentence about L2 sharing the
lazy shape re-applied), `travelbook/gateway/runtime.py` (the base's tail
kept; PR-09's `documented_context` seam re-applied, `__all__` merged).
No duplicate heading, `lanes/` row, ADR heading or long line in the records
after the union. The safety ref before the move: `tb/backup-pr-09-pre-b8`
at `baf03cf`.

The names PR-09 imports from the base's modules were checked against
`70354c6`; one was wrong: `l2_job.py` imported `LazyCompleter`, which the
base spells `_LazyCompleter` (the ImportError broke every process start at
`l2_job.py:538` — seen red before the fix). Every other name
(`gateway.interface`, `runtime.mode`, `jobs.registry`, `jobs.interface`,
`PAUSE_CODES`, `jobs.services.checkpoint`/`pause`, `core.refs`,
`l1.compact`, `l1.payload_contract`, `l1_job.register`) matched.

Every new or rewritten test was seen red on the code before its change:
the live-path test through `register()` and the runner (ImportError at
`l2_job.py:538`), the JSON-format test (`assert None == {'type':
'json_object'}` at `tests/test_l2_job.py:483`), the wait test (a
`Grouping (failed)` row at `tests/test_l2_job.py:312`), the
revision-moves test (`len(transport.requests) == 1` failed with 2 at
`tests/test_l2_job.py:588`), the model-changes test
(`['chunk:2/2', 'reconciliation']` vs the three calls at
`tests/test_l2_job.py`), the unreadable-answer test (`'fenced' ==
Status.SUCCEEDED` at `tests/test_l2_job.py:444` against the old code),
the start-up check test (`DID NOT RAISE ImproperlyConfigured`). W5 sharpens
a test of a rule that stands; no red applies to it.

Commands on the final head, one process per command, exit codes as shown:

```
bash lanes/t.sh B tests/test_l2_grouping.py tests/test_l2_job.py \
    tests/test_l2_prompt.py tests/test_l2_validate.py
  216 passed                                            exit 0
bash lanes/t.sh B tests/test_l1_pipeline.py tests/test_gateway_config.py \
    tests/test_contracts.py                            (PR-08's files, unchanged)
  331 passed                                            exit 0
bash lanes/t.sh B tests/test_jobs_worker.py
  60 passed                                             exit 0
bash lanes/t.sh B tests/test_architecture.py tests/test_migrations.py
  65 passed                                             exit 0
python -m ruff check .                 All checks passed!   exit 0
python -m ruff format --check .        263 files already formatted   exit 0
DATABASE_URL=…/lane_b python manage.py makemigrations --check --dry-run
  No changes detected                                   exit 0
python -X utf8 tools/test_check_engineering_kit.py     OK     exit 0
python -X utf8 tools/check_engineering_kit.py .        engineering kit: PASS   exit 0
pytest --collect-only -q tests/test_l2_grouping.py \
    tests/test_l2_job.py tests/test_l2_validate.py    180 collected   exit 0
```

`git diff 70354c6 HEAD` on PR-08's own files is empty for: the budget
ledger, `docs/dependencies.md`, both evidence READMEs of PR-07 and the
PR-08 one, the probe fixture, `tests/l1.py`, `test_budget_commands.py`,
`test_gateway_config.py`, `test_jobs_services.py`, `test_l1_prompt.py`,
`test_l1_validate.py`, both engineering-kit tools, `contracts/prompts/l1.md`,
`gateway/completer.py`, `gateway/interface.py`, `gateway_probe`,
`jobs/registry.py`, `jobs/services.py`, and `l1_probe`. What PR-09's own
commits add on top of the base there, each named: `gateway/config.py` the
`l2` binding of `output_bound`, `gateway/runtime.py` `documented_context`
(both of the budget-binding commit); `jobs/interface.py` the naming of
`max_attempts`; `tests/handoff.py` the L2 fixtures of the first commit;
`tests/test_l1_pipeline.py` a new format-character test;
`tests/test_contracts.py` the rule said for every member of Cc;
`knowledge/l1_job.py` one docstring sentence (the T1 touch: the base's
`_LazyCompleter` spelling kept, PR-09's sentence about L2 sharing the lazy
shape re-applied). The records (`PROGRESS.md`, `docs/decisions.md`) carry
both lanes' sections, unioned and deduped.

The full suite: not run locally, for CI.

## 8. The gate of the grouping, and the stage of the live calls (2026-12-10)

The Lead runs the live gate of L2 while PR-08 finishes (the paid calls are
the Lead's; the lane made none). The gate is
`python manage.py l2_probe --live --trip <id> --stage PR-09`: one grouping
of all the photos of the trip through the real handler and the real runner,
one JSON document of ids and counts (photos in scope and accepted, the job
with the runner's `reason` when it paused, the grouping's themes as ids with
member counts, photos outside every theme, the chunks and their sizes, the
calls with their outcome and cost), exit 0 only when a grouping was accepted
by this run's calls. `--offline [--fixtures <directory>]` rehearses it over
synthetic answers (`tests/fixtures/knowledge/probe/l2.json` covers a
rehearsal corpus of three, `tests.l2.Corpus`); `--input-tokens N` lowers the
budget of one call for the run, so a small corpus is split and the
reconciliation call runs. `--stage` is checked before anything is queued
against the labels the process knows; `--offline` refuses a live-mode
process (the paid client of `completer_of_mode` — PR-08's tenth round
replaces the refusal with a public read of the fixture completer, adopted at
this lane's final move).

The stage PR-09 (cap 0.10 USD) is in the kit's owner-authorization table and
the ledger's stage lists, created by the Lead on 2026-12-10 inside the
authorized total of 5.00 USD, under the owner's confirmation of 2026-12-10
quoted in the ADR. Tests of this round, each red once before its fix
(`bash lanes/t2.sh B … -q`): the stage table (the kit self-test:
`KeyError: 'PR-09'`), the stage typo (`Regex pattern did not match … Actual
message: '--trip names no active trip'` — the probe ran past the unknown
label), the offline-in-live refusal (`Actual message: 'AssertionError:
offline: an HTTP client or a socket was made'` — the naive
`completer_of_mode` built the paid client). Green at the end of the round:
the nine probe tests of the new block in `tests/test_budget_commands.py`
(7 in the first green run, the stage and the refusal after their fixes), the
kit self-tests 37 OK. The wider files and the full suite: CI.
