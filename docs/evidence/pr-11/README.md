# PR-11 evidence — the interview session, the fix rounds and the integration

Commands run on the development machine (Windows x64) on 2026-12-08 and, for
the integration, 2026-12-09, from the working copy of lane B3 against its own
database (`lanes/t.sh B3`), unless marked otherwise. Nothing here contains
secrets, server addresses or personal paths. The independent review is
`zcode-env/reviews/pr-11-review-v1.md` (outside the repository); its verdict
and the rulings of the Lead are summarised in ADR-0040, items 13 and 14. The
integration onto PR-10's approved head is item 16.

## 1. Environment

No dependency changed. Three migrations of the interview were added in the
rounds — the `none` status of an answer, the idempotency key of the project
(128 characters), `Answer.context_ref` — and are numbered `0008`, `0009` and
`0010` since the integration: the interview's own migrations are `0005`–`0011`,
after PR-10's `0001_plan_funnels` … `0004_plan_replacement`. The session's rows
reference the plan's rows in the app (`interview.plan`, `interview.funnel`,
`interview.stage`, `interview.questionvariant`). `python manage.py
makemigrations --check --dry-run` → no changes, exit 0, on the final head.

## 2. The commands of the review, on the final state of the branch

```
bash lanes/t.sh B3 tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_interview_effects.py tests/test_interview_budget.py \
  tests/test_interview_contract.py tests/test_migrations.py tests/test_architecture.py -q
234 passed in 183.47s                                 exit 0
bash lanes/t.sh B3 tests/test_l3_interview.py tests/test_knowledge.py tests/test_assets_services.py -q
249 passed in 121.61s                                 exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
237 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Before the round, the same interview files stood at 161 passed; after it, the
files of the review carry 234.

## 3. The full suite, once, under the shared lock

```
bash lanes/t.sh B3 -q -p no:cacheprovider
2 failed, 1983 passed, 10 skipped, 184 subtests passed in 966.05s     exit 1
```

Of the two failures, one is environmental and one was fixed in the round:

- `tests/test_settings.py::test_a_malformed_number_stops_the_process_with_a_
  readable_message[PROJECT_BUDGET_USD-abc…]` — the subprocess it starts lost
  its standard streams under the load of the machine (`OSError: [Errno 9] Bad
  file descriptor` in the harness). Run alone once: 7 passed, exit 0. Not
  changed, per the rules of the round.
- `tests/test_core_refs.py::test_the_owners_of_the_kinds_are_registered_when_
  the_application_starts` — the census of the registered kinds had not grown
  with the branch: knowledge answers for `topic` (PR-09) and the interview for
  `answer` (PR-11). The census was brought to the nine kinds of the branch,
  per the test's own design ("grows with every pull request that gives a kind
  its model"); `tests/test_core_refs.py` alone: 35 passed, exit 0
  (commit `d8210f0`).

## 4. What the round changed

Six medium and twelve low findings of the review, each fixed or recorded:

- M1, L10 — one text rule for the answer to a cue and a story alike
  (`_text_problems`): length, surrogates, control characters, format
  characters; a cue of format characters alone is empty.
- M2 — a prompt that waits is served under the revision in force.
- M3 — a stop is checked before any answer, a replay under a used key
  included.
- M4 — the scope rule covers the subject of a draft; the references are
  compared as references (L8).
- M5, L3 — the context-only frame keeps its own stage word, carries
  `context_only`, and a photo chosen there — or on any stage that asks
  something — is `Answer.context_ref`, never the hero.
- M6 — this record, the PROGRESS row, ADR-0040 items 2, 4, 5, 13, 14.
- L1 — the sentence of the 409 `stopped` (the constant was shadowed).
- L2 — the stages passed over before the first prompt count no steps.
- L4 — an L3 `none` option keeps the status `none` (migration `0004`).
- L5 — the key of the project, 128 characters (migration `0005`);
  `expected_revision=""` names no revision; the one-record idempotency is
  recorded as an integration item.
- L6 — a question version of 53 bits.
- L11 — the other counters of `admits` are tested; the cap of funnels is
  answered readably (422 `invalid_contract`) and ends the walk the way the
  steps cap ends it.
- L12 — the interview imports no gateway and no job runner
  (`tests/test_architecture.py`).
- Added by the Lead after the round began: a command sent again is answered
  with its first result, marked `"replayed": True` — the header
  `Idempotency-Key-Replayed` of the API comes from this member.

## 5. The second review and its fix round (2026-12-08, third round)

The second independent review (`pr-11-review-v2.md`, outside the repository)
returned 2 medium and 5 low; W1–W7 were fixed, W8 is PR-12's (ADR-0040 item
15). One migration added: `0007` (one photo in one answer; `context_ref=""`
where a story is checked). The review's commands on the final state of the
round:

```
bash lanes/t.sh B3 tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_interview_effects.py tests/test_interview_budget.py \
  tests/test_interview_contract.py tests/test_migrations.py tests/test_architecture.py -q
248 passed in 168.79s                                 exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
239 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Full suite: not run locally, for CI (the rule of the machine since 22:10;
the Lead runs it on GitHub's runner). The files of the round, each green at
its commit, one pytest process at a time: after W1, `test_interview_effects`
31 passed; after W2, 32; after W3, `test_interview_contract` and
`test_interview_effects` 88; after W4, `test_interview_session` and
`test_interview_stop` 50; after W5, `test_interview_budget` 12 and
`test_interview_transitions` with `test_interview_session` 30; after W6,
`test_interview_records` with `test_interview_stop` 61 and the four files
session/contract/budget/transitions 98; after W7, `test_interview_stop` 35;
after the import sort of ruff, `test_interview_budget` with
`test_interview_effects` 44. The nine files of the review together on the
final state: 248 passed, exit 0 (234 before the round).

## 6. Limits

- The threaded tests run green under the load of the machine; the heartbeat
  and cluster tests of other lanes were not this round's to run alone.
- The plan rows are write-once as of the integration (PR-10's
  `0002_plan_tables_written_once`); the phase check of a resume stays open
  (ADR-0040 item 16). The refusal of a `photo` variant that carries options
  stands at the plan too: PR-10's validation refuses the output before a plan
  is written, and the session refuses the choice on rows written by hand.
- PR-12 (lane E) reads the six names of `travelbook/interview/services.py`
  with the keyword names it calls; the additions of the rounds — the
  `context_only` member of a prompt, the `replayed` marker, the `none`
  status — are additive. W8 (the duplicated sentence of the context-only
  screen, the shared `unstorable()`, the truthful refusal sentences of stop
  and resume) is PR-12's, queued for its rebase round.

## 7. The integration onto PR-10 (2026-12-09)

The lane's 31 own commits were rebased `--onto fa24277`, the approved head of
`tb/pr-10-l3-planner` (last foreign commit `2f5b606`); the planner came with
the base, the lane's copies in `knowledge` are gone, and the interview's own
migrations are `0005`–`0011` after the plan's `0001`–`0004`. The reviewer's
seven items (ADR-0040 item 16) went in one commit each: the imports point at
the planner where it lives; PR-10's seven `tests/test_l3_*.py` win unchanged;
the migrations renumbered with the dependencies the item names; the foreign
keys in-app; `_inside` replaced by `planning.subject_in_scope`; a plan
replaced under the same identity takes the session over; `PlanningBlocked`
carries a cause, the write of a replacement is not a reuse, and fewer than
four steps of the budget left starts no funnel of the replacement. Four tests
that staged plans the validation of PR-10 refuses to write were rewritten onto
the states that exist (the refusal at the plan, the session's own gate on rows
written by hand, a memory gone taking the plan out of force); nothing was
weakened — each asserts the guarantee under the final division of the two
gates. The module map keeps `gateway` and `jobs` reachable for the app (the
plan's modules are the job); the session modules reach neither.

On the final code, from the working copy, one pytest process at a time:

```
bash lanes/t.sh B3 tests/test_l3_plan.py tests/test_l3_rules.py tests/test_l3_validate.py \
  tests/test_l3_job.py tests/test_l3_interview.py tests/test_l3_prompt.py \
  tests/test_l3_architecture.py -q
257 passed in 58.01s                                  exit 0
```
The seven files are byte-identical to `fa24277` (hashes compared, unchanged).

```
bash lanes/t.sh B3 tests/test_interview_kit.py tests/test_interview_records.py \
  tests/test_interview_session.py tests/test_interview_stop.py \
  tests/test_interview_transitions.py tests/test_interview_effects.py \
  tests/test_interview_budget.py tests/test_interview_contract.py \
  tests/test_core_refs.py tests/test_contracts.py tests/test_architecture.py \
  tests/test_migrations.py tests/test_settings.py -q
533 passed, 1 skipped in 255.49s                      exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
245 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
Ran 35 tests ... OK                                   exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Full suite: not run locally, for CI (the rule of 2026-12-08 22:10; the six CI
jobs run on the merge).
