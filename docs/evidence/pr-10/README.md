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

- The handler `l3` runs when the runner (PR-05) and the gateway (PR-06) are
  integrated; `interview.apps` carries the registration seam. `stage_status`
  of `planning_interview` is the runner's (PR-05).
- `job.payload` carries `spent_steps` and `selected_heroes` when PR-11
  supplies them at a replan.
- The compaction budget, framing and rung measures are re-tuned at
  integration with the model's verified context (spec/07).
- Identical request blocks sent once as a type with its references: not
  built — deduplication would change the serialized input the baseline
  evaluation keeps, and nothing needs it (ADR-0039 item 9).
- The live quality of the L3 prompt is not run (G1).
