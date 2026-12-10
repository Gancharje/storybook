# PR-07 evidence

Commands run on the development machine (Windows x64) against the lane's own
database (`lane_e3`, PostgreSQL 16 on 127.0.0.1:5433), on 2026-12-09, at the
head of `tb/pr-07-budget-telemetry` after its third round — the lows of the
second review (`zcode-env/reviews/pr-07-lows-v1.md`, rulings V1–V14), one
commit per ruling, rebased onto `main` (`4cd4636`) by the Lead before the
round. Nothing here contains secrets, server addresses or personal paths.

## 1. Environment

No dependency changed (`docs/dependencies.md` holds the PR-07 line: base PR-06,
the live gate of at most 0.25 USD; nothing added). The lane itself made no
live model call: the Runware key does not exist on this machine, and nothing
of the lane's rounds reaches a network.

The live gate WAS run, by the Lead, on this branch's head as it stood after
the third round (`09a557b`), on 2026-12-09, against the lane's own database
(`lane_e3`), with one anchor trip — made once by the operator through
`trips.services.create_trip(user, *, language=..., consent=True)` and named
by its id — through the budget guard, under the stage cap PR-07:

- Run 1, 15:53:44–15:54:08, exit 0, the document printed: five paid calls,
  `"stopped": null`, spent 0.00011535 USD, reserved and unknown 0, `frozen`
  false; text and json_mode accepted for both models. The vision call of
  `google:gemma@4-31b` answered `invalid_contract` — the row holds
  `error_category` `invalid_output`, 93 output tokens, actual 0.00006588 USD,
  settled. The instruction had named four of the five fields it demanded
  (`asset_id` was never named): a model that answered exactly what it was
  asked for was marked `invalid_contract`. Closed below by G3.
- Run 2, 15:58:39, the same anchor trip: the command crashed with a traceback
  and printed no document — `django.db.utils.IntegrityError: duplicate key
  value violates unique constraint "jobs_job_key"`, the key
  `(trip_id, revision, operation, input_hash, prompt_version, config_version)`
  of run 1's record of the same call, whose input hash named only
  `"model/selector"`. It crashed before the first paid call of run 2, so
  nothing was spent — by the order of the calls, not by design. Closed below
  by G1 and G2.

The fourth round closes the two defects of the live run, one commit per
ruling: G1 — one run id per run, printed as `"run"` in the document and named
by the hash of every call's input, so the anchor serves many runs and a
re-run pays again and counts again; G2 — a record that cannot be made is a
clean refusal (`record` raises `LookupError` naming the key a record already
holds; the gate answers with a document that says `record_refused`, exits 1,
and asks the transport nothing for the rest of the run); G3 — the vision
instruction names every field of the expected object, `asset_id` included,
and one test holds the two together. Amended on 2026-12-09 by the follow-up
fix on the branch `fix/jobs-heartbeat-clock`: the clean refusal of G2 is the
taken key alone — an integrity error whose constraint is `jobs_job_key`,
read on the driver error the `django.db` wrapper carries as its cause — and
any other integrity error is raised as it is, never named a taken key. The
second round of that branch (its ruling S5, `45a8507`) made the gate's
answer complete: a record the database refuses for any other reason stops
the gate the same way, before any paid call and with a document —
`record_refused_other_integrity`, naming the constraint the driver gave, or
`unknown` when it names none — and the exit 1, never a traceback.

The Lead ran the gate again on the FINAL head of the fourth round
(`3c72ce6`), on 2026-12-09, against the same anchor trip — the second run
against one anchor, which is what G1 and G2 are for:

- Run 3, 16:35:51–16:36:14, exit 0, the document printed in full
  (`live-gate.json` beside this file): `"run"` is named, `"stopped": null`;
  five paid calls; text and json_mode accepted for both models; the vision
  call of `google:gemma@4-31b` answered `invalid_contract` AGAIN, now under
  the complete instruction of G3 (378 input, 94 output tokens, actual
  0.00006648 USD, settled). The gate's vision test demands one exact object;
  the model did not return it in either run. It is a finding about the model
  on this test, not about the guard — the call was reserved, made, settled at
  its actual cost and recorded like every other; it is carried to PR-08 (L1
  uses this model) and to PR-32 (the calibration).
- After it, `budget_report`: ledger spent 0.00023176 USD, reserved 0,
  unknown 0, frozen no; ten logical calls, ten paid attempts, eight accepted;
  stage PR-07 spent 0.00023176 of its cap 0.25; the project budget 5.00 with
  4.99976824 remaining. `budget_reconcile`: no call whose money is held.
- The key appears in no output: every document and every log line of the
  three runs was scanned for it before it was read (zero occurrences).
- The entry in `docs/budget-ledger.json` is written: stage PR-07
  `settled_actual_usd` 0.00023176, the totals and `remaining_usd`
  4.99976824, four entries (one per run and model, L-0001 … L-0004) whose
  sums are the stage's counters — what `tools/check_engineering_kit.py`
  requires in both directions.
- One line of the kit's own self-test changed with it
  (`tools/test_check_engineering_kit.py`, `test_counter_without_entry_fails`):
  it read the repository's ledger and assumed no entry for PR-07 would ever
  exist; with the first real one the checker names the entries' sum instead
  of a missing entry. The test is built from an empty ledger now
  (`ledger_with([])`), so it holds whatever the real ledger carries.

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
code of an error). Recorded for the Lead; not changed by this lane. Closed
on 2026-12-09 by the follow-up fix on the branch `fix/jobs-heartbeat-clock`:
the same guarantee — the heartbeat extends the lease while the handler runs,
so the reconciler takes nothing back — proven on the clock of the jobs, the
beats moving the clock themselves, red first on this machine (`AssertionError:
fenced`, with the extension removed by a temporary local edit and reverted)
and green three times in a row; the commands and exit codes stand in
`PROGRESS.md`, the section "Fix on the jobs carried out of PR-07". The same
guarantee holds for the three assertions of that round verbatim, none
loosened — and, since the second round of that branch (its ruling S1,
`fc4eb78`), for the cadence too: the beat must wait a third of the lease,
and no read of the lease may find less than a beat of it left. The
reconciler's "tenth past the expiry the claim wrote" is read off the
handler's first read of the row — the claim's where that read wins against
the first beat, which it does whenever the test runs. Amended
by the ruling on the seam's default (the branch's last commit): the pause of
the heart is not a sleep — its default is the heart's own `stop.wait(interval)`,
the same call, the same thread and the same order as before the fix, so a
stop arriving mid-wait wakes the heart at once; the beats of the test take
the stop event and the interval, move the clock and then wait as the test
needs.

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

The live gate on the final head and the ledger entry (the Lead's; the run of
2026-12-09 above was the Lead's too — no key on this machine); the push and
the CI run (the Lead's); the full suite (CI, on the pushed head). The
`import random` the review named for PR-22's lane is recorded in ADR-0036,
not changed here.
