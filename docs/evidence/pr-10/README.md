# PR-10 evidence — L3 funnel contracts and planner (lane B2)

Branch `tb/pr-10-l3-planner`; module only, offline (no live call; the live
gate is G1 and the prompt quality of L3 is not measured here). The plan of
the interview is the `interview` app's per ADR-0039 and the agreed layout:
`interview/l3.py`, `interview/planning.py`, `interview/l3_job.py`, the models
`Plan`, `Funnel`, `Stage`, `QuestionVariant` under `interview/models.py`,
tables `interview_plan`, `interview_funnel`, `interview_stage`,
`interview_questionvariant`, migrations `interview/0001_plan_funnels.py`,
`0002_plan_tables_written_once.py` (written-once triggers), and
`0003_plan_compaction.py`.

## Commits (branch head after this round)

- `13aee79` PR-10: One call stays: the input is compacted by rungs within a budget of bytes
- `3fb962d` PR-10: The plan moves into the interview, as the agreed architecture says
- `a967904` PR-10: A photo variant asks no draft, the subject of a draft is ranged, and a funnel id reads one way
- `1c141b9` PR-10: The budget counts the context it is told, a plan over the cap of its revision is stale, and a stage is refused as such
- `f4cc30e` PR-10: The memories a plan stands on rule its force, and a replan names what was spent
- `b94c9cc` PR-10: What production measures, the last rung, and what the plan keeps of what it was sent
- `165a1b1` PR-10: What a call was shown is what was sent, and a draft cites nothing else
- `258a4df` PR-10: The budget of one call is validated when the configuration is
- (this round) PR-10: The records of the round, and the subject of a claim stays in its funnel

## Commits of the fourth round (review v3, rulings N1–N14)

- `23bff17`/`97d400c` PR-10: The reuse moves the trip, the subject rule is whole, and the payload is checked against the trip
- (records) PR-10: The fourth-round records

## Commands and exit codes

Through the lane wrapper, one pytest process at a time:

- `bash lanes/t.sh B2 --create-db tests/test_l3_plan.py tests/test_l3_rules.py tests/test_l3_validate.py tests/test_l3_job.py tests/test_l3_interview.py tests/test_l3_prompt.py tests/test_l3_architecture.py tests/test_architecture.py tests/test_migrations.py` → 286 passed (after the move; the test database was re-created because migrations were renamed), exit 0.
- `bash lanes/t.sh B2 tests/test_l3_plan.py … tests/test_settings.py` (the eleven named files) → 440 passed, 1 skipped, exit 0, measured on this head after the records commit.
- The full suite: not run locally, for CI (the rule of 2026-12-08 22:10 — full suites run on GitHub's runner, about three minutes, and the merge requires them there). The targeted files above are the local gate.
- `python -m ruff check .` → `All checks passed!`, exit 0. `python -m ruff format --check .` → all files formatted, exit 0.
- `python manage.py makemigrations --check --dry-run` → `No changes detected`, exit 0.
- `python -I tools/test_check_engineering_kit.py` → `OK` (35 tests), exit 0. `python -I tools/check_engineering_kit.py .` → `PASS`, exit 0.

## Decisions recorded

ADR-0039 (this branch, `docs/decisions.md` items 1–12): the plan's shape and
orders; the guards; the budget (four steps per funnel, the trip context
included, `max_initial_funnels`); the empty-plan refusal; the lock (trip row,
then the advisory lock) and reuse before the second call; the rules version;
the input manifest; one call with the rungs of compaction inside
`L3_INPUT_BYTES`, the three pinned sizes of the production-shaped corpus
(1,686,152 whole / 1,321,992 after the first rung / 78,913 at the last rung,
which alone fits the 300,000-byte budget); the layout in `interview`; the
memories a plan stands on ruling its force; and `subject_in_scope`, one rule
for the plan and for the session of PR-11.

## Known not done

- The handler `l3` runs when the runner (PR-05) and the gateway (PR-06) are
  integrated; `interview.apps` carries the registration seam.
- `job.payload` carries `spent_steps` and `selected_heroes` when PR-11
  supplies them at a replan.
- The compaction budget, framing and rung measures are re-tuned at
  integration with the model's verified context (spec/07).
- Identical request blocks sent once as a type with its references: not
  built — the runtime prompt names its input without describing the request
  list, so the shape is not changed without a versioned prompt (ADR-0039).
- The live quality of the L3 prompt is not run (G1).
