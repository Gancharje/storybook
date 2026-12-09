# Progress

## Handoff version and repository

- Handoff version: v1.4 ZCode (`TravelBook_MVP_Handoff_v1.4_ZCode.zip`; 129 of 129 checksums verified against `docs/handoff-baseline.sha256`; the package lives outside the repository).
- Repo, branch: `Gancharje/storybook` (public), default branch `main` at `98e22a0` (PR-00 … PR-06 are merged: seven of the thirty-seven). The Lead integrates on `main`; the lanes work on the branches listed under "Running lanes".
- GitHub repo URL: https://github.com/Gancharje/storybook. Merge policy squash only; `main` is protected by a ruleset; six required checks (`engineering-kit`, `secret-scan`, `lint`, `security`, `test`, `docker`).
- Working mode since 2026-12-06, on the owner's instruction: parallel contract-first lanes, one working copy, branch and test database each; the Lead integrates, runs CI and merges. Since 2026-12-07, on the owner's instruction, every pull request is implemented and corrected on the fast model (`backend-engineer-flash`: a local agent definition outside git, GLM-5.3-Flash) and every independent review runs on the stronger model (GLM-5.4); a review and a fix round alternate until the reviewer is satisfied. The scope, the acceptance criteria, the independent review and the order of merging of the 37 pull requests are unchanged. On 2026-12-06 at about 21:04 and again on 2026-12-07 at about 02:10 the usage limit of the account (tokens per five hours) stopped the agents at work — fourteen the second time; what was committed stood, what was not stood in the lanes, and every agent was resumed on 2026-12-08 at about 13:10. Agents commit each finished step at once, so that a stop loses nothing.

## Environment and run commands (no secrets)

Windows x64, Python 3.12.16, uv 0.13.8, PostgreSQL 16.16; no local Docker, make or Redis — CI is the authority (ADR-0013). Setup: `uv sync --locked`; `python tools/make_env.py` (untracked `.env`, private storage directory); `python tools/fetch_fonts.py`; `python tools/pg_cluster.py init` (private cluster on `127.0.0.1:5433`). After a reboot of the machine the cluster is stopped: `python tools/pg_cluster.py start`. Run: `python manage.py migrate`, then `python manage.py runserver` → `/`, `/trips/`, `/healthz`, `/readyz`. Checks: `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, `python tools/check_licenses.py`, `python tools/check_pins.py`, `python -I tools/check_engineering_kit.py .`, `python -m bandit --severity-level medium --recursive travelbook tools --config pyproject.toml`. A lane runs its tests with `bash lanes/t.sh <lane> <pytest args>` against its own database. Full inventory: `docs/inventory.md`.

## Current PR

PR-07 — the budget ledger and guard, the limiter, the live gate — is merged (its squash is `df872d1` on `main`, https://github.com/Gancharje/storybook/pull/45), and the pull request of the hour is its small follow-up fix, #47 on `fix/jobs-heartbeat-clock` (lane `lanes/F1`), whose second round — the rulings S1, S2 and S5 of its review, one commit each, red first — is committed at `45a8507`. Next in the order of the index: PR-08, PR-09, PR-10, PR-11, PR-12. The modules below are written ahead of their turn and are merged only in that order.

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
| PR-06 Runware gateway and offline adapter | `98e22a0` | https://github.com/Gancharje/storybook/pull/31 | run 48161166650 green on the final head `aca0769` (six checks); `main` run 48166452100 green (1610 passed, 3 skipped; coverage 96 %) |
| PR-07 Budget ledger and guard, the limiter, the live gate | `df872d1` | https://github.com/Gancharje/storybook/pull/45 | green (six checks) at the squash, 2026-12-09, the Lead's merge; the live gate ran twice on the branch (runs 1 and 3 in `docs/evidence/pr-07/README.md`, section 1, 0.00023176 USD of the stage in `docs/budget-ledger.json`) |

PR-06 in full, on its final state: four independent reviews on the stronger model; the last verdict is merge (no high, no medium, seven low). What it makes true: one paid call is one recorded attempt — a prepared row is held before any request, started or not, inside the timeout; the attempts of one logical call are counted per run; the row is settled once (failed, unknown, or at its known cost) and never by a raising settle; a worker that lost its lease is fenced before its next attempt; a validator fault is a code of its own; a PAID transport needs a guard structurally; nothing of a trip or a person is in a row or a log line. The offline adapter and the snapshot of models, prices and pins are unchanged. The seven lows are recorded and taken in PR-07, the next pull request on that file, before the gateway is used in production: two race windows of milliseconds around a never-started prepared row (a partial unique index on the live prepared rows; the settlement holds to `started_at IS NULL`), the naming of an expired started row, a log level, three tests, and PR-06's records completed. The live gate was not run for PR-06 alone: it runs once with PR-07's round, on the lane of PR-07. ADR-0035.

PR-05 in full, on its final state: one independent review; its findings fixed on the branch, each with a regression test — among them a failed job of a revision the trip left that was run again, a claim that was not one statement, a caller ended by a deadlock between the two roads of `enqueue`, a job of another trip that locked that trip, a blank code of a handler that could violate a constraint, a reconciler message that expired behind a backlog, the smoke handler registered in production, `JOBS_EAGER` readable in production, and a resume that dropped the moment a job was scheduled for. The Compose step of the CI proves beat, the heartbeat and a warm shutdown. ADR-0034.

PR-04 in full, on its final state: one independent review (verdict merge; no high, one medium and four low, each fixed with a regression test or by the change it names); 955 targeted tests on the development machine; the full suite in CI; ADR-0033.

PR-03 in full, on its final state: one independent review (4 medium and 7 low findings, each fixed with a regression test); CI run 47652340446 — 864 passed, 3 skipped, six checks green; ruff, licences, pins, Bandit and pip-audit clean; evidence `docs/evidence/pr-03/README.md`. The fix had one independent review as well (no high or medium finding; two low findings recorded for later: the `source_refs` of a request are 1–200 without duplicates, and decoration types for requests the host makes). PR-02: `docs/evidence/pr-02/README.md` (630 passed, 10 skipped, coverage 96 %); PR-00 and PR-01: `docs/evidence/pr-00/README.md`, `docs/evidence/pr-01/README.md`.

## Pending/blocked PRs — implemented, waiting for integration or for their review

Each module is written against the agreed contracts and committed on its branch. None of them is integrated: what each one waits for is named. A module moves to "Completed PRs with evidence" only when its pull request is merged.

Heads and states as they stood when each row was last written — the lanes of the modules on 2026-12-09 at about 01:00, while the fix rounds were running, the fix of PR-07 later the same day; every lane moves again before its merge.

| Module | Branch, pull request | State | Waits for |
|---|---|---|---|
| The follow-up fix of PR-07 (the heartbeat of the jobs proved on the clock of the jobs; a record names only the taken key) | `fix/jobs-heartbeat-clock`, https://github.com/Gancharje/storybook/pull/47 | the first round closed the two lows (`c4e9983`, `f954166`, `177af57`, `1ca34cd`); the second round — the review's rulings S1, S2 and S5, one commit each, red first — is committed at `45a8507`, and its records stand on top of it | the Lead: reads the diff, pushes, CI, merges PR #47 |
| PR-08 L1 real visual analysis pipeline | `tb/pr-08-l1-analysis` at `eb793c5` before its fifth round, https://github.com/Gancharje/storybook/pull/7 | implemented; four reviews (the fourth: no high, one medium, seven low); the fifth round runs on the fast model with a defect CI found: Pillow searches the system's fonts by file name when a pinned font is missing, so one loader that never answers a system font is added | PR-07; then a rebase onto `main` |
| PR-09 L2 thematic grouping | `tb/pr-09-l2-grouping` at `24045ff` (stacked on PR-08), https://github.com/Gancharje/storybook/pull/22 | implemented; four reviews, the last a merge verdict (no high, no medium, five low) | PR-08; a rebase round onto the final PR-08 takes the five lows |
| PR-10 L3 funnel contracts and planner | `tb/pr-10-l3-planner` at `5d8fa89` before its fourth round, https://github.com/Gancharje/storybook/pull/27 | implemented; the plan's modules live in `interview`, where the architecture review puts L3 and L4; three reviews (the third: no high, two medium, fourteen low); the fourth round runs on the fast model and fixes the one subject rule of the plan and the session | PR-09 |
| PR-11 Interview session | `tb/pr-11-interview-session` at `f1b57db`, https://github.com/Gancharje/storybook/pull/39 | implemented; three reviews, the last a merge verdict (no high, no medium, three low) | PR-10's final head; a rebase onto the moved plan (its migrations renumbered; the session's check of a subject delegates to `planning.subject_in_scope`) |
| PR-12 Interview web interface | `tb/pr-12-interview-interface` at `bc4999c`, https://github.com/Gancharje/storybook/pull/21 | implemented; two fix rounds and a browser pass of the Lead; the page in English and Russian | PR-11; a rebase round onto the real session |
| PR-13 L4 extraction | `tb/pr-13-l4-extraction`, https://github.com/Gancharje/storybook/pull/37 | written on the layout before the move; one review (twenty-one rulings); the second round runs | PR-11; a rebase in which L4 moves into `interview` |
| PR-16 L5 global literary plan | `tb/pr-16-literary-plan`, https://github.com/Gancharje/storybook/pull/8 | implemented; three reviews (the second: no high, two medium, thirteen low); the third round runs | real records of L1–L4 and of the interview; merge after PR-15 |
| PR-17 L5 literary writing and text components | `tb/pr-17-literary-writing` (stacked on PR-16), https://github.com/Gancharje/storybook/pull/15 | implemented; four reviews; the restack onto PR-16's head runs | PR-16 |
| PR-18 Manuscript review and the generate flow | `tb/pr-18-manuscript-review` (stacked on PR-17), https://github.com/Gancharje/storybook/pull/40 | implemented; two reviews (the second: three high, two medium, twelve low — a review is asked for only from the step that completes a round; `blocked` comes from the rows, not from what the runner does not report; a refused model output can be run again by the person); the third round runs | PR-17 |
| PR-19 Component registry and lifecycle | `tb/pr-19-component-lifecycle`, https://github.com/Gancharje/storybook/pull/9 | implemented; two reviews, the last a merge verdict (no high, no medium, ten low); a small third round takes them | merge after PR-15 |
| PR-20 Artifact production | `tb/pr-20-artifact-production` (stacked on PR-19), https://github.com/Gancharje/storybook/pull/38 | implemented; two reviews; the third round runs (one lock order for the whole project: the trip, the job, the request) | PR-19 |
| PR-21 Information graphics and decor | `tb/pr-21-info-graphics`, https://github.com/Gancharje/storybook/pull/41 | implemented; six reviews (the sixth: no high, one medium, five low); the seventh round runs — the production measure goes through ReportLab's own metrics of the pinned fonts, with no new runtime dependency | its order after PR-20 |
| PR-22 Runware art provider | `tb/pr-22-art-provider` at `70e4f8d`; no pull request | written; one review (six high, eight medium, four low: block); one fix round after PR-06 and PR-07 are in `main`; no live call — the gate waits for the key | PR-07, PR-19, PR-20 |
| PR-23 Fixed template library | `tb/pr-23-template-library`, https://github.com/Gancharje/storybook/pull/36 (draft) | implemented; five reviews; the fifth round is in (the golden tests scoped to the golden set; the sweep over the pinned style table; a section on what the next pull requests must know); CI on the new head is the gate | merge after PR-22 and PR-15 |
| PR-24 Template coverage: themes and collections | `tb/pr-24-topic-templates` at `d6201cf`; no pull request | written; one fix round done; an integration round with the heads of PR-23 and PR-16, then a second review | PR-23 |
| PR-25 Template coverage: stories and book pages | `tb/pr-25-template-coverage` at `2c694ad` before its second round (stacked on PR-24), https://github.com/Gancharje/storybook/pull/42 (draft) | written; one review (one high — the panorama spread; seven medium; twelve low); the second round runs | PR-23, PR-24 |
| PR-35 Production deployment configuration (independent part) | `tb/pr-35-deployment-config`, https://github.com/Gancharje/storybook/pull/6 (draft) | implemented; all seven checks green once, the production smoke job included; a fix round after its review runs | the decisions of the owner below; merge after PR-34 |

Not started: PR-14 (after PR-13, PR-10, PR-11), PR-15 (after PR-13, PR-14), PR-26 … PR-34, PR-36.

Known and not done in these modules: the registration of the handlers of L1, L2 and L3 at start-up, the payload of their jobs (the hash of their input) and what a blocked barrier becomes for the runner of PR-05 — all at integration; the record of omissions with reasons in a plan is not enforced in PR-16; `reachability_report` returns `evaluated: false` until PR-21 in PR-19; the unit of the items of I07 and I09 and the period of I04 and I09 are not fields of the contract (PR-21); the deployment has no global cap setting yet and the deployment check of the `docker` job is informational. Known and not done in PR-04: the pages are in English only so far (the spec asks for RU/EN; the interview page is written in both languages in PR-12, the other pages follow before PR-31); the decisions of PR-04 are ADR-0033.

Order of merging follows the handoff's PR index: PR-05 → PR-06 → PR-07 → PR-08 → … PR-36. The dependencies of every pull request: `docs/dependencies.md`.

## Running lanes (working copies under `lanes/`, one branch and one database each)

| Working copy | Branch | Assignment now |
|---|---|---|
| `lanes/E3` | `tb/pr-07-budget-telemetry` | PR-07 is merged (`df872d1`); the working copy keeps the evidence of its rounds until it is no longer needed |
| `lanes/B8` | `tb/pr-08-l1-analysis` | PR-08: the fifth fix round |
| `lanes/B` | `tb/pr-09-l2-grouping` | PR-09: waits for PR-08 |
| `lanes/B2` | `tb/pr-10-l3-planner` | PR-10: the fourth fix round |
| `lanes/B3` | `tb/pr-11-interview-session` | PR-11: waits for PR-10's final head |
| `lanes/B13` | `tb/pr-13-l4-extraction` | PR-13: the second fix round |
| `lanes/E` | `tb/pr-12-interview-interface` | PR-12: waits for PR-11 |
| `lanes/C16`, `lanes/C`, `lanes/C2` | `tb/pr-16-literary-plan`, `tb/pr-17-literary-writing`, `tb/pr-18-manuscript-review` | PR-16, PR-17, PR-18: fix rounds |
| `lanes/D19`, `lanes/D` | `tb/pr-19-component-lifecycle`, `tb/pr-20-artifact-production` | PR-19, PR-20: fix rounds |
| `lanes/U` | `tb/pr-21-info-graphics` | PR-21: the seventh fix round |
| `lanes/V` | `tb/pr-22-art-provider` | PR-22: waits for PR-06 and PR-07 in `main` |
| `lanes/T` | `tb/pr-23-template-library` | PR-23: CI on its fifth round |
| `lanes/W`, `lanes/W25` | `tb/pr-24-topic-templates`, `tb/pr-25-template-coverage` | PR-24: an integration round; PR-25: the second fix round |
| `lanes/deploy` | `tb/pr-35-deployment-config` | PR-35: a fix round after its review |

`lanes/E2` (PR-06) is merged; its working copy is removed when its evidence is no longer needed.

## External blockers (owner side)

- Live Runware calls need the key in an environment outside the repository (first live gate: PR-07, 0.25 USD). The gate was run once by the Lead, on 2026-12-09, on the lane's head after its third round — five paid calls, 0.00011535 USD of the stage cap (see `docs/evidence/pr-07/README.md`, section 1); the run on the final head and the entry in `docs/budget-ledger.json` are the Lead's. The image gate of PR-22 also needs an operator-approved ceiling for the compute-billed model `runware:400@4`: the dated snapshot holds measurements, not a price, and the budget guard refuses an unpriced call.
- G2, the real trip, needs the owner's real photographs (before PR-33).
- Deployment needs the server password replaced by a deploy key and a host name for HTTPS (PR-35/36). Before the first real release the owner decides: the visibility of the image package on ghcr.io, the host name, a backup target outside the server, the protection of the `release` environment on GitHub.
- Decisions requested from the owner: `docs/inventory.md`, section 11.

## API models verified, limits, spend (no secrets)

None verified live. Documentation checked 2026-12-05: `google:gemma@4-31b`, `deepseek:v4@flash`, `runware:400@4`, `alibaba:qwen-image@2.1-turbo` match the handoff snapshot (`docs/inventory.md`, section 5). Spend $0.00023176, settled actual (`docs/budget-ledger.json`, four entries of the PR-07 live gate).

## Test results

- `main` at `98e22a0`: the full suite in CI, run 48166452100 — 1610 passed, 3 skipped, six checks green, coverage 96 %.
- PR-06 on its final head `aca0769`: run 48161166650, six checks green (the targeted files of its reviews green on the development machine: completer, transport, runtime, record, config, jobs worker, architecture, contracts, migrations, settings).
- Since 2026-12-08 at 22:10 the full suite is not run on the development machine (four cores, eleven agents and more at once made it fail on wall-clock tests): every lane runs its targeted test files there, and the full suite runs in CI on every pushed head.
- PR-07 on its lane before its round: the gateway, budget, limiter, jobs, architecture and settings files → 587 passed, 1 skipped.
- PR-07's fix round of the review (at the lane's head after it) ran the files the review names plus the gateway configuration and the jobs worker: budget guard, budget completer, budget commands, limiter, gateway completer, record, runtime, migrations, architecture, settings, gateway config → 451 passed, 1 skipped, after two committed defects of the round were fixed (the partial index stood in the migration alone; the gate reached other apps' models directly); settings, budget guard and budget commands → 197 passed, 1 skipped with the spend cap of the review; the commands file alone → 28 passed. Full suite in CI, on the head the Lead pushes.
- PR-07's third round (the lows of the second review, V1–V14), at the lane's head after it — commands and exit codes in `docs/evidence/pr-07/README.md`: the twelve files the review names plus the two jobs files the round's changes touch (jobs services, jobs worker) → 613 passed, 1 skipped, 1 failed — the failure is `test_the_heartbeat_keeps_the_lease_while_the_handler_runs`, real threads and real clock, the same false failure the second round recorded at a head before this round; it passed alone twice in the session and failed alone afterwards with the code identical — environmental, not changed (closed since: the follow-up fix on `fix/jobs-heartbeat-clock`, the section "Fix on the jobs carried out of PR-07" below). Before the round, at the rebased head, the twelve files alone → 459 passed, 1 skipped (a first attempt had 218 database-connection timeouts on the shared cluster, green on the re-run). Full suite in CI, on the head the Lead pushes.
- PR-07's fourth round (the Lead's live run of 2026-12-09 on `09a557b`, rulings G1–G3), at the lane's head after it (`3724a22`) — commands and exit codes in `docs/evidence/pr-07/README.md`: the gate's file (`test_budget_commands.py`) → 37 passed; `test_jobs_services.py` → 80 passed; `test_budget_guard.py`, `test_gateway_completer.py`, `test_jobs_worker.py`, `test_architecture.py` → 257 passed, 1 failed — the failure is `test_the_heartbeat_keeps_the_lease_while_the_handler_runs` again, and it failed alone once as well; nothing of this round reaches its path — environmental, not changed (closed since, with the record's narrowed refusal, by the follow-up fix on `fix/jobs-heartbeat-clock`, the section below). Every new or rewritten test was seen red on the code before its change: the two-run test reproduced run 2's live crash (the duplicate `jobs_job_key`) on `09a557b` first. `ruff check`, `ruff format --check`, `makemigrations --check --dry-run` and the two engineering-kit commands all exit 0. Full suite in CI, on the head the Lead pushes.
- PR-23 on its lane: 158 passed; after PR-23 merged with PR-19, PR-20 and PR-21: 314 passed; after its fourth round: 334 passed on the four review files.
- Lanes, as each reported (targeted tests on the development machine): PR-08 — 879 passed; PR-09 — 1064 passed, 1 skipped; PR-11 — 217 passed at `71e0021` with the `answered_at` change; PR-12 — 220 passed, 1 skipped; PR-16 — 388 after its rebase; PR-17 — 806 passed, 2 skipped; PR-18 — 140; PR-19 — 415 after its rebase; PR-20 — 522; PR-35 — 48.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment (Mimosa): it reported an incomplete scan before most commits, and its full audit has not been run. On 2026-12-07 its gate before a commit completed once and blocked a merge commit for five findings it rates high; none was bypassed. Four were tests reading the project's own SVG through `ET.fromstring` — replaced in PR-21 by a strict reader that refuses a document type and entity declarations. The fifth read a frozen dataclass named `Template`, built from a JSON document validated against a schema, as a template engine — the dataclass is named `PageTemplate` since (PR-23).

## Fix on the jobs carried out of PR-07 (branch `fix/jobs-heartbeat-clock`, 2026-12-09)

A small follow-up pull request from `main` (not one of the numbered PRs), closing the two lows PR-07's merge carried forward. Made on the lane `lanes/F1` from `df872d1` = `main`; the Lead reads the diff, pushes and opens the pull request.

- The heartbeat test of PR-05 (`test_the_heartbeat_keeps_the_lease_while_the_handler_runs`) raced the wall clock: a lease of 0.3 s, a handler asleep 0.6 s, a reconciler at 0.4 s — under load the threads are delayed and the test failed without any defect (the third and fourth rounds above recorded it as environmental; on this head it failed alone too). It now proves the same guarantee — the heartbeat extends the lease while the handler runs, so the reconciler takes nothing back — on the clock of the jobs (`frozen`): the pause of the heart is a callable the class and the construction accept (`travelbook/jobs/runner.py`, `Heartbeat.pause`, the heart's own `stop.wait(interval)` by default) and the test's beat moves the clock itself; the reconciler runs a tenth past the expiry the handler's first read wrote — the claim's when that read wins against the first beat, which it does whenever the test runs; the handler waits until a beat has moved the lease past 0.55 s, bounded, never on the wall. The three assertions of that round stand verbatim, none loosened, no timing constant enlarged; the second round added the cadence (S1, `fc4eb78`): the beat must wait a third of the lease — a tenth here — and no read of the lease may find less than a beat of it left (0.2 s here), so a heart that waited three leases before its first beat, or extended by a tenth of the lease, fails the test red. The default pause is exactly the `stop.wait(interval)` the loop called before the seam — the same call, the same thread, the same order — so a stop arriving mid-wait wakes the heart at once (trued by the ruling on this fix: the default it replaced, the real `time.sleep`, let a stop be noticed only when the sleep ended).
- `jobs.services.record` named every integrity error as a taken key. Now only a violation whose constraint is `jobs_job_key` — read the way psycopg 3 exposes it, on the driver error the `django.db` wrapper carries in `__cause__` (`diag.constraint_name`) — becomes the `LookupError` of G2, its message unchanged; any other integrity error is raised as it is. The gate's handling of `LookupError` (`gateway_probe`) and the job runner's callers are unchanged.
- The ruling on this fix corrected the seam's default (the branch's last commit): the round's ruling had said the production behaviour with default arguments is byte-for-byte the same path; it was not — with the default `time.sleep` a stop arriving mid-sleep is noticed only when the sleep ends, where `Event.wait` woke at once. The pause now receives the heart's own stop event and the interval, and the default is exactly `stop.wait(interval)` — the same call, the same thread, the same order as before the fix; the test's beat takes the stop event and the interval, moves the frozen clock and then waits as the test needs; the heartbeat test's assertions stand verbatim and every other test of the two files is green unchanged.

Both proofs red first, on this machine, one pytest process at a time; the full suite is not run locally — it is CI's, on the head the Lead pushes. Nothing was added to `docs/dependencies.md`.

```
bash lanes/t.sh F1 tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs -q -p no:cacheprovider
    on the head before the change: 1 failed — AssertionError: fenced                    exit 1
    after the change, three runs in a row: 1 passed (5.25 s / 5.43 s / 4.92 s)          exit 0, exit 0, exit 0
    with the extension removed by a temporary local edit (reverted after the proof):
        1 failed — AssertionError: fenced                                               exit 1
bash lanes/t.sh F1 tests/test_jobs_services.py::test_an_integrity_error_that_is_not_the_key_is_raised_as_it_is \
  tests/test_jobs_services.py::test_a_record_of_a_key_that_is_taken_is_refused_as_a_lookup_error -q -p no:cacheprovider
    before the services change: 1 failed, 1 passed — LookupError: A record of this key already exists…  exit 1
    after: 3 passed (with test_a_record_is_of_its_own_operation_and_of_no_product, unchanged)           exit 0
bash lanes/t.sh F1 tests/test_jobs_worker.py tests/test_jobs_services.py -q -p no:cacheprovider
    after the first item alone: 140 passed; after both items: 141 passed (the one new test)             exit 0
bash lanes/t.sh F1 tests/test_budget_commands.py tests/test_budget_guard.py tests/test_architecture.py \
  tests/test_migrations.py -q -p no:cacheprovider
    144 passed                                                                         exit 0
python -m ruff check .  All checks passed!         python -m ruff format --check .  222 files already formatted
python manage.py makemigrations --check --dry-run  No changes detected              — all exit 0
python -I tools/test_check_engineering_kit.py  35 tests OK
python -I tools/check_engineering_kit.py .     engineering kit: PASS                — both exit 0
```

The ruling on the seam's default (the branch's last commit) proved again, same machine, one pytest process at a time; full suite: not run locally, for CI:

```
bash lanes/t.sh F1 tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs -q -p no:cacheprovider
    after the correction, three runs in a row: 1 passed (6.01 s / 46.01 s / 8.25 s)      exit 0, exit 0, exit 0
    with the extension removed by a temporary local edit (reverted after the proof):
        1 failed — AssertionError: fenced                                                exit 1
bash lanes/t.sh F1 tests/test_jobs_worker.py tests/test_jobs_services.py -q -p no:cacheprovider
    141 passed                                                                           exit 0
bash lanes/t.sh F1 tests/test_budget_commands.py tests/test_budget_guard.py -q -p no:cacheprovider
    84 passed                                                                            exit 0
python -m ruff check .  All checks passed!         python -m ruff format --check .  222 files already formatted
python manage.py makemigrations --check --dry-run  No changes detected              — all exit 0
python -I tools/test_check_engineering_kit.py  35 tests OK
python -I tools/check_engineering_kit.py .     engineering kit: PASS                — both exit 0
```

The second round on this branch (2026-12-09, the rulings S1, S2 and S5 of its review — one commit each, `fc4eb78`, `551f5ab`, `45a8507`; the records stand on top). Every new test was seen red first, on this machine, one pytest process at a time; full suite: not run locally, for CI:

```
bash lanes/t.sh F1 tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs -q -p no:cacheprovider
    with the interval at three leases (a temporary local edit of runner.py:208, reverted before the commit):
        1 failed — assert 0.8999999999999999 == 0.09999999999999999 ± 1.0e-07 (the interval, test_jobs_worker.py:1241)   exit 1
    with extend(..., lease=self.lease / 10) (the same, reverted):
        1 failed — assert -0.07 s >= 0.2 s (the smallest gap, test_jobs_worker.py:1242)                                  exit 1
    clean: 1 passed; with the neighbour (the lease-lost test): 2 passed                                                  exit 0
bash lanes/t.sh F1 tests/test_jobs_worker.py::test_a_pause_that_raises_says_the_job_is_lost_and_the_handler_is_fenced -q -p no:cacheprovider
    before the runner change: 1 failed, 1 warning — the heart's lost never set (assert beat.lost.wait(5) is True,
        test_jobs_worker.py:1276); the warning carries the traceback the bug let out: RuntimeError:
        the pause of the heart is broken, raised at runner.py:232, the thread jobs-lease-… dead                          exit 1
    after the change: 1 passed; the whole test_jobs_worker.py: 61 passed                                                 exit 0
bash lanes/t.sh F1 tests/test_budget_commands.py::test_the_gate_stops_cleanly_when_the_database_refuses_a_record_any_other_way \
  tests/test_jobs_services.py::test_a_synthetic_integrity_error_is_raised_as_it_is \
  tests/test_jobs_services.py::test_a_refused_record_leaves_the_transaction_of_its_caller_usable -q -p no:cacheprovider
    with the gate's new except held back by a temporary stash (reverted after the proof): 1 failed —
        django.db.utils.IntegrityError: the database refused: not the key of a record, out of the gate
        (only ValueError was caught), no document                                                                        exit 1
    after: 3 passed                                                                                                      exit 0
bash lanes/t.sh F1 tests/test_jobs_worker.py tests/test_jobs_services.py -q -p no:cacheprovider
    144 passed                                                                                                           exit 0
bash lanes/t.sh F1 tests/test_budget_commands.py tests/test_budget_guard.py -q -p no:cacheprovider
    85 passed                                                                                                            exit 0
python -m ruff check .  All checks passed!         python -m ruff format --check .  222 files already formatted
python manage.py makemigrations --check --dry-run  No changes detected              — all exit 0
python -I tools/test_check_engineering_kit.py  35 tests OK
python -I tools/check_engineering_kit.py .     engineering kit: PASS                — both exit 0
```

What the 46.01 s of the middle run above were, measured on `45a8507` with `--durations=5`, the heartbeat test three times in a row through the wrapper (16.69 s / 12.94 s / 10.59 s, exit 0 each): the case's own setup — the flush of the transaction case — was the slowest part of every run (6.08–7.07 s), the teardown next (1.70–3.72 s) and the call of the test itself 2.41–5.36 s. The 46.01 s was that flush under the load of the other agents, not the heartbeat; the test body keeps to a few seconds.

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0036. New since PR-04: ADR-0034 — a job is one row and the database alone says what ran; ADR-0035 — one gate for every call to the model; ADR-0036 — the budget ledger: what is counted, who decides, what pauses a job. Fixed by the Lead for the contract-first work, without an ADR: the service contract of the interview (`interaction`, `answer`, `story`, `stop`, `resume`, `state`), which PR-12 shows and PR-11 implements; the handler protocol of jobs (`travelbook/jobs/interface.py`) and the completer of the gateway (`travelbook/gateway/interface.py`); the numbering of the decision records across the parallel lanes (0037 L1, 0038 L2, 0039 L3, 0040 the interview session, 0050 the graphics, 0051 the art provider, 0053 the topic templates); the meaning of a variant of a template (a subset of its slots, closed under its targets, every slot in at least one variant, spread and side checked against the page count); an explicit preference for a favorite is a request whose producer is L3 (PR-21, to be recorded by that PR). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015. PR-04 (ADR-0033): a photo is decoded inside the request until a durable job takes it (PR-05: the normalization of a photo is still done in the request; the jobs of the layers are registered from PR-08 on); one revision per request that adds or removes; at most 10 files per request (a constant of the lane, not of the spec); the byte quota is the setting `MAX_PROJECT_BYTES`; the idempotency record is `trips.ApiRequest`.

## Next precise action

1. PR #47, the follow-up fix of PR-07: its records are in; the Lead reads the diff of `fix/jobs-heartbeat-clock`, pushes, reads CI, merges. Then the branch and its lane end.
2. PR-08: the end of its fifth round, CI, the fifth review, a rebase onto `main`, merge. Then, in the order of the index: PR-09 → PR-10 → PR-11 → PR-12 → PR-13 → PR-14 → PR-15 → PR-16 …
3. The fix rounds of the other lanes end; each gets its next review. PR-24 gets its integration round; PR-23 reads its CI. The deployment module (draft PR #6) waits for its turn and the decisions of the owner.

## Runware budget ledger

Authorized total $5.00 / settled actual $0.00023176 / estimated $0.00 / unknown $0.00 / reserved $0.00 / remaining $4.99976824. Per stage remaining: PR-07 $0.24976824, PR-22 $0.50, PR-32 $1.50, PR-33 $2.00, fix reserve $0.75. Reference: `docs/budget-ledger.json` (no raw prompts, photos or keys). The ledger is never reset between PRs or sessions.

## Model capability proof

Exact AIR IDs from the handoff snapshot; price snapshot dated 2026-12-05 (official documentation, not account verification; the snapshot is imported byte for byte at `config/runware_models.json` since PR-06); structured output and vision support documented but unmeasured; retention: Gemma and FLUX list Zero Data Retention as available, DeepSeek states zero retention, the Qwen image route has no statement (consent needed); all models are candidates in default roles, none promoted, none verified live.

## Art task recovery

No task submitted yet; pending task UUIDs will be stored privately, with no resubmission on an uncertain outcome.

## G6 deployment

Target host supplied by the owner (not published); deployment commit SHA none; health/ready not run on a server; HTTPS not set up; smoke artifacts none; backup/restore test not run on a server; rollback written (PR-35, `deploy/rollback.sh`) and proven in the smoke job of the CI, not yet on a server; access policy planned: public landing, invite-only registration and paid processing (spec/08); hosting already purchased by the owner, no new spend; status BLOCKED until PR-35/36 and the decisions under "External blockers".

## Photo intake scope

1–200 photos, full L1 coverage (owner decision v1.3); bulk intake and automatic preselection deferred.
