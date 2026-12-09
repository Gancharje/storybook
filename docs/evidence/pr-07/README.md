# PR-07 evidence

Commands run on the development machine (Windows x64) against the lane's own
database (`lane_e3`, PostgreSQL 16 on 127.0.0.1:5433), on 2026-12-09, at the
head of `tb/pr-07-budget-telemetry` after the fix round of the review. Nothing
here contains secrets, server addresses or personal paths.

## 1. Environment

No dependency changed. No live model call was made: the Runware key does not
exist on this machine, and the live gate of the review (`gateway_probe --live
--stage PR-07 --model google:gemma@4-31b --model deepseek:v4@flash`) was not
run. Its result, the entry in `docs/budget-ledger.json`, and the report and
reconciliation after it remain for the Lead's authorized session (ADR-0036,
point 12). The ledger file stands at $0.00 charged.

## 2. Targeted tests (final state of the branch)

The files the review names, plus the gateway configuration and the jobs
support of the lane's runner tests:

```
bash lanes/t.sh E3 tests/test_budget_guard.py tests/test_budget_completer.py \
  tests/test_budget_commands.py tests/test_limiter.py tests/test_gateway_completer.py \
  tests/test_gateway_record.py tests/test_gateway_runtime.py tests/test_migrations.py \
  tests/test_architecture.py tests/test_settings.py tests/test_gateway_config.py \
  tests/test_jobs_support.py -q -p no:cacheprovider
459 passed, 1 skipped                                exit 0
```

Run twice: once after the fix round's code (in 122.11s) and once at the final
head, after the formatter joined three lines of committed files
(`travelbook/jobs/runner.py`, `tests/test_gateway_runtime.py`: token-stream
identical to the head before it; `tests/test_limiter.py`: the same tuple with
explicit parentheses), with the affected files run again:

```
bash lanes/t.sh E3 tests/test_budget_commands.py tests/test_limiter.py \
  tests/test_gateway_runtime.py -q -p no:cacheprovider
55 passed                                            exit 0
bash lanes/t.sh E3 tests/test_jobs_worker.py -q -p no:cacheprovider
58 passed, 1 failed                                  exit 1
```

The one failure is `test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
(`tests/test_jobs_worker.py`): a real-threads, real-clock test of PR-05's
lease. It failed with the lease value never extended while the same run's
other heartbeat test passed; it passed once in isolation in the same session
and failed in every other run. No file it exercises was changed by this round
(`travelbook/jobs/runner.py` differs from the head before it by formatting
only), and it is not in the review's command list. Recorded here for the
Lead; not changed by this lane.

```
python -m ruff check .
All checks passed!                                   exit 0
python -m ruff format --check .
221 files already formatted                          exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                  exit 0
```

The full suite runs in CI, on the head the Lead pushes.

## 3. What the fix round changed

Found already committed (verified against the review's rulings, each with its
tests): the lane onto PR-06's final gateway (Step 0); M1 resolve once; M2 the
token cap reserves the call's own bounds; M3 the limiter's places in
PostgreSQL with the wait bound of a job; M4 the guard and limiter kept after
the rebase; M5 the four figures of cost; M6 the estimate with its margin; M7
the append-only decisions; (a)–(e), (i) of PR-06's integration list; PR-07's
L1, L3, L5, L10, L12, L14; PR-06's fourth review L1–L4 and L6.

Left uncommitted by the interrupted round, completed and committed here:

- L7: the reason required for every manual move (the parser refuses its
  absence; both resolve paths write it), and `budget_report` lists the
  decisions a person made, in the JSON and in the text, in the order they
  happened — with tests, including the report's listing of three decisions.
- L4: in a paid mode the caps are read when Django starts; an unreadable file
  stops the process before a transport exists; offline it is left to the
  completer — tested through `GatewayConfig.ready`.
- L9: the rounding of an amount stated (eight places, ties half up) and one
  definition per figure of the report (counted at reserve).
- L11: a call of a job names the job's operation for its stage when the
  caller set none — tested; a call of no job keeps no stage.
- L8: the test that a paused job's row holds the sentence and none of the
  figures of the cap (the refusal carries them for the operator only).

Two defects of the committed round were found by the review's own tests and
fixed: the partial unique index of one prepared row stood in the migration
alone, so `makemigrations` wanted to remove it (declared in the model's Meta
now); and the gate imported the models of `trips` and `jobs` directly against
the module map (the job of a probe call is written by
`jobs.services.record` — a record, not work, delivered to no broker — and
the anchor trip is named by its label, which the architecture test is blind
to on purpose and leaves to review).

The spend cap of the spec (06:22, 08:17), implemented and tested here:
`DEV_TOTAL_BUDGET_USD` may not exceed the authorization of record, 5 USD
(a constant; refused at start-up and again when the caps are read); the
development cap counts what the ledger file charged — the live runs it
records, local and deployed — on top of this database's row;
`budget_report` exits with 2 when spending is frozen or the ledger stands
at the project cap.

## 4. Not done here

The live gate (no key on this machine — see above); the entry in
`docs/budget-ledger.json` (the Lead writes it after the live gate); the push
and the CI run (the Lead's); the full suite (CI, on the pushed head). The
`import random` the review named for PR-22's lane is recorded in ADR-0036,
not changed here.
