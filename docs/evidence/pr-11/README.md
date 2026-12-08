# PR-11 evidence — the interview session, fix round after the first review

Commands run on the development machine (Windows x64) on 2026-12-08, from the
working copy of lane B3 against its own database (`lanes/t.sh B3`), unless
marked otherwise. Nothing here contains secrets, server addresses or personal
paths. The independent review is `zcode-env/reviews/pr-11-review-v1.md`
(outside the repository); its verdict and the rulings of the Lead are
summarised in ADR-0040, items 13 and 14.

## 1. Environment

No dependency changed. Three migrations of the interview were added in the
round: `0004` (the `none` status of an answer), `0005` (the idempotency key of
the project, 128 characters), `0006` (`Answer.context_ref`, the context
choice). `python manage.py makemigrations --check --dry-run` → no changes,
exit 0.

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

## 5. Limits

- The threaded tests run green under the load of the machine; the heartbeat
  and cluster tests of other lanes were not this round's to run alone.
- The plan rows are not write-once and `resume` checks no phase and no
  budget: ADR-0040 item 14 records both for the integration.
- PR-12 (lane E) reads the six names of `travelbook/interview/services.py`
  with the keyword names it calls; the additions of the round — the
  `context_only` member of a prompt, the `replayed` marker, the `none`
  status — are additive.
