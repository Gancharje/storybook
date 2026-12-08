# Progress

## Handoff version and repository

- Handoff version: v1.4 ZCode (`TravelBook_MVP_Handoff_v1.4_ZCode.zip`; 129 of 129 checksums verified against `docs/handoff-baseline.sha256`; the package lives outside the repository).
- Repo, branch: `Gancharje/storybook` (public), default branch `main` at `3a474a8` (PR-00 … PR-05 are merged). The Lead integrates on `main`; the lanes work on the branches listed under "Running lanes".
- GitHub repo URL: https://github.com/Gancharje/storybook. Merge policy squash only; `main` is protected by a ruleset; six required checks (`engineering-kit`, `secret-scan`, `lint`, `security`, `test`, `docker`).
- Working mode since 2026-12-06, on the owner's instruction: parallel contract-first lanes, one working copy, branch and test database each; the Lead integrates, runs CI and merges. Since 2026-12-07, on the owner's instruction, every pull request is implemented and corrected on the fast model (`backend-engineer-flash`: a local agent definition outside git, GLM-5.3-Flash) and every independent review runs on the stronger model (GLM-5.4); a review and a fix round alternate until the reviewer is satisfied. The scope, the acceptance criteria, the independent review and the order of merging of the 37 pull requests are unchanged. On 2026-12-06 at about 21:04 and again on 2026-12-07 at about 02:10 the usage limit of the account (tokens per five hours) stopped the agents at work — fourteen the second time; what was committed stood, what was not stood in the lanes, and every agent was resumed on 2026-12-08 at about 13:10. Agents commit each finished step at once, so that a stop loses nothing.

## Environment and run commands (no secrets)

Windows x64, Python 3.12.16, uv 0.13.8, PostgreSQL 16.16; no local Docker, make or Redis — CI is the authority (ADR-0013). Setup: `uv sync --locked`; `python tools/make_env.py` (untracked `.env`, private storage directory); `python tools/fetch_fonts.py`; `python tools/pg_cluster.py init` (private cluster on `127.0.0.1:5433`). After a reboot of the machine the cluster is stopped: `python tools/pg_cluster.py start`. Run: `python manage.py migrate`, then `python manage.py runserver` → `/`, `/trips/`, `/healthz`, `/readyz`. Checks: `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, `python tools/check_licenses.py`, `python tools/check_pins.py`, `python -I tools/check_engineering_kit.py .`, `python -m bandit --severity-level medium --recursive travelbook tools --config pyproject.toml`. A lane runs its tests with `bash lanes/t.sh <lane> <pytest args>` against its own database. Full inventory: `docs/inventory.md`.

## Current PR

PR-06 — the Runware gateway for text and vision — on `tb/pr-06-runware-gateway` at `9005a0c`: pull request https://github.com/Gancharje/storybook/pull/31, six checks green (run 47713617793), waiting for its independent review. PR-07 (the budget guard and the limiter) stands at `bcbea44` on top of it, its review under way. Next in the order of the index: PR-07, PR-08, PR-09, PR-10, PR-11, PR-12. The modules below are written ahead of their turn and are merged only in that order.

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
| PR-05 Durable jobs, revision and retry primitives | `3a474a8` | https://github.com/Gancharje/storybook/pull/29 | run 47709656802 green on the final head `89654d4` (six checks); the first run, 47694227984, green before the review |
| CI: the test job fetches the pinned fonts | `bc1b624` | https://github.com/Gancharje/storybook/pull/30 | run on `main` green |

PR-05 in full, on its final state: one independent review; its findings fixed on the branch, each with a regression test — among them a failed job of a revision the trip left that was run again, a claim that was not one statement, a caller ended by a deadlock between the two roads of `enqueue`, a job of another trip that locked that trip, a blank code of a handler that could violate a constraint, a reconciler message that expired behind a backlog, the smoke handler registered in production, `JOBS_EAGER` readable in production, and a resume that dropped the moment a job was scheduled for. The Compose step of the CI proves beat, the heartbeat and a warm shutdown. ADR-0034.

PR-04 in full, on its final state: one independent review (verdict merge; no high, one medium and four low, each fixed with a regression test or by the change it names); 955 targeted tests on the development machine; the full suite in CI; ADR-0033.

PR-03 in full, on its final state: one independent review (4 medium and 7 low findings, each fixed with a regression test); CI run 47652340446 — 864 passed, 3 skipped, six checks green; ruff, licences, pins, Bandit and pip-audit clean; evidence `docs/evidence/pr-03/README.md`. The fix had one independent review as well (no high or medium finding; two low findings recorded for later: the `source_refs` of a request are 1–200 without duplicates, and decoration types for requests the host makes). PR-02: `docs/evidence/pr-02/README.md` (630 passed, 10 skipped, coverage 96 %); PR-00 and PR-01: `docs/evidence/pr-00/README.md`, `docs/evidence/pr-01/README.md`.

## Pending/blocked PRs — implemented, waiting for integration or for their review

Each module is written against the agreed contracts and committed on its branch. None of them is integrated: what each one waits for is named. A module moves to "Completed PRs with evidence" only when its pull request is merged.

| Module | Branch, pull request | State | Waits for |
|---|---|---|---|
| PR-07 Budget ledger, guard and limiter | `tb/pr-07-budget-telemetry` at `bcbea44` (on PR-06's `9005a0c`) | implemented; 587 targeted tests on the development machine; under review | PR-06; then its pull request, CI and merge |
| PR-08 L1 real visual analysis pipeline | `tb/pr-08-l1-analysis` at `58f7fe0`, https://github.com/Gancharje/storybook/pull/7 | implemented; 879 targeted tests; reviewed once (no high; five medium: the validator must equal what the store accepts, the paid call must be checked to run outside a transaction, a new analysis must supersede the earlier one, the real asset path must be tested, the records); the fix round runs on the fast model | PR-07; a second review after the fix round |
| PR-09 L2 thematic grouping | `tb/pr-09-l2-grouping` at `94967a0` (stacked on PR-08), https://github.com/Gancharje/storybook/pull/22 | implemented; 1064 passed, 1 skipped in the targeted files; reviewed once (no high; five medium: the context budget must count the system message and an output reserve, tests of a removed photo and of a real upload, the records, a revision check before every paid call, a cut output must not be retried); the fix round runs on the fast model | PR-08; a second review |
| PR-10 L3 funnel contracts and planner | `tb/pr-10-l3-planner` at `2f5b606` (stacked on PR-09), https://github.com/Gancharje/storybook/pull/27 | implemented; reviewed once (no high; three medium: `max_initial_funnels` was never applied, the trip context cost no step, a plan with no funnel was accepted; a scale test at 200 photos is owed); the fix round runs on the fast model | PR-09; a second review |
| PR-11 Interview session | `tb/pr-11-interview-session` at `71e0021` and one uncommitted change (`answered_at`) | implemented against the service contract; 217 targeted tests at that state; being finished on the fast model (regression, records) | PR-10; then its review |
| PR-12 Interview web interface | `tb/pr-12-interview-interface` at `6f54eea`, https://github.com/Gancharje/storybook/pull/21 | implemented against the service contract; 220 passed, 1 skipped; six checks green in CI; the pages are in English and Russian | PR-11; at integration: the barriers of the real session are 409s that the page must show as a waiting state, the stub `interview/services.py` of the branch gives way to the real one, and the tests that follow the stand-in are corrected |
| PR-16 L5 global literary plan | `tb/pr-16-literary-plan` at `85da162`, https://github.com/Gancharje/storybook/pull/8 | implemented; 388 targeted tests; under review | real records of L1–L4 and of the interview; merge after PR-15 |
| PR-17 L5 literary writing and text components | `tb/pr-17-literary-writing` at `94bbe19` (stacked on PR-16), https://github.com/Gancharje/storybook/pull/15 | implemented; 806 targeted tests; under review | PR-16; merge after PR-16 |
| PR-18 Manuscript review and the generate flow | `tb/pr-18-manuscript-review` at `ce3546c` (stacked on PR-17); no pull request yet | implemented; 140 targeted tests; full suite in CI green (run 47707180490); under review | PR-17; open question for the Lead: whether a critical issue found by the model alone blocks the text |
| PR-19 Component registry and lifecycle | `tb/pr-19-component-lifecycle` at `a963ba6`, https://github.com/Gancharje/storybook/pull/9 | implemented; 415 targeted tests; under review | merge after PR-15; at the rebase its own copy of the host-request fix gives way to `19fddaf` |
| PR-20 Artifact production | `tb/pr-20-artifact-production` at `c3d78aa` (stacked on PR-19) | implemented; 522 targeted tests; full suite in CI green (run 47707881245); under review | PR-19 |
| PR-21 Information graphics and decor | `tb/pr-21-info-graphics` at `75d84c7` (stacked on PR-20) | implemented; reviewed once (no high; five medium: labels of the map over node boxes, zero and negative bars, overflow never detected, decor types skipping the contract, D05 not what the handoff names); the fix round runs on the fast model, three of its commits on the branch | PR-20; a second review |
| PR-22 Runware art provider | `tb/pr-22-art-provider` at `3005f08` (PR-07's head with PR-20 merged in) | being written on the fast model; no live call — the gate waits for the key | PR-07, PR-19, PR-20; its review |
| PR-23 Fixed template library | `tb/pr-23-template-library` at `1d8300f`; no pull request yet | implemented; 158 targeted tests; the findings of a first review are fixed (variants are subsets of slots, overlaps refused, every refusal code tested, validation at start-up); a second review runs | a pull request, CI and merge after PR-22 |
| PR-24 Template coverage: themes and collections | `tb/pr-24-topic-templates` at `c720eaf` (the fixed PR-23 `4250987` merged in at `1b1eb86`) | implemented; the first review is fixed (3 high, 8 medium, 8 low: the producer sets are derived from code and the rating slot is wired to the real graphics render, the hero fits are pinned with their worst-case cuts and the cover slots take only honest shapes, A08's no-header and A07's no-meta choices are whole layouts, distinctness is geometry with its mutation test, floors from the contracts per script, tests assert what their names say, the sheet test writes to tmp_path); ADR-0053; evidence in `docs/evidence/pr-24/`; 210 passed in the targeted files | its second review; at integration the photo producers of PR-20 fill the image slots the tables name as waiting |
| PR-25 Template coverage: stories and book pages | `tb/pr-25-template-coverage` at the head on base `d6201cf` (PR-24's records) | implemented on the fast model; S07 (continuation: `plain`, `with_quote`, `with_speech`, `with_character`), S08 (the two-page story spread: `context_photo`/`scene`), I02P (I04/I07/I09 in one 1:1 band), I03P (`palette`/`callout`/`process`), M01 (map; `no_map` carries the textual place names), D01P (artifact and photo; `photos_only`), P01-P05 (opening, closing, service, padding, the facing-page panorama P05 with the fold clear and one V07 across it as two same-subject halves); all 31 content types reach a slot, the eight D-types reported as template-owned for PR-26; every optional type gate and slot; an art-only choice always has a brother without art; 48 distinct usable layouts; the four-line title (ruling R1) proven measured in both scripts; the dev-only preview harness with the pinned fonts and the coverage report tool; no schema, loader or style-table change; ADR-0056; evidence in `docs/evidence/pr-25/` (sheets, previews in Cyrillic and Latin, `coverage-report.txt`); 354 passed in the six template test files, 170 in architecture+contracts; full suite not run locally, for CI (rule change of 2026-12-08 22:10) | its review; PR-26 (the decor pass) names the D01-D08 placements; PR-26/27 weigh what a role set cannot |
| PR-35 Production deployment configuration (independent part) | `tb/pr-35-deployment-config` at `d69d07b`, https://github.com/Gancharje/storybook/pull/6 | implemented; 48 targeted tests; all seven checks green, the production smoke job included (run 47666020664: first release, probes over TLS, backup, a changed backup refused, the restore that undoes a change, a restart without loss, a second release, the rollback, the watchdog) | the decisions of the owner below; merge after PR-34 |

Not started: PR-13, PR-14, PR-15 (after PR-11), PR-26 … PR-34, PR-36.

Known and not done in these modules: the registration of the handlers of L1, L2 and L3 at start-up, the payload of their jobs (the hash of their input) and what a blocked barrier becomes for the runner of PR-05 — all at integration; the record of omissions with reasons in a plan is not enforced in PR-16; `reachability_report` returns `evaluated: false` until PR-21 in PR-19; the unit of the items of I07 and I09 and the period of I04 and I09 are not fields of the contract (PR-21); the deployment has no global cap setting yet and the deployment check of the `docker` job is informational. Known and not done in PR-04: the pages are in English only so far (the spec asks for RU/EN; the interview page is written in both languages in PR-12, the other pages follow before PR-31); the decisions of PR-04 are ADR-0033.

Order of merging follows the handoff's PR index: PR-05 → PR-06 → PR-07 → PR-08 → … PR-36. The dependencies of every pull request: `docs/dependencies.md`.

## Running lanes (working copies under `lanes/`, one branch and one database each)

| Working copy | Branch | Assignment now |
|---|---|---|
| `lanes/E2` | `tb/pr-06-runware-gateway` | PR-06: pull request #31, under review |
| `lanes/E3` | `tb/pr-07-budget-telemetry` | PR-07: under review |
| `lanes/B8` | `tb/pr-08-l1-analysis` | PR-08: fix round after the review |
| `lanes/B` | `tb/pr-09-l2-grouping` | PR-09: fix round after the review |
| `lanes/B2` | `tb/pr-10-l3-planner` | PR-10: fix round after the review |
| `lanes/B3` | `tb/pr-11-interview-session` | PR-11: regression and records |
| `lanes/E` | `tb/pr-12-interview-interface` | PR-12: waits for PR-11 |
| `lanes/C16`, `lanes/C`, `lanes/C2` | `tb/pr-16-literary-plan`, `tb/pr-17-literary-writing`, `tb/pr-18-manuscript-review` | PR-16, PR-17, PR-18: under review |
| `lanes/D19`, `lanes/D` | `tb/pr-19-component-lifecycle`, `tb/pr-20-artifact-production` | PR-19, PR-20: under review |
| `lanes/U` | `tb/pr-21-info-graphics` | PR-21: fix round after the review |
| `lanes/V` | `tb/pr-22-art-provider` | PR-22: being written |
| `lanes/T` | `tb/pr-23-template-library` | PR-23: second review |
| `lanes/W` | `tb/pr-24-topic-templates` | PR-24: fix round done, waits for its second review |
| `lanes/W25` | `tb/pr-25-template-coverage` | PR-25: implemented, waits for its review |
| `lanes/R` | the branch of the records | `PROGRESS.md` and the decision records |
| `lanes/deploy` | `tb/pr-35-deployment-config` | PR-35: waits for its turn |

## External blockers (owner side)

- Live Runware calls need the key in an environment outside the repository (first live gate: PR-07, 0.25 USD). Nothing live has been run. The image gate of PR-22 also needs an operator-approved ceiling for the compute-billed model `runware:400@4`: the dated snapshot holds measurements, not a price, and the budget guard refuses an unpriced call.
- G2, the real trip, needs the owner's real photographs (before PR-33).
- Deployment needs the server password replaced by a deploy key and a host name for HTTPS (PR-35/36). Before the first real release the owner decides: the visibility of the image package on ghcr.io, the host name, a backup target outside the server, the protection of the `release` environment on GitHub.
- Decisions requested from the owner: `docs/inventory.md`, section 11.

## API models verified, limits, spend (no secrets)

None verified live. Documentation checked 2026-12-05: `google:gemma@4-31b`, `deepseek:v4@flash`, `runware:400@4`, `alibaba:qwen-image@2.1-turbo` match the handoff snapshot (`docs/inventory.md`, section 5). Spend $0.00.

## Test results

- `main` at `3a474a8`: the full suite in CI, run 47709656802 — six checks green.
- PR-06 on its lane at `9005a0c`: the full suite on the development machine → 1523 passed, 10 skipped, with errors only in `tests/tools/test_pg_cluster.py` (the private cluster of that tool did not answer in time on a heavily loaded machine; 44 of its tests pass when the file runs alone; in CI the file passes); in CI, run 47713617793 — six checks green.
- PR-07 on its lane: the gateway, budget, limiter, jobs, architecture and settings files → 587 passed, 1 skipped.
- PR-23 on its lane: 158 passed. PR-23 merged with PR-19, PR-20 and PR-21: 314 passed in the publishing, graphics, decor, artwork and architecture files.
- PR-24 on its lane, first round at `406f478`: the targeted publishing, graphics, decor, artwork and architecture files → 377 passed; the full suite on the development machine → 1261 passed, 10 skipped, 1 failed — `tests/test_settings.py::test_a_relative_path_is_taken_from_the_project_root`, environmental: the run had set `TRAVELBOOK_FONT_ROOT` to the workspace fonts while the test asserts the default at the repository root; it fails the same way at the base `e3b4088` with the same environment, and the lane has carried its own `.fonts` since.
- PR-24 on its lane, fix round at `c720eaf` (on the merged fixed PR-23): the targeted template files (`test_templates_library.py`, `test_templates_capacity.py`, `test_templates_topics.py`, `test_templates_contact_sheet.py`) → 210 passed, exit 0 (they started at 8 + 29 failures after the merge, before the adaptation); the full suite under the shared lock, once → 1816 passed, 10 skipped, 6 failed, 2 errors in 1471.9s. The failures are the wall-clock family of the jobs worker, none of them in the files of this PR (the targeted set passes on the same tree): `test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs` (named by the fix-round rules) and `test_jobs_smoke.py` failures/errors, run alone afterwards — the three jobs files alone fail the same two ways in 756.99s of real lease sleeps, and `tools/test_pg_cluster.py` passes alone; reported environmental, not changed.
- Lanes, as each reported (targeted tests on the development machine): PR-08 — 879 passed; PR-09 — 1064 passed, 1 skipped; PR-11 — 217 passed at `71e0021` with the `answered_at` change; PR-12 — 220 passed, 1 skipped; PR-16 — 388 after its rebase; PR-17 — 806 passed, 2 skipped; PR-18 — 140; PR-19 — 415 after its rebase; PR-20 — 522; PR-35 — 48.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment (Mimosa): it reported an incomplete scan before most commits, and its full audit has not been run. On 2026-12-07 its gate before a commit completed once and blocked a merge commit for five findings it rates high; none was bypassed. Four were tests reading the project's own SVG through `ET.fromstring` — replaced in PR-21 by a strict reader that refuses a document type and entity declarations. The fifth read a frozen dataclass named `Template`, built from a JSON document validated against a schema, as a template engine — the dataclass is named `PageTemplate` since (PR-23).

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0036 on `main` and on the lanes the records 0037 … 0053 of the parallel branches (0053 is PR-24's, the topic templates, written before ADR-0052 in the lane's file until the Lead reorders at the integration), plus 0056 on the PR-25 lane. New since PR-04: ADR-0034 — a job is one row and the database alone says what ran; ADR-0035 — one gate for every call to the model; ADR-0036 — the budget stands in front of every paid call. New in PR-24 (ADR-0053, reworded in its fix round): the pages around the ten golden templates; what the branch produces and what waits is derived from code; "the protected hero stays exact" with the per-slot fits and worst-case cuts; covers only where honest; distinctness is geometry; reachable by role set, the matcher is PR-25. New in PR-25 (ADR-0056): the story and book pages S07, S08, I02P, I03P, M01, D01P, P01-P05; coverage derived by the report tool (31 content types reach a slot, the eight D-types template-owned for PR-26); art-gating structural (an art-only choice always has a brother without art); the four-line title held by A08/P01 and proven measured in both scripts; the count reads every page of a spread and holds 48 distinct usable layouts, the empty padding choice excluded; the kinds of P03/P04 are approximations until the plan contract names service and padding; the preview harness draws sample words with the pinned fonts in both scripts and honest empty frames, and every proof is PR-28's to repeat. Fixed by the Lead for the contract-first work, without an ADR: the service contract of the interview (`interaction`, `answer`, `story`, `stop`, `resume`, `state`), which PR-12 shows and PR-11 implements; the handler protocol of jobs (`travelbook/jobs/interface.py`) and the completer of the gateway (`travelbook/gateway/interface.py`); the numbering of the decision records across the parallel lanes (0037 L1, 0038 L2, 0039 L3, 0040 the interview session, 0050 the graphics, 0051 the art provider, 0053 the topic templates, 0056 the story and book pages); the meaning of a variant of a template (a subset of its slots, closed under its targets, every slot in at least one variant, spread and side checked against the page count); an explicit preference for a favorite is a request whose producer is L3 (PR-21, to be recorded by that PR). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015. PR-04 (ADR-0033): a photo is decoded inside the request until a durable job takes it (PR-05: the normalization of a photo is still done in the request; the jobs of the layers are registered from PR-08 on); one revision per request that adds or removes; at most 10 files per request (a constant of the lane, not of the spec); the byte quota is the setting `MAX_PROJECT_BYTES`; the idempotency record is `trips.ApiRequest`.

## Next precise action

1. PR-06: on its review — the fixes on the fast model, CI on the final head, squash merge of #31. PR-07: its pull request onto the new `main`, its review, CI, merge.
2. The fix rounds of PR-08, PR-09, PR-10 and PR-21 end; each gets its second review; PR-11 is finished and reviewed. Then, in the order of the index: PR-08 → PR-09 → PR-10 → PR-11 → PR-12 → PR-13 → PR-14 → PR-15 → PR-16 …
3. PR-22 and PR-24 report; each is reviewed. PR-23 gets its pull request. The deployment module (draft PR #6) waits for its turn and the decisions of the owner.

## Runware budget ledger

Authorized total $5.00 / settled actual $0.00 / estimated $0.00 / unknown $0.00 / reserved $0.00 / remaining $5.00. Per stage remaining: PR-07 $0.25, PR-22 $0.50, PR-32 $1.50, PR-33 $2.00, fix reserve $0.75. Reference: `docs/budget-ledger.json` (no raw prompts, photos or keys). The ledger is never reset between PRs or sessions.

## Model capability proof

Exact AIR IDs from the handoff snapshot; price snapshot dated 2026-12-05 (official documentation, not account verification; the snapshot is imported byte for byte at `config/runware_models.json` since PR-06); structured output and vision support documented but unmeasured; retention: Gemma and FLUX list Zero Data Retention as available, DeepSeek states zero retention, the Qwen image route has no statement (consent needed); all models are candidates in default roles, none promoted, none verified live.

## Art task recovery

No task submitted yet; pending task UUIDs will be stored privately, with no resubmission on an uncertain outcome.

## G6 deployment

Target host supplied by the owner (not published); deployment commit SHA none; health/ready not run on a server; HTTPS not set up; smoke artifacts none; backup/restore test not run on a server; rollback written (PR-35, `deploy/rollback.sh`) and proven in the smoke job of the CI, not yet on a server; access policy planned: public landing, invite-only registration and paid processing (spec/08); hosting already purchased by the owner, no new spend; status BLOCKED until PR-35/36 and the decisions under "External blockers".

## Photo intake scope

1–200 photos, full L1 coverage (owner decision v1.3); bulk intake and automatic preselection deferred.

- PR-25 on its lane, at the head on base `d6201cf`: the six template test files (`test_templates_library.py`, `test_templates_capacity.py`, `test_templates_topics.py`, `test_templates_book_pages.py`, `test_templates_contact_sheet.py`, `test_templates_reference_render.py`) via `bash lanes/t.sh W25 <files> -q` → 354 passed, exit 0; the adjacent regression files `test_architecture.py` + `test_contracts.py` → 170 passed, exit 0; `python -m ruff check .` → exit 0; `python -m ruff format --check .` → exit 0 (236 files); `DATABASE_URL=…lane_w25 python manage.py makemigrations --check --dry-run` → "No changes detected", exit 0; `python -I tools/test_check_engineering_kit.py` → 35 tests OK, exit 0; `python -I tools/check_engineering_kit.py .` → PASS (with the PNGs and the coverage report of `docs/evidence/pr-25/` present). Full suite: not run locally, for CI (the rule change of 2026-12-08 22:10; a full-suite run started before the amendment was stopped by the lane itself and its partial output is not counted).
