# PR-16 evidence — L5 global literary plan, and its fix rounds

Commands run on the development machine (Windows x64) on 2026-12-08 and
2026-12-09, against the private PostgreSQL cluster. The branch
`tb/pr-16-literary-plan`: the first fix round (2 high, 6 medium, 7 low of
the first review, all done) at `441dbed`, green in CI (run 48138462014);
the second fix round (0 high, 2 medium, 13 low of the second review) at
`78ec56d`; the third review of `c95bf25`: MERGE, 0 high, 0 medium, 6 low,
green in CI (run 48177742902); the fourth round takes the six lows — the
run on its head is the Lead's. V6 of the second review is PARTLY done, as
ruled: the shared rule of what the records keep is called by `catalog`,
`knowledge` and `editorial`; `trips` keeps its own name clause until the
rule's home moves to `core.text` (section 5, and ADR-0045 item 11).
Nothing here contains secrets, server addresses or personal paths.

## 1. Environment

No dependency changed: nothing was added to `pyproject.toml` and nothing new
is imported at run time. Sections 2–5 were run on the lane as it stood
before its catch-up (on an older `main`: no jobs app, no gateway client);
section 6 is the catch-up onto `main` at `df872d1` — the runner, the
gateway and the budget guard of PR-04 … PR-07 are the lane's base now.

Stand-ins, all under `tests/`: the completer (a stand-in for the gateway's
`complete` — a layer's tests take one by the interface; the real gateway is
what the runner tests of section 6 raise against), the snapshot builder (a
callable `(trip, revision) -> mapping`, until PR-15), and the owners
(registered in the `owners` fixture: every record the synthetic snapshots
name exists for the trip of the test and is in force; a test that needs an
owner to refuse registers its own answer over it). The stand-in job of the
earlier rounds is gone since section 6: the handler runs real jobs through
the real runner.

## 2. Commands and results (the first fix round, at `441dbed`)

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
  with its path (the second round narrows this to where an address is
  named -- section 4); a snapshot of another trip or revision, or one that
  names neither, stores nothing; a record its owner reports inactive, or
  not of the trip, is not usable and is not sent, and a kind without an
  owner is left as it is.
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

These are the runs and findings of the first fix round; what the second
changed of them, and its own runs, are section 4 below, and the third
review's lows are section 5.

## 4. The second fix round (review v2: 0 high, 2 medium, 13 low — all done)

Commands on `78ec56d`, one test process at a time; the full suite is not run
locally any more (the shared-lock queue reached 45 minutes on this machine
while CI runs the same jobs in about three): it is the Lead's run in CI on
the pushed head.

```
bash W/lanes/t.sh C16 tests/test_editorial_apply.py tests/test_editorial_input.py \
     tests/test_editorial_plan.py tests/test_core_refs.py tests/test_architecture.py \
     tests/test_migrations.py tests/test_contracts.py -q -p no:cacheprovider
399 passed in 36.75s                                  exit 0
bash W/lanes/t.sh C16 tests/test_contracts.py tests/test_knowledge.py \
     tests/test_surface.py tests/test_trips_services.py \
     tests/test_editorial_plan.py tests/test_core_refs.py -q -p no:cacheprovider
382 passed in 13.70s                                  exit 0
python -m ruff check . / python -m ruff format --check .
All checks passed! / 175 files already formatted      exit 0 (both, after the round)
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py / -I tools/check_engineering_kit.py .
OK / engineering kit: PASS                            exit 0 (both)
```

What the round changed, with the test that holds it:

- An address is refused where it is named: a value with the grammar of a
  private storage key (`core.storage`'s own pattern) wherever it stands, and
  an address under a key of the builder that names a reference, a key, a
  path or an address; the free text of the person is never refused for its
  shape (`test_the_text_of_an_answer_holding_an_address_is_left_alone`,
  `test_a_value_shaped_like_a_key_of_the_private_storage_is_refused`).
- The two verdicts of an owner are told apart: a record of another trip, or
  none at all, refuses the job with the reference named and nothing asked
  (`test_a_record_of_another_trip_refuses_the_job`); a record no longer in
  force is left out and the omission is recorded -- the count per kind and
  the references in the compaction of the plan, and one warning line with
  kinds and counts only (`test_a_record_its_owner_reports_inactive_is_left_out_and_recorded`).
- `current_plan` is one query without a lock, and a deleted trip answers
  None (`test_the_current_plan_is_read_without_a_lock`,
  `test_the_current_plan_of_an_inactive_trip_is_none`); the deleted-trip
  refusal is asserted on `apply_plan` directly
  (`test_a_plan_for_a_deleted_trip_is_refused`).
- The stamp is checked at the top of `make_plan`, before the call: an
  unstamped input is refused with nothing asked
  (`test_make_plan_refuses_an_unstamped_snapshot_before_the_model_is_asked`);
  the error names no trip id
  (`test_a_snapshot_made_for_another_trip_or_revision_stores_nothing`).
- A redelivery of a job answers the job's plan whatever its input says now
  (`test_a_redelivery_with_another_input_answers_the_plan_of_the_job`).
- The prose character rule is the shared rule of the contracts
  (`checks.unstorable`, verbatim; the table test
  `test_pr16_the_rule_of_the_records_and_the_component_texts`): the line
  breaks a record keeps and the zero-width joiner of a family emoji are
  prose; a lone surrogate and a bidirectional control are refused with the
  code point (`test_what_the_records_keep_is_prose`). The call sites of
  catalog and knowledge call the shared function.
- An excluded request shows nothing
  (`test_an_excluded_request_shows_nothing`); the message for a protected
  record its owner refuses says so
  (`test_the_message_of_a_protected_record_the_owner_refuses_says_so`); the
  answers of the trip context are records the owners are asked about
  (`test_a_refused_answer_of_the_trip_context_sends_no_text`); a text whose
  subject or scope is the protected story carries it
  (`test_a_protected_story_is_carried_by_a_text_that_is_about_it`); one
  local id declared in two spellings is a problem at the second declaration
  (`test_a_local_id_declared_twice_in_two_spellings_is_a_problem_at_the_second`).

Not done as written, and why: the call site `trips/services.py:77` still
holds its own copy of the character rule. `trips` may not import
`contracts` (the module map of `docs/architecture-review.md`, section 2,
enforced by `tests/test_architecture.py`), and moving the rule to `core` or
granting the edge is a structural decision above this round. The trips copy
is stricter in one direction (it refuses a line break in a trip name, which
the shared rule keeps) and weaker in the other (it does not refuse the
bidirectional controls); harmonising needs the edge `trips → contracts` or
the rule in `core`.

L6 of the first review stays partly done by design: the handler is not
registered on this lane -- the registration site is an integration item of
the runner (PR-05).

## 5. The fourth round (review v3: MERGE — 0 high, 0 medium, 6 low; all done)

Commands on the round's head, one test process at a time; the full suite is
the Lead's run in CI on the pushed head.

```
bash W/lanes/t.sh C16 tests/test_editorial_apply.py tests/test_editorial_input.py \
     tests/test_editorial_plan.py tests/test_core_refs.py tests/test_architecture.py \
     tests/test_migrations.py tests/test_contracts.py -q -p no:cacheprovider
404 passed in 36.86s                                  exit 0
python -m ruff check . / python -m ruff format --check .
All checks passed! / 175 files already formatted      exit 0 (both)
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py / -I tools/check_engineering_kit.py .
OK / engineering kit: PASS                            exit 0 (both)
```

What the round changed, with the test that holds it:

- The direct items of a list are checked where they stand: keys of the
  private storage are refused under any key, addresses under the keys of
  the builder that name something -- the names and the suffixes, singular
  and plural, including the lists of them (`test_a_list_of_key_shaped_strings_is_refused_at_the_item`).
  The set is this lane's guess until PR-15 names its own (ADR-0045,
  consequences); the review's integration list hands it over.
- What the manifest shows may be named: a reference the owners refused is
  named in `omitted_refs` of the manifest, and the plan may say it left the
  candidate out; in a unit's text it is refused as before
  (`test_an_omitted_record_may_be_named_in_the_exclusions_of_a_manifest`).
- The stamp messages say what is true in each case: one names no trip or no
  revision, the other says the snapshot was not built for the trip and
  revision of this plan
  (`test_the_stamp_error_of_a_revision_only_mismatch_says_what_it_was`).
- The trip context is a list of answer rows: a refused row is taken out of
  it; a shape the omission cannot read refuses the snapshot rather than
  losing the record in silence
  (`test_a_dict_shaped_trip_context_with_a_refused_answer_sends_no_text`).
- The duplicate local id is refused by the service on its own road too
  (`test_a_local_id_in_two_spellings_is_refused_by_the_service`); the
  omission in manifest mode is covered by the exclusions test above; the
  stamp message by its test above.
- The two comments on `compaction` say what it holds now; ADR-0045 item 11
  records the shared character rule (S1) and its home -- `core.text` (PR-08,
  the first of the lanes to merge), with `contracts.checks` handing it on,
  and `trips` keeping its name clause (one line) on top.

## 6. The catch-up onto `main` (`df872d1`: PR-04, PR-05, PR-06, PR-07) — this round

Step A moved the lane: `git fetch origin main` (`df872d1`),
`git rebase --onto origin/main 10e539a` — the lane's 22 own commits, no
merges, replayed; the tree clean at every stop; after it
`git log --oneline df872d1..HEAD` shows this pull request's commits only
and `git merge-base --is-ancestor origin/main HEAD` exits 0. Conflicts, and
what was kept (the new base's code wins where the file belongs to a pull
request below; this lane's own edit is re-applied on top):

| File | The base wanted | The lane's commit wanted | Kept | Why |
|---|---|---|---|---|
| `tests/test_core_refs.py` | the fixture that sets the start-up resolvers aside (PR-04), the kinds with `asset` | the kinds with `unit` | the base's fixture, the kinds `asset … component, unit` — the exact set registered on the merged head | PR-04 owns the fixture; PR-16 adds `unit` to the set |
| `tests/test_architecture.py` | ruling D in its final words (`GATEWAY_PUBLIC`), its own bound-name test (1 problem, "allowed for publishing") | the same rule in this lane's earlier words, the bound-name test with 2 problems | the base throughout; this lane's three RULES lines for `editorial` (services refused the completer and the transport, the assembly allowed the interface) | PR-06's file in its final form; PR-16's own lines re-applied in its terms |
| `PROGRESS.md` | `main`'s current sections (its PR-16 lane row included) | this lane's rows of an earlier round | `main`'s sections; PR-16's row once, refreshed at the records commit | the shared records are `main`'s; a lane row stands once |
| `docs/decisions.md` | ADR-0033 … ADR-0036 | ADR-0045 | both: the base's records, then ADR-0045 (amended at the records commit) | the base's records first, this pull request's own record after them |

Items, one commit each on the rebased lane (the red-first rule: the
rebased lane's tests stood the items' assertions before the changes — the
runner tests of the lane failed on the rebased head, 62 failed, until the
port below):

- C1 — verified, no commit: the lane's copy of `unstorable`/`named` and its
  table test are the ONE copy, in `travelbook/contracts/checks.py` as
  `main` has the file (the replay of this lane's own commit onto `main`'s
  version); the call-site edits of `catalog/services.py`,
  `knowledge/services.py` and `tests/test_knowledge.py` stand on `main`'s
  versions; `shaped_like_key` stays a new function of this pull request in
  `core.storage.py`. `tests/test_contracts.py`, `tests/test_knowledge.py`,
  `tests/test_trips_services.py` (the NAME clause of U4, 49 passed) green.
- C2 — `6e15c7f`: the handler runs as the runner runs it. Real jobs
  (`jobs.services.enqueue`), the real runner (`tasks.run`); the paid call
  under no open transaction (`test_during_the_call_no_transaction_is_open_
  and_the_trip_row_is_free`, `transaction=True`, a second connection takes
  the trip row `FOR UPDATE NOWAIT` during the call); `lease_is_ours`
  (`jobs.services`, new function of this pull request) before the call and
  before the write; `checkpoint` before the write — a worker that died
  between the call and the write is answered from the checkpoint, the model
  asked once (`test_a_paid_call_that_was_kept_is_applied_without_a_second_
  call`); 422 ends the job once, non-retryable, 409 ends it stale
  (`test_an_answer_the_contract_refuses_ends_the_job_once`,
  `test_a_409_in_the_handler_ends_the_job_stale_once`). Registration:
  `editorial.l5_job.register` from the `ready` of the app; offline the
  completer of the mode is made at the start; live a lazy completer
  resolves `runtime.default_completer()` on its first call and keeps what
  resolved.
- C3 — `6fc7444`: `operation="l5_plan"` is a known operation of the gateway
  (`gateway.config.MODEL_SETTINGS`, `TEXT_OPERATIONS`), priced by the dated
  snapshot's row of `deepseek:v4@flash` — 0.076 and 0.153 USD per million
  tokens, version `1.1-candidate-2026-12-05` (no price was invented; the
  row is named in the test). The input bound is held against the context
  that row documents, with the gateway's own estimate
  (`test_the_input_bound_stays_within_the_context_the_snapshot_prices`).
  One logical call per job: the job is in every call the handler makes
  (asserted in the asked calls), the gateway counts the attempts of one
  logical call across re-runs; every call goes through the guard the
  runtime builds structurally.
- C4 — `780c9f6` (`tests/test_editorial_jobs.py`): a budget refusal pauses
  the job and is kept as no failure of the plan (429 `budget_exhausted` →
  PAUSED, reason kept, plan tables untouched); a `ConfigError` first seen
  inside a job — what remains after PR-07's start-up verification: a blank
  per-operation model setting, which start-up skips — is a plain failure
  (`attempt_failed`), asked again, no `ModelCall` row, nothing paid (K6's
  case, decided on PR-07's final wiring: `gateway.apps` verifies the
  readable configuration at the start); in live mode the process starts and
  pays nothing — the completer resolves inside the job, once, and keeps
  what resolved (`test_in_live_mode_the_process_starts_and_pays_nothing`).
- C5 — verified, no commit: `trips.revision_in_force` is what the handler
  and the service call; the deletion tests of the lane (the rows of a plan
  leave with the deleted trip) are green on `main`'s trips; the lane's only
  migration is `editorial/0001_initial` (depends on `trips 0001`), no
  number collides with `trips 0002_asset`; `makemigrations --check
  --dry-run`: no changes, exit 0.
- C6 — done in the replay: `tests/test_core_refs.py` asserts the exact set
  of registered kinds on the merged head (`asset`, knowledge's and the
  catalog's six, `unit`).
- C7 — the stand-in job is gone: `stand_in_job` was removed; the handler
  tests run real jobs, claimed, through the real runner. The owners stand-in
  grew with `asset` (PR-04 owns it now; the synthetic snapshots name records
  no row stands for — `answer`, `topic`, `funnel` still have no owner, that
  is PR-15's integration). The completer stand-in stays on purpose: a
  layer's tests take a completer by the interface; the real gateway is
  what the runner tests of this round raise against.

Not in this round, and said so: the snapshot conventions of PR-15 and the
reader's move to `editorial/reading.py`, PR-17, PR-24.

Commands on the final head, one pytest process at a time:

```
bash W/lanes/t.sh C16 tests/test_editorial_apply.py tests/test_editorial_input.py \
     tests/test_editorial_plan.py tests/test_core_refs.py tests/test_architecture.py \
     tests/test_migrations.py tests/test_contracts.py -q -p no:cacheprovider
417 passed in 50.29s                                  exit 0
bash W/lanes/t.sh C16 tests/test_editorial_jobs.py -q -p no:cacheprovider
3 passed in 4.18s                                     exit 0
bash W/lanes/t.sh C16 tests/test_budget_guard.py tests/test_budget_commands.py \
     tests/test_gateway_config.py -q -p no:cacheprovider   (files unchanged)
133 passed in 93.67s                                  exit 0
bash W/lanes/t.sh C16 tests/test_jobs_worker.py tests/test_jobs_services.py \
     tests/test_settings.py -q -p no:cacheprovider
264 passed, 1 skipped, 1 failed in 304.19s            exit 1
  the failure is test_the_heartbeat_keeps_the_lease_while_the_handler_runs:
  the known environmental flake of this machine under load; run alone it
  failed twice more (16.94s, 22.56s) with the code unchanged from `main` --
  environmental, not changed. A first run under the load of another agent's
  full file took 5 minutes for the three files.
bash W/lanes/t.sh C16 tests/test_trips_services.py -q -p no:cacheprovider
49 passed in 14.28s                                   exit 0
python -m ruff check . / python -m ruff format --check .
All checks passed! / 237 files already formatted      exit 0 (both)
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS (275 files hygiene-scanned)     exit 0
```

Full suite: not run locally, for CI.

## 7. The move onto PR-15's head (`f640d72`) — this round

The lane moved from `main` at `df872d1` onto `tb/pr-15-knowledge-snapshot` at
`f640d72` (PR-08 … PR-15 on the rewritten base; backup branch
`tb/backup-pr-16-pre-b15` at `d5e0acb`). The count of own commits: 26 before
(`df872d1..HEAD`), 25 after (`f640d72..HEAD`) — the pure-formatting commit
"formatting of the purge helper" replayed to nothing (its one line is in the
merged `editorial/snapshot.py`), the rebase dropped it empty; every commit's
content is in the tree, and every subject above `f640d72` is `PR-16`.

Conflicts, and what each side wanted:

- `travelbook/editorial/snapshot.py` (add/add, four commits): PR-15's base
  keeps her snapshot BUILDER at this path; this lane's first commit added the
  READER. Kept: the builder whole, the reader appended below in the same
  module (the lane's own ADR left a move to `editorial/reading.py` open; the
  brief's items name no module move, and one module keeps the readers' import
  paths). The replayed commits' reader edits were already in the merged final
  state — resolved to the final state each time.
- `tests/test_core_refs.py`: the base's owner table names `topic` and
  `answer` (PR-09, PR-11 own them at start-up); the lane's `unit` added.
- `travelbook/contracts/checks.py`, `catalog/services.py`,
  `knowledge/services.py`, `tests/test_knowledge.py`,
  `tests/test_contracts.py` (the S1 commit): the rule of what the records
  keep already lives on the base, its messages unified as "cannot be
  stored"; the lane's copies and its table-test duplicate gave way, per the
  third review's integration list.
- `travelbook/jobs/services.py`: the base keeps her own `lease_is_ours`
  (answers bool, `l4_job`'s read); the lane's raising duplicate gave way.
- `docs/dependencies.md`: PR-15's row hers; PR-16's row this lane's,
  compacted (the catch-up parenthesis is history now).

The rename trap: every `from travelbook.*` name of the 26 own commits'
files was checked against the new head (`manage.py check` 0 issues; the
`ready` of the app registers `l5_plan`; all own modules import). One name
was wrong in MEANING, not in spelling: the base's `lease_is_ours` answers,
the lane's raised — repair commit `1cdc2b8` keeps the base's one read and
the handler raises on it (`_held`); the lazy completer forwards no
`still_held`, which the base's gateway does not take (the between-attempts
check is the old base's gateway feature — open with the Lead).

Migrations: `editorial` holds `0001_initial` alone (knowledge `0001`–`0009`
on the base); its dependency names `trips 0001`; `makemigrations --check
--dry-run` — no changes.

The items (one commit each; red lines through `lanes/t2.sh`):

- I1 (`2548300`): PR-15 keeps no key set — her builder scans every text and
  empties an address by her own grammar (`_ADDRESS`, `_bare_host`), the
  person's words (`text` of an answer row, `text` of a correction) exempt.
  The reader keeps her rule; the guessed `STRUCTURAL_KEYS` is gone. Red:
  3 failed (an address under `description`/`summary` was not refused);
  green: 110 passed.
- I2 (`a3477f3`): the real document accepted to the call; a `trip_context`
  that is no list and a row that names no answer refused before the call.
  Red: 2 failed (the malformed shapes were accepted; the plan then died at
  validation); green: 75 passed (the file). The autouse owners stand-in
  grew `topic` and `answer` — the base's owners answer at start-up and
  refused the synthetic fixtures' records.
- I3 (`56f2200`): the table of the owners names what the integration
  brought (asset, answer, topic; funnel is answered by no resolver — a
  funnel is named inside its plan, the trip context is the reserved scope),
  and the read of the input is one query per kind: the base's own test
  holds the builder to fourteen queries for two hundred photos, green on
  this head.
- I4: already true on the base — `editorial.snapshot._person_refs` keeps
  `protected_refs` of in-force records only, an exclusion over a
  protection; proven by her test (`test_a_hero_is_protected_until_
  the_person_withdraws_it`), green, no code changed.
- I5 (`112eb25`): the list rule (U1) on the real shape — a list of keys of
  the private storage under any key of the real document is refused at the
  item, its index in the path; green first (already held), no code changed.
- I6a (`d4d38f7`): the checkpoint keeps `prompt_version`; a kept answer of
  another version is not kept. Red: `KeyError: 'prompt_version'`; green:
  2 passed (the neighbor replay test kept).
- I6b (`5a3cd46`): the fence holds the revision too. Red: the prompt was
  asked after the revision moved (the lease alone held); green: 3 passed.
- I6c (`20b082e`): a kept answer of another input is asked again. Red:
  the retry dead-ended `FAILED` (the 422 repeated); green: 4 passed.
- I6d (`a9f8a76`): the handler refuses to run inside a transaction
  (`RuntimeError` before the first paid call). Red: DID NOT RAISE with the
  guard absent; green: the file's 80 passed — every test that enters the
  handler now runs it the way the runner does
  (`django_db(transaction=True)`), no assertion dropped, none weakened.
- I6e (`9c69432`): the deleted-trip test enters the handler — the job is
  claimed while the trip stands, the trip is removed after. Red under the
  ruled mutation (the handler's checks removed: the prompt was asked);
  green: 2 passed.
- I7 (`ac8d46d`): the maker reads the model of the operation — a blank
  `RUNWARE_MODEL_L5` ends the registration with the makers' `ValueError`,
  nothing registered. Red: DID NOT RAISE; green: the file's 4 passed.

Final proof, once, on the final state: the four test files the round
changed — 230 passed, exit 0; `ruff check .` all clear; `ruff format
--check .` 320 files already formatted; `makemigrations --check --dry-run`
no changes; the two engineering-kit commands exit 0. Full suite: not run
locally, for CI.
