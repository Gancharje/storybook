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
| PR-35 Production deployment configuration (independent part) | `tb/pr-35-deployment-config` | six fix rounds done: review v1 BLOCK (7 high, 12 medium, 5 low) closed per rulings K1–K10, except M5 and the integration list, deferred to the rebase (K9); review v2 BLOCK (8 high, 7 medium, 3 low) closed per rulings S1–S16 except what review v3 found still open; review v3 FIX FIRST — CI red on the `test` job and the `production-smoke` job, 2 high, 4 medium, 7 low — closed per rulings Y1–Y12 on the lane; the fifth round closed rulings N1–N4 on the CI run of the fourth round's head; the sixth round closed rulings V1–V3 on the CI run of the fifth round's head (the `docker` and the `production-smoke` jobs red); targeted tests green locally (4 skips: `flock` absent); full suite, `docker` and `production-smoke` for CI; evidence `docs/evidence/pr-35/README.md`; decisions in ADR-0054 | the Lead pushes the head, runs CI (the red jobs green, both `test` and `production-smoke` with `docker`), squash merge |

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
- PR-35 fix round (2026-12-08/09, lane `deploy`, head `d5893ac` + records commit), on the development machine, one targeted pytest process at a time per the amended rules — full suite: not run locally, for CI: `bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider` → 85 passed, 1 skipped (flock absent locally; CI proves the lock), exit 0; `bash lanes/t.sh deploy tests/tools/test_check_pins.py -q -p no:cacheprovider` → 30 passed, exit 0; `uv lock --offline && uv lock --check --offline` → exit 0; `python tools/check_licenses.py` → exit 0 (91 packages); `python -I tools/test_check_engineering_kit.py` → exit 0 (35 tests); `python -I tools/check_engineering_kit.py .` → exit 0 (209 files scanned); `bash -n` over every script of `deploy/` → exit 0. Ruff and `makemigrations --check --dry-run` recorded with the records commit.
- PR-35 second fix round (2026-12-09, lane `deploy`, head `e544873` + records commit), on the development machine, one targeted pytest process at a time per the amended rules — full suite: not run locally, for CI: `bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider` → 103 passed, 4 skipped (flock absent locally; CI proves the lock), exit 0; `bash lanes/t.sh deploy tests/tools/test_check_pins.py -q -p no:cacheprovider` → 31 passed, exit 0; `python -m ruff check .` → exit 0; `python -m ruff format --check .` → exit 0 (168 files); `DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy python manage.py makemigrations --check --dry-run` → exit 0 (no changes); `python -I tools/test_check_engineering_kit.py` → exit 0; `python -I tools/check_engineering_kit.py .` → exit 0 (210 files scanned); `uv lock --check --offline` → exit 0 (92 packages, nothing added); `bash -n` over `deploy/*.sh` and the role script → exit 0. The per-finding closure of S1–S16 with commits and proving tests: `docs/evidence/pr-35/README.md`.
- PR-35 fourth fix round (2026-12-09, lane `deploy`, head of the round: the records commit after `dab81d5`), on the development machine, one targeted pytest process at a time per the amended rules — full suite: not run locally, for CI: `bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider` → 110 passed, 4 skipped (flock absent locally; CI proves the lock), exit 0 (before the round: 103 passed, 4 skipped); `python -m ruff check .` → exit 0; `python -m ruff format --check .` → exit 0 (169 files); `DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy python manage.py makemigrations --check --dry-run` → exit 0 (no changes); `python -I tools/test_check_engineering_kit.py` → exit 0 (OK); `python -I tools/check_engineering_kit.py .` → exit 0 (211 files hygiene-scanned, PASS); `bash -n` over `deploy/*.sh` and the role script → exit 0. The per-ruling closure of Y1–Y12 with commits, tests and the red runs: `docs/evidence/pr-35/README.md`. Nothing was added to `docs/dependencies.md` (PR-35's row is there; PR-36's row unchanged).
- PR-35 fifth fix round (2026-12-09, lane `deploy`, head of the round: the records commit after `dad0682`), on the development machine, one targeted pytest process at a time per the amended rules — full suite: not run locally, for CI: `bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider` → 113 passed, 4 skipped (flock absent locally; CI proves the lock), exit 0 (before the round: 110 passed, 4 skipped); `python -m ruff check .` → exit 0; `python -m ruff format --check .` → exit 0 (169 files); `DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy python manage.py makemigrations --check --dry-run` → exit 0 (no changes); `python -I tools/test_check_engineering_kit.py` → exit 0 (OK); `python -I tools/check_engineering_kit.py .` → exit 0 (211 files hygiene-scanned, PASS); `bash -n` over `deploy/*.sh` and the role script → exit 0. The round closes the red `production-smoke` of CI run 48341590253: the worker's `-S` flag is `--statedb` in `celery worker` (the state database is off now, the beat names its scheduler with `--scheduler`, N1), gunicorn's heartbeat and control socket live on the `/run/gunicorn` tmpfs of web through `--worker-tmp-dir` and `XDG_RUNTIME_DIR` (N2), and the verdict of a failed release names the service that did not stay up and prints its last lines (N3). The per-ruling closure with commits, tests and the red runs, and the writable map of the stack (ADR-0054, item 9): `docs/evidence/pr-35/README.md`. Nothing was added to `docs/dependencies.md` (PR-35's row is there; PR-36's row unchanged).
- PR-35 sixth fix round (2026-12-09/10, lane `deploy`, head of the round: the records commit after `7fea278`), on the development machine, one targeted pytest process at a time per the amended rules — full suite: not run locally, for CI: `bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider` → 116 passed, 4 skipped (flock absent locally; CI proves the lock), exit 0 (before the round: 113 passed, 4 skipped; the run before the records, after V1 alone, was 115 passed, 4 skipped, exit 0); `python -m ruff check .` → exit 0; `python -m ruff format --check .` → exit 0 (169 files); `DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy python manage.py makemigrations --check --dry-run` → exit 0 (no changes); `python -I tools/test_check_engineering_kit.py` → exit 0 (OK, 35 tests); `python -I tools/check_engineering_kit.py .` → exit 0 (211 files hygiene-scanned, PASS); `bash -n` over `deploy/*.sh` and the role script → exit 0. The round closes CI run 48395233814 on the fifth round's head (`b164bad`): the image carries `/run/gunicorn` (owner uid/gid 10001, mode 0700) and the `web` service of the ROOT `compose.yaml` declares the same `XDG_RUNTIME_DIR` and the same tmpfs as production — the fifth round had written them into `compose.production.yaml` ONLY, and the `docker` job died on the directory the shared command names (V1); the smoke's watchdog step exports `TRAVELBOOK_IMAGE` from the state file before its first compose call — an earlier step's export does not reach it, and `compose.production.yaml` requires the variable for every command (V2). The fifth round's "N2 done" held for the production stack and forgot the CI stack; ADR-0054 item 9 names BOTH stacks now and the evidence says so (V3). The per-ruling closure with commits, tests and the red runs: `docs/evidence/pr-35/README.md` (section 7). Nothing was added to `docs/dependencies.md` (PR-35's row is there; PR-36's row unchanged).
- Lanes: recorded here from each report, with the command and the real output.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment: it reported an incomplete scan before every commit; its full audit has not been run.

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0054. New in PR-03: references resolved by their owners, contracts and prompts imported and hash-checked, evidence written once, the interfaces of the parallel lanes (0032). New in PR-35: the production stack, its backup format, its two database roles, the proxy caps and the hardened container set (0054). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015.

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
