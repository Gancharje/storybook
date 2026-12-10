# Decisions

Architecture decision records for TravelBook. Each record states a decision that
was taken in this repository; later PRs add records instead of rewriting old
ones. A record is amended only with a dated "Amended" note. Product behaviour is
not decided here: it is fixed by the normative specification and contracts (see
`AGENTS.md`).

Format: **Status**, **Context**, **Decision**, **Consequences**.

---

## ADR-0001 — One technical baseline, kept outside the repository

*Status: accepted (PR-00)*

**Context.** Several handoff versions exist on disk. The full package contains
third-party reference material and the owner's material that must not be
published.

**Decision.** Handoff v1.4 ZCode is the single technical baseline. It stays
outside the repository; its address is the user-level variable
`TRAVELBOOK_HANDOFF_DIR`. The repository keeps only hashes
(`docs/handoff-baseline.sha256`, a sha256sum-format file): the archive, the agent kit that was copied,
the runtime prompts, the schemas and catalogs, the synthetic examples and the
specification chapters. When a later PR needs owner-authored content from the
package (runtime prompts, schemas, catalogs, synthetic fixtures), it copies that
content with a hash check and provenance, never the reference archive.

**Consequences.** A new session needs the external package to verify copies
against the baseline. Reference research and the v0.3 archive are never pushed.

## ADR-0002 — Stack pins

*Status: accepted in principle (PR-00); locked in PR-01 (`uv.lock`, ADR-0018)*

**Amended (PR-01).** Two packages were added to the list of the decision:
`whitenoise` 6.12.0 (serves static files from the application; MIT) and
`coverage` 7.18.0 (development only; Apache-2.0). All other pins resolve exactly
as named, together, on Python 3.12.

**Context.** The specification requires Django 5.2 LTS on Python 3.12 and
verified, locked versions rather than "latest".

**Decision.** Django 5.2 LTS line (latest patch 5.2.20 on 2026-12-05), Python
3.12, PostgreSQL 16+ (17 in containers), Celery 5.7 with Redis 8, psycopg 3,
Pillow 13, pydantic 2 and jsonschema 4 for local validation, reportlab 5 with
svglib 2 for the PDF renderer, pytest 9 with pytest-django 4, Ruff, Gunicorn.
The OpenAI SDK is used only as an HTTP client for Runware's OpenAI-compatible
endpoint, with its automatic retries disabled. Full pins were locked in PR-01
after resolving them together on Python 3.12 (`uv.lock`: 91 third-party
packages with hashes for all platforms, plus the project itself, which is not
built and has none). The same lock is installed in the Linux image by the
CI `docker` job, so a version that resolves on Windows but not in the image
fails that job and not a later deployment.

**Consequences.** Upgrades are deliberate PRs. The newest major Django (6.1) is
not used because the specification names the 5.2 LTS line.

## ADR-0003 — Local test database: a private PostgreSQL cluster

*Status: accepted (PR-00)*

**Context.** Transaction and race tests need real PostgreSQL; SQLite is not
acceptable for them. The development machine has PostgreSQL 16 installed as a
service with SCRAM authentication and no development role; there are no
administrator rights to change that.

**Decision.** Tests run against a private cluster created with the shipped
`initdb` in a local data directory, on a port separate from the system service,
started and stopped by a project script. The system service is never touched.
Redis is not installed locally: broker and worker-restart tests run in GitHub
Actions with real Redis and PostgreSQL containers.

**Amended (PR-00).** The private cluster on Windows runs with the `C` locale
(`C.UTF-8` is not a valid locale there), so server-side case folding is
ASCII-only locally while CI and production use a UTF-8 locale. Application code
must not depend on database case folding of non-ASCII text; such behaviour is
verified in CI.

**Consequences.** Race tests can be run locally before pushing. CI remains the
authority for broker behaviour and locale-dependent behaviour (ADR-0013).

## ADR-0004 — Fonts: SIL Open Font License, fetched at build time, pinned

*Status: accepted (PR-00). Deviation from the letter of the specification, reported to the owner*

**Context.** The typography needs Noto Serif and Lato. Font files must not be
bundled in the repository or the handoff, and renders must be identical on the
developer machine, in CI and in the server image. The specification and the
PR-01 card say "install through system packages".

**Decision.** A single fetch script downloads the eight static TTF files from
the official repositories at fixed commits, verifies SHA-256 and stores them
under `TRAVELBOOK_FONT_ROOT` (never committed). Docker and CI call the same
script, so no platform package differences can change metrics.

**Deviation.** This differs from "system packages" for two reasons: the Windows
development machine has no system packages for these fonts, and distro builds
differ from upstream in version and hinting, which would change line breaks
between environments. The intent of the rule — licensed fonts, no files bundled
— is kept. The owner may ask for distro packages in the server image instead.

| File | Repository and commit | SHA-256 |
|---|---|---|
| `Lato-Regular.ttf` | google/fonts `f3b885d5590e307e02542f1a724cec55d567fdaa` (`ofl/lato`) | `d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251` |
| `Lato-Bold.ttf` | google/fonts `f3b885d5590e307e02542f1a724cec55d567fdaa` | `8a0aace75d33794eece4b28187bfc1df0bbd2888b5d8a56e01788c8d65d16be1` |
| `Lato-Italic.ttf` | google/fonts `f3b885d5590e307e02542f1a724cec55d567fdaa` | `e399c44efe1387100531d26c7e4800c5d12251b890d6654a3098c7c679cb1786` |
| `Lato-BoldItalic.ttf` | google/fonts `f3b885d5590e307e02542f1a724cec55d567fdaa` | `62c1b7f0d2e74b45960154c3520efc337b553db0961bfdc950d5618334596cc8` |
| `NotoSerif-Regular.ttf` | notofonts/noto-fonts `88da0baa7d1054eca186edb439c97449bfe7b8dd` (`hinted/ttf/NotoSerif`) | `c8f669ceb2c9c60ccf55198b305e08a997ffca79a38cc7eeb551e643cbe66505` |
| `NotoSerif-Bold.ttf` | notofonts/noto-fonts `88da0baa7d1054eca186edb439c97449bfe7b8dd` | `3b2086a869bcded2aeb4416fc281ceec9d6ce3c06756cda19f8f763636204e7d` |
| `NotoSerif-Italic.ttf` | notofonts/noto-fonts `88da0baa7d1054eca186edb439c97449bfe7b8dd` | `0ea81d6b54fc8aa5dff0fd6ebe7cfa431e9e6cf747a8d4aa33581fa0aaccffea` |
| `NotoSerif-BoldItalic.ttf` | notofonts/noto-fonts `88da0baa7d1054eca186edb439c97449bfe7b8dd` | `4fb8737145b4a503d548af4b517afdfc532e44a96ac15378257e825741334eec` |

Each pinned download was compared byte for byte with the file first fetched
from the default branch. Licenses: `ofl/lato/OFL.txt` and the notofonts
`LICENSE` file are fetched alongside and their attribution is listed in the
release documentation.

**Consequences.** Build, CI and deployment need network access to GitHub once
per build. Missing or altered fonts fail the build instead of silently
changing line breaks.

## ADR-0005 — PDF rasteriser: pypdfium2

*Status: accepted (PR-00). Within the specification ("PyMuPDF/poppler as compatible")*

**Context.** Page thumbnails, contact sheets and print QA need to rasterise
the rendered PDF inside the product (the preview serves authenticated
thumbnails).

**Decision.** Use pypdfium2 (BSD-3-Clause / Apache-2.0). PyMuPDF is AGPL and
poppler is GPL; shipping either in the product would impose copyleft terms.

**Consequences.** No additional system package in the image. Glyph and
text-extraction checks use pypdf and fonttools (QA only).

## ADR-0006 — Repaired MCP servers in ZCode

*Status: accepted and verified (PR-00)*

**Context.** Context7 and Playwright both failed with a connection timeout.
Logs showed both connections failing after 30.4 s, the default `timeoutMs` of
30 000. A direct measurement gave the cause: the server started through
`npx -y` answered `initialize` after 49.4 s, and resolving the Playwright
package alone took about 6 s before any browser launch.

**Decision.** Context7 uses the remote HTTP endpoint
(`type: http`, `timeoutMs: 60000`). Playwright is installed locally, pinned to
`@playwright/mcp` 0.0.86 (official microsoft/playwright-mcp package, Apache-2.0)
and started directly with Node and the installed Chrome in headless, isolated
mode. Both verified with real calls (library lookup; navigation and screenshot).

**Consequences.** `@latest` is gone: upgrades are a deliberate version bump. The
servers attach to running sessions only after `/reload`.

## ADR-0007 — No additional ZCode plugins

*Status: accepted (PR-00)*

**Context.** The owner asked for an evaluation of the official marketplace for
plugins that would materially improve the implementation.

**Decision.** The 75 plugins of the official marketplace were listed and
filtered by the owner's focus areas; the candidates were read. None installed
additionally. Already enabled: `github` (pull requests and Actions), `mimosa`
(local security guardrails), `computer-use`, and the built-in `browser-use`,
`pdf`, `documents`, `presentations`, `spreadsheets`, `image-search`,
`skill-creator` and `zcode-guide`. The built-in `design` plugin was declined:
it is a workflow for standalone HTML design files, while the product UI is
server-rendered Django templates with minimal JavaScript; its design-review
references can be read without enabling it if PR-12 needs them.

**Consequences.** No plugin hook can alter project sessions or read project
secrets beyond what the owner already enabled.

## ADR-0008 — One shared live-budget ledger

*Status: accepted (PR-00)*

**Context.** Paid calls are authorized up to $5.00 in total, with stage caps,
and the limit must survive PRs, sessions, project deletion and deployment.

**Decision.** `docs/budget-ledger.json` is the canonical development ledger:
aggregate amounts only, with stage counters that must equal the sum of their
entries in both directions, and totals that must equal the sums over stages.
The CI kit check enforces the arithmetic and the cap; only the owner may change
the caps. The application's own transactional ledger (PR-07) reserves and
settles per call and reports into this file for every live test, local or
deployed.

**Consequences.** A live test without a ledger entry is a process violation. The
file never contains prompts, photos, keys or personal data. The deployed smoke
test draws from a remaining stage or the reserve: deployment creates no budget.

## ADR-0009 — Secrets handling

*Status: accepted (PR-00)*

**Context.** The repository is public. CI must run offline.

**Decision.** Secrets live only in git-ignored local environment files on
developer machines and servers, and in GitHub Actions secrets for the deploy
workflow (PR-35). Pull-request workflows receive no secrets. `.env.example`
ships with blank values. The agent scans the staged tree and the full history
with Gitleaks before each push and records the scan in the pull-request
description; CI scans every pull request's commits again. A leak stops the
push; the owner rotates the credential; deletion from public history is never
claimed.

**Consequences.** The Runware key file supplied by the owner is copied into the
local environment only in PR-07, after the budget guard exists.

## ADR-0010 — Server access policy

*Status: accepted (PR-00)*

**Context.** The VPS password reached the agent as a file, so it must be
treated as exposed.

**Decision.** PR-00 made one readiness check only (TCP reachability of the SSH
port). Before deployment (PR-35) a dedicated deploy key is created, key login is
verified, the transmitted password is rotated, and password login is disabled
only after key access is proven. The control-panel credentials are not used
unless the owner asks for it. Server address, domain, hosting details and
credentials never enter the repository or its documents.

**Consequences.** Deployment needs the owner for the password rotation once.

## ADR-0011 — Repository rules: one squash commit per PR

*Status: accepted (PR-00)*

**Context.** The delivery contract requires branch → pull request → green CI →
one squash commit per completed PR, no direct pushes to `main`, no force
pushes.

**Decision.** Merge commits and rebase merges are disabled; branches are deleted
after merge; the squash subject is the pull-request title (`PR-XX: …`). A
repository ruleset protects the default branch: pull requests required with no
mandatory approvals, the CI checks `engineering-kit` and `secret-scan` required
and required to be up to date, linear history, no force pushes, no deletion, no
bypass. New required checks are added to the ruleset as CI grows (PR-01).
GitHub Actions must be pinned to full commit SHAs.

**Consequences.** Every change, including documentation, goes through a pull
request with passing checks. The owner may add a bypass later; this project
does not add one.

## ADR-0012 — Engineering kit from the handoff, linked at workspace scope

*Status: accepted (PR-00)*

**Context.** The handoff ships `AGENTS.md`, eleven Skills and five subagent
definitions to be installed, not regenerated.

**Decision.** They were copied verbatim with the handoff's installer (dry run,
then apply; byte-identical; idempotent). In the ZCode workspace that contains
the repository as a subfolder, the workspace-level Skills and agents folders are
links to the repository copies, so the repository remains the single source.

**Consequences.** Skills were discovered and load-tested in the running session;
subagents attach after `/reload` or in a new session.

## ADR-0013 — CI is the authority for machine tests

*Status: accepted (PR-00)*

**Context.** Docker is not available on the development machine.

**Decision.** Every PR runs the complete offline suite in GitHub Actions: lint,
unit and integration tests against real PostgreSQL and Redis, migrations, image
build, offline end-to-end. Locally, developers run everything except
image and broker tests. A test that passes only locally does not count.

**Consequences.** Image, Compose and worker-restart behaviour are verified in CI
and again on the server in PR-36.

## ADR-0014 — Django modular monolith layout

*Status: accepted (PR-00); implemented in PR-01, the import rules are enforced by ADR-0024*

**Context.** The specification fixes a Django modular monolith with five runtime
roles and forbids microservices, generic repositories and extra semantic
layers.

**Decision.** The layered module map, dependency rules, state machine, revision
membership, job and paid-call lifecycles and the failure matrix are defined in
`docs/architecture-review.md`. Domain logic lives in application services that
own transactions and authorization; views, forms and Celery tasks are thin;
adapters own all I/O; the gateway never mutates domain data. The suggested app
list is extended by one low-level module, `catalog`, which holds the static
component registry and the request and component records, so that L1–L5 can
write requests without depending on the producers.

**Consequences.** Structural changes go through a new record in this file.

## ADR-0015 — Rulings on contract ambiguities

*Status: accepted (PR-00); each ruling is reversible and assigned to a PR*

**Context.** An independent pass found one narrow conflict and several
ambiguities between the contracts and the text specification
(`docs/architecture-review.md`, section 14).

**Decision.** The rulings of section 14 apply, in particular: component types
offered to a layer are the catalog activation intersected with the evidence
available at that layer; a text request from L1–L4 must quote a cited answer or
repeat a cited claim's label or value exactly; the answer status `not_tried` is
added to reconcile two lines of the specification; capacity bands are measured
from the template library.

**Consequences.** No schema is edited. The I04/I09 period gap is reported to the
owner as a contract gap and handled conservatively until answered.

## ADR-0016 — Reasoning effort of the development agent

*Status: recorded (PR-00). Deviation from the handoff's default, on the owner's instruction*

**Context.** The handoff suggests high reasoning effort for architecture, prompt
and security decisions and normal effort for repetitive work. The owner
instructed the agent to use the maximum supported reasoning effort for complex
architectural and intellectual tasks.

**Decision.** The owner's instruction prevails: maximum effort for this project.
The effort is a session setting chosen by the owner in the interface; the agent
cannot read or change it from inside the session.

## ADR-0017 — Independent reviews while subagents are not yet attached

*Status: accepted (PR-00), applies to PR-00 only*

**Context.** The project's read-only reviewer subagent attaches to a session
only after `/reload` or in a new session. The specification says not to dispatch
it when its tool allowlist is not enforced.

**Decision.** The PR-00 review was performed by a general-purpose subagent with
the reviewer definition applied and without any secret-bearing context; it is
labelled "independent, tool allowlist not enforced". From PR-01 on, reviews use
the project subagents after the owner reloads the session.

**Consequences.** The findings of that review were fixed before the merge and
are summarised in the pull-request description.

## ADR-0018 — Locked dependencies, installed by uv

*Status: accepted (PR-01)*

**Context.** ADR-0002 names the stack to lock; the specification requires
verified, locked versions. The development machine is Windows, the image and CI
run Linux, so one lock must cover both.

**Decision.** `pyproject.toml` holds exact versions; `uv.lock` (uv 0.13.8,
required by `[tool.uv]`) holds hashes for all platforms. `uv sync --locked`
installs exactly the lock, in development, in CI and in the image, and fails
when `pyproject.toml` and the lock disagree. The project itself is not built
into a wheel (`package = false`): Django finds it from the working directory.
Development tools (pytest, Ruff, Bandit, pip-audit, coverage, pypdf, fonttools)
form the `dev` group and never enter the image. Celery is required with its
`redis` extra: the broker runs on the Redis transport, and kombu declares what
that transport needs (the `packaging` module) only in the extra. The extra
also ties two versions to kombu 5.7.0, which requires `packaging==26.3` and
`redis>=6.4,<9` for it: neither moves without kombu.

**Consequences.** An upgrade is a deliberate change of both files. A version
that resolves on one platform but not the other fails the lock, not a later
build. A dependency that only an extra names is invisible in development when
a tool of the `dev` group brings the same module: the first CI run of the
image showed it, the worker there died on `ModuleNotFoundError: packaging` as
soon as it opened the broker, while the same worker started everywhere a
development package was installed. The `test` job therefore starts a worker
from an environment without the `dev` group (ADR-0023).

## ADR-0019 — Settings profiles and validation at start-up

*Status: accepted (PR-01)*

**Context.** The configuration names of the specification are a stable
interface. A wrong configuration must not be discovered on the first request or,
worse, on the first paid call.

**Decision.** `travelbook/settings/base.py` reads every value from the
environment and defines all names of the specification with the documented
defaults. A relative path resolves against the project root. Three profiles
build on it: `local` (debug on by default, a random signing key kept in the
ignored `var/` directory, the only profile that reads an untracked `.env`, which
never overrides a real variable), `production` (debug off, secure cookies, TLS
through the reverse proxy) and `test`. A process that was never told which
profile to use does not get the development one: the WSGI and Celery entry
points default to the production settings, which refuse to start without a
signing key; only the command line (`manage.py`) defaults to `local`.
`travelbook.core.config.validate_settings` runs when Django starts, in every
process, and refuses to start on: a missing signing key; outside debug a key
that is short, a pattern (fewer than 16 different characters) or a known
placeholder, the one the local profile generates included; no allowed hosts
outside debug, or a wildcard, a leading-dot pattern, a port number or a bare
IPv6 address in them; an unknown mode; a paid mode without key, budget or model
configuration file, or, outside the production profile, without
`DEV_TOTAL_BUDGET_USD` (the development authorisation, which the project budget
may not exceed); a budget that is not a finite plain decimal, is negative or
lies above the development cap; a cap above the owner-approved ceilings (200
photos, 80 book pages); private storage inside a served directory; a production
profile without TLS settings. Money is read as `Decimal`, written without an
exponent; an unset `PROJECT_BUDGET_USD` means that live calls are blocked. The
model file is checked for existence here; its contents are verified from PR-06
on, when the gateway loads it.

**Consequences.** A new rule is a new test in `tests/test_settings.py`. The
deployment checklist (`manage.py check --deploy`) is evaluated in PR-35.

## ADR-0020 — Health and readiness endpoints

*Status: accepted (PR-01)*

**Context.** Containers and the release script need probes. Probes must be
cheap, must return in bounded time and must not disclose users or configuration.

**Decision.** `GET /healthz` is liveness: it answers as long as the process
answers. `GET /readyz` is readiness: the database answers a query and the
private storage directory exists and is writable; otherwise it answers 503. The
broker is reported (`ok` or `error`) but does not decide readiness: pages are
served without it, and the reconciler (PR-05) re-enqueues what the broker lost.
Every check is bounded in time, so that a service that hangs cannot hold every
worker: the probe opens a database connection of its own, exactly as the
application would, with the application's connect timeout
(`DB_CONNECT_TIMEOUT`, 5 seconds) and a statement timeout of 2 seconds, and it
asks the broker once, with a 2 second socket timeout and no retry.
`readiness()` returns within ten seconds whatever the services do. The body
carries check names and `ok`/`error` only; details go to the log as an
exception class name. Both answers carry `Cache-Control: no-store`. The
production profile redirects plain HTTP to HTTPS; the two probes are exempt
(`SECURE_REDIRECT_EXEMPT`), because a container health check speaks HTTP on the
private network and would otherwise be answered with a redirect.

**Consequences.** The web health check of the Compose stack and CI call
`/readyz` and wait longer than ten seconds; the worker is checked with `celery
inspect ping`. The release script (PR-35) uses both endpoints.

## ADR-0021 — A custom user model from the first migration

*Status: accepted (PR-01)*

**Context.** Django cannot replace the user model after migrations depend on
it. Accounts, invitations and the sign-up gate are implemented in PR-02.

**Decision.** PR-01 creates `accounts.User` as a minimal `AbstractUser`
subclass and sets `AUTH_USER_MODEL`. It adds no field and no credential;
sign-up, login and the invite gate are PR-02.

**Consequences.** Later PRs extend the model with ordinary migrations. The
test suite checks that the stock `auth_user` table is never created.

## ADR-0022 — Image and Compose layout

*Status: accepted (PR-01); the production overlay follows in PR-35*

**Context.** The specification asks for default Compose services (web, worker,
postgres, redis), one image for web and worker, health checks, named volumes and
an init migration command, a non-root container and pinned dependencies.

**Decision.** One multi-stage `Dockerfile`: uv and the Python base image are
pinned by digest; dependencies are installed from the lock in a separate layer;
the eight fonts are fetched by `tools/fetch_fonts.py` at build time (ADR-0004)
and baked into the image. The build context is an allowlist (`.dockerignore`):
only the application, the entry point, the font fetch, `manage.py`,
`pyproject.toml` and the lock reach the image; of `tools/` the one file
`fetch_fonts.py`, because re-including a directory would take every file in it.
The CI `docker` job asserts the content of `/app`. Code and dependencies belong
to root; the process runs as user `travelbook` (uid 10001) with the production
profile. `deploy/entrypoint.sh` collects static files for the web process and
checks that migrations are applied before a worker starts. `compose.yaml` runs
`postgres` and `redis` without public ports, a one-shot `migrate` service that
web and worker wait for, and binds the application port to the host loopback
only; Redis keeps an append-only file and never evicts. A container receives
only the variables that `compose.yaml` names, interpolated from the environment
or the untracked `.env`: nothing else of a development `.env` reaches a
production-profile container, and the font root of the image is set explicitly.
The web health check calls the readiness probe with host `127.0.0.1`, so that
host is always added to `ALLOWED_HOSTS`. The worker's health check is
`celery inspect ping`: it starts a second Celery client that waits up to ten
seconds for the worker's answer, so the probe has twenty seconds of its own,
thirty seconds of start period for a worker that is still booting, and three
consecutive failures make the container unhealthy. A container that has exited
is reported by Docker as unhealthy, not as stopped: "unhealthy" a few seconds
after a start means the process died, and its own output says why. Stop grace
periods exceed the graceful timeouts of the processes (web 45 s, worker
300 s), so a running job has five minutes to finish instead of being killed
mid-call; task time limits are set with the first tasks (PR-05). Images for
PostgreSQL 17, Redis 8 and uv are pinned by digest as well.

**Consequences.** The image cannot be built on the development machine (no
Docker, ADR-0013); the CI `docker` job is the authority and builds and runs the
whole stack on every pull request. Gunicorn's `--forwarded-allow-ips` is left at
its default (loopback inside the container): which proxy address may set
`X-Forwarded-Proto` is decided with the reverse proxy in PR-35.

## ADR-0023 — CI jobs and required checks

*Status: accepted (PR-01)*

**Context.** The specification requires offline CI on every pull request: lint,
migrations, tests, image build, secret scan.

**Decision.** Six jobs, none with a secret or a live provider call (package
registries, the font host and the advisory databases are reached over the
network): `engineering-kit` and `secret-scan` (unchanged), `lint` (Ruff,
Makefile), `security` (licence check, pin check, Bandit, pip-audit over the
lock), `test` (PostgreSQL and Redis service containers, migrations, pytest with
coverage; its management commands run with the test profile; a worker started
from a second environment installed without the `dev` group, with the
production settings, must answer `inspect ping` against the Redis service) and
`docker` (build, unprivileged user, the content of `/app` equal to what the
allowlist names, refusal without a signing key, full Compose stack with the
default TLS settings and the probes asserted on their body). Since PR-02 the
`docker` job also requires that `/app` holds what a page needs besides Python
(templates, stylesheet, migrations), and that the stack, with the production
settings, makes no account without an invitation but one with the code of
`createinvite`, which is not printed (ADR-0027). The two secrets of
the stack are generated once per `docker` job, masked in the log and handed to
the three steps that follow; when the stack fails to start, the state of every
container and the logs of the migration, web and worker services are printed
before the job fails, and a step that runs after success and failure alike
stops the stack (a job that failed before the secrets step has none to stop).
The PostgreSQL service
container uses trust authentication and is published on the runner's loopback
interface only: it lives for one job and has no credential to leak. uv uses the
interpreter that `setup-python` provides. The workflow can also be started by
hand on any branch (`workflow_dispatch`): that is how a failure path is seen
on purpose, on a branch that is not merged. All six are required by the
ruleset on `main`. Image digests and action commits are recorded in
`docs/image-pins.json` by `tools/check_pins.py --update` and compared offline on
every run: each image reference in `Dockerfile` and `compose.yaml` (`FROM`,
`COPY --from`, `RUN --mount=from=` and `image:`) must carry exactly the recorded
pin, a reference built from a variable or an image outside the record fails,
and every `uses:` line of every workflow file must name a recorded action at a
full commit. Bandit reports medium and higher. The five low findings are kept
and not waived: the import of `subprocess` in `tools/pg_cluster.py`, its uses
with an argument list and no shell (the safe form), and the `ps` it calls by
name for the macOS branch. No waiver exists: the tools that fetch from the
network accept HTTPS only, for redirects as well. The
engineering-kit hygiene scan covers application code, tests and the build files
as well. In source, where a message names a credential variable as often as a
value follows it, the rule "a named credential has a value" gives way to a
stricter one: a quoted string of eight or more characters assigned to such a
name. Gitleaks, which runs before every push and in CI, looks for high-entropy
strings; a human-chosen password of low entropy is not what it finds, which is
why the hygiene rules exist in addition.

**Consequences.** A new job becomes required when it is introduced. A published
advisory for a locked package fails `security` until the lock is updated.

## ADR-0024 — The import rules are a test

*Status: accepted (PR-01)*

**Context.** The module map of `docs/architecture-review.md` is a layered
graph; a cycle or a shortcut would be invisible in review.

**Decision.** `tests/test_architecture.py` parses every module under
`travelbook/` and follows each import to the module the name really comes from,
so a re-export through another module does not hide its origin, whichever way it
was made (`from x import y`, or `import a.b as c` and then `from x import c`).
It fails on: an import outside the table of the map; an import of another
module's `models`, a module or a package (they are reached through that
module's services), in entry points as well; an import of the task module, of
Celery or of its broker library outside the project files and `jobs`; an import
of a settings, URL or Celery module from domain code; an entry point importing
the provider adapter; a project file importing a domain module other than entry
points and `core`; any project import in a domain package `__init__` (no
re-exports); a dynamic import in domain code: `importlib` (also when imported
from its parent), `django.utils.module_loading`, `__import__`, `exec` and
`eval`; and a project module named in a string literal written out in full
(the `name` of an `AppConfig` class excepted). Imports under
`if TYPE_CHECKING:` do not count; their `else` branch does. The table itself is
checked to be acyclic, and the checker is tested against synthetic imports.
Celery searches only `travelbook.jobs` for a task module.

What the test cannot see, and a review therefore covers: an alias made by
assignment (`Trip = models.Trip`); a module name put together at run time (an
f-string, concatenation); a model named by label
(`apps.get_model("trips", "Trip")`). Relation strings (`ForeignKey("trips.Trip")`)
are wanted: they are how lower layers refer to a model without importing it.

**Consequences.** A change to the module map is a change to this test and to
the architecture review, visible in the same pull request.

## ADR-0025 — Development without Docker

*Status: accepted (PR-01); implements ADR-0003*

**Context.** The development machine has PostgreSQL binaries but no
administrator rights, no Docker and no Redis.

**Decision.** Three standard-library helpers. `tools/pg_cluster.py` creates,
starts and stops a private cluster on `127.0.0.1:5433`: trust authentication on
loopback only, started detached so that it never hangs a console, and a marker
file that makes the tool refuse any cluster it did not create, so the system
service is never touched. Nothing is signalled on the strength of a number:
`pg_ctl stop` signals the process named in `postmaster.pid`, and after a crash
or a power loss that number can belong to any other program. The tool therefore
looks at the process itself and stops it only when it is a PostgreSQL server
started with this data directory; a file that names another process is stale
and is removed by `start`, `stop` and `restart`, and one that cannot be judged
stops the command with an error. On Windows the data directory must consist of
ASCII characters only, unless the system code page is UTF-8: PostgreSQL there
takes its arguments and writes `postmaster.pid` in the system code page, and a
server started in a directory with other characters reports a different path
than the one it was given (observed with PostgreSQL 16); every command refuses
such a directory before it does anything. `tools/make_env.py` writes an
untracked `.env` with generated secrets, readable by the owner only where the
system has file modes; the file is written in one step, and a refresh keeps
every value that is not blank, including variables the example does not name.
It also creates the private storage directory, without which the readiness
probe answers 503. `tools/fetch_fonts.py` fetches and verifies the fonts. Tests
use the private cluster and run Celery tasks in process; the broker itself is
exercised in CI by the Compose stack (the worker health check goes through
Redis), and task code against a broker is tested from PR-05 on.

**Consequences.** Nothing in the application depends on these tools; the image
uses only the font fetch.

## ADR-0026 — Licence verification of the lock

*Status: accepted (PR-01)*

**Context.** The specification requires pinned dependencies with verified
licences. PyPI licence metadata is inconsistent (PEP 639 expressions,
classifiers, free text), and CI must not depend on the network for the check.

**Decision.** `tools/check_licenses.py --update` (maintainer, network) derives
one SPDX expression per locked package from PyPI, refuses to guess where the
metadata is ambiguous and records the result with the SHA-256 of `uv.lock` in
`docs/dependency-licenses.json`. The default mode `--check` (offline, CI job
`security`) fails when the lock changed, a package is missing or a licence is
not on the allowlist. The allowlist admits MIT, BSD (two and three clauses),
Apache-2.0, ISC, PSF-2.0, Python-2.0, MIT-CMU, HPND, Zlib, 0BSD, CC0-1.0 and the
weak copyleft licences MPL-2.0 and LGPL (2.1, 3.0) for unmodified libraries, in
AND/OR combinations; strong copyleft, source-available and unknown licences
fail. Development tools follow the same allowlist. Twelve packages whose
metadata says only "BSD" were confirmed by hand against the licence file in the
wheel; each override in the tool names its version and evidence, so a version
change asks for a new confirmation. A copyleft, source-available or
proprietary licence named without a version next to a permissive one ("MIT AND
GPL", "MIT, CDDL 1.0", "Apache-2.0 WITH Commons-Clause") is refused, not read
as the permissive licence. The metadata fetch accepts HTTPS only, also for
redirects, and bounds the size of a response.

**Consequences.** All 91 locked packages pass (54 runtime, 37 development).
Weak copyleft applies to three runtime libraries used unmodified: `psycopg` and
`psycopg-binary` (LGPL-3.0-only) and `svglib` (LGPL-3.0-or-later). The record
describes the declared licence of each package, not libraries bundled inside
wheels (for example `lxml` bundles `libiconv` under LGPL 2.1, and `pypdfium2`
bundles PDFium); those are listed in the release attribution.

## ADR-0027 — Session authentication and the invitation gate

*Status: accepted (PR-02)*

**Context.** A person signs in locally (spec/00); the API uses the Django
session with CSRF for every state change (spec/02); on the public deployment
registration is by invitation and processing is paid (spec/08, AC34). An
account must not come with default credentials, and nothing anonymous may
reach a paid function.

**Decision.** The Django session is the only way to be authenticated: a name
and a passphrase of the person's own choice, checked against Django's four
standard rules (length, likeness to the account, common passphrases, only
digits). The likeness is judged against the name and the address of the
account being made: the rule needs them, and a passphrase that repeats either
is refused. There is no default account and no generated passphrase shown to
anybody. The session cookie is `HttpOnly`; both cookies are `SameSite=Lax`
and, in production, `Secure`; the production profile refuses to start unless
`SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_HTTPONLY`
are set. An address is refused when it is longer than 254 characters, what
the record holds — the validator of Django alone would take 320. Signing in
and signing up give the session a new key;
signing out is a POST that flushes the session; a `next` address of another
site is never followed. On the sign-up page the account is made only after
the form was found valid — a field the browser got wrong stops it before
anything exists — the page is never kept by a cache, and spaces belong to the
passphrase as it was typed.

`SIGNUP_MODE` is a property of the settings profile and is checked at
start-up: `open` in local development and in tests, `invite` in production,
where the profile fixes the value and reads nothing from the environment. A
production profile with any other mode refuses to start. Every way of making
an account that a request can reach — the sign-up page now, an endpoint
later — calls `accounts.services.sign_up`; the gate is in that function and
nowhere else. Django's own management commands (`createsuperuser`,
`changepassword`) stay what they are in every Django project: the operator's,
on the server, and reachable by no request.

An invitation is a 256-bit random code. `python manage.py createinvite` prints
it once; the database keeps its SHA-256, the moment it expires
(`INVITE_VALID_DAYS`, 14 by default) and, after use, the moment and the
account. The code is redeemed inside the sign-up transaction under a row lock
(`select_for_update`), so two sign-ups presenting one code at the same moment
give one account, and a sign-up that is refused after taking the code — a
name that is taken — leaves it unused. An unknown, a used and an expired code
give one sentence.

**Consequences.** Nothing limits how often the sign-in and sign-up forms can
be posted yet: the abuse protection and the invitation throttle of the
handoff (PR-30) add it, and the deployment does not pass without it (AC34).
Nothing in the application recovers a passphrase: the specification names
none and there is no mail transport. A person who loses one asks the owner,
who resets it on the server with `changepassword`. An email address is
optional and nothing in this pull request uses it. The owner issues
invitations on the server, through the command, one per person.

## ADR-0028 — The trip and its revisions; ownership is applied in the services

*Status: accepted (PR-02)*

**Context.** Everything of a trip belongs to one person; a person must never
see, reach or change a trip of somebody else, and the answer to such an
attempt must not tell whether the trip exists (spec/02, AC02). The limits of
processing are approved by the owner and snapshotted per revision (spec/02,
architecture review, sections 3 and 5).

**Decision.** `Trip` has a UUID primary key, the owner (protected: an account
with trips is not deleted by a cascade), an optional name of at most 120
characters without control characters and without anything that cannot be
stored as UTF-8, the language (`en` or `ru`), the phase, the stage status,
`current_revision`, `consent_at`, and `active` together with `deleted_at`
under a check constraint that makes "active" mean exactly "not deleted".
`Revision` is written when it comes into being and not after: its number is
unique per trip and at least 1, it names its reason, and it holds a snapshot
of every limit of a trip in force when it was made (`trips.limits`, schema 1;
the attempt, concurrency and call caps of the worker are not part of it).
Saving a revision that exists is refused by the model; a bulk update of the
table is not stopped by that, and no code of this project makes one. A service
writes the trip and the revision of its number in one transaction; nothing in
the database ties `current_revision` to a row. The asset count and the prompt,
model and configuration versions are added to it by the pull requests that
introduce them.

A trip comes into being only with consent given as the JSON value `true`;
`consent_at` records the moment. Without consent there is no row to attach
paid work to.

Ownership is applied in the services (`trips.services`) and nowhere else:
every function takes the user and filters by owner and `active` itself; no
entry point filters or passes a queryset along. A trip that is foreign,
deleted or unknown is one answer, 404. A caller without a session is 401
where the API answers, and 404 where a link must tell nothing (the file
route). The list of a person's trips costs one query and is ordered by the
query itself — by the moment of the last change, newest first, then by the
id — on an index over the owner, `active` and that moment.

**Consequences.** Nothing moves a trip between phases yet: the transition
table of the architecture review (section 4) is implemented by the services
that first move a trip (PR-04, PR-05). Deletion comes with PR-30; the model
and the queries already keep a deleted trip out of every answer. Results are
stamped with a revision, and a revision is guarded against a stale writer,
from PR-05 on. Nothing caps the number of trips of an account: abuse
protection comes with PR-30. A constant that an entry point needs (the name
limit) lives in `trips.rules`, apart from the models, because the import
rules forbid an entry point to read another module's `models` (ADR-0024).

## ADR-0029 — Private storage and the owner-checked file route

*Status: accepted (PR-02)*

**Context.** Originals, proxies, derivatives, generated art and PDFs are
private (spec/06): unauthenticated visitors and other accounts cannot reach
them (AC02, AC34), there is no public media path, and keys are made by the
server, never by a client or a model.

**Decision.** `core.storage` makes and parses keys:
`<trip id>/<category>/<uuid>.<suffix>`, with the categories `original`,
`proxy`, `derivative`, `thumbnail`, `art` and `pdf`, and the suffixes `jpg`,
`jpeg`, `png`, `webp` and `pdf`, each with one fixed content type. One
regular expression is matched over the whole key and admits no dot, no doubled
slash and no other shape — not a final newline either; a category or a suffix
outside the lists is refused. No function of the module returns a URL.

`PrivateStorage` is the interface (`save`, `open`, `delete`, `exists`);
`LocalStorage` is the first backend: below one root (the private directory of
PR-01), each directory and each file readable by the owner only where the
system has file modes. A file is written under a temporary name in its final
directory, flushed to disk and moved into place with `os.replace`, so a
reader never sees a half-written file and a failed write leaves nothing under
the final name. A path that is a symbolic link, or that resolves outside the
root, is refused before anything is opened (a link on the way that leads
inside the root is followed: it takes write access to the storage to put one
there). The interface keeps the backend
out of the rules that use a stored file; which backend is constructed is
decided by the service that opens or writes one — `open_private_file` today.

A file is reached only through `trips.services.open_private_file`: it finds
the caller's active trip (404 otherwise), requires the key to lie in the
namespace of that trip, and only then opens it. The page route
`/trips/<uuid>/files/<path:key>` answers `GET` and `HEAD` only, as an
attachment, with `X-Content-Type-Options: nosniff`,
`Content-Security-Policy: default-src 'none'` and `Cache-Control: private,
no-store`. A visitor without a session
gets 404, not a redirect to the sign-in page, so that a link to a private
file tells nothing to anybody. The route goes by key on purpose: the routes
of later pull requests (the PDF of a publication, a page thumbnail) name
their file and end in the same function.

**Consequences.** The check and the open are two steps; on a disk used by the
application alone nothing changes between them. An object-storage backend
would have to make the check and the read one operation — a pre-signed URL
is never handed out — and the deployment stays on one host until then.
Nothing in this pull request stores a file on a person's request: upload
validation (magic bytes, decoder, size and pixel limits) comes with PR-04. A
file that cannot be read is logged by the kind of failure alone.

## ADR-0030 — One error shape for the API, HTML for pages, the log for causes

*Status: accepted (PR-02)*

**Context.** The specification fixes the errors of the API as
`{code, message, details, retryable, job_id?}` with their status codes
(spec/02), forbids raw exceptions in an answer, and makes an inaccessible
object 404. A 500 that says nothing to the person has to say everything to
the operator. Outside debug mode Django's default log configuration writes
the exception of a request nowhere: to the console in debug only, otherwise
to the administrators by mail, of which there are none.

**Decision.** `core.errors.ApiError` carries a code, a message, a status,
`details`, `retryable` and an optional job ID; a factory makes each status
with its fixed code and message (`invalid`, `unauthenticated`, `forbidden`,
`not_found`, `method_not_allowed`, `conflict`, `too_large`,
`unprocessable`, `throttled`, `internal_error`). `details` is `null` or an
object that names fields and says why. A service raises the error; it does
not render it.

`api.http.ApiView` is the base of every JSON endpoint. A request without a
session is 401 in that shape, never a redirect. Every `ApiError`, `Http404`
and `PermissionDenied` that leaves a view becomes that shape — by the base
class itself, wherever an endpoint is mounted — and every answer carries
`Cache-Control: private, no-store`. A method the view does not have is 405
with `Allow`. The CSRF middleware runs before the view, so a state change
without a token is 403 `csrf_failed`, through the configured failure view.
The first answer sets the CSRF cookie, which the script of a page sends back
with a state change. A body must be a JSON object sent as
`application/json`; anything else is 400 — a body nested deeper than the
decoder goes included, and an integer with more digits than it reads. What
the server itself refuses is answered by the handlers of the root
configuration, in the same shape: a body over `DATA_UPLOAD_MAX_MEMORY_SIZE`
is 413 `too_large`, whether the view or the CSRF middleware reads it, and a
request Django would not read is 400; each is one line in the log. A created
trip is answered with 201 and its `Location`. The endpoint catches nothing
else: a mistake of the server's own is a 500 whose traceback the log has, not
a 400 that would hide it, and a security event Django reports from inside an
endpoint (`SuspiciousOperation`) is left to Django — 400 through the handler,
and a line in the log that names where it happened.

The root URL configuration names the handlers for 400, 403, 404 and 500
(`web.errors`): the error shape under the prefix of the API — from `/api` on,
with a version or without — and an HTML page elsewhere. The prefix is read
from `path_info`, which leaves a script name out as the router does. The
pages say the same to everybody, and they read neither the session nor the
database (they leave out the session block of the common layout): the page of
a 500 still renders when the database is the failure. They look up no
stylesheet either and carry a small style of their own: in production the
stylesheet is found through a manifest that a broken release can leave
stale, and an error page has to render then as well. The pages of the trips
turn what the trip service refuses as "not for you" into one 404 page, the
list like the others. An unexpected failure is
500 `internal_error`, `retryable`, with a message that names nothing.

`LOGGING` in the settings puts one handler on the standard error stream of
every profile: `django.request` at `ERROR` — the exception of a failed
request, with its traceback — `django.security` at `WARNING` (what Django
reports as a security event: a host that is not allowed, a failed CSRF check
and a body over the limit of the server) — and `travelbook` at `INFO`, on a
root logger at `WARNING`. The handler sits on the root logger because the
worker replaces the handlers of that logger with its own: one line per event
in both processes. The 4xx lines of `django.request` are not written: their
paths hold what was typed, and the reverse proxy keeps the access log — which
comes with the deployment (PR-35); until then a 404 or a 405 leaves no line.
Two lines do carry a path, in Django's own wording: the line of a failed
CSRF check names the path of the request (never its query string), and the
line of a 500 names the URL — on the file route that includes the key, an
opaque name that opens nothing without the session of the owner. Django
reports what it refused in one of its own middlewares with the whole stack of
that middleware, which says no more than the line; the handler leaves that
traceback out for those four loggers, wherever the exception was raised, and
for no other (`core.log`). The `django` logger is named with no handler of
its own: Django applies its own default first, whose console handler would
write every record of Django a second time wherever debug mode is on, without
the filters of this configuration. The line of a failed readiness probe is
left out as well: the probe has written its reason itself. Two tests read the
whole route table: every route that exists is named in one list, so that a
route is added on purpose; and a visitor without a session, with every
method, gets a successful answer from the account pages and the probes alone.

A form of a page checks what the browser sent and hands the rest to the
service. What the service refuses is shown on the fields it named and above
the form when it said nothing for a field — never dropped (`web.forms`).

**Consequences.** The interface of this pull request is in English, and its
strings are plain template text: the specification names no language of the
interface, and a catalogue would be written for a page set that still changes
with every pull request. Whether the pages follow the language of the trip is
the owner's decision (`docs/inventory.md`, section 11); the catalogue and its
tests come with the pull request that takes it. `job_id` is never set until
there are jobs (PR-05). `Idempotency-Key` and `expected_revision` come with
the first state change that can be repeated, or run against a stale page
(PR-05). A page that needs a session sends a visitor to the sign-in page; the
file route, and the trips of other people, answer 404.

## ADR-0031 — A test run gives a database connection thirty seconds

*Status: accepted (PR-02)*

**Context.** ADR-0020 bounds a connection attempt of the application to
`DB_CONNECT_TIMEOUT` (5 seconds). On the development machine of this project
a new connection to the private PostgreSQL cluster took 1.5 to 2.7 seconds
before the first answer of the server (the TCP handshake took 16
milliseconds; the cause was not found and lies outside the project), and
longer while the machine was busy. With five seconds, three things failed
from time to time on that machine: a thread that opens its own connection,
the readiness probe of a test that needs the real database, and the removal
of the test database at the end of a run.

**Decision.** The test profile gives a connection at least 30 seconds
(`travelbook/settings/test.py`). The other profiles keep their value. That
the readiness probe uses the configured bound is tested with values of its
own (`tests/test_health.py`), so nothing is asserted more loosely.

**Consequences.** A test run on a machine whose database does not answer
gives up after 30 seconds per connection attempt instead of 5. A server is
not affected, and CI, where a connection takes milliseconds, never waits.
Two facts of PostgreSQL met on the way are written where they matter: a
transaction in progress does not list, in `pg_stat_activity`, a session that
started after it began (the invitation tests therefore watch the lock from a
connection of their own), and the context manager of a psycopg connection
closes nothing.

## ADR-0032 — A reference is resolved by its owner, a contract is imported, evidence is written once

*Status: accepted (PR-03)*

**Context.** The outputs of the five roles refer to records of other kinds
(`asset:…`, `claim:…`, a local ID of the same response, the placeholder of an
option not chosen yet), and the handoff is the only source of the eight output
contracts, the registry of the 39 components, the runtime prompts and the
synthetic examples. A module has to refuse the output of a model with a
message the model can act on, and to read the record of another module
without importing its model. The evidence a claim rests on must not change
after the fact. Since PR-03 the layers are written in parallel with the job
runner and the gateway.

**Decision.**

1. `core.refs` knows the syntax of a reference — `kind:id`, eleven kinds —
   and nothing of records. The module that owns a kind registers a resolver
   for it at start-up, and a resolution returns a verdict: `RESOLVED`,
   `RESERVED` (`funnel:trip_context`), `DANGLING` (not a record of this
   trip), `INACTIVE`, `STALE` (made in a later revision than the one asked
   for) or `UNOWNED` (no module answers for the kind yet). The local IDs of
   one response are mapped to canonical references by `LocalIds`;
   `claim:optionN` is legal only inside a request draft of an L3 option.
2. The normative files are imported byte for byte: the schemas and the
   prompts under `travelbook/contracts`, the registry under
   `travelbook/catalog/data`, the examples under `tests/fixtures/handoff`. A
   test compares each SHA-256 with `docs/handoff-baseline.sha256` and checks
   that nothing else was copied. No copy is edited to fit a layer.
3. A problem names a JSON path and has a stable code; at most fifty are
   reported. An output that fails its contract is refused with 422
   `invalid_contract` and its problems as details — the text of the single
   repair.
4. Services are the only writers of the models of their module. Every write
   names the trip and runs in the revision in force:
   `trips.services.revision_in_force` re-reads the trip and answers 409 to a
   deleted trip or a stale writer.
5. The check of a component request is split by ownership. `catalog` checks
   the type, the role, the payload contract and the references. `knowledge`
   checks what a payload says about the evidence: an object shown lies in the
   photo named, a value shown equals the claim cited, and text asked for by
   L1–L4 quotes a cited answer word for word or repeats the value of a cited
   claim (ADR-0015). The original of an answer is the `text` of its record.
6. Evidence is written once: the model refuses an update, the query set
   refuses an update, and a database trigger refuses every `UPDATE` and any
   `DELETE` that is not the deletion of the trip. A correction is a new row.
   The status of a claim is the canonical value, mapped from the wire.
7. Two interfaces are fixed before their implementations exist, for the
   parallel lanes: `gateway.interface` (`Prompt`, `Image`, `Answer`,
   `Completer`) and `jobs.interface` (`Job`, `Handler`). A layer takes the
   completer as an argument and is tested with a stand-in; the production
   wiring is an integration step of the Lead.
8. `trips.services.revision_in_force` locks the row of the trip until the
   transaction of its caller ends: the check and the write are one. The
   change of a revision (PR-05) locks the same row.
9. A record leaves only with its trip. A correcting row and a component go
   with the row they belong to — `CASCADE` on the two `supersedes` and on
   `Component.request` — so that a trip that was corrected or produced can
   still be removed; no service deletes a claim or evidence on its own.
10. A text asked for by L1–L4 is stored only through `knowledge.services`,
    which applies the rule of the text; a request the host makes is checked
    against the contract of a request item, except its local ID — only a
    request of a model response has one, and the catalog asks for it there;
    an id written as a UUID has one spelling; one output is read up to
    32 MiB, more than the schemas allow for a trip of 200 photos.

**Consequences.** A dangling, inactive, stale or unconfirmed reference is
told apart at every layer and reported with its reason. A kind without a
model has no resolver until its pull request; tests supply a table-backed one
(`tests/handoff.Known`). The trigger is specific to PostgreSQL, the database
of the project. A module written against the interfaces is implemented, not
integrated: until the real runner and gateway have run through it, it is
reported as waiting for integration. The independent review of PR-03 found
no high and four medium findings; the medium ones and seven low ones are
fixed in the same pull request, each with a regression test
(`docs/evidence/pr-03/README.md`).

## ADR-0053 — PR-24: the pages around the ten golden templates

*Status: accepted (PR-24)*

**Context.** The library of PR-23 holds the ten v0.3 pages; the card of
PR-24 names the authored pages still missing for MVP coverage: V01 (a single
hero and a title, no caption required when none is known), V02 (a visual
collection of two to four photos), A04-A08 (topic pages: impression as a
lede, no detail, no impression, a portrait hero, no forced header asset),
C01/C02 (collections of two and four items) and I01P (an evaluation page
with a qualifying source and a rating, sensory or favorite mark). Their ids
are template ids, a separate table from the component types of the same
letters. The contract stands: all content slots of the chosen variant are
filled, optional content is a separate variant and never a blank region, no
runtime coordinate search.

**Decision.**

1. Ten documents join `travelbook/publishing/templates/`, schema version
   "2", style version "1", one page each, every slot inside the content box
   x 14..166 y 14..222. V01 carries the variants `no_caption` (a full-height
   hero to the bottom of the content box) and `captioned` (a shorter hero and
   a caption band sized for the three body lines a caption may run); its two
   hero slots overlap on the page and live in different variants, which the
   loader supports explicitly. V02 carries `two` (two wide stacked rows),
   `three` (a grid of two and one wide row) and `four` (the 2x2 grid), so no
   choice leaves a grid hole. A08 carries `with_header`/`no_header` as two
   whole layouts, the way V01 carries two heroes: the header choice keeps
   the header strip, the title and a hero to the bottom edge; the no-header
   choice carries its own higher title (`title_high`, y 21) and a taller
   hero (`hero_tall`, to the bottom edge) -- no choice prints an empty
   band. A07 carries `with_meta`/`no_meta`: T09 is optional in the
   catalogue, so no page forces a date or a place. A04, A05, A06, C01, C02
   and I01P declare no variants; every slot is required.
2. The variant rule of the loader is kept as it is: a required slot must be
   carried by every declared variant, every slot belongs to at least one
   variant, a variant is closed under its `same_*` targets, and layout rules
   hold per declared variant. Nothing was added to the loader and nothing to
   the schema for this PR: the pages above need no field the schema lacks
   (no inset inside a slot, no wrap shape, no mirrored margins). No slot
   carries `permits_overlap_with`: nothing overlaps within a choice.
3. Coverage is tested, not claimed: `tests/test_templates_topics.py` holds
   two fillability tables, and the split is derived from the code, never
   typed by hand. What this branch produces: every text type (the catalogue
   declares their production "text") and the graphics renderers of PR-21
   (`graphics.RENDERERS`, I01-I09 and V11); the evaluation page's rating
   slot is wired to that producer and is drawn by it for I01, I02 and I03.
   What waits: every type whose declared production has no producer here --
   the photo, cutout and montage types of PR-20 (V01, V06, V07, V10, V12)
   and the generated types of PR-22 (V02, V03, V04 among them); the table's
   waiting row names them per slot. A sparse unit (title, hero) and a full
   one (hero, impression, details, captions) are shown reachable **by role
   set** -- the reading a table can know; the matcher that weighs photo
   count, aspect, fit and producers, and chooses among the declared
   variants, is PR-25. I01P's mark and its comment are bound to the
   subject (`same_subject_as`), and the rating band is 152x32, inside the
   3:1-5:1 the contracts of I01 and I03 give.
4. "The protected hero stays exact" means: the exact asset, once per
   choice, never replaced by art, cropped only by a subject-safe crop that
   keeps the protected subject -- the crop is the producer's job (PR-20),
   and PR-25 and PR-28 verify it. Per hero slot, the fit and the share of a
   3:2 landscape / 3:4 portrait photo that a subject-safe cover crop may
   cut: V01.hero_full cover 37% / 21%; V01.hero_cap cover 24% / 34%;
   A04.hero cover 47% / 6%; A05.hero cover 13% / 43%; A06.hero cover 25% /
   62% (the one panorama-shaped hero, 2.0:1, and the one slot that also
   takes V07, whose own 4:1 extreme would cut 50%); A07.hero contain 0% /
   0%; A08.hero cover 22% / 36%; A08.hero_tall cover 24% / 34%. The one
   other cover slot, I01P.subject (a 1.95:1 band, after the golden S02
   context precedent), cuts 23% / 61%. The fits follow the golden family
   precedent: the golden visual page V00 keeps its hero whole (`contain`),
   the golden topic pages A01/A02 crop theirs to the band (`cover`); A07
   follows V00, not V01 -- the other visual-family page, whose heroes are
   `cover` bands like A01/A02's -- because A07's hero is the whole portrait
   photo, the thing V00 keeps exact; the topic pages follow A01/A02. A test
   pins `fit` for every hero slot, so a change either way is a deliberate
   edit.
5. `cover` is only where the producer fills the slot honestly: a cover slot
   of these pages accepts only V01 and, on a strip between 2:1 and 4:1,
   V07. The cutouts, illustrations and detail crops (V02, V03, V04, V10)
   sit on `contain` slots only -- V02's cells and C02's rows are `contain`,
   as the golden A03 and C01 keep them; a slot that accepts a ranged type
   whose contract excludes the slot's own aspect is refused by test.
6. Text is measured with `capacity()` per script through PR-23's estimate.
   The floors come from the contracts: the catalogue names a line range per
   text type in `format_geometry`, and a slot holds the lowest bottom of
   the ranges its accepted types name; the narrowest caption slot of these
   pages (A04.d1_caption, 48mm) is sampled against the full 1-3 line range
   of T04. The named fitting texts are pins of today's pages, marked as
   such.
7. Distinctness is geometry: a layout's signature is its rectangles and
   roles, slot ids left out, and no two choices of one template share one.
   A pure-subset choice is a distinct usable layout only while the area it
   leaves uncovered is at most 1,200 mm2 -- measured in 2D, the union of
   the other choice's slots minus this choice's (the amended D2 of the
   fourth round). The bound's origin: the largest block a template of this
   library omits by design is A07's meta block in `no_meta`, 52 x 20 mm =
   1,040 mm2, and the bound is that block rounded up to a 60 x 20 one, so
   `no_meta` stays; a padding variant on A05 and a blank-column variant on
   A04 (the d1 column beside the hero left uncovered) are refused by the
   rule's mutation tests. The library counts 25 distinct usable layouts --
   the ten golden pages plus fifteen choices of PR-24 (V01 2, V02 3, A07 2,
   A08 2, six single-variant pages) -- pinned once, here and in the count
   test; the specification's words are a target of "24+ distinct usable
   layouts including required coverage, not arbitrary 100" -- one target,
   not a number divided between pull requests (the fourth round's D7) --
   and the library holds 25 today, which PR-25 raises.
8. The reference harness `tests/tools/contact_sheet.py` draws one
   low-resolution PNG per family into the directory the caller names (the
   documented command `python -m tests.tools.make_contact_sheets <dir>
   [pixels-per-mm]`; the test itself writes into its own temporary
   directory): boxes and labels only, one panel per usable choice, the fit
   and the variant markers on every label, never content. It says in its
   docstring that it is not the production renderer; it lives under
   `tests/tools`, which the image allowlist never carries, and nothing
   under `travelbook/` imports it. Reduced copies of the sheets are
   committed under `docs/evidence/pr-24/` (the engineering kit check
   passes with them there). PR-28 repeats every proof through the
   production renderer.
9. The golden tests of PR-23 are adapted to the larger library, not
   weakened: the ten golden pins stay byte-for-byte and are asserted of the
   ten; the library-wide pins (every rectangle and rule of the library, the
   complete pairs and bindings tables, the z-index rule with its named
   exceptions) learn the ten new documents; the comparison with the copied
   reference covers the ten reference pages and treats the documents of
   PR-24 as additions. A07 stays in the `visual` family on purpose: it is
   the portrait alternative in V00's hero-and-caption family (the
   specification asks for two alternatives in the common hero-based
   families), not a topic composition like A04-A06 and A08.

**Consequences.** A sparse root topic and a full one are reachable by role
set; the no-caption, no-header and no-meta cases are explicit whole
choices, so no page prints a blank region for content nobody has. What the
branch produces and what waits are read from the code, so a renderer that
lands changes the produced side of the tables by derivation, not by edit;
the waiting side's predicate names the productions that have no producer
here, so the photo producers of PR-20 and the generated ones of PR-22 land
by an edit of that predicate by hand, not by derivation. Left to later PRs: the
photo producers of PR-20, without which every image slot's produced row
stays empty and the waiting rows (V01, V06, V07, V10, V12) hold; PR-22 for
the generated and cutout types (V02, V03, V04 among them), whose pairs
these pages already name; S07, S08, I02P, I03P, M01, D01P and the P-pages
of spec/04 (PR-25); the matcher that chooses among the declared variants
and the reachability report (PR-25); V11, V12 and I04-I09 reach no slot of
this library after this PR -- their pages are PR-25's; the decorations
D01-D08 on these pages stay plain rules until the decor pass (PR-26); the
contract line ranges leave titles at 4 lines (T10) while the title slots
hold two lines for the most part, three (S04.title, 38 mm) or four
(A08.title_high, 56 mm), and the two episode titles of S06 one (20 mm
each) -- a design deficit to record, not to paper over; every visual proof
through the production renderer (PR-28).

**Recorded for PR-28** (the fourth round's D5, measured on this library):

- the other side of `contain`: on the contain slots a 3:2 photo fills 69 %
  of V02.p1w, 53 % of V02.p2w, 57 % of V02.p3_wide and 54 % of a C02 row;
  the rest of the band stays page background unless the matcher scales
  (PR-25) or the renderer letterboxes;
- a short title in A08's `title_high` (one or two lines at the pinned
  title size) leaves 44 mm or 32 mm of the slot unused, above the rule at
  y 86.

## ADR-0052 — The fixed template library: one record per template, its variants, and what it refuses

*Status: accepted (PR-23)*

**Context.** PR-23 imports the ten v0.3 geometries as versioned documents
(`travelbook/publishing/templates`, schema v2) behind a strict validator, and
the second independent review of the branch found the variants half-defined,
the character estimate one number for every language, no label for the
generated scene of S03, and the reference geometry compared only where a
developer had set `TRAVELBOOK_HANDOFF_DIR`. The lead of the architecture
review ruled on the disputed points; this record states what was decided and
what is left to later pull requests.

**Decision.**

1. The record of one template is `TemplateRecord`: one template of the
   library -- the fixed geometry of its pages. Not `Template`: a security
   scanner read a constructor of that name, built from a template document,
   as a template engine. Not `PageTemplate`: it holds one or two pages, and
   that name is the renderer's own (PR-28).
2. The document: `version` (`"2"`, named by the schema's `$id`), `id`,
   `family`, `description` (required: a document without one is a
   `schema_violation`), `kinds`, `page_side`, `page_count` (one page, or the
   two of a spread), `density`, `style_version`, `margins`, `section` (a
   token the plan fills, and the typography it is set in: metadata without a
   rectangle), `pages` of slots and decorations, `variants`. A slot carries a
   rect (x, y, width, height in millimetres, top-left origin -- a decoration
   names two corners), the explicit `accepted_pairs` of (type, role)
   (absent on a labelled slot, whose owner the template is -- 7),
   `required`, `z_index`, `fit`, `style`, `min_dpi`, the `same_subject_as` /
   `same_scope_as` / `same_memory_as` bindings, `permits_overlap_with`, and
   -- authored by this pull request -- `label`: words the template itself
   owns, both languages of them.
3. What a variant is. Without declared variants a template offers one
   choice, `default`: every slot of the page. With declared variants
   `default` does not exist -- it is not in `variant_ids()`, and
   `variant_slots("default")` raises `UnknownVariant`; the union of the
   declared variants is the whole slot list, each declared variant is
   validated as a whole layout, and every slot of a chosen variant is
   mandatory: `required` reads "in every variant". An empty variant
   (`slots: []`) is refused at load with its own code, `empty_variant` --
   a padding page is PR-25's own template kind, not a variant (L-i of the
   third review).
4. The layout rules: text is never covered and never hidden; two boxes that
   share area need a permit and distinct z-orders; a decoration lies below
   every slot it crosses -- a rule that runs strictly inside a slot crosses
   it, a rule on its border covers nothing. A text a raster slot permits
   reserves its rectangle: `free_area` names what is left of the slot
   (N5 of the third review), for the page or for one variant
   (`variant_id`; a label that lives in no variant reserves nothing there).
   The renderer of PR-28 fits the picture into the largest piece by area --
   on S03 that is (14, 61, 152, 72) -- and never tiles the pieces; PR-22 is
   asked for the aspect of that largest piece. A frame or a mask around a
   photo is not expressible in schema v2; it is a gap, recorded in 11.
5. The kind of a slot -- text, raster, vector -- follows the production the
   catalogue declares for its types (`travelbook/catalog/rules.py`), never
   the prefix of a type id (V11 is a vector map). A raster slot carries `fit`
   and `min_dpi`; a fit carried by a slot of any kind must be `contain` or
   `cover`.
6. `capacity(spec, script)` estimates, it does not measure a text: the
   lines come from the geometry, the characters from the average advance of
   the script's calibration sentence (`CALIBRATIONS` in
   `travelbook/publishing/capacity.py`), measured with the slot's own face
   at its own size, times `FILL_FACTOR` (1.4: the estimate spends five
   sevenths of a line and leaves two sevenths for the ragged remainders a
   text of paragraphs costs). Measured per face and per script, it is a
   conservative estimate of what fits in the face it measures -- seven of
   the nine style tokens are set in Noto Serif, and one Lato number
   standing for every face was not (N3 of the third review). The product's
   languages map to scripts in code (`script_of`: `ru` to Cyrillic, `en` to
   Latin; another language refused). `fits()` with the real fonts stays
   what decides what prints, and the renderer of PR-28 replaces the
   estimate with its own measurement.
7. The label of a generated scene. The specification says "S03 scene labeled"
   (AC16: a generated scene is visibly interpretive, never documentary). The
   label is a slot of the page that the template itself owns --
   `scene_label`, over the lower edge of the scene under an explicit permit,
   set in the meta style `small`, carrying `label` with both languages.
   Ownership is exclusive: a labelled slot declares no `accepted_pairs` and
   no `same_subject_as`, the schema refuses both beside a `label` and so is
   a `required` slot; the loader exposes `Slot.owned`, refuses a label on a
   slot that names a fit or a dpi (a raster or a vector slot), refuses a
   label sitting over anything but a generated slot, and measures both
   texts with `fits()`, refusing the label when one of them does not sit.
   The over-generated rule holds PER VARIANT (the merge ruling of PR-24
   into PR-25): a label's hosts and strangers are the slots of the
   variants that carry it, never all the slots of the page -- a slot that
   is only an alternate on the page is no stranger.
   The closure of a variant runs both ways: a variant that carries the
   generated slot a label sits over carries the label, and a label is never
   carried without its slot; a label may live in no variant when its slot
   lives in none. Not decoration D05: the catalogue's carrier for
   template-owned words is a decoration whose input is an inscription of the
   template library, while the scene label is bound to one generated slot of
   the page -- it follows that slot through the variants and reserves its
   band of the picture, so it is authored as a slot, and the renderer of
   PR-28 draws its words instead of asking for a component.
8. The reference is compared in CI. `contracts/templates.json` of the handoff
   is copied byte for byte into the repository, beside the synthetic examples
   (`tests/fixtures/handoff/templates.json`, registered in
   `tests/handoff.py` against `docs/handoff-baseline.sha256`), and compared
   always: geometry, style and mode per slot, and the accepted pairs, with
   the six migrated slots of `contracts/MIGRATION_NOTES.md` and the added
   label in explicit tables, and `GOLDEN_PAIRS` / `GOLDEN_BINDINGS` pinning
   the pairs and the target of every binding.
9. The refusal codes. A document that breaks a rule is refused at load with
   a stable code; the codes and their tests live on the module docstring of
   `library.py`, and a test reads the list back and demands its own test for
   each. JSON is read strictly: no NaN or Infinity, no member named twice.
   The file a refusal names is relative to the root of the repository,
   never absolute, and a sentence names no error of the machine (L-f of the
   third review); the string of `LibraryError` carries the sentences, so a
   start that does not happen says why. The packaged library must carry the
   file of every golden id (`GOLDEN_IDS`): one that fell away stops the
   start with `missing_template_file`.
10. The validation at start-up. `publishing.ready` reads the library through
    the cached packaged loader: a broken library stops the start, and the
    validated copy is the one every later reader gets, not a fresh read of
    files that could have moved. Because the owned labels are measured at
    load, the start needs the pinned fonts too: a font root without them is
    refused there and then (`FontMissing` from `ready()`), it is never
    substituted at run time (Z5).
11. Gaps, deliberate, left to their pull requests. To PR-25: a page without
    slots, an honest kind for the service and padding pages (v0.3 calculated
    them but carried no kind), and margins of a spread (a verso may want its
    own, mirrored). To PR-26: no function turns capacity bands into code --
    the planner measures with `fits()`. Beyond schema v2: a frame or a mask
    around a photo is not expressible; the renderer owns that question.

**Consequences.** A template engineer adds to this library without touching
the loader: a new document is one JSON file, and the golden tables pin the
ten golden ids and their own slots -- `GOLDEN_IDS` is what the golden
comparison is scoped to, so a lane that carries more documents than the ten
(scoped to its own ids by PR-24) breaks none of these tests. A new optional
member of a slot is a schema property and a dataclass field, added, never
renamed. The six migrated pairs stay explicit in `MIGRATED_PAIRS`; the
reference comparison treats them and the label as the only departures from
the handoff geometry, and compares the subject bindings with the reference's
own. The planner of PR-26 receives `TemplateRecord`, `variant_slots` and
`fits()`; the renderer of PR-28 receives `Slot.label`, `Slot.owned` and
`free_area`, draws the owned labels, and replaces the capacity estimate with
its own measurement. No high finding and no medium finding after the second
review was reported by the independent reviews; the second found seven
medium findings (M1-M7) and fourteen low ones, the third found four medium
findings and fifteen low ones -- named over five N letters and fourteen L
letters --, and the fourth found ten low ones (nine new, and L-c not
closed), all fixed in the same pull request, each with a regression test
(`docs/evidence/pr-23/README.md`).

## ADR-0033 — A photo is decoded before it is stored, and identified by what it is

*Status: accepted (PR-04)*

**Context.** Up to 200 photographs per trip (decision of the owner, v1.3)
reach the application as uploads of a browser: any bytes under any name.
The analysis needs upright pictures of a known size without the metadata of
a camera, the page needs small previews, the originals must never be
overwritten, and a request that is sent again after a lost connection must
not add a photo twice.

**Decision.**

1. `trips.Asset` is one accepted photograph: the original as uploaded, a
   proxy (longest edge 2048) and a thumbnail (320), both JPEG of quality 88
   without metadata, each under a key the server makes. `content_hash`
   identifies the bytes: one active photo per hash in a trip. `ordinal`
   orders the photos. A removed photo stays as a row with `active` false.
2. A database trigger (`asset_original_kept`) refuses every change to
   `original_key`, `content_hash`, `byte_size` and `format`, and every
   delete that is not the deletion of the trip (ADR-0032, item 9).
3. What a file is, is read from its bytes, never from its name or its
   declared type: JPEG, PNG and WebP only, by their magic numbers, and the
   decoder must agree. The number of pixels is read from the header before
   anything is decoded; a picture above `MAX_IMAGE_PIXELS` (50 million) or
   a file above `MAX_IMAGE_BYTES` (20 MiB) is refused without being
   decoded. `verify()` then `load()` decides whether it is whole. The EXIF
   orientation is applied once, to the derived copies only.
4. One answer per file, each with its reason. A request ends as 201 when
   at least one photo was taken and as 200 when every file was refused. At
   most `UPLOAD_BATCH_MAX_FILES` (10) files go in one request: a
   synchronous worker of gunicorn has thirty seconds, and a trip of 200
   photos takes twenty requests.
5. The limit of photos and the byte quota (`MAX_PROJECT_BYTES`, 200 × 20
   MiB by default) are checked in the transaction that inserts, under the
   row lock of the trip (ADR-0032, item 8). Two requests at once cannot
   pass the limit together.
6. A request that adds or removes a photo advances the revision once. The
   trip goes through `ingesting` and back to `draft` inside the same
   transaction; nothing downstream can run in between.
7. The idempotency record is `trips.ApiRequest`: unique on owner, trip and
   key, with a fingerprint of the body. A replay returns the answer that
   was kept; the same key with another body is 409.
8. Over HTTP, a file name that carries a path is kept under its base name:
   Django strips the path before the service sees the file, and the
   service itself refuses a path or an unsafe character.

**Consequences.** The original keeps its metadata, as every camera wrote
it; it is served to its owner alone and never leaves for a provider — only
the derived copies do. A photo is decoded inside the request until PR-05
gives it a durable job and a status before `ready`. A file that cannot be
deleted after a removal is logged and left, and a crash between the commit
and the deletion leaves a file without a row: both wait for the cleanup
job of PR-30. The own-trip prefix of a storage key is enforced by the
service and the storage, not by a constraint of the table.

## ADR-0034 — A job is one row, and the database alone says what ran

*Status: accepted (PR-05)*

**Context.** Five layers work on a trip and most of their steps are paid
calls. The revision of a trip moves while a model answers, a worker dies,
a message is delivered twice or not at all, and a person stops or resumes
the work. Before this record a photo was decoded inside the request
(ADR-0033) and nothing durable existed. The specification asks for durable
jobs whose commit is a compare-and-set on the revision.

**Decision.**

1. `jobs.Job` is one row per logical key — trip, revision, operation,
   `input_hash`, `prompt_version`, `config_version` — unique in the
   database (`jobs_job_key`). `enqueue` answers the row and whether it made
   it: a job that exists is answered as it is, ended or not, and only
   `retry` or `resume` makes it run again. The broker carries the id of the
   row and nothing else; the message is handed over at the commit of the
   transaction that made the row, by the one caller that made it, never
   before.
2. What a row may hold is decided by the database, not by a caller: the
   state (`queued`, `running`, `succeeded`, `failed`, `paused`, `canceled`,
   `stale`), the attempts, the lease, the reason of a pause, `retryable`
   and `retry_after`, the shape of `payload` and `result`. `error` is
   written for the person and names nothing internal — no path, no secret,
   no traceback; the traceback goes to the log of the worker.
3. The worker's sequence, in this order. **Claim**: one statement, `queued`
   becomes `running` with a lease and a worker token, only where the job is
   queued, its time has come and its trip is active at the revision in
   force — which is read first, without a lock, so that the claim stays one
   statement on the row of the job alone. **Heartbeat**: a thread extends
   the lease while the handler runs; when it can no longer, the worker
   knows it lost the job. **Handler**: outside any transaction, with no row
   lock held; it opens its own short transactions and makes its paid calls
   in between. **Finish**: the trip's row is locked, then the job's, and
   the write holds to the lease: a worker that was replaced changes
   nothing; a trip on another revision, or deleted, ends the job `stale`
   and its result is dropped.
4. What the runner does with what a handler raises. A 409 ends the job
   `stale`, nothing kept. A 422, an operation without a handler, and a
   refusal that says `retryable: false` fail the job once — a paid call
   whose fate is unknown is never asked again by itself. `budget_exhausted`
   and `budget_frozen` pause the job with the reason kept, until a person
   resumes it. Anything else fails the attempt and asks again after a wait
   of the base doubled for every failed attempt, moved by a third up or
   down and never above the cap (`JOBS_RETRY_BASE_SECONDS`,
   `JOBS_RETRY_MAX_SECONDS`), or after the wait the provider named
   (`retry_after_seconds`, capped). A blank code or message of a handler is
   replaced by the runner's own. When the attempts are used up
   (`JOBS_MAX_ATTEMPTS`) the job stays `failed` and a person decides.
5. The reconciler (`manage.py reconcile_jobs`; the periodic task runs it
   every minute; its message never expires): a `running` job whose lease
   ran out is queued again; a `failed` job whose `retry_after` passed is
   queued again; a `queued` job whose message never came is handed over
   again. Every change is one statement that holds to the state it saw, so
   of two reconcilers, or a reconciler and a worker, only the one that saw
   the job first changes it. A job of a revision its trip left, or of a
   trip that is not active, is ended `stale` by any of the three and is
   never handed to a worker.
6. `jobs.revision_advanced`, written by the service that advances the
   revision, in its transaction, ends the jobs of the revision the trip
   left — queued, paused, and failed while they wait for another attempt —
   as `stale`.
7. Locks are taken in one order everywhere: the row of the trip, then the
   row of the job. `jobs` imports nothing of `trips`; both are reached
   through `Job.trip`. A request that names a job of another trip is
   refused without locking that trip.
8. `JOBS_EAGER` is the adapter of the tests: a queued job runs in the
   process at the commit, through the same claim, heartbeat and finish.
   The production profile fixes it to false, as it fixes `DEBUG`.
   `JOBS_SMOKE` registers the handler of the smoke test of the Compose
   stack; it is off in every profile and set for the worker container of
   the CI alone.
9. Over HTTP: the jobs of a trip, one job made to run again, one job
   stopped. The two changes are answered through the record of the trip's
   request under its lock, so that a replay returns the first answer.

**Consequences.** A result never overwrites that of a newer revision, and
a job of a revision the trip left is never run: not after a failure that
waits, and not by a claim that read a stale revision. A worker that dies
costs one attempt more and loses no job. A call that a dead worker paid
for is paid again when the job is queued again; what keeps a finished call
from being paid twice is the record of the gateway (PR-06) and
`jobs.services.checkpoint`, not the runner. One case keeps its narrow
window: the first job of a trip is made by a road that cannot lock the trip
first, and a caller that holds the trip's row can be held by it on the key
of the new row; PostgreSQL ends one of the two, and `enqueue` asks once
more — only when no transaction of a caller is open. A pass of the
reconciler that waited behind a long backlog runs late and costs a few
queries. No handler is registered by this record: every layer registers its
own from PR-08 on.

## ADR-0035 — One gate for every call to the model

*Status: accepted (PR-06); amended in the branch (the classes of a
provider failure, the cap of two attempts per logical call across re-runs,
no blind retry after a dead worker, the guard required structurally, two
figures of cost, the estimate and its assumptions, the snapshot digest and
its bounds, the raw answer kept by the handler, the seams of the repair
and of the accepted-result cache; and, at the second review: a prepared
row always blocks, only sent rows are attempts, a retry does not reset
the count, the caller's check before every attempt, and the settlement
written once)*

**Context.** Five layers ask a model for JSON. The provider is reached
over a network with a key; a call costs money; an answer can be cut,
malformed or a tool call; a request can be lost after the provider
received it. The owner funded the provider's account and authorized
spending only through named caps. The specification (spec/07) asks for no
retry of the client library, no guessed usage, strict local validation, an
offline mode for the tests and the CI, and a dated snapshot of the models
in place of a table built into the code.

**Decision.**

1. `gateway.runtime.default_completer()` is the one accessor of a
   completer, and a layer speaks `gateway.interface` only. A layer hands
   over a prompt, the name of its contract and its own validator, and gets
   back an answer that satisfies all three — or an `ApiError`. A layer
   never imports an adapter, never sees a provider address and never holds
   a key; outside the gateway only its interface and its runtime are
   imported, and that is an import rule the test suite enforces
   (`tests/test_architecture.py`). The budget guard is required
   structurally: `make_completer` refuses to wrap a transport that can pay
   unless a guard is given, so no path to the provider exists without one.
   The capability probe that first lived beside this switch is deleted:
   PR-07's live gate (the command `gateway_probe`) makes its own guarded
   calls, each with a row and a reservation.
2. The model configuration is read from the dated snapshot
   `config/runware_models.json`: the handoff's file byte for byte, checked
   by hash, the one file of `config/` that ships in the image. Nothing is
   inferred, completed from a built-in table or routed to another model. A
   model the snapshot does not list is not used; an operation whose setting
   is empty has no model; a process refuses to start on a broken snapshot —
   on a file larger than a snapshot can be, on a version longer than the
   column of a row keeps, on a default model a role names that differs from
   the setting, as well as on a model it does not list. A changed file is a
   different configuration even on the same date: `config_version` of a row
   is the SHA-256 of the bytes of the snapshot file, the date it gives
   itself stays beside the prices (`price_snapshot`), and start-up writes
   both to the log. Its prices and context sizes are the candidate values
   of the day, not measured limits.
3. A transport sends one request and returns one answer, or raises
   `TransportError`. It never retries: the client library's own retries are
   off, the client follows no redirect (a 3xx is one answer to read, and
   exactly one request is made), and there is no second model and no
   cheaper route. The client is made once for a transport, never once a
   call. `RunwareTransport` is the OpenAI SDK with an explicit timeout and
   no streaming; an image travels as a data URI of bytes the caller gave —
   never an address — and only after those bytes are read: they must be the
   JPEG, the PNG or the WebP the media type claims, and within the byte
   cap of the gateway (`MAX_IMAGE_BYTES`, the upload cap — no size of a
   proxy is defined in this lane yet; the asset pipeline names its own
   when it arrives); L1 reads one photo a call. `FixtureTransport` is the
   offline
   adapter: it answers from recorded fixtures, opens no socket, and raises
   `no_fixture` when nothing fits; it never invents an answer. A
   `TransportError` is a category of a fixed list and a fixed sentence: the
   key, a header, the body of the provider and the prompt never reach its
   text, and the loggers of the SDK and of its HTTP library are pinned at
   WARNING whatever the root logger says.
4. A failure of the provider has one of two meanings. A 503 is the
   provider's explicit refusal before it ran the request: the attempt ends
   `failed` at the known cost of 0, the row is a record and not an attempt,
   and the call may be asked again within its attempts, after the
   `Retry-After` when there is one — the completer writes the asked
   seconds, with a jitter of at most a third, where the job runner reads it
   (`details["retry_after_seconds"]`). Every other 5xx, a 408, a timeout, a
   lost connection and an answer the API does not document are of unknown
   fate: the row ends `unknown`, the estimate stays charged, the error is
   not retryable, the job fails once, and a person ends the held call
   (PR-07's `budget_resolve`) and retries the job. Nothing is retried
   automatically after one of these. The gateway's own answers to its
   caller carry the same two meanings, and are recorded here as the 503
   is: the provider's 503 is answered 503 (`provider_overloaded`,
   retryable, the wait named); every other 5xx and an unreadable answer
   are answered 502, a timeout and a lost connection 504 — of unknown
   fate, never retried on their own. And the words say so where the
   refusal is raised: `attempts_exhausted` names the truth that a `retry`
   of the job does not give the call its attempts back — the count
   stands — and names the way to ask again, a new revision of the input,
   which is another logical call. A person's authorization for one more
   attempt is a capability of the jobs runner (PR-05), an integration
   item of this record, not of the gateway and not in its words yet.
5. `ModelCall` is one row per attempt. It is written once as `prepared`
   before the provider is asked — the fingerprint of the request, the
   versions, the model, the price snapshot, the bounds of the estimate
   (`input_bound`, `output_bound`) and an estimate that is an upper bound —
   and settled once, field by field. It holds no key, no prompt text, no
   answer and no image; `error_category` is of a fixed list. Two figures of
   cost are kept, never one: the actual cost computed from the reported
   usage at the prices of the snapshot — what the budget settles at — and
   the cost the provider itself stated, `provider_cost_usd`, kept beside
   it, with `cost_source` naming where the actual figure comes from
   (`usage`, `provider`, `unknown`). A cost of 0 the provider returned,
   with no usage to compute from, is not a known cost until the snapshot
   says the model was verified live. Every figure is bounded — a finite
   decimal of at most 12 integer digits — and an absurd figure is a fault
   of the gateway, never a settlement. A row has no relation of its own to
   the trip: it leaves only with its job, and a job with its trip; a row
   without a job is kept.
6. The attempts of one logical call are counted across the re-runs of its
   job, not only inside one call. A logical call is named by its job, its
   operation and its request fingerprint — a hash without a salt of what
   the request is made of, schema, output bound, prompt version, selector
   and response format included — and its rows carry it. A row is an
   attempt when it was started — it has a `started_at` — and it is not a
   refusal before the request ran (`failed` of a `NOT_RUN` category); a
   row that was never started is never an attempt, in this run or in a
   later one, and it uses up nothing. The number of a new row is one more
   than the started rows its key already has; when two exist, the call is
   refused (`attempts_exhausted`, not retryable) before anything is
   written or asked. A transport that can pay refuses a call without a job
   before any row: a paid attempt without the record of its logical call
   could not be counted, settled or ended by a person. A row of the key
   that still stands `prepared` always blocks, and nothing is asked while
   it stands: the wait is counted from `started_at` when the row has one,
   from `created_at` when it does not. Inside the timeout of the transport
   the row may still be answered by its worker, and the refusal
   (`attempt_underway`) is retryable and names what is left of the
   timeout; it costs the job one attempt of its own, counted by the
   runner, which asks the job again after the named wait. Past the timeout
   a row that was started was sent and never answered — it is settled
   `unknown`, its estimate stays charged, the guard is told, and the new
   call is refused (`outcome_unknown`), not retryable. A row that was
   never started is settled `failed` at the known cost of 0, the guard
   told as for any end, and the call goes on. *Amended (PR-07, third
   round): an `attempt_underway` wait costs the job no attempt — the count
   the claim made is given back, the wait is counted on the job as a wait,
   bounded (`MAX_WAITS`), and the runner asks again after the wait the
   refusal names.* The number of a row is the
   number of its run: rows of different runs may carry the same number,
   and the identity of a row is its `id`.
7. The sequence of a logical call. Nothing is written or asked while the
   call cannot be made, and before every attempt — the repair included —
   the completer runs the check the caller hands in (`still_held`, with
   the job as its argument): it raises when the job is no longer held or
   its revision is no longer in force, and the gateway then writes nothing
   and asks nothing; the gateway imports nothing new, and the handlers of
   PR-08 and PR-09 pass the runner's read. The row is written. The guard
   reserves (PR-07). One attempt is made with no database lock held, and
   any fault of the attempt — `BaseException` included — ends the row
   (`unknown` where the fate is not known) and tells the guard once before
   a non-retryable `outcome_unknown` is raised in its place: a settle never
   hangs, and nothing stays `prepared`. The settlement is written once —
   the statement holds to the row it saw, so of two ends of one row the
   first writes and only it tells the guard, and a guard whose own
   bookkeeping raises is logged where the settlement stands. The answer is
   checked for a complete finish, one JSON object, the whole contract —
   its schema and the envelope rules of `contracts.checks`: a local ID used
   once, references written correctly, the rules of the layer — and the
   layer's validator, before it is accepted; an output that fails the
   envelope gets the one repair instead of being recorded as succeeded and
   refused by the layer afterwards. When it is refused and an attempt is
   left, one repair is made: the same request with the problems added.
   There is no third call. Every row is settled with what the provider
   reported, and the guard is told once. A validator of the layer that
   raises instead of returning problems ends the row `failed` for what the
   answer cost, and is raised as a non-retryable `validator_fault` with the
   id of the row: asking the job again would raise the same fault, so the
   runner does not queue it again.
8. The gateway stores no raw answer. What a paid call gave a handler, the
   handler keeps itself, through `jobs.services.checkpoint`, fenced by the
   lease; the row keeps the figures and the fingerprint, and the answer
   lives with the job. A cancel or a stale revision between the attempts
   of a call pays nothing more: the caller's check (`still_held`) runs
   before every attempt, the repair included. And the cache of accepted
   results that PR-07's `budget.accepted` begins keeps a second call from
   being paid at all when the same logical call was accepted already.
9. `LLM_MODE` has two values and no way from one to the other at run time.
   Offline — the default — a completer answers from fixtures and nothing
   of the live transport is made: no client, no socket, no key. Live needs
   the key and a guard.
10. `gateway.interface.Guard` and `Transport.infer_image` are the seams of
   this record: the declarations exist, and PR-07 and PR-22 write them.

**Consequences.** A layer is tested with a stand-in completer and works
with the real one without a change; a layer is integrated, not finished,
until the real gateway has run through it. No live call was made under
this record: the live gate waits for a key and an authorized session, and
the parameters the provider accepts (`response_format`, reasoning, the
maximum completion) are probed under a cap and written into a later
snapshot. The estimate of a call is a bound, not a guess: one token per
UTF-8 byte of the text — a byte is never fewer than a token, and the
bound is about twice the handoff's earlier figure of a token a character,
on purpose and until PR-07 measures the real count — the framing of every
message on top, and for a picture the planning value of the specification
(2,270 tokens, the prompt included). It is not a provider constant and
not a measurement, and reasoning beyond the output cap is unmeasured
until the live gate measures it; the bounds stand on the row, where
PR-07's cap on tokens counts them. A lost request stays charged at its
estimate until a person ends it (PR-07's `budget_resolve`).

**Left open.** The runner's lease (60 s) is shorter than the vision
timeout (90 s), against `architecture-review.md`: PR-05 lengthens it or
bounds the call, and PR-05 owns a fenced "still held" read and the
`retry` of an exhausted call, with a person's authorization of one more
attempt. `still_held` stays optional on a transport that can pay until
PR-05 has that fenced read; then it is required, as `job` is. PR-08 and
PR-09 pass `job=` with its trip and `still_held` on every call, take
`prompt_version` of 64 hex characters from every prompt source, make the
prompt a pure function of the job's input, and checkpoint the answer
right after the call. PR-07 makes `BudgetGuard.settle` idempotent per
`ModelCall.id` and never raising, with a settlement row per call id, and
consults its accepted-result cache before paying when a `succeeded` row
exists for the key. PR-32 verifies the role pins, the byte-identical
snapshot and the one file of `config/` at the release gate.

## ADR-0036 — The budget ledger: what is counted, who decides, what pauses a job

*Status: accepted (PR-07). The live gate was run once, by the Lead, on the
round's head of 2026-12-09 (point 12); the run on the final head and the
entry in the ledger file are the Lead's.*
*Status: accepted (PR-07). The live gate has not been run.*

**Context.** Live calls cost money the owner authorized once: 5 USD for all of
development (ADR-0008), shared by every PR, session and environment, with
stage caps kept in the ledger file. The gateway's calls are reserved before
they are made and settled after (ADR-0035), and a settlement can end in
exactly the states a person must decide about: a call whose fate is unknown, a
cost above what was reserved, a reservation a worker abandoned. The
specification asks for an atomic reservation against caps, a settlement that
never reads an unknown outcome as zero, and telemetry a deployment can act on.

**Decision.**

1. The ledger is one row of the database (`gateway.BudgetLedger`), one per
   deployment. It counts what was spent at a known cost, what is reserved for
   calls in flight -- the estimate of the call with its margin
   (`ESTIMATE_MARGIN`, a quarter, never rounded down; ruling M6) -- and what
   is held unknown: a request whose fate is unknown stays charged, never
   settled to zero. It counts logical calls -- one key of job, operation and
   request fingerprint, counted once whatever re-runs made rows of it -- paid
   attempts, accepted outputs, and the tokens the provider reported. The
   totals are never recomputed from `ModelCall` rows: a deleted trip takes its
   rows with it, and that frees nothing. Money is `Decimal` of eight places
   everywhere, and the rounding of what is written and read is stated:
   quantized to eight places, ties half up (ruling L9).
2. The caps, in the order they are checked: frozen spending;
   `PROJECT_BUDGET_USD` (unset: live calls are blocked); the stage of the call
   when stage caps are configured; the price of the dated snapshot the row
   carries; then the room, each against what counts for it plus the
   reservation: the project cap, the stage's cap, the development cap,
   `MAX_LLM_CALLS` and `MAX_PROJECT_TOKENS` -- the token cap counting the
   bounds of the calls still in flight (ruling M2). A refusal is a typed 429
   that is not retryable (`budget_exhausted`, `budget_frozen`) with the
   numbers of the cap that refused; the reservation is checked and written in
   ONE transaction that locks the row, and no provider is asked under a lock.
3. The development authorization of record is 5 USD
   (`AUTHORIZED_DEV_TOTAL_USD`, ADR-0008): `DEV_TOTAL_BUDGET_USD` may name it
   or less, never more -- a larger figure is refused when the process starts
   and again when the guard reads the caps. The development cap counts what
   the ledger file (`DEV_STAGE_BUDGETS_PATH`; `docs/budget-ledger.json` of the
   repository, or the deployment's own) has charged already -- the live runs
   it records, local and deployed -- on top of this database's row, so the one
   authorization is shared. The cap of a deployment (`PROJECT_BUDGET_USD`) is
   the quota of that deployment alone; a figure for it is the owner's, set by
   PR-35. There is no per-user budget in the MVP: hosted paid execution is
   invite-only (spec/06:22). `budget_report` prints everything and exits with
   2 when spending is frozen or the ledger stands at the project cap, so a
   deployment can alert on it; where the alert watches the exit is PR-36's to
   decide.
   *Amended (PR-07, third round): while a stage file stands
   (`DEV_STAGE_BUDGETS_PATH`), it blocks every product call that names its
   operation as its stage (ruling L11) until the file lists that stage -- so
   PR-35 and PR-36 list the operations of the deployment in the file, or no
   product call is made. A database whose spend is written into the ledger
   file as well is counted twice of the one authorization -- the file's
   charged totals and the database's row -- which can only refuse sooner,
   never overspend; recorded here, not changed.*
4. `BudgetGuard.settle` is idempotent per attempt and never raises on what it
   cannot read: an attempt that has not ended, or a figure that is not a
   number, is settled as unknown with one ERROR line, and the reservation
   stays charged until a person ends the call. The figures a settlement moves
   come from the row of the call, never from the caller's mapping (ruling a,
   L1). The raises stay for the operator commands.
5. An attempt that cost more than was reserved for it charges the difference
   and freezes spending: no new paid attempt is made until a person lifts it.
   What a person decided is kept in `gateway.BudgetDecision` -- append-only in
   the database, a trigger refusing UPDATE and DELETE (ruling M7) -- with who
   ran the command, when, and why. The reason is required for every manual
   move (`budget_resolve` at a figure or as unchanged, `budget_unfreeze`,
   `budget_accept`; ruling L7), and `budget_report` lists the decisions.
6. A person ends a call whose fate or cost the ledger still holds
   (`budget_resolve`), by its id: at the provider's figure, or as unchanged.
   It is decided once (ruling M1): a second resolve of the same call is
   refused and moves nothing, and a call that succeeded and settled at a
   known cost is refused as well -- the money stands as it settled (ruling
   V2 of the second review); one that succeeded without a cost the ledger
   ever learned is ended at the person's figure (V2), and a person's accept
   of a call is no resolve, and does not stand in the way of one (V3). It
   refuses a prepared row younger than the timeout of the transport (ruling
   L5) and a row that holds nothing. The listing (`budget_reconcile`)
   classifies a prepared row by the rule of PR-06's own fourth review
   (ruling d) and says what the LEDGER holds, the reservation with its
   margin (V4). The hold of a call that belongs to no job is listed by
   `unended()` and ended as any other. The hold of a row whose trip is gone
   is not endable by id: the row leaves with its trip (the cascade of the
   job), and the guard settles such a call from what it kept -- a row
   deleted mid-call is settled at the real outcome, the hold never kept
   (V1). What the ledger still holds for no row -- the difference between
   the ledger and the calls the listing can name -- `budget_reconcile`
   prints as held for no row, and a person releases it with
   `budget_resolve --uncharged --reason`: the decision names no call, its
   `model_call_id` is NULL (V1; where L13 left the hold charged, a person
   ends it now).
7. Which codes pause a job: `budget_exhausted` and `budget_frozen`, the
   gateway's own refusals, and `result_accepted` -- a call that was made and
   accepted already, whose second payment the gateway refuses (ruling c) until
   a person frees the key with `budget_accept`. The guard's `details` reach
   the operator's report and the log only: the row of a paused job carries the
   sentence, never the figures (ruling L8). A call names its stage: the job's
   operation when the caller set none (ruling L11).
8. A wait of the gateway is not one of the job's attempts: `busy` -- no place
   among the calls in flight -- and `attempt_underway` -- another worker's
   attempt of the same call still out -- cost nothing and are bounded by
   `MAX_WAITS`; past the bound the job pauses with the reason a person can act
   on (ruling M3, L14). `PAUSE_CODES` is defined once, in the job runner
   (ruling L10), and one test holds it, and the waits, to the codes the
   gateway refuses with (V8). The wait the limiter invents (`busy`) is drawn
   with the jitter of the runner, a third up or down; a wait the provider
   named, and one that names what is left of a timeout, are kept as they
   stand (V7).
9. The limiter's store is PostgreSQL (`gateway.CallPlace`, in PR-07's own
   migration): one row per kind of paid call, the place taken by ONE
   conditional UPDATE under the lock of the row, the hold given the transport
   timeout as its expiry and given back in `finally` -- a worker that died
   gives its place back with time. The row keeps the greater expiry of the
   holds it carries, and a give-back for a hold past its own expiry reclaims
   nothing: the place was freed with the row's expiry (V7). The bound holds
   across processes, with no new dependency (ruling M3); the limiter of a
   process is made once, under a lock, when its completer is made (ruling
   L12).
10. The accepted result of a logical call is kept by the key of the logical
    call -- the job, the operation and the request fingerprint, the response
    format included in the fingerprint -- and is consulted before anything is
    written or paid; a person's accept sets the key free, and asking the call
    again pays for it (ruling c).
11. In a paid mode the caps are read when Django starts
    (`GatewayConfig.ready`, ruling L4): what cannot be read stops the process
    before a transport exists. Offline nothing can be spent, and unreadable
    caps are left to the completer, which refuses when it is asked.
12. The live gate (`gateway_probe --live --stage PR-07 --trip <id> --model
    google:gemma@4-31b --model deepseek:v4@flash`) was NOT run: the provider
    key does not exist on this machine, and no live call was made for this
    pull request. Its result, the entry in `docs/budget-ledger.json`, and the
    report and reconciliation after it remain for the Lead's authorized
    session, with room in the stage's cap. The anchor trip the calls leave
    with is named by its id (`--trip <id>`), made ONCE by the operator
    through `trips.services.create_trip(user, *, language, consent=True)` --
    a user of their own and a trip in its first revision; the command writes
    no user and no trip of its own, and the records of its calls read the
    revision through the anchor trip's own row (`jobs.services.trip_state`),
    never by a label lookup (ruling V11 of the second review; the
    architecture test refuses `get_model(` in domain code). The rehearsal
    names an anchor too; its rows are rolled back.
    *Amended (PR-07, fourth round, the Lead's live run of 2026-12-09 on
    `09a557b`): the anchor is made once by the operator and serves many runs
    -- a run draws its own id, printed as `"run"` in the document, and the
    hash of every call's input names it -- so each run's records are its own
    logical calls: a re-run pays again and counts again under the calls cap.
    A record that cannot be made is a clean refusal, never a traceback:
    `record` raises `LookupError` naming the key a record already holds (one
    key, one record), and the gate answers a refused record with a document
    that says `record_refused` and the exit 1, before the next paid call of
    that run.*

**Consequences.** A deployment alerts by the exit of `budget_report`; a person
sees what to act on from `budget_reconcile` and from the decisions of the
report. The bounds of an estimate stay ADR-0035's; the margin of the
reservation is what the caps count and what the freeze compares against. The
`import random` the first review named for PR-22's lane (its L15) stays that
lane's item: recorded here, not changed here.
**Consequences.** An unpriced model is not used live: `runware:400@4` is
billed by compute and the snapshot holds measurements, not a price, so a
call to it is refused until the operator supplies an approved ceiling
(PR-22). The charge of the provider cannot be guaranteed to stay under the
estimate of the application; the freeze is what stops the spend when it
does not. A stage that is not named in the caps file blocks its calls, so
a new stage is added to the file by a person. The limiter bounds one
process: two workers may hold twice the places. No live call was made
under this record: the probe waits for a key and an authorized session.

## ADR-0056 — PR-25: the story and book pages, and what the library now reaches

*Status: accepted (PR-25)*

**Context.** The library of PR-23 and PR-24 holds the ten golden pages and
fifteen topic choices; the card of PR-25 names the pages still missing:
S07 (a story continuation for long text), S08 (a two-page story with a
real context image or a scene), I02P (number/chart/comparison), I03P
(palette/callout/process), M01 (a schematic map with notes), D01P (an
artifact/photo collage) and P01-P05 (opening, closing, service, padding
and the fixed facing-page panorama), plus the variants that make the
remaining types reachable: quote, speech, meta and the art-gated scenes.
The acceptance: every one of the 39 types reachable when its provider is
available, every optional type with gate and slot, no invented scene, no
claim of print readiness, the library at 24+ distinct usable layouts, and
book design QA (AC17, AC19, AC20). The lead ruled: a title is never shrunk
or truncated and the contract's four-line title must have a page, proven
with the contract's longest title; ADR-0056 is this record; the spec wins
where it disagrees with the card.

**Decision.**

1. Eleven documents join `travelbook/publishing/templates/`, schema
   version "2", style version "1", no new field and no new style token:
   the loader and the schema of PR-23 are unchanged. S07 declares four
   whole variants -- `plain` (a 136x156 continuation, nineteen literary
   lines), `with_quote` (a shorter continuation and a quote band sized for
   the full 1-5 lines the T06 contract admits), `with_speech` (a
   continuation and a speech band for the three lines of T08) and
   `with_character` (a narrow continuation beside a V05 character and its
   caption) -- each with its own continuation slot, the V01/A08 precedent
   of two whole layouts. S08 is the second spread of the library: verso
   title and story, recto a full-height context photo (`context_photo`,
   its caption on paper below it, as the golden S02 keeps) or a labeled
   generated scene (`scene`, the template's label riding the lower edge
   with permit, the golden S03 pattern); the spread counts two pages.
   (The third round moved the context caption off the photo; the first
   text here named the riding-caption reading -- superseded.) I02P takes I04, I07 and I09 in one 124x124 band at 1:1, inside
   all three contracts at once. I03P declares three whole variants:
   `palette` (source photo, measured palette band of 5.43:1 inside
   4:1-6:1, the sensory note), `callout` (subject, caption, callout bound
   to the same subject) and `process` (a 1:2 process column, the shape the
   I08 contract names, beside a note column). M01 carries the V11 map and
   its caption; the `no_map` choice carries the textual place names, which
   is the contract's own fallback for an unknown geography. D01P pairs the
   V12 artifact with a photo; `photos_only` is the choice without the
   artifact. P01 opening (title, optional subtitle, optional meta line;
   the `simple` choice is a centered title alone), P02 closing (a T10
   pull phrase; `with_quote` adds a final quote band), P03 service
   (colophon or imprint line), P04 padding (the empty `padding` choice the
   schema names a padding page, beside a `note` choice), P05 panorama: one
   V07 scene through two authored windows (rewritten in the third
   round, superseding the same-subject-halves reading of this
   paragraph; the amendment below carries the windows and the crop
   record).
2. Coverage is derived, not claimed. The report tool (derived from the
   library since the first round, as `tests/tools/coverage_report.py`;
   the production module `travelbook/publishing/slot_coverage` and the
   tool's present name, `tests/tools/slot_coverage.py`, are the third
   round's, which also handed the rows to `artwork.reachability`)
   prints one
   line per type -- the slots that take it and the variants that omit
   it -- from the library at run time; its output is committed evidence. All 31 content types reach
   a slot; the eight D01-D08 decorations are template-owned drawings (the
   loader refuses them as accepted pairs) and their kind vocabulary and
   placements are authored in PR-26. Art-gating is structural: a choice
   with a slot that only a generated type can fill always has a sibling
   choice without one (S08 `scene`/`context_photo`, S07
   `with_character`/`plain`); a collection or detail cell that also
   accepts the photo types is not art-gated -- the planner fills it from
   the photo, which is the contract's fallback, not an invention.
3. The four-line title (ruling R1). Titles are never shrunk or truncated;
   the contract lets T10 run to four lines and T01 to three. The bands
   that hold them exist since PR-24 and PR-25: A08.`title_high` and
   P01.`title_big` take the four-line title whole, S04.`title` and
   S08.`title` the three-line one. The proof is measured, in both scripts:
   the contract's longest title wraps to exactly four lines at the title
   style, fits the high bands, and is refused `too_many_lines` on the
   two-line and three-line bands -- overflow is named, never absorbed.
4. Distinctness and the count. (Superseded by amendment 7, which pins the
   count at 52, and by the merge of PR-24, whose amended subset rule
   bounds a pure-subset choice's uncovered area at 1,200 mm2; this item's
   "48" and its unbounded subset rule are the first round's reading.) A
   layout's signature is its rectangles and
   roles over every page of the choice (the count now reads both pages of
   a spread; before, it judged a spread by its first page alone). The
   empty padding choice of P04 is not a layout:
   it covers nothing, collides with no geometry and pads no count, so the
   count and the subset rule skip it.
5. (Superseded by amendment 6: the service and padding families declare
   NO unit kind, and the loader refuses a kind on them.) The kinds of the
   book pages were approximations the plan contract had
   not named yet: the first round declared `closing` on P03 and
   `topic` and `episode` on P04 (parity between content pages);
   the planner of PR-27 must treat the `service` and `padding` families
   specially, by family, not by kind. P01-P04 carry no `section`: they are
   the book's own pages, not scoped to a topic or an episode -- the
   running head above them is the book's, and the running head and folio
   zones themselves are renderer territory (PR-28), annotated in the
   preview only.
6. The reference render preview `tests/tools/reference_render.py` is
   development-only, adapted from the v0.3 reference (its paper and rule
   colours, its style table, its running head and folio zones) and written
   anew in this repository's idiom; nothing under `travelbook/` imports
   it. It draws sample words -- generic placeholders about the sheet
   itself -- set with the pinned fonts at the styles' sizes and wrapped by
   the capacity measurer, in Cyrillic and Latin; raster and vector slots
   are honest empty frames that name their types and fit, never a
   placeholder photo; a slot draws only the lines it holds and marks an
   overflow; a spread is drawn on both pages with the fold marked. The
   box-level sheets of PR-24 learned spreads. The previews are PNG, made
   with Pillow as PR-24's are; the PDF preview waits for the production
   renderer, and PR-28 repeats every proof made here.
7. Book design QA is pinned by test, at the geometry the templates own:
   every choice of the content pages tiles its page with no blank band
   above 20 mm and runs to the bottom margin; no decoration runs through a
   slot (the stronger of the loader's two rules, and the golden pages'
   own); a cover slot accepts only the photo or the bound panorama pair;
   the ranged vector slots hold the aspects their contracts name; the fold
   zone of both spreads holds no content.

**Consequences.** The library reaches all 31 content types and counts 52
distinct usable layouts (amendment 7; the merge of PR-24 keeps the count
at 52 with its amended subset rule); a story can continue without loss, run as a
two-page spread, be quoted, be given a replica or a drawn character, be
mapped, keep its ticket, and open, close and pad the book. Left open: the
decor pass of PR-26 (the D01-D08 placements at the catalogue's z, the
placement of each
decoration, S05's beats beside its panels); the matcher of PR-26/PR-27
weighs what a role set cannot (photo count, aspect, providers) and owns
the real reachability decision, including whether a required T06 quote
must find its slot in every book or be bounded by the plan; the kinds of
P03/P04 await the plan contract's own word (amendment 6 declares none
today); every proof on the preview
sheets -- line breaks, fits, the panorama seam -- is preview-only until
PR-28 renders it through the production renderer, and nothing here claims
print readiness.

**Amendment (the second round, after the first independent review of the
records commit).** The review's rulings G1-G9 bind this record.

1. The panorama is ONE component seen through TWO authored windows. A slot
   carries `source_window`, the part of the source it shows as fractions
   of it, and `same_asset_as`, the slot whose component it shows; the
   loader refuses a window outside the source, overlapping windows of one
   asset, a dangling `same_asset_as`, and a ranged type on a window whose
   implied whole-source aspect leaves the type's contract range -- with no
   exemption by id. P05's `windows` choice derives its numbers from the
   geometry: the source spans both content widths plus the two inner
   margins the binding eats, 152 + 14 + 14 + 152 = 332 mm, so each page's
   window is 152/332 of it and the 28/332 strip in the middle is shown
   nowhere -- gutter-safe by construction. The `whole` choice shows the
   source completely, the centre line in the fold; the matcher of PR-26
   may choose it only for an asset with no protected subject near the
   centre (integration), and originals of at least 3590x1276 px at
   300 ppi are PR-28's.
2. The subset rule of distinctness compares coverage PER PAGE of a spread,
   and a source window is part of a page's geometry. P05 is re-authored
   as two whole choices (`windows`, `whole`); a mutation that drops a slot
   from one page of a spread is refused.
3. The reachability report is PR-25's to own:
   `travelbook/publishing/slot_coverage` derives the coverage of all 39
   types from the library (supported / conditional with the gates named /
   unsupported with the reason), `artwork.reachability` wraps the rows the
   caller hands it -- the architecture rules let artwork import no
   publishing module -- and tests compare the production report with the
   committed coverage file line by line. The tool under `tests/tools` is
   named slot coverage and prints the production lines.
4. The note slots of M01, D01P, I02P and I03P accept T02 as PR-24's lede
   slots do, and each of the four templates carries a choice without a
   note: a book without interview answers still carries its map, its
   place names and its artifact. M01 grows `map_only` and `places_only`,
   D01P `artifact_meta` and `photos_meta`, I02P `chart_meta`.
5. All eight decoration types carry an authored decor slot -- a drawing
   named by its catalogue type, template-owned, filled by the matcher of
   PR-26 deterministically, never from the person's content. D03 (the
   frame of S08 around its story) and D04 (the medallion of P02) sit
   beneath their slots' z-order; the optional decorations live on pages
   the plan may skip (service, padding, panorama, opening, closing).
6. The service and padding families declare NO unit kind -- the loader
   refuses a kind there, and refuses a kindless narrative page; P03 and
   P04 declare none. This is the honest kind ADR-0052, section 11, left
   to this PR; of that section's three items the empty padding page
   exists (P04's `padding` choice) and the kind question is answered by
   declaring none; the mirrored margin of a spread's verso remains
   INEXPRESSIBLE in schema v2 -- P05 keeps the shared content box, and
   the question stays open beyond schema v2.
7. The count of distinct usable layouts is 52 (10 golden + 15 of PR-24 +
   27 of PR-25), six of them one-slot pages (S07 `plain`, P01 `simple`,
   P02 `phrase_only`, P03 `colophon` and `imprint`, P04 `note`); the
   specification's target of 24 holds without them (46).
8. The graphics slots are wired to PR-21's renderers by test at their own
   sizes (I04, I07, I09 at 124x124; I06 at 152x28; I05 at 100x24 riding
   its photo; I08 at 72x144; V11 at 120x92); the cover cuts of the cover
   slots are recorded in the evidence README, worst case per slot.
9. The samples the preview draws are about the sheet itself; a T02 is
   never set in the `small` style (P03's credits and P04's note take T05;
   the colophon's credits are produced by no layer today -- PR-27/PR-28
   make them from the trip's data); M01's `places` takes T09, the
   contract's type for a confirmed place, with T02 recorded as the spec's
   fallback; M01 and D01P carry three-line title bands while I02P and
   I03P keep two lines, recorded here.

**Amendment (the third round, after the second independent review).**
Rulings J1-J8 of `zcode-env/reviews/pr-25-review-v2.md` bind this record;
the correction of the Lead: `publishing` MAY import `artwork` -- what the
architecture table forbids is the other way.

1. Who owns the layer of a decoration: THE CATALOGUE. PR-21's rule stands
   ("the z-orders are fixed and unique"), so a typed decor slot authors no
   `z_index` -- the loader refuses an authored one (`decor_z_authored`)
   and reads the layer from `travelbook.artwork.decor`
   (D01 30, D02 31, D03 40, D04 45, D05 20, D06 50, D07 10, D08 35); an
   untyped rule must still author its z (`decor_z_missing`). The templates
   are made true under the catalogue's z: the frame of S08 is its ruled
   rectangle [18.8, 62.8, 161.2, 217.2], authored as the four border
   lines, 3.2 mm clear of the story it surrounds (the drawn inner
   hairline of PR-21 stays 0.6 mm outside the story column); the slots of
   P01 sit above its D07 texture at z 12; the dividers, the dashes, the
   stamp, the ribbon, the arrow and the medallion cross no slot, and the
   drawn INK of every typed decor slot, through PR-21's own drawing
   functions, is proved outside every slot of every variant -- the
   texture excepted, named: it is the one decoration the catalogue puts
   beneath the slots it backs.
2. The panorama's crop record (J4, the shares computed by
   `library.cover_shares` since K3 of the fourth round). `windows` shows
   the source 332x108 mm (implied aspect 3.07:1) and needs originals of
   at least 3921x1276 px at 300 ppi; `whole` shows 304x108 mm (implied
   aspect 2.81:1) and needs at least 3590x1276 px. At the ends of V07's
   contract range `cover` keeps, of each page's window, the full width
   and 65.1% of its height at a 2:1 source (29.8% of the whole source
   per page) and 76.9% of its width at 4:1 (35.2%); for `whole` the
   height share is 71.1% at 2:1 (35.5% of the source per page) and the
   width share 70.4% at 4:1 (35.2%); at the implied aspect there is no
   crop. By authoring, only the 28 mm fold strip (8.4% of the `windows`
   source) is shown on no page; `whole` shows the complete source with
   the centre line in the fold. The loader keeps checking the implied
   aspect against the type's range and never the asset; the real crop
   and each protected subject inside its window (spec/04 line 38) is the
   matcher's of PR-26, with a 2:1 test.
3. The truth about the decoration gates (J8 2, completed by K5 of the
   fourth round): every decoration's activation is the template's own --
   the contract rates each decoration "шаблон" -- so a decoration prints
   where its template prints. D05 on the service page, D07 on the opening
   page and D08 on the closing AND the service pages print in EVERY book
   (spec/04 line 39: opening, closing and service appear exactly once) --
   the catalogue's optional flag makes them optional types, not optional
   placements. The gate test asserts the EXACT set of typed decorations
   on the three book pages and fails when one is added, moved or
   removed. The genuinely optional placements are the ribbon of the
   padding page (parity may need it) and the dotted line of the panorama
   (only when a V07 exists); the test fails when an optional decoration
   moves onto a page every book holds.
4. A binding is two windows on one asset: `same_asset_as` names only a
   slot that carries a `source_window`, and a bound slot carries one --
   refused otherwise (`same_asset_needs_window`, two fixtures).
5. The `places_only` choice of M01 (one T09 line, about 140 mm blank
   beneath the title) is recorded for PR-26's fill bound; I05's contract
   names no aspect ("геометрия слота"), so its 100x24 slot on I03P has no
   contract minimum to miss, and the two-shape contract of I08 ("3:1 или
   1:2") is met by the slot's exact 1:2.

**Amendment (the fourth round, after the third independent review and
the merge of PR-24).** Rulings K1-K7 of `zcode-env/reviews/pr-25-review-v3.md`
bind this record, and the merge rulings MG1-MG3 decide the two collisions
the merge stopped at.

1. A decoration is an AUTHORED BOX (K1, the high finding). PR-21's
   renderer draws every decoration inside a box whose size feeds the
   drawing, and a placement needs both extents above zero -- a rule is
   therefore no decor slot. Every typed decor slot names a box: the nine
   D08 rules and the panorama's D02 dots keep their centre line and are
   4 mm high; S08's four D03 border lines are ONE D03 slot with the box
   [18.8, 62.8, 161.2, 217.2]. Nothing derives a box. The loader refuses
   a typed decor slot with a zero extent (`decor_needs_box`); an UNTYPED
   rule, the furniture of a page, may still be a line. The frame is the
   one decoration drawn AROUND content: a slot wholly inside its box
   keeps at least 3.2 mm from every edge (`frame_too_tight` below that),
   a slot that crosses the edge is refused as any decoration is, a slot
   wholly outside is free -- no other type gets the exception. The schema
   says a typed decoration's rect_mm is a box; the harnesses draw it as
   its box. WHY: the drawing is drawn IN the box the template authors,
   so the box must be authored, never derived from lines.
2. The merge rulings. An empty variant is the padding family's alone
   (MG1): the loader names the family in one constant (`PADDING_FAMILY`),
   P04's `padding` choice loads and selects nothing, and the same
   declared-empty variant on a content template is refused
   (`empty_variant`, PR-24's rule unchanged). The label rule holds per
   variant (MG2): a labelled slot's hosts and strangers are the slots of
   the variants that carry it, never all the slots of the page -- a slot
   that is only an alternate on the page (S08's `context` against
   `scene`) is no stranger; S08's `scene_label` is re-encoded to the
   label shape the schema requires, exactly as PR-24 re-encoded the
   golden S03 slot, and its rect does not move. One distinctness rule
   (MG3): per page, the source window in the signature, the amended D2's
   uncovered-area bound of 1,200 mm2 and the band containment, whichever
   is stricter.
3. The crop shares are computed, not typed (K3): `library.cover_shares`
   answers the width, height and per-page source shares of a cover
   window; the reviewer's figures (65.1 % of the height at 2:1 for
   `windows`, 71.1 % for `whole`; 76.9 % and 70.4 % of the width at 4:1)
   are its pinned answers.
4. Recorded for PR-26 (K7 6): at 100x24 the matcher bounds an I05 text
   to two lines -- three and four lines draw outside the box because
   PR-21's `_finish` checks the slot, not the box
   (`renderers.py:430-450`); the fact is PR-21's lane to fix, and the
   slot is not enlarged here.
5. The kinds/decor_type pairing has ONE home, the loader's
   (`KIND_DECOR_TYPES`, K7 5): a kind that disagrees with its
   `decor_type` is refused at load (`bad_decor_kind`).
## ADR-0046 — The writing of L5 is checked before it is paid for, and every write carries the version of the text

*Status: accepted (PR-17)*

**Context.** The job that writes the units of a plan asks the model once per
unit, and every call is paid for. The input of a write is built from the plan
in force and the snapshot of the revision; the answers the trip itself was
given live in its context, outside the collections of the snapshot; the word
bands a snapshot offers are estimates, and the measured bands come with the
template library (PR-23). What a quote said must be provable from the stored
rows. The independent review of PR-17 found the paid calls made before the
job knew the work could not succeed, a citable source sent as nothing, bands
with zero tolerance, a superseded manuscript reachable through a replayed
call, and no version of the manuscript as a whole.

**Decision.**

1. Check first, pay second. Before the first call, the handler checks: the
   trip in force (`trips.services.revision_in_force` outside a transaction;
   a deleted, removed or moved trip is 409 `conflict`, nothing asked); the
   cap `WRITE_UNITS_PER_JOB` on the units one job writes (a plan over the
   cap is written one unit, or one range of units, per job); a dry
   `build_write_input` for every unit the job wants, so that a unit that
   makes no input fails the job before a word is paid for; and that every
   source the user protected can be cited by a unit of the job — the plan's
   own check, repeated on the snapshot of this job. The trip in force and
   the plan in force are checked again at the top of every unit, before that
   unit is paid: a trip that moves, or a plan that is replaced while the
   earlier units are being written, stops the job before the next call.
   What the units may cite and none did is found only after the book is
   written: the job fails 422 `missing_protected`, what was written stays
   stored. spec/03:25 also allows a bounded L5 rewrite of a unit that may
   cite the missing source; that is not done here, and the job dead-ends
   instead. Recorded as it is: "one range of units" is a way to split a plan
   over several jobs that this PR does not implement — the payload of a job
   names one unit (`unit_ref`), and a range needs the runner (PR-05).
2. Evidence fails closed. One lookup decides whether a citable reference has
   a record: the collections of the snapshot first, then the answers of the
   trip's context, looked up where they are, the way an observation is
   looked up inside its photo. A citable reference without a record refuses
   the unit (422 `invalid_input`); a reference named in `may_cite` is always
   sent with its record. A quote or a speech (T06, T08) that can cite no
   answer with an original text is refused before anything is paid for:
   every attempt would fail.
3. The word bands are approximate (spec/03:25). A band admits its range
   widened on either side by a tenth of the band's width, at least one word,
   and never admits fewer than one word: a text has at least one
   (`write_validation.BAND_TOLERANCE`, `band_admits`; the rounding rounds
   half to even, so a band of width 5 takes a slack of one). The band
   numbers of the synthetic snapshots are the lane's invention — both
   fixtures say the same of the short band of a story; the authoritative
   bands come with PR-23, and the tolerance and the example texts are
   re-validated against them at integration. Recorded as it is: the copied
   prompt tells the model neither the tolerance nor the rule of the quoted
   passages, and the host enforces both after the answer. The rule of the
   marks is told where a version of the writing may tell it — in the next
   version of the writer's prompt, which this PR writes (item 12); the
   tolerance is told by nobody, and stays with the measured bands of PR-23.
4. A passage a block puts in quotes is the words of an answer it cites,
   whether or not the block says `exact_quote` of itself; a quote (T06) and
   a speech (T08) are exact quotes always. One reader reads the marks, for
   the writing and for the review alike (`contracts.quotes.quoted_runs`):
   «…», „…“, “…”, ‘…’ and straight "…"; a straight-quoted passage may run
   across a line break; a run of one word counts when it has a letter; a
   mark that is never closed takes the rest of the text; a mark inside a
   passage belongs to it, and nothing nests. A verified exact quote stores
   where its text lies in the original it was compared with — the first
   place of the normalised text in the normalised original
   (`contracts.quotes.normalize`), two columns of the block, set at apply
   time; the place runs forwards, and a block that is no exact quote carries
   none (a constraint of the database). From the stored rows a later reader
   can compare the quote with its original again. The quoted passages of a
   block that is no exact quote are verified, but their places are not
   stored: a block keeps one place, and its text component keeps the words.
   A refusal names the passage by its first sixty characters, so that a long
   passage does not make a long failure.
5. A block of one unit's manuscript never fills the text spec of another
   unit. What refuses it, where: on every path of today the writing's
   validator refuses first (`unknown_spec`, 422 `invalid_contract`) — a
   block can only be made from a spec the unit has; the service guard behind
   it (`manuscript.tied_specs`, 422 `invalid_input`) is what a pairing that
   would reach the blocks some other way would meet. The database says
   nothing in this PR: the unit of a spec lives in another table, and a
   composite key would remake the plan's models. The database trigger that
   ties a block's spec to its manuscript's unit is PR-16's to add; it is
   queued for its next round.
6. A call id whose manuscript a later write has superseded is answered 409
   `conflict`: a replayed call never hands back a write that is not in
   force. A call replayed for another input — a snapshot that moved on, a
   prompt that changed — is answered 409 `conflict` as well (`DRIFTED_CALL`),
   and the runner classes it as final; a call named for another trip or unit
   is a `ValueError`, for it is not this delivery at all.
7. The version of the text of a unit is the number of its write in force:
   one column, `number` — the first write of a unit is 1, the write that
   supersedes it is 2 — and there is no counter beside it. No plan row is
   ever changed by a write: the query set of the plan refuses every update
   and every removal, as it always did, and the rows of the plan are the
   same before and after a whole book is written. The preview API and the
   page state that number per unit. A replan makes a new plan whose units
   start at 1 again. For the review of L5 (PR-18): no counter; a review and
   an approval are keyed on the `Manuscript.id` of the write in force, and a
   changed text is detected by comparing that id or the content hash.
8. "One writer, written once" holds by the services and the ORM guard: the
   catalog's `add_text` makes the text component for the request of a text —
   it stores the text as it was asked for, hashes it, keeps the provenance it
   was given and leaves the component pending review; it refuses an empty,
   over-long or unstoreable text, and for a text asked for by L1–L4 it
   refuses any text but the one the request was checked for. The query set
   of the plan refuses every update and every removal, and `apply_write` is
   the only writer of manuscripts. The manuscript rows have no database
   trigger — the evidence rows have one (ADR-0032), and the plan rows have
   one (ADR-0045).
9. The bands of a snapshot are read once, by one reader:
   `snapshot.band_range` says what an offered band admits for a type and a
   role, and `None` when the band is offered without a word range;
   `bands_for` says which bands are offered, which is what the check of the
   plan needs. The writing and the plan check no longer read the bands
   twice, and the writing's validator no longer imports what is private to
   the plan's.
10. What a text can keep as it was typed is one shared rule, said once
    (`contracts.checks.unstorable` and `named`): a lone surrogate, a control
    character other than the line breaks a record keeps (newline,
    tabulator, return), and the bidirectional controls are refused; every
    other format character is kept as typed — the zero-width joiner of a
    family emoji, the zero-width space, the soft hyphen, the direction
    marks. The writing's validator and the catalog's `text_problems` say it
    with the same words, and the refusal names the code point. The
    comparison of a quote (`contracts.quotes.normalize`) drops every format
    character from both sides — the stored text keeps what was typed — and
    the word count reads the zero-width marks U+200B–U+200D as separators,
    so they do not join two words into one.
11. The handlers of a paid call refuse to run inside a transaction
    (`RuntimeError` before the first paid call): the runner (PR-05) holds no
    transaction around a handler, and a paid call inside one would hold the
    row of the trip across the call. The snapshot of a write is stamped with
    what it was built for, as the plan's is, and a view stamped for another
    trip or revision is refused by the store. The plan in force is read
    before the revision, whose row is locked; whether it is still the plan
    in force is one predicate of the services
    (`services.plan_in_force`), at the loop of the writing and at the store
    of a write alike.
12. The words of the writer are versioned files, and the versions are
    pinned. The copied prompts of the handoff never change, and the
    handoff's baseline holds their hashes. A change of the rules is a new
    file under `prompts/next/` (`l5_write.v2.md`), and the versions baseline
    of this project (`prompts/next/baseline.sha256`, read by
    `loader.next_versions`) holds one SHA-256 line for it: a version is a
    new file and one baseline line, never an edit of a file in place, and
    never an instruction written in code. A test refuses a file under
    `prompts/next/` that no line lists, a hash that does not match, and a
    listed file that is missing; an empty next version is refused at
    start-up (`loader.load`), since it would change the version a write
    records while the message carries no rule. The next version enters the
    message behind a neutral separator (`writing._NEXT_SEPARATOR`) — no
    wording of the host inside the prompt — and the separator is part of the
    hashed text: the version a write records (`prompt_version`) hashes the
    copied text, the separator and the next version together, so the
    identity of a version covers every character of the message that depends
    on it. The consequence for the rule that a unit written from the very
    same input is not asked again: a unit written under another version
    counts as another prompt, and a redelivered job pays again; no such
    redelivery exists before release.

**Consequences.** A unit is never paid for and then refused for a reason the
job could have known: the refusals of the input, of the cap, of the stale
trip and of a protection that cannot be kept all come before the first call,
and the refusals of what the model wrote come as the gateway's single repair.
The tolerance is a decision to revisit with the measured bands of PR-23; the
handoff's own example story, eight words, passes under the lane's band as it
is. The guard of the unit tie is not reachable on the paths of today — the
validator refuses a spec the unit does not have — it is what a future path
meets, and the database holds no rule for the tie in this PR. The version of
the text of a unit is its number, counts its writes, and says nothing of the
quality of a text: the review of L5 (PR-18) and the human gate decide that.
What is left open: the bounded rewrite of a unit that may cite a protected
source nobody cited; the range of units per job; the prompt telling the model
the tolerance of the word bands — with the measured bands of PR-23. The rule
of the quoted passages is no longer open: the next version of the writer's
prompt carries it (item 12).

## ADR-0045 — The literary plan is paid for once, for a snapshot a plan can be made from

*Status: accepted (PR-16, fix round)*

**Context.** The independent review of PR-16 found that a redelivered job paid
for a second plan and stored it, that the model was paid before the trip's
state was checked, that a protected hero was "carried" by a request that only
mentioned it among its sources, that a snapshot no plan could satisfy was
paid for all the same, that whatever the builder returned was sent to the
model whole, and that the plan's tables had no written-once trigger of their
own.

**Decision.**

1. One job, one plan, one paid call. `EditorialPlan.job_id` is a nullable
   unique id (no foreign key until the runner exists). The handler answers a
   delivered job from the database before it builds anything; `apply_plan`
   stores the job id in the plan's own transaction, under the trip lock; the
   `model_call_id` lookup stays as the second guard. A plan for one call made
   for another trip or input is refused with 422 `invalid_contract` and the
   path `$.model_call_id`; a redelivery of the job is answered whatever its
   input says now. The concurrency caveat: two live handlers of one job can
   both pay -- one plan is stored, and the second payment is stopped only by
   the key of one logical call that the gateway makes (PR-06); a concurrent
   test of that key lives there, with the lease of the runner (PR-05) to
   outlast the transport.
2. Check first, pay second. The handler runs
   `trips.services.revision_in_force` before it reads the snapshot; the
   service keeps the authoritative check inside its transaction. A trip that
   moved on or was deleted is 409 with nothing asked of the model.
3. What "carrying" means. A protected asset or object is carried by an
   available visual request whose subject it is (a request record that names
   no subject keeps the wider rule: everything it mentions); a protected
   story is carried by a unit scoped to it, or by one of its text specs that
   cites it or is about it -- never by a name in the unit's own sources.
4. A snapshot no plan can satisfy is refused before the call (422
   `invalid_input`, the path named): a protected asset or object that no
   available request can carry, and any protected `component:` or `unit:`
   reference, which was skipped in silence before.
5. The three tables of a plan are written once in the database as well: a
   trigger refuses every `UPDATE`, and every `DELETE` but the deletion of an
   inactive or gone trip, reached through the plan a row belongs to. The
   editorial twin of the evidence trigger (ADR-0032, item 6).
6. The model is sent the contract and nothing else: only the twelve keys of
   spec/03 are serialised, whatever the builder returns; a value shaped like
   a key of the private storage (the grammar of `core.storage`) is refused
   with its path, and an address under a key of the builder that names a
   reference, a key, a path or an address -- never under the free text of
   the person; the snapshot names the trip and the revision it was built
   for, and a snapshot of another trip or revision, or one that names
   nothing at all, is refused by `make_plan` before the call and by
   `apply_plan` before anything is read -- with no trip id in the payload.
7. Compaction never keeps less than `KEEP_CHARS` of a beginning, and the
   last rung of the ladder keeps `KEEP_CHARS`, not nothing; below the bound
   at that floor the snapshot is refused with the count against the bound.
8. `supersedes` stays `RESTRICT` where the evidence of knowledge uses
   `CASCADE`: a replaced plan stays as long as its successor, and both leave
   with the deleted trip.
9. The owners are asked about the records of the kinds they answer for, when
   the snapshot names its trip and revision, and their two verdicts are told
   apart as the reference registry tells them apart: a record of another
   trip, or none at all, refuses the snapshot with the reference named; a
   record no longer in force is left out of what is sent, and the omission
   is recorded -- the count per kind and the references in the compaction of
   the plan, and one warning line with kinds and counts only. A kind without
   an owner is left as it is; the builders of PR-15 answer for the rest at
   integration, with one query per kind there.
10. `current_plan` is a read and takes nothing: one query, no lock -- the
    active trip, the revision in force read from the database, never from
    the instance; a deleted trip answers None, and a read of what is gone is
    404 by the rule of inaccessible objects, never 409.
11. What the records keep as it was typed is one shared rule (S1), said by
    the validators of an answer and said again, with the same words, by the
    services that write what the answer asked for. Its home moves to
    `travelbook/core/text.py` (PR-08, the first of the lanes to merge):
    `contracts.checks` holds the rule for now and hands it on there, and the
    call sites of `catalog`, `knowledge` and `editorial` call it through it.
    `trips` keeps a NAME clause on top of the rule: a trip's name is one
    line, and a line break and a tabulator are refused there by design --
    stricter than the rule, which keeps them.

**Consequences.** A job delivered twice is answered from the database: one
plan is stored, whatever the gateway answers. The caveat of item 1 holds:
two live handlers of one job can both pay, and the second payment is
stopped only by the gateway's key for one logical call. The host refuses a
snapshot whose protected records are gone rather than paying for a plan
that cannot be accepted. The tests of the round stand in for three
neighbours that do not exist yet -- the runner (PR-05), the gateway
(PR-06/07) and the snapshot builder (PR-15) -- and for the owners, which
answer in force for every record the synthetic fixtures name. The character
bound is a stand-in for the token bound the gateway verifies (PR-07). The
structural keys of the snapshot -- the names and suffixes this lane takes
for "a key, a path, an address and the lists of them" -- are this lane's
guess until PR-15 names its own; they give way there, with a contract test
on its real output, lists of file keys included.

**What is left open.** The detail batches of spec/03: the compact manifest
says what was cut, and nothing of it is retrievable in this pull request; a
contract test on the real output of PR-15, the token bound, and the
registration site of the handler are rebase items.

## ADR-0057 — PR-26: the deterministic slot matcher, its bounds and its ranking

*Status: accepted (PR-26)*

**Context.** The card of PR-26 names the bounded candidate matching over the
fixed slots: feasibility (ready against producible), role/type and
subject/scope/story links, required ids, crop and text metrics, protected
coverage, unique usage, a bounded search whose cap is distinct from
``no_fit``, and a stable ranking -- deterministic, no model call, no
coordinate search, no semantic score. The matcher stands on the library of
PR-23/PR-24/PR-25 at its fourth round (``16277b7``, the lane rebased, the
earlier head of ``88866d0`` left behind). The facts the lane works by are
the Lead's integration record (`zcode-env/reviews/pr-26-integration-v1.md`),
its decoration lines as replaced by the third review's section "For PR-26",
and the fourth review's section "For PR-26 at this head"; where they differ
from the card, they win. A writer before this round had left one commit of
matcher code and one uncommitted file; what was true against the final
library was kept, the rest changed -- item by item in the evidence README.

**Decision.**

1. The service is pure and offline: ``match_unit(unit, template,
   candidates)`` answers with one ``MatchResult`` per choice of the
   template -- ``matched`` (every slot of the choice filled, unused ids and
   per-slot feasibility carried), ``no_fit`` (a stable reason: the prepass
   refusals at zero nodes, ``exhausted`` when the search ran out),
   ``search_limit`` (the node cap stopped it mid-flight -- the
   specification's two names are never mixed), ``skipped`` (the service and
   padding families: the book's own pages take no unit, by FAMILY, never by
   kind). ``ranked`` orders the matched results by spec/04 line 37: the
   L5-authorized forms first, then no immediate repeat, then the recent
   occurrences of the template and of its family (the last four entries),
   then a density other than the last choice's, then the stable id -- and,
   within one template, a covering panorama before a disjoint one and the
   declared variant order after that. The same inputs give the same order in
   any process.
2. The search is finite backtracking over the choice's slots, ordered at
   every step by fewest remaining candidates (spec/04 line 36), protected
   candidates tried first, then the plan's priority, then the stable id;
   bounded by ``max_match_nodes`` (``MAX_MATCH_NODES``, 50 000 per template
   choice). The two window slots of a panorama are ONE assignment unit: one
   component, ONE use of the asset, counted once (a second feasible
   panorama candidate stays unused). Every ``must_use`` id is placed or the
   unit is ``must_use_unplaceable``. The benchmark the card names is kept in
   the deterministic currency -- nodes, not wall-clock: against a generous
   pool of every pair it declares, the worst search in the library is 10
   nodes (A03 ``default``); the cap is never reached (test).
3. Feasibility. A slot accepts its exact ``(type, role)`` pair. A candidate
   that is not ``ready`` fills a slot only when the availability profile has
   a producer behind its production (the registry lifecycle's seam --
   ADR-0048; the draft before this round threaded the profile through and
   never consulted it -- fixed). A ready text is measured at the slot's one
   size through ReportLab's own ``TTFont`` objects of the pinned files
   (``stringWidth`` x 1.02, the no-kerning margin; ``registerFont`` and
   ``getFont`` are never touched, pinned by test), a no-break space belongs
   to its word, and overflow is named (``word_too_wide``,
   ``too_many_lines``), never shrunk. A ready raster is judged on its
   type's aspect range over the whole source, and inside a ``source_window``
   on the window's own pixels; on ``cover`` the real crop of the asset's
   aspect is computed and a crop that loses a subject box is no fit; the cut
   shares and the effective resolution travel on the ``Placement`` (the
   producer crops inside them; ``min_dpi`` is a warning here and the proof
   gate of PR-28 later).
4. The fill bound is 0.125 -- ONE EIGHTH of the slot's height. Its origin:
   the TOP of the line range the catalogue names for a bounded text type
   (T01 1-3, T03 1-2, T04 1-3, T06 1-5, T08 1-3, T09 1-2, T10 1-4 lines;
   T02, T05 and T07 name a budget and are never refused by it), times the
   line height of the slot's style, against the slot's height. The
   library's honest minimum is the map edition's two meta lines at 21.6 %
   of their band (M01 ``map_only``.``edition``, T09 in 36 mm); the
   defective pair the second review of PR-25 recorded -- one T09 line in
   the 150 mm places band of M01 ``places_only`` -- reaches 7.5 % even at
   the contract's top of two lines. The eighth sits between them with
   margin on both sides, and the sweep over all 195 bounded pairs of the
   whole library refuses exactly that one pair and no other (test). The
   bound judges the contract, not the text: a producer is asked only where
   its product can keep the slot from staying mostly empty.
5. The panorama. ``windows`` is the disjoint choice: the 28 mm strip between
   its windows (8.4 % of the 332 mm source) prints on no page, and a
   subject the strip cuts is a ``strip_cut`` warning on both window
   placements. ``whole`` is the covering choice, the centre line of the
   source in the fold: admissible only for an asset whose centre is empty,
   the centre being the strip the disjoint sibling leaves out; a subject
   reaching it refuses the choice. The crops are computed, never typed: at
   a 2:1 source ``cover`` keeps 65.1 % of each window's height
   (``whole``: 71.1 %), at 4:1 76.9 % of its width (``whole``: 70.4 %) --
   the numbers of PR-25's evidence record, pinned by the matcher's tests.
   And on both spreads nothing sits within 14 mm of the fold
   (``FOLD_ZONE_MM``): the zone is the template's own guarantee -- the
   matcher authors no placement -- and a choice whose slot reaches into it
   is an honest ``no_fit`` (``fold_zone``).
6. Kinds and pages. P01 declares kind ``opening``, P02 ``closing``: a
   template that declares unit kinds takes no unit of another kind
   (``unit_kind_refused``) -- one unit of each, by kind, is the plan
   contract's phrase and now the matcher's guard as well; P03 and P04
   declare none and are skipped by family before any candidate is asked.
7. The decor pass. ``decor_fills(template)`` resolves every decoration that
   names a catalogue type and sends its authored box --
   ``ArtSlot(decoration.rect.w, decoration.rect.h)`` -- through
   ``artwork.decor.placement(decoration.decor_type, slot,
   z=decoration.z_index, clip=None)``: the sixteen boxes the fourth review
   lists, the layer the loader already read from the catalogue, no grouping,
   no canvas, no z of the matcher's own, never from content. A decoration
   that names no type is the page's untyped furniture and the renderer's. A
   template the package cannot draw is ``no_fit`` (``decor_unavailable``).
   The stamp (D05), the texture (D07) and the rules of the closing and
   service pages resolve whether or not their page is ever matched; a
   skipped result carries no decor fills of its own.
8. The callout bound. I05 at the authored 100 x 24 takes two lines of 22
   characters -- 44 -- by the renderer's own estimate (``LETTER``, the
   box shares of ``_callout``), and the renderer checks its slot, not its
   box: three drawn lines run outside the box without a refusal (K7 6 of
   the third review of PR-25). The matcher mirrors the estimate
   (``callout_text_budget``, ``callout_fits``) and refuses a ready callout
   whose text lays past the budget; the mirror is pinned against the
   renderer itself by test (44 characters draw two nodes and are accepted;
   45 draw three and are refused by the matcher). ``M01`` ``places_only``
   and the callout are the only two bounds; the fillability tables of
   PR-25 move nothing.
9. The labelled slots take no component: the renderer draws the template's
   own words. Wrong captions and memories are refused by the bindings --
   a caption compares subject, scope and story (``same_subject_as``, with
   ``same_subject_roles`` governing the roles its template names), a
   memory headline shares its story -- and the wrong-reference pools are
   ``no_fit``, never a silent mismatch.

**Consequences.** The planner of PR-27 takes ``match_unit`` and ``ranked``
as its per-unit decision and owns what the matcher does not: the unit order,
the page count, the omissions, the book-level exactness of a hero and the
count of the book's own pages. The crop metric on a ``Placement`` is the
producer's contract; ``search_limit`` recovery (a bounded retry or ordered
alternates) is the planner's, named nowhere here. The benchmark's 10-node
worst case says the library's searches are shallow by design; the cap is
headroom for the planner's wider pools, not a tuning knob. The tests are
``tests/test_templates_matcher.py`` (52), green with the twelve-file battery
of PR-25 (854 passed on the final code head); ruff, format, the migration
check and both engineering-kit commands exit 0. Full suite: not run locally,
for CI.

**What is left open.** The callout mirror duplicates six constants of
PR-21's ``_callout`` -- its cross-check test fails loudly if the renderer's
box changes, and the true fix is PR-21's or the renderer's to take back.
``M01`` ``places_only`` stays a choice a bare T09 cannot fill: the plan
carries the contract's T02 fallback or replans; enlarging the slot is
PR-25's call and was declined there. The mirrored margin of a spread's
verso stays inexpressible in schema v2 (ADR-0056). The wall-clock cost of a
match is measured nowhere on this computer -- CI times the suite; a
timing benchmark, if the Lead wants one, is a CI question, not a lane one.
## ADR-0047 — The review blocks the flow, not the person; one review per round; the approval is of one revision

*Status: accepted (PR-18)*

**Context.** PR-18 wires the review of L5 into the job flow and gives the
owner the manuscript page and the Generate and Approve endpoints. The
reviewer is a call of the model, and what the model says is a finding, never
a proof ("model reviewer not proof, human gate", spec/03); the code proves
what it can check against the originals -- an invented quotation (now on its
own, not only when the model flags one) and a protected source no text
cites. The independent review of the first state of the branch found that a
critical remark of the model alone failed the review job and left the owner
no way forward, that a trip could be approved once ever, that a repair round
could pay for several reviews of one text, and that a plan job running again
paid for a second plan. This lane runs against an older `main`: no jobs app
and no gateway; the queue, the request record and the completer are the
stand-ins of `tests/`.

**Decision.**

1. The status machine. The flow reports of the jobs of a revision, and the
   manuscript state answers with one of: `empty`, `running`, `waiting`,
   `stopped`, `failed`, `blocked`, `ready`, `approved`. A FAILED job decides
   the state only while it is the latest of its logical step -- and for a
   write, only while the round still waits for the unit it named: a failure
   of a plan a later plan replaced decides nothing. `blocked` is a state,
   not a failure: a review that finds a critical issue no bounded step can
   cure ends its job done, keeps the review, and the state says what the
   owner can and cannot do about it.
2. Block the flow, not the person. A block is `proven` when it rests on a
   fault the code checked -- a quotation that is in no answer cited for it,
   or a protected source no text cites (spec/05 invariants): the text cannot
   be approved (409 `blocked`), no acknowledgement carries it, and the page
   names the rule and the way out -- a correction, a new revision. A block
   on the critical remarks of the model alone is `unproven`: the review ends
   done, the page shows each remark as the word of the model the program did
   not check, and the owner can approve on one explicit confirmation.
3. The acknowledgement. `approve` takes `acknowledge_review` (the id of the
   review in force) and `acknowledge_issues` (the ids of its open critical
   remarks of the model; an issue's id is its place in the review, and a
   review is written once, so the places are stable). The approval is
   recorded only when both name exactly that review and exactly those issues
   (409 `critical_unacknowledged`); when no such remark is open, both stay
   absent. `Approval.acknowledged_review` and `Approval.acknowledged_issues`
   keep what the owner read -- a record, never a proof of the text.
4. One review job per round. The review job is keyed by
   `{"plan_id", "after": the number of the last review}`. The write that
   completes the manuscript and each repair of a round ask for one job; a
   review delivered before its round is over ends stale and asks nothing,
   and the step that ends the waiting asks again -- under the same key
   while the words and their citations are still the ones that review read,
   under the key of the round's own review once a repair has moved them (a
   repair that adds what it had to cite is one of those: it changes the
   hash of words and citations without changing the words).
   `text_hash` names the words of the text, not the write that holds them:
   identical words are not reviewed again, whatever wrote them. Amended in
   the fourth round of PR-18, and this reverses the second review's note
   above -- its answer (3): "no citations in `text_hash` (it would buy a
   second paid review)": each block's `source_refs` enter `text_hash` too,
   sorted, for their order is no part of what the text says, and what a
   text cites is part of what its review read -- identical words with other
   citations are another text, get their own review, and the approval binds
   that hash of words and citations. No migration: the column stays, and no
   row exists in production.
5. A plan job that runs again finds its plan by its input before the
   completer is asked: a first plan is the plan of this revision with the
   same `input_hash` and no predecessor; a replan is the plan that
   superseded the plan of the review the job names. Only the writes still
   missing are enqueued. A write step is done when a write of its unit
   answers the review it is for (`Manuscript.objects.filter(unit=unit,
   answers=review).exists()`), and a repair is asked for a critical or a
   major issue only; a minor one stays a warning.
6. The approval is of one revision (`Approval.objects.filter(trip_id,
   revision)`): a correction is approved on its own. The approver is the
   user of the request, checked against the owner under the lock of the
   trip; the replay of a generate or an approve is read under the same lock.
   `approved` is said of the text in force only while it hashes to
   `Approval.input_hash`; otherwise the page says the approved text was an
   earlier one.
7. What the reviewer sees: the plan, the whole manuscript in force, and the
   originals of the answers the text cites plus what the user protected --
   and nothing else. A contradiction with evidence the text does not cite is
   outside what one review can find; that is left to the human gate.
8. A manuscript that does not fit one review call is refused whole, with
   422 `invalid_input`, the characters and the bound named, and the message
   says what does not fit -- it never blames the contract. There is no
   batching in this pull request.
9. The replan is blind: the planner is not told which protected source was
   missing; the plan prompt is the baseline and is not edited here.
10. The bounds are settings with the spec values as defaults and no ceiling
    in config (`L5_MAX_REPAIRS_PER_UNIT`, `L5_MAX_REPLANS`); they are not
    part of the per-revision limits snapshot. What was used is read from the
    rows. The snapshot and a ceiling are checked at the integration.

**Hooks shaped for the stand-ins (replaced at the rebase).**
`services._close_interview` and `flow.jobs()` (the lazy import of the job
services), and the idempotency record of `editorial.idempotency` standing
for the request record of the trips. The payload and the result of a job
are no hook any more: what a decision needs is read from the rows and from
the report of the runner in the shape main gives -- `flow_status` reads the
queue through the runner's `jobs_of(trip)`, filters `running`, `failed`,
`latest` and every count by this layer's `OPERATIONS` (another operation's
job is not the manuscript's state), and the counts of the state come from
those rows, not from a `counts` of a payload. The ask itself is narrowed in
the question: `jobs_of` is called with this layer's operations, so that a
page view does not read every job of the trip -- a filter by operation is
asked for of PR-05's `jobs_of` at the rebase. Main's jobs services replace
the hooks that are left; the review's integration list is the Lead's work
at the rebase, item by item (here, as the review numbers them): 1. delete
`editorial/idempotency.py` for `trips.idempotency_key`,
`trips.request_fingerprint` and `trips.answer_request`; 2. done on this
lane: `flow_status` reads `jobs_of(trip)` of the runner and nothing of a
payload or a result -- at the rebase, against main's `progress` and
`jobs_of`, only the names are to be confirmed; 3. map the status names
(`succeeded`, `canceled`, `paused`); 4. map the error shape (text `error`,
`error_code` and `retryable` separate); 5. call the retry as
`retry(trip, job_id)`, and the ask of a round tolerates a 409 of a retry
another step won (it re-reads the job from the runner); 6. the enqueue
semantics (main returns an existing job as it is); 7. register the handlers
at start-up; 8. read `retryable` from the runner for the runner's own
automatic retry alone: the person's retry of a refused output is never
taken from it, for on main a 422 is `retryable: False` and following the
record there would strand the revision the refusal left, with no way
out named (the person's retry makes a new paid call; `UNRETRYABLE` of
this lane stands until then); 9. build the checkpoint of the review's paid
call on main's `jobs.checkpoint`, and rewrite the redelivery tests against
the real runner: today, without it, a review call whose storing failed is
paid again on a retry -- what a run stored it stores for itself alone, and
the job keeps nothing of the call to replay; 10. decide the
phase moves against main's `trips.move_phase` table.

**Consequences.** The model can stop a text but cannot fail it: what the
model alone says waits for the owner, and what the code proved blocks
without an exit inside the revision. A paid call is made only for a step
whose effect is not already stored, however often a job is delivered.
PE-19 and PE-20 are exercised offline through the scripted reviewer; PE-21
stays `not_run` for the model, and its orchestration test follows the
behaviour of this decision -- a block on the word of the model is a state
the owner answers for, and nothing calls it a failure the specification
mandates. The full live path (review, generate, approve against the real
gateway and runner) is waiting for integration, like every lane's module.
The independent reviews of PR-18, in order: the first found 3 high, 5
medium and 12 low; the second found 3 high, 2 medium and 12 low; the third
round applied the second's E-rulings; the fourth found 2 high, 3 medium
and 12 low (rulings T1–T10); the fifth found 0 high, 2 medium and 9 low
(rulings U1–U11, tests written first and seen red where a code change or a
missing proof was the point). Every finding is fixed with its regression
test; the proof of the branch's final state: 369 passed on the nine files
(`test_editorial_flow`, `test_editorial_review`,
`test_editorial_generation_api`, `test_editorial_page`,
`test_manuscript_preview`, `test_contracts`, `test_architecture`,
`test_migrations`, `test_editorial_written`), exit 0, and the rest of the
records as integration work (`docs/evidence/pr-18/README.md`).
## ADR-0048 — The component registry and its lifecycle: what the catalog rules

*Status: accepted (PR-19)*

**Context.** PR-19 gives the catalog its production half: how each of the 39
types is made, where a request stands, and what was made for it. The
handoff's `components.json` is the registry, byte for byte; spec/04 speaks
of production, fallbacks and required slots. The two do not agree
everywhere, the contracts carry no field for several facts the production
needs, and no template library exists yet. The rulings below are what the
code holds; each names the pull request that revisits it.

**Decision.**

1. The sixth origin. `text` is the origin of the one component that is
   neither a file nor a crop. A text component has the origin `text`, a file
   never does, and the database refuses the other combination
   (`catalog_component_content`). ADR-0035 says nothing of it: the citation
   on the model is this record's.
2. The table of statuses, and the trigger. candidate → approved, excluded;
   approved → queued, ready, excluded; queued → ready, failed, excluded;
   failed → queued, excluded; ready → excluded; excluded is final. A request
   is born a candidate and nothing else, and it is ready only once its
   component exists: a trigger repeats the table for every path that is not
   the services (migration `0003`). Only a selected request is produced
   (AC15): text is written for a request that was approved or queued, never
   for a candidate.
3. Written once. A component is written when it is made: its origin, file
   key, content hash, generator, sources, provenance and the rest never
   change. The model refuses every write beside what the review made of it
   and that it was switched off; a trigger repeats it, and a row leaves only
   with a deleted trip. A correction makes a new component. What the review
   made of a component is written by `catalog.services.review`.
4. The cache key. The key of a request hashes what it asks and what its
   records said when it was resolved: the payload, the references, and the
   dependencies' facts — the status of the request each dependency names and
   the component's content hash, whether it is active and what the review
   made of it — with the claims of a memory in one order, by reference,
   never the order the database returned. A changed record gives another
   key, whatever reference strings stayed the same.
5. Numbers are grounded. A unit, a period and the bounds of a scale are what
   the person's answer supplies: a member that is present and that no cited
   record carries is invented, the request is not available, and the type
   takes its fallback — as the period of I04 and I09 already does (ADR-0015).
   One claim is cited once inside a table, a chart and a process: the same
   claim under two labels would show one number as two.
6. Necessity is a property of the slots. No rule of the catalog says whether
   a book may go without a type: "required" is the chosen variant's slots
   (spec/04), activation is evidence-conditional (ADR-0015), and a rule that
   carries a necessity of its own does not start. The flags arrive with the
   template library (PR-23) and the layout planning (PR-25).
7. One source per fallback row. `components.json` (hash-checked) is the
   authority for what takes a type's place, with two rows where spec/04 is
   stricter and wins: V02 falls back to V01 or V10 — the same subject, or a
   detail — and never to a generated V03, for a real photo is never replaced
   by art on its own; V12 has no fallback type (the artifact is omitted),
   never a context photo in place of a document. A test names the source of
   every row.
8. Host-only fields. A request item that carries `status`, `file_key`,
   `content_hash`, `cache_key`, `active`, `review_status`, `generator`,
   `geometry` or `production_version` is refused with a problem of its own:
   the host alone sets them. A host request carries no local id, and a
   malformed one is refused on the way in and discarded on the records —
   harmless either way.
9. The profile seam. Whether a way of making a type exists here and now is a
   profile: the productions that have a producer (`artwork.capabilities`),
   which the catalog takes as its own port (`rules.Capabilities`) and no
   build's notion is imported. `register_file` takes the profile and
   refuses, with 409, a file for a production with no producer; "ready"
   says a producer stands behind the file. A schedule and a retry say the
   payload and the capability again under the lock: producible is nobody's
   word but this build's. The one door to a production is the layout's
   `enqueue`, which calls `schedule` inside its transaction (PR-20 closes
   it): a request left queued by a caller that stopped after `schedule` is
   the door's defect, not the lifecycle's — what the lifecycle promises is
   that `schedule` alone never leaves a request it cannot itself move on.
10. One lock order. The row of the trip is locked first, the row of the
    request second, everywhere: approve, schedule, retry, the making of a
    text and the registering of a file read the revision in force before
    they lock the request; exclude, fail and materialize already did. Two
    writers take turns instead of each holding what the other waits for.
11. Cost and version. Reading what a request cites is one resolver call per
    distinct reference; the resolvers answer one reference at a time, so
    nothing is read in bulk yet — the cost is bounded by the payload
    contract's own limits and is recorded here until a bulk read exists.
    `in_force_problems` re-runs the contract as it is now: `spec_version` is
    not compared, for contract versioning is not in this pull request.
12. The doors of this lane stay public. `catalog.lifecycle.schedule` and
    `.retry` stay in `__all__`; the moves of the artwork service are PR-20's
    to name, and since its fifth review they are private (`_schedule`,
    `_retry`, out of `__all__`): no public door of the artwork service
    leaves a request queued without the job that makes it. The only makers
    of a jobless queued request remain the lifecycle's own services, which
    is the promise item 9 states, held by
    `test_a_request_scheduled_and_left_there_is_not_stranded`.

**Consequences.** A component whose content would have to change is not
changed: the database holds one component per request, so the record is left
behind and a new request asks again; a reviewer's refusal moves the
availability, not the row. What the host alone sets cannot leak in through a
model response, and nothing is born ready. A request of an earlier revision
is refused before its row is locked, so the deadlock the first review found
is not reachable from any pair of moves. The reference comparison accepts
either spelling of a UUID, as the database does. In the registering of a
file, an absent file is the producer's defect and is refused with its
reason; a storage that fails to read a file that is there -- permissions,
an I/O error -- raises as it is and the attempt is asked again; the file a
failed attempt leaves behind is an orphan, and PR-30 collects the orphans.
The two commits PR-20's fifth review ruled for this file (DD7, E4) are
carried onto this branch: `measure` opens the picture once, outside the
decoder's refusals, and a read error of the decode -- an `OSError` with the
system's own error number, at the read of the header or in the middle of
the pixels, and at the digest's open -- raises as it is and the attempt is
asked again; what remains of an `OSError` there, the decoder's own word, is
a refusal of the content, like an absent file and a picture that does not
decode.

Integration items, each to the pull request that owns it: the claims and the
requests carry no field for a unit, a period or a scale — PR-13 and PR-23
add them, and until then I04, I07 and I09 are unavailable and fall back to
their text. `generator.model_call` is bound to no model-call record — the
gateway is not on main; PR-22 binds it, and owns retry's attempt cap and
budget hook. L5's own text requests enter the lifecycle as selected — their
writer calls `approve` until PR-17 selects them itself.
`reachability_report` stays a stub that says so until PR-25 gives it the
library and the profile.

## ADR-0049 — The production of a photo component: what ends it, what bounds it, what it may rest on

*Status: accepted (PR-20; amended in its fix rounds, the last after its
fifth review; amended once more after the catch-up onto PR-19's final head
`7aec832` and the main line it carries -- PR-06's final gateway and PR-07's
final budget guard and limiter)*

**Context.** PR-20 makes V01, V06, V07, V10 and V12 with Pillow and V02
through a local segmenter, on the host, from the original a request names.
Its first review found that a refusal was retried until the job went stale,
that the payload of a job was read after work had begun, that a file was
deleted after a commit of unknown outcome, that a request could be left
waiting for a job that had ended, that a produced file's size was recorded
nowhere, and that the tests rested on records of an agreed shape rather
than on the rows of PR-04. The rulings of the Lead name each of these; this
record is where they are decided.

**Decision.**

1. A refusal is final. The handler converts it to a 422 that the runner
   never asks again (`invalid_input`, or the refusal's own code), with the
   reason and the path of the payload that is wrong. A type this build does
   not make is refused the same way at the first attempt; a place outside
   what the type takes fails its request too, with the reason named --
   nothing re-enqueues a corrected job, so "queued" would be a promise
   nobody keeps. A failure that another attempt may pass is not final: the
   request waits for the runner's retry.
2. The payload is read before any work: the job names a request, and the
   place is exactly two whole numbers of a pixel or more, within the limits
   the type takes, before any file is opened.
3. A job delivered twice answers what an earlier attempt kept as its
   checkpoint (`jobs.services.checkpoint`) while that is still the component
   of its request and the request is ready; anything else, the job makes
   again.
4. Every end of a job settles its request with one compare-and-set on the
   request's own revision: only a request still queued of the revision it
   was made in moves to failed, and only while this worker still holds the
   job's lease. In the handler the handler settles it, on a 422 or another
   non-retryable error; the ends that happen without the handler -- a job
   staled by an advance of the revision, cancelled, ended by the reconciler,
   its attempts used up -- are settled by the owner's reconciliation:
   `production.reconcile(trip)` fails every queued request whose
   `produce_component` job is no longer live. It runs inside
   `artwork.services.availability` after the revision check (not at the
   top: a read that names a revision the trip has left is refused before it
   settles anything), and inside `production.enqueue` before a job is made.
   The settle is one statement and takes no lock: an update of one row
   closes no cycle. The order of the locks is the one the code holds: the
   trip's row, then the request's, then the job's (ADR-0048, item 10, names
   the first two; the job's row is taken last, by the door that re-queues a
   dead job, and in the ask the job is made before the request's row is
   locked -- a made row is written, not locked). The order is held against
   a person's exclusion and a job's registration racing on two connections:
   the race tests hold the maker before the trip's row is taken, assert
   that the exclusion ends, and no deadlock is detected, repeated. The
   fence's one unfenced branch -- the disjunction that also settles when
   the job's row is gone -- never runs in production: the runner hands a
   claimed row, and the row that is missing would be the job's own. It
   answers only a stand-in built by hand, as a test's is.
5. A file whose registration ends in a database error
   (`OperationalError`, `InterfaceError`) is not deleted: the outcome of
   that commit is unknown and a component may name the file. What no
   component names is an orphan -- a file stored for a component that ends
   without a `Component.file_key`, on a failure, a stale job or an unknown
   commit -- and the cleanup of PR-30 sweeps the orphans of this module by
   the keys it made. Produced files are bounded per file by
   `MAX_IMAGE_BYTES`, as an upload is; they are not counted against
   `MAX_PROJECT_BYTES`, which covers the originals of a trip (PR-04).
6. What a component stores: the byte size of its file, in the geometry
   beside what the catalog measures itself. A column of its own is
   catalog's to add; none exists yet.
7. What is located: an object of the request is a subject of the frame only
   while its analysis is `visible` and its box spans at least eight pixels
   of the photo on a side. A guess, a speck, a box outside the picture or
   without area is not located: a detail (V10) of it is refused, an
   artifact (V12) of it is the whole photo, and nothing is cut around it.
   The cutout's own rule, from the same page: the alpha that leaves the
   validator is the alpha that is stored -- nothing reshapes it afterwards
   -- and a mask whose subject fills its outline (97 hundredths of the
   outline's box or more) is a rectangle, whatever its transparent ring: it
   is refused as the crop it is.
8. A panorama (V07) with no located subject and no focal point is not cut:
   the whole photo is left, to be contained in its place on the background
   of the template. A montage (V06) that scales a tile up at all says
   `below_target`. A document (V12) is saved as a PNG.
9. A photo is produced only while the consent of its trip is on record
   (`Trip.consent_at`, spec/00:14, 02:8,34, 06:10; `create_trip` refuses
   anything but `true`). The trip's consent is the rule of record for
   processing: `trips.Asset` carries no rights flag of its own, and until a
   pull request adds the per-asset one (the contract names it, spec
   `02_data_api.md:9`; no lane has), V12's `rights` stay `not_recorded` and
   the gap is carried as OPEN with the owner -- never as closed.
10. The production of a request is asked for as one job, through one door:
    `production.enqueue(trip, request, target)` through
    `jobs.services.enqueue`, with the trip, the operation, the request and
    the place as the logical key. The caller's contract: the door takes a
    request of the revision in force that is approved -- and schedules it
    itself, by the private move (`artwork.services._schedule`; no public
    door leaves a request queued without a job) -- or one that is queued
    already; anything else is 409, and a place the type does not take is
    422 before any row is locked. In its one transaction it reconciles,
    makes the job before the request's row is locked (a refusal under the
    lock rolls the job back with the transaction), and passes the revision
    in force to the job. The way back in is its own door:
    `production.retry(trip, request, target)` takes a failed request,
    moves it to queued (`services._retry`, which says again what can be
    made) and looks the job of the place asked for up first -- by the place
    as `photos.place_of` gives it, for a place above the type's longest
    side is stored reduced (a header asked as (1800, 600) is a job of
    [1795, 598]) -- and re-queues it, its attempts kept, when no other
    place is given (the newest job of the request) or the place it failed
    for is asked for again; another place makes a new job, a place the type
    does not take is 422, and a live job is answered as it is. The place comes from the layout of a book, which
    no lane computes yet: the first caller is the layout, which calls the
    door alone -- an integration item of the layout PRs (PR-23 onward).
11. The tests of this module make the photos the way the product makes
    them: `trips.Asset` rows through the upload service of PR-04, never
    records of an agreed shape. What a photo is named by is the reference
    the upload answer declares.
12. The production makes no model call. `production.handle` and everything
    it reaches (``produce``, ``photos``, ``images``, ``segmentation``)
    import nothing of the gateway: a photo component is made with Pillow
    and, for a cutout, the local segmenter alone. What PR-07's guard rules
    for a paid path therefore has no work to do here, recorded rather than
    tested against a path that cannot occur: no budget refusal can arise in
    the handler, so the gateway's pause codes can never reach it and the
    runner never pauses a production job for the budget; and a
    `ConfigError` first seen inside a job -- PR-07's wiring resolves the
    completer at the job's first ask for it (``gateway/runtime.py``) --
    cannot arise either, for the job never asks. The registration an app's
    ``ready()`` makes resolves no completer and builds no guard: a process
    starts in live mode without either and nothing is paid -- the test
    holds the gateway's completer unasked, runs a job of the operation
    through the runner in the same live process, and counts no row of a
    model call.

**Consequences.** The lock order is one everywhere -- the trip's row, then
the request's, then the job's, as the doors hold it (ADR-0048, item 10,
names the first two; in the ask the job is made before the request's row
is locked) -- and artwork's settle locks nothing: a person's exclusion and
a job's registration take turns on the same two rows without the database
ending either, repeated on two connections. No `byte_size` column exists
in PR-20: the quota counts the originals of a trip and the cleanup of
PR-30 sweeps the produced files by their keys; a column is catalog's to
add when a total of produced bytes must be aggregated or enforced (PR-30,
PR-35) -- the geometry carries the size meanwhile, as the catalog itself
measured it. A produced file of an unknown-outcome commit may stay
unreferenced until PR-30. The consent check can never fail today (the
column is not nullable); it bites when the field of an asset, or a
nullable consent, exists. The layout owes `production.enqueue` its caller,
and the renderer (PR-24, PR-28) honours `geometry.fit == "contain"` over
the slot's own fit.
## ADR-0050 — PR-21: what the information graphics refuse, measure and leave open

*Status: accepted (PR-21), from the independent review of the branch*

**Context.** PR-21 draws the information graphics I01–I09, the schematic V11
and the template-owned decorations D01–D08 as local SVG. Its independent
review found no high finding and no SVG breakout, and sixteen findings to
fix, among them that no renderer refused a drawing that does not fit, that
the decorations never met their payload contract, that D05 was not what the
handoff names, and several contract gaps the code had papered over. The page
pull requests (PR-27, PR-28) read the graphics and need measurements this
pull request did not give them.

**Decision.**

1. *Refusals.* Every refusal of the package is a typed `Refusal`; the codes
   are listed on the class. New with this record: `does_not_fit` -- a
   renderer refuses instead of drawing a text below the smallest type of
   spec/04 (8.5 pt, the meta role) or past its slot; and `negative_value`
   -- a chart draws what was measured, zero and above; the schema allows a
   negative value, so the renderer refuses it rather than fold a sign into
   a length. A bar of value zero draws nothing.
2. *Measurements for the page pull requests.* Every text node of a
   `Graphic` carries its box in millimetres (`Graphic.texts`: left, top,
   width, height, measured with a shared letter estimate, never a font
   file); `Graphic.min_font_mm` is the smallest type the drawing used;
   `Graphic.overflow` names the texts whose box leaves the slot. A
   `Graphic` that comes back always fits: the renderer refuses instead of
   returning one that does not. PR-27 and PR-28 read these fields; their
   logic is not built here. A decoration's drawing records the
   `template_id` of its payload on `Graphic.template`.
   *Amended (second fix round of PR-21, 2026-12-08):* every fit check --
   the boxes, the wrapping, the sizes a renderer computes to make a label
   fit -- is measured at an upper bound, `LETTER_MAX`, 0.70 em, a little
   above the widest letter the rendered samples showed (0.64 em); an
   average under-measures wide letters, the unsafe direction for a check
   that gates the slot. PR-28 measures real glyphs.
   *Amended (third fix round, 2026-12-08):* the bound is measured in the
   pinned Lato: the widest average advance per character over the letters
   and digits in both weights, 0.7508 em, rounded up to 0.01 em --
   `LETTER_MAX` = 0.76.
   *Amended (sixth round, 2026-12-08):* the renderer measures the real
   advance width of every string in the pinned font of the text's weight
   (hmtx and cmap through fonttools, scaled by the size, with a safety
   margin of 2 %); wrapping, the box fits and the stamp's word measure,
   and the text boxes of a `Graphic` carry the measured width. The
   per-character bound stays only as the fallback when the font files or
   fonttools are absent. The style is fixed, so there is no step-down: a
   line that does not fit at the style's size refuses.
   *Amended (seventh round, 2026-12-08):* the measure runs through
   ReportLab's own metrics of the same pinned files
   (`reportlab.pdfbase.pdfmetrics`), the engine the PDF is drawn with --
   what is measured is what is drawn, in CI and in the image alike, and a
   system check (`artwork.E001`) errors under the production settings when
   the measure cannot be had. ReportLab measures and draws without kerning
   by default, so the two agree by construction; if PR-28 ever draws with
   kerning, it must measure with the same pairs. fonttools stays in the
   development group.
   *Amended (eighth round, 2026-12-08):* the measure builds its own
   ``TTFont`` objects of the pinned files and measures through them, not
   through the registry functions of ``pdfmetrics``: whatever stole the
   names ``Lato-Regular`` or ``Lato-Bold`` in ReportLab's process-wide
   registry cannot change a measured width. The font root resolves
   absolute (a drive-relative value in the environment included).
3. *Deterministic drawing.* Fixed seed, no clock, no `random`: the same
   request and slot give byte-identical SVG, for the pinned font files of
   ADR-0004 -- a changed font set changes the measured widths and the
   bytes. The ids of a document are
   handed out by a counter under the id prefix the caller gave the
   document, so a repeated placement makes the same bytes, and the page
   that inlines several graphics names each one its own prefix.
   *Amended (second fix round of PR-21, 2026-12-08):* the first writing had
   a process-wide document number in every id, which made a clipped
   placement's bytes depend on how many documents came before it; the
   prefix is the caller's now, and the counter is the document's own.
4. *The map.* A relation label belongs to its own edge: on the free part of
   the edge first -- the part outside the node boxes grown by a margin,
   where no label was placed before -- then on one side and the other of
   the edge's midpoint, each at the smallest offset that clears the boxes,
   in steps of one label height. The lines of the other edges are obstacles
   like the boxes are; the node boxes are drawn last, so a label can never
   erase a border; a label that cannot stay within one row or column pitch
   of its own edge refuses the map (`does_not_fit`), and an edge from a
   node to itself is refused for its own (`self_route`).
   *Amended (second fix round of PR-21, 2026-12-08):* the first writing let
   the search wander several pitch lengths away, where a label stated the
   relation of the wrong edge; the placement now keeps every label tied to
   its own edge.
   *Amended (sixth round, 2026-12-08):* the walk is a band walk: along its
   ray a label searches only the first free band after its own boxes, and
   the walk stops where the next occupied band begins -- a label never
   skips an occupied band to land in a later one.
5. *The favorite is explicit or nothing (product ruling).* An I03 request
   counts as an explicit preference only when its producer is `L3`. The
   contract activates I03 for L3 alone, and a request of L3 exists only
   after the person chose; a host-made request is derived from a photo
   choice and is refused whatever its claim says. The proof of
   explicitness is the claim's `user_confirmed` status, which
   `artwork.materialize` checks and the renderer cannot see; the rule now
   stands in both places, so the fallback comes before the drawing.
6. *Contract gaps, recorded, not worked around.* The contract is imported
   byte-exact and is never edited. (a) The items of I07 and I09 have no
   `unit` field: the `incomparable_units` check cannot be reached by a
   request that passed the contract and guards only a renderer called with
   a payload that did not pass it. (b) The period of I04 and I09 has no
   field either; nothing grounds it in this build -- not the record model
   and not PR-21 -- so both types stay unavailable (ADR-0015 stands). (c)
   A boolean is a legal I09 cell and no wording of this build draws one:
   refused, never English `yes`/`no` on a page. (d) The licence line of
   the decorations is provenance for the release record; the page record
   that carries it per placed decoration is work of PR-28. (e) A
   decoration's payload names its style key and template id; the contract
   gives it no field for the stamp's inscription, so a payload that
   carries one does not pass the contract yet -- the stamp's word is never
   read from a payload field at all, so nothing waits on the contract here.
   (f) The top-level `unit`
   of I07 and I09 is compared with nothing: a claim record carries no
   unit, so nothing in this build can confirm that a shown unit is the
   unit of the claim's value.
7. *D05 is the stamp the handoff names.* `contracts/01_components.md` calls
   D05 `Штамп` with a decorative inscription as its input, and nothing that
   could be mistaken for an official document. The stamp draws one slightly
   irregular, tilted outline with the inscription inside, verbatim -- no
   ring, no tick band, no centre dot, no date: an inscription with a digit
   is refused. The word is template-owned, per language, and comes from the
   template library (PR-23); the producer that reads the template record
   hands it to the placement itself. Without an inscription the stamp
   refuses
   (`missing_inscription`) and the type takes its contract fallback, skip,
   as I09 does for booleans; a word that does not fit refuses
   `does_not_fit`. A stamp is never placed over a V12 artifact or a
   document photo -- a placement rule for PR-27 to apply. Whether a drawn
   stamp reads as an official mark stays a human visual check (G4); the
   renderer guarantees only what it can prove.
   *Amended (second fix round of PR-21, 2026-12-08):* the first reading
   drew the inscription as abstract strokes along a ring, which reads as a
   postmark more strongly than plain ticks would; the word is the reading
   the contract's input names.
   *Amended (follow-up of the second fix round, 2026-12-08):* the word is
   the template's fixed word and is supplied by the producer from the
   template record (PR-23) as an argument of the placement -- never from
   the model's payload, which carries no field for it and never carries it
   later, and never invented; no payload field is read for it anywhere.
   *Amended (third fix round, 2026-12-08):* a template's inscription is
   never a place name together with a date: the contract's "not a forged
   document" forbids what would pass for a border or postmark stamp, so a
   template record supplies a word that names the trip, not a place, and
   the digit refusal above keeps any date off the drawing.
8. *Capabilities.* `capabilities.current()` stays text-only in PR-21: the
   vector producers arrive with the pull request that adds the producer,
   and switching them on before would mark requests producible with
   nothing to make them.
9. *Records for later pull requests (second fix round of PR-21,
   2026-12-08).* (a) D07 repeats its whole tile PNG in every tile of the
   drawing -- about forty copies of a small image in a 60 by 40 slot, more
   on a full content area. A `<pattern>` would carry it once; whether the
   strict test reader and svglib with reportlab render one correctly is
   unmeasured, so the cost stands and PR-28 measures it. (b) D04's
   contract input is "геометрия маски", and its payload has no field for
   one: implement when the contract names it, else it stays two rings and
   a dot (PR-27). (c) D02 is a route idiom when placed between two
   subjects; the placement rule is PR-27's. (d) Whether the host rejects
   an I03 draft that rides a photo-choice option was not verifiable here
   and is passed to PR-10's review. (e) `Slot` carries no style token; the
   page pull requests decide it (PR-28).
   *Amended (third fix round, 2026-12-08):* the slot minima a template
   must respect -- (f) I07: the row-label column fits the longest label's
   block at the minimum type; in a 60 mm card that is eleven average
   lowercase characters per line, twelve refuse (measured in the pinned
   Lato; `var/test_pr21_probe8.py`), so the labels wrap and a block
   taller than its row refuses rather than overrun the chart. (g) I08:
   the step pitch must fit each step's label block at the minimum type --
   at the contract's 3:1 shape of 90x30, six-letter words draw on one
   line each (measured; probe8), and a taller block refuses the drawing.
   (h) V11: one row pitch of headroom between the rows lets every
   relation keep to its own edge; tighter slots refuse. PR-27 fits the
   slots, the renderers refuse what does not fit.
   *Amended (sixth round, 2026-12-08):* there is no step-down any more --
   the style is fixed (spec/04), so a line that does not fit at the
   style's size, or a block taller than its box, refuses at once
   (`does_not_fit`).
   *Amended (seventh round, 2026-12-08):* the minima above are measured
   with the real widths of the pinned font; with them the four-node map
   keeps to its edges at every height of its contract range at 80 mm wide
   (53.4 mm, the flattest 3:2 shape, to 80 mm at 1:1).
   *Amended (eighth round, 2026-12-08):* the relations are placed first
   and the node labels draw last: in denser maps a relation refuses first
   (`has no free place` -- the third one, the bottom row's, in the
   ten-node map at 80x53.4), and where the relations place, a node label
   drawn below the minimum type refuses the finished drawing.

**Consequences.** Renderers refuse more and draw less: a slot too small for
the minimum type is a refusal the planner sees, not small print. The page
pull requests can measure before they place. The contract gaps stay open
until the owner answers them; the refusals above name what the code waits
for.
## ADR-0051 — The art road: Runware `imageInference` behind the budget, and what its outcomes mean

*Status: accepted (PR-22), corrected in its fix round against the code as
it stands. The offline implementation is done and tested; the live gate is
BLOCKED — there is no key and no authorized session in this environment,
and no live call was made.*

**Context.** PR-07 left the image seam of the gateway open
(`RunwareTransport.infer_image`, `ImageRequest`, a `NotImplementedError`):
the graphic transport of spec/07 — one native REST `imageInference` task
whose UUID names it from the start, then `getResponse` polling. The road in
front of it must stand where every paid call stands: the ledger guard and
the limiter of PR-07 before the provider, the settle after it, and PR-05's
runner reading the refusal. Runware bills a compute-billed model for the
work whether or not the client keeps the connection; an ambiguous submit
may have queued a task, so a retry is never safe on its own.

**Decision.**

1. **The transport is native HTTP, the step is injectable.**
   `RunwareTransport.infer_image` speaks the provider's REST protocol with
   `urllib.request` alone (no new dependency, the lock file does not move).
   The HTTP step is a callable `(url, headers, body_bytes, timeout) ->
   (status, body_bytes)` whose default is a small `urllib` function; a test
   passes a fake and nothing opens a socket. The body is a JSON array of
   one task — `taskType: imageInference`, `taskUUID`, the exact AIR,
   `positivePrompt`, `width`, `height`, `numberResults: 1`,
   `includeCost: true`, `deliveryMethod: async`, `outputType: base64Data`,
   `outputFormat: PNG`, `seed` when given, `inputs.referenceImages` as data
   URIs of the stripped proxies (no EXIF and no XMP travel — a reference is
   verified to be a picture without either), and `steps: 4` for FLUX.2
   Klein 4B alone. The address is validated before any request is built:
   only `https`, and no localhost, loopback, private, shared or reserved
   host — the rule the process holds wherever it requests a URL; the HTTP
   step itself refuses such an address as its own defence. The key is read
   from the settings at call time and goes to the `Authorization` header
   alone; with no key the attempt is refused (`refused`) before any request
   is built. Polling posts `getResponse` under the same UUID with a bounded
   backoff (jitter from `jobs.clock.uniform`), a deadline, and tolerance
   for polls that fail as requests; the failures of the polls do not
   outlive the deadline. `data` and `errors` are read independently and
   matched by `taskUUID`; a conflict — named by its field or by its code —
   is answered by polling the original, never by a second submit; a task
   still `processing` is not a failure; an answer that offers a URL instead
   of the asked bytes is `protocol` and is never fetched; an error of the
   body that names this task is read by its code where the catalog names
   it (an overload keeps its wait), and a code no catalog names is a task
   that was accepted and then failed. After a submit the provider accepted,
   nothing "not run" escapes the poll: a poll that cannot finish, whatever
   it answers with, ends the attempt as the deadline's unknown. Nothing of
   the provider's body, headers or address leaves the method.
2. **Validation before transmission.** The model must be one of
   `runware:400@4` and `alibaba:qwen-image@2.1-turbo`, listed in the
   snapshot. The sides, the seed and the prompt are what they must be
   before any arithmetic is done on them: whole numbers of pixels within
   the bounds of the profile, a seed from 0 to 4294967295 or none, and a
   prompt within its byte bound (8192 bytes). FLUX: sides multiples of 16
   within 128–2048, at most 4 references, four steps fixed. Qwen: sides
   192–4096, area 0.26–4.19 MP, aspect 1:8–8:1, at most 10 references, and
   `steps` never sent. Prompt not empty, one result asked. The road refuses
   these as an `ApiError` (`invalid_art_request`, 422) before a row is
   written; the transport refuses the same rules again (`bad_request`) as
   its own defence.
3. **One attempt, one task, one UUID, one delivery.** The task UUID is made
   and written on the `ModelCall` row before the first byte of that attempt
   is sent; the column is nullable and unique where not null (migration
   `0003`), and the row's UUID is never rewritten. One call of the road
   makes ONE attempt of the transport — the submit and its polls — and
   never waits and asks again inside itself: a rate limit or an overload
   that refused the submit before any task was queued ends the delivery as
   a retryable refusal with the wait the provider named, and asking again
   is the runner's decision, as a new delivery. The cap of paid attempts of
   one logical call (job + operation + fingerprint) is counted from the
   rows, the way the gateway core counts them: two started rows are the
   cap, and a third delivery is refused `attempts_exhausted` (422) before
   anything is written or asked; a row that was refused before it ran is
   not an attempt. A prepared row of the logical call blocks with a
   retryable `attempt_underway` while its attempt may still answer; past
   its time the row is recovered by polling the UUID it keeps —
   `getResponse` only, never a second submit, no second row, no second
   reservation — and it settles once, at the reservation its own worker
   made; a poll that cannot settle it within the deadline leaves the
   attempt unknown and the delivery is refused `outcome_unknown`. Polls are
   not attempts.
4. **The outcome table** (what the road settles by):

   | The provider said | The call's row | The ledger holds | The caller reads | The runner does |
   |---|---|---|---|---|
   | picture, `cost` returned | `succeeded`, actual = cost | `spent += cost` | the artwork, cost set, `cost_source` "provider" | — |
   | picture, no cost | `succeeded`, actual null | `unknown += estimate` (with the margin) | the artwork, cost None | — (until `budget_resolve`) |
   | refused before the queue (4xx, auth, validation, overload, no fixture) | `failed`, actual 0 | estimate released, nothing spent | `provider_refused` / `provider_overloaded` / `rate_limited`, the wait named | rate limit and overload may be asked again after the named wait; the rest fail once |
   | task accepted, then failed; deadline passed; connection lost on submit; a poll that cannot finish; answer not documented (`protocol`) | `unknown`, actual null | `unknown += estimate` | `outcome_unknown`, not retryable | fails once; `unended()` lists the call; a person ends it |
   | picture refused locally (not a PNG, another size, oversized, bomb) | `failed`, `invalid_output`, at the cost the provider named — or at no known cost, held, when it named none | `spent += cost` or `unknown += estimate` | `invalid_output` 422 | fails once; the picture is stored nowhere, and the call is never its standing result |

5. **Pricing.** The guard's rule stands: a model the snapshot does not give
   a fixed image price is refused live. Qwen's fixed price comes from the
   snapshot. FLUX is compute-billed — the snapshot holds `measured_usd`, a
   measurement — so a FLUX call is refused live (`price_missing`) unless
   the operator has supplied a ceiling document:
   `ART_COMPUTE_CEILINGS_PATH` names it (unset by default and in every
   profile; never a value in this repository), one entry per model with
   `usd_per_image`, `source`, `date` and `approval` — each fact a short
   text, the figure one the ledger can keep (it rounds to more than nothing
   at the columns' eight places, and it fits them). The ceilings stand for
   the models the snapshot bills by compute alone; a model billed by a
   fixed candidate price never takes a ceiling in place of its own.
   `config.prices` layers the ceiling over the snapshot for those, and the
   ceiling is the bound the budget reserves. A document that cannot be read
   authorizes nothing. Both settings — the route of item 6 and this path —
   are validated at start-up, read from the settings object the check is
   given.
6. **The Qwen route is opt-in by a person.** `RUNWARE_QWEN_ROUTE_CONFIRMED`
   is false by default, validated at start-up to be a true or a false (any
   other value is a start-up problem, not a truthiness), and documented in
   `.env.example` as "the owner verified the route and the consent text
   names it". Without it a Qwen call is refused (`route_not_confirmed`,
   422) with the route named; nothing is switched, no model falls back, and
   no row is written for the refusal.
7. **What was made is validated before it leaves, and the gateway stores
   nothing.** Decode, byte cap (`MAX_IMAGE_BYTES`), Pillow with the pixel
   cap respected (`DecompressionBombError` and its warning are refusals),
   format PNG, exactly the requested dimensions, every mode converted to
   one the rebuild carries the colours of (a palette PNG keeps the colours
   its palette names, never the indices), and the alpha recorded as it is:
   an alpha channel and whether any pixel is transparent — a PNG alone is
   not transparency, and no cutout is claimed (V02 stays with PR-20's local
   segmentation). What is handed back is rebuilt from the pixels, without
   the provider's metadata: validated PNG bytes, with the artwork's record
   — the provenance and `generator` objects a component will carry (the
   seed key omitted where no seed was named), where its cost comes from
   (`cost_source`), that it is `generated`, the reference hashes, the
   interpretive label that a text-to-image output always carries (AC16,
   AC27). The road imports no storage — the architecture test pins it —
   and the caller stores the bytes under the trip's `art` prefix of the
   private store (`core.storage`, ADR-0029), as PR-20's producer does; what
   was paid for and refused is never asked of the model again. The road
   writes no `Component` row: a component needs a request of the planner
   (PR-27).
8. **The disabled mode never touches the network, and a transport that can
   pay is never wrapped without the guard.** Without
   `ART_PROVIDER=runware`, `LLM_MODE=live` or a key, `make_art_caller`
   refuses (`art_disabled`, 422) before any transport object exists; the
   transport refuses again before any request is built. A transport whose
   class can pay (`PAID`) is not wrapped by `make_art_caller` without a
   budget guard: the wrapping itself is refused (`ConfigError`), as
   `make_completer` refuses it. The guard is told nothing of an attempt it
   refused — it reserved nothing. Tests prove it with `urlopen` and
   `socket.socket` replaced by alarms.
9. **The gate.** `manage.py art_probe --live --stage PR-22` makes the four
   smokes of the card — FLUX text, FLUX edit, Qwen text, Qwen edit, the
   Qwen ones only with the route confirmed — every call reserved and
   settled under the stage cap, synthetic pictures only, refusing to start
   without key, budget and stage cap. The gate stores what it accepts, as
   the caller it is, and it stops at the first smoke that ends of unknown
   fate (`outcome_unknown`), at a refusal of the credentials
   (`provider_refused`), of the budget, or of a disabled road; an overload
   or a rate limit ran nothing, and its smoke is recorded while the gate
   goes on.
10. **A redirect is followed only where the road may post.** The HTTP step
   opens with one opener of the module, built with a redirect handler that
   asks of every hop the question the first request was asked: `urllib`
   follows a 30x on its own, with no look at the target it was handed, so
   the handler refuses any hop the address rule refuses (only https, no
   local, loop-back, private, shared or reserved host) before the parent
   builds it, and the step never opens through the global `urlopen`.

**Consequences.** A task the provider accepted is never settled at zero:
whatever its polls answer with, its fate is unknown and its estimate stays
held until a person ends it — a second task is never made for it on its
own. A delivery whose worker died between the start and the settle costs
nothing new: the next one polls the UUID the row keeps. The `Retry-After`
of a 429 HTTP response is not visible through the injectable HTTP step, so
the wait the runner honours comes from the body's `retryAfter` (the
documented overload shape, kept also for a status answer's body) or from
the runner's own backoff; no wait is infinite. `ImageRequest` names no
selector, so the offline adapter chooses its image fixtures by
fingerprint, then in order. The limiter place of kind `art` is held for
the time one attempt may take — the transport's submit and poll budget,
else the documented bound — so a worker that died gives it back at that
time. What is not verified live: the exact shapes of the provider's
answers, the handling of `imageBase64Data` at scale, the real charges, the
latency — all of that is the live gate's to prove, and it is BLOCKED here,
not done. The offline tests stand over synthetic pictures and a replaced
HTTP step only. Not in this PR, and named where they belong: the
artwork-layer producer that calls this road enforces consent, rights, the
protected hero and the context-only frame of a slot (ADR-0049's caller),
and deletes a stored file on a failure after payment; PR-22's road itself
carries none of those decisions.
## ADR-0058 — PR-27: the page planner owns the unit order, the page count and the omissions

Context. PR-26's matcher answers for one unit against one template choice; the
specification gives the planner the unit order, the page count and the
omissions (spec/01 "Editorial and production", spec/04 lines 34-39), and the
card asks for layout selection before any expensive asset, jobs only for the
chosen components, bounded retries and the search_limit recovery, the
editorial replan within L5's budget, the page side/count/profile cap, the
content protected across the book, and the omissions recorded.

Decision. `planner.plan_book` is pure and offline. The units go in the plan's
own order -- nothing sorts them again -- and for each unit every template its
kind allows is matched and ranked (`matcher.ranked`); the first ranked choice
the whole book allows wins. The whole book refuses a choice that crosses the
page cap (a smaller choice may hold; a book no choice holds is blocked with
`book_cap` and the numbers) and a choice that would repeat a protected source
another unit placed: the exactness key is the candidate's subject (two
requests of one photo are one hero), the taken heroes are out of every later
unit's pool, and a required unit (`must_use`) whose hero is gone blocks the
book (`exact_used_elsewhere`). A `search_limit` passes the choice over like
any refusal and, when nothing is left, is a block of its own name, apart from
`no_fit` (AC18). A unit with content that no choice can place blocks the
plan -- a story is never lost silently -- and nothing is produced for a
blocked plan (check first, pay second); an optional unit with NO candidate
content is omitted with the reason recorded, and the unused candidates of
a choice are recorded too. The colophon (P03) prints once after the units, the
padding (P04) closes the book to an even number where the profile wants one,
and a plan without exactly one opening and one closing unit -- or whose
opening or closing placed nothing -- is blocked (`opening_missing`,
`closing_missing`; AC20: no duplicate opening, real service pages). The
manifest carries the page indices, the templates and variants, the exact
slots with candidate ids and fill metrics, the produce orders (target pixels
from the slot's rect at its `min_dpi`), the omissions, the blocks, the
warnings and two hashes; the same inputs give the same manifest and hashes.
`service.prepare_layout` reads the plan in force, assembles the units from
the catalog's rows and the manuscript's written texts, stores
`publishing.BookPlan` once (a redelivered job is answered from the row) and
schedules production through `artwork.production.schedule` for the chosen,
not-ready placements only. The replan budget (`settings.L5_MAX_REPLANS`) is
enforced in the service. The write road's text requests are taken into the
lifecycle here (the rebase item of PR-17: the request is born a candidate and
L5 takes its own selections in -- the lifecycle's own authority clause).

The page side of a template is honoured (M7): a spread opens the fold between
its pages, its first page a left-hand one -- an odd index -- and when the next
index is even a padding page is added first, so a spread never starts on a
right-hand page. The cap counts the service page: while the units are planned
the cap is one page smaller, the colophon's, so a book whose units fill the
cap is never blocked by the page that follows them; a unit whose every ranked
choice crossed the reserve is blocked with `book_cap`, with the numbers.

The layout is a fact of the manuscript it was built from (M5): `handle`
checks the revision of the job first (`trips.services.revision_in_force`,
`expected_revision=job.revision`), the revision of a direct ask is read from
the database, and a layout is refused while the manuscript in force is not
complete. The stored row carries the manuscripts in force, in the order of
the plan (`manuscript_ids`), and answers exactly while they are in force: a
repair of the manuscript plans again into a NEW row, the one it replaces
superseded (`supersedes` self-FK -- the plan-unique is conditional on
`supersedes IS NULL` and a row is superseded by at most one next row, so the
chain of a plan is a line). A double delivery of the job is one row: the
`IntegrityError` of the race is answered from the row in force, as
`editorial.services.apply_plan` does, and the row is written in its own
atomic block so the collision rolls back to the savepoint.

Consequences. The layout of a revision is reproducible from its input hash;
CI can assert it. A blocked plan is a fact the flow reads, not an exception.
The bounds that moved with PR-21's final renderer (the callout budget is the
measured advance of the pinned Lato, 23 characters and two lines at the
authored 100 x 24; the stamp draws the template's word, which the loader now
demands and the schema carries) are recorded in the re-trued tests, not in
this ADR. What is left open: the language of the trip travels in the job's
payload (`script`), the flow's wiring of it being the integration round's;
`finalize_plan` and `render` are nobody's yet (PR-28's); the ranked
alternatives of a unit are recorded for a repair caller, but the
production-failure retry loop that walks them is not built here.

Alternative rejected. Scoring units or templates in code beyond the
matcher's ranking key (a "beauty" ordering), or invoking an LLM for the
layout: the specification forbids it, and the ranking key of PR-26 already
covers alternation and repeats. Rolling back: delete the publishing models
app's rows with the trip; the pure planner holds no state.
   without key, budget and stage cap. The gate stores what it accepts, as
   the caller it is, and it stops at the first smoke that ends of unknown
   fate (`outcome_unknown`), at a refusal of the credentials
   (`provider_refused`), of the budget, or of a disabled road; an overload
   or a rate limit ran nothing, and its smoke is recorded while the gate
   goes on.
10. **A redirect is followed only where the road may post.** The HTTP step
   opens with one opener of the module, built with a redirect handler that
   asks of every hop the question the first request was asked: `urllib`
   follows a 30x on its own, with no look at the target it was handed, so
   the handler refuses any hop the address rule refuses (only https, no
   local, loop-back, private, shared or reserved host) before the parent
   builds it, and the step never opens through the global `urlopen`.

**Consequences.** A task the provider accepted is never settled at zero:
whatever its polls answer with, its fate is unknown and its estimate stays
held until a person ends it — a second task is never made for it on its
own. A delivery whose worker died between the start and the settle costs
nothing new: the next one polls the UUID the row keeps. The `Retry-After`
of a 429 HTTP response is not visible through the injectable HTTP step, so
the wait the runner honours comes from the body's `retryAfter` (the
documented overload shape, kept also for a status answer's body) or from
the runner's own backoff; no wait is infinite. `ImageRequest` names no
selector, so the offline adapter chooses its image fixtures by
fingerprint, then in order. The limiter place of kind `art` is held for
the time one attempt may take — the transport's submit and poll budget,
else the documented bound — so a worker that died gives it back at that
time. What is not verified live: the exact shapes of the provider's
answers, the handling of `imageBase64Data` at scale, the real charges, the
latency — all of that is the live gate's to prove, and it is BLOCKED here,
not done. The offline tests stand over synthetic pictures and a replaced
HTTP step only. Not in this PR, and named where they belong: the
artwork-layer producer that calls this road enforces consent, rights, the
protected hero and the context-only frame of a slot (ADR-0049's caller),
and deletes a stored file on a failure after payment; PR-22's road itself
carries none of those decisions.
