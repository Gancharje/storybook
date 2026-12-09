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
is imported at run time. The lane sits on an older `main` (no jobs app, no
gateway client); the review's integration items are not part of this round.

Stand-ins, all under `tests/`: the completer (a stand-in for the gateway's
`complete`), the job (a `SimpleNamespace` as `jobs.interface.Job` sees one),
the snapshot builder (a callable `(trip, revision) -> mapping`, until
PR-15), and the owners (registered in the `owners` fixture: every record the
synthetic snapshots name exists for the trip of the test and is in force; a
test that needs an owner to refuse registers its own answer over it).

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
