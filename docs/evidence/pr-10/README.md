# PR-10 evidence — L3 funnel contracts and planner (lane B2)

Branch `tb/pr-10-l3-planner`; module only, offline (no live call; the live
gate is G1 and the prompt quality of L3 is not measured here). The plan of
the interview is the `interview` app's per ADR-0039 and the agreed layout:
`interview/l3.py`, `interview/planning.py`, `interview/l3_job.py`, the models
`Plan`, `Funnel`, `Stage`, `QuestionVariant` under `interview/models.py`,
tables `interview_plan`, `interview_funnel`, `interview_stage`,
`interview_questionvariant`, migrations `interview/0001_plan_funnels.py`,
`0002_plan_tables_written_once.py` (written-once triggers),
`0003_plan_compaction.py` and `0004_plan_replacement.py`.

## Commits (branch head after this round)

Each commit of the branch once, in order; the records commit is the last,
and the head it names is `dd31542`.

- `411530e` PR-10: The plan and its funnels
- `627485c` PR-10: The L3 contract and what code proves
- `122d617` PR-10: The planner: the input in force, the plan written once, what the interview reads
- `3eff70c` PR-10: The job of L3 and the seam the runner will register
- `b38b788` PR-10: The contract of L3 proven from the output alone
- `aafa8a9` PR-10: The plan as it is written
- `3978a7b` PR-10: The job of L3 against the stand-ins
- `6851a8e` PR-10: What the interview reads, what L3 is asked, and where the module stands
- `2f5b606` PR-10: One plan, two topics, a memory and the trip context
- `8ce02ad` PR-10: The budget counts the trip context and keeps its own funnel cap, and an empty plan is no plan
- `4381565` PR-10: The plan stands before a late answer is read, the records are canonical, and the interview gets its seam
- `62569a6` PR-10: The tables of a plan are written once, and no test runs on an empty budget
- `d974464` PR-10: The imports of the migration tests come first
- `1e62ef9` PR-10: What one call of L3 is given at two hundred photos, measured and pinned
- `c51cbc0` PR-10: The decision record of the plan
- `d800081` PR-10: The decision record reads cleanly
- `13aee79` PR-10: One call stays: the input is compacted by rungs within a budget of bytes
- `3fb962d` PR-10: The plan moves into the interview, as the agreed architecture says
- `a967904` PR-10: A photo variant asks no draft, the subject of a draft is ranged, and a funnel id reads one way
- `1c141b9` PR-10: The budget counts the context it is told, a plan over the cap of its revision is stale, and a stage is refused as such
- `f4cc30e` PR-10: The memories a plan stands on rule its force, and a replan names what was spent
- `b94c9cc` PR-10: What production measures, the last rung, and what the plan keeps of what it was sent
- `165a1b1` PR-10: What a call was shown is what was sent, and a draft cites nothing else
- `258a4df` PR-10: The budget of one call is validated when the configuration is
- `71a2deb` PR-10: The records of the round, and the subject of a claim stays in its funnel
- `5d8fa89` PR-10: The full suite is CI's, the records say so
- `23bff17` PR-10: The reuse moves the trip, the subject rule is whole, and the payload is checked against the trip
- `97d400c` PR-10: The reuse moves the trip, the subject rule is whole, and the payload is checked against the trip (records/services split from the code+tests of the same change)
- `b0697db` PR-10: The proof covers every write-once path, and the pins say what the constraints weigh
- `e4b4771` PR-10: The fourth-round records
- `1b10323` PR-10: The ladder refusal names the knob and the wait
- `b38a428` PR-10: The handler runs on real rows, and a plan out of force is replaced never reused (O1, O2, O3, O5, O8)
- `1484e68` PR-10: The role prompt states the two enforced rules, and the grounds follow what was sent (O7, O9)
- `94892b8` PR-10: The records of the fifth round
- `3e8e271` PR-10: The reuse after the database's refusal moves the trip too (P1)
- `8ebb919` PR-10: The reuse refusal names its code (P2)
- `cf387a9` PR-10: The reverse of the replacement migration refuses and keeps (P3)
- `fa381b8` PR-10: The context counts alone at the cap, the storage grounds through apply, and a long name is bounded (P4)
- `f9ab506` PR-10: The texts say what the second prompt version is (P7)
- `21eded3` PR-10: The older texts say what is true now (P8)
- `da47e7a` PR-10: The decision records why a plan is replaced and what in force means (P5)
- `dd31542` PR-10: The migration test as the formatter has it
- this file's commit, the records of the sixth round — the last commit (P6); the head these records name is `dd31542`

The move onto PR-09's head `6378945` replayed the commits above (see the
section at the end); its own two are recorded there (`f896a14`, `7a74c81`).
The small round of 2026-12-10 (the two rulings on the moved head) adds:

- `017b73e` PR-10: the call of L3 asks for bare JSON, as L1 and L2 ask their own (R1)
- `210a95f` PR-10: the start registers the handler of the plan, as it registers L1 and L2 (R2)
- `8b7fd44` PR-10: the imports of the registration test sort as ruff reads them
- this file's commit, the records of the third and the fourth rounds — the
  last commit; the head these records name is the one this commit carries
  (see Git)

The fourth round on the small round's head (the review of v6 — FIX FIRST,
no HIGH; the rulings M1–M3 and L1–L4) adds:

- `6510f7eb` PR-10: the repair of the L3 call is paid only while the revision holds (M1)
- `0a8d0870` PR-10: the paid answer of a plan is kept before it is applied (M2)
- `201d88a3` PR-10: the start-up's live half and the runner's delivery have their tests (M3)
- `46879053` PR-10: a pause or a wait of the gateway is no failure of the plan (L1)
- `3a6dd609` PR-10: the maker refuses a blank model id and resolves the setting when made (L2)
- `411e00f1` PR-10: no paid call of L3 inside a transaction (L3)
- `0e9bd578` PR-10: the docstrings say what is true now (L4)
- `6088ea26` PR-10: ruff (the four format hunks and the sorted import of this round's file)

## The small round of 2026-12-10 (two rulings, lane moved onto PR-09's head)

R1 — the L3 call asks for bare JSON (`017b73e`). `JSON_OUTPUT =
{"type": "json_object"}` is defined in `travelbook/interview/l3_job.py` as L1
(`l1_job.py:81`) and L2 (`l2_job.py:61`) define theirs, and the one logical
call of L3 — the first attempt AND the repair — is asked inside `with
response_format(JSON_OUTPUT):` (`travelbook/gateway/interface.py` frame;
`gateway/interface.py` itself untouched). Test:
`tests/test_l3_job.py::test_the_l3_call_is_asked_in_the_json_output_format_on_every_attempt`
(the twin of the base's L1/L2 tests, real completer over the `Scripted`
transport, NOT_JSON then a valid answer): red first at
`assert script.requests[0].response_format == asked` — `assert None ==
{'type': 'json_object'}`; green after (the whole `tests/test_l3_job.py`, 39
passed then 40 with the R2 test).

R2 — the handler of the plan is registered at the start (`210a95f`).
`InterviewConfig.ready` (`travelbook/interview/apps.py`) calls
`l3_job.register(registry, completer, model_id=l3.configured_model())`, the
completer of the mode exactly as `l2_job.register` builds it for L2 (offline:
`runtime.default_completer()`; live: the `_LazyCompleter` of `l1_job`), and
the model id the settings name for L3 — at this head L3 runs on L2's model
(`deepseek:v4@flash`, the default of `RUNWARE_MODEL_L2` and
`RUNWARE_MODEL_L3`; said in `l3_job.register`'s docstring). The stale
sentences of `travelbook/knowledge/apps.py` say what is true now. Test:
`tests/test_l3_job.py::test_the_plan_is_registered_at_the_worker_start`
(modeled on the base's L1 registration test; offline, no network client — the
completer of the mode is stood in for): red first at `assert "l3" in
job_registry.registered()` — `assert 'l3' in ('l1', 'l1_barrier', 'l2')`;
green after (40 passed in `tests/test_l3_job.py`; `tests/test_architecture.py`
+ `tests/test_settings.py` 200 passed, 1 skipped). The runner's checkpoint
was still not handed over at that head — `l3_job.register` and
`make_handler` had no `checkpoint=`, and L3 checkpointed no answer; the
fourth round hands the runner's checkpoint to the job (M2 below).

## The fourth round of 2026-12-10 (M1–M3, L1–L4, on the small round's head)

M1 — the repair is paid only while the revision holds (`6510f7eb`). The one
call of `travelbook/interview/l3_job.py` passes `still_held=` calling
`trips.revision_in_force(trip, expected_revision=job.revision)` — the same
read the call is opened with, run by the completer before every attempt, the
repair included — and `Repairing.__call__` in `tests/l3.py` takes
`still_held=None` and runs it before building the answer. Test:
`tests/test_l3_job.py::test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt`
(a scripted transport whose first answer moves the trip to revision 2
(`move_on`) and answers NOT_JSON, whose second is valid): red first at
`assert len(transport.requests) == 1` — `assert 2 == 1` — green after:
exactly 1 request, one `ModelCall`, no plan row; the whole file 45 passed.
(Today the second attempt was paid after the revision had moved;
`planning.apply` then conflicts with the moved revision anyway, so the
"stored plan" the review expected is not what happens — the red was
the second paid request.)

M2 — a paid answer is kept before `apply` (`0a8d0870`). The maker takes
`checkpoint=` (`jobs.services.checkpoint`); the handler reads `job.result`
for what its exact prompt paid for on an earlier attempt (`ANSWERS_KEY =
"l3_answers"`, the `_prompt_key` of the prompt under the versions,
`_kept_answers` — L2's pattern, one call); `ready()` passes
`job_services.checkpoint` to `register`. Test:
`tests/test_l3_job.py::test_an_answer_the_job_paid_for_is_used_again_when_the_commit_raises`
(`planning.apply` raises once after the call was accepted; the handler is
run twice on one job row): red first at the new signature —
`TypeError: make_handler() got an unexpected keyword argument 'checkpoint'`
(a `planning.apply` that raises once was paid for twice at the head: what
the call bought was never kept before the commit) — green after: one
call, the kept answer committed on the second run (`reused == False`, one
accepted plan).

M3 — the live half of `ready()` is run by a test, and a delivered job runs
through the real runner (`201d88a3`). The three twins of L2's registration
tests: (a) a blank `RUNWARE_MODEL_L3` — `ready()` on a cleared registry
raises naming the setting and registers nothing; (b) live mode with
`runtime.default_completer` stood in for by one that raises when called —
`l3` is registered, the stand-in is not called; (c) an `l3` job delivered
through the REAL runner on the registered handler (offline fixture
completer) — one call, one plan row. Red once for (a): `ready()` made a
bare `return` — `assert 'l3' in ('l1', 'l1_barrier', 'l2')`; red once for
R1's format test: the `with response_format(JSON_OUTPUT):` at the call site
dedented — `assert None == {'type': 'json_object'}`; both restored
byte-for-byte (the diffs empty) and green after (45 passed at the commit).

L1 — a pause or a wait of the gateway is no failure of the plan
(`46879053`). `_keep_failure` returns for `PAUSE_CODES` and `WAIT_CODES`
(`travelbook.jobs.runner`), as L1's and L2's do. Test (the twin of L2's
`test_a_wait_of_the_gateway_is_no_failure_of_the_grouping_and_costs_no_attempt`):
`tests/test_l3_job.py::test_a_wait_of_the_gateway_is_no_failure_of_the_plan_and_costs_no_attempt`
— the real completer over the `Scripted` transport with the limiter's text
place taken (`busy`), the job through the real runner: red first at
`assert Plan.objects.filter(trip=trip).count() == 0` — `assert 1 == 0` (a
failed row was kept) — green after: no failed row, `waits == 1`,
`error_code == "busy"`, `retryable`, one attempt, nothing asked.

L2 — the maker's model guard (`3a6dd609`). `make_handler` refuses an
explicitly blank `model_id` and resolves `RUNWARE_MODEL_L3` when it is
made, as L1's and L2's makers do. Tests (the twins of L1's): `tests/
test_l3_job.py::test_without_a_model_configured_the_handler_is_refused_when_it_is_made`
and `::test_a_blank_model_id_is_refused_when_the_maker_is_made`: red first —
`DID NOT RAISE ValueError` on both — green after: nothing asked, nothing
kept.

L3 — no paid call inside a transaction (`411e00f1`). `plan(job)` refuses
with `RuntimeError` when `connection.in_atomic_block`, before anything is
read, as L1 and L2 refuse their own — a caller inside a transaction cannot
hold the row lock of the trip across the paid call. Test (the twin of L2's
`test_the_handler_refuses_to_pay_inside_a_transaction`): `tests/
test_l3_job.py::test_the_handler_refuses_to_pay_inside_a_transaction`: red
first — `DID NOT RAISE RuntimeError` — green after: no call, no plan row.

L4 — the docstrings say what is true now (`0e9bd578`): the module docstring
of `l3_job.py` (registration at the application's start with the completer
of the mode and the runner's checkpoint; the gateway's real completer in
production; the runner's refusals known by their codes only) and the
docstring of `tests/l3.py` ("the gateway does not exist on this lane" →
the gateway is exercised through its real completer and limiter, no model
called).

Carried, not built, recorded: nothing enqueues `l3` — PR-11/PR-19 say who
does (the delivered-job test of M3 enqueues a job of its own).

## What "in force" means (after O2)

A plan is in force when it is the accepted plan of the trip's current
identity — the grouping in force, the scope and the language, under the
versions in force — with the highest replacement number, and it fits the
budget its revision keeps and stands on memories that are still there. When
it does not, it is replaced: the next delivery of the same identity writes a
new row (the next replacement number, naming the plan it replaced), and the
old row stays as it was written.

## The four pinned sizes (production-shaped corpus, bytes)

Whole 1,686,274 — after the first rung 1,322,114 — after the second
314,114 (over the default budget) — at the last rung 79,035 (fits the
300,000-byte budget). Measured and printed by
`tests/test_l3_scale.py::test_the_input_of_a_trip_shaped_like_production_is_measured_and_pinned`
on this round's head, pinned there, and recorded in ADR-0039 item 9.

## Notes

- `stage_status` is PR-05's item: the planner moves the phase only; the
  stage status of `planning_interview` (paused, failed, stale) is set by the
  runner when it exists — recorded for the Lead's integration list.
- The measured query counts of the hot path on this round's head:
  `planning.in_force` 33 queries (bound 33) and `planning.barrier` 33
  queries (bound 40), measured and printed by
  `tests/test_l3_plan.py::test_the_readers_of_a_plan_are_bounded_in_queries`.
- The runtime prompt of L3 is version 2 (`l3_v2.md`): the handoff's `l3.md`
  whole, with the two enforced rules stated at its end; the earlier
  version's hash stays pinned (`tests/test_l3_prompt.py`). The system
  message measures 3,911 bytes; the framing of one call is 12,103 bytes
  (ADR-0039 item 9).
- `services._texts` (the text rule the drafts lean on) waits for PR-08's
  `core.text` rule at integration — recorded, not changed.

## Commands and exit codes

Through the lane wrapper, one pytest process at a time:

- `bash lanes/t.sh B2 tests/test_l3_plan.py tests/test_l3_rules.py tests/test_l3_validate.py tests/test_l3_job.py tests/test_l3_interview.py tests/test_l3_prompt.py tests/test_l3_architecture.py tests/test_architecture.py tests/test_migrations.py tests/test_l3_scale.py tests/test_settings.py -q -p no:cacheprovider` → 453 passed, 1 skipped, exit 0, measured on the tree of this round after the last code commit.
- The sixth round's proofs and the red they saw:
  `test_the_reuse_after_a_collision_moves_the_trip_too` (P1) failed first —
  the phase stayed `planning_interview` — and passed after `apply` calls
  `complete(trip)` on the reuse after a collision; exit codes of the single
  runs: 1 (red), then 0.
  `test_the_reuse_block_rechecks_the_trip_under_the_row_lock` (P2) passed
  with the re-read in place and failed with `l3_job.py`'s re-read removed
  (the code seen was `analysis_incomplete`, not `conflict`); the line was
  restored, the test passed again.
  The migration reverse test (P3), the cap test (P4a), the `apply`
  grounding test (P4b) and the bounded-name test (P4c) passed as written
  (exit 0); the reformat of the migration test re-passed its file (5
  passed, exit 0).
- The full suite: not run locally, for CI (the rule of 2026-12-08 22:10 — full suites run on GitHub's runner, about three minutes, and the merge requires them there). The targeted files above are the local gate.
- `python -m ruff check .` → `All checks passed!`, exit 0. `python -m ruff format --check .` → 226 files already formatted, exit 0 (after reformatting `tests/test_migrations.py`).
- `python manage.py makemigrations --check --dry-run` → `No changes detected`, exit 0.
- `python -I tools/test_check_engineering_kit.py` → `OK` (35 tests), exit 0. `python -I tools/check_engineering_kit.py .` → `PASS`, exit 0.
- The fourth round's proofs, through the lane wrapper (`bash lanes/t2.sh B2 <the tests of each ruling> -q`), red then green: M1 `assert 2 == 1`; M3 (`a`) `assert 'l3' in ('l1', 'l1_barrier', 'l2')` and the R1 format mutation `assert None == {'type': 'json_object'}` — both restored byte-for-byte, diffs empty, re-green; L1 `assert 1 == 0`; M2 `TypeError: ... unexpected keyword argument 'checkpoint'`; L2 and L3 `DID NOT RAISE`; M3 (b)/(c) and L4 green as written. Red exits 1, green exits 0; the whole `tests/test_l3_job.py` grew 45 → 46 → 48 → 49 passed over the round.
- The final proof on the round's head (before the records commit): `bash lanes/t2.sh B2 tests/test_l3_job.py tests/test_l3_interview.py tests/test_jobs_worker.py tests/test_jobs_services.py tests/test_architecture.py -q` → 264 passed, exit 0. Static once at the end of the round: the five commands of the engineering rules → `All checks passed!` and format clean and `No changes detected` and `OK` and `PASS`, all exit 0.

## Decisions recorded

ADR-0039 (this branch, `docs/decisions.md` items 1–12): the plan's shape and
orders; the guards; the budget (four steps per funnel, the trip context
included, `max_initial_funnels`); the empty-plan refusal; the lock (trip row,
then the advisory lock) and reuse before the second call; the rules version;
the input manifest; one call with the rungs of compaction inside
`L3_INPUT_BYTES`, the four pinned sizes of the production-shaped corpus
(item 9); the layout in `interview` (items 8 and 11 name the migrations and
the copied bases); a plan that is out of force is replaced, never reused
(items 5 and 6 — why the identity stays, why a column, what "in force"
means now, and the replacement under the writer's lock); the memories a plan
stands on ruling its force; and `subject_in_scope`, one rule for the plan
and for the session of PR-11.

## Known not done

- The handler `l3` is registered at start-up (`interview.apps.ready`, with
  the completer of the mode and the runner's own checkpoint), and a job
  delivered through the real runner is proved on this branch (M3); nothing
  enqueues `l3` yet — PR-11/PR-19 say who does (carried, recorded).
  `stage_status` of `planning_interview` is the runner's (PR-05).
- `job.payload` carries `spent_steps` and `selected_heroes` when PR-11
  supplies them at a replan.
- The compaction budget, framing and rung measures are re-tuned at
  integration with the model's verified context (spec/07).
- Identical request blocks sent once as a type with its references: not
  built — deduplication would change the serialized input the baseline
  evaluation keeps, and nothing needs it (ADR-0039 item 9).
- The live quality of the L3 prompt is not run (G1).

## The move onto PR-09's head `6378945` (integration round of 2026-12-10)

The lane had forked from an early state of PR-09's lane: the last foreign
commits are `58f7fe0` (PR-08), `112b9d6` and `94967a0` (PR-09's early copies),
and the first own commit `411530e` makes `94967a0` the old base — not
`24045ff` as the brief expected, since that head descends from `94967a0` and
the lane forked below it. The safety branch `tb/backup-pr-10-pre-b9int` was
cut at `fa24277` before anything moved; the rebase `--onto 6378945 94967a0`
replayed 43 own commits (the count before and after is 43);
`git log --oneline 6378945..HEAD` holds `PR-10:` commits only and
`git merge-base --is-ancestor 6378945 HEAD` is true. The moved commit hashes
differ from the ones the sections above name.

Twelve stops, each resolved for the base with this PR's own edit re-applied
on top: `knowledge/apps.py` twice (the base's L1/L2 registration and the L2
budget check kept; this PR's deferral note and "the handler of the plan is
the interview's" kept); `docs/decisions.md` twice (the base's
ADR-0034…0038 kept; ADR-0039 re-added, then amended); `settings/base.py`
(the base's `L2_OUTPUT_TOKENS`/`L2_MAX_CHUNKS` kept; the PR-10 block after);
`PROGRESS.md` five times (the base's rows kept; this PR's row, test bullet
and ADR clause re-applied); `tests/l1.py` twice (the base's docstrings and
both monkeypatch calls kept; the planner sentences appended);
`tests/test_contracts.py` (the base's `PROMPT_REVISIONS` pinning kept; the
skip for `l3_v2` added as the `elif`). Two resolutions left one
`<<<<<<< HEAD` line in the two intermediate records commits (`71a2deb`,
`94892b8`); the head carries none.

The names this PR imports from the base, each found with the same spelling:
`gateway.interface` `Prompt`, `Validator`, `Completer`, `Answer`;
`jobs.interface` `Handler`, `Job`; `knowledge` `l1.Versions`,
`l1.compact` (the base's `compact = _compact`), `l1.payload_contract`,
`l2.Versions`, `analysis.versions_in_force`, `accepted_in_force`,
`active_assets`, `asset_ref_of`, `AnalysisBlocked`, `grouping.Grouping`,
`GroupingBlocked`, `versions_in_force`, `topics_in_force`, `barrier`,
`services.request_problems`, `_value_problems`, `_texts`,
`refs.topic_ref`, `Ref`; `trips.services` `LANGUAGE_CODES`, `limits_of`,
`revision_in_force`, `Phase`, `phase_of` (this PR's own addition),
`move_phase`; `contracts` `REF_KEYS`, `SCOPE_KINDS`, `members`,
`envelope_problems`, loader `schema`, `digest`, `prompt`, `roles`,
`payload_problems`, parsing `NotAnObject`, `parse_output`, problems
`Problem`, `Problems`, `refusal`, reading `Reader`; `core.refs` `KINDS`,
`TRIP_CONTEXT`, `REF_MAX_LENGTH`, `Ref`, `LocalIds`, `Target`, `Verdict`;
`catalog.registry`, `catalog.services`. `LazyCompleter` (the base spells it
`_LazyCompleter`) is imported nowhere by this PR, and `gateway.runtime` not
at all. Migrations: `travelbook/knowledge/migrations/` is byte-identical to
the base (its leaf `0005_grouping_attempt`); this PR's own are
`interview/0001`…`0004` — no collision — depending 0001 (trips
`0002_asset`) → 0002 → 0003 → 0004.

What the moved head asked of the tests (one commit, `7a74c81`): the base's
handlers refuse a paid call inside a transaction (`l2_job._ask`), and the
fixtures of four files pay the stand-in calls of L2 through the real job's
path — 105 results were red with
`RuntimeError: a call of L2 is paid for outside any transaction; the handler
was entered inside one` before the change, and the four files now carry
`runs_the_handler` as the tests of L1 and L2 do; and the bound test of the
readers counts the SELECTs alone (`reads_of`), because the transactional
database logs the handlers' `BEGIN`/`COMMIT`/`SAVEPOINT` entries around them
— the pins `33`/`40` keep the values the fifth and sixth rounds measured,
and the test was seen red once (`assert 39 <= 33`) before the change.

Commands and exit codes at the moved head: `manage.py check` → 0; the moved
modules imported and the seam exercised the way the registry does —
`l3_job.register(registry, <stand-in>)` → `registered operations:
('l1', 'l1_barrier', 'l2', 'l3')` → 0; `bash lanes/t2.sh B2
tests/test_contracts.py tests/test_migrations.py tests/test_settings.py
tests/test_l3_job.py tests/test_l3_plan.py tests/test_l3_scale.py
tests/test_l3_interview.py -q` → 466 passed, 1 skipped, 0 (the files of
every seam the move resolved; the merged loader test was seen red under the
mutation of the `l3_v2` skip — `KeyError: 'prompts/runtime/l3_v2.md'` — and
green after); `ruff check .` → `All checks passed!`, 0;
`ruff format --check .` → 285 files already formatted, 0;
`makemigrations --check --dry-run` → `No changes detected`, 0; the two kit
commands → `OK` and `engineering kit: PASS`, 0. The full suite: not run
locally, for CI.

Reported for the reviewer at the moved head, and taken in the small round
that follows (`017b73e`): the call of L3 passes no `response_format`, where
the base's L1 and L2 ask the JSON output format on every attempt including
the repair (the base's frame since PR-08's live probe and PR-09's T1/T2).
