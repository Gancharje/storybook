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


## Independent PR-07 — ledger and live policy

- One PostgreSQL lock serializes all modalities in the development account. Settlement is distinct from authorization; a timeout or unknown cost retains its reserve. Budget transactions are outermost durable commits. The private call row and dispatch transition commit together. Job and trip are rechecked under lock immediately before dispatch; final CAS still guards result persistence.
- The packaged handoff candidate config cannot authorize live. An operator-provided measured policy must identify the approved stage, exact returned model IDs, dated prices, privacy and verified input/output bounds. The PR-07 synthetic capability probe is separately blocked pending reconciliation; PR-32/33 app usage requires the verified policy, explicit configured caps and enabled reconciled DB scope. This is a conservative development limit, not a production quota or a provider-guaranteed maximum.
- The actual main ledger file has zero entries at review time; it does not prove external account spend. Do not initialize a second live budget or enable either track without one authoritative shared spend book. No live requests during this iteration. No external reviewer; review and CI evidence in PR-07.
- HTTP transport is standard-library TLS rather than the specified SDK because the existing lock did not install its HTTP dependency; PR-06 CI proves the no-network transport tests, with no additional runtime dependency.


## Independent PR-08 — analysis orchestration

- Seal under the same trip row lock as intake; per-revision first receipt is authoritative, later keys replay its exact job manifest. No user-supplied model config. Hash job input from complete prompt context, selector and proxy hash. Require unchanged prompt, exact proxy hash and verified config snapshot before live send.
- Register L1 and L1 barrier via KnowledgeConfig; no reverse dependency from jobs to knowledge. Enqueue barrier only with full accepted coverage; it then checks exact sealed assets and successful sealed jobs under CAS. No fake L2; transition to grouping with l2_pending until PR-09. Existing missing-handler restart test uses L4 because L1 is now registered.
- No synthetic fallback for user uploads; offline worker reports budget_paused. Explicit test fixtures do not establish live quality or authorization. A changed route cannot silently promote a sealed offline snapshot; revision recovery remains open. Browser receives counts, bounded status and safe errors only; no raw provider output. Poll with backoff and ordinary CSRF retry forms. No new runtime dependencies. The previous regression test now constructs its referenced revision correctly; no relaxation of the CAS. External reviewer unavailable.


## Independent PR-09 — topic corpus and reconciliation

- One accepted TopicSnapshot per trip/revision; typed membership uniqueness is per topic, not per asset. Topics are provisional labels chosen by L2, never a fixed taxonomy. Relation sources and V06 payloads are validated against member assets; no new place/date/fact fields. Free-text factual claims still need human or live evaluation; ID checks are not proof of semantic correctness.
- Assemble all current accepted L1 IDs, observation/object IDs and ownership before any grouping. Context planning partitions by whole photos with a conservative serialized-text byte ceiling. Final reconciliation receives a compact index of every asset/description/observation/object reference and every chunk's topic memberships and relations, with chunk-local namespaces. No semantic merging of labels by host. If reconciliation exceeds bound, fail explicitly. The verified runtime policy and persistent chunk job orchestration are still pending; byte size is not a measured model token count.
- Owner-only API returns complete memberships. Topic preview displays at most six existing private thumbnails per theme, explicitly labels the display count; this is presentation sampling, never analysis sampling. Rollback: revert this PR before producing downstream references; schema migrations additive, not a destructive rewrite of L1. No changes to baseline prompts/schemas. Test-only synthetic resolver isolation extended to topic so legacy fixture references continue to work; production resolver is strict to owner and current revision. Self-review only, no live calls.


## Independent PR-10 — inactive L3 plans

- Versioned FunnelPlan owns canonical active/backlog order and four-step reservation; relational Funnel/Stage/Variant preserve model choices and option drafts as inert JSON. No Claim, Answer, Evidence or ComponentRequest creation from unselected effects; the future answer transaction will activate and replace placeholders. L3 cannot manufacture or choose real hero IDs. Scoped references are checked against exact accepted L2/L1 corpus and actual request services, with canonical funnel resolver. Current plan is version 1; future adaptive plan versions need explicit reservation transfer, not overwrite.
- Guard interpretation is conjunction over earlier selected option IDs. Require one default, strict forward next_stage, disallow guards referencing future/unknown IDs, and accept multiple guarded branches only if their mutual exclusion is structurally provable. Conservative rejection is preferable to guessing priority. Semantic suitability of the question/option wording is still a live/human evaluation problem.
- Initial roots reserve four system steps each under stored max_system_steps/max_initial_funnels. Backlog reserves none; exceptional statuses carry no claim or request drafts. Actual displayed step accounting, release and answer processing remain PR-11 onward. Memory scope distinguishes event and context photos; targeted execution later. No new role, runtime dependency or baseline prompt/schema change. L3 source hash and verified config check before provider call; oversized context fails visibly. No external reviewer; no live calls.


PR-10 scope review: targeted memory preparation is an inert source/context contract under the stored revision limits. It does not allocate branch counts, reserve session steps or dispatch. A contextual photo is allowed only as a context-only choice, not event evidence. The later adaptive service must pass remaining budget/depth under lock. Initial oversize is a visible pre-dispatch failure rather than a silent partial strategy; optional per-topic L3 fallback is deferred. Baseline prompt/schema unchanged. Rollback: revert PR before downstream sessions exist, additive tables only.


## Independent PR-11 — immutable questions and local step ledger

- One session per accepted plan. Lazy session creation, all cursor/ledger/answer mutations lock the trip revision then session and budget rows. Separate question budget (not USD): reserved+spent cap in PostgreSQL, actual displayed prompt moves one reserved slot to spent; reload uses exact interaction/version; unshown skipped slots and not-applicable release. Immutable interaction holds a snapshot of selected variant; answers have one-to-one uniqueness and receipt keys with exact request hashes. No effects until accepted. Atomic failure of any selected effect rolls back answer, cursor, and receipt; never let a partial effect through.
- Guard evaluation uses only chosen option IDs from earlier stages of the same funnel; default if no guarded match, conflict if ambiguous. No semantic decisions in Django. Exceptional choices carry no facts. L3 placeholder indices are per option and resolved to actual selected claims; each request cites the answer and real claims. Hero choice creates host V01 (high priority hero unless context-only), never favorite. Preserve user selection and offered label text separately from future authored narrative. Completed-funnel markers are the integration point for future L4, no dummy model calls or speculative branches.
- Stop holds the session and closes the phase, releases unshown reservations while preserving a held count, spent display charges and accepted material. Explicit new resume action may restore held steps only while the phase is interview_closed and before editing, with cap recheck. Old receipts return historical results but cannot mutate/reopen. Pending shown question remains the same immutable interaction on explicit resume and no new charge. This is reversible hold semantics permitted by spec/02; adaptive stop-versus-worker cancellation remains PR-14. No extra runtime dependencies. Rollback before downstream answer references: revert additive migration/code; do not delete user answers to undo a later deployed feature. Self-review/CI only, external reviewer unavailable.


## Independent PR-12 — one question and voluntary original

- Server-rendered page and versioned API use existing transactional interview service. GET retrieves/displays one question; HEAD cannot charge. Native radio/checkbox inputs and CSRF forms work without JS. JS only suppresses repeat submissions and mutually exclusive exceptional selections; no invented choices. Thumbnail mapping comes from current active assets, not client URLs. POST/redirect/GET with idempotent answer keys, version checks and server success messages. Basic RU/EN page labels; model text unchanged, no forced story.
- Voluntary original is an Answer with nullable interaction and exclusive story_session origin (DB constraint), optional existing topic/memory scope and exact text. User may submit after stop without new display, automatic resume, fabricated claim or model call. Receipt hashes body, raw text remains in Answer. Revision limits apply to character/submission count. Until PR-13 all such answers are explicitly pending interpretation. This is storage/UI, not L4. Migration additive; rollback before voluntary originals exist or preserve/export them first. Browser evidence required before acceptance, HTTP tests not a substitute. No runtime dependency added; independent reviewer unavailable.


PR-12 visual QA: actual Chromium desktop/mobile fixture run passed; initial screenshots show readable controls and keyboard focus but stop below optional story and English signout in RU. Move stop/resume into top navigation and localize header label; show held unshown steps when paused rather than zero reservation as progress. Retain initial screenshots as traceable QA evidence, not final screen claim. Story scope is explicit opt-in, not guessed from current theme. Browser runner has separately pinned test-only packages, no runtime dependency and no real media. Final CI and screenshot verification remain required.


## Independent PR-13 initial extraction

Extend existing memory through the knowledge owner service; preserve identity, prior original answer refs, topic/photo membership, constraints, linked claims and evidence. Explicitly refuse overlap instead of promoting contextual imagery to event evidence. L4 caller must supply the actual allowed refs, original texts and independently supported event-eligible IDs; context builder pending. Validate structural references and exact excerpts before commit, use existing domain request checks and accepted call provenance. No action dispatch; returned proposal is inert. Exact duplicate reuse only for identical scope, value, status, sources and excerpt. No automatic semantic correction heuristic or unverified supersedes; PE-11 remains open. Rollback by reverting code, not deleting saved originals. No baseline changes or spend.


PR-13 durable L4: enqueue exactly one logical job per saved original or completed funnel; original lives in Answer, queue payload only typed trigger IDs and input hash of exact original event. Build model context from accepted knowledge, original event and stored memories under revision lock, perform inference outside locks, recheck memory snapshot before apply. Stop/resume or structured displays do not invalidate extraction or execute proposals. A competing memory update causes visible refusal instead of overwrite/automatic paid repeat. Pending/paused/failed/accepted status comes from actual job records. Review data shows summaries as draft, distinct event/context counts. All new memories require text from this trigger; a selected hero is never proof of event membership. Existing event membership may be preserved for that exact memory. No silent context truncation. Full event photo confirmation UX, old-original backfill and serial reconciliation remain open. No automatic claim supersession from string/predicate matching; explicit correction contract remains PE-11 blocker. No extra runtime dependencies, no baseline edits, no live calls.


PR-13 PE-11: frozen L4 schema has no supersedes. Rather than misuse evidence source_refs or guess conflicts, add optional host-side corrects_claim_ref to voluntary original. Exact selected active claim is authorized by user; one stated replacement with same canonical subject/scope/predicate and exact new original required, and all affected memories updated. Retract old claim without deleting evidence; supersedes points to it; direct dependent requests/components excluded. Explicit selection is required; ordinary unmarked contradiction remains unresolved, not silently replaced. Additive migration; preserve originals if rolling back. L4 job claim serializes per trip/revision under existing trip lock; queued deferral relies on durable reconcile. No baseline edit, no extra model role or paid call. Offline CI pending.


## Independent PR-14 initial host actions

Retain original L3 plan immutable; separate session execution order and closed funnel list. Epoch changes on first display, accepted answer/cursor advance, story, stop/resume and applied cursor mutation. Job records epoch at trigger; legacy/backfill actions fail closed. Existing knowledge extraction commits independently of a refused action under final job CAS. One trace per job, ordered fallbacks, no action may alter already displayed question; stop or epoch mismatch refuses entire list. Root switch restricted to unstarted reserved roots; skip/close release only undisplayed slots. Finish closes phase without refunding spent. Branch/invite/clarify explicitly unavailable until full bounded executors, no fake interactions. This is a draft with incomplete AC11; no independent review or live calls.


PR-14 optional L4 prompt: additive AdaptivePrompt migration, separate from immutable four-stage L3 plan. Single active prompt enforced by conditional uniqueness; global/extra/clarification reservation under existing trip/session/ledger locks. Display once, skip without fabricated knowledge, exact text stored in existing voluntary Answer with link to prompt for L4 evidence. Stop cancels and only releases unshown reservations; pending prompt never changes an existing displayed stage. Text optional through existing answer endpoint, no baseline prompt/schema change. CI pending; do not mark AC11 complete.


PR-14 targeted branches: additive AdaptiveBranch table tracks source L4 and target L3 jobs, lineage, epoch and remaining reservation. Existing L3 schema/role and gateway, no new LLM operation. Reserve four slots conservatively, replacement transfers exactly four unshown slots on acceptance; no model call under DB lock. Record separate branch origin and use session execution order; release unused extra slots on skip/close/stop, never refund displayed. Pending canceled/failed result cannot apply or reopen; state read reconciles terminal pending reservations. No semantic ranking by host. Offline fixture tests pending; live gate remains blocked.

PR-14 semantic boundary: in automatic mode, the existing owner GET exposes adaptation_pending while a current-epoch L4 decision is queued/running and no immutable question is already displayed. It consumes no prompt slot. Terminal/paused/old-epoch jobs do not block progress. Offline replay remains nonautomatic by design. Existing pending L3 branch barrier is independent; stop still invalidates action epoch and preserves originals. No additional inference, provider or baseline changes.


PR-14 race checks: hold targeted PreparedResult outside the DB transaction while Stop commits, then invoke normal job CAS; reject stale branch without losing original. Concurrent first branch display must share one charged interaction. Explicit caps tested separately. Pending live quality gate and dedicated adaptive browser QA remain. Rollback additive branch migration only after safeguarding accepted originals and audit records; prefer reverting feature code over destructive migration.

PR-14 acceptance: adaptive prompt browser regression uses same synthetic fixtures and existing Chromium CI; no new dependencies or provider calls. No changes to product behavior in this evidence slice. Separate self-review rather than independent reviewer; live semantic quality remains blocked pending authorized tests.


PR-15 initial source capture: editorial owns persisted L5 input snapshots because it depends on interview, knowledge and catalog; each lower app exposes its own read service rather than cross-domain ORM imports. Capture under existing trip lock; unique revision/content hash, immutable save path, all current source IDs indexed, exact originals retained, pending original diagnostics (conservatively all unprocessed stories block source completeness), host-chosen non-context hero protected by default. Inactive claim/request refs indexed as excluded; original domain rows retained. No generation or publication authorization implied by source_complete. Correction revision propagation, explicit protection/exclusion, preference/context and capacity contract still open; offline tests pending. No new dependencies or baseline change.


PR-15 candidate projection: explicit owner exclusion should not leak through original quoted answer, linked memory summary or component request. Use structural dependency closure (no semantic classification) and suppress whole cited answer if excluding a claim/memory, with explicit omission reasons. Protect collateral references by hard conflict; directly excluded protected ID is explicit withdrawal. Preserve unexcluded photo descriptions even if dependent theme removed; diagnose lost theme membership. Original snapshot unchanged. This may conservatively omit more than one selected fact and must be reviewed before a real mutation; no public endpoint or generation enabled by this slice. Source revision transition must preserve old canonical source IDs and support additional story after stop; do not simply bump revision while readers still select exact revision. Trip Context from explicit reserved-scope refs only, no guessed preferences or capacity measurements. Baseline CI 47882236662 green; new tests pending.


PR-15 revision transaction: explicit two-phase exclusion/protection contract chosen because projection may suppress collateral evidence. Preview hash binds entire candidate source (not just selected ID), confirmation uses Idempotency-Key under trip lock. Source and resulting KnowledgeSnapshot linked by append-only EditorialEdit; new trip revision carries old limits and source revision remains explicit in snapshot data. Prior queued/paused/failed jobs retired; running jobs retain settlement path but fail final revision CAS; completed historical rows retained. Interim guard requires closed interview and no unprocessed originals, enters editing. Existing acquisition readers and canonical resolvers still exact-revision; post-edit stories, textual correction and current read model integration explicitly deferred within PR-15, not considered accepted. No changes to frozen contracts or semantic heuristics. CI pending.


PR-15 text correction slice: reuse L4 explicit claim supersession, do not infer a replacement from raw text in Django. Preserve original acquisition snapshot before submitting; owner can review the new claim and confirm a revision with the same preview-hash mechanism. Keep verbatim raw answers with explicit superseded_claim_refs labels (one answer can support multiple facts); no claim of automatic semantic redaction. Source review reads only current snapshot via typed index, inaccessible/omitted refs 404. This is a partial correction flow, not a solution for supplemental intake after first editorial revision; latter must not bypass projected exclusions. No new model call for review/confirmation; actual interpretation still gated by Runware budget. Tests pending. Route inventory updated to include new endpoints, unchanged access policy.


PR-15 supplemental acquisition: store new originals in existing Answer model (nullable editorial_revision, constraints for story origin), attached to the original sealed session so the story allowance does not reset. Append a new editorial snapshot/revision with the exact original, protected answer ref, pending_originals diagnostic; do not reopen source plan or feed excluded sources to the old L4 context. Idempotent EditorialEdit receipt binds request body and source/result. Explicit withdrawal of all pending supplemental originals allowed with existing preview/confirm; raw historical Answer retained. API distinguishes 201 saved/unprocessed from 202 actually queued. This is intentionally intake only until a projected-context L4 worker exists; not accepted as complete correction or generation. CI pending. No new intelligence layer, baseline changes or spend.

PR-15 projected L4: reuse same l4 operation and gateway, registered editorial variant handler (no reverse imports). Explicit owner request binds current snapshot hash and idempotency key. Only current available source context plus new original text; no prior original text or superseded claim history. Existing validators and domain materialization with transaction-local reference projection (historical eligibility explicitly reported by owning resolver), never global activation. Accepted result linked to source by SupplementInterpretation and read as current revision's successor; previous snapshots immutable. No adaptive actions, existing memory updates or correction of historical claim yet. Pending/paused stays incomplete; explicit retry/withdrawal remains required. CI pending, no provider costs.

PR-15 isolated supersession: when correcting an old claim in an editorial projection, preserve the old domain row and retire it only in the successor snapshot. Reuse existing exact-grounding validators and protect historical write path with scoped allowlist. Retire structurally dependent requests; label old cited answers rather than rewriting them. Reject affected memories/other knowledge dependencies before model dispatch; this is intentionally a bounded first path, not reconciliation of historical memories. CI pending.

PR-15 memory reconciliation: preserve the historical ORM memory row and link set; version the corrected summary in KnowledgeSnapshot under its stable memory reference with accepted L4 call provenance. This is a bounded editorial view, not a global memory mutation. Model must preserve all existing evidence/visual constraints/priority, add correction original, replace only retired claim link. Reject omitted evidence, unrelated updates, additional requests, multiple affected memories and other dependent facts. Retire old requests and relations that can carry the corrected value. Existing editor reads snapshot, downstream L5 must do the same. CI pending.

PR-15 text capacity decision: source v1.4 contracts/templates.json SHA e66c706b11d77a34c20a17aabe5dd0d401f2f87a41b0b1fa6033a14ada8486f9. Use conservative slot typography estimates (floor lines, floor chars at 0.6em, 80% fill, seven chars/word) aggregated by registry-compatible semantic role/type; label uncovered pairs rather than invent fit. Map S06 episode_title to title for capacity only. Micro 1–7, short 8–20, medium 21–44, long 45–81 clipped to maximum estimated compatible slot. These numeric bands are implementation assumptions, not normative handoff values or actual renderer metrics. L5 gets role/type guidance without selecting templates; layout PR must verify physical fit and extend missing variants. Exact quotations remain unchanged. No frozen contract modifications or new runtime dependency.

PR-15 automatic supplemental dispatch: configured live profile only, normal no-backlog original is queued under same revision transaction, existing durable job dispatch after commit. Receipt stable; review shows current job status separately from immutable snapshot. Offline explicit mode, known preflight conflicts and earlier pending originals do not auto-submit; preserve protected originals and require explicit review/retry, avoiding surprise re-inference of invalidated/possibly paid work. No new provider calls in request thread. Tests simulate policy without changing actual model configuration. No new dependencies or spend authority. CI pending.

PR-15 L5 boundary decision: capture is still reviewable when incomplete; require_ready is the fail-closed closed-interview/current-revision/hash boundary for later plan jobs, not generation itself. Persist original corpus asset IDs and check they remain available or explicitly excluded in every projection. Recompute index/diagnostics before readiness. Multiple memory correction allowed only for explicitly linked shared fact, bounded by existing L4 schema (30 memories), full exact reconciliation required; ambiguous source-only ties and other dependent claims refused rather than invent a semantic rewrite. Historical source rows immutable. CI pending; no live calls or schema/prompt changes.

PR-15 scale acceptance decision: isolate the complete-snapshot contract at 20 and 200 real synthetic-upload IDs using seeded L1 rows (explicitly structural fixture, no inference claim), existing validated L2/L3 adapter path and actual PostgreSQL services. Overlap, singleton, missing description and explicit exclusion must retain the full original manifest or fail with diagnostics; preserve protected hero and raw answers. No speed/quality claim from test authoring. Corrected exact previous Ruff format hunk; new CI pending. No architecture changes or spend authority.


PR-16 initial decision: persist the ordered accepted l5_plan output unchanged against an immutable current KnowledgeSnapshot, attach accepted model provenance and stable unit IDs; text request materialization belongs to PR-17. Use existing l5_plan operation and frozen prompt/schema; no geometry, new art candidates or host semantic choices. Candidate omissions explicitly justified; protected chosen hero must use its actual V01, protected memory needs text evidence, protected original can be represented through a selected grounded memory. Current source hash checked again at commit; old plans not returned as current. Full source and manifest supplied in first slice, fail closed if route bound cannot fit; compact full-manifest path remains open. PR-16 stacked draft while PR-15 CI finishes, retarget only after verified squash merge; no live spend.

PR-16 branch lineage: verified PR-15 squash tree is identical to its reviewed head; reparent initial PR-16 change to squash SHA using guarded force-with-lease on only the new independent draft branch. No shared branch history rewritten.

PR-16 context decision: use reversible compact-v1 column tables for homogeneous records (shared photo/observation/object column schemas, heterogenous rows remain JSON), never truncate text, omit IDs or replace canonical refs with aliases. Encode exact original answer objects unchanged; full manifest and available capabilities accompany both representations. Choose full if within verified route ceiling, otherwise compact if within same bound; seal encoding and exact input digest; refuse otherwise without queue/model dispatch. This is the compact-manifest path specified by PR-16, not a new inference role or automatic model routing. Synthetic 200-photo test demonstrates structural preservation only; real provider context and literary quality remain external gates. CI pending.

PR-17 first slice: write one text-bearing plan unit per existing l5_write logical job, use immutable current plan/source with neighbor intents and relevant originals. Validate exact spec cardinality, per-spec source subset, selected visual links, protected text coverage, word-band ceiling (shorter truthful acceptable), direct quote against cited original; superseded originals cannot serve exact quotation. Preserve text without truncation. Materialize via existing catalog T requests/components under projected source scope, commit through queue CAS; seal ordered manuscript when all text-bearing units accepted, preserve visual-only pauses without inference. Review/repair beyond gateway's bounded contract repair belongs to PR-18. Preview service only initially; physical fit and human literary quality unverified. CI pending.

PR-17 branch lineage: verified PR-16 squash tree identical to reviewed head; reparented only own new draft branch using guarded force-with-lease. Shared baseline history unchanged.
