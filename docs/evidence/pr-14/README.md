# PR-14 evidence

Draft [PR #46](https://github.com/Gancharje/storybook/pull/46),
`tb/pr-14-adaptive-actions` into main. Record of 2026-12-11, at the
implementation head `66b187c8`, before this records-only commit.
ADR-0044 in `docs/decisions.md` is provisional until the merge gate.
The historical record is preserved in Git at
[`655adb1a`](https://github.com/Gancharje/storybook/blob/655adb1a/docs/evidence/pr-14/README.md).
Earlier statements there describe that revision, not guarantees of the
current implementation. The review found H1–H5 and test gaps; claims of
complete refusal coverage or guaranteed payment once are not carried
forward.

## 1. Historical move and review

The earlier implementation at `df7900dc` (base `921850eb`) had
rounds R1–R14, Z1–Z9 and N1–N8. The earlier selected regression was
reported as 431 passed, exit 0. Its first-round docker smoke
(run 48256466175) was reported green on re-run after a timing failure.
The pre-integration migration numbers belong to that history, not to
current repository paths. The original evidence is retained at
`655adb1a`; historical commands that depended on external execution
wrappers are not repository artefacts.

DeepSeek through Runware moved the implementation onto PR-13's squash
`d1152806`: `aa164d2a`, `0f6530e5`, `1fc39f2f`, `655adb1a`.
The move stopped at 16:35 MSK; reported coding spend $1.71.
The move respected the base's planning-cap barrier and the kit's
outside-transaction payment rule. The FIX FIRST reviews at 16:15 and
16:22 MSK and design review at 16:51 MSK produced amendments, including
the refutation of half of T4. ChatGPT made the ensuing commits through
the GitHub connector; code and tests were read in two independent review
chats and the Lead ran the tests. Subsequent FIX FIRST findings are
addressed in the batches below. The supplied record does not enumerate
the refuted half of T4 in more detail.

## 2. Batches of the round

Commit identifiers below name the evidence-producing changes, not a
claim that each intermediate commit passed the full suite. The initial
tests precede the corresponding fixes.

| Batch | Commits and outcome |
|---|---|
| L1, M4, H5, T3/T4 | `9d605a32` tests; `751cc60d` safe 53-bit versions; `2e29c6e6` validation; `c606aca4` paid-call road; `b8cd32db` lint. |
| Batch 1 rereads | `11509f06` tests, `fb631b3c`, `f77d0d99`, `90a85196`, `77a3c01b`, `3da89a9f`, `bf1bdece`, `7fda4fbe`; second reread `67d679c8`, `6afd4554` (independent parent resolution). |
| H1/M3 | `c286c33b` tests; `36516642` waiting reservations/transfer; `81c9e39e` exact replacement FK; `51686810`, `391dde80` lint. |
| M1/L2/M2 | `a573d308` tests, `72ec1e75`, `24425900`, `51cef30b`; replan test/exact target `9e1cf48c`; cached holder tests `e45b7c9f`, fix `f9707d60`. |
| H2 | `9734c453` tests, `f3e7d5b4` generation fence, `32a1549c` fixture import. |
| H3/(z) | `cf797e7d` lint; `a29d6e57` tests, `862f51f7` independent refs, `ae87e5f3` acquisition fence. |
| M1 reread | `814cb504` tests, `ec921968` same-turn fallback, `a0a42507` stop docstring, `0867f152` fresh job rows. |
| M2/H2 tests | `b28d9d9a`: backlog switch, photo/text/invitation generation stamps, replay and complete refusal trace. |
| Runner dependency | Separate PR #51 merged as `963bfa04`; branch merge `67288eb9`. |
| H3Z rereads | `59cc068c` contaminated snapshot, stale parent, successor error fields; `1576167e` observable locks, competing stop and unlocked repair. |
| Migration/H1/M3 reread | `bb58e3c2` tests; `22e40e93` populated rollback, no backfill; Lead format `a0b3f1f2`. |
| H4 | `ccabcc66` tests; `e3543990` pending invitation and explicit identity. |
| Migration tests/contract | `44fae7cc` tests, `dfa4468c` DJ012 and zero-generation contract. |
| H4 code reread | C1 `006ddd2f`, `948039bb`; C2 `670bca99`, `a61d2f81`; C3 `3772d529`, `fff427dc`. |
| H4 test reread and nonce | `cf84703b` second pending invitation, full receipt, actual reload and JS; `66b187c8` stable form key. |

The Lead closed batch 1, H1/M3, the M1 reread, the M2/H2 tests,
H3Z (1) and (2), and migration rollback. The H4 code reread's three
amendments were verified together by the Lead. The last outstanding
verification is the nonce fix and exact-head CI. This table records
closures reported by the Lead, not independent review of every commit.

## 3. What is pinned (selected tests, not exhaustive coverage)

- H1/M3: `tests/test_interview_actions.py`:
  `test_branch_failure_release_is_once_even_with_another_reservation`,
  `test_branch_transfer_restores_waiting_state_before_failure_release`,
  `test_replacement_does_not_skip_same_local_id_of_new_plan`.
  Distinguish global admission from extra steps, compare live and
  persisted counters without mutating the live object, and keep the
  exact replacement identity through replanning.
- M1: `tests/test_interview_fallbacks.py`:
  `test_refused_switch_executes_waiting_fallback_in_same_fetch`,
  `test_terminal_branch_fallback_respects_actual_pending_prompt`,
  `test_repeated_fallback_release_preserves_other_global_reservation`.
  Invitation, clarification and branch fallbacks run in the same fetch;
  skip/continue preserve their intended prompt effects; another waiting
  reservation survives repeated release processing.
- M2: `tests/test_interview_switches.py::test_newer_deferred_switch_executes_backlog_before_natural_next`.
  A newer backlog switch takes effect before the ordinary next root.
- H2: `tests/test_interview_stop_generation.py`:
  `test_previous_generation_extraction_is_refused_whole`,
  `test_deferred_fallback_rechecks_stop_generation`,
  `test_photo_and_text_answers_keep_their_generation_after_replay`,
  `test_invitation_story_keeps_its_generation_after_replay`.
  Old and mixed extractions are refused for actions, with evidence kept;
  generation stamps survive replay, including explicit invitation answers.
  `test_terminal_job_releases_even_a_cached_branch_funnel` covers missing,
  canceled and finally failed jobs.
- H3/(z): `tests/test_l3_targeted_fence.py`:
  `test_targeted_references_are_resolved_independently`,
  `test_reclaimed_lease_cannot_persist_failure`,
  `test_payment_unlocked_and_application_holds_trip_then_job`,
  `test_competing_stop_after_checkpoint_fences_application`,
  `test_initial_and_repair_payments_hold_no_interview_locks`.
  Foreign and stale scope/hero references appear inside a contaminated
  snapshot; stale parent is tested too. Old acquisitions cannot
  checkpoint or apply and successor error fields are pinned. Independent
  NOWAIT probes verify lock contention with SQLSTATE 55P03; the competing
  stop commits on another connection before application, with bounded
  completion. Both original and repair calls are exercised outside locks.
  This is specific interleaving coverage, not proof of deadlock freedom.
- H4: `tests/test_interview_invitations.py`:
  `test_reload_keeps_pending_invitation_and_ordinary_story_is_unbound`,
  `test_api_invitation_answer_identity_and_trip_wide_replay`,
  `test_story_endpoint_links_only_the_explicit_current_invitation`,
  `test_replay_does_not_answer_the_next_pending_invitation`,
  `test_unanswered_invitation_is_invalidated_by_lifecycle`,
  `test_explicit_invitation_answer_is_outside_voluntary_quota`,
  `test_regular_answer_replay_is_refused_by_stop`,
  `test_story_rejects_explicit_null_invitation_identity`,
  `test_page_submits_the_invitation_identity_and_replays_its_nonce`.
  Both invitation kinds are kept across reload, linked explicitly and
  invalidated on stop/replan/finish. Full receipt comparison allows the
  documented live job_state reading; cross-endpoint key reuse conflicts.
  Replaying an older invitation cannot answer the next pending one.
  The page test performs two GETs and runs the shipped JavaScript using
  `tests/interview_submit.js` (Node DOM adapter, not a browser).
  Its nonce equality assertion was red before `66b187c8`.

## 4. Current behavior and limits

The implementation reserves waiting branch steps in the global cap,
revalidates exact replacement and switch targets, and runs an ordered
fallback in the same turn. A pending invitation is a current screen:
its explicit answer does not consume voluntary quota, and an ordinary
story never implicitly attaches. A new invitation has a distinct form
key, derived from its identity and version. An invitation receipt can
be replayed after stop; ordinary question replay cannot. An identical
invitation command returns the original receipt except for the live
job_state reading; changed bodies conflict.

`travelbook/interview/apps.py` registers all three operations:
`l3`, `l4`, `l3_targeted`. The targeted handler is in
`travelbook/interview/l3_targeted.py`; the bridge is
`travelbook/interview/bridge.py`. The architecture test
`tests/test_l3_architecture.py` checks the module seam.
The runner fix is separate (#51): production uses a fresh token per
acquisition; same-token reuse and an oversized token prefix are
recorded limitations of that fix.

Cancellation prevents later application, not payment already incurred.
Replay without repayment requires a persisted, reusable checkpoint.
There is no guarantee of a single payment if a worker dies before
checkpointing. No semantic judgment or extra runtime role is added.

PR-14 tests use offline fixtures and gateway stand-ins, including the
real runner and offline repair path. In a separate live demonstration
L1 refused 18 of 48, L2 was cut at 16,000 tokens, and L3–L5 never ran
live. That demonstration does not verify PR-14 live.

## 5. Migration contract and rollback

Current paths, under `travelbook/interview/migrations/`:

- `0013_dispatch.py`
- `0014_answer_given_while_stopped.py`
- `0015_plan_branched_from_plan_kind_and_more.py`
- `0016_remove_plan_interview_plan_branch_and_more.py`
- `0017_dispatch_replaced_funnel.py`

0017 adds the exact nullable replacement FK and session/answer
generation fields. The forward operation does not backfill historical
stops or replacements. Generation zero is exact for databases from
main before PR-14; a database populated by PR-14 before 0017 is
unsupported. Runtime stamps generations as stops happen.
The final contract test
`tests/test_migrations.py::test_historical_stop_evidence_keeps_generation_zero_per_contract`
pins the absence of a backfill, even with synthetic historical stop
evidence. The earlier generation-one expectation at `44fae7cc` was
replaced by the Lead's explicit ruling at `dfa4468c`.

Reverse 0017 removes branch plans and their branch-only rows before
the stricter constraint returns in reverse 0016. It detaches surviving
references and restores the named written-once triggers. The rollback
does not reconstruct the interview as it was before PR-14 ran.
The test
`tests/test_migrations.py::test_populated_interview_migrations_preserve_0012_records`
covers forward/back/forward with representative 0012 rows, both with
and without PR-14 branch data. At `bb58e3c2` the PR-14-data case failed
before the fix (1 failed / 9 passed); the Lead reported GREEN after
`22e40e93` and format `a0b3f1f2`. The migration code review said MERGE.
The Lead reported the following populated walk, starting at latest:

```text
python manage.py migrate interview 0012    # exit 0
python manage.py migrate interview         # exit 0 (latest)
```

The test itself exercises the initial forward step. A separate shell
exit code for an initial forward command was not supplied. Historical
`makemigrations --check --dry-run` reported no changes; no new
migration is introduced by the later H4 fixes. This does not claim
support for the unsupported pre-0017 PR-14 database.

## 6. Reported selected tests after the move

These counts come from the Lead's checks; where the exact invocation
was not supplied, the count is retained rather than fabricating a
command line or elapsed time. The commands in section 8 identify the
historical selections. The coder did not execute the suite.

| Commit or check | Reported result |
|---|---|
| `9d605a32` | 34 failed / 126 passed (expected RED) |
| `b8cd32db` | 444 passed (11 files); static clean |
| `11509f06` | 11 failed / 185 passed (expected RED) |
| `7fda4fbe` | 484 passed (CI canceled, not a full-suite CI pass) |
| M2 repair `9e1cf48c` | 12 switch tests passed |
| `9734c453` / `f3e7d5b4` | H2 selection 6 failed / 3 passed before; 9 passed after, with fixture import subsequently committed |
| `a29d6e57` | 10 failed by their assertions (4 ref cases, 6 fence cases) |
| `814cb504` / `a0a42507` / `0867f152` | 6 failed before; 3 passed / 3 failed after code; 6 passed after fresh-row test repair |
| `59cc068c` | 11 passed; reverting `862f51f7` made the four contaminated cases fail, stale parent and error-fields pin pass |
| `1576167e` | 13 fence tests passed |
| `bb58e3c2` / `a0b3f1f2` | migration selection RED (1 failed / 9 passed), then GREEN; static clean and down/up exit 0 |
| `ccabcc66` | H4 tests reported RED before the fix |
| `fff427dc` | 236 affected tests passed |
| `cf84703b` | 1 failed / 26 passed; only the real reload page test failed |

The selected counts are not added into a full-suite total. RED counts
are evidence of failure, not success; exact exit codes for these
reported selections were not supplied separately.

## 7. Exact-head GitHub Actions

Run records read through the GitHub connector. Every green claim is
scoped to the named commit, not inherited by the next commit.
Links use the repository's Actions run IDs.

| Head | Run | Conclusion |
|---|---|---|
| `655adb1a` | [#373](https://github.com/Gancharje/storybook/actions/runs/48793645299) | all six checks green |
| `b8cd32db` | [#378](https://github.com/Gancharje/storybook/actions/runs/48800367134) | all six checks green |
| `7fda4fbe` | [#386](https://github.com/Gancharje/storybook/actions/runs/48806472315) | test canceled; other five green |
| `6afd4554` | [#393](https://github.com/Gancharje/storybook/actions/runs/48809806771) | all six checks green |
| `0867f152` | [#414](https://github.com/Gancharje/storybook/actions/runs/48826228159) | green |
| `1576167e` | [#425](https://github.com/Gancharje/storybook/actions/runs/48850625546) | green |
| `a0b3f1f2` | [#428](https://github.com/Gancharje/storybook/actions/runs/48859218360) | all six checks green |
| `fff427dc` | [#439](https://github.com/Gancharje/storybook/actions/runs/48866583920) | test green; lint and docker failed |
| `cf84703b` | [#440](https://github.com/Gancharje/storybook/actions/runs/48868445623) | test canceled; lint failed |
| `66b187c8` | [#441](https://github.com/Gancharje/storybook/actions/runs/48869737047) | in progress when read: lint failed, test running, other four green |

The records commit and any subsequent Lead formatting commit require
their own CI verdict. No final-head green proof has been supplied yet.

## 8. Historical evidence of the move (not the current suite)

The 425-test proof was recorded at `655adb1a` following the move.
Historical selections, each reported exit 0, are retained below
using portable pytest selectors rather than external wrappers.
The commands identify the selections, not a claim that the coder ran
them here:

```text
python -m pytest tests/test_interview_actions.py -q
# 56 passed, 114.22s
python -m pytest tests/test_l3_branch.py -q
# 30 passed, 38.68s
python -m pytest tests/test_interview_stop.py -q
# 37 passed, 50.62s
python -m pytest tests/test_l3_architecture.py -q
# 9 passed, 0.61s
python -m pytest tests/test_l3_job.py tests/test_l4_start.py -q
# 56 passed, 48.93s
python -m pytest tests/test_l4_job.py -q
# 39 passed, 77.48s
python -m pytest tests/test_migrations.py -q
# 8 passed, 23.71s
python -m pytest tests/test_interview_budget.py tests/test_interview_session.py tests/test_interview_contract.py tests/test_l4_records.py tests/test_architecture.py -q
# 190 passed, 218.46s
```

The repeated switch selector was
`tests/test_interview_actions.py::test_a_switch_does_not_walk_the_funnel_of_a_branch_the_budget_refused`
(1 passed, already counted in 56). The total is 425, not today's
suite size. Historical static commands, all exit 0 at the move:

```text
python -m ruff check .
python -m ruff format --check .
python manage.py makemigrations --check --dry-run
```

The last reported formatted-file count at the move was 336. The
current suite and formatter output must not be inferred from that
number.

## 9. Remaining gate

The Lead runs the final tests and static checks, obtains the final
independent record review, and controls merge. PR #46 is still draft;
nonce GREEN and all required checks on the actual merge head are
outstanding. The evidence does not establish a full browser run,
live model acceptance, universal lock ordering under all schedules,
or exhaustive refusal coverage.
