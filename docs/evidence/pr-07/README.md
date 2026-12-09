# PR-07 evidence

Commands run on the development machine (Windows x64) against the lane's own
database (`lane_e3`, PostgreSQL 16 on 127.0.0.1:5433), on 2026-12-09, at the
head of `tb/pr-07-budget-telemetry` after its third round — the lows of the
second review (`zcode-env/reviews/pr-07-lows-v1.md`, rulings V1–V14), one
commit per ruling, rebased onto `main` (`4cd4636`) by the Lead before the
round. Nothing here contains secrets, server addresses or personal paths.

## 1. Environment

No dependency changed (`docs/dependencies.md` holds the PR-07 line: base PR-06,
the live gate of at most 0.25 USD; nothing added). No live model call was
made: the Runware key does not exist on this machine, and the live gate —
`gateway_probe --live --stage PR-07 --trip <anchor> --model
google:gemma@4-31b --model deepseek:v4@flash`, where the anchor trip is made
once by the operator through `trips.services.create_trip(user, *,
language=..., consent=True)` and named by its id — was not run. Its result,
the entry in `docs/budget-ledger.json`, and the report and reconciliation
after it remain for the Lead's authorized session (ADR-0036, point 12). The
ledger file stands at $0.00 charged.

## 2. Step A, verified before the round (the Lead's rebase, checks of the lane)

```
python -m ruff check .                    All checks passed!            exit 0
python -m ruff format --check .           222 files already formatted   exit 0
python manage.py makemigrations --check --dry-run
                          No changes detected                           exit 0
```

The twelve files the review names, first attempt at the rebased head:

```
bash lanes/t.sh E3 tests/test_budget_guard.py tests/test_budget_completer.py \
  tests/test_budget_commands.py tests/test_limiter.py tests/test_gateway_completer.py \
  tests/test_gateway_record.py tests/test_gateway_runtime.py tests/test_migrations.py \
  tests/test_architecture.py tests/test_settings.py tests/test_gateway_config.py \
  tests/test_jobs_support.py -q -p no:cacheprovider
241 passed, 1 skipped, 218 errors (setup) in 158.07s                   exit 1
```

The 218 errors are all `connection timeout expired` against the lane's
database on the shared cluster — the same warning appears under
`makemigrations --check` — environmental, not a red test. The database
answered again, and the same command was re-run:

```
459 passed, 1 skipped in 48.61s                                        exit 0
```

which is the count the second round recorded. No test that was green at the
review's head `72a7690` is red now.

## 3. The third round (V1–V14), final state of the branch

The twelve files the review names, plus the two jobs files the round's
changes touch (`travelbook/jobs/runner.py` — the wait the limiter invents is
asked with the jitter of the runner; `travelbook/jobs/services.py` — a record
names the trip by its id and is of the record's own operation):

```
bash lanes/t.sh E3 tests/test_budget_guard.py tests/test_budget_completer.py \
  tests/test_budget_commands.py tests/test_limiter.py tests/test_gateway_completer.py \
  tests/test_gateway_record.py tests/test_gateway_runtime.py tests/test_migrations.py \
  tests/test_architecture.py tests/test_settings.py tests/test_gateway_config.py \
  tests/test_jobs_support.py tests/test_jobs_services.py tests/test_jobs_worker.py \
  -q -p no:cacheprovider
613 passed, 1 skipped, 1 failed in 206.87s                             exit 1
```

The one failure is `test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
(`tests/test_jobs_worker.py`): a real-threads, real-clock test of PR-05's
lease — the worker is fenced when the reconciler runs while the handler is
still in its `time.sleep`. It is the same false failure the second round
recorded (the lease never extended under load), at a head before this round
as well; it passed alone twice in this session and failed alone three times
afterwards, with the code identical. No file it exercises was changed by this
round's code in a way that reaches it (`runner.asked_wait` only reads the
code of an error). Recorded for the Lead; not changed by this lane.

```
python -m ruff check .                    All checks passed!            exit 0
python -m ruff format --check .           222 files already formatted   exit 0
python manage.py makemigrations --check --dry-run
                          No changes detected                           exit 0
python -I tools/test_check_engineering_kit.py
                          Ran 35 tests ... OK                           exit 0
python -I tools/check_engineering_kit.py .
                          engineering kit: PASS                         exit 0
```

The full suite runs in CI, on the head the Lead pushes.

## 4. What the third round changed (one commit per ruling)

- V1: a row deleted mid-call is settled at the real outcome through the
  completer's `_end` (the fields stand on the instance, the guard's own
  fallback settles them; the hold is never kept); `budget_reconcile` prints
  what is held for no row — the difference between the ledger and the calls
  it can list; `budget_resolve --uncharged --reason` releases it with a
  decision whose `model_call_id` is NULL.
- V2: `budget_resolve` refuses a succeeded call settled at a known cost; one
  that succeeded without a known cost is ended at the person's figure, the
  figure written on the row (the guard-level test of M1's own case rewritten
  to the ruled behaviour).
- V3: only the two resolve commands count as a resolve; a person's accept
  does not stand in the way of ending the call, and `budget_accept` refuses
  a call that is not succeeded.
- V4: the listing says what the LEDGER holds — the reservation with its
  margin — so the lines add up to the ledger.
- V5: the calls cap admits by the same predicate the counter counts with; at
  exactly the cap a re-run of a counted call is admitted.
- V6: a cost is a finite non-negative figure; NaN, a negative figure and
  Infinity settle as unknown, never as known.
- V7: the limiter's row keeps the greater expiry of its holds; a give-back
  for a hold past its own expiry reclaims nothing; the runner draws the
  limiter's own `busy` wait with `clock.uniform` — a wait the provider
  named, and one that names what is left of a timeout, are kept as they
  stand (first applied wider, corrected after PR-06's
  never-below-Retry-After contract failed).
- V8: one test holds the runner's pause and wait codes to the codes the
  gateway refuses with.
- V9: ADR-0035 amended (dated note): an `attempt_underway` wait costs the
  job no attempt.
- V10: the report's stream is read where the command exits 2, and every
  reason of the exit names itself in what was printed; a gate that stopped
  exits with 1 and still prints its document.
- V11: the gate names its anchor trip by `--trip <id>` — made once by the
  operator through `trips.services.create_trip`; the command writes no user
  and no trip of its own; the records read the revision through the anchor
  trip's own row (`jobs.services.trip_state`, through the foreign key the
  jobs declare); the architecture test refuses `get_model(` in domain code,
  with the exceptions named in one place (`_LABEL_LOOKUPS`, today empty).
- V12: a record is of the record's own operation (`probe`), never a
  product's; no handler answers for it; a unit test of its own.
- V13: ADR-0036 amended (dated note): a stage file blocks every product call
  that names its operation as its stage until the file lists it (for PR-35
  and PR-36); the double count of a database whose spend is also written
  into the ledger file refuses sooner and never overspends.
- V14: the two proofs the review found missing: two completer calls that
  differ only in the response format carry two fingerprints (and a repair
  keeps its own call's); a caller's mapping that differs from the row moves
  the row's figure, never its own.

Records last: ADR-0036's points 3, 6, 8, 9 and 12 state the behaviour of the
final head; PROGRESS.md carries the round's result; this file is the
evidence. The full suite is CI's, on the head the Lead pushes.

## 5. Not done here

The live gate (no key on this machine — see above); the entry in
`docs/budget-ledger.json` (the Lead writes it after the live gate); the push
and the CI run (the Lead's); the full suite (CI, on the pushed head). The
`import random` the review named for PR-22's lane is recorded in ADR-0036,
not changed here.
