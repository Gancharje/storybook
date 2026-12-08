# PR-16 evidence — L5 global literary plan, and its fix round

Commands run on the development machine (Windows x64) on 2026-12-08, against
the private PostgreSQL cluster, on the branch `tb/pr-16-literary-plan` at
`10a90e8`. The round fixes the first independent review (2 high, 6 medium,
7 low: every finding done). Nothing here contains secrets, server addresses
or personal paths.

## 1. Environment

No dependency changed: nothing was added to `pyproject.toml` and nothing new
is imported at run time. The lane sits on an older `main` (no jobs app, no
gateway client); the review's integration items are not part of this round.

Stand-ins, all under `tests/`: the completer (a stand-in for the gateway's
`complete`), the job (a `SimpleNamespace` as `jobs.interface.Job` sees one),
the snapshot builder (a callable `(trip, revision) -> mapping`, until
PR-15), and the owners (registered in the `owners` fixture: every record the
synthetic snapshots name exists for the trip of the test and is in force; a
test that needs an owner to refuse registers its own answer over it).

## 2. Commands and results (final state of the branch)

```
bash W/lanes/t.sh C16 tests/test_editorial_apply.py tests/test_editorial_input.py \
     tests/test_editorial_plan.py tests/test_core_refs.py tests/test_architecture.py \
     tests/test_migrations.py tests/test_contracts.py -q -p no:cacheprovider
386 passed in 45.19s                                  exit 0

bash W/lanes/t.sh C16 -q -p no:cacheprovider          # the full suite, once,
                                                      # under the shared lock
1035 passed, 10 skipped, 184 subtests passed in 298.05s   exit 0

python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
174 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

The review's run before the round, for comparison: the same seven test files,
356 passed. The full suite of the pre-review head ran in CI (PROGRESS.md).

## 3. What the tests of the round show

- A job delivered twice makes one call and one plan: the completer of the
  test answers every call with a fresh call id and a different plan, and the
  second delivery is answered from the database. Two deliveries of one job at
  the same moment (two threads, fresh call ids, one job id) store one plan.
- A trip that moved on, or was deleted, is refused with 409 before the
  snapshot is read: the completer was asked nothing. During the call no
  transaction is open, and a second connection takes the trip row with
  `FOR UPDATE NOWAIT`.
- The hero of the sparse snapshot carried only in the sources of a request
  is refused (`protected`); a protected story named only in a unit's own
  sources is refused, marked or not; a protected topic no unit is scoped to
  is refused (`missing_protected`).
- A protected asset that no available request can carry, a protected
  `component:` and a protected `unit:` are refused before the call, with
  their paths.
- The three tables of a plan are written once in the database: a raw
  `UPDATE`, an insert that turns into an update and a lone `DELETE` of the
  plan, of a unit or of a text spec are refused; the service's legal writes
  and the deletion of the trip are not.
- Only the twelve keys of spec/03 are sent (the fixtures' `label` never
  reaches the model); a value that looks like a path or a URL is refused
  with its path; a snapshot of another trip or revision, or one that names
  neither, stores nothing; a record its owner reports inactive, or not of
  the trip, is not usable and is not sent, and a kind without an owner is
  left as it is.
- The ladder of a synthetic trip of 200 photos holds the bound at every
  rung, drops nothing, and keeps exactly the share of text the rung
  promises; the last rung keeps `KEEP_CHARS`, never nothing, and below it
  nothing is sent and nothing is paid.
- Seven test blocks that enshrined the behaviour the review found broken
  were rewritten, not loosened: the two redelivery tests that used a
  completer with a fixed call id; the handler test that asserted the model
  was asked for a stale trip; the compact test that asserted an empty
  beginning at the last rung and the refusal test that asserted a floor of
  0; the complete-input test that asserted the builder's extra `label` key
  was sent; and the `shows` assertion that read every mention of a request
  as shown by it.
