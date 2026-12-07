# Progress

## Handoff version and repository

- Handoff version: v1.4 ZCode (`TravelBook_MVP_Handoff_v1.4_ZCode.zip`; 129 of 129 checksums verified against `docs/handoff-baseline.sha256`; the package lives outside the repository).
- Repo, branch: `Gancharje/storybook` (public), default branch `main` at `f455252` (PR-02). Working branch of the Lead: `tb/pr-03-contracts-evidence`. The lanes work on the branches listed under "Running lanes".
- GitHub repo URL: https://github.com/Gancharje/storybook. Merge policy squash only; `main` is protected by a ruleset; six required checks (`engineering-kit`, `secret-scan`, `lint`, `security`, `test`, `docker`).
- Working mode since 2026-12-06, on the owner's instruction: five parallel contract-first lanes, one working copy, branch and test database each; the Lead integrates, reviews, runs CI and merges. The 37 pull requests, their scope and their order of merging are unchanged.

## Environment and run commands (no secrets)

Windows x64, Python 3.12.16, uv 0.13.8, PostgreSQL 16.16; no local Docker, make or Redis — CI is the authority (ADR-0013). Setup: `uv sync --locked`; `python tools/make_env.py` (untracked `.env`, private storage directory); `python tools/fetch_fonts.py`; `python tools/pg_cluster.py init` (private cluster on `127.0.0.1:5433`). Run: `python manage.py migrate`, then `python manage.py runserver` → `/`, `/trips/`, `/healthz`, `/readyz`. Checks: `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, `python tools/check_licenses.py`, `python tools/check_pins.py`, `python -I tools/check_engineering_kit.py .`, `python -m bandit --severity-level medium --recursive travelbook tools --config pyproject.toml`. Full inventory: `docs/inventory.md`.

## Current PR

PR-03 — Typed contracts and evidence store, on `tb/pr-03-contracts-evidence`: implemented, records written, 262 targeted tests green locally. Remaining on its branch: the independent review, the CI run of the final commit, the squash merge and the check of `main` (recorded here with PR-04).

## Completed PRs with evidence

| PR | Squash on `main` | Pull request | CI |
|---|---|---|---|
| PR-00 Inventory and implementation lock | `ce3b1e5` | https://github.com/Gancharje/storybook/pull/1 | run 47566293762 green |
| PR-01 Bootstrap Django and local environment | `25f9b05` | https://github.com/Gancharje/storybook/pull/2 | run 47606586479 green on the final head `408601e`; `main` run 47606798515 green |
| PR-02 Accounts and private project storage | `f455252` | https://github.com/Gancharje/storybook/pull/3 | run 47635063971 green on the final head `d9cf1d2`; `main` run 47635284368 green |

PR-02 in full, on its final state: `python -m coverage run -m pytest` exit 0 (630 passed, 10 skipped, 4:58 min, coverage 96 %), ruff exit 0, kit tests exit 0 (35), kit checker exit 0, licences exit 0 (91 packages), pins exit 0, Bandit no finding, pip-audit no known vulnerability; evidence `docs/evidence/pr-02/README.md`. PR-00 and PR-01: `docs/evidence/pr-00/README.md`, `docs/evidence/pr-01/README.md`.

## Pending/blocked PRs — implemented, waiting for integration

| Module | Branch | State | Waits for |
|---|---|---|---|
| PR-03 Typed contracts and evidence store | `tb/pr-03-contracts-evidence` | implemented; 262 targeted tests green; evidence `docs/evidence/pr-03/README.md` | review, CI, squash merge |

A module of a lane is listed here as soon as it is committed on its branch, and moves to "Completed PRs with evidence" only when its pull request is merged. Order of merging follows the handoff's PR index: PR-03 → PR-04 → PR-05 → PR-06 → PR-07 → PR-08 → … PR-36. The dependencies of every pull request, sorted into what is needed to write it, to integrate it, to merge it and what is external: `docs/dependencies.md`.

## Running lanes (subagents)

| Lane | Assignment | Working copy, branch | Started |
|---|---|---|---|
| A Core & Infrastructure | PR-04 Upload and photo normalization | `lanes/A`, `tb/pr-04-upload-normalization` | 2026-12-06 |
| B Knowledge & Interview | PR-08 L1 real visual analysis pipeline (module, contract-first) | `lanes/B`, `tb/pr-08-l1-analysis` | 2026-12-06 |
| C Editorial Intelligence | PR-16 L5 global literary plan (module, contract-first) | `lanes/C`, `tb/pr-16-literary-plan` | 2026-12-06 |
| D Visual LEGO & Publishing | PR-19 Component registry and lifecycle | `lanes/D`, `tb/pr-19-component-lifecycle` | 2026-12-06 |
| E UX, QA & Deployment | PR-35 deployment configuration (independent part) | `lanes/E`, `tb/pr-35-deployment-config` | 2026-12-06 |

Queue of each lane after its first assignment: A — PR-05, 06, 07; B — PR-09, 10, 11, 13, 14, 15, then PR-12; C — PR-17, 18; D — PR-20 … PR-28; E — PR-12 (interface parts), PR-29 … PR-36.

## External blockers (owner side)

- Live Runware calls need the key in an environment outside the repository (first live gate: PR-07). Nothing live has been run.
- G2, the real trip, needs the owner's real photographs (before PR-33).
- Deployment needs the server password replaced by a deploy key and a host name for HTTPS (PR-35/36).
- Decisions requested from the owner: `docs/inventory.md`, section 11.

## API models verified, limits, spend (no secrets)

None verified live. Documentation checked 2026-12-05: `google:gemma@4-31b`, `deepseek:v4@flash`, `runware:400@4`, `alibaba:qwen-image@2.1-turbo` match the handoff snapshot (`docs/inventory.md`, section 5). Spend $0.00.

## Test results

- PR-03, pull request https://github.com/Gancharje/storybook/pull/4: targeted tests on the development machine — `python -m pytest tests/test_core_refs.py tests/test_contracts.py tests/test_knowledge.py tests/test_architecture.py` → 262 passed in 11.9 s, exit 0; full suite in CI, run 47647409267 on `b464e95` — 851 passed, 3 skipped in 31.7 s, all six checks green; `python -m ruff check .` and `python -m ruff format --check .` clean; gitleaks on every staged change: no leaks.
- Lanes: recorded here from each report, with the command and the real output.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment: it reported an incomplete scan before every commit; its full audit has not been run.

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0032. New in PR-03: references resolved by their owners, contracts and prompts imported and hash-checked, evidence written once, the interfaces of the parallel lanes (0032). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015.

## Next precise action

1. PR-03: push, open the pull request, one independent review, CI, squash merge.
2. As each lane reports: integrate its module onto the merged base, run CI, merge in the order of the index, and give the lane its next assignment.

## Runware budget ledger

Authorized total $5.00 / settled actual $0.00 / estimated $0.00 / unknown $0.00 / reserved $0.00 / remaining $5.00. Per stage remaining: PR-07 $0.25, PR-22 $0.50, PR-32 $1.50, PR-33 $2.00, fix reserve $0.75. Reference: `docs/budget-ledger.json` (no raw prompts, photos or keys). The ledger is never reset between PRs or sessions.

## Model capability proof

Exact AIR IDs from the handoff snapshot; price snapshot dated 2026-12-05 (official documentation, not account verification); structured output and vision support documented but unmeasured; retention: Gemma and FLUX list Zero Data Retention as available, DeepSeek states zero retention, the Qwen image route has no statement (consent needed); all models are candidates in default roles, none promoted, none verified live.

## Art task recovery

No task submitted yet; pending task UUIDs will be stored privately, with no resubmission on an uncertain outcome.

## G6 deployment

Target host supplied by the owner (not published); deployment commit SHA none; health/ready not run on a server; HTTPS not set up; smoke artifacts none; backup/restore test not run; rollback not defined yet; access policy planned: public landing, invite-only registration and paid processing (spec/08); hosting already purchased by the owner, no new spend; status BLOCKED until PR-35/36.

## Photo intake scope

1–200 photos, full L1 coverage (owner decision v1.3); bulk intake and automatic preselection deferred.


## Independent ChatGPT implementation track (chatgpt/mvp only)

2026-12-06. The sections above were inherited from the GLM base and are historical for this branch. PR-00–03 reused. PR-04 merged: [GitHub #13](https://github.com/Gancharje/storybook/pull/13), squash `d672020a3ff216b814c2205d172ac61ac211a07a`; [CI](https://github.com/Gancharje/storybook/actions/runs/47676851587) 899 passed, 3 skipped, coverage 93%, all six jobs green, shared storage verified after container restart. PR-05 [GitHub #14](https://github.com/Gancharje/storybook/pull/14) integrated on the PR-04 base, pending final CI and merge; durable progress, retry idempotency, heartbeat and restart checks. PR-06 [GitHub #11](https://github.com/Gancharje/storybook/pull/11) is a draft transport slice; needs integration and gateway acceptance. PR-07 budget enforcement not yet implemented. No provider requests or VPS changes in this iteration. Do not treat inherited ledger amounts as independently verified current account spend; the shared development budget must be reconciled before live smoke. Next: finish integrated PR-05 CI, then PR-06 and PR-07. Never write to main/tb/* from this track.


### Independent iteration — PR-05 accepted, PR-06 in progress

PR-05 squash `20dadf04bb231f9504c80c329477c1aa3e949f0a` [#14](https://github.com/Gancharje/storybook/pull/14), [CI 47677604202](https://github.com/Gancharje/storybook/actions/runs/47677604202): 914 passed, 3 skipped, 93% coverage, all six checks green; real Redis/Celery restart test green. PR-06 [#11](https://github.com/Gancharje/storybook/pull/11) integrated over PR-05, explicit fixture adapter, private call metadata, hashed prompts and candidate model policy. Live application completer remains blocked. Initial integrated CI 47678165066 identified two SIM117 lint issues in the inherited transport tests, corrected in this follow-up. Final CI pending. Shared spend ledger and live capability probe remain PR-07; no calls made or credentials stored. Next: verify PR-06, implement atomic global/stage/project ledger and reconcile GLM's account usage before any live dispatch.


### Independent PR-06 accepted / PR-07 integration

PR-06 [#11](https://github.com/Gancharje/storybook/pull/11) squash `c10ce7856b4c67b414a37f55d43010011fcb112b`, [CI 47678870295](https://github.com/Gancharje/storybook/actions/runs/47678870295) 948 passed, 3 skipped, 94% coverage, all six jobs green. PR-07 [#17](https://github.com/Gancharje/storybook/pull/17) initial CI 47678983703: 963 passed, 1 failed, 3 skipped; missing transaction import in test, fixed. Rebased by merge on accepted PR-06. Live authorization remains BLOCKED until verified route, shared spend reconciliation and account-scoped privacy evidence. No paid calls, no VPS changes. Never merge into main.

PR-07 meter integration: verified-config reader, ledger reservation and dispatch/journal transaction, current-job/consent check, cost/estimate/unknown paths, same-model bounded repair and eight HTTP-injected integration tests. Initial stacked test run 963 passed / 1 failed / 3 skipped; fixed missing import. Later CI found E501 and a synthetic credential literal (corrected, no guard exceptions). PR-07 live smoke and cross-track account reconciliation BLOCKED. Current main docs/budget-ledger.json reports zero entries, not independently verified account spend. Next: finish CI, offline acceptance and bounded synthetic probe path; check actual shared account authority before live. Then PR-08 offline visual pipeline. No secrets or real user data, no live spend.


### Independent PR-07 offline accepted; PR-08 draft

PR-07 [#17](https://github.com/Gancharje/storybook/pull/17) squash `9caefd55cd865bd51392c6d172c962f1f94b4bc0` into chatgpt/mvp, [CI 47680258172](https://github.com/Gancharje/storybook/actions/runs/47680258172) 972 passed, 3 skipped, 93% coverage, all six jobs green. Required live smoke remains BLOCKED, no shared account reconciliation; offline implementation integrated to permit PR-08. PR-08 [#18](https://github.com/Gancharje/storybook/pull/18): per-photo accepted results, strict single-photo boundaries, source mapping, typed component candidates + host V01, exact coverage and fixture replay. Added tests for canonical records, invalid response, stale result and 17/18 & 199/200 coverage. First lint import error corrected. New CI pending; worker registration, analyze API/seal, barrier job, progress UI and overlay CLI still open. No live requests or infrastructure changes.


### Independent PR-08 orchestration

[#18](https://github.com/Gancharje/storybook/pull/18) remains draft; integrated API /analyze, immutable start receipts, explicit snapshot seal, registered L1 and barrier workers, full ID manifest and progress, per-photo retry, backoff polling and local bbox QA. [CI 47681912012](https://github.com/Gancharje/storybook/actions/runs/47681912012): test exit 0, 992 passed, 3 skipped, 93% coverage (9 new orchestration tests); lint exit 1 for two overlong assertions, corrected here, subsequent CI pending. Earlier overlay test run 983 passed. Evidence docs/chatgpt-pr08.md and docs/evidence/chatgpt-pr08-overlay.png. Test command: .venv/bin/coverage run -m pytest; lint .venv/bin/ruff check . && .venv/bin/ruff format --check --diff .; Docker through CI. No external reviewer; no live Runware; live calibration and common budget reconciliation remain BLOCKED. Offline-sealed snapshots cannot silently change to a live configuration, and user recovery for a configuration change requires further explicit revision handling. L2 attachment and grouping implementation are PR-09. Never merge into main.


### Independent PR-08 accepted / PR-09 draft

PR-08 [#18](https://github.com/Gancharje/storybook/pull/18) squash `7693c4be0e09261e3b6970973f6c18ad4333ba31`, [CI 47682712380](https://github.com/Gancharje/storybook/actions/runs/47682712380): 992 passed, 3 skipped, 93%, all 6 jobs green. Offline accepted; live gate remains BLOCKED. PR-09 [#19](https://github.com/Gancharje/storybook/pull/19): initial topic model, complete corpus service, canonical scope validation, relation/V06 persistence; first CI 47683062750 966 passed, 26 failed, 3 skipped because old synthetic topic resolver was not isolated from newly registered actual resolver; exact Ruff formatting also identified. Updated test-only fixtures and expected registration, added structural PE-04–06 tests and actual DB/API replay, deterministic byte-bounded whole-photo partition and reconciliation request assembly. Not yet wired as a durable multi-call task flow; current draft tests pending. No new runtime role, no provider calls. No external reviewer; no GLM or VPS modifications.


### Independent PR-09 orchestration

[#19](https://github.com/Gancharje/storybook/pull/19) prior head 8f40db6: [CI 47683695213](https://github.com/Gancharje/storybook/actions/runs/47683695213) 999 passed, 3 skipped, 93%, all 6 checks green. Core topics, validation and preview verified. New durable plan/chunk/reconcile path: L1 barrier schedules a plan; accepted full corpus bound to one manifest; independent L2 model jobs, provisional chunk responses persisted under CAS, final reconciliation only after all chunks. Each paid model call has its own existing gateway budget identity. Final snapshot and transition to planning_interview commit together; L3 not yet queued. Offline default worker pauses rather than fabricating. Conservative context byte ceiling from verified policy, not provider-measured token count. Explicit fixture tests authored for full path, failed chunk retry, incomplete final, configuration drift, offline gate. New CI pending; no claim of acceptance until all checks pass. No provider calls or external reviewer; no main/VPS modifications.

PR-09 orchestration CI 47684504453: 1003 passed, 1 failed, 3 skipped; all five L2 flow tests passed. Existing process-arguments test failed twice due to an empty immediate /proc cmdline read. Bounded readiness wait in test only, exact checks retained; no production process changes. Remaining Ruff diff applied. Final CI pending. Live gate and real model quality remain BLOCKED/unmeasured; L3 not yet implemented.


### Independent PR-09 accepted / PR-10 draft

PR-09 [#19](https://github.com/Gancharje/storybook/pull/19) squash `5adb422612dbd5409622331f0bcb7ae2bf70a4db`, [CI 47684758778](https://github.com/Gancharje/storybook/actions/runs/47684758778): 1004 passed, 3 skipped, 92% coverage, all six jobs green. Offline accepted; live gate remains BLOCKED. PR-10 initial slice: FunnelPlan/Funnel/Stage/Variant models and migration; exact four stages, structural guard and option validation, ordered active/backlog partition, scoped photo IDs and inactive conditional effects. Pending initial call/task wiring, context and DB service, PE-07–09/AC07 tests, CI; do not merge. No provider calls or VPS/main/GLM branch changes.

PR-10 [#20](https://github.com/Gancharje/storybook/pull/20) draft. First models/validator regression run 47685843002: 1004 passed, 3 skipped, 90% coverage; lint failed (model __str__ and line length) fixed. Added initial L3 worker from accepted L2 snapshot, immutable source/limits hash, canonical funnel refs, plan-only persistence and transition. PE-07–09 structural tests plus actual DB initial plan and AC07 inert effects test authored; new CI pending. Targeted validator tested on synthetic memory, targeted worker and adaptive execution not implemented. Oversized L3 context explicitly refuses; no silent truncation. No live calls, no external review, no changes to main/GLM/VPS.

Prior integration regression CI 47686124082: 1004 passed, 3 skipped, 88% coverage (before L3 acceptance tests). Latest 47686346663: Latest PE-07–09 and AC07 test run still in progress at review time.
Ruff E501 in resolver expectation fixed; subsequent CI pending. Do not merge until all gates pass.

PR-10 CI 47686521345: 1018 passed, 3 skipped, 92% coverage, all 14 new cases passed; 5/6 jobs green, exact remaining Ruff formatter diff applied. Final CI pending. Test command: coverage run -m pytest; Ruff check and format. No live calls. Targeted source contract review follows before acceptance.

PR-10 target memory input and bounded context contract added after rereading original PR-10/spec/03. Event and contextual photos separated; current revision and ownership, depth/remaining step ceilings validated. No branch execution. Added targeted actual DB synthetic memory and oversized initial context rejection tests; CI pending. Optional per-topic L3 fallback not implemented; refuses oversized initial prompt. Previous verified result 1018 passed, 3 skipped, 92%. No live calls.


### Independent PR-10 accepted / PR-11 draft

PR-10 [#20](https://github.com/Gancharje/storybook/pull/20) squash `83f09d168e6504811007cdeebd186b1c5267e8d1`; [CI 47687639251](https://github.com/Gancharje/storybook/actions/runs/47687639251): 1020 passed, 3 skipped, 92%, six green. Offline accepted; live gate remains BLOCKED. PR-11 first slice: session, ledger, immutable interaction, answer, idempotency receipt, canonical resolver, deterministic execution, selected effect activation, hero and stop/resume hold. No L4, no UI. Tests, full CI, concurrency and review pending. No live calls, main/GLM/VPS modifications. See docs/chatgpt-pr11.md.

PR-11 [#24](https://github.com/Gancharje/storybook/pull/24), initial head f67001a. Authored 10 session/ledger tests including PostgreSQL concurrent display, selected claims/I02, hero separate from favorite, stop/resume replay, forward skips, unknown/not-tried/declined and owner/version. Tests not yet verified; initial CI queued. Next fix functional/format errors and add concurrency/negative tests for answer/stop, review not-applicable behavior, final acceptance. AC11 partial; L4 semantic extraction and adaptive branches deferred. No live calls.

Initial PR-11 implementation CI 47688478149 (before new tests): 1020 passed, 3 skipped, 88% coverage; one E501 in ledger constraint fixed. New tests are pending in CI 47688625725; formatter still to be checked. No live calls.

PR-11 CI 47688691377: 1030 passed, 3 skipped, 92%, all 10 new tests passed. Exact Ruff diff for five files applied. Added not_applicable, effect rollback and concurrent stop/answer tests, plus fail-closed version change guard; final CI pending. No new runtime role, no provider calls, no main/GLM/VPS changes.


### Independent PR-11 accepted / PR-12 draft

PR-11 [#24](https://github.com/Gancharje/storybook/pull/24) squash `cccecddd5cbe75d0cac54f07284491de0b618dc2`; [CI 47688984979](https://github.com/Gancharje/storybook/actions/runs/47688984979): 1033 passed, 3 skipped, 92%, all six green. PR-12 initial slice: authenticated API and real server-rendered RU/EN interview, native choices/private thumbnails, skip/stop/resume, voluntary original Answer storage and explicit pending state. No L4, no paid requests, no GLM/main/VPS changes. Tests, browser evidence and CI pending, no merge. See docs/chatgpt-pr12.md.

PR-12 [#25](https://github.com/Gancharje/storybook/pull/25) initial head 95d592b. Added five HTTP/template scenarios and fixed RUF012 in method names, real server-generated saved-story message. No live calls. Browser test/evidence and final full CI pending. No merge.

PR-12 CI 47689778988 regression 1033 passed, 3 skipped, 90%; 47690054905 1037 passed, 1 failed, 3 skipped (4/5 new HTTP tests passed). Corrected streaming-response test to consume JPEG per existing intake test; no media authorization change. E501 corrected. Added explicit optional story scope checkbox, actual Chromium regression and synthetic screenshot output with pinned test-only tooling; actual run and screenshot inspection pending. No new runtime deps, no live calls. Draft only.

PR-12 CI 47690367153: locked tests 1038 passed, 4 skipped, 92%; all five new HTTP cases passed. Separate real browser test 1 passed, 23.48s. Two real synthetic screenshots recovered and visually inspected, stored in docs/evidence/chatgpt-pr12-{desktop-question,mobile-photo}-initial.png. Found stop placement and RU signout issues; moved controls to top, localized signout, added paused held count and EN UI/viewport checks; exact Ruff format diff applied. New CI pending, screenshots are pre-refinement evidence. No live calls, main/GLM/VPS changes. PR-12 draft until acceptance.


### Independent PR-12 accepted / PR-13 draft

PR-12 [#25](https://github.com/Gancharje/storybook/pull/25) squash `73ca1ca465d0af8ebfa04a20d9e044ba693542f3`; [CI 47690827534](https://github.com/Gancharje/storybook/actions/runs/47690827534) 1039 passed, 4 skipped, 92%, all six green; separate browser 1 passed in 18.28s, final screenshots visually inspected. PR-13 initial L4 structural extraction/atomic apply, canonical memory update, three fixture tests. No worker/scheduling yet, PE-11 correction and live quality still open; tests pending. No model charges, main/GLM/VPS changes or independent reviewer.

PR-13 [#26](https://github.com/Gancharje/storybook/pull/26), initial head 08198a6. Added actual DB fixture scenarios for canonical memory extension and invalid quote preservation, 5 total new authored tests. CI pending. No worker/automatic interpretation yet, no provider calls.

First PR-13 CI 47691475261: security, secret scan and engineering-kit passed; lint found unsorted import and two long lines (fixed). Functional result not yet available. Latest integration fixture tests not yet verified. No paid calls.

PR-13 CI 47691657759: 1043 passed, 1 failed, 4 skipped; all five new tests passed. Architecture failure corrected in code (deduplication inside knowledge service, not cross-domain ORM import), exact Ruff format diff applied. New CI pending. No live calls.

PR-13 durable L4 story and funnel-boundary triggers wired; accepted knowledge + original answer context, pre-dispatch bound, offline pause, final memory snapshot guard, inert action result, story counters. No claim of CI success. Concurrent stale memory result refused, no auto billed repeat; sequential orchestration, old original backfill, correction PE-11 and adaptation remain open. No live calls.

PR-13 queue wiring regression CI 47693270671: 1044 passed, 4 skipped, 91% coverage, Chromium 1 passed (16.33s). Architecture green; exact formatter diff applied. Four new worker scenarios (stopped story/injection, offline pause/invalid result, boundary-only, context overflow), empty trigger guard and owner memory review data/UI added; new CI pending. PE-11 explicit supersession still open. Original Handoff PR-13/14, spec/02,03 and PE-10–12 rechecked. No live calls.

PR-13 final previous CI 47693674183: 1048 passed, 4 skipped, 91%, browser passed 15.06s; Docker smoke failed due to obsolete missing_handler expectation for registered l4. Corrected expected invalid_contract, retained recovery assertions. Added serial L4 claim under trip lock and explicit user-selected correction target/grounded replacement/supersedes with audit preservation, affected memory update and direct request exclusion. Baseline unchanged. New tests/CI pending; no merge or live calls.

PR-13 additional candidate: explicit PE-11 correction after stop/exhausted branch budget (synthetic fixture), serial queue deferred attempt, explicit idempotent backfill tests authored. Smoke fixture now creates expired running job first under serialization; initial extraction tests reuse actual durable story job. Compact visual detail outside relevant scopes, keep all asset descriptions; no silent truncation. No actual historical backfill invoked. New CI pending.

PR-13 CI 47696172812 on a4ac19e: 1051 passed, 4 skipped, 91%; all 12 new tests passed, Chromium 1 passed in 17.87s; Docker queue restart recovered duplicate/orphan/expired job, security/engineering-kit/secret-scan green. Sole failing check Ruff format; exact seven-file formatter diff applied. Added actual remaining branch/extra-step/clarification counters to L4 budget context and PE-11 zero-branch assertion. Latest CI pending. No live calls, no external reviewer. Full 200-photo context stress not yet verified; direct correction invalidation only, downstream dependency revalidation remains later PR. Explicit backfill not run against real data.

PR-13 CI 47696604002: 1051 passed, 4 skipped, 91%; Chromium 1 passed in 14.71s, Docker and other non-lint gates green. Sole remaining formatter diff: three trailing commas. Applied without functional changes; final CI pending. No live calls.


### Independent PR-13 accepted / PR-14 draft

PR-13 [#26](https://github.com/Gancharje/storybook/pull/26) squash `f53e3663a8e9295654e9caa38953938827b87824`; [CI 47697419973](https://github.com/Gancharje/storybook/actions/runs/47697419973): 1051 passed, 4 skipped, 91%, browser passed 10.13s, six green. PR-14 initial root action service, immutable plan + execution cursor, monotonic epoch and decision replay trace, integrated after extraction under final CAS. No branch/invite/clarify execution yet; tests and review pending. No live calls, main/GLM/VPS changes. See docs/chatgpt-pr14.md.

PR-14 [#28](https://github.com/Gancharje/storybook/pull/28), initial head 1b9c7c6. Seven targeted actual L4 CAS tests authored: skip/replay, immutable shown question with ordered fallback, stop/resume stale epoch, finish, close topic, switch immutable roots, unsupported branch still preserves memory. Added stopped interpretation decision assertion. Initial CI 47697952264 pending; new tests/format/migration consistency pending. No new branches or prompts implemented yet. No live calls.


PR-14 resume: inspected actual #28 head 9f558a6 and CI 47698152874; five of six jobs succeeded, Ruff format only failed (four files). Applied exact formatter hunks. Added separate optional invite/clarification prompt, reservation/display accounting, exact answer link, stop cancellation, API/web text input and five synthetic test cases. Targeted L3 branch creation, boundary waiting, concurrency and final AC11 still open. New CI pending; no local clone (DNS unavailable), no live calls or independent reviewer. Original v1.4 PR-14 and AC11/12 rechecked.

PR-14 optional prompt review: first new CI 47867984594 lint failed DJ008 (missing __str__); added method, safe scoped funnel resolution, distinct skipped/declined/unknown states and preservation of unsaved text on web error. Added two synthetic scenarios for stop after first display and exhausted clarification allowance. Test/Docker jobs were still running at review; no assertion of pass. No merge or live calls.

First prompt CI 47867984594: security/secret-scan/engineering-kit succeeded, lint DJ008, functional and Docker jobs canceled on superseding commit. Review found stale adaptive text should reject on interaction identity before normal text validation; fixed, added concurrent first-display PostgreSQL fixture test (eight new cases including parameterized budget checks). No verified final test count. New CI pending.

PR-14 optional prompt slice CI 47868515533 on 5c73241: models/migrations agree, migrations apply to PostgreSQL, 1066 passed, 4 skipped, 91% coverage, separate existing Chromium regression 1 passed 8.28s. Secret scan, engineering kit and security green. Ruff check passed, format check failed in two files (three exact hunks); applied exact formatting only. Final CI on formatter commit pending. No claims of targeted branch execution or full PR-14 acceptance. No provider calls; main/GLM/VPS untouched.


PR-14 continued: confirmed CI 47869112969 all six green on 4f45d46. Reopened actual archive PR-14, spec/01,03,05 AC11/12. Added durable targeted L3 branch reservation/worker using existing l3 operation; execution-parent depth, extra/branch/global reservations, replacement of unstarted root with unchanged initial order, display accounting, cancellation and pending UI. Initial synthetic worker/replay/replacement/stop tests authored; CI pending. No new dependencies, baseline change, live calls, main/GLM/VPS changes or independent reviewer. Full recursive/race/boundary tests and acceptance pending.

PR-14 follow-up: found already-published targeted branch head 2cbf8ea based on 4f45d46; confirmed prior CI 47869112969 all six green. Read original archive PR-14, spec/03 and AC11/12. Added L4 semantic wait for current epoch in automatic mode (offline replay stays explicit; displayed question and paused/terminal jobs never block). Added four synthetic integration scenarios: actual depth1/2 traversal with no photos, third depth/count refusal, failed target cleanup, semantic wait and boundary. Initial branch CI 47871063725 lint E501 corrected; functional result not claimed at authoring. Target stop/race and dedicated browser acceptance still to verify. No external API or runtime dependencies; only independent PR branch changed.


PR-14 first branch CI 47871063725: 1068 passed, 4 skipped, 91%; Chromium regression passed 9.98s; Docker, security, secret scan, engineering kit green. Lint E501 fixed in a621c86, subsequent CI 47871768436 Ruff check passed but three formatter hunks remained; applied exact hunks. Added two actual PostgreSQL transaction/race cases (stop after targeted model response before final CAS; double first display) and two budget-refusal parameter cases. Nested/failure/semantic cases and new races await final CI; no claim of acceptance. No provider/VPS access or main/GLM writes. Independent reviewer unavailable.

PR-14 acceptance continuation: verified original v1.4 PR-14, AC11/12, relevant skills and architecture review; CI 47871768436 on a621c86 confirmed 1072 passed, 4 skipped, 91%, browser passed 16.54s. On a46e87e lint/security/secret/engineering succeeded, functional and Docker jobs still pending when inspected. Added dedicated real Chromium mobile adaptive invitation test (reload, no double charge, original answer, return to initial funnel) and screenshot evidence. No live calls. Independent reviewer unavailable; separate self-review covered epoch/lock order, immutable displayed question, budget transfer and fail-closed targeted result. Final CI pending. No merge or PR-15 until acceptance.

PR-14 acceptance evidence: CI 47872339168 on a46e87e all six checks green, 1076 passed, 4 skipped, 91%; Chromium 1 passed 10.73s. CI 47873021909 on 96876b0: 1076 passed, 5 skipped, existing Chromium case passed, newly authored mobile case failed at test-only synchronous ORM access inside Playwright's running event loop (SynchronousOnlyOperation). Replaced in-loop DB read with visible progress equality across reload and retained final DB assertion outside Playwright. No async safety bypass, no product code change; rerun required. PR-15 source/revision boundaries reviewed read-only; dependency not merged yet. No live calls or main/GLM/VPS writes.


PR-14 offline ACCEPTED: a5108b9 CI 47873835820 6/6 green, coverage run 1076 passed, 5 skipped, 91%; two real Chromium tests passed 12.84s. Squash #28 into chatgpt/mvp at 9e7d22285a0d8681d5e831d4f90396f6d8c5d932. Live acceptance pending. Separate self-review only; no independent reviewer.

PR-15 initial slice: branched from accepted PR-14; reopened external handoff PR-15, spec/01,02,03,05 AC13/23, spec/09 and Django/workflow skills. Added owner/revision locked source readers and content-addressed editorial KnowledgeSnapshot with deterministic reference index, pending-original diagnostics, all current photos/topics/answers/claims/memories/requests, host-selected documentary hero protection and capability manifest. Three integration scenarios authored (complete index/exact original/hero, late interpretation preserves prior snapshot, owner/revision/coverage). CI pending; no test result claimed. Correction/exclude/protect endpoints, source revision carry-forward/invalidation, explicit preference/Trip Context handling, capacity bands and final source checks remain open. No narrative/layout, provider calls, runtime dependencies, main/GLM/VPS writes. No local clone available; CI is authoritative.

PR-15 initial CI 47881830089 on 0c775b2: migration consistency and apply on PostgreSQL passed, engineering-kit/secret-scan/security green; Ruff E501 on two lines in thematic reader. Functional and Docker jobs were still in progress at last inspection. Corrected both long lines; final CI required, no claim of passing new tests. Draft #32 remains open; correction/invalidation work pending.


PR-15 source-capture baseline ece3383 CI 47882236662: all 6 checks green; coverage command 1079 passed, 5 skipped in 107.81s, 91%; 2 Chromium cases passed in 26.32s. Migration checks, PostgreSQL, Docker, Ruff, engineering/security/secret scan succeeded. Initial 0c775b2 functional/Docker canceled by superseding push, no pass claim for that SHA.
PR-15 next slice: reread actual external archive PR-15/spec/01–04/05 AC13/23 and relevant skills. Added deterministic candidate-only editorial projection with explicit omission manifest, transitive reference dependency closure, original-answer suppression for excluded claim/memory, collateral protected-source conflict, explicit withdrawal, no silent photo loss, optional Trip Context from reserved-scope evidence, empty (unspecified) editorial preferences and richer registry capability manifest. Added 13 parameter-expanded pure/DB scenarios (including full fixture source projection), authored not yet verified. No public mutations yet: source revision carry-forward must preserve old canonical IDs and ability to append stories after stop. Do not mark PR-15 or AC13/23 accepted. Correction API and invalidation still pending, as are text role capacity ranges (not specified numerically in v1.4) and scale tests. No paid calls, no main/GLM/VPS writes.


PR-15 projection baseline d68fba5 CI 47883350343: 1092 passed, 5 skipped in 121.33s, 91%; browser and runtime worker steps succeeded; Ruff C414 sorted(tuple(reasons)) only lint failure, fixed without changing materialized order. Reopened actual archive PR-15/spec/02/05. New slice: two-phase owner/CSRF correction endpoint (exclude/protect list preview, confirmed preview hash and idempotency key); closed-interview-only initial commit, pending originals block; atomic EditorialEdit receipt/source+result snapshots, new trips revision, explicit source revision lineage, historical row retention, queued/paused/failed prior jobs retired, running late results rejected by existing CAS. Six integration scenarios authored (history/replay, pending/phase, stale/hash, obsolete job, API owner/CSRF, concurrent confirmations). CI pending, no pass claim. Important provisional limit: entering editing freezes acquisition plan; new stories/text correction after first editorial revision and current resolver/read model integration remain open, do not claim AC13/23 or PR-15 acceptance. No narrative/layout, no live calls, main/GLM/VPS writes or independent reviewer.


PR-15 CI 47884431390 on 98d5c17 completed: 1096 passed, 2 failed, 5 skipped; both failures tests/test_surface.py route inventory 39 vs 37, not any of six new correction cases. PostgreSQL migration, Docker, security, secret and engineering gates green; Ruff check green, format three hunks. Browser skipped by failing coverage step. Fixed inventory without weakening anonymous-route checks, applied exact formatter hunks. Reopened v1.4 PR-15/spec/02, AC13/23 and Django skill. Added current owner-only GET /corrections source review with snapshot index (not obsolete ORM revision), POST text correction through existing L4 explicit claim replacement, current revision preview/confirm by processed correction answer, retracted-claim source labels on raw originals and immutable historical snapshot. Two integration scenarios authored. Note provisional semantics: text correction is interpreted in the closed original interview, then explicitly confirmed for revision transition; after an editorial revision this text intake remains blocked. Labels identify superseded claims but L5 must enforce them; not a guarantee of literary factuality. No new runtime dependencies, paid calls, main/GLM/VPS writes, independent reviewer or merge. CI pending.

PR-15 follow-up self-review: text correction response previously included changing job status and a recomputed snapshot hash. Removed volatile fields from the accepted receipt, added owner-checked historical story replay using the existing immutable InterviewReceipt and stable job ID; test replay after revision confirmation and conflicting body. Current prior CI 47905461746 lint/security/engineering/secret gates green, functional job not yet completed when inspected; follow-up CI pending, no claim of pass. Text intake after the first editorial revision still not implemented.


PR-15 CI 47905772231 on 5582d34: 6/6 green, 1100 passed, 5 skipped in 113.95s, 91%; migration, existing two Chromium tests, runtime worker, Docker/lint/security/secret/engineering all successful. Reopened actual handoff archive PR-15, spec/02–03, AC12/13/23. Supplemental original intake: after editing, POST /corrections text (optional active correction target/scope) appends immutable Answer linked to original closed session and new editorial Revision; exact text, shared story quota, no step reset, no old context inference, current projection/exclusions retained, new protected answer ref and explicit unprocessed diagnostic, stable replay, invalidation of prior jobs. Explicit withdrawal of all outstanding supplemental originals is allowed by preview/confirm; acquisition pending remains blocked. Centralized reindex coverage after edits. Six targeted integration scenarios authored; CI pending. Interim limitation: no supplemental L4 job yet; returns 201 saved/unprocessed (not 202 queued), generation must not treat incomplete source as ready. Need complete projected-context L4 interpretation, correction materialization and capacity bands before accepting PR-15. No real API calls, new dependencies, main/GLM/VPS writes or independent review.


PR-15 CI 47906911495 on bc3f0eb: 1106 passed, 5 skipped in 147.61s, 91%; migration, browser and worker steps successful. Ruff check passed, one formatter hunk corrected. Reopened actual handoff PR-15/spec/02/05 AC12/13/23. Added explicit POST /corrections interpret_answer_ref for ordinary supplemental stories, L4 job bound to current snapshot hash, durable SupplementInterpretation source/result, current source-only prompt, normal gateway and extraction validators, scoped retained historical refs for transaction materialization, new domain memory/claim/request rows merged into immutable successor. No adaptive dispatch, no historical memory updates or claim supersession in this slice. Three integration scenarios authored (real fixture records, excluded-ref rejection, offline pause); CI pending. No live calls, main/GLM/VPS writes or independent review. Correction across editorial revisions, automatic scheduling policy and capacity bands remain open.

PR-15 historical correction slice: prior 04f5aee CI 47908563018 migrations passed, security/secret/engineering green, Ruff check green with three formatter hunks, functional/Docker pending when inspected. Applied exact formatting or equivalent test replay simplification. Added isolated historical fact supersession using existing L4 validators and Claim creation with preserve_prior gated by current projection. Retire old fact and structurally dependent requests only in new snapshot; label originals, keep historical domain row unchanged. Reject facts linked to old memories/other knowledge before dispatch. Two fixture integration cases authored; final CI pending. No claims of completed AC13/23, no paid calls, no main/GLM/VPS writes or independent review. Historical memory reconciliation, automatic scheduling, capacity bands remain open.

CI 47908563018 on 04f5aee finalized: 1108 passed, 1 failed, 5 skipped (136.93s). The projected ordinary story materialization and excluded-reference rejection tests passed. Offline-pause assertion failed (failed instead of paused); setup seal()/ready() replaces l4 with acquisition fixture handler. Restored registered interpretation.worker_prepare in the pause test, retained all assertions and added error_code context; fix not yet verified. Docker/security/secret/engineering succeeded, format check failed as previously recorded. No claim of green PR-15. Latest isolated correction tests pending. No live calls.

CI 47909538942 on fded873: 1111 passed, 5 skipped, 91%; two Chromium scenarios passed in 12.04s. Migrations/Docker/security/secret/engineering succeeded, format two files. Historical isolated correction and offline dispatcher regression now pass. Next slice reconciles one affected memory with the same stable identity in the immutable editorial snapshot; L4 supplies revised summary, exact original and claim sets validated, preserves documentary/context photos, priority and constraints. Old ORM Memory and its historical claim links deliberately unchanged; editorial readers must use current snapshot. Old dependent requests and relations retired. Multiple affected memories and other dependent facts remain refused before model dispatch. Parameterized success/lost-original cases authored, CI pending. No new dependencies, baseline changes, live provider calls, merge or independent review.

PR-15 capacity slice: reopened actual v1.4 archive PR-15, spec/01,03,05 and contracts/templates.json, components.json, visual-lego/django-engineering skills. Original catalog has 10 templates, no explicit numeric word bands. Added deterministic role/type estimates based on compatible text slots, source catalog SHA-256 e66c706b11d77a34c20a17aabe5dd0d401f2f87a41b0b1fa6033a14ada8486f9, conservative provisional typography approximation documented in capacity.py. All registry text pairs represented, missing template support explicit, no geometry/template selection given to L5. S06 episode_title mapped to semantic title; exact quotes must not be shortened. Three tests authored; CI pending. Existing snapshots immutable; new acquisition captures include capacity data, carried forward by editorial projections. Prior cb847df CI coverage step succeeded, migration/Docker/security/secret/engineering succeeded, browser/runtime still pending at inspection; one exact Ruff format hunk corrected. No provider calls, dependencies, layout or merge. Auto scheduling and multi-memory reconciliation remain open.


PR-15 cb847df CI 47910499994 finalized: 1112 passed, 5 skipped in 151.65s, 91%; 2 Chromium cases passed in 14.10s, worker and Docker green; one Ruff format finding corrected by 5988cbd. Capacity slice authored, CI 47911309002 not yet verified. Automatic dispatch slice: normal new supplemental original on configured live profile queues L4 against exact saved snapshot, after-commit existing broker path, stable replay receipt incl job ID, current review reports job status separately. Offline remains explicit; expected semantic refusal preserves original without job; earlier pending originals block automatic re-dispatch to avoid duplicate/uncertain spend across revisions, manual review/retry required. Three integration tests simulate live scheduling policy using offline fixtures (no provider calls), CI pending. Multi-memory reconciliation and full acceptance still open. No new dependencies, no merge/main/GLM/VPS writes or independent review.


PR-15 CI 47911706277 on 4fe86e6: all six checks green; coverage suite 1118 passed, 5 skipped in 138.41s, 91%; two Chromium scenarios, runtime worker, migration/Docker/lint/security/secret/engineering succeeded. Reopened actual handoff PR-15/16, AGENTS, spec/02/03/05, l4.schema.json and Django/workflow skills. Added readiness boundary require_ready (owner, current closed revision, exact optional hash, recomputed source index/diagnostics and hash, no pending originals), original photo corpus manifest carried unchanged through projections, diagnostic on missing/unexpected photo IDs. Expanded correction to multiple memories already linked to same fact, within existing L4 maxItems=30, requiring all affected memories reconciled atomically and preserving old domain records; ambiguous source-only and other dependent facts remain explicit refusals. Five new parameter-expanded tests authored, CI pending. No new runtime dependency, no paid calls, no main/GLM/VPS writes or independent review. PR-16 not begun, no merge until final checks. Source readiness is not proof of literary quality or layout fit. Remaining blocker: full 200-photo snapshot stress and complex interdependent corrections require final scope review; actual model acceptance separate.


PR-15 CI 47912734190 on bb1a6ba finalized: 1123 passed, 5 skipped in 134.45s, 91%; 2 Chromium cases passed in 21.13s; PostgreSQL migration, runtime worker, Docker/security/secret/engineering succeeded. Ruff check passed, format one exact hunk in test_editorial_snapshot.py corrected. Reopened external v1.4 START_PROMPT/README/AGENTS, PR-15, spec/01–03/05/09 and workflow/Django/architecture skills. Added parameterized PostgreSQL structural case I for 20 and 200 synthetic uploaded images, seeded L1 accepted rows (not real L1 inference), actual L2/L3 queue + validated offline adapters with overlap and singleton, protected hero and structured originals, full corpus/index/hash, 199/200 missing accepted photo refusal, explicit independent singleton exclusion and historical snapshot retention, zero extra model calls for capture/projection. Two new cases authored, CI pending. No new dependencies, no live calls or main/GLM/VPS writes. Self-review only, independent review unavailable. PR-16 not begun. Remaining limitations: ambiguous interdependent facts explicitly refused, physical text fit and live semantic quality separate gates. AC13 full literary plan is PR-16, not claimed accepted by PR-15.


PR-16 STARTED on chatgpt/pr-16-literary-plan, stacked on PR-15 head d650db2 (PR-15 CI 47913611799 still running at branch creation; merge blocked pending green CI). Actual v1.4 PR-16 card, l5_plan schema/prompt, spec/01/03/09, AGENTS, workflow/Django and eval cases PE-13–15 read. First implementation: immutable LiteraryPlan model and migration, existing l5_plan queue/gateway registration, exact source hash and full manifest, null motif/voice/title/ordered units, approved visual refs, protected hero and story coverage, role/band checks, explicit candidate exclusions, forbidden layout fields via frozen schema, stable canonical unit IDs, owner/current source read, offline fixture tests and stale CAS. Full context only, fail closed when size exceeds bound; bounded compact/chunk handling, deeper scope/uncertainty cases and complete acceptance remain. No claims of actual literary quality, no live calls, no changes to PR-15 or main/GLM/VPS. New CI pending; independent reviewer unavailable.

PR-15 MERGED: PR #32 squash 9b2887e74a44f26992a675f8426a8775f04970db on chatgpt/mvp. Final CI 47913611799: 6/6 green, 1125 passed, 5 skipped in 136.18s, coverage 91%; two Chromium tests passed in 12.24s, scale 20/200 included. Offline integration only, self-review; external live gates remain blocked. PR-16 #33 opened and automatically retargeted to chatgpt/mvp on merge. Verified exact PR-15 head/squash tree identity; reparented only own PR-16 branch using expected-head lease so diff contains only PR-16. First implementation authored, CI pending.


PR-16 CI 47914927032 on 25117f5: 1135 passed, 5 skipped in 118.56s, 91%; 2 Chromium tests passed, migrations/runtime/Docker/security/secret/engineering succeeded. Ruff check passed, one exact format hunk corrected. Reopened v1.4 PR-16 and spec/03: complete corpus via compact manifest plus original material, no silent truncation. Added lossless compact-v1 encoding with explicit shared columns, unchanged raw answers/IDs/semantic fields, complete source manifest and component capabilities. Deterministic route-bound choice of full or compact input, encoding sealed in job payload/input digest; oversized input rejected before enqueue or paid call. Protected original coverage no longer treats a different original in same memory as sufficient unless text cites memory. Four new cases authored (compact actual fixture job, overflow, synthetic 200-photo encoding, unknown future field round trip), CI pending. No new dependencies, prompt/schema changes, model routing, live calls or independent review. Compact input is not a guarantee of fitting every real 200-photo corpus; if both complete encodings exceed route bound, explicit refusal; live context/semantic quality still unverified. PR-17 not begun yet.


PR-17 started on separate chatgpt/pr-17-literary-writing branch stacked on PR-16 head 2051d89; PR-16 CI 47926486941 still in progress at branch creation. Reopened exact handoff PR-17/spec/03 and frozen l5_write schema/prompt. First implementation: per-text-bearing-unit writer, full global plan/neighbor intents/current relevant original evidence, exact spec membership, source and visual scope, quote checker, upper word bands (shorter truthful allowed), protected text coverage, existing T catalog components, immutable unit results/complete ordered manuscript and owner-scoped preview service. Visual-only units use no model. Existing gateway repair remains sole repair path, no new semantic stage. Nine parameter-expanded offline fixture cases authored, CI pending. No API preview route yet; no live literary quality claim, no paid calls, no independent review, no changes to main/GLM/VPS. PR-18 review and renderer out of scope.

PR-16 MERGED: PR #33 squash d62cb4285c15e9ae2da1e9360372416f65a42baf on chatgpt/mvp. Final CI 47926486941: 6/6 green, 1139 passed, 5 skipped in 142.21s, coverage 91%; compact fixture and 200-photo round-trip passed. Offline integration only, self-review; external live gates remain blocked. PR-17 #34 opened and automatically retargeted to chatgpt/mvp on merge. Verified exact PR-16 head/squash tree identity; reparented only own PR-17 branch with expected-head lease. First PR-17 CI pending.
