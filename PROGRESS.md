# Progress

## Handoff version and repository

- Handoff version: v1.4 ZCode (`TravelBook_MVP_Handoff_v1.4_ZCode.zip`; 129 of 129 checksums verified against `docs/handoff-baseline.sha256`; the package lives outside the repository).
- Repo, branch: `Gancharje/storybook` (public), default branch `main` at `19fddaf` (PR-03 and its fix). The Lead integrates on `main`; the lanes work on the branches listed under "Running lanes".
- GitHub repo URL: https://github.com/Gancharje/storybook. Merge policy squash only; `main` is protected by a ruleset; six required checks (`engineering-kit`, `secret-scan`, `lint`, `security`, `test`, `docker`).
- Working mode since 2026-12-06, on the owner's instruction: five parallel contract-first lanes, one working copy, branch and test database each; the Lead integrates, reviews, runs CI and merges. The 37 pull requests, their scope and their order of merging are unchanged.

## Environment and run commands (no secrets)

Windows x64, Python 3.12.16, uv 0.13.8, PostgreSQL 16.16; no local Docker, make or Redis — CI is the authority (ADR-0013). Setup: `uv sync --locked`; `python tools/make_env.py` (untracked `.env`, private storage directory); `python tools/fetch_fonts.py`; `python tools/pg_cluster.py init` (private cluster on `127.0.0.1:5433`). Run: `python manage.py migrate`, then `python manage.py runserver` → `/`, `/trips/`, `/healthz`, `/readyz`. Checks: `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, `python tools/check_licenses.py`, `python tools/check_pins.py`, `python -I tools/check_engineering_kit.py .`, `python -m bandit --severity-level medium --recursive travelbook tools --config pyproject.toml`. Full inventory: `docs/inventory.md`.

## Current PR

PR-04 — Upload and photo normalization, lane A, on `tb/pr-04-upload-normalization`: running. Next in the order of the index: PR-05, PR-06, PR-07; the modules PR-08, PR-16, PR-19 and PR-35 are written ahead of their turn (below) and are merged when the pull requests before them are merged.

## Completed PRs with evidence

| PR | Squash on `main` | Pull request | CI |
|---|---|---|---|
| PR-00 Inventory and implementation lock | `ce3b1e5` | https://github.com/Gancharje/storybook/pull/1 | run 47566293762 green |
| PR-01 Bootstrap Django and local environment | `25f9b05` | https://github.com/Gancharje/storybook/pull/2 | run 47606586479 green on the final head `408601e`; `main` run 47606798515 green |
| PR-02 Accounts and private project storage | `f455252` | https://github.com/Gancharje/storybook/pull/3 | run 47635063971 green on the final head `d9cf1d2`; `main` run 47635284368 green |
| PR-03 Typed contracts and evidence store | `b4a8619` | https://github.com/Gancharje/storybook/pull/4 | run 47652340446 green on the final head `b6434fd` (864 passed, 3 skipped); `main` run 47652592384 green |
| Fix after the reviews of PR-03: a request made by the host has no local ID | `19fddaf` | https://github.com/Gancharje/storybook/pull/5 | run 47658068857 green on the final head `8c4b377`; `main` run 47658686245: `test` failed once, on a start-up race in `tests/tools/test_pg_cluster.py`, fixed by https://github.com/Gancharje/storybook/pull/10 |

PR-03 in full, on its final state: one independent review (4 medium and 7 low findings, each fixed with a regression test); CI run 47652340446 — 864 passed, 3 skipped, six checks green; ruff, licences, pins, Bandit and pip-audit clean; evidence `docs/evidence/pr-03/README.md`. The fix had one independent review as well (no high or medium finding; two low findings recorded for later: the `source_refs` of a request are 1–200 without duplicates, and decoration types for requests the host makes). PR-02: `docs/evidence/pr-02/README.md` (630 passed, 10 skipped, coverage 96 %); PR-00 and PR-01: `docs/evidence/pr-00/README.md`, `docs/evidence/pr-01/README.md`.

## Pending/blocked PRs — implemented, waiting for integration

Each module is written against the agreed contracts, committed on its branch and green in the full suite of CI (draft pull request). None of them is integrated: what each one waits for is named.

| Module | Branch, draft pull request | State | Waits for |
|---|---|---|---|
| PR-08 L1 real visual analysis pipeline | `tb/pr-08-l1-analysis` at `68d1594`, https://github.com/Gancharje/storybook/pull/7 | implemented; 178 targeted tests; full suite in CI green (run 47657330035) | the jobs runner (PR-05), the gateway with its budget (PR-07), `trips.services.assets_ready` of PR-04, then review and merge after PR-07 |
| PR-16 L5 global literary plan | `tb/pr-16-literary-plan`, https://github.com/Gancharje/storybook/pull/8 | implemented; first review fixed (2 high, 6 medium, 7 low — all done); second review fixed (0 high, 2 medium, 13 low; V6 PARTLY as ruled — `trips` keeps its name clause until the rule's home moves to `core.text`; ADR-0045); third review MERGE (0 high, 0 medium, 6 low — taken by the fourth round); at `441dbed` CI green (run 48138462014) and at `c95bf25` CI green (run 48177742902); the run on the fourth round's head is the Lead's; on the branch: the review's seven test files 386→404 passed, exit 0; ruff, `makemigrations --check` and the kit checks exit 0; full suite not run locally, for CI; L6's registration site is open; evidence `docs/evidence/pr-16/README.md` | real records of L1–L4 and of the interview; rebase items (the token bound, the contract test on PR-15's output and its structural keys, the handler's registration site); review and merge after PR-15 |
| PR-19 Component registry and lifecycle | `tb/pr-19-component-lifecycle` at `a963ba6`, https://github.com/Gancharje/storybook/pull/9 | implemented; 415 targeted tests; full suite in CI green (run 47657362933) | review and merge after PR-15; the `svg` storage suffix and the text components (PR-21, PR-24) for I04 and I09 |
| PR-17 L5 literary writing and text components | `tb/pr-17-literary-writing` (PR-17 `94bbe19`; fix round v1 `aa9f417`…`998befd`; fix round v2 `799fc92`…`8340535`; PR-16's rounds merged: `441dbed` with `2686203`, `8a90014` with `18fc022`; the small round `db3cd63`, its R13 completed by `06c177b` and `6b2f48a`; the lows round `dcbe500`…`f9b4bcb`; the records commit follows and names the head) | implemented; the lane's test files pass, exit 0 (the counts are in `docs/evidence/pr-17/README.md`, sections 9 and 10) | real records of L1–L4 and of the interview; review and merge after PR-16; PR-18 stacks on this branch |
| PR-35 Production deployment configuration (independent part) | `tb/pr-35-deployment-config` at `afe8e7b`, https://github.com/Gancharje/storybook/pull/6 | implemented; 44 targeted tests; six checks green; the production smoke job is being fixed | a green smoke job (release, backup, restore, rollback in CI); the decisions of the owner below; merge after PR-34 |

Known and not done in these modules: the host-made photo request (V01) and the readiness of the assets in PR-08; the record of omissions with reasons in a plan is not enforced (the contract has `exclusions`, the handoff example leaves it empty) in PR-16; `reachability_report` returns `evaluated: false` until PR-21 in PR-19; the deployment has no global cap setting yet, `config/` is not in the image and the deployment check of the `docker` job is informational — all in the integration pull requests of the modules concerned.

A module of a lane is listed here as soon as it is committed on its branch, and moves to "Completed PRs with evidence" only when its pull request is merged. Order of merging follows the handoff's PR index: PR-03 → PR-04 → PR-05 → PR-06 → PR-07 → PR-08 → … PR-36. The dependencies of every pull request, sorted into what is needed to write it, to integrate it, to merge it and what is external: `docs/dependencies.md`.

## Running lanes (subagents)

Five lanes work at the same time; each has its own working copy, branch, test database and list of files it owns.

| Lane | Assignment now | Working copy, branch | Delivered before |
|---|---|---|---|
| A Core & Infrastructure | PR-04 Upload and photo normalization | `lanes/A`, `tb/pr-04-upload-normalization` | — |
| B Knowledge & Interview | PR-09 L2 grouping | `lanes/B`, `tb/pr-09-l2-grouping` | PR-08 (module) |
| C Editorial Intelligence | PR-17 L5 literary writing | `lanes/C`, `tb/pr-17-literary-writing` | PR-16 (module) |
| D Visual LEGO & Publishing | PR-20 Photo production (real Runware path) | `lanes/D`, `tb/pr-20-artifact-production` | PR-19 (module) |
| E UX, QA & Deployment | PR-12 Interview web interface (against the service contract that PR-11 implements) | `lanes/E`, `tb/pr-12-interview-interface` | PR-35 (configuration) |

Queue of each lane after its current assignment: A — PR-05, 06, 07; B — PR-10, 11, 13, 14, 15; C — PR-18; D — PR-21 … PR-28; E — PR-29 … PR-36.

## External blockers (owner side)

- Live Runware calls need the key in an environment outside the repository (first live gate: PR-07). Nothing live has been run.
- G2, the real trip, needs the owner's real photographs (before PR-33).
- Deployment needs the server password replaced by a deploy key and a host name for HTTPS (PR-35/36). The configuration of PR-35 (compose file, proxy, release, rollback, backup and restore scripts, timers) is written; before the first real release the owner decides: the visibility of the image package on ghcr.io, the host name, a backup target outside the server, the protection of the `release` environment on GitHub.
- Decisions requested from the owner: `docs/inventory.md`, section 11.

## API models verified, limits, spend (no secrets)

None verified live. Documentation checked 2026-12-05: `google:gemma@4-31b`, `deepseek:v4@flash`, `runware:400@4`, `alibaba:qwen-image@2.1-turbo` match the handoff snapshot (`docs/inventory.md`, section 5). Spend $0.00.

## Test results

- `main` at `19fddaf`: `python -m pytest tests/test_core_refs.py tests/test_contracts.py tests/test_knowledge.py tests/test_architecture.py` → 275 passed (35 + 123 + 70 + 48); full suite in CI, run 47658068857 on the same tree — six checks green; ruff clean; gitleaks on every staged change: no leaks.
- Lanes, as each reported (targeted tests on the development machine; the full suite of each module ran in CI on its draft pull request): PR-08 — 178 tests green; PR-16 — 147, then 386 of the first review's files and a full suite of 1035 passed / 10 skipped (exit 0), then 399 and 404 of the seven files after the second and fourth rounds (exit 0; full suite since then for CI, not local, `docs/evidence/pr-16/README.md`); PR-19 — 415 after its rebase; PR-35 — 44. Each lane runs them against its own test database. The reports of the modules now being written are recorded here when they arrive.
- PR-17, lane C, fix round on `tb/pr-17-literary-writing` after the independent review v1 (6 medium, 9 low; 2026-12-08): the reviewer's two test commands — 250 passed, exit 0, and 303 passed, 1 skipped, exit 0; the full suite on the lane under the shared lock — 1202 passed, 10 skipped, 184 subtests, exit 0 (762.60 s); ruff check and format clean, `makemigrations --check` clean, engineering kit PASS. Fourteen commits `94bbe19` (PR-17) + `aa9f417`…`998befd` (the fix round, one commit per ruling) + the records commit. Every medium and low finding is done or recorded as decided in ADR-0046; evidence `docs/evidence/pr-17/README.md`.
- PR-17, lane C, second fix round, after the independent review v2 (1 medium, 5 low, 10 notes; head before it `e3da24f`): rulings X1–X7, one commit each — `799fc92` (X1 one reader of the quotation marks), `11b3c11` (X2), `098e69d` (X3 the version moves onto the manuscript row), `c62c041` (X4), `d778dfa` (X5), `4b49ac9` (X6), `91e0419` (X7) — plus the records commit. The reviewer's two test commands on the final tree: 255 passed, exit 0, and 303 passed, 1 skipped, exit 0; ruff check and format clean; `makemigrations --check` clean; engineering kit PASS. full suite: not run locally, for CI (one suite started through the wrapper before the rule of 22:10 completed with pytest exit 0). ADR-0046 states the amended decisions; evidence `docs/evidence/pr-17/README.md`, section 7.
- PR-17, lane C, restack round (2026-12-09), after the independent review v4 (0 high, 0 medium, 4 low, 5 notes — merge after the restack): PR-16's fix round (`441dbed`) merged with `--no-ff` (merge commit `2686203`; conflicts resolved by hand in `PROGRESS.md` and `docs/decisions.md` — both sides kept: PR-16's row and ADR-0045, PR-17's row and ADR-0046). Rulings R1–R7, one commit each — `587e42f` (R1 the write aligned with PR-16: stamped snapshots, plan read before the revision, pure check outside the transaction), `638ae6d` (R2 the number of the write is the version of the text; the counter column goes), `c2042b8` (R3 one predicate for the plan in force, at the loop and at the store), `290fe22` (R4 the handlers refuse to run inside a transaction), `8340535` (R5 the shared `unstorable`/`named`; R6 the evidence; R7 the test row) — plus the records commit. The lane's database is rebuilt from zero; `makemigrations --check` clean; ruff clean; kit checks PASS. full suite: not run locally, for CI. ADR-0046 states the amended decisions; evidence `docs/evidence/pr-17/README.md`.
- PR-17, lane C, small round after the restack (2026-12-09; review v5, rulings R8–R10; head before it `18fe5bb`): R8 — one helper for the quoted runs (`contracts.quotes.quoted_runs`) and one threshold (a run of one word with a letter is a quotation, a run without a letter is not), the refusal says what the prompt says, and the sentence is carried by the NEXT VERSION of the writer's prompt (`prompts/next/l5_write.v2.md` via `loader.prompt_next`; the copied prompt never changes, its baseline hash stays; the recorded prompt version hashes the copied text and the next version together) — `db3cd63`. R9 — PR-16's third and fourth rounds merged with `--no-ff` (merge `18fc022`; records keep both sides; the shared rule of `contracts.checks` is one copy; the store's wording stands; PR-16's new handler tests run `transaction=True` here) and the store's words aligned — `04e8203`. R10 — the records name the heads; the version of a unit's text is called the number of the write everywhere. The merge fallout aligned (`660a444`, `04e8203`, `8996d49`): one copy of the shared rule, the store's words, `transaction=True` for PR-16's new handler tests, the `Book` fixture makes the objects and observations a snapshot names, and a deleted trip's read answers None (the handler refused 422 before the first paid call; corrected to 409 in the lows round, R12). Tests on the merged tree, exit 0: the lane's test files (see `docs/evidence/pr-17/README.md`, section 9 for the counts). full suite: not run locally, for CI. The records commit names the head.
- PR-17, lane C, lows round (2026-12-09; review v6 — MERGE, 4 lows, 6 notes; the tree stood clean at `06c177b`, the small round's R13 commit, which had left one test red and ADR-0046 without the mechanism): R13 completed — `6b2f48a` (the hash a stored write is compared with covers the copied file, the separator and the next version; ADR-0046 item 12 records the versions baseline, the separator in the hashed identity, the consequence for the reuse rule, and that a next version is a new file and one baseline line). R11 — `dcbe500` (the two tests of the loop check wrap `write_handlers.write_unit`: the trip moves and the plan is replaced once the FIRST unit of a delivery is stored; one call, 409, one unit stored; seen red with the check deleted — 2 failed, exit 1 — and green restored). R12 — `cb07d56` (the trip in force is read before the plan, as `plan_handler` reads it; a deleted trip is 409 `conflict`, nothing asked). R16 — `39cba84` (the store drops the plan read it did not use; the preview's view pairs the instance's revision with that revision's plan; the dead `Snapshot` re-wrap is gone; an unstamped write snapshot is refused, as the plan's store refuses one; the next version's text and its hash line stand as `06c177b` wrote them — the text first, the hash once). R15 — `f9b4bcb` (the rule's home exports the whole sentence, `contracts.checks.unstorable_message`; the validator and the catalog and knowledge services say it in the same words). R14 — the records: ADR-0046's two stale passages (only the tolerance stays open, with PR-23), the evidence's section 9 with its counts and section 10, the system-message test's docstring (the host writes the separator, not an instruction), `quotes.py`'s three intentional equalities, this row. Tests, exit 0, one pytest process at a time: the thirteen files — 722 passed, 1 skipped; the eight files of the round — 488 passed (see `docs/evidence/pr-17/README.md`, sections 9 and 10). ruff check, ruff format --check, `makemigrations --check --dry-run` exit 0. full suite: not run locally, for CI. The records commit names the head.
- Gates: offline G0 not run (the offline end-to-end run is PR-31) / live Runware G1 blocked (no live call yet) / real trip G2 blocked (photo set not provided) / art provider G3 not run / artistic review G4 not run / POD G5 out of scope / deployed G6 blocked (PR-35/36).
- No claim of security is made from the scan hook of the development environment: it reported an incomplete scan before every commit; its full audit has not been run.

## Decisions/deviations

`docs/decisions.md`, ADR-0001 … ADR-0032, ADR-0045 in the fix round of PR-16 (one job, one plan, one paid call; check first, pay second; what carrying means; the refusal list of an unsatisfiable snapshot; the trigger on the plan's tables; the twelve-key rule and the path/URL refusal; the compaction floor), and ADR-0046 of PR-17 (the writing of L5 checked before it is paid for, and every write carries the version of the text). New since PR-02: references resolved by their owners, contracts and prompts imported and hash-checked, evidence written once, and the interfaces of the parallel lanes (0032). Fixed by the Lead for the contract-first work, without an ADR: the service contract of the interview (`interaction`, `answer`, `story`, `stop`, `resume`, `state`), which PR-12 shows and PR-11 implements; the handler protocol of jobs (`travelbook/jobs/interface.py`) and the completer of the gateway (`travelbook/gateway/interface.py`). Deviations from the handoff's defaults, all recorded and reported to the owner (`docs/inventory.md`, section 10a): fonts fetched at build time (ADR-0004); pypdfium2 as the rasteriser (ADR-0005); maximum reasoning effort on the owner's instruction (ADR-0016); CI as the authority for image and broker tests (ADR-0013); a low-level `catalog` module added to the suggested apps (ADR-0014). Contract rulings: ADR-0015.

## Next precise action

1. PR-10 (the race in a test of the local helper): CI, squash merge.
2. Draft PR #6: the production smoke job of the deployment module after its fix; then the remaining findings of that branch.
3. Lane A reports PR-04: rebase onto `main`, targeted tests, one independent review, pull request, CI, squash merge; then PR-05 starts from the tip of PR-04.
4. Lanes B, C, D, E report PR-09, PR-17, PR-20, PR-12: same procedure for each, next assignment each; every module is merged only in the order of the index.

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
