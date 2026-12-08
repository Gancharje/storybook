# Progress

## Handoff version and repository

- Handoff version: v1.4 ZCode (`TravelBook_MVP_Handoff_v1.4_ZCode.zip`; 129 of 129 checksums verified against `docs/handoff-baseline.sha256`; the package lives outside the repository).
- Repo, branch: `Gancharje/storybook` (public), default branch `main` at `e9f2f91` (PR-00 … PR-04 are merged). The Lead integrates on `main`; the lanes work on the branches listed under "Running lanes".
- GitHub repo URL: https://github.com/Gancharje/storybook. Merge policy squash only; `main` is protected by a ruleset; six required checks (`engineering-kit`, `secret-scan`, `lint`, `security`, `test`, `docker`).
- Working mode since 2026-12-06, on the owner's instruction: five parallel contract-first lanes, one working copy, branch and test database each; the Lead integrates, reviews, runs CI and merges. The 37 pull requests, their scope and their order of merging are unchanged.

## Environment and run commands (no secrets)

Windows x64, Python 3.12.16, uv 0.13.8, PostgreSQL 16.16; no local Docker, make or Redis — CI is the authority (ADR-0013). Setup: `uv sync --locked`; `python tools/make_env.py` (untracked `.env`, private storage directory); `python tools/fetch_fonts.py`; `python tools/pg_cluster.py init` (private cluster on `127.0.0.1:5433`). Run: `python manage.py migrate`, then `python manage.py runserver` → `/`, `/trips/`, `/healthz`, `/readyz`. Checks: `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, `python tools/check_licenses.py`, `python tools/check_pins.py`, `python -I tools/check_engineering_kit.py .`, `python -m bandit --severity-level medium --recursive travelbook tools --config pyproject.toml`. Full inventory: `docs/inventory.md`.

## Current PR

PR-05 — Durable jobs, revision and retry primitives, lane A, on `tb/pr-05-durable-jobs` (from `main` at `e9f2f91`): running. Next in the order of the index: PR-06, PR-07; the modules PR-08, PR-16, PR-17, PR-19 and PR-35 are written ahead of their turn (below) and are merged when the pull requests before them are merged.

## Completed PRs with evidence

| PR | Squash on `main` | Pull request | CI |
|---|---|---|---|
| PR-00 Inventory and implementation lock | `ce3b1e5` | https://github.com/Gancharje/storybook/pull/1 | run 47566293762 green |
| PR-01 Bootstrap Django and local environment | `25f9b05` | https://github.com/Gancharje/storybook/pull/2 | run 47606586479 green on the final head `408601e`; `main` run 47606798515 green |
| PR-02 Accounts and private project storage | `f455252` | https://github.com/Gancharje/storybook/pull/3 | run 47635063971 green on the final head `d9cf1d2`; `main` run 47635284368 green |
| PR-03 Typed contracts and evidence store | `b4a8619` | https://github.com/Gancharje/storybook/pull/4 | run 47652340446 green on the final head `b6434fd` (864 passed, 3 skipped); `main` run 47652592384 green |
| Fix after the reviews of PR-03: a request made by the host has no local ID | `19fddaf` | https://github.com/Gancharje/storybook/pull/5 | run 47658068857 green on the final head `8c4b377`; `main` run 47658686245: `test` failed once, on a start-up race in `tests/tools/test_pg_cluster.py`, fixed by https://github.com/Gancharje/storybook/pull/10 |
| Fix: a start-up race in a test of the local helper; progress records | `9b54f37` | https://github.com/Gancharje/storybook/pull/10 | run 47661625365 green (six checks) |
| PR-04 Upload and photo normalization | `e9f2f91` | https://github.com/Gancharje/storybook/pull/12 | run 47667526382 green on the final head `9359812` (six checks); `main` run 47668089689 green; the first run, 47662716929, failed on two tests that held only on a development machine (the port of the private cluster, the bytes of a PNG) |

PR-04 in full, on its final state: one independent review (verdict merge; no high, one medium and four low, each fixed with a regression test or by the change it names); 955 targeted tests on the development machine (below); the full suite in CI; ADR-0033.

PR-03 in full, on its final state: one independent review (4 medium and 7 low findings, each fixed with a regression test); CI run 47652340446 — 864 passed, 3 skipped, six checks green; ruff, licences, pins, Bandit and pip-audit clean; evidence `docs/evidence/pr-03/README.md`. The fix had one independent review as well (no high or medium finding; two low findings recorded for later: the `source_refs` of a request are 1–200 without duplicates, and decoration types for requests the host makes). PR-02: `docs/evidence/pr-02/README.md` (630 passed, 10 skipped, coverage 96 %); PR-00 and PR-01: `docs/evidence/pr-00/README.md`, `docs/evidence/pr-01/README.md`.

## Pending/blocked PRs — implemented, waiting for integration

Each module is written against the agreed contracts, committed on its branch and green in the full suite of CI (draft pull request). None of them is integrated: what each one waits for is named.

| Module | Branch, draft pull request | State | Waits for |
|---|---|---|---|
| PR-08 L1 real visual analysis pipeline | `tb/pr-08-l1-analysis` at `68d1594`, https://github.com/Gancharje/storybook/pull/7 | implemented; 178 targeted tests; full suite in CI green (run 47657330035) | the jobs runner (PR-05), the gateway with its budget (PR-07), `trips.services.assets_ready` of PR-04, then review and merge after PR-07 |
| PR-16 L5 global literary plan | `tb/pr-16-literary-plan` at `85da162` (rebased onto `main`; a replaced plan no longer keeps its trip from being deleted), https://github.com/Gancharje/storybook/pull/8 | implemented; 388 targeted tests after the rebase | real records of L1–L4 and of the interview; review and merge after PR-15 |
| PR-17 L5 literary writing and text components | `tb/pr-17-literary-writing` at `94bbe19` (stacked on PR-16), https://github.com/Gancharje/storybook/pull/15 | implemented; 806 targeted tests; the full suite runs in CI on the draft | the snapshot (PR-15), the gateway (PR-06), the job runner (PR-05); review and merge after PR-15 |
| PR-19 Component registry and lifecycle | `tb/pr-19-component-lifecycle` at `a963ba6`, https://github.com/Gancharje/storybook/pull/9 | implemented; 415 targeted tests; full suite in CI green (run 47657362933) | review and merge after PR-15; the `svg` storage suffix and the text components (PR-21, PR-24) for I04 and I09 |
| PR-10 L3 funnel contracts and planner | `tb/pr-10-l3-planner` at the head named in `docs/evidence/pr-10/README.md` (fifth review: no behavioural defect, eight lows; its rulings P1–P8 applied in the sixth round; https://github.com/Gancharje/storybook/pull/27; CI green on the reviewed head `94892b8`, run 48249660314 — the final head, the records commit, is pushed by the Lead for its run), `docs/evidence/pr-10/README.md` | implemented; 453 targeted tests of the eleven named files, 1 skipped, measured on this round's tree before the records commit; the plan lives in `interview` (`QuestionVariant`, tables `interview_*`, migrations `0001_plan_funnels`…`0004_plan_replacement`) | the jobs runner (PR-05), the gateway with its budget and repair (PR-06), review and merge after PR-09 |
| PR-35 Production deployment configuration (independent part) | `tb/pr-35-deployment-config` at `d69d07b`, https://github.com/Gancharje/storybook/pull/6 | implemented; 48 targeted tests; all seven checks green, the production smoke job included (run 47666020664: first release, probes over TLS, backup, a changed backup refused, the restore that undoes a change, a restart without loss, a second release, the rollback, the watchdog) | the decisions of the owner below; merge after PR-34 |

Known and not done in PR-10: the handler `l3` is registered by `interview.apps` only when the runner (PR-05) and the gateway (PR-06) are integrated; `job.payload` carries `spent_steps` and `selected_heroes` only when PR-11 supplies them at a replan; the compaction budget `L3_INPUT_BYTES`, its framing and the rung measures are re-tuned at integration with the model's verified context (ADR-0039); the live quality of the L3 prompt is not run (offline module only, the live gate is G1). Known and not done in these modules: the host-made photo request (V01) and the readiness of the assets in PR-08; the record of omissions with reasons in a plan is not enforced (the contract has `exclusions`, the handoff example leaves it empty) in PR-16; `reachability_report` returns `evaluated: false` until PR-21 in PR-19; the deployment has no global cap setting yet, `config/` is not in the image and the deployment check of the `docker` job is informational — all in the integration pull requests of the modules concerned. Known and not done in PR-04: the pages are in English only so far (the spec asks for RU/EN; the interview page is written in both languages in PR-12, the other pages follow before PR-31); the decisions of PR-04 are ADR-0033.

A module of a lane is listed here as soon as it is committed on its branch, and moves to "Completed PRs with evidence" only when its pull request is merged. Order of merging follows the handoff's PR index: PR-03 → PR-04 → PR-05 → PR-06 → PR-07 → PR-08 → … PR-36. The dependencies of every pull request, sorted into what is needed to write it, to integrate it, to merge it and what is external: `docs/dependencies.md`.

## Running lanes (subagents)

Five lanes work at the same time; each has its own working copy, branch, test database and list of files it owns.

| Lane | Assignment now | Working copy, branch | Delivered before |
|---|---|---|---|
| A Core & Infrastructure | PR-05 Durable jobs, revision and retry primitives | `lanes/A2`, `tb/pr-05-durable-jobs` | PR-04 (merged) |
| B Knowledge & Interview | PR-10 L3 funnels and planner (module done, below); next PR-11 | `lanes/B2`, `tb/pr-10-l3-planner` | PR-08, PR-09 (modules) |
| C Editorial Intelligence | PR-18 L5 review, bounded revision, the generate flow | `lanes/C2`, `tb/pr-18-manuscript-review` | PR-16, PR-17 (modules) |
| D Visual LEGO & Publishing | PR-20 Photo production (real Runware path) | `lanes/D`, `tb/pr-20-artifact-production` | PR-19 (module) |
| E UX, QA & Deployment | PR-12 Interview web interface (against the service contract that PR-11 implements) | `lanes/E`, `tb/pr-12-interview-interface` | PR-35 (configuration) |

Queue of each lane after its current assignment (rebalanced on 2026-12-06, because the chain of lane D was the longest; the scope and the order of merging of the 37 pull requests are unchanged): A — PR-06, 07; B — PR-10, 11, 13, 14, 15; C — PR-23, 24, 25; D — PR-21, 22, 26, 27, 28; E — PR-29 … PR-36.

## External blockers (owner side)

- Live Runware calls need the key in an environment outside the repository (first live gate: PR-07). Nothing live has been run.
- G2, the real trip, needs the owner's real photographs (before PR-33).
- Deployment needs the server password replaced by a deploy key and a host name for HTTPS (PR-35/36). The configuration of PR-35 (compose file, proxy, release, rollback, backup and restore scripts, timers) is written; before the first real release the owner decides: the visibility of the image package on ghcr.io, the host name, a backup target outside the server, the protection of the `release` environment on GitHub.
- Decisions requested from the owner: `docs/inventory.md`, section 11.

## API models verified, limits, spend (no secrets)

None verified live. Documentation checked 2026-12-05: `google:gemma@4-31b`, `deepseek:v4@flash`, `runware:400@4`, `alibaba:qwen-image@2.1-turbo` match the handoff snapshot (`docs/inventory.md`, section 5). Spend $0.00.

## Test results

- `main` at `19fddaf`: `python -m pytest tests/test_core_refs.py tests/test_contracts.py tests/test_knowledge.py tests/test_architecture.py` → 275 passed (35 + 123 + 70 + 48); full suite in CI, run 47658068857 on the same tree — six checks green; ruff clean; gitleaks on every staged change: no leaks.
- PR-04 on `main` (`9b54f37`) plus its change: after the review and two test fixes, the eighteen files of trips, upload, pages, API, architecture, migrations, storage, references, contracts, core, settings, health and knowledge → 955 passed, 6 skipped in 65.9 s; before it, `python -m pytest tests/test_assets_images.py tests/test_assets_services.py tests/test_upload_api.py tests/test_upload_page.py tests/test_knowledge.py tests/test_accounts.py tests/test_accounts_gate.py tests/test_celery.py -q` → 464 passed in 74.4 s and the twelve other files → 539 passed, 6 skipped in 39.0 s; `ruff check` and `ruff format --check` clean; `makemigrations --check --dry-run` → no changes. The two tests of `tests/test_knowledge.py` that failed on the old base pass on `main` (PR #5). In a real browser against the test server: five files sent one per request gave three added and two refused with their reasons, the count read "3 of 200", a rotated photo stood upright at 213 × 320, three lost connections were sent again under one `Idempotency-Key` and the photo was added once, a removal left "4 of 200" after reload.
- Lanes, as each reported (targeted tests on the development machine; the full suite of each module ran in CI on its draft pull request): PR-08 — 178 tests green; PR-16 — 147; PR-19 — 415 after its rebase; PR-35 — 44. Each lane runs them against its own test database. The reports of the modules now being written are recorded here when they arrive.
- PR-10 on `tb/pr-10-l3-planner` (lane B2), module only, offline: the eleven named test files through the lane wrapper (`bash lanes/t.sh B2 tests/test_l3_plan.py … tests/test_settings.py`) → 453 passed, 1 skipped (the sixth round's tree, before its records commit); full suite: not run locally, for CI (the six CI jobs run on the merge; the machine no longer runs full suites — rule of 2026-12-08 22:10); `ruff check` and `ruff format --check` clean; `makemigrations --check --dry-run` → no changes; the kit checks pass. Exit codes recorded in `docs/evidence/pr-10/README.md`.
- PR-11 (interview session, lane B3, fix round after the first independent review) on `tb/pr-11-interview-session`, round commits `a56d5ad`…`dc83b99` on top of `8c58134` (the records commit follows): the review's commands on the final state, from the working copy — `bash lanes/t.sh B3 tests/test_interview_records.py tests/test_interview_session.py tests/test_interview_stop.py tests/test_interview_transitions.py tests/test_interview_effects.py tests/test_interview_budget.py tests/test_interview_contract.py tests/test_migrations.py tests/test_architecture.py -q` → 234 passed in 183.5s, exit 0 (161 before the round); `bash lanes/t.sh B3 tests/test_l3_interview.py tests/test_knowledge.py tests/test_assets_services.py -q` → 249 passed in 121.6s, exit 0; the full suite once under the shared lock → 2 failed, 1983 passed, 10 skipped in 966.1s, exit 1 — one failure environmental (the subprocess test of `test_settings.py` passes alone, 7 passed), one fixed in the round (the census of the registered kinds in `test_core_refs.py`, 35 passed alone); `python -m ruff check .`, `python -m ruff format --check .`, `python manage.py makemigrations --check --dry-run`, `python -I tools/test_check_engineering_kit.py`, `python -I tools/check_engineering_kit.py .` — all exit 0. Six medium and twelve low findings of the review, each fixed or recorded (ADR-0040 items 13–14); three migrations added (0004 the `none` status, 0005 the key of the project, 0006 `context_ref`); evidence `docs/evidence/pr-11/README.md`.
- PR-11, third round after the second independent review (2026-12-08), round commits `a690271`…`4eff97a` plus the records commit: W1–W7 of the review fixed (ADR-0040 item 15) — the scope rule admits what lies inside the funnel and the refusal names its cause; options of a `photo` variant cannot be chosen (N11); one kind in one answer, the second named; a replay's `next` served under the revision in force; `funnels_started` starts over with the plan in force, the cap decided by one function and tested against a real plan over it; one photo in one answer by constraint (migration 0007) and a resume whose walk has nothing left to show refused; migration 0005 and `start_funnel`'s two answers recorded. The named test files on the final state: the review's nine files → 248 passed in 168.8s, exit 0 (234 before the round); the two files ruff re-sorted after → 44 passed, exit 0. `python -m ruff check .`, `python -m ruff format --check .`, `python manage.py makemigrations --check --dry-run`, the two engineering-kit checks — all exit 0. Full suite: not run locally, for CI. Evidence `docs/evidence/pr-11/README.md`, section 5.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment: it reported an incomplete scan before every commit; its full audit has not been run.

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0040. New since PR-02: references resolved by their owners, contracts and prompts imported and hash-checked, evidence written once, and the interfaces of the parallel lanes (0032). PR-11 (ADR-0040): the interview session, what is shown and what an answer makes — one text rule for a cue and a story, a question version of 53 bits, the idempotency key of the project, a prompt that waits served under the revision in force, the scope rule over the subject of a draft, the context-only frame marked and never a hero, the cap of funnels answered readably; its items 13–14 hold the decisions of the fix round of 2026-12-08 and what the integration owes (write-once plan rows, the phase and budget checks of `resume`, the one-record idempotency). Fixed by the Lead for the contract-first work, without an ADR: the service contract of the interview (`interaction`, `answer`, `story`, `stop`, `resume`, `state`), which PR-12 shows and PR-11 implements; the handler protocol of jobs (`travelbook/jobs/interface.py`) and the completer of the gateway (`travelbook/gateway/interface.py`). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015. PR-10 (ADR-0039): the plan of the interview is the `interview` app's (`QuestionVariant`, tables `interview_*`, migrations `interview/0001_plan_funnels`, `0002_plan_tables_written_once`, `0003_plan_compaction` and `0004_plan_replacement`); one call per plan with the rungs of compaction within `L3_INPUT_BYTES`; a plan that is out of force is replaced, never reused (ADR-0039 items 5 and 6); the memories a plan stands on rule its force, and the subject of a claim draft is judged by one `planning.subject_in_scope` on both sides (the plan here, the session of PR-11 there). PR-04 (ADR-0033): a photo is decoded inside the request until PR-05 gives a durable job; one revision per request that adds or removes; at most 10 files per request (a constant of the lane, not of the spec); the byte quota is the setting `MAX_PROJECT_BYTES` and is not in the snapshot of a revision; the idempotency record is `trips.ApiRequest`; over HTTP a file name with a path is kept under its base name (Django strips the path; the service refuses one), not refused.

## Next precise action

1. PR-05 (lane A): on its report — one independent review, CI on the final head including the Compose step, squash merge; PR-06 starts from the job model of PR-05.
2. Lanes B, D, E report PR-09, PR-20, PR-12 and lane C PR-18: rebase, targeted tests, draft pull request, next assignment each; every module is merged only in the order of the index, with an independent review before its merge.
3. The deployment module (draft PR #6) is green, smoke job included; it waits for its turn and the decisions of the owner.

## Runware budget ledger

Authorized total $5.00 / settled actual $0.00 / estimated $0.00 / unknown $0.00 / reserved $0.00 / remaining $5.00. Per stage remaining: PR-07 $0.25, PR-22 $0.50, PR-32 $1.50, PR-33 $2.00, fix reserve $0.75. Reference: `docs/budget-ledger.json` (no raw prompts, photos or keys). The ledger is never reset between PRs or sessions.

## Model capability proof

Exact AIR IDs from the handoff snapshot; price snapshot dated 2026-12-05 (official documentation, not account verification); structured output and vision support documented but unmeasured; retention: Gemma and FLUX list Zero Data Retention as available, DeepSeek states zero retention, the Qwen image route has no statement (consent needed); all models are candidates in default roles, none promoted, none verified live.

## Art task recovery

No task submitted yet; pending task UUIDs will be stored privately, with no resubmission on an uncertain outcome.

## G6 deployment

Target host supplied by the owner (not published); deployment commit SHA none; health/ready not run on a server; HTTPS not set up; smoke artifacts none; backup/restore test not run on a server; rollback written (PR-35, `deploy/rollback.sh`), not yet proven in CI; access policy planned: public landing, invite-only registration and paid processing (spec/08); hosting already purchased by the owner, no new spend; status BLOCKED until PR-35/36 and the decisions under "External blockers".

## Photo intake scope

1–200 photos, full L1 coverage (owner decision v1.3); bulk intake and automatic preselection deferred.
