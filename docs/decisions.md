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

**Amended (follow-up PR #48, 2026-12-10).** On Windows the server is started
with `CREATE_NO_WINDOW` instead of `DETACHED_PROCESS`: it has a console whose
window is never shown, so a connection it starts inherits that console instead
of opening a window of its own on the desktop. It still inherits none of the
caller's handles and never hangs a console; on other systems nothing changes.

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
    that run. Amended again (the follow-up fix of 2026-12-09 on the branch
    `fix/jobs-heartbeat-clock`): the clean refusal is the taken key alone --
    an `IntegrityError` whose constraint is `jobs_job_key`, read the way the
    driver (psycopg 3) exposes it, on the error the `django.db` wrapper
    carries as its cause. Any other integrity error of the database -- a
    check, a not-null, a foreign key -- is raised as it is: it is not a
    taken key, and is not named one. Amended again (the second round of that
    branch, its ruling S5): the gate answers that other integrity error of
    its record all the same with a document that says
    `record_refused_other_integrity` and names the constraint the driver
    gave -- `unknown` when it names none -- and the exit 1, before the paid
    call of that entry and every one after it; never a traceback.*

**Consequences.** A deployment alerts by the exit of `budget_report`; a person
sees what to act on from `budget_reconcile` and from the decisions of the
report. The bounds of an estimate stay ADR-0035's; the margin of the
reservation is what the caps count and what the freeze compares against. The
`import random` the first review named for PR-22's lane (its L15) stays that
lane's item: recorded here, not changed here.
## ADR-0037 — PR-08: what L1 stores of a photo, one generation in force, the paid call outside any transaction

*Status: accepted (PR-08); amended in the sync onto PR-07's final head — a
refusal the runner pauses on, and a wait of the gateway, are no failure of
the photo; K6 closed: a started process resolves its completer without a
`ConfigError`*

**Context.** L1 analyses each accepted photo (spec/03): a description,
observations with their certainty, object candidates with a box or none, and
the component requests the photo asks for. The gateway (PR-06, PR-07), the
durable runner (PR-05) and the review of this module were written in
parallel with it; this record states what the module itself decides, so that
the integration has a contract to be checked against.

**Decision.**

1. What L1 stores: one `PhotoAnalysis` row per attempt — accepted, or failed
   with a reason that is safe to show (a stable code, a sentence, the
   problems of a refused output, never the text of an unexpected error) —
   and, for an accepted one, its observations and object candidates, one
   evidence row each (the `original_text` or `original_data` as the model
   gave it), and the component requests the answer asked for, all written
   once in the revision in force. The result a job keeps holds identifiers
   and the mapping of the response's local IDs, no text of the analysis —
   item 3's checkpoint is the one exception: the whole answer, not a digest
   of it, held until the job succeeds, and for good on a job that never
   commits.
2. The reuse key is `(trip, asset_ref, content_hash, prompt_version,
   config_version)`; the prompt version is the SHA-256 of the copied runtime
   prompts, the config version digests the schema, the component registry,
   the offered types and the model. A photo with an accepted analysis under
   these versions is not asked of the model again, in whichever revision it
   was made.
3. One writer per photo: `accept` takes a PostgreSQL advisory transaction
   lock for the trip and photo, inside the transaction that writes. A job
   delivered twice stores nothing twice; runs that come back together go one
   after the other, and the second finds what the first wrote.
4. Parity between validator and storage: the validator the gateway is given
   before the call is exactly what `accept` applies when it stores — the
   output contract, the rules of the role, and the service validators of the
   records to be written (what the services refuse when they store, the
   validator refuses first, and both apply the one rule of a storable text:
   `core.text.unstorable` — the rule lives in the lowest layer, which every
   app may import, and `contracts.checks` hands it on — refuses exactly a
   lone surrogate (Cs), a
   control character (Cc) other than `\n`, `\t` and `\r`, and the bidi
   controls of Cf — U+202A, U+202B, U+202C, U+202D, U+202E, U+2066, U+2067,
   U+2068, U+2069 — and names the code point it refuses; every other
   character of Cf (the zero width joiner and non-joiner, the zero width
   space, the soft hyphen, U+200E and U+200F) is storable and is kept as
   typed: a family emoji is joined by U+200D. A carriage return is storable:
   a text may hold CRLF). The verdicts are compared for every fixture case,
   accepted and refused; the tests fail on a disagreement instead of
   branching around it, because a disagreement costs a paid call.
5. The paid call runs outside any transaction: the handler refuses to run
   inside an atomic block, before it reads the revision in force — the read
   locks the row of the trip (`ADR-0032`, item 8), and a lock held over a
   model call is forbidden (spec/01). A blank `RUNWARE_MODEL_L1` — or an
   explicitly blank model id — is refused when a handler is made, where the
   runner registers them: a failed attempt cannot name a model that was
   never configured. Without a model the progress route answers 503
   `not_configured` and the page renders the same message, instead of a 500
   that hides it. The 503 is a deviation from the list of statuses of
   spec/02 (line 30): the one who must act is the deployment, not the
   person, and the owner's isolation is kept — a trip that is not theirs is
   a 404 under a blank setting, as it is with one.
6. A new generation supersedes the earlier one, and an earlier version
   coming back takes its generation back into force: in three places (the
   handler's check before anything is paid, `accept`'s reuse path under the
   lock, and `accept`'s branch for a writer that did not take the lock), the
   records of the generation the versions in force select are set
   active and every other accepted generation's are set inactive — so that
   exactly one generation is in force, whichever version is back, and no
   photo but the analysed one is touched. The analysis rows and the evidence
   are written once and stay as they were. Each generation makes its own
   request for the photo itself (V01), so the analysis in force always has
   one of its own; the requests of a superseded generation are not ended
   here — `RequestStatus` is written by the host only — which waits for the
   component lifecycle (PR-19).
7. The prose rules of spec/03 line 13 — no name, no nationality, no
   relationship, no feeling — are prompt-only: the host applies the one
   structured gate (`identity_known` is false on V05) and refuses no prose
   for what it means. The rule rests on the prompt that is sent (gate G1)
   and on live and human review (gate G4), which the fixtures mark
   `semantic: not_run`.
8. `manage.py l1_overlay` is a diagnostic command. The overlay of an accepted
   analysis is written under a key derived from the analysis itself
   (`core.storage.derived_key`, written through `LocalStorage.save_as`): a
   second run replaces the same file instead of leaving a new one behind
   every run. It does not count against the byte quota, and what it wrote is
   not taken back by this pull request: the overlays of superseded
   generations, of removed photos and of deleted trips stay on the disk until
   the cleanup job reclaims them (PR-30). `save_as` is on the local backend
   only, and the interface of the storage (`PrivateStorage`) stays as it was:
   a derived file under a given name is what the local disk alone is asked
   for, until a second backend exists.
9. A photo is read only as PR-04 keeps it: the oriented proxy by its key,
   under the photo's own trip, and its dimensions as the proxy's — never an
   original, never an address.

**Waiting for integration.** The registration of the `l1` and `l1_barrier`
handlers is done — `travelbook.knowledge.apps` makes and registers both at
the worker's start (`apps.py`), where the runner of PR-05 finds them; what
waits is only the merge order of the pull requests. The two meanings of a
409 from this module: `conflict` — the revision moved on
(a stale result, thrown away), the photo was removed, or the photo is not
ready yet — the details say which (`reason: removed` / `reason: not_ready`,
or the revision that is in force), and the runner can tell the three apart;
`analysis_incomplete` — the barrier blocks, and what is run again is the
photos that are not accepted, never one that is. A second worker for the
same photo while the first is in flight is refused by the gateway before a
row is written or a request is sent: a second worker of the same logical
call meets the first's prepared row (`attempt_underway`, retryable) or its
accepted result (`result_accepted`, which pauses the job for a person), and
the attempts of one logical call are counted across the re-runs of the job —
no second payment. `trips.services.assets_active` counts every photo that is not
removed, whatever its readiness, so the barrier refuses while a photo of
the trip is not ready yet; what the analysis may open stays
`trips.services.assets_ready`, and PR-05 brings the statuses between.

*Amended in the sync onto PR-07's merged base (`main` at `df872d1`), one
commit per item (`009def6`, `b80d0d4`, `7cbcb6f`, `c7b7dbf`).* Item (e) of
the sixth round is closed as the base made it: a refusal
the runner pauses on — `budget_exhausted`, `budget_frozen`,
`result_accepted` — is no longer kept as a failure of the photo. The guard
refuses the reservation before the transport is asked, at the known cost of
0; the error goes on to the runner, which pauses the job with the gateway's
sentence for the person; no failed analysis row is kept for a call that
never ran, and the runner asks a paused job again only when a person
resumes it — so the refusal costs no second call. The handler reads the
runner's one definition of the set (`jobs.runner.PAUSE_CODES`, held to the
codes the gateway refuses with by one test of PR-07's lane); a refusal that
is not of the budget still fails the photo exactly as it did. The same
check took in the waits (V7): `busy` and `attempt_underway` reach the
handler for the first time on this base, and they are no failure either —
nothing was written and nothing was asked, the wait costs the job no
attempt, and a row here would pile one failure on the photo for every wait
(`jobs.runner.WAIT_CODES`, the same one definition). V5 needed no change:
the calls cap admits by the counter's own predicate inside the guard, which
the handler never touches. K6 is closed by reading the base's wiring, case
(a): everything the first resolution of a live completer reads — the mode
and the credential (`core.config.validate_settings`, raised by
`travelbook.apps` before any app's `ready`), the snapshot and its models
(`config.verify`), the caps the guard is made with
(`budget.read_caps` in a paid mode) — the start validates first, so a
started process resolves without a `ConfigError`; two tests hold it, the
start refusing at its gates before any handler is registered, and the first
resolution of a started process raising nothing. The laziness itself stays:
only a process that runs a live job makes the live client, the guard and
the limiter. And in an offline deployment the registration still builds the
completer of the mode at the start, so an `l1` job runs and ends FAILED
`no_fixture` — one `ModelCall` row and one failed analysis per run; what
the rebase onto main brought stands as it was.

*Amended in the eighth round, after the Lead's live probe of 2026-12-09
(17:57–18:06, the first real paid L1 calls, on head `a74d7ef`, stage `PR-08`
of the ledger; every output scanned for the key before it was read, nothing
of a person sent).* The probe made the pipeline's first live proof, and it
found that the pipeline could not pass live:

1. **The JSON output format is part of what an L1 call is.** Without
   `response_format {"type": "json_object"}` the provider answers a correct
   object inside a Markdown fence; the parser — which reads one bare JSON
   object and stays strict — refuses it `not_json`, and the one repair is
   fenced too: four runs, eight paid calls, no accepted analysis. Ruled: the
   handler asks its logical call inside the gateway's own frame
   (`gateway.interface.response_format`, re-exported by `gateway.completer`;
   a layer imports only `interface` and `runtime` of the gateway, so the
   frame lives on the public face). Every attempt and the repair carry the
   format, which feeds the fingerprint, and the offline fixture road is
   unchanged.
2. **The prompt states the form of a new local id.** With the format asked,
   the answer came back bare JSON and the validator refused one thing: the
   model wrote `obs:1` — a colon is the mark of a typed id that already
   exists (`asset:p01`). Ruled: the prompt (a new version, `e3873986…` after
   `10ae7b9a…`; the v1.3 baseline stays the immutable A/B baseline of
   `docs/handoff-baseline.sha256`, the revision is recorded in
   `tests/handoff.PROMPT_REVISIONS`) states the form in one sentence with
   exists (`asset:p01`). Ruled: the prompt (a new revision; the v1.3 baseline
   stays the immutable A/B baseline of `docs/handoff-baseline.sha256`, the
   revision is recorded in `tests/handoff.PROMPT_REVISIONS`). The version
   that runs moved `10ae7b9a…` → `e3873986…` → `289bdc39…` (pinned at
   `tests/test_l1_prompt.py:30`); the `l1.md` copy's own hash moved
   `f70152c4…` → `1a4cbf1b…` → `cd4c788a…`. It states the form in one
   sentence with
   examples (`obs_1`, `obj_1`, `req_1`): letters, digits, `_` or `-` only.
   The schema and the validator are unchanged.
3. **The accepted answer is checkpointed before it is committed** (M6). A
   paid answer whose `accept` did not commit used to leave the job paused on
   `result_accepted`, and the road on was `budget_accept` and a second
   payment. The handler now writes the completer's accepted answer to the
   job's checkpoint (`jobs.services.checkpoint`, fenced by the lease) before
   it calls `accept`; a redelivery finds the checkpoint, validates the kept
   answer read-only, and commits it — the transport's request count stays at
   one. The jobs interface names the lease token (`lease_owner`) the fence
   holds to.
   holds to. It holds the whole answer — not a digest of it — until the job
   succeeds, and for good on a job that never commits.
4. **The start reads what the completer reads** (M4). `config.problems`
   calls `capability()` and `prices()` for every configured model: a price
   that is not a figure, a `verified_live` that is not true or false, a
   context size or a modality list that is not one — these broke the first
   job as an internal error with its retries; the start refuses them now.
   PR-07's residual on this ground is closed by PR-08.
5. **Open items.** The repair answered `{}` after one refused field (3
   output tokens, refused `missing_field`) — one observation, for PR-32's
   calibration to weigh; nothing changed in the gateway's repair. A budget
   refusal of a retryable failure costs the job one attempt — the pause
   branch keeps the attempt where the wait branch gives it back (M5) —
   carried to the jobs follow-up PR from `main`; a person can still retry.
6. **The gate.** `manage.py l1_probe --live --trip <anchor trip id> --asset
   <asset ref> [--stage <label>]` (and `--offline` over the fixture answers)
   runs ONE analysis of one photo through the real handler and the real
   runner, prints the job, the analysis row and the call rows with their
   costs, and exits 0 only when the analysis is ACCEPTED. The records it
   reads pass the gateway's public face (`gateway.runtime.call_rows_of`);
   the jobs registry lends a one-shot process its handler for one run
   (`jobs.registry.handed`) and puts the start's registration back. The Lead
   re-runs the probe on the round's head: an accepted analysis is the proof
   of items 1 and 2 — nothing less is recorded as proven.

*Amended in the ninth round, after the Lead's live gate of 2026-12-09 23:54
— 2026-12-10 00:08 on head `70354c6` (stage `PR-08`, seven paid calls,
0.00205148 USD; entries `L-0013` … `L-0019` of the ledger; every output
scanned for the key — none). The gate produced the first accepted analyses
— run 3 at the first attempt, run 5 by the one repair, both right in form:
`asset_id` kept, `local_id` of the form `obs_1`, `obj_1`, descriptions in
the trip's language, boxes in [0,1] — and three findings stood between a
photo and its analysis (the run-by-run table and the evidence:
`docs/evidence/pr-08/README.md`, "The live gate of the ninth round"):*

7. **The output bound of L1 is 2000, and the prompt states the size it is
   asked for** (N1, HIGH). Run 4's first answer was complete and correct
   with five objects; the provider cut it at `finish_reason: length` —
   `max_output_tokens` 500, the handoff's planning value (spec/07) — inside
   the fifth object, and the photo ended FAILED. About 110 tokens per
   object in the trip's language: a full object list does not fit in 500,
   and a bound that is too low costs a repair that cannot mend a cut-off
   (the repair of run 4 answered `{}`). Ruled: `OUTPUT_TOKENS["l1"]` is
   2000 — the reasoning at the table of `gateway/config.py` — and the
   prompt is a NEW version (`289bdc39…`, pinned at `tests/test_l1_prompt.py:30`;
   the `l1.md` copy's own hash `cd4c788a…` after `1a4cbf1b…`; the v1.3
   baseline stays the immutable A/B baseline of
   `docs/handoff-baseline.sha256`, the revision in
   `tests/handoff.PROMPT_REVISIONS`) that states the size in numbers the
   model and the bound agree on: at most 8 observations, at most 8 objects,
   at most 3 requests, where "a few meaningful" invited an exhaustive
   answer. The schema is unchanged (its own limits stay wider); the
   reservation and the cap derive from the constant, never a literal — one
   L1 call is estimated at about 0.0016 USD at the snapshot's prices, the
   output reservation up by 0.00044550, within stage PR-08's cap.
8. **The repair of a truncated answer asks for the complete object and a
   shorter one, and names each distinct problem once** (N2, MEDIUM). The
   sentence said only "Return the complete object, and nothing else" — the
   model answered `{}` — and the note wrote one line per reported problem:
   the refusal of `{}` came back once per required field (the schema
   library reports `required` once per missing name), so five identical
   `missing: …` lines read as five problems. Ruled, and only this: the
   truncated sentence asks for the COMPLETE object and says to make it
   shorter — fewer objects and observations — if it must be, to fit; the
   note lists each DISTINCT problem once, in the order found. One repair
   per call, the same problems, the same categories — unchanged.
9. **The gate's document says what this run did** (N3, MEDIUM). Run 2 — the
   gate run again for a photo whose job had ended — printed the old
   failure as if it were this run's, and said nowhere that no call was
   made. Ruled: the document carries `asked_in_this_run` — false, with the
   job's status, when `enqueue` answers a job an earlier run made (the
   gate runs nothing then; the exit stays at 1: no analysis was accepted
   in THIS run), true when this run made the job. Asking an ended job's
   work again is the jobs API's retry (`jobs.services.retry(trip,
   job_id)`: a failed, canceled or stale job of the revision in force; a
   succeeded one needs no retry — its analysis is in force); the gate adds
   no retry of its own.
10. **Open items, for PR-32's calibration.** The empty object `{}`: 3 of
    the 11 recorded answers of the live runs, one brought back by the
    repair (run 5), one not (run 4). The dash-prefixed keys of run 1
    (`-asset_id`, `-local_id`, the first element of `observations` and of
    `objects` not an object) — the raw text was not kept: the gate keeps
    nothing of an answer. Calibration on real photographs (G2): the drawn
    set is not one. The M5 item stands as carried (the jobs follow-up PR
    from `main`). After the round the Lead runs the gate again on fresh
    copies of photo 1: an accepted analysis that would have been cut off
    at 500 is N1's proof.
11. **N1 proven on the pushed head, and the stray leading character
    named** (2026-12-10, the Lead's follow-up gate on `1fc8c86` — runs A
    and B, both `asked_in_this_run` true, four paid calls, 0.00127764 USD,
    entries `L-0020` … `L-0023`). Run A: the first answer was `{}` (2
    output tokens); the one repair answered a complete object with SIX
    objects in 579 output tokens — more than the old bound of 500 — and
    was ACCEPTED: N1's proof, an analysis that would have been cut off at
    500 accepted at 2000. Run B: the first answer was `{}` (3 output
    tokens); the one repair answered six objects in 734 output tokens but
    wrote its first key as `)asset_id` — a stray leading character on the
    first key of an object, the same class as run 1's `-asset_id` — and
    the job was refused `invalid_contract`, nothing stored, the cost
    recorded; its refusal carried two problems, each distinct once (N2
    behaving live). The open items of item 10 stand trued, counted in one
    unit, the recorded answers: the empty object is 5 of the 15 of the live
    runs (brought back twice, runs 5 and A; not twice — run 4, and run B's
    repair failed on the stray key); the stray leading character is 3 of
    the 15 — run 1's two (as `-asset_id` and as `-local_id`) and run B's
    repair (as `)asset_id`); calibration on real photographs (G2) waits for
    the owner's set. The consequence for PR-32's calibration: on the
    snapshot's default L1 model, 2 of the 4 jobs that called ended FAILED
    `invalid_contract` (5 of the 7 paid attempts were refused — the four of
    the two failed jobs, and run 5's first, mended by its repair), and a
    retry cannot re-ask — the job
    ends `attempts_exhausted` (`gateway/completer.py`, the 422 branch) —
    such a photo stays unanalysed until a new revision analyses it again.
    With runs A and B, 3 of the 6 jobs that called.

*Amended in the tenth round.* The stage `PR-08` (cap 0.10) was created by
the Lead on 2026-12-09 inside the owner-authorized total of 5.00 USD — the
handoff's own caps name PR-07, PR-22, PR-32 and PR-33 — for the live gate
this pull request needed, and the owner confirmed it on 2026-12-10:
«Подтверждаю лимит, используй столько сколько тебе потребуется на любом
шаге» — "I confirm the limit; use as much as you need at any step" — so
live calls may be made at any step as the work needs, within the authorized
total of 5.00 USD.

**Consequences.** A photo is analysed once per content and versions; a
change of prompt, contract, catalog or model analyses it again and puts the
earlier generation out of force without rewriting a row. Everything the
analysis said is traceable to the call that said it (model, prompt version,
input hash, attempt), and a refused answer costs one call and leaves a
readable reason for the person. The module stays behind its seams — the
completer and the handler interface — until the gateway and the runner have
run through it.

## ADR-0038 — PR-09: the photos of a trip are grouped together — chunks and the manifest, one transaction, reuse before any call

*Status: accepted (PR-09)*

**Context.** L2 reads what L1 saw of every active photo of a trip (spec/01,
spec/03) and writes topics, their members, the relations between them and
visual group requests. A corpus of up to 200 photos does not always fit one
call; a result made while the trip changes must not be written; a second run
for the same photos must not pay twice; and an answer must be refused, not
repaired, when it does not cover the corpus. The independent review of the
pull request asked for the revision to be read again between paid calls, a
cap on how many calls a plan may cost, a budget that holds the whole call,
the same rule of a text before and after a call, and tests for what was
promised without one.

**Decision.**

1. Chunks and the manifest. The corpus is sent whole when the estimate of
   the data message fits what is left of `L2_INPUT_TOKENS` after the system
   message and the reserve `L2_OUTPUT_TOKENS` for the answer; otherwise the
   photos go in chunks, oldest first and in order, each as full as that room
   allows, so every photo is in exactly one chunk and nothing is cut; one
   more call of the same role reconciles the chunks from the complete index.
   The fit of the index is estimated after every chunk: an index that is
   already over the budget stops the job there, before the chunks after it
   are paid for. A plan of more chunks than `L2_MAX_CHUNKS` allows is refused
   (422 `too_many_chunks`, not retryable) before the first call. The grouping
   keeps the coverage manifest: which accepted analysis each photo was taken
   from, `whole` or `chunked`, and which photos each chunk held —
   identifiers only. The estimator of a call's size takes a run of ASCII
   letters or digits — an identifier or a reference is one — for one token
   between two of its characters and every other character for one of its
   own. It is not a proven upper bound: no tokenizer of a provider runs
   here, and the measured numbers for the model in use come with the live
   gate of PR-32. The default of the reserve is sized to the answer one call
   of the grouping needs — the themes of the chunk with their member ids,
   their relations, and the montage and group requests, under the caps the
   contract sets. (The merge-gate round of 2026-12-10: the bound stays
   16 000 — `L2_OUTPUT_TOKENS` 16 000 and `OUTPUT_TOKENS["l2"]` 8 000 — one
   call may carry the whole corpus (200 photos, about 5 600 estimated tokens
   of the ids alone), so the reserve is sized for the largest answer, not
   for a chunk of thirty. The number is an estimate the live gate did not
   measure (two calls, no answer); PR-32 calibrates it, and an answer that
   runs past the bound is refused and mended by the one repair.) The
   operator may choose another
   reserve; the gateway binds its maximum output for a call of `l2` to it.
2. One transaction under the trip row lock. `grouping.apply` reads the
   corpus again from the trip — nothing a caller says it showed the model is
   believed — checks the answer against it, and writes everything in one
   transaction: the grouping, its topics, their members, the relations and
   the requests, and the taking of the place. An advisory lock
   (`travelbook:l2-grouping:<trip>`) and a unique constraint of the database
   let two writers that come back together store one grouping: the second
   finds the first and reuses it. A result made for a revision that is not
   in force is discarded with 409; a refused answer stores nothing.
3. Reuse before any call; superseding; the barrier. A job for photos and
   analyses that already have an accepted grouping under the versions in
   force makes no call and stores no new grouping, whatever revision it was
   made in — an analysis of L1 counts for a later revision the same way. It
   is not a no-op on the records: the grouping found is put in force, which
   may retract the topics of another grouping and deactivate its relations,
   and bring its own back, in one transaction. Under other versions, or for
   other photos, the grouping applied next takes the place of the one before
   it: the topics of the earlier are retracted and its relations inactive,
   in the same transaction; put back in force under its versions again, it
   counts again, and `grouping_in_force` says None while its every topic is
   retracted. The barrier of L2 for the later roles is `grouping.barrier`:
   the accepted grouping for the photos and analyses the trip has now, under
   the versions in force, whose topics are the ones in force — or
   `GroupingBlocked`, which says whether there is none yet or the one on
   record is not about the photos of now, and how many photos the trip waits
    to have grouped. The barrier reads the revision and looks for the
    grouping in one transaction under the lock of the trip row, and 409s when
    the trip is not at the revision the caller names.
4. Between paid calls. The job reads the revision again under the lock of
   the trip row before every call: an edit of the trip while a chunk was on
   its way stops the job before the next call is paid for, and a conflict is
   kept for nobody. The calls are made outside any transaction, and the
   handler refuses to pay inside one. An output that is not one JSON object
   is a refusal and not a failure to run again: it leaves the handler as the
   422 a refused answer leaves as, so a runner does not pay for the same cut
   output once more. The attempt of the job is kept on the grouping it made
   when there was more than one, on a column of its own that is not part of
   what identifies a grouping, and a failed attempt keeps the number of the
   attempt that failed the same way; the first attempt is not kept.
5. The one rule of a text. What a title, a summary, a relation description
   or the texts of a request may hold as characters is one rule
   (`travelbook.contracts.checks.unstorable`): it refuses exactly a lone
   surrogate, a control character other than newline, tabulator and return,
   and the bidirectional controls (U+202A–U+202E, U+2066–U+2069), which can
   make text read other than it is; the refusal names the code point. Every
   other format character is kept as it was typed — the zero-width joiner of
   a family emoji, the zero-width non-joiner, the zero-width space, the soft
   hyphen, the marks U+200E and U+200F — and the carriage return with them:
   a text with CRLF line endings is a person's text as typed, where the rule
   of PR-03 refused the carriage return. The rule is said by the validators
   the gateway runs on the answer — so a broken answer is refused before
   anything is written or another call is paid for — and said again by the
   services when they write; the contract bounds and requires the texts
   themselves.
6. Versions. `PROMPT_VERSION` is the layer's own SHA-256 of `common.md`
   followed by `l2.md`, not a per-file digest of
   `docs/handoff-baseline.sha256`, which checks the copies only; a change of
   either file is a new prompt version. `config_version` hashes the
   contract, the component registry, the types a grouping may ask for and
   the model; how the corpus is split is not part of it.

**The integration onto the final PR-05, PR-06/07 and PR-08 (2026-12-09).**
The lane moved onto the head that carries the three (`7605a96`) and the
integration made one implementation of them. The runner's own services are
the handler's seams now: `register` makes the handler at the application's
start (offline the completer of the mode is built there, live one resolved
at the first job, a blank `RUNWARE_MODEL_L2` refused at the start) and the
runner enters the handler outside any transaction, where it pays. A blocked
barrier is not a stale writer: `analysis_incomplete`, `not_grouped` and
`grouping_stale` pause the job with the sentence the layer wrote, until a
person resumes it, while a real `conflict` stays stale. The gateway's pause
codes are no failure of the grouping: nothing was paid that the job could
use, and no grouping failed for a budget refusal. The gateway binds the
call of `l2` to the budget the layer plans with — the completion bound and
the reserve are `L2_OUTPUT_TOKENS`, and the input budget holds to what the
dated snapshot documents for the configured model when it is smaller (the
measured numbers stay PR-32's). The validator of the layer hands the
gateway at most `MAX_REPORTED` problems, as many as an error answer carries.
Every validator that names an unstorable character says it with the words
the writers write the record with (`services._text`), and the rule itself is
the one copy the base hands on (`core.text.unstorable` through
`contracts.checks`); the corpus is what `trips.services.assets_ready` hands
over, so a photo still being normalised is counted among the waiting, not
grouped quietly without. The attempt of a job is kept only as the column
holds it (1 < attempt ≤ 32767, else None), and a delivery past the runner's
cap (`max_attempts`) pays for no new call. The checkpoint of PR-05 keeps the
answer of every paid call with the job, keyed by the exact bytes of its
prompt under the versions in force — the model, the prompt version and the
configuration are part of the key (W3 of the integration round, as PR-08
binds its own checkpoint): what another set of versions kept is not kept, and
the grouping is never stamped with one model over an answer another gave. An
attempt that runs again answers the chunks it paid for from what is stored —
a prompt of one job is paid for once (PR-07's note (c)) — and where the
stored answer of an asked prompt cannot be read again it is not kept: the
call is asked again, the answer then written takes its place, and what a
committed answer that could not be written is, is the gateway's own
`result_accepted` pause (W4); no pause of this layer's own remains for an
unreadable entry. Every attempt of a logical call, the repair included, is
asked in the JSON output format (T2), and the completer holds the same read
of the revision in force before the repair as before the first attempt (W2).

**Still waiting (named, not built here).** The enqueuer that passes
`{"input_hash": …}` in the payload of the job — the L2 versions ride in the
payload, because the stable key of a job hashes the payload (spec/01) — and
who moves the trip on to grouping; a layer changes no phase. The component
requests of a superseded grouping stay `candidate` and point at topics that
are retracted now: naming them is PR-19's integration, none is invented
here. A refusal the gateway counts as a wait (`busy`, `attempt_underway`)
— and, since the live gate of 2026-12-10, `rate_limited`, the provider's own
429, at which the call was not made either (R1 of the final round; commit
`a6418d8`, `WAIT_CODES` in `travelbook/jobs/runner.py`) — is not an attempt
of the job, and the layer keeps no failure of the grouping for it either:
the call was never made, the runner counts the wait, gives the attempt count
back and asks the job again at the wait it names — a page may not say the
grouping failed while nothing was asked (W1 of the integration round, as
PR-08 keeps its own); past `MAX_WAITS` (20) the job pauses with the reason a
person can act on. The measured tokens and the reserve against a verified
context are PR-32's live gate.

**Consequences.** A corpus that fits no chunk and an index that fits no
reconciliation fail with `context_exceeded` and nothing stored: fail rather
than silent truncation. The tests that run the handler — and, on the final
PR-08, the fixtures that pay for the analysis of L1 — run outside
transactions (one mark, `runs_the_handler`), two tests drive the seam with
PR-04 on real uploaded rows, and the size tests derive their budgets from
the same estimator the plan uses — a known limit of the tests, recorded
with the pull request's evidence. The budgets remain estimates until PR-32
measures them; a smaller documented context of the snapshot holds at run
time, and start-up refuses a reserve that leaves no room for the system
message and the contract. `L2_INPUT_TOKENS`, `L2_OUTPUT_TOKENS` and
`L2_MAX_CHUNKS` are positive caps, and a value that is not a whole number
of at least one is refused by the validation of the settings when Django
starts. No topic is made by the host, to fill a gap or for any other reason.

The stage PR-09 (cap 0.10) was created by the Lead on 2026-12-10 inside the
authorized total of 5.00 USD, for the live gate of L2, under the owner's
confirmation of 2026-12-10 — "Подтверждаю лимит, используй столько сколько
тебе потребуется на любом шаге" (I confirm the limit; use as much as you
need at any step).

**The final round (2026-12-10): the live run, the timeouts, the bound and
the module map.**

- The seconds one call of the gateway may take are the deployment's
  settings: `RUNWARE_TEXT_TIMEOUT_SECONDS` (default 60) and
  `RUNWARE_VISION_TIMEOUT_SECONDS` (default 90), in `travelbook/settings/base.py`,
  read by `travelbook/gateway/transport.py` at the transport's start — the
  live run of 2026-12-10 needed a diagnostic timeout an operator could not
  set, because the constants of the transport were compiled in. A value that
  is not a positive number is refused when Django starts, as the rest of what
  the gateway reads is; a setting that is absent stands at the transport's
  own constant, and what a caller passes counts over both (R2). The output
  bound of `l2`: R2 of the final round stood it at 6000; the merge-gate round
  returned it — `OUTPUT_TOKENS["l2"]` 8 000 and the `L2_OUTPUT_TOKENS`
  setting 16 000 (the reasons in Decision 1 above). One call held
  0.00506223 USD while it was uncertain at the reserve of 16000 estimated
  tokens per answer.
- What the live run showed and what it did not. The Lead's live gate of
  2026-12-10 (02:47-03:15 MSK, head `f7e7fd2`; the rows and the counts in
  `docs/evidence/pr-09/README.md`, section 9; ledger entries `L-0024` …
  `L-0042`): L1 accepted 11 of the 12 drawn photos (7 at the first attempt,
  4 by the one repair; the desert scene's photo refused twice and was
  removed — those 6 refused calls were still paid and settled at the rows'
  actual amounts, PR-09 settled_actual 0.00569880 USD). L2's contract is NOT
  verified live: two calls, no answer. Job 1 paused at the barrier
  `analysis_incomplete` (one photo had no accepted analysis at that moment);
  job 2's third and fourth runs — the third ended UNKNOWN `timeout` at the
  transport's 60 s (the gateway's budget ledger HOLDS 0.00506223 USD for the
  call, whose row estimates 0.00404978: the hold adds the reserve of a
  quarter; it awaits the person's decision, `budget_resolve`); the fourth, a
  scratch 240 s timeout, ended `rate_limited` after about 4 minutes and was
  not charged (settled at 0.00000000); the attempts were exhausted, and a
  fifth run on gemma was refused at start-up, the snapshot pinning L2 to
  `deepseek:v4@flash`. The Lead ruled that the lane merges with this recorded
  as not verified; the follow-up is a new live gate of L2 once the timeouts
  of R2 are deployed, and PR-32 measures the tokens a grouping needs and the
  reserve against a verified context.
- The probe of L2 reaches the trip through its own module: the command
  `travelbook/knowledge/management/commands/l2_probe.py` no longer imports
  `travelbook.trips.models` — `_corpus_of` takes the trip from
  `analysis.trip_of(trip_id)` (the trip reached through its analyses; None
  for a trip that has no analysis or does not exist), in the way
  `l1_overlay` already reaches it, and a trip without an analysis of L1 is
  refused before anything is asked or written with the sentence "--trip names
  a trip without an analysis of L1: give their photos their analyses first."
  (R5; the module map of spec/09 keeps the models of a module reachable
  through its own services only).

**The merge-gate round (2026-12-10).**

- The gate of the grouping (`l2_probe`) exits 0 only when the job's row
  reads `succeeded`, THIS process claimed and ran the job (`ran_here`), and
  the kept grouping's `model_call_ids` are this run's call rows — a row made
  by this job or after it, never an older one; otherwise it says which state
  the job ended in and exits 1 (M1).
- A kept answer of L2 that cannot be read again is not kept and the call is
  asked again (W4): a container that is not a mapping is empty, and the read
  of an entry catches `AttributeError` too — the guard PR-10 built for L3.
- A job queued again counts its waits anew: `waits = 0` where the job is
  queued for a new series (L1).
- The guard's "still with its worker" window is
  `max(RUNWARE_TEXT_TIMEOUT_SECONDS, RUNWARE_VISION_TIMEOUT_SECONDS) + 30`,
  read in ONE function (`gateway.budget.worker_window()`); the default
  window is 120 s, was the constant 90 (L8).

## ADR-0039 — The plan of the interview: its shape, its budget, and what stands around it (PR-10)

*Status: accepted (PR-10)*

**Context.** L3 plans the whole interview of a trip in one call: four-stage
funnels about the topics in force and about the memories the trip holds, the
one trip context under its reserved scope, and the two orders the interview
walks. Code has to prove of the answer everything that can be proven — the
stages, the guards, the references, the orders, the budget — without judging
what no code can judge (whether a question is grounded), and the plan has to
be written once, versioned, reusable while the trip is unchanged, and ready
for the interview (PR-11) to read. An independent review of the draft found
thirteen findings, among them that `max_initial_funnels` was never applied,
that the trip context cost no steps, and that an empty plan was accepted.

**Decision.**

1. The plan's shape is the answer's own: funnels with their four steps and
   their variants stored as the validated response gave them (options
   included, drafts inside their options), the trip context stored under
   `funnel:trip_context`, and every reference stored canonical
   (`core.refs.Ref.parse`) — one record, one spelling. Nothing of a plan is
   evidence: no claim, no memory, no request is written from it.
2. The orders are the model's. Every displayed funnel stands in exactly one
   of `active_order` and `backlog_order`; the trip context stands in
   neither; the code refuses a list that does not fit and never cuts one or
   reorders one. A plan that displays no funnel is refused (`empty_plan`):
   an interview that asks nothing is not planned.
3. The guards: exactly one default variant per stage, every other variant
   guarding on options of strictly earlier stages of the same funnel, two
   variants of one stage never on the same set (ambiguity is refused, no
   priority is picked), `next_stage` strictly forward or null.
4. The budget (spec/00, spec/01): four steps per funnel; the trip context
   costs the same four steps of the same global budget without standing in
   an order; and `max_initial_funnels` of the revision caps the displayed
   funnels that may be active — 8 by default — so the effective count is
   `min((remaining_steps - the trip context's four steps when the call
   plans it) // 4, max_initial_funnels)`, told to the model in the budget
   and refused with fixed codes (`too_many_funnels`, `budget_exceeded`)
   when the answer does not fit. The backlog is not capped.
5. The input manifest that identifies a plan is the grouping in force —
   each topic with its photos and objects —, the language and the scope,
   sorted, identifiers only. The identity stays as it is through a
   replacement: the memories are not identity — the interview records them
   at its own boundaries while the plan stands (by design, spec/01), and
   what takes a plan out of force is a memory the plan itself stands on — a
   funnel scoped to one, or a reference inside one of its drafts — going or
   being corrected, checked against the rows. Claims, heroes, requests and
   the budget are context. The steps spent and the heroes chosen so far are
   read from the job's payload when a replan names them (PR-11, an
   integration item), validated before anything is sent, default zero and
   none. Why a column, and not a status: the rows of a plan are written
   once (item 8) and a status is never changed, so "out of force" cannot be
   written on the row that stands — it is read (`stale_cause`: the cap of
   the revision in force, the memories it stands on) — and the plan that
   takes its place is a new row with the next replacement number. What "in
   force" means now: the accepted plan of the trip's identity — the
   grouping, the scope and the language, under the versions in force — with
   the highest replacement number, whose staleness causes are all clear
   (`find_accepted` orders by it; every reader asks `stale_cause`).
6. Writing a plan takes the row of the trip
   (`trips.services.revision_in_force`) and then one advisory lock
   (`travelbook:l3-plan:<trip>`); the paid call is made outside both. Under
   the lock, the
   accepted plan for the input and versions in force is looked for before
   the answer is read: a job delivered twice finds the plan and stores
   nothing — a refused late answer raises nothing and leaves no failure
   over a plan that stands. A plan that is found is kept only when it is in
   force: one that is out of force is REPLACED, never reused — the run goes
   on to the call and writes the next replacement of the identity under the
   writer's lock, naming the plan it took the place of (`supersedes`), and
   the old row stays as it was written. The barriers of L1 and L2 pass
   first, or 409.
7. A plan is versioned by the SHA-256 of the system prompt and a config
   version that hashes the contract, the catalog, the offered types, the
   model, the rules version (a constant, `RULES_VERSION`, bumped with every
   change of a rule the host proves or tells the model) and the hash of the
   three cached documents the context carries. The cached documents are
   deep-copied into every message, so one call of a worker cannot edit the
   next one's context.
8. The rows of a plan — plan, funnel, stage, question variant — are
   written once: the model refuses, and the database refuses again
   (`interview/migrations/0002_plan_tables_written_once`, whose function
   `travelbook_plan_written_once` sets its own search path; migration
   `0004_plan_replacement` does not extend the trigger — the rows stay
   written once — it adds the replacement column beside it and widens the
   accepted uniqueness to five fields; the tables come
   from `0001_plan_funnels`, and the compaction record of item 9 from
   `0003_plan_compaction`). Nothing of a stored plan is edited; a new plan
   supersedes.
9. The size of one call, and what is sent (the review's finding, decided by
   the Lead): **one call stays**; the per-topic generation that spec/03
   names is not built in this MVP. What is built instead: the measure of
   one call's input is its UTF-8 byte length plus a framing computed from
   the real system message — the two prompt files, 3,911 bytes — plus an
   allowance of 8,192 bytes for the problem list of the one repair; and the
   budget is the setting `L3_INPUT_BYTES`, 300,000 bytes by default,
   validated as a positive integer at start-up. A data message over the
   budget is compacted, deterministically, rung by rung, in this order:
   first, of each photo, the observations and the object labels are reduced
   (the first item of each, each cut to its beginning — 1 of them, to 80
   and 64 characters); then the descriptions are cut to a beginning (200
   characters); then — the last rung, before a refusal — the topics' titles
   and summaries and the photo identifiers only: no photo texts, no
   observations, no objects. The rung measures are placeholders chosen for
   the shapes at hand, not measured optima. Never rewritten: the topics and
   their summaries, the memories, the trip context, what the host offers
   and enforces, and every identifier — the items a rung does not keep
   leave whole, and what a call was not sent it may not cite (`shown` is
   what was sent). The first two rungs keep each photo a floor of text
   (`PHOTO_TEXT_FLOOR`, 48 characters), so the plan is never made blind.
   A message that even the last rung leaves over the budget is refused with
   422 `invalid_input`, naming the size against the budget, before anything
   is sent and before anything is paid; how far the rungs went and the
   three sizes are kept with the plan (spec/07: nothing is silently
   truncated). Measured with a corpus shaped like production — the
   42-character references, one collection (V01) asked for per analysed
   photo, forty claims of a replan, the topics overlapping at 1.4
   memberships per photo, the longest texts (`tests/test_l3_scale.py`,
   printed and pinned) — 1,686,274 bytes whole, 1,322,114 after the first
   rung, 79,035 at the last, which alone fits the default budget: the
   second rung, 314,114, is over it. What identical request blocks may be
   sent once as a type with its references: not built — the runtime prompt
   of L3 names its input ("topics/objects/descriptions, known claims,
   capability summary …") without describing the list of what the trip has
   asked for already — deduplicating it would change the serialized input
   that the baseline evaluation keeps — and nothing needs it: the pinned
   sizes leave the room. The limitation is stated: one call, nothing split, the
   compaction is text and whole items; for the person a refusal means the
   trip holds more than one call of L3 can plan, and it waits in
   `planning_interview` until the operator acts — the one real knob is the
   setting `L3_INPUT_BYTES`; the one repair is handed at most twenty
   problems (`MAX_REPAIR_PROBLEMS` in `interview.l3_job`), and the failure
   keeps at most twenty as it did; the budget, the framing
   and the rung measures are re-tuned at integration, when the real token
   bound of the model is known from the gateway (spec/07, whose units are
   estimated tokens, not bytes — the reconciliation is the integration's),
   and until then the bound is what the tests pin.
10. The seam for PR-11: `planning.funnels_of(plan)` maps the two orders to
    the funnel rows they name (and refuses an order naming a funnel the
    plan does not hold); `planning.variant_for(funnel, stage, chosen)`
    answers 409 `no_such_stage` for a stage the funnel does not hold
    instead of a bare error; `planning.barrier` and `planning.overview`
    read the revision in force from the database first, so a caller's
    stale trip instance cannot read another revision's limits.
11. The layout is the agreed one (the architecture review): the plan of the
    interview belongs to the `interview` app. `interview.l3`,
    `interview.planning` and `interview.l3_job` are the three modules; the
    rows are `interview_plan`, `interview_funnel`, `interview_stage` and
    `interview_questionvariant` — the model of a question variant is
    `QuestionVariant` — under the app's migrations `0001_plan_funnels`,
    `0002_plan_tables_written_once` (the written-once function of this app,
    with its own search path), `0003_plan_compaction` (the compaction
    record of item 9) and `0004_plan_replacement` (the replacement column
    and the five-field accepted uniqueness of item 5). The records of what L1 and L2 made, and of
    claims and memories, stay in `knowledge`, and the plan reads them only
    through `knowledge.services` (the module map: `knowledge` never imports
    `interview`). The handler of the operation `l3` is registered by
    `interview.apps` when the runner of PR-05 and the gateway of PR-06 are
    integrated. The authority of the phase move
    `planning_interview -> interviewing` is
    `interview.services.planning.complete`: it runs inside the transaction
    that wrote the plan, and a trip that is not waiting for its plan stays
    where it is. The steps of a funnel may come in any order in the answer:
    they are stored keyed by their stage number, and the records of a stage
    carry their number, so the order of the output is never a fact the plan
    depends on. The abstract bases `Stamped` and `_AppendOnly` are copied
    into `interview.models` rather than imported across apps; they are
    lifted to `core` only if a third app needs them.
12. The subject of a claim draft lies in the scope of its funnel, and a
    variant that shows photos drafts nothing: one rule judges the subject on
    both sides — `interview.planning.subject_in_scope`, which the
    validation of a plan calls here and the session of PR-11 calls when it
    stores a chosen answer. For a topic funnel the subject is the topic
    itself, a member photo of it, an object that lies in a member photo, or
    an observation made on a member photo; for a memory funnel, the memory
    itself, a topic it stands on, the photos it stands on, and the objects
    and the observations on those photos; the reserved trip scope, another
    topic and a memory outside the funnel are outside. What the trip-scope
    funnel of the trip context drafts is the session's rule to govern. N11
    of the handoff ("attach claimed favorite to hero selection") is
    refused at both drafts: an option of a `photo` variant carries no
    claim draft and no request draft — the choice there is the photo.

13. The job pays the model once per prompt, and only while its revision
    holds (the fourth round of PR-10). The answer of a call is kept with
    the job the moment it is paid — the runner's own checkpoint
    (`jobs.services.checkpoint`), under `l3_answers` on `job.result`,
    keyed by the hash of the exact prompt under the versions — and
    read before any call: a delivery that lost the commit after it paid
    asks nothing again, one prompt of one job is paid for once (as L1 and
    L2 keep their own). The revision in force is read before every
    attempt, the repair included (`still_held`), so a trip edited while
    a refused attempt was on its way pays for no repair; and a refusal
    the gateway pauses or waits on keeps no failure row — a wait or a
    refusal of the budget paid nothing the job could use;
    `result_accepted` means a call of this job was paid for and accepted
    already: the gateway refuses the second payment, the job pauses for a
    person and keeps no failure row; the answer is used only from the
    checkpoint, where the attempt that paid it wrote it.

**Consequences.** The interview starts only from a plan that fits the
budget its revision keeps, and every later change of the photos, of the
grouping, of the memories it stands on or of the versions takes it out of
force without a row being changed (item 5); the next delivery of the same
identity REPLACES it (item 6) — a new row, the next replacement number,
naming the plan it took the place of, never a reuse. A refusal of the model names its path and code and is
kept for the trip; the empty answer is refused twice (the one repair) and
nothing is stored. `variant_for` cannot be sent to a stage that does not
exist, and the orders of a plan are read as rows by one helper. The size
of one call at the top of the range is measured, bounded in a test, and
compact by rungs: an ordinary trip is sent whole, a trip at the top of the
range is sent within the budget of one call, and a trip that no rung
brings within it is refused before the call, with nothing paid. The rules
version makes a change of a host rule a new configuration, so plans made
under the old rules are planned again rather than half-checked.

**The final move (2026-12-10).**

- N1's proof: the guard of the answers container at `l3_job.py:323-324`
  (the numbers of the head that merges) is proved by the sibling of the twin,
  `tests/test_l3_job.py::test_an_answers_container_that_is_a_list_is_treated_as_empty`,
  which damages the job's `result` into an `l3_answers` that is a list
  that is not empty — an empty one would be absorbed by the read's own
  `or {}` at `:322` before the guard is reached. RED first with the guard
  deleted (the second run FAILED with an `AttributeError`, the job was
  FAILED), green with it (SUCCEEDED, two asks).
- L5's exact sentence: `result_accepted` means a call of this job was
  paid for and accepted already: the gateway refuses the second payment,
  the job pauses for a person and keeps no failure row; the answer is
  used only from the checkpoint, where the attempt that paid it wrote it.
- The live truth: L3's contract is NOT verified live: no live gate of L3
  has run; the module is tested offline against the contracts of PR-03
  and stand-ins for the gateway; two tests write their own asset rows,
  and the tests without stand-ins drive the real runner (PR-05) and the
  real completer over a scripted transport.

## ADR-0040 — PR-11: the interview session, what is shown and what an answer makes

*Status: accepted (PR-11)*

**Context.** After the plan of L3 is in force (PR-10), the person answers
questions one at a time. A page is reloaded, two tabs may be open, a command
may be sent again after a lost connection, the plan may be replaced while a
question waits, and the person may stop and come back. Every prompt shown is
a step of a bounded budget and what a person states becomes evidence: neither
may be charged or made twice, and nothing is charged or made for a question
left unanswered. PR-12 writes the pages against the service contract in
parallel; L4 and the adaptive branches come later.

**Decision.**

1. The rows. `interview.Session` is one per trip and the one record here that
   changes: `status` (open, stopped, finished), the plan it runs on, the
   position in the active order, the funnel and stage in progress, and the
   counters of the budget -- the ledger of spec/02 (`steps_reserved`,
   `steps_displayed`, `funnels_started`, `branches_started`, `branch_depth`,
   `extra_steps_started`, `clarifications_started`). It changes only under
   the row lock of the trip (ADR-0032, item 8), so two requests to one trip
   take turns. `interview.Interaction` is one displayed prompt: exactly what
   was shown (`shown`, `shown_at`), its digest and the `question_version` an
   answer must name, the answer it followed (`after`), and `pending`.
   `interview.Answer` is what the person answered, written once (the trigger
   of the evidence store, ADR-0032 item 6; the model and its query set refuse
   as well): `kind` (question or story), `status`, `option_ids`, `hero_ref`,
   `text`, the topic and memory a story names, and `idempotency_key` with
   `request_hash` -- the row is the receipt of its command. Triggers of the
   database repeat the rules of the models: nothing of what was shown changes
   (migration `0001`), and `answered_at` is written once, as the prompt stops
   waiting (`0003`).
2. The six functions of the contract and their codes. `interaction(trip)`,
   `answer(...)`, `story(...)`, `stop(...)`, `resume(...)`, `state(trip)` are
   the surface `__all__` names; `admits` and `start_funnel` are public as
   well -- the counters of the budget and the start of a funnel, asked by the
   walk here and by a branch of PR-14. Every refusal is an
   `ApiError` that is not retryable: 400 `invalid` for a member of the wrong
   type or a key that is not a key; 409 `stopped`, 409 `conflict` (a stale
   `expected_revision`, or a key sent again with another body), 409
   `stale_interaction` (another interaction or version than the current one,
   a finished interview, or another plan under way), 422 `invalid_input` (a
   choice the prompt does not offer), 422 `invalid_contract` (a draft the
   plan wrote cannot be stored). `answer` returns `{answer_id, next,
   job_state}` -- `job_state` is None until PR-13 --, `story` returns
   `{answer_id}`, and `stop`, `resume` and `state` return the state document.
   A command sent again under its key with the same body is answered with its
   first result and stores nothing twice.
3. Nothing is shown before the plan is in force: the barriers are 409s.
   `interaction` and `answer` raise the barriers of L1 (`analysis_incomplete`),
   L2 (`not_grouped`, `grouping_stale`) and the plan (`not_planned`,
   `plan_stale`) as 409, not retryable. `state` reads only and raises no
   barrier. Ruling of the Lead, binding: `interaction` keeps raising these
   409s -- PR-12's page turns them into a waiting screen at integration.
4. The five ways of not answering -- `skip`, `unknown`, `declined`,
   `not_tried`, `not_applicable`, sent on their own (anything sent with one
   is 422 `invalid_input`) -- are stored as their status on the answer and
   make no claim, no request and no evidence row. An option that states
   nothing keeps its id in `option_ids`, stands alone in a multiple choice
   (two of them chosen together are 422 `invalid_input`), and keeps its own
   status, not `answered`: `unknown` of L3 is stored `unknown`, and `none` is
   stored `none` -- a status of its own in `ANSWER_STATUSES`, as `not_tried`
   was added by ADR-0015.
5. Stop and resume. A stop is written before anything else is answered or
   shown: after it, `interaction` shows nothing and `answer` is 409
   `stopped` -- a command sent again under its key included, for the stop is
   checked before the receipt, and neither the receipt nor the `next` of the
   prompt that waits leaves after a stop. A stop that comes again changes
   nothing; a finished interview is not stopped. A prompt that waits stays
   pending through a stop and is
   answered after the resume. `resume` is the only thing that opens a stopped
   interview again; it is 409 for a finished interview -- the specification
   says a finished interview is not resumable; the stand-in of PR-12 allowed
   it, and its test is corrected at integration -- and 409 with
   `{"reason": "not_allowed_now"}` when no plan of the trip is in force. A
   story is kept while stopped and resumes nothing.
6. A re-plan. When another plan has taken the place of the one the session
   runs on, the session follows the new plan at the next display: what was
   reserved and not shown is released, the funnels of this plan start from
   the first, the prompt that waited is stale for good (it stops waiting and
   was never answered), and everything that was answered stays. Displayed
   steps are not refunded: `steps_displayed` counts every prompt shown, once,
   and never gives one back.
7. Effects only for the answer chosen. Only the drafts of the option the
   person chose are made, through `knowledge.services`, with the answer as
   their source and its original as the text quoted; the placeholders
   `claim:option<N>` of a request draft become the claims made from the
   drafts of the same option. Every scope is checked before anything is
   written; a draft scoped outside its funnel, or one `knowledge.services`
   refuses, refuses the answer as a whole -- 422 `invalid_contract` naming
   the option and its problems, and the transaction of the answer stores
   nothing, not even what an earlier draft of the same option had already
   made. A photo chosen is the hero of what the funnel is about, kept on the
   answer alone: not a favorite, and it makes no claim.
8. The evidence text of a structured choice is the labels of the options
   chosen, as they were shown, joined by line breaks (`Answer.original`);
   `Answer.kind` tells it from the person's own words. PR-13 must read
   `kind` when it quotes an answer.
9. The budget hold. A funnel reserves its four steps (`steps_reserved`) in
   the same transaction that displays its first prompt; a display charges one
   step (`steps_displayed`); a stage the plan passes over is charged nothing
   and its step is released; the interview ends when nothing is left to show
   or the budget admits no next funnel (`admits`, asked under the lock, so
   two funnels started at once cannot pass the cap together). Nothing is
   reserved for a story, and a story counts as no question.
10. `answered_at` is when the answer was written, on the prompt, once, saved
    together with `pending`; a prompt that went stale, and one that waits
    still, keep it empty. The answer itself carries `created_at`; no row
    needed a backfill.
11. Not here. What L4 makes of an answer -- the job behind `job_state`, the
    dispatch after a story, corrections of an answer -- is PR-13. The
    adaptive counters (`branches_started`, `branch_depth`,
    `extra_steps_started`, `clarifications_started`) are checked in `admits`,
    and nothing raises them yet: raising them is PR-14.
12. For PR-12 at integration: the barrier 409s of item 3 would reach its
    page as a 500 today and become a waiting screen there; its stub
    `travelbook/interview/services.py` is replaced by this file at the
    merge; its tests that stand on the stand-in are corrected at integration
    (item 5: a finished interview is not resumable).
13. The fix after the first independent review (2026-12-08), on the rulings
    of the Lead, binding:
    -- One text rule for the words a person gives, the answer to a cue and a
    story alike: no longer than `max_story_chars` of the revision, no
    surrogate, no control character but the line break, the tab and the
    return, and no format character (zero-width, bidi controls, the soft
    hyphen); a text of format characters alone is empty. 422
    `invalid_input` naming `text`, and nothing is stored.
    -- A question version is the first 53 bits of the digest of what was
    shown: a JavaScript number carries it whole.
    -- The idempotency key is the one of the whole project, read from
    `trips.rules` (128 characters): the interview keeps no second constant.
    `expected_revision=""` names no revision, the way the trips service
    reads it. A command sent again is answered with its first result,
    marked `"replayed": True`; the API of PR-12 sets the
    `Idempotency-Key-Replayed` header from that member, as the trips API
    does.
    -- A prompt that waits is served under the revision in force: what was
    shown stays frozen, the `revision` the document carries is the one now
    in force, and an answer with it is taken. No prompt becomes unanswerable
    because the trip moved to a new revision and kept its plan.
    -- The scope rule covers the subject of a draft as well: a claim or a
    request of a topic funnel is never about the reserved trip scope, about
    another topic or about a memory outside the funnel. The subject of a
    request draft that leans on a claim of the same option stands for that
    claim and is read when the claims are made. The references are compared
    as references, not as strings: another spelling of the same UUID is the
    same scope.
    -- The explicitly marked context-only frame keeps its own stage word and
    carries `context_only` next to the photos. A photo chosen there -- or on
    any stage that asks something -- is a context reference on the answer
    (`Answer.context_ref`), never `hero_ref`, and makes nothing.
    -- The stages a funnel passes over before its first prompt are charged
    nothing from the reservation on, and `remaining` counts what can still
    be shown.
    -- The cap of initial funnels of the revision: the walk answers the cap
    the way it answers the steps cap -- the interview finishes, with
    everything it answered --, and `start_funnel` refuses a start past the
    cap with a readable 422 `invalid_contract` (`{"reason": "funnel_limit"}`),
    the way a branch of PR-14 starts a funnel. The validation of L3 (PR-10)
    accepts no plan with more active funnels than the cap: true on this
    head, `interview/l3.py` adds a `too_many_funnels` problem for an active
    order past the budget's funnels, and `planning._over_the_cap` takes a
    plan made under a richer revision out of force -- so the walk's own cap
    is reached only when funnels beyond the plan's own count are started, a
    branch of PR-14 (proved on rows written by hand, item 17). (The clause
    this replaces -- "the validation of L3 counts steps only; that is
    PR-10's change, not here" -- was true when the item was written; the
    fix round after the integration review corrected it, item 17.)
14. Not here, and owed by the integration: the rows of a plan -- its
    variants, its stages, its funnels -- are not write-once yet (migration
    `0005` of knowledge covers the plan row alone); they become write-once
    by the trigger PR-10 gives them. `resume` checked neither the phase of
    the trip nor the budget a resume would need: the budget is checked as of
    item 15, and the phase is checked at the rebase against
    `trips.move_phase` of `main`, the interview's phase moves being an
    integration item of the PR-05 runner.
    The one-record idempotency of the project (a stored response answered
    again, `docs/architecture-review.md`) is not built here: the receipt
    lives on the `Answer` row and the response is re-derived -- the one
    record is an integration item.
15. The fix after the second independent review (2026-12-08), on the
    rulings of the Lead, binding:
    -- The scope rule admits what lies inside the funnel: a topic takes
    itself, its member photos, the objects that lie in them and the
    observations made on them, and the memories that are about it; a memory
    takes itself, the photos it stands on with the objects and observations
    on them, and the topics it is about. Never the whole trip, another topic
    or another memory. The refusal names what was wrong -- the whole trip,
    another topic, another memory -- and never says "the whole trip" for
    another cause.
    -- A variant that shows photos offers photos alone (N11): the plan may
    carry options there (the refusal of the plan itself is PR-10's, queued
    for its round), and an answer that names one is 422 `invalid_contract`
    with nothing stored and no evidence row.
    -- One kind in one answer at the API too: options, a photo and words are
    one at a time, as spec/02 writes the answer; the second kind given is
    named, in this order. `status` stays exclusive as it was.
    -- A replay hands back its `next` served under the revision in force
    while the prompt still waits where the plan is in force, as
    `interaction` serves it; one answered, or waiting under another plan, is
    handed back as it was shown. The receipt of a replay is answered without
    the trip's lock -- its result is stored already and cannot change; the
    comment at the path says so.
    -- `funnels_started` counts the funnels of the plan in force: a new plan
    resets it (`_follow`), the budget of steps stays what bounds the whole
    interview, and one function (`_funnel_cap_reached`) decides the cap for
    `admits`, for the walk and for `start_funnel`. The test of the cap walks
    a real plan that holds more funnels than the budget of the revision
    keeps; it forges no counter.
    -- The database keeps one photo in one answer: `hero_ref` and
    `context_ref` are not both set (migration `0007`), and neither is set on
    a story or on a way of not answering -- `interview_answer_shape` checks
    `context_ref=""` where it checks `hero_ref=""`. `resume` refuses,
    changing nothing, an interview whose walk has nothing left to show: the
    prompt that waited is stale for good, or the position, the cap of
    funnels or the budget of the revision leaves nothing. The check reads
    the session as the walk would find it after following the plan in force;
    a resume of an interview that is finished is refused as not stopped.
    -- The `Session` row is protected by the lock of the trip's row and the
    revision check alone, on purpose: it is the one record here that
    changes, every change is made inside the transaction that holds that
    lock, so two requests take turns and the second finds what the first
    wrote (ADR-0032 item 8), and every value it takes is checked by its own
    constraints. A trigger like the answers' would be one more place to keep
    in step with the services for a row whose every writer is in this
    module; the phase check of a resume stays the integration item of item
    14.
    -- Migration `0005` (the key column of an answer, 200 -> 128) needs no
    data migration, and is safe because no stored key is longer than 128:
    the ids stored on this branch are short, and a digest is hex of a fixed
    length.
    -- `start_funnel` answers two ways, and the caller reads both here:
    None when the steps of the budget do not admit the funnel -- the caller
    ends the interview with what it has --, and 422 `invalid_contract`
    `{"reason": "funnel_limit"}` when the cap of initial funnels is reached.
16. The integration onto PR-10's final head (2026-12-09), on the reviewer's
    list for the rebase, binding:
    -- The planner's home is the `interview` app: `interview.l3`,
    `interview.planning` and `interview.l3_job` are PR-10's, and the copies
    the lane carried in `knowledge` are gone. The session imports the
    planner where it lives, and `interview.services.planning.complete` is
    how the state machine names the phase move of the plan. The map of the
    modules keeps `gateway` and `jobs` reachable for the app -- the plan's
    modules are the job --, and the session modules (`services`, `models`,
    `refs`, `rules`) reach neither gateway nor runner (the test of this
    record holds that on the four of them).
    -- The migrations of this record are renumbered: what items 1-14 name
    `0001`-`0007` is `0005`-`0011` since the integration, after PR-10's
    `0001_plan_funnels` ... `0004_plan_replacement`. `0005_initial` and
    `0007_prompt_answered_at` depend on `("interview",
    "0004_plan_replacement")`; the trigger of the answers names the function
    of `knowledge.0002_evidence_written_once` and says so in an explicit
    dependency. The session's rows reference the plan's rows in the app --
    `interview.plan`, `interview.funnel`, `interview.stage`,
    `interview.questionvariant` --, the one model of a variant having been
    `QuestionVariant` all along. The plan's tables are write-once in the
    base (migration `0002_plan_tables_written_once`): the debt of item 14
    is settled there, and the models of the app live in one module --
    `Stamped` under every record, one `_AppendOnly` under the plan's rows
    and the answers alike. The numbers of the records written before the
    integration are left as they were written: item 15's migration `0007`
    (the one-photo constraint) and its migration `0005` (the key column),
    sections 4-5 of `docs/evidence/pr-11/README.md` and the PR-11 rows of
    `PROGRESS.md` before the integration name the pre-integration
    numbering -- each is true for the tree it was written on, and since the
    integration the interview's own migrations are `0005`-`0011`.
    -- The scope rule is one rule on both sides: the session applies
    `planning.subject_in_scope` (a revision number) instead of a rule of
    its own; the trip-context funnel keeps its own rule, and a memory
    funnel's photos include the member photos of the topics it stands on.
    The scope and the subject of a claim draft are judged when the plan is
    validated (PR-10) and again at the choice of a person: the rows the
    session's own gate judges are rows no validation would write (the tests
    write them by hand), and a record a draft names that leaves force takes
    the grouping or the plan out of force first -- the interview is refused
    at the barrier (`grouping_stale`, or `plan_stale` with the cause named)
    and nothing is stored.
    -- `PlanningBlocked` carries a cause, and the session passes it on: a
    plan out of force by the cap of the revision or by a memory gone is
    `plan_stale` with `cause` `cap` or `memory` at the screen, not
    retryable. A plan replaced under the same identity -- the grouping did
    not change -- takes the session over: the prompt that waited is stale
    for good, the session follows the replacement from its first funnel,
    the write of the replacement is not a reuse (`reused` False), and
    fewer than four steps of the budget left starts no funnel of it -- the
    interview finishes with everything that was answered.
    -- Left open, and owed past this integration: the phase check of a
    resume (item 14) -- the plan-in-force requirement refuses a resume
    before any plan stands, and the explicit check against the phase of the
    trip is PR-12's entry points to bind; the one-record idempotency of the
    project (item 14) stays an integration item of the runner.
17. The fix after the integration review (2026-12-09), on the rulings of
    the Lead, binding. The review found no behavioural defect; what it
    asked for are proofs that prove, records true for the head, and two
    refusals that were not named:
    -- The barrier refuses the answer as it refuses the display, and the
    proofs say so: at the plan that stood on a memory gone, `answer` on the
    prompt that waits is refused `plan_stale` with the cause named, nothing
    is stored, and the prompt still waits, unanswered; the same at each of
    the three barriers of a photo added under way (the analysis of L1, the
    grouping of L2, the plan). A refusal's counts are compared with what
    stood before it, not with themselves.
    -- The walk's own cap of funnels is proved on rows written by hand: a
    plan whose next funnel would pass the cap starts no funnel -- the
    interview ends with everything the funnels before it showed, and
    nothing is reserved or displayed of the one past the cap. Such a plan
    cannot stand (`apply` refuses it, the barrier takes it out of force),
    so the branch is reached on this head only when funnels beyond the
    plan's own count are started -- a branch of PR-14; the test drives the
    walk as the services drive it and says so.
    -- `resume_allowed` is the very room test `resume` refuses by: one
    function (`_resumable`) answers it for both, so the state never offers
    a resume the walk would refuse with 409 -- the budget that leaves the
    next funnel no room refuses it before a button promises it.
    -- A funnel beside the active order -- the way a branch of PR-14 starts
    one -- is 409 `funnel_not_active`, naming the funnel, where a bare
    `ValueError` was raised; the place of the funnel is asked before the
    session changes at all, and the session row is saved only with the
    display -- a refused start reserves nothing in the database. The key one
    past the cap is
    129 characters (the cap of the project is 128; the test carried a key
    of 201 from the longer cap before the integration). Both photos in one
    answer are refused by the `interview_answer_one_photo` constraint
    itself, on insertion -- an update of a stored answer is refused by the
    written-once trigger first, and no longer passes for the constraint's
    proof.
    -- A refusal of a draft says where and why: the memory funnel's output
    refusal asserts the path and the "lies outside the scope" of its
    message; a hand-written memory funnel with a chip about another memory
    refuses the answer at the session, the cause in the message; and the
    wrapper that turns a `knowledge.services` refusal into 422
    `invalid_contract` naming the option is reached by a test -- a rating
    whose number is not the value of the claim of the same option.
    -- Migration `0005_initial` carries no `initial = True`: it is the
    app's fifth migration, and under `--fake-initial` its constraints and
    triggers would be skipped. Only the app's first migration is initial.
    -- Recorded, no code: "fewer than four steps left gives no replan" is
    built as "the replacement starts no funnel", so a replan of such a walk
    would be paid for and start nothing -- the integration item of PR-14
    (the PR that enqueues replans), with a test that the gateway stand-in
    is not called (item 16).
    -- Records true for this head: item 13's stale clause is corrected in
    place; item 15's migration numbers and the sections of the evidence
    README before the integration carry the pre-integration numbering (the
    note stands in item 16); the lane's `tests/test_l3_*.py` are EIGHT --
    `test_l3_scale.py` was in neither command of the integration, and ran
    on this head (14 passed).
    Left open: the replan payment of PR-14 above; the phase check of a
    resume and the one-record idempotency (item 16).
18. The lows round (2026-12-10), on the rulings of the Lead after the fourth
    review (which found the code and the ten rulings of item 17 good), one
    commit per ruling, binding:
    -- A start that is refused is named before the session changes at all:
    `start_funnel` asks for the funnel's place (`_place`) before the first
    mutation of the session, and its docstring names the 409
    `funnel_not_active`. A caller that catches the refusal and saves the
    session it holds -- the way a caller of PR-14 might -- reserves nothing
    in the database: a test saves exactly such a caller's session and the
    row comes out exactly as it was (proved red first: the reservation the
    start had made in memory persisted through the save). The wording of the
    test and of the clause of item 17 says what is true -- the session is
    saved only with the display, so a refused start reserves nothing; the
    clause said the reservation went with the transaction.
    -- The proofs of the resume refusals pin their premise: the plan in
    force is asserted where "no plan in force" refuses the same way "no
    room" does, and the budget-spent resume keeps its budget at five steps,
    where the plan holds its one funnel and the refusal is the room test's
    -- with the cap at two the plan was out of force by the cap (proved red
    first), and the docstring said the walk's own answer refused.
    -- The both-photos refusal is matched by the name of the constraint
    (`interview_answer_one_photo`): no other refusal of the database passes
    for it.
    -- The test of the walk's own cap says what its plan is -- the trip's
    only plan, written by hand, not a replacement -- and asserts
    `stale_cause` "cap" before the walk: the premise the hand-driven walk
    bypasses, pinned.
    -- An explicit `initial = True` is guarded by a test that reads the
    migration files (`makemigrations --check` does not read `initial`): the
    mark appears only where no dependency names the migration's own app,
    so `--fake-initial` cannot skip what a dependency follows. What a file
    alone cannot name -- a dependency put together at run time -- the test
    does not see, as the architecture test says of its own blind spots.
    -- The records: the replan item is pointed at its record (item 17, not
    16) in the evidence README, and named in `docs/dependencies.md` in the
    Integrate column of PR-14 -- the row said none.
    Recorded, no code: the ninth commit of item 17's round, `be6c189` -- the
    imports of `tests/test_interview_session.py` in the shape ruff keeps --
    was written after that round's records; the battery of the rulings ran
    again on the final head (section 9 of the evidence README).
    Left open: what item 17 left open -- the replan payment of PR-14, the
    phase check of a resume and the one-record idempotency (item 16).
19. The final move (2026-12-10), on the merged head `de98b42f` — PR-11's own
    code and tests stand on PR-10's head `1523004a` by the Lead's merge
    (the conflicts in `travelbook/interview/apps.py`, `tests/l3.py` and
    `tests/test_architecture.py` resolved by hand), and then on main
    `87b76d8c`, the squash of PR-10 (`3b46ab63`) — recorded, no code: the
    rulings of item 18 hold on the moved head unchanged, each verified with
    its test green; L1's order (the place of the funnel is asked before the
    session changes) and L8's pin (an explicit `initial = True` only where no
    dependency names its own app, read from the migration files) were proved
    red first again on this head under the named mutations, restored
    byte-for-byte. The move's check of the eight files ran 199 passed, exit 0,
    before anything was considered changed; the final proof of the round —
    the eight files of PR-11 plus the shared ones, one command — 567 passed,
    exit 0. Live truth: the interview session makes no model call — everything
    here is offline, against the plans the tests write; nothing of PR-11 needs
    a live gate.
    The last review (2026-12-10, on `55fb5cd0`) closed every ruling and found
    nothing high or medium. Its lows: the guard of `initial` reads the mark as
    the executor does — everything but `None` and `False`, so `initial = 1` is
    seen (`5f27a7a3`; proved red under that mark, and passed by the old read);
    the records are trued to the head that merges. Ruled a known low, no code
    here: a stop and a resume carry no order between them — a stop moves no
    revision, so `expected_revision` cannot tell a resume sent before it and
    delivered after it from one sent after, and such a resume reopens the
    interview. Nothing is lost and nothing is paid by it: the session makes no
    model call. The order between the two commands is PR-30's to give
    (reliability hardening), or an earlier PR's that sends both from one page.

**Consequences.** The six functions are the whole surface PR-12 calls; the
pages stay free of the interview's rules. Duplicate clicks and reloads charge
nothing twice: a prompt is displayed once and a command stores once. The
triggers are specific to PostgreSQL, the database of the project. The tests
walk real photos through the real jobs of L1 and L2 and a plan of L3 against
stand-ins of the gateway; no model is called, and nothing in the module calls
one -- the scheduled boundary of L4 arrives with PR-13.

## ADR-0041 — The interview is one page: one template, a redirect after every change, the nonce as the key

*Status: accepted (PR-12; written against the session contract of PR-11, integrated with it)*

**Context.** The interview web interface (PR-12) shows one question at a
time, with skip, stop, resume and the voluntary story, in the two languages
the trips have, against a session that is another pull request's module
(``travelbook.interview.services``). The screen has four states — a question,
stopped, finished, and nothing to answer now — and every command can be
refused, sent twice, or sent from a screen the trip has left behind.

**Decision.**

1. One template for all four states (`web/interview/page.html`), with a
   partial each for the question, the story, the notices and the progress.
   What is shown is the session's word alone: the page adds, reorders and
   rewrites no option, photo or label, and the photo chosen is sent by the
   reference the plan gave it. What the session adds to its answers stays
   with the session: page and endpoint hand out the contract's members alone
   (`travelbook.interview.shape` holds the one list both read).
2. Every state change is a POST with the CSRF token and ends in a redirect
   back to the screen (post-redirect-get), so a reload answers nothing
   twice. The hidden `nonce` of a form — a fresh `secrets.token_hex(16)` per
   form per rendering — is the idempotency key of its command; `stop` and
   `resume` take no key in the contract, and one that comes again finds the
   interview stopped, or running, and changes nothing.
3. What a form refuses itself is the length of a text — measured on the
   words as they are sent, line breaks as LF and no invisible character, so
   a text at the limit once they are put right is never refused for
   characters that were not kept — against the revision
   (`trips.limits_of(trip).max_story_chars`, the same snapshot the session
   checks, on both text fields, with a bilingual hint): answered once,
   directly, with the words still in their field and the refusal said on
   the field. What else a command can do wrong is the session's refusal,
   said in the page's words — an answer of two kinds, one with nothing in
   it, a key that is not a key, an option the plan cannot store (the
   sentence of `invalid`). The same direct render keeps the words of a
   refused answer (the refusal's status) and a refused story — one the
   session refuses as too long is said on the field with the limit; words
   for a question that is gone, or that asks for no text, are shown once to
   be copied, never dropped (ADR-0030). Invisible formatting
   characters — Unicode category `Cf`, a soft hyphen, a zero-width space —
   a person can neither see nor remove: the page takes them out before
   anything is sent, stores the words as they look, and says so once — on
   a stored answer and on a refused one; a text that is nothing but them
   is an empty answer. The page holds that
   character set locally: the shared `unstorable()` of `core.text` keeps
   characters the session refuses (a soft hyphen, a zero-width space), and
   one rule for the two is owed. A replayed
   command is answered with the first result and named by the header
   `Idempotency-Key-Replayed`, as the trips API names one.
4. The barriers of the session — a read answered with any 4xx that is not
   the caller's fault (the five codes of a plan not ready or gone stale, the
   session's 429, anything else of the kind) — are the waiting screen: each
   code its own truthful sentence, what happened and what the person can do
   (the analysis and the grouping take time and run on their own — the
   interview is opened again later; the plan is being made, or made anew
   after the photos changed; the 429 says to wait a moment), in both
   languages, with a link to the trip and a plain check again, and no form
   of the interview. That screen is answered 409, with no line in the log:
   the session's answer is the truth, and a 4xx is not a server fault. A
   401, 403 or 404 is the 404 page; a 5xx is raised, for the 500 and its
   line.
5. The language of the trip is the language of the page, without a
   catalogue: every label is written where it is used, in Russian and in
   English, and one partial (`_t.html`) picks by the language of the trip.
   This is PR-12's decision, recorded here because ADR-0030 left it to the
   owner: the catalogue and its tests come with the pull request that takes
   it, if the owner decides for one.
6. What the session decides stays with the session: which question is
   current, what it offers, what is stale, what is stopped, whether the
   interview may be resumed, and what its commands refuse (400 a malformed
   member, 409, 422). The page reads `interaction` once per screen and
   `state` only when nothing is shown; it checks the shape of what a browser
   sent (one kind of answer, short ids, a key per rendering) and never the
   rights of a choice.

**Consequences.** A screen is never a 500 because the session had nothing
to show: the worst a barrier can do is say why there is no question. The
page works without JavaScript; the script adds the once-per-form guard,
holds a submission in the first 500 ms of a freshly loaded screen and takes
no choice from a click on a chip or a photo tile in the same window (the
second click of a real double click lands there; only a restoration from
the back/forward cache releases the forms again), keeps unsaved words
across the one navigation of "Save text" until they have a field of their
own question to come back to — the story's words belong to the trip, not
to the question: they come back on any screen, with the story opened — and
says, in the words of the page, what "Save text" did instead of sending
the pressed button — a notice that survives the load it was written on
and is said only on a screen that holds the form that was not sent. The
replay marker is part of what
PR-12 expects of the session's `answer` and `story` results
(`"replayed": true` on a replay); if the session answers a replay with 409
instead — which the contract allows — the header is simply never set. The
tests of the page and the endpoint run against a stand-in of the session
(`tests/interview_standin.py`, its modes held to the real session: the
barriers raise from `interaction`, wrong types are 400, any of the five
skips is a way to leave any question, a stop of a finished interview
changes nothing, a finished interview is refused as not stopped, a replay
after a stop is 409 `stopped`); two integration modules walk the page and
the API against the real service — until the integration onto PR-11
(2026-12-09) they were skipped, by name. The browser pass — a pass by hand,
the script in a real browser, at the two widths, in both languages — is
recorded in `docs/evidence/pr-12/`; it is not an automated regression, for
no test of the repository drives a browser.

**Integration with the session (2026-12-09).** The lane's eleven own
commits were rebased `--onto 40b84a9`, the head of PR-11's lane (PR-10's
approved `fa24277` and PR-11's work on it; the last foreign commit here was
`10e539a`), and the contract stub of `travelbook/interview/services.py`
was replaced by the session itself — the base's file whole, as the reviews
told. PR-12 brings no migration, so none was renumbered: the interview's
migrations stay the base's `0001`–`0011`. The pages speak the session as it
is: the stand-in patches the six functions of the contract (the module's
`__all__` also names `planning`, the plan's records, and patches nothing);
a refused stop or resume is said by its own truthful sentence — the
session refuses the two with 409 `conflict` and tells a screen the trip
has left behind (the details name the revisions) from a resume that may
not happen now (`not_allowed_now`, said as "the questions are not ready
now"), so "did not stop" is said of neither; the line next to the photos
of a context-only stage says what the flag means, in other words than the
eyebrow's `stage_label` (the session names the stage "Фото для
контекста" itself, and the words are not said twice); the text a form
sends is stripped of what the session's text rules refuse and a person
cannot see or remove — the format characters and, now, the control
characters as well. The shared `unstorable()` the second review named is
on the base since PR-08 (`travelbook/core/text.py`) but keeps the soft
hyphen and the zero-width space that the session refuses; the page keeps a
local rule that follows the session, and one rule of a storable text for
the session, the page and the shared helper is owed. The two real
modules run unskipped, and the three tests the evidence file promised were
written with PR-11's kit: the resume of a stopped interview with a plan in
force answers 200 and the walk goes on, a stop across a real plan keeps
every answer and a finished one stands, and the four stages of the page
are walked against a real plan — with the waiting screen of a changed
trip, and the counts of a replaced plan ("Отвечено 2 · Осталось 4": what
was displayed stays counted, the new plan's stages are what remains), and
the replay named by `Idempotency-Key-Replayed`. On the head of that day,
`603102e` (2026-12-09): the six
files of PR-12 → 256 passed (the two real modules 15 of them, none
skipped), PR-10's seven files → 257 passed, PR-11's nine files and
`test_migrations.py` → 233 passed, all exit 0, the test files of PR-10 and
PR-11 byte-identical to the base.

**The last round (2026-12-10), after three reviews at once — code, tests
and records — on the head that merges.** The script no longer loses a
story typed together with an answer: the story's words belong to the trip
and come back on any screen, with the story opened. The guard of a freshly
loaded screen is 500 ms, the double-click interval of Windows, and takes
no choice from a click on a chip or a photo tile in that window. The note
of a button that was not sent is said only on a screen that holds that
form, and survives a restoration from the back/forward cache. The page and
the endpoint keep no second copy of a rule the session decides: the five
skips are the session's (`interview.rules.SKIPS`), and a key that is not a
key is refused by the session, with the same 400. The words are measured
and sent with line breaks as LF and no invisible character; a refused
answer that shed some says so as a stored one does. The notices of the
barriers say what is true on this base — the analysis and the grouping
take time and run on their own; nothing sends the person to a control the
trip page does not have — and a refusal of `invalid_contract` is said as
`invalid`. The stand-in of the tests follows the real session in four
points (the skip shown is always `skip` and is stored as `skipped`; a
stale revision is refused before the barrier; `expected_revision=""` is no
revision; the hero's step is no context-only step), and the tests that
mirrored the old stand-in follow it. The real walk reads the hero the
person chose back from the rows, and proves against the real session that
the page strips what the session refuses. The checks of the script match
whole statements (`tests/test_interview_script.py`), and CI parses the
script (`node --check`). The Lead's pass in a browser found one thing more:
under the note of a button that was not sent the guard's two buttons were
drawn, and did nothing on that screen — they are hidden under the note now.

Not done here, and owed. The check of the phase of the trip at the entry
points of the interview (ADR-0040, item 16) cannot be bound on this base:
no service moves a trip into the phase of the interview, so every interview
runs in the phase `draft`; PR-19, the lifecycle, gives that move, and the
check with it. One rule of a storable text for the session, the page and
the shared `unstorable()`. The `lang` of the `<html>` of the base template
(the content of the interview carries its own) and a link that skips to
the question belong to a later pull request of the interface. No test
drives a browser: the pass of the Lead's hand is the only one. The order
of a stop and a resume sent from one screen is PR-30's (ADR-0040, item 19).

## ADR-0042 — The suite of CI in three processes, a database for each

*Status: accepted (2026-12-10; a change of the conveyor, no product code. Written after ADR-0041 of PR-12, which is on its lane and merges later.)*

**Context.** The `test` job of CI ran the whole suite in one pytest process.
On the suite of PR-11 that is 8 minutes 13 seconds of tests on the runner of
that day — the job 9 minutes 12 — and the runners of GitHub differ two- to
three-fold in speed (139, 202 and 311 seconds were measured for suites of
2 053 to 2 717 tests). The suite grows with every pull request, and each one
waits for CI. The repository is public: the runner minutes are free, the wall
time is not.

**Decision.**

1. The files of the suite are split into three shards. The weight of a file
   is the number of tests pytest collects in it, asked of pytest itself by
   one collection of the whole suite: the time of a shard follows its tests
   more than the bytes of its files — split by bytes the slowest shard took
   267 seconds against 210 for the lightest, split by tests 238 against 193.
   The heaviest file goes to the lightest shard, in turn
   (`tools/ci_test_shards.py`). A file is whole in one shard: its tests keep
   their order and their neighbours.
2. The three shards run as three processes at once INSIDE the one `test` job,
   not as a matrix: the six names the ruleset of `main` requires stay as they
   are, and no action, no image and no dependency is added. Each process has
   a database of its own (`travelbook_1` … `travelbook_3`; pytest-django
   makes `test_` plus the name) and a coverage file of its own; the three end
   before `coverage combine` and `coverage report`.
3. The step proves that it runs the suite before it runs anything. The tool
   prints one line per file with its shard and, last, the count of files; the
   step counts what it read against it, refuses a shard it does not run and a
   shard without a file (pytest given no file runs the whole suite). The
   files are the ones pytest collects and the ones its configuration names.
4. The PostgreSQL of the job runs without durability (`fsync`,
   `synchronous_commit`, `full_page_writes` off, changed in the server by
   `ALTER SYSTEM` and read back): its database lives one run and nothing is
   recovered from it. A setting the server keeps is reported and costs time
   only.
5. The `docker` job is not touched. Its build takes 19 seconds; its 4 minutes
   10 are the smoke test of the jobs runner (PR-05), which waits for real
   time — a job of 75 seconds, a lease of 60. That smoke is the floor of a
   run now, and it is not shortened for a greener or a faster run.

**Consequences.** Measured on the suite of PR-11 (2 918 tests), one process
and three run at the same time: the step of the tests 8:20 → 4:15, the `test`
job 9:12 → 5:05, a run of CI 9:12 → 5:33, the `docker` job's time. Runs on the
experiment branch, six checks green each: 48583346781 (the suite before
PR-11: 775, 1 061 and 896 passed), 48588417396 (the shards by bytes: 784,
1 069 and 1 080 passed in 210, 225 and 267 seconds), 48591245866 (the shards
by tests: 979, 979 and 975 passed, 4 skipped, in 193, 215 and 238 seconds).
The coverage report is that of the one-process run, file by file (168 files;
10 126 statements, 351 missed). What it costs: one collection of the suite
(about ten seconds) and a rule a test file already lives by — it shares
nothing with another file: no fixed path, no fixed port, no row of another
database (temporary directories, ephemeral ports, a broker in memory). What
it does not give: the slowest shard still sets the step, and a weight by
measured time is the next step when the suite outgrows the `docker` job
again. Two defects were caught before the first run, by running the shell of
the step on a fake suite from the text of the workflow as YAML reads it: a
list read cut to its first line — the shards would have run one file each and
stayed green — and a colon in the name of a step that made the file no YAML.
The tests of the tool are `tests/tools/test_ci_test_shards.py`.

## ADR-0043 — PR-13: the extraction of a boundary, canonical memories, and the action that waits

*Status: accepted (PR-13)*

Read this record in three parts. Items 1–9 and the passages between them
are the pre-integration lane, its items trued to the present tense of this
head; "The integration onto PR-11's head" is the round of 2026-12-09, kept
as it happened; and the last passage -- the move onto `main` and the jobs
sync, 2026-12-10 and 2026-12-11 -- is what holds on this head. Where an earlier passage
and the last one differ, the last one is the truth.
**Context.** The interview stores every answer with its original text
(ADR-0040), but nothing yet reads what a person said. Spec/01 and spec/03
give L4 the boundary: `L4 called on new narrative, out-of-plan answers or
completed funnel boundaries, not on normal every click`; it enriches the
structured selections Django already saved, never re-asserts them; a story
that extends a memory extends that memory; conflicting claims are superseded,
not erased; actions are validated by the server, and nothing is executed by
the layer that proposes them. The interview session is under review in
another working copy, so `interview/services.py` may change only where a
boundary happens.

**Decision.**

1. When L4 runs. One extraction for a boundary of the interview: the
   transaction that stores an answer that *ends a funnel* or *gives the
   person's own words* (`interview.services._store`: `following is None or
   choice.text`), and the transaction that keeps a voluntary story
   (`story()`). A structured click alone -- an option chosen, a photo
   picked -- starts nothing: its answers are covered by the boundary that
   ends their funnel, or by this one when words came with it. The run is the
   durable operation `l4`. `interview.l4_job.boundary` asks the runner for
   that one job inside the transaction, through `jobs.services.enqueue`,
   and still answers the state; the message leaves at the commit, as
   PR-05's does (the jobs sync, the last passage).
2. What a run covers. Every answer the trip holds that no applied extraction
   lists. The boundary names references only -- `answer:<id>`, and the
   funnel and stage each was asked in -- in the payload of the job, hashed
   into its logical key; identical boundaries are one job. The handler reads
   the uncovered answers back from the store under the trip's lock in a
   short transaction, so a boundary that repeats itself asks once, and a
   boundary after a failed run covers what the failure left.
3. The row. `interview.Extraction` is written once (the model refuses, the
   query set refuses, and the trigger of migration `0012_extraction` refuses
   again -- it forbids every UPDATE of a row, and the DELETE, so no road
   changes one; the INSERT alone is free): the trip, the revision, the input
   hash -- SHA-256 of the covered answers' references --, the answer
   references, the prompt and configuration versions, the calls (one per
   chunk), the counts (claims stored, claims left out as duplicates,
   memories created and updated, requests stored), the proposed action and
   its fallbacks, and nothing else. One applied extraction per
   `(trip, input_hash, prompt_version, config_version)`; a
   twin that inserts between the check and the insert is not an error: the
   catch is on the applied extraction's own constraint
   (`knowledge_extraction_applied`), the row of the trip and the input is
   read again, and what the twin wrote the run keeps -- any other integrity
   error goes on as it is, traced and retried by the runner, as a defect
   should be (the PR-05 traceback item). A failed attempt is a row of its
   own with a failure safe to show: a refused answer with its problems and
   the attempt that was refused, a group that fits no call with its code
   alone; `input_hash` names what was sent with the calls that sent it (the
   chunk an earlier attempt paid for included), and a group refused before
   anything was sent carries no call and its own hash as the identity the
   refusal is found by. A 409 (the revision moved on) keeps no row at all.
4. The input. What spec/03 names, read from the stores: the language; every
   uncovered answer with its original exactly as stored (`Answer.original()`:
   the words typed, or the labels of the options chosen), its kind and
   status and the funnel and stage it was asked in; the current funnel of the
   chunk; the funnels of the plan in force (compact); the claims in force of
   the topics in force; the memories in force with their claims; the
   descriptions of those topics' photos (compact, with the objects L1
   located); the remaining budget of the session; the stop state; the
   allowed component types (`OFFERED_TYPES`, the registry's documentation
   kept by hand, never parsed). No barrier is raised: a trip whose photos
   are not grouped as they are now is still extracted from what it holds.
   The input is bounded by `L4_INPUT_TOKENS`; whole when it fits, otherwise
   chunks by the funnel the answers were asked in (stories stand together),
   each chunk one logical call with its own context; a corpus that fits no
   chunk fails `context_exceeded` -- nothing is ever cut.
5. Validation before anything is written, each rule with a code the one
   repair of the gateway sees: the envelope of `contracts.checks` (the L4
   schema, local IDs, references written correctly, a claim marked stated
   cites an answer, event and context photos disjoint); every reference is
   what the call was shown -- the answers of the chunk, the photos and
   objects of the topics, the topics, the claims the input carries, the
   memories in force, the funnels of the plan -- or a local ID the same
   response declares, which becomes canonical in the same transaction. The
   schema and the universe pre-checks stand before the repair; the full
   validator -- the store's own checks read-only: an answer without words
   among a memory's originals or a claim's sources, a merge that turns a
   held context photo into an event photo, a retracted claim under
   `memories[].claims`, the component type within what the call may ask for,
   the texts of an action storable -- runs on the answer, inside the
   completer, where a repair can still fix it, and again in `apply` against
   a fresh read, before the commit; a refusal there is 422
   `invalid_contract`, never asked again. The check of `apply` is made
   against the chunk as the call was shown it -- the answers the payload
   names, a twin's run covered included -- and what is applied is still only
   what is new: an answer the twin stored is skipped, never refused. A
   retracted claim under `memories[].claims` is refused by the verdict of
   the resolver (INACTIVE carries no record to read a status from), on the
   paid answer, where the repair sees it. `exact_excerpt` is word for word
   in one of the answers the claim cites, compared after NFC normalisation
   with every run of whitespace collapsed to one space (`contracts.quotes`);
   the originals are the covered answers -- what the person chose or said --
   so an excerpt of what the person was offered and did not choose cannot
   pass. Event and context photos are real, active photos of the trip, and
   `existing_ref` a memory of this trip in force. Whether a photo belongs to
   the episode a memory tells is judged by nobody here (N05): the host
   refuses what it can prove -- a photo that is not of the trip, an overlap
   with the held context photos -- and the semantic part of N05 stays with
   QA; the fixture `n05-negative.json` keeps the case. A request is checked
   as PR-11 checks a draft (`knowledge.services.request_problems`, producer
   `L4`), its text a quote of a cited answer or the value of a cited claim
   (ADR-0015).
6. How records are written. The memories stand first, without their claims
   -- a claim of the same response may be scoped to one of them
   (`memory:<local_id>`); the claims stand next, through
   `knowledge.services`; the links between them (`add_claims`) after that,
   and the requests last, candidates of producer `L4`. A claim that repeats
   a stored selection -- the same subject, scope, predicate and value -- is
   not stored again: its local ID names the claim that is there, and the
   run counts a duplicate; with another source behind it, the stored claim
   is enriched with the evidence of the answers it did not cite yet -- one
   fact, one claim, more evidence. What is in force is read through
   `supersedes`: a repeat is counted against, and a correction replaces, the
   claim that stands -- a correction back to an earlier value corrects the
   claim in force, and never enriches the claim a correction stands behind.
   A claim that contradicts a claim in
   force (the same subject, scope and predicate, a different value) does
   not erase it: `record_claim` links it with `supersedes`, and the run
   invents no second road. A memory is created through `record_memory`, or
   extended through the new `merge_memory` -- the answers, claims, topics
   and photos it held stay and what the answer added is joined to them; the
   summary, the priority and the visual constraints are the newest word: a
   non-empty one replaces what stood, an empty one -- or a field left out --
   keeps it. A memory without a photo is a memory like any other; nothing
   of a later run touches it.
7. The action is stored, not executed. `action` and `fallback_actions` are
   kept on the row with their references to memories of the same response
   made canonical, and their texts held to the same storable rule as every
   text; PR-14 validates and dispatches them. No funnel is created, no
   prompt is shown, the session is not moved.
8. The state a page shows. `interview.l4.extraction_state(trip)` answers
   `{pending, failed, last, job}`. How many answers wait for an extraction:
   the answers the newest job of the operation `l4` named in its payload
   that no applied extraction lists -- the newest job is one row, read once,
   and the job's own state is answered with it (its id, its status, whether
   it is retryable, the retry the runner put on the clock, the runner's
   reason). An answer stored after the last boundary is not counted until
   the boundary that ends its stage names it. A trip whose boundary asked
   for no job yet has no newest job: the state then reads the store alone,
   every uncovered answer, and answers `job` `None`. How many wait behind a
   failed run: only while the failed run is the newest thing that happened
   and no retry is on the clock -- a retry the runner has put on the clock
   keeps them merely waiting. A job of a revision the trip left stands
   `stale` with no retry on the clock: what it named waits behind the
   failure that stands, and nothing runs for it again. The claims of the
   memories in force are read in one query, whatever how many memories the
   trip holds. `answer()` returns it as `job_state` at a boundary and None
   otherwise; `story()` always returns it; a replay returns the first story
   with the state as it stands now -- a reading, not a stored result, and
   the two members only, no `next` among them. PR-11's tests that asserted
   the story answered `{"answer_id"}` alone are corrected to the two
   members.
9. Spending. One logical call per chunk, through the completer the handler
   is given; nothing here builds a transport or holds a key. The road of a
   trip's extraction is held by one attempt: a job that finds a job of the
   same trip and the same operation that started before it `running` under
   a lease that has not run out -- read in its first short transaction,
   before anything is asked -- raises the gateway's own `busy` wait with
   `retry_after_seconds` of fifteen and asks nothing. A job is `running`
   from its claim to its end and its claim is its `started_at`, so the job
   that started first never waits, two jobs can never wait on each other,
   and of two jobs delivered at once the one claimed later waits; a job
   whose worker died stops holding the road when its lease runs out; and
   the job asked again reads its uncovered answers anew, so what the first
   applied it does not pay for. The wait is not a timer of the layer's: the
   reconciler asks the job again when the wait has passed, at its own
   period of sixty seconds, so one wait costs ten to eighty seconds; after
   twenty waits (`MAX_WAITS`, a bound of the runner) the runner pauses the
   job with its own reason for a person. Every paid attempt is made under
    the gateway's frame for a JSON output, the revision asked before it
    (the lease is the runner's, fenced at the checkpoint and at the finish)
    -- the repair included, so a trip edited while a refused
   answer was on its way pays for no repair -- and the handler refuses to
   run inside a transaction. The answer of a chunk is kept with the job the
   moment it is paid (`jobs.services.checkpoint`, under
   `result["l4_answers"]`, by the input hash of the chunk, with the three
    versions it was accepted under), before the write that uses it: a worker
    that dies after the checkpoint and before the write is followed by a
    redelivery that reads the checkpoint and pays nothing again (a death
    while the call runs or between its return and the checkpoint pays once
    for nothing -- the consequences say it); an answer kept under
   other versions is not used, and its chunk is asked again. The lease is
   the runner's -- the handler runs outside any transaction, the heartbeat
   holds the lease while it runs, and the finish is fenced to its token --
   and so are the attempts ending and the redelivery of one job delivered
   twice (`tests/test_jobs_worker.py`, `tests/test_jobs_services.py`). What
   is still paid for twice, told plainly: a death while the call runs, or
   between its return and the checkpoint, pays the chunk again on the
   redelivery; and the checkpoint belongs to the job that paid for it, so a
   chunk a cancelled or terminal job paid for is paid again by the next
   boundary. Only a provider-side key for the same answers closes this. A
   refused call leaves the answers uncovered and the reason on the row, and
   the error goes on to the runner -- except that a conflict, a refusal of
   the runner's `PAUSE_CODES` (the budget has no room, spending is frozen,
   an answer was accepted: the runner pauses the job with the reason) and a
   wait of `WAIT_CODES` keep no failure row. The next boundary covers the
   answers. A group of answers that fits no call is refused
   `context_exceeded` before any call and recorded once, so that it is not
   asked for again under the same versions; the other groups proceed.
   `interview/apps.py` registers the handler at the start, beside the
   plan's: offline the completer of the mode, live `_LazyCompleter` resolved
   at the first job; the model is the one `RUNWARE_MODEL_L4` names, and a
   blank one ends the start as a blank `RUNWARE_MODEL_L3` does; the
   registration hands the handler the runner's own checkpoint; and a budget
   of one call that leaves no room for the answers (`L4_INPUT_TOKENS`) ends
   the start as well, named.
**Consequences.** The answers of a funnel are extracted once, whatever asked
for them; nothing said is lost to a failed call or a stopped interview, and
the only chunks paid for twice are the ones the spending item tells: a death
while the call runs or between its return and the checkpoint, and a chunk a
cancelled or terminal job paid for. Two boundaries of one trip delivered to
two workers at once: the job that started later waits -- ten to eighty
seconds each time it is asked again while the first still runs -- and asks
nothing; a wait pays for nothing. The plan in force is read
(`planning.in_force`) and the
answers are read through the reference registry, so this module imports no
record of the interview; the pending count counts what the newest boundary
named, and an answer given after it is not counted until a later boundary
names it. Which claims contradict which is decided by code only where code
can see it -- the same subject, scope and predicate -- and nowhere else.
What is PR-14's: the dispatch of the stored actions, the branches, and the
counters the budget holds for them. What the layer takes of the runner is
said on imported pairs, exactly, in the table `TAKES_OF_THE_RUNNER` of
`tests/test_l3_architecture.py`: for the job of L4 the two code sets and
two services of the jobs, `enqueue` and `running_before`; for the state one
service of the jobs, `newest_of`; the job rows themselves are never
imported, as the module map says of every module (`tests/test_architecture.py`);
everything else of the runner and of the gateway is forbidden there, as it
is for the plan. One low, told: the reason the runner writes on a job paused
after twenty waits names the gateway ("The gateway answered 'busy' …"), and
a job of this layer that waited for the road of its trip shares it -- true
of the wait, not quite of its cause; the sentence is the jobs' to true from
`main`, a small follow-up. Another: a job that waits shows `failed` with a
retry on the clock until it is asked again -- the runner's road for every
wait, the gateway's own included.
**Recorded for later (trued to `main`, 2026-12-10).** What earlier rounds
of this lane recorded as owed to the jobs sync, as it stands on `main`. The
interface's `Job` carries `lease_owner`; one read of the jobs services still
takes it through `getattr` (`jobs.services`, the fence of a checkpoint) --
the jobs' to tidy from `main`. The runner keeps the result of a job that
failed or paused -- a checkpointed answer stands on its row -- and clears
it when the job ends `stale`: a result never outlives the revision it was
made for, which is right for a checkpoint too. The heartbeat is tested
(`tests/test_jobs_worker.py`: the lease kept while the handler runs, the
worker told when the lease can no longer be extended). The reconciler's
module docstring says, in words, why a job of a revision the trip left is
made `stale` and never sent. The reads that lane named -- `older_running`,
`latest_with_payload`, `lease_is_ours`, `latest_of`, `payload_of_latest` --
are not on `main` and are not missed: the state reads the newest job row
itself, and the handler takes `enqueue`, `checkpoint` and the two code
sets. Open, and the jobs' from `main`: the reason of a pause after twenty
waits (the consequences above).
**The integration onto PR-11's head (the round of 2026-12-09).** Kept as
it happened: its "this base" and "this head" are PR-11's head `40b84a9`
and the lanes after it, never the head of this pull request -- what the
jobs sync brought back, and what stands now, is in the last passage. The
lane's 40 own commits after the last foreign commit (`8c58134`) were
cherry-picked
onto `40b84a9`, the head PR-11 had when the round began: 39 of 40 applied,
one -- `d4a1cd95`, the lint of the fourth round, whose only file is one of
the jobs files the base does not carry -- became empty and holds nothing
here; the records were re-told after each pick where the two histories met. On this base the
planner of the interview lives in `travelbook.interview`, and the map of
`tests/test_architecture.py` lets `interview` read `knowledge` but never the
reverse -- so L4 moved with it: `interview/l4.py` and `interview/l4_job.py`
are the modules, `interview.Extraction` the row, its migration
`interview/0012_extraction` after the session's `0011` (the table
`interview_extraction`, its constraints and index `interview_extraction_*`,
the written-once trigger this app's own function of `0002`, which forbids
every UPDATE of a row -- and its DELETE; the INSERT alone is free). What the
trip knows is read through `knowledge.services` (`claims_standing`,
`claims_of_subject`, `memories_standing`, `object_inputs` are the reads it
gained): the records of another app are reached through its services, and
what a resolved reference names is told by the reference's own kind. The
bound of the output of one call and its repair is a constant of the module
(`OUTPUT_RESERVE`, 8000, the bound PR-06 configures) until the gateway is in
this base; the setting is re-tuned at its integration. The runner of PR-05
and the gateway of PR-06 are not in this base -- PR-10 and PR-11 stood the
same way -- so the job asking of a boundary, the checkpoint of a paid call,
the lease before every call and write, the deferral behind an older live one
and the `job_deferred` outcome are the jobs sync's, with the runner: the
boundary answers the state alone, the handler stands without them, and the
tests that pinned them run there (the seam of `interview.apps` names both
registrations, deferred like `l3`'s). The deferral, as an exact list: what
is not on this head stands on the branch `tb/backup-pr-13-pre-integration`
at `bc6ff86`, the jobs sync brings each item back when it wires the runner
at the move onto `main`'s lineage, and none of it may still be open when
PR-14 and PR-15 are accepted. By subject: the job asking itself at
boundaries (enqueue after commit -- the spec and the project's own rules
demand it: "implemented, waiting for integration", not done; the boundary
answers the state alone here, its enqueue test rewritten to the naming
form); the checkpoint of a paid call (3 tests); the lease before every call
and write (4 tests); the stale and newest-job reads of the state (2 tests);
the runner-section tests (the budget refusing the call, the attempts ending,
the deferral, the redelivery, the whole road through the real runner -- 5
tests); the maker's lazy build (its test; `register_maker` itself is
restored on this head, the app config points at it again). 14 tests of
`test_l4_job.py` were dropped at the move -- not 12 and not 18: the 16 that
survive, with the 21 of the validator and the 34 of the records, are the 71
the evidence README's section 7 ran (the checkpoint and the lease share one
test, which is why the subjects count 3 and 4 over 13 distinct tests; the
exact test names stand in that section). What the state counts, told for this
base: the answers of the trip no applied extraction lists, read from the
store; there the newest job's payload narrows it to what the last boundary
named, and the job's own state is answered with it. What held the move
unchanged: the validator equals the store, the chunks and their budget, the
write-once of the row and the twin's catch, the reads of the memories in
force in one query, the correction that follows `supersedes`, and the
one-text rule that names the character it refuses (A20), now shared by the
cue and the story.
**The move onto `main` and the jobs sync (2026-12-10, 2026-12-11).** This passage says
what stands on the head this pull request is merged from; where an earlier
passage of this record and this one differ, this one is the truth. A merge
of `main` into the lane would have conflicted in 123 paths -- the lane was
written on PR-12's old head --, so the lane's own code and tests were
applied on `main` instead: its 65 own commits (`7a0e4ee4`, kept whole on
`tb/backup-pr-13-pre-main`) as one commit, `4db3c848`, on PR-12's head
`bdcb55a1`; 25 files, 25 of the 26 applied cleanly, the one conflict a
comment of `interview/apps.py`, resolved as `main`'s registration of the
plan; `main`'s next head `27886ea4` (the change of CI #50) was merged into
the lane before the proof, and the two backups are on `origin`
(2026-12-11). On `main` the runner (PR-05), the gateway (PR-06) and the budget
(PR-07) are real commits, and the lease, the attempts, the redelivery and
the waits are the runner's: there is no `job_deferred` on `main` and no
road of a trip, and nothing was added to the runner for this layer -- two
public reads of the jobs were (`jobs.services`, `newest_of` and
`running_before`), because the module map of the base lets no module
import another module's models. The deferral list of the passage above is
closed, by subject. The job asking at boundaries: `l4_job.boundary` asks
the runner for the one job of the operation through
`jobs.services.enqueue`, inside the transaction that stored the answer; the
message leaves at the commit, and a boundary that names the same answers
twice is one job (`58f1a851`). The checkpoint of a paid call (`8f4a5840`):
the answer of a chunk is kept with the job the moment it is paid, under
`result["l4_answers"]` by the input hash of the chunk and with the three
versions it was accepted under (`43698766`), before the write that uses
it; a worker that dies after the checkpoint and before the write is
followed by a redelivery that reads it and pays nothing again. The lease
before every
call and write is three things now, each tested where it lives: the lease
itself is the runner's -- the claim, the heartbeat and a finish fenced to
the token (`tests/test_jobs_worker.py`); before every paid attempt the
gateway asks whether the revision is still in force (`still_held`,
`43698766`, the repair included, as L1, L2 and L3 hand their own), and a
revision that moved makes the runner end the job `stale` with nothing
kept; and the write compares the revision under the trip's lock
(`l4.apply`): a 409 that keeps nothing. The stale and the newest-job reads
of the state (`38ed759a`): `extraction_state` reads the newest job of the
operation through `jobs.services.newest_of` -- one row, read once -- and
narrows what waits to the answers that job's boundary named; a retry the
runner put on the clock keeps the answers merely waiting. The maker's lazy
build is gone: the start hands the handler `_LazyCompleter` as it does the
plan's, and `register` takes the registry, the completer, the model id and
the runner's own checkpoint (`0459aa08`). The runner-section tests stand
in `tests/test_l4_job.py`, on the road the runner runs: the budget
refusing the call, the whole road, a job delivered twice, a worker that
dies after the checkpoint and before the write, and three of the road of a trip (the
evidence README, section 10, counts them).
The jobs sync was built in four parts on disjoint files and joined by
merges (`00d3d8df`, `bbef1b64`, `34d1681e`): the handler, the state with
the start-up and the seam, one road of a trip, and the round of the tests
the joined head needed. One ruling of the Lead's was wrong on the way --
that a job held behind an older live one was the runner's to defer:
`main`'s runner has no such road. So the layer holds its own (`057ef871`):
a job that finds a job of its trip and of the operation that started
before it `running` under a lease that has not run out raises the
gateway's own `busy`, naming fifteen seconds, and asks nothing; the runner
gives the attempt back, counts the wait, and asks the job again when the
wait has passed, at the reconciler's period -- one wait costs ten to
eighty seconds, and twenty waits end in a pause. The first cut of that
road compared any other running job of the trip, and two jobs could wait
on each other; the second reads the order of the starts
(`jobs.services.running_before`, `43698766`): a job is `running` from its
claim and its claim is its `started_at`, so the job that started first
never waits and two jobs can never wait on each other.
The proof of the joined head (`34d1681e`) found what parts built apart
hide: nine tests red and 786 green -- one of the module map of the base
(`tests/test_architecture.py`), four of the plan's file that expected the
registry to hold `l3` alone (`tests/test_l3_job.py`), and four of the base
in which a story is answered twice and the second answer reads the state
as the eager profile had left it (`tests/test_interview_contract.py`,
`tests/test_interview_stop.py`). Trued in `13dbe5ba`: the two public reads
of the jobs named above, the four expectations, and one rule of the whole
suite (`tests/conftest.py`, `HELD_BACK`): a job of `l4` that a test's
command queues is handed to the test and not to a worker -- in production
the profile delivers it at the commit --; a test hands it on itself, or
takes the fixture `road_at_the_commit` to have it delivered as production
does.
Two read-only reviews of `34d1681e` before the push, of the code and of
the tests, said FIX FIRST; the findings are built (`43698766`). The paid
call is made under the gateway's frame for a JSON output, as L1, L2 and L3
make theirs -- without it the live model answers in a fence, and every job
would pay two attempts and extract nothing. `still_held` is handed to the
completer. The checkpoint is bound to the versions: an answer kept under
other versions is not used, and its chunk is asked again. The handler
refuses to run inside a transaction, and refuses a blank model id when it
is made. A budget of one call that leaves no room for the answers ends
the start, named (`l4.context_budget()`, called from `apps.ready` -- there
and not in `core.config`, because the reserve is the layer's and `core`
may import nothing above it). The seam table says exactly what each module
takes (`==`). And the sentences that promised more than the code does are
trued: the boundary without a model keeps the answers and says why -- the
next boundary extracts them once a model is configured; a replay is
answered with its first result, and `job_state` in it is a reading as it
stands now, not a stored result. A second reading of the code found
nothing left at HIGH or MEDIUM in the production files; its lows are built
in `164fc142`: the docstrings of the road say that the order of the starts
is the one the workers' clocks wrote into the claims -- the workers are
taken to share one clock, and a job claimed again takes the last place --,
the costs of a wait are named the right way round, three stale sentences of
the tests are trued, and two claims on one reading of the clock are proved
ordered by the id. The missing tests the reviews named are in `b3d21a93`:
the output format asked of the call and of its repair; a revision that
moves while a refused answer is on its way pays for no repair; an answer
kept under other versions is asked again; the handler refuses a
transaction and a blank model; a budget with no room ends the start; the
checkpoint kept by the handler the start registers, on the road the runner
runs; the state narrowed by the newest job and a retry keeping the answers
waiting; the road by the order of the starts, through the real runner, and
the pause after twenty waits with the runner's reason; and a replay that
answers the state as it stands. The tests that needed the fixes were red
on the head before them, each for the reason its ruling named; three that
pin what the code already does were red under a mutation -- the start passing
no checkpoint, the state reading no job, the boundary enqueueing nothing
--; the rest pin what the runner does.
The proof then found what a clean apply had hidden: the third run, over
the nine other files that walk the interview, was red on one --
`tests/test_web_interview_real.py::test_invisible_characters_are_stripped_on_the_page_and_refused_by_the_session`
-- because the lane's own hunk of `_text_problems`, written on PR-11's
base, had replaced the rule PR-12 put on `main` (the page strips every
format character before it sends; the session refused every `Cs`, every
`Cf` and every `Cc` but newline, tabulator and return) by
the softer shared rule of `core.text`. The set
of the base is restored
in `670f0b58` with the naming of the first character refused. The lesson
stands: a hunk that applies cleanly can still undo the base, and the proof
of a move is one process over every module that walks the interview.
The tests were read a second time on the fix: one medium -- the trip
filter of `running_before` pinned by no test -- and nine lows; built by
one agent on the fast model (`05b04895`, `5bb0e998`) with rows claimed by
the runner after one reading of the clock, and seen red under the mutation
that deletes the filter. The round was read once more by ChatGPT in the
in-app browser (the owner's trial of the browser as the reviewer, model
"6.2 High"): FIX FIRST -- both tables of the road had lost the job that
starts after the asked one -- and, on the fix (`72d09a5c`, `2556c809`,
seen red under the mutation that lets a later job hold the road), MERGE.
The rule of a storable text was read by ChatGPT too: MERGE, three lows --
two built (`751b810e`, `fec89027`), the third, the page keeping a lone
surrogate that the session refuses, owed from `main`. The proof of the
head that merges (`dc88ebe7`) is one process over twenty-five files:
1237 passed, 1 skipped; its story is in section 10 of the evidence.
Lows, told and not fixed here, each the jobs' to true from `main` in a
small follow-up: the reason the runner writes on a job paused after twenty
waits names the gateway, and a job of this layer that waited for the road
of its trip shares it; a job that waits shows `failed` with a retry on the
clock until it is asked again; a job that ends `stale` loses its
checkpoint with its result; and `jobs.services` reads `lease_owner`
through `getattr`.
 Two more, told in the same spirit: the tables of the road read the leases
on the clock of the machine (sixty seconds, and the tests take seconds),
and a frozen clock is not built; and two rules of a storable text stand,
the page's and the session's -- one rule for the two is owed from `main`.

## ADR-0044 — PR-14: the dispatch of the stored actions, the branches, and the counters they take

*Status: provisional (draft PR #46; merge gate not yet satisfied).*

**Context.** PR-13 keeps the action and fallbacks of an extraction without
executing them. PR-14 executes them under the revision's budget, with one
current screen, safe command replay, and a stop fence. No semantic decision
is added to the code.

**Decision at the implementation head `66b187c8` (2026-12-11).**
The record at `655adb1a` is historical, not a proof of this head. The
subsequent review identified gaps in H1–H5 and their tests. The fixes and
commit-specific evidence are in [PR-14 evidence](evidence/pr-14/README.md).
The following describes the implemented contract, not exhaustive
verification of every interleaving or refusal.

1. Dispatch is serialized under trip and session locks, with one row per
   extraction. The selected position and ordered refusals remain traceable.
   A refused action has no replacement or closure effect. A deferred
   switch is revalidated against its exact plan, funnel and revision;
   superseded switches do not return. Terminal holders, including those
   with a cached funnel, release their reservation once and try the
   remaining fallbacks in order. A waiting fallback selected by a refused
   switch is processed in the same fetch, without taking another extraction.
2. Global admission includes displayed steps, active reservations and
   waiting branch reservations. Branch slots, depth, extra steps and
   clarifications are checked together. Replacement names the exact
   unstarted root, not a reusable local ID; only unshown reservations are
   released. Starting a branch transfers its reservation rather than
   charging it twice. The transfer and release tests distinguish global
   admission from extra-step accounting. A branch cannot interrupt a
   funnel between its prompts.
3. The targeted call is a job of `l3_targeted`, registered alongside
   `l3` and `l4` by `travelbook/interview/apps.py`. Its accepted plan
   is a branch, with a departure plan; a failed targeted attempt can have
   no departure. Neither supersedes the root plan. The goal and memory
   parent distinguish branch inputs. The scope, parent and selected
   heroes must resolve independently for the trip and revision, not just
   belong to a supplied snapshot. Branch output has one funnel, no backlog
   and no trip context. The handler shares the paid-call road, rechecks
   revision before attempts, and takes the live acquisition fence for
   checkpoint and application (including failure persistence). Payment,
   including repair, is outside the locks. The locks are ordered trip,
   session when needed, then job.
4. Cancellation cannot undo an issued paid call. A stopped branch must
   not be applied to the interview. Recovery without repayment requires a
   successfully persisted, reusable checkpoint; a crash before that
   checkpoint is not a guarantee of one payment. A separate runner fix
   (#51, squash `963bfa04`, merged into this branch at `67288eb9`)
   refuses expired finalization and a claim read that no longer has a live
   owner. Its production contract is fresh worker tokens per acquisition;
   explicit reuse and pathological token-prefix truncation remain outside
   that fix. The contention tests do not establish universal deadlock
   freedom.
5. The stop generation is incremented by a real stop, not repeated stop
   or resume. New answers record their generation and whether they were
   given while stopped. An extraction containing an older-generation
   answer or an answer given while stopped may preserve evidence but its
   action is refused whole, including fallbacks and deferred switches.
   A voluntary story never resumes the interview.
6. Invitations and clarifications keep their stored screen on reload,
   with no further display charge. An explicit answer names both
   interaction ID and question version; identity, revision and pending
   status are checked under lock. Ordinary stories do not attach
   implicitly. Stop, replan and finish invalidate unanswered invitations
   without refunding displayed steps. Explicit answers are outside the
   voluntary-story quota. Incomplete or null story identity is 422.
   Invitation receipt replay precedes stop and stale-revision rejection:
   identical commands return their first receipt, with the documented
   live `job_state` reading; a changed body under the same key conflicts.
   Ordinary question replay after stop remains refused by stop. The page
   and script submit the shown identity; since `66b187c8`, the form key
   is derived from invitation ID and question version, stable across
   reloads and distinct for a new invitation. The nonce regression was
   demonstrated red at `cf84703b`; final green verification is pending.
7. Migration paths (all under `travelbook/interview/migrations/`):
   `0013_dispatch.py`, `0014_answer_given_while_stopped.py`,
   `0015_plan_branched_from_plan_kind_and_more.py`,
   `0016_remove_plan_interview_plan_branch_and_more.py` and
   `0017_dispatch_replaced_funnel.py`. The latter adds the nullable
   exact replacement FK and both stop-generation fields. There is no
   replacement or historical generation backfill: zero is exact for
   pre-PR-14 data, and databases populated by PR-14 before 0017 are
   unsupported. On reverse, 0017 removes PR-14 branch plans and their
   branch-only dependent rows before 0016 restores the stricter
   constraint, detaching surviving references and restoring the named
   written-once triggers. This is a rollback to the old schema, not a
   reconstruction of the pre-PR-14 interview. The populated migration
   test and Lead's reported down/up walk verify the exercised records;
   they do not prove preservation of arbitrary unsupported data.

**Consequences and evidence.** The move by DeepSeek through Runware
(`aa164d2a`, `0f6530e5`, `1fc39f2f`, `655adb1a`) stopped at
16:35 MSK with coding spend $1.71. The following round was coded by
ChatGPT through the GitHub connector, with two independent review chats
and tests run by the Lead. The FIX FIRST readings at 16:15 and 16:22
and the design review at 16:51 led to amendments, including refutation
of half of T4. Subsequent FIX FIRST readings led to further corrections,
not a blanket claim that every refusal had been tested. The batch
commits, selectors and reported red/green evidence are in
`docs/evidence/pr-14/README.md`. The migration rollback and generation
contract supersede the earlier instruction to leave 0016 in place.
The historical 425-test proof belongs to the move, not to this head.

PR-14 remains tested offline. A separate live demonstration refused
18 of 48 L1 inputs, L2 was cut at 16,000 tokens, and L3–L5 did not run
live. No live validation of PR-14 follows from it. The page script
regression uses Node with an adapter of the rendered controls, not a
full browser. No universal once-only payment, all-refusal coverage or
universal concurrency guarantee is claimed.

**Gate.** PR #46 remains open and draft on
`tb/pr-14-adaptive-actions`, based on main. The round's earlier items
are closed by the Lead's checks; nonce verification and green CI on the
exact merge head remain outstanding. Run #441 on `66b187c8` was in
progress at the records check, with lint failed and the test job still
running. The Lead owns lint and merge. Neither this record nor the
historical green runs substitutes for the final gate.


## ADR-0045 — PR-15: complete, immutable editorial snapshots

*Status: design confirmed with amendments; implementation and evidence pending.*

**Context.** PR-14 was merged at `86708551`. PR-15 starts from that
commit on `tb/pr-15-snapshot`. The older PR-15 entry in PROGRESS.md
describes a different implementation and does not authorize edits to it.
The two design readings requested amendments; the Lead consolidated them.
The code reviewer could not access the repository through its connector;
its implementation review will use the code supplied for review. The
test reviewer could inspect the branch. Neither reading is a test run.

**Decision.** Retain the original choice of one immutable JSON document
per project snapshot, not one row per entity or per interview session.
The editorial module orchestrates via public services of trips, knowledge,
interview and catalog, respecting the existing architecture map. No
reverse dependency on editorial and no new semantic role.

The projection service (`editorial.snapshot.project(trip)`) returns a
document, a source index and diagnostics before persistence. Its document
always has language, trip_context, photo_descriptions, topics, raw_answers,
memories, claims, available_component_requests, protected_refs,
excluded_refs, text_capacity_bands and editorial_preferences. Include the
versioned component capability descriptions as data alongside these
fields, not a layout decision. Optional unset preferences and Trip
Context have explicit empty values and informational diagnostics; no
invented content. Text capacity bands and capability versions come from
the configured, validated contract, not guesses about templates.

Independently enumerate the trip's corpus and then project its material.
Canonical refs are the keys for assets, observations, objects, topics,
answers, memories, claims and requests. Photo descriptions identify their
accepted analysis; analysis attempt IDs can be indexed with a
manifest-only namespace, not a new runtime reference kind. Include
provenance, scope and originating revision. Preserve topic overlap,
original words and the chosen option labels exactly as displayed in the
stored interaction. Include actual Trip Context evidence only, not the
unanswered plan's suggestions. Freeze full memory contents and links,
not just memory identifiers.

The index maps each expected reference to either material (status
`material`, a path into the document) or a diagnostic (status
`diagnostic`). Paths are arrays of section names and list indexes;
diagnostics identify the reference, code, severity and message with a
remedy. Codes distinguish missing analysis, stale grouping, inactive or
superseded records, exclusion, missing optional input and unresolved
dependencies. A blocker forbids L5 consumption; an optional absence or
historical omission is not a blocker. Every ID must be accounted for,
including historical/ineligible records; material used only for audit
must not be selectable. Compare coverage against the independently
enumerated set, not against the projection's own keys. A dangling or
foreign dependency never supplies another trip's data. Do not truncate
the corpus to fit a model request.

**Versions and consistency.** The persisted KnowledgeSnapshot has a trip
and revision, monotonic per-trip version, schema version, full document,
index, diagnostics, and SHA-256 digest. Canonical serialization uses
UTF-8 JSON with sorted object keys, stable ordering by canonical IDs
where order is not meaningful, preserved meaningful list order, and
no volatile timestamps in the digest. Hash complete contents of every
corpus item, including raw text, mutable memory summaries and links,
topics, descriptions, claims and requests; also hash the revision,
schema and capability/configuration versions, language, Trip Context,
protection/exclusion state, text capacity bands and editorial
preferences, index and diagnostic meaning. Do not hash just IDs.
Store the frozen data, not a lazy query that changes later.

Acquire the trip lock through trips services inside an outer transaction
before enumeration, projection, digest and version allocation. Audit
all contributing writers (including same-revision memory merges,
analysis/grouping, answers, component changes and preferences); they
must take that same lock before writing and retain it until commit.
Atomic alone at READ COMMITTED is insufficient. No paid calls under
the lock. Enforce unique (trip, version), write-once payloads in the
database and explicit project-deletion compatibility. Serialize
concurrent creation. Reuse only the newest snapshot if still current
and identical; A to B to A creates C, never reactivates A. A source
change invalidates current eligibility even if a later change restores
old content; track a monotonic corpus-change marker through owning
services, without importing editorial into those modules. Pin ID,
version and digest for downstream readers. Recompute the complete
digest and check current eligibility at consumption and immediately
before publication; reject stale workers under the trip lock.

**Consequences.** Original immutable JSON shape, pinned readers and
explicit diagnostics stand; digest, lock protocol, version allocation
and complete input schema are strengthened. No L5 call or layout in
this PR. Concurrency and same-revision changes must be tested, not
assumed safe.

## ADR-0046 — PR-15: append-only corrections and dependency invalidation

*Status: design confirmed with amendments; implementation pending.*

Use the single POST `/api/v1/trips/{id}/corrections` envelope rather
than the three initially proposed routes. This is the specified route;
the three actions are distinguished by a required `operation`
(`correct`, `exclude`, `protect`). The mandatory body members are
`target_ref` and positive integer `expected_revision` in addition
to the operation. For correct, require `replacement` with exactly
`field` and `value`. For exclude/protect require `excluded` or
`protected` respectively, a JSON boolean. Reject unknown or mixed
operation fields. Require session authentication, CSRF and the
Idempotency-Key header. A successful response (200) gives operation
ID, resulting revision and the affected references/invalidation
summary; no queued generation is implied.

Permitted corrections: answer original text (including a textual
choice's displayed words, as a correction overlay, not a change to the
choice or its ID), claim value, memory summary. Text and summaries
must be nonblank strings within the existing domain limits, checked
by the existing Unicode rules. Claim value follows the existing
scalar/string-list schema; no client-supplied status, source, scope or
provenance changes. No correction of skipped/photographic-only
answers into fictional text. Exclude/protect target kinds are asset,
observation, object, topic, answer, claim, memory and request; no
unowned kinds or arbitrary paths. Resolve references in the owner's
active trip and revision, validate scope and permitted target/field
pairs. Inaccessible targets are 404, stale/conflicting actions 409,
malformed envelopes 400 and invalid contract values 422. Use the
existing API error envelope.

Use trips.services.answer_request and the shared request fingerprint.
Owner-scoped lock and receipt lookup precede stale revision rejection;
an identical replay returns the original receipt, changed body under
the key conflicts. A new valid correction appends a versioned operation
record (target, field, original and replacement, provenance, revision,
supersedes link when applicable). A new repeated correction reads the
effective predecessor; no-op requests return a stable receipt without
another revision or operation. Never update historical Answer text,
option labels or evidence. The Answer docstring that says a correction
is a new answer will be reconciled in batch C: the correction is a new
record, not another answer to the same interaction. No schema change
to Answer for that wording. Original quotes remain exactly readable;
a corrected text is separately attributed, never passed off as the
original quotation.

Separate historical validity from current editorial eligibility.
Build reverse dependency edges from source, subject and scope refs,
memory answer/claim/topic/photo links, observation/object and topic
membership/grouping inputs, request source/dependency refs and
downstream snapshots. Traverse transitively with cycle protection.
Invalidated claims, memory summaries and requests cannot leak
corrected/excluded evidence indirectly. Preserve originals and
unaffected material; use owning services for retirement or versioned
overlays rather than deleting records. L2 reuse uses the complete
effective signature (assets, selected analyses, language, allowed
capabilities, prompt/model/configuration and other actual inputs);
an answer correction alone does not force L2 regeneration. Reuse
is permitted only while all relevant inputs still match. No automatic
paid regeneration on a correction.

Protect actual user hero selections from Answer.hero_ref, not context
photos or model preferences. Preserve them across replanning and
regeneration; protection is an asset-level requirement supported by
all relevant selections, not a single current plan. A protect false
operation on that asset explicitly withdraws all existing hero
protections for it; a subsequent actual hero selection establishes a
new protection. Explicit protect true restores protection. Exclusion
of a protected ref conflicts until withdrawal; protecting an excluded
ref conflicts until unexcluded. Indirect invalidation cannot silently
drop protected material: return a blocking diagnostic if a protected
item cannot be used. Exclusion is editorial, not physical deletion.
Correction/exclusion/protection, new revision, invalidation of
current eligibility and stale-job fencing commit atomically.
Publication must use the still-current snapshot; old results remain
historical. Extend trips' revision reasons and phase transition
service rather than bypassing them.

**Amended delivery plan, tests first in each batch.**

A. Corpus projections and source coverage: independent enumeration,
   complete input shape, originals/labels, overlapping topics,
   optional context, historical and missing diagnostics, isolation.
B. Snapshot persistence, write-once constraints, monotonic versions,
   full digest/currentness, A-B-A, concurrent creation and competing
   source mutation (including same-revision memory updates); verify
   the shared writer lock protocol.
C. Correction records, exact envelope, validated field schemas,
   immutable history, owner/revision fence and trip-wide receipts;
   reconcile Answer documentation.
D. Transitive invalidation, unaffected-layer reuse, hero withdrawal
   precedence and late-worker refusal; atomic revision transition.
E. API integration, populated migration forward/reverse/forward,
   ownership/replay and regression tests, architecture and evidence
   records. No narrative or layout.

The first decision is unchanged in direction, but no guarantee of
currency, exhaustive coverage or correct invalidation is claimed
until these tests and the independent review pass. No spending or
live execution is authorized by this design.

## ADR-0047 — PR-16: one pinned global literary plan job

*Status: accepted design; implemented and verified on `b0669a06`; merge gate pending.*

**Context.** PR-15 is merged at `3bf8f707` (ADR-0045/0046).
The L5 global plan needs the whole eligible corpus and its editorial
preferences, not a fresh live query during generation or a template choice.
PR #53 on `tb/pr-16-l5-plan` is the implementation; draft #8 is ignored.

**Decision.** Register `l5_plan` through editorial's app configuration.
Materialize the snapshot under the expected revision at enqueue, and
pin its ID, version, digest, corpus generation, schema version and revision.
The canonical job payload also pins the effective model, prompt, schema,
configuration, assembly and request identity, execution mode, output bound
and response format. Use a fixed JSON-object frame at enqueue, worker and
consumer, not the caller's ambient frame. Current consumption revalidates
the pin and effective execution identity. A worker cannot silently switch
to a later snapshot.

Snapshot schema version 2 accounts independently for evidence targets;
the prompt manifest accounts for all corpus refs, evidence and topic links,
with explicit reasons for omitted auxiliary records. Only pinned selectable
material is usable; diagnostic IDs are not sources. A historical v1
snapshot remains readable but is refused by the new assembly; rematerialize
instead of modifying it. Preserve frozen prompts and contracts. Admission
checks the complete serialized request, output bound and repair allowance;
a no-fit refusal precedes payment, not a silently reduced corpus.

Hold the trip-before-job acquisition and publication fences together for
validation and persistence. Take the limiter place before the short
payment-admission transaction; recheck acquisition, revision, corpus and
execution identity, accepted-result eligibility and attempt count, then
reserve with the fences retained. Recheck before committing L5 admission;
release database locks before transport. Recheck acceptance after counting
so settlement by a predecessor cannot create an unauthorized new attempt.
For different L5 identities on the same trip, use the existing
`running_before` retryable wait. The established revision conflict uses
`expected_revision` at payment admission, not `job_revision`.

**Consequences.** A stale snapshot or changed effective configuration
makes the result historical. The conservative byte bound is not a
provider-measured context limit. Serialization is lease-scoped and does
not cancel an already dispatched provider request. No new semantic role,
writing or layout is introduced.

## ADR-0048 — PR-16: immutable accepted input identity and reuse

*Status: accepted design; implemented on `b0669a06`; merge gate pending.*

**Context.** An accepted plan is a structural editorial result of exactly
one pinned input. It must remain readable after subsequent changes, without
becoming eligible for the new input or causing duplicate expenditure.

**Decision.** Persist `EditorialPlan` and ordered `EditorialUnit` rows
atomically. The plan holds the snapshot FK and complete pin, effective
execution identity, canonical input hash, accepted output and gateway call
IDs. The unique input hash enforces the logical result identity in the
database. Unit positions and local IDs are unique; unit and text local
IDs share the batch B collision check. The database checks the unit set
against the accepted document and rejects partial publication.
Written-once triggers forbid updates and standalone deletion of accepted
plans/units; project deletion is permitted. Check the existing accepted
identity before a paid attempt; reuse it for duplicate delivery.
Currentness is an eligibility check, not an update to historical rows.

**Consequences.** The committed checkpoint can survive a failed publication;
a later acquisition can apply it without another call. Competing deliveries
of one logical job share its job key; the database uniqueness constraint
also protects the result. The guarantee is not exactly-once provider spend
across a crash before the checkpoint. Migration
`editorial/0003_editorial_plan.py` adds the tables without a backfill.
The populated reversal test preserves the preceding snapshot records,
not the removed plan tables.

## ADR-0049 — PR-16: bind the checkpoint to the validated gateway response

*Status: accepted design; implemented on `b0669a06`; merge gate pending.*

**Context.** A successful call's UUID and fingerprint identify the request,
not the response document. Structural validation alone cannot distinguish
a substituted but valid answer from what the gateway accepted.

**Decision.** At successful L5 settlement the gateway records a SHA-256
digest of the actual validated JSON answer, canonicalized with sorted
object keys, compact UTF-8 serialization and preserved array order.
The ledger keeps the digest, not response text. A separately committed
job checkpoint holds the identity, document, successful call IDs and
canonical response digest. At both checkpoint and application, validate
the structure under the publication and acquisition fences and verify
the gateway's authoritative call provenance (job ownership, operation,
effective request fingerprint/versions and successful status) and digest.
At application also recheck the checkpoint's stored digest.
Changing both checkpoint text and its own hash does not suffice.

**Consequences.** Reclaim after checkpoint or publication reuses the result
without another payment. A successful response lost before the checkpoint
cannot be reconstructed from its digest; the existing `result_accepted`
pause refuses automatic repayment. Only explicit `budget_accept`
authorization followed by resume permits another paid attempt within the
existing cap. Migration `gateway/0003_response_digest.py` adds the digest
column without historical backfill; old blank digests cannot authenticate
an L5 checkpoint. The populated down/up test preserves call metadata
but does not recreate a removed digest.

## ADR-0050 — PR-16: protection remains; representability decides coverage

*Status: accepted R1 ruling; implemented on `b0669a06`; merge gate pending.*

**Context.** ADR-0046 protects real user selections and explicit flags.
The frozen L5 plan contract cannot substantively express every protected
kind or every instance of a kind. Forcing an invented unit, request or
story to satisfy a flag would violate the contract and the evidence.

**Decision.** Keep every protection in the snapshot; an explicit exclusion
of any protected ref is forbidden. Mandatory output coverage applies only
to representable protected material. Assets need an actual selected photo
request and unit source, not a metadata mention; a wordless answered
hero choice is covered through its actual hero. Substantive original or
corrected story words can supply story coverage; context-photo labels and
declined or wordless non-hero answers do not become recollections. A
protected visual request must be selected; a text request which the plan
cannot express as a selectable visual need not appear. Protected memories
and claims need substantive story use, not metadata alone. Optional
observation, object and topic protections remain in force without requiring
output presence. A protected memory can use substantive original answers
or the memory itself, but not a wordless original answer as story proof.
Event-photo membership is reciprocal evidence; context photos do not
become event evidence. Cross-topic editorial arrangement is legal.

**Consequences.** Omission of unrepresentable protected material is not
withdrawal of protection, and never authorizes its exclusion. The frozen
schema is unchanged. The deterministic validator distinguishes selected
dependencies and explicit omissions, checks only pinned selectable refs
and capability roles, and preserves meaningful unit order and photoless
stories. No layout or invented evidence is required to meet coverage.

## ADR-0051 — PR-16: structural acceptance is not a factual or literary verdict

*Status: accepted design; implemented on `b0669a06`; merge gate pending.*

**Context.** Schema validation, referential integrity, scoped evidence,
protected coverage and provenance are machine-checkable structural facts.
A valid plan can still contain an inaccurate statement or poor prose.

**Decision.** Persist `structural_status` and `acceptance_limit`, not a
claim of factual verification or literary merit. The batch B
`ACCEPTANCE_LIMIT` is carried through persistence and the runner result:
an empty problem list only establishes structural acceptance. The offline
PE-13 and PE-14 development cases and PE-15 holdout pin the deterministic
parts of the evaluation: protected hero and photoless story, sparse input
and omission reasons with capacity bands, and cross-topic memory with
contradictory uncertain evidence and no forced event. Separate semantic
review must assess the factual accuracy, meaningful prose and literary
quality; these tests cannot establish them.

**Consequences and evidence.** The confirmed A1–A7 amendments and R1
coverage ruling are recorded in PROGRESS.md; the code and test reviewers
closed A–D. The Lead reported 248 selected L5/gateway cases passed on
`7bceef2c` and, after the cross-layer admission conflict correction,
463 passed on `b0669a06` across the nine files named in PROGRESS.md,
with both Ruff checks clean.
CI run 48938293910 on `7bceef2c` found four L1/L3 conflict-payload
regressions; `b0669a06` corrected the payload without changing the locks
or regression assertions. Run 48939901383 on `b0669a06` is verified
green in all six jobs. No live calls, frozen baseline modifications or
new historical-data backfill. The full suite was not rerun locally for
batch E.

**Gate.** PR #53 remains draft, on the same branch and base. The batch E
records head `db11f4f8` passed all six jobs of CI run 48947309873:
engineering-kit, security, test, secret-scan, lint and docker (verified).
The review requested four records-only corrections, which have their own
CI and rereview before the Lead's merge decision. No local test rerun is
required for the documentation-only correction.

**Amended (2026-12-12, records review).** ADR-0047 … ADR-0051 remain
assigned to PR-16. The former reservations of ADR-0050 (graphics, PR-21)
and ADR-0051 (art provider, PR-22) are explicitly reassigned to ADR-0054
and ADR-0055 respectively. ADR-0053 remains reserved for topic templates.
The PROGRESS.md index uses the same numbering; the later lanes must use
these assignments at integration.

## ADR-0052 — PR-17: ordered unit writing with batch preflight and authenticated checkpoints

*Status: accepted design; implemented, A–D closed at `1df09702`; merge gate pending.*

**Context.** PR-16 is merged at `8e647065` (#53; final PR head
`2d52ad8d`, CI run 48949358884 green). Writing is the next operation of
the same L5 role, not a new semantic layer. Its implementation is draft
#54 on `tb/pr-17-l5-write`. Retain the numbering reservations recorded
in ADR-0051: 0053 topic templates, 0054 graphics, 0055 art provider.
The remaining four writing decisions therefore use 0056–0059.

**Decision.** Generate sequentially, one call per nonempty planned unit.
Reuse the pinned projection and manifest, relevant original evidence,
neighboring intents, voice and deterministic motif history. Pin the
plan, unit, assembly, model, prompt, schema, execution configuration,
output allowance, format and band configuration. Include the unit
selector in the actual gateway fingerprint. Preflight every nonempty
unit's full serialized request, output allowance and repair reserve
before buying the first. Empty units complete locally in their planned
positions without any call ID.

Register the operation through editorial's app configuration; use
trip-before-job locks, current-plan consumption and acquisition fences,
and the existing admission transaction after the limiter. Keep each
validated unit checkpoint separately, bound to unit identity, request
fingerprint, canonical response digest and successful gateway call ID.
The Lead's local batch C tests exposed a production defect:
`gateway/completer.py` previously recorded canonical response digests
only for `l5_plan`; successful `l5_write` settlements had no digest,
making writing checkpoint authentication impossible. Batch C fix
`802a45c4` extended the same settlement digest recording to `l5_write`
without weakening gateway verification.
Authenticate the ordered prefix before skipping payment or rebuilding
motif history. The pending request identity binds the prefix before
purchase. Refuse out-of-order or substituted checkpoints; never derive
new payment identities from altered input. Reconstruct incrementally,
one assembly per unit per recovery pass. Historical requests use their
recorded admission limits; current limits govern prospective purchases.
Admission ceilings are not logical payment identity.

**Consequences.** A crash after a committed checkpoint does not require
repayment of that unit. An accepted answer lost before checkpointing is
not recoverable from the ledger's digest: `result_accepted` pauses the
job and explicit `budget_accept` plus resume is required for another
attempt within the cap. No-fit is an explicit unpaid refusal; the byte
bound is conservative, not provider-measured. Serialization of different
inputs is lease-scoped, not cancellation of dispatched requests. The
17-unit fitting assembly-count regression bounds work across the run;
maximum-size timing has not been measured. W1–W4; ADR-0047/0049.

## ADR-0056 — PR-17: accumulated actual protected coverage before settlement

*Status: accepted design; implemented at `1df09702`; merge gate pending.*

**Context.** Two units can share responsibility for a protected source.
Validating each against the original plan alone lets both omit it, so
a manuscript may become irreparably incomplete after successful
settlement of all units.

**Decision.** Validate schema, one block per expected spec, authorized
sources and visuals, scopes and storable nonblank text. Derive canonical
component metadata only from the host plan. Recalculate representable
protected coverage (ADR-0050) using authenticated earlier actual block
citations, the candidate unit's actual citations and remaining planned
coverage. If the candidate loses required coverage, refuse it before
successful settlement; the existing gateway permits at most the initial
attempt and one bounded same-layer repair. Recheck at checkpoint and
complete publication. Keep the raw response unchanged; acceptance
metadata is derived separately. Record capacity-band measurements and
out-of-band findings, or an explicit unmeasured finding when no range
was supplied, without truncation or paid repair on that basis alone.

**Consequences.** The shared-protection runner regression exercises two
omissions and repair at the offending unit before checkpointing
(`tests/test_l5_write_runner.py::test_accumulated_protection_repairs_last_omission`).
Structural coverage does not establish semantic truth or literary
quality. W5/W6 and R2; ADR-0050/0051.

## ADR-0057 — PR-17: L5-specific verbatim quotation semantics

*Status: accepted R1 ruling; implemented at `1df09702`; merge gate pending.*

**Context.** L5 quotations must preserve authored original words, not
normalized variants, corrected text, selected option labels or passages
assembled from separate evidence. A display label is not an utterance.

**Decision.** Require `exact_quote=true` for T06/T08 and validate any
other block marked as an exact quote. Require a contiguous,
character-for-character passage in an eligible cited original as
stored, with factual scope and source authorization intact. Follow
explicit original-answer dependencies through claims and memories;
do not expose diagnostic-only originals. An impossible required quote
blocks preflight. The existing `contracts/quotes.py` and its other
callers remain unchanged.

**Consequences.** Exact quote checking is deterministic, including
Unicode, spacing and original-versus-corrected distinctions. It does
not verify arbitrary claims, inferred feelings or sensory details in
unmarked prose. PE-16 and the negative quote/authorization tests pin
this boundary. W5 and R1.

## ADR-0058 — PR-17: immutable manuscript identity, reuse and downstream isolation

*Status: accepted design; implemented at `1df09702`; merge gate pending.*

**Context.** Accepted writing is a downstream result of one current
plan and writing configuration. Repeated delivery, including equivalent
legacy job payloads, must not buy another manuscript or unfinished
prefix; writing must not invalidate the very plan it consumed.

**Decision.** Under the trip lock allocate monotonic per-trip manuscript
versions with UUID identity. Enforce independent accepted-input
uniqueness in PostgreSQL (trip, plan and effective writing/band pin,
normalized input identity and input hash). Keep the oldest equivalent
job authoritative across pause, failure and reclaim; other jobs wait
or reuse an accepted manuscript without payment. Publish the immutable
manuscript, ordered blocks and host-created T01–T10 catalog requests
and components atomically, with database-enforced block/spec uniqueness
and deferred completeness. Freeze content and provenance, while allowing
legitimate catalog lifecycle transitions. A failed publication preserves
previously committed checkpoints. Owner-scoped previews escape generated
text; historical versions are readable but never substitute for current
eligible content. Canonical unit refs are owner/trip/revision scoped.

Exclude downstream L5 text outputs from upstream corpus projection,
independent expected-ID enumeration and generation invalidation;
retain upstream host-created T requests. Current eligibility requires
the pinned plan and writing configuration, not mere historical existence.

**Consequences.** Publication leaves snapshot digest, generation and
plan eligibility unchanged. Different accepted input creates a new
version; equivalent work does not. Migration
`editorial/0004_manuscript.py` adds new tables/triggers without a
historical backfill. The populated reversal removes the added manuscript
and linked catalog rows, preserves the preceding plan, and forward
recreates the schema. Tests exercise precise database refusal names,
partial-publication rollback, lifecycle, identity and currentness,
including same-revision mutation and lease expiry during block creation.
W7 and R4.

## ADR-0059 — PR-17: runtime review deferred, offline evidence only

*Status: accepted R3 ruling; implemented at `1df09702`; merge gate pending.*

**Context.** Structural writing acceptance is not a factual or literary
verdict. The frozen review prompt and schema specify a later operation
of the same L5 role.

**Decision.** Leave runtime `l5_review` and the generate/review flow
to PR-18; do not modify the frozen prompt/schema baselines or introduce
another layer. Preserve the structural acceptance limit in manuscript
records and runner results. Replay the authored PE-16 and PE-17
development fixtures and PE-18 holdout, keeping holdout out of tuning.
PE-19 is a development-only offline review-contract fixture: precise
unit/spec/source references, critical invented-quote and missing-story
issues, and repair suggestions. No runtime reviewer call is made.

**Consequences and evidence.** The AC14 partial comparison in
`tests/test_l5_write_evaluation.py` is against the original survey
evidence: PE-16 tests exact words and distinct observation scope;
PE-18 tests adjacent units sharing original recollection without an
event photo. These are authored structural examples, not generated
literary results, comparative quality scores or human judgments.
Separate factual and literary review remains necessary.
The Lead reports 96 write-side cases passed locally at `1df09702`;
both independent reviewers closed A–D. See PROGRESS.md for the test
files. CI run 48968200957 on `1df09702` concluded CANCELLED,
superseded by the records push: five jobs succeeded and the test job
was cancelled mid-run. Run 48968995041 on records head `81a9f8cd`
was IN PROGRESS at the writing of these corrections. The records
corrections commit runs its own CI, whose conclusion the Lead records
at the gate. No final-head green is claimed. Final records review
precedes the Lead's merge decision. No live calls, frozen baseline
edits or new spending authority.

## ADR-0060 — PR-18: whole-manuscript consistency review, not certification

*Status: accepted design; implemented at `6490154c`; merge gate pending.*

**Context.** Per-unit writing acceptance cannot establish consistency
across a book. Valid source IDs do not establish that the text says
what the sources say, nor that it covers a protected story meaningfully.

**Decision.** Run the frozen `l5_review` operation within L5, over the
complete ordered manuscript, global plan and original selectable evidence
from the pinned snapshot. Preserve the coverage manifest, exclude
diagnostic content, and refuse an oversized complete request before
payment. The request identity includes version, canonical manuscript
and plan digests, snapshot/revision/corpus generation and effective
execution configuration. Extend the existing gateway's text admission,
post-reservation acquisition check and successful-response digest
recording to this operation (RR4: gateway extensions).

Validate the schema first, then unit and nullable block locations,
selectable citations and issue-specific evidence. A missing citation
or absent passage may itself be the defect. A protected target must be
anchored directly, through authorized dependencies, or by its exact
ID in the allegation. Refute an invented-quote allegation only when
the identified quote and factual scope can be verified against an
eligible contiguous character-exact original; wording alone is not
proof of attribution. Keep actual-source coverage checks independent
of the model's issues. Deterministic critical defects block even an
empty issue list. Preserve the reported severity, but unsupported_fact,
invented_quote, scope_error, contradiction and missing_protected have
critical effective severity. The remaining frozen codes are repetition,
voice, visual_duplication and generic_filler; their critical findings
also block, while exact repetition alone does not disprove an intentional
motif.

**Consequences.** A valid critical finding is not a malformed answer to
repair away. The record distinguishes structural acceptance, effective
blockers and human approval. PE-19/20 are development fixtures and
PE-21 is holdout; scripted replies prove handling, not actual model
detection of false chronology or literary faults. AC14 semantic
detection and original-answer comparison remain real/manual QA;
G4 remains human review of the complete book. No frozen contract
change, extra semantic role, live call or quality certification.

## ADR-0061 — PR-18: version-bound review and immutable repair lineage

*Status: accepted design; implemented at `6490154c`; merge gate pending.*

**Context.** A review of one manuscript cannot authorize another,
and downstream production eligibility must not be required to read
the draft that needs review.

**Decision.** RR4 (review and repair lineage): keep immutable reviews bound to
the exact manuscript's accepted-input identity, actual request fingerprint, canonical response
digest and successful call UUID. Persist authenticated raw output and
structural acceptance. A rewrite consumes the allocated allowance and
pins the parent and accepted review identities; include their actual
text and findings in its request. Under the trip lock publish a new
monotonic immutable manuscript version, retaining earlier records and
the accepted-input uniqueness constraint. Preserve unaffected protected
text using actual-source and scope anchoring, and retain unresolved
critical issues when their issue-relevant content did not change.
Presentation metadata and citation order alone do not repair a fact.

Separate current draft consumption from production eligibility:
the latest current draft may enter review before clearance exists.
Downstream catalog resolution requires an authenticated current clear
review of that version and whole-manuscript component/request lifecycle
eligibility. Review admission and publication recheck and lock that
lifecycle under the trip fence. Exclusion, rejection or inactivity
cannot be ignored merely because L5 output is outside the upstream
corpus projection.

**Consequences.** History is readable explicitly as archive, not as
eligible production input. Ordinary preview hides ineligible blocks
and retains stored review warnings without implying clearance.
Migration `editorial/0005_review_lineage.py` adds review and allowance
records, independent review-input and generation/round uniqueness,
immutability and replacement-lineage constraints; no historical backfill.
The populated reversal pin preserves manuscripts while removing the
review lineage schema. Exact SQLSTATE and constraint-name pins exercise
the independent constraints. Review-before-eligibility avoids a circular
dependency.

## ADR-0062 — PR-18: bounded revision and authenticated recovery

*Status: accepted design; implemented at `6490154c`; merge gate pending.*

**Context.** Repeated delivery, a lost acquisition or a rejected
review must not expand the automatic revision budget or create new
logical payments.

**Decision.** One automatic rewrite round per generation lineage
(RR1), with the existing default of two attempts per logical call
including bounded repair. Reserve the unique generation/round allowance
transactionally before enqueueing; its immutable writing identity is
reused on retries. Preflight the complete writing batch and prospective
replacement review before purchasing unpaid work. Re-review every
replacement. Clear review, unchanged content, repeated unresolved issues
or exhaustion end the loop; remaining critical findings are an explicit
blocker. No automatic human or PDF approval.

Use trip-before-job fences, oldest equivalent unfinished work and
lease-scoped running-before serialization. Record pending request
identity before payment. Commit the authenticated review checkpoint
before publication; on recovery revalidate logical input, actual request
fingerprint, response digest, successful call and acceptance under the
historical admission limits. Admission-only ceilings are not payment
identities. Hold the predecessor acquisition through the successor
allocation and durable link commit. Recover committed links by
authenticating the historical parent and allocated successor, including
when the successor has published before the predecessor finishes.

**Consequences.** A checkpoint survives expiry during publication;
a former acquisition cannot allocate another paid-capable successor.
An accepted settlement lost before its checkpoint pauses as
`result_accepted`: a digest cannot reconstruct the answer, and explicit
`budget_accept` plus resume is necessary to authorize another attempt
within the cap. No automatic repayment or cancellation of dispatched
transport. The conservative byte envelope is not a provider measurement.
The scripted runner regressions exercise false settlement substitution,
reclaim, races, lifecycle fences, shared protected coverage and bounded
revision. Model detection ability and literary success are not proven.

## ADR-0063 — PR-18: generation receipts and durable fenced transitions

*Status: accepted design; implemented at `6490154c`; merge gate pending.*

**Context.** Generation crosses several durable jobs; a worker death
between stages or a repeated consent click must not duplicate accepted
work or reset a spent round.

**Decision.** One generation row per trip/revision/corpus generation.
After owner checks, use the existing receipt-first `trips.answer_request`
pattern for explicit consent and generation. Interview closure is
explicit; check pending protected extraction and pin the snapshot in
the same trip transaction as the first plan allocation and receipt.
The reconciler advances the persisted plan, writing, review, rewrite,
re-review and ready states; allocation and link commit together.
Authenticate the accepted predecessor and the durable D successor
link even before a predecessor's terminal result is recorded. Keep
cancellation, budget pause and job retry on the existing stage.
A retryable allocation boundary preserves the predecessor and the
allowance; capacity restoration or a reversible fence failure is
handled by explicit boundary retry, not restarting paid work.
Permanent supersession by a distinct newer manuscript under the same
fence is terminal stale; refuse same-fence generation and ineffective
restart controls. Changed material permits a fresh pinned lineage.
Reconciliation tolerates deletion racing the trip lock.

**Consequences.** Migration `editorial/0006_generation.py` adds the
generation row and version-bound acknowledgement fields, with a
populated reverse/forward test and no backfill. RR2 (versioned API URLs):
POST `/api/v1/trips/{id}/generate` and GET `/api/v1/trips/{id}/publication`
accept both slash forms without redirects; mutation receipts,
owner authorization and CSRF are preserved. Status GET never allocates
work. The owner UI offers consent, bounded-backoff progress, retry of
only the failed step or allocation, and escaped current/archival
preview. Tests exercise every successor boundary, concurrent keys,
capacity recovery, permanent supersession, deletion and read-only
status; the final-head results belong to the merge gate.

## ADR-0064 — PR-18: acknowledgement is not proof approval

*Status: accepted design; implemented at `6490154c`; merge gate pending.*

**Context.** A structurally clear review allows a manuscript to be
read and acknowledged, but does not establish factual truth or artistic
quality, much less approve an unrendered proof.

**Decision.** Store acknowledgement only after explicit owner action,
current revision and exact clear reviewed manuscript/version identity
checks under the generation fence. Bind it to the accepted review,
not merely a trip or job. Use receipt-first idempotency, session
authentication and CSRF for both URL forms. A replacement or stale
input invalidates current acknowledgement; a replay of the historical
receipt does not confer current approval. Distinguish manuscript readiness,
warnings and ordered manuscript sections from PDF generation, page
ordering, art/print checks and PDF-proof approval.

**Consequences.** No model self-certification or PDF approval is
created by manuscript review or acknowledgement. Independent owner/CSRF
and stale-version tests pin the mutation. The actual book, rendered
pages and proof approval belong to later PRs. AC14 real/manual
semantic QA and the human G4 rubric remain separate gates; G1 live L5
and G2 real-trip evidence are not run here. See PROGRESS.md for the
separate targeted counts, exact-head CI evidence and outstanding
verification. Reservations ADR-0053/0054/0055 remain untouched.

## ADR-0065 — PR-19: versioned capability metadata and cache identity

*Status: accepted design; batch A closed at `46dccf5e` (both reviewers MERGE); PR #56 merge gate pending.*

**Context.** The pinned 39-type component registry describes what a
component means. Descriptive prose is not an executable production rule;
an available producer alone does not establish evidence or actual content.

**Decision.** Read the pinned `components.json` unchanged. Keep separate
versioned capability metadata in `catalog/capabilities.py`: exact types,
roles, origins, production routes, typed payload fields and template
ownership. Distinguish configured capability, sufficient evidence and
actual validated content. Default configured mode is text only;
configuration of further production modes belongs to their own PRs.
Validate the metadata against the frozen registry and payload schema.

Canonical cache identity binds trip, revision, corpus generation, type,
role, origin, canonical subject/scope, typed payload, visual instructions,
source/dependency references and transitive evidence content hashes,
registry and payload-contract digests, capability and production versions,
and effective server-computed configuration digest. Normalize UUID
references and reject duplicate canonical keys, missing direct evidence
hashes and malformed digests. The effective configuration includes the
consumed aspect, dimensions and provider/model options, not credentials.
The knowledge owner authenticates the closure (ADR-0067); the hash alone
does not authorize reuse across trip boundaries.

**Consequences.** All 39 types have explicit, testable capability
metadata. `tests/test_catalog_capabilities.py` pins the type census,
origins, canonicalization and independent identity mutations. No change
to pinned descriptive data, no production implementation or layout
evaluation is implied by capability metadata. See PROGRESS.md for the
Lead's counts and the merge gate.

## ADR-0066 — PR-19: lifecycle transitions, exact constraints and immutable lineage

*Status: accepted design; batch B closed at `9ef10559` (MERGE after three rounds); PR #56 merge gate pending.*

**Context.** An accepted request or literary review is not an actual
validated component. Operational state changes must not invalidate the
upstream plan which requested that production. Failed work and replaced
content require durable history rather than overwriting evidence.

**Decision.** The complete permitted ordinary transition matrix is:

| From | To |
|---|---|
| candidate | approved, excluded |
| approved | queued, excluded |
| queued | ready, failed, excluded |
| ready | excluded |
| failed | queued, excluded |
| excluded | candidate (authorized reactivation only) |

All other transitions are refused. Server lifecycle services hold the
trip/revision fence and append sequential events. Queue admission pins
the production input identity; publication refuses a changed identity.
The current attempt must own the request and actual content must satisfy
its type/origin, hash, measured physical properties, source identity
and provenance. Server-generated storage keys are used; completion owns
its outer transaction to avoid orphaned files on a subsequent rollback.
Ready is not accepted review. The one-to-one request/component link is
preserved: failed attempts remain in immutable history; replacement of an
excluded produced request creates a candidate successor and a durable
lineage link, not an overwrite of the predecessor. Authorized
reactivation cannot evade a replacement link. Managed and lineage-linked
requests cannot change trip or revision.

Enforce exact type/origin combinations in the database, candidate initial
state, matching event chain, attempt/request ownership, immutable
history and linked ownership. Permit authorized trip cleanup. Legacy
queued rows with no events can be excluded without fabricating a failed
attempt, then reactivated by the owner for a fresh admission. Legacy
rows are readable without implying validation. Ordinary production
status changes are not corpus changes; exclusions/reactivation,
dependency and evidence changes retain semantic invalidation. L5 text
remains downstream of the upstream corpus projection.

**Consequences.** Catalog migrations `0002_lifecycle`,
`0003_lifecycle_integrity` and `0004_lineage_ownership` add history,
production records and replacement lineage, admission pins, exact
constraints and ownership guards. The Lead corrected the lone-dollar
tag in 0003. No fabricated backfill; reversal removing the new schema
loses its admission, validation and replacement lineage and cannot
silently reconstruct them. The populated linked-manuscript reversal,
database SQLSTATE/constraint pins, transition matrix, stale admission,
concurrent completion, outer-transaction refusal and snapshot/plan
invalidation are covered by `tests/test_catalog_lifecycle.py` and
`tests/test_l5_manuscript.py`. Counts and gate in PROGRESS.md.

## ADR-0067 — PR-19: knowledge-owned materialization evidence authentication

*Status: accepted design; batch C closed at `b02b5e7f` (MERGE after a fix round; architecture green); PR #56 merge gate pending.*

**Context.** A reference that resolves is not proof of the requested
fact or of usable production. An old production's stored metadata may
outlive the evidence that justified it.

**Decision.** Extend the knowledge service's ownership of semantic
validation; register its read/authentication boundary with catalog.
Catalog owns lifecycle and production records, trips owns verified
original files; use public services, not cross-module model imports.
Reuse the existing editorial currentness/correction graph and
scope/quotation checks. At queue admission AND completion authenticate
the same current, canonical transitive evidence closure. For dependent
production, recheck current inputs and cache identity, actual stored
bytes, physical properties and eligibility, not just historical
ProductionRecord metadata. Missing/substituted originals, obsolete or
corrupt dependencies, unauthorized scopes and dependency cycles fail
closed.

Bind factual claim predicate and value, nested sources, units,
comparison basis, periods and subject/scope to the requested fact;
contextual photos may illustrate a memory but may not substantiate
episode-specific facts. V05 identity_known is not consent; V02 bbox
alone does not substantiate a verified alpha mask; V11 node IDs alone
do not establish schematic relations. Validate endpoints and confirmed
process ordering and refuse unsupported inferences. When the frozen
schema cannot express required evidence (including missing measurement
periods or consent), report unavailable rather than invent defaults.
Reject unresolved placeholders at materialization, not legitimate
conditional L3 request creation. Template-owned decoration is not
factual materialization.

Preserve exact L5 quotations, protected heroes, the current clear review
and component lifecycle eligibility fences, and downstream-text
exclusion from upstream corpus invalidation. Legacy reference
readability never implies production readiness.

**Consequences.** `tests/test_materialization_evidence.py` pins nested
predicate/value/scope/measurement checks, contextual versus event
evidence, masks (including a different valid transparent PNG),
schematic relations and ordering, placeholders, actual missing/substituted
originals, changed or missing/corrupt dependent production, protected
heroes and changed admission inputs. `tests/test_l5_manuscript.py` pins
review-gated admission/completion and invalidation. The frozen
`tests/test_architecture.py` module map remains in force. This is
structural evidence authentication, not completion of AC15/16 or
certification of semantic quality, art or layout.

## ADR-0068 — PR-19: durable refused-photo admission and unpaid recovery

*Status: accepted design; batch D closed at `3c594337` (FIX round 2, then both MERGE); PR #56 merge gate pending.*

**Context.** The non-retryable provider refusal used to depend in part on
best-effort analysis failure recording, which can fail or be fenced
by a changed revision after settlement. Manual retry and competing jobs
could therefore buy another attempt for the same photo.

**Decision.** RS2 uses durable gateway settlement as the authority.
Bind refusal to trip, canonical upload reference and original content
digest, independently of revision or configuration. Legacy blank
identity settlements retain their original job/upload binding, without
fabricated hashes. A settled provider refusal is distinct from a
transient error, unresolved paid ambiguity, budget pause, or admission
contention. Refused photos leave outstanding paid work but still block
the L1 barrier if no accepted analysis is available. Enforce across
manual retry, fresh allocation, resume/redelivery and worker execution;
the transport boundary always rechecks refusal after the limiter and
the reservation, with no paid transport under trip locks.

Serialize same-photo admission across logical jobs through the durable
reservation and database partial uniqueness. Keep the same slot through
invalid initial settlement and its repair; atomically transfer the
repair reservation only to its owning logical invocation. Expiry bounds
abandoned ownership; a superseded repair cannot proceed. Preserve
unresolved charged UNKNOWN as a separate block across competing jobs
until explicit operator budget resolution. Do not silently retry or
release uncertain charges.

Unpaid checkpoint recovery is not paid admission. Allow a valid
server-owned successful checkpoint to recover under its current input,
call and response authentication even when a competing job has since
refused the photo. Revalidate at the worker; no exception to the paid
transport refusal fence. Historical successful settlements lack
response digests: the compatibility path authenticates the successful
call, exact request/job binding and server-owned checkpoint, but has an
explicitly weaker guarantee, not independent authentication of the
historical response bytes. No reconstructed answer from a digest.

**Consequences.** Gateway migrations `0004_photo_identity` and
`0005_photo_repair` provide stable identity and durable repair-slot
ownership. The Lead verified the 0004 ↔ 0005 walk both ways.
`tests/test_l1_refused_admission.py` pins settlement-before-recording
worker death, revision/configuration changes, allocation/retry/resume/
redelivery, competing jobs between initial settlement and repair,
unresolved ambiguity and operator resolution with real BudgetGuard,
and unpaid recovery after competing refusal with no additional
transport. `tests/test_gateway_record.py` pins database reservation
uniqueness. RS1 (interview admission debt) is outside scope. Non-blocking
follow-up for a later small PR: add the abandoned-repair expiry sequence
pin (expiry → competing admission → superseded repair rejected);
not implemented here. No live calls.

## ADR-0069 — PR-19: observational reachability and a single settlement census

*Status: accepted design; batch E closed at `4bbe3a3e` (both reviewers MERGE after round 2); PR #56 merge gate pending.*

**Context.** The catalog needs a read-only account of what evidence and
configured capabilities exist, before actual artifact production or
template evaluation. Separate reads of a settling attempt can falsely
report no admission block even though the photo was blocked throughout.

**Decision.** Add `catalog/reachability.py` and owner-authenticated GET
`/api/v1/trips/<uuid:trip_id>/catalog/reachability`, in both slash forms.
Use the normal trip-owner scoping and API authentication responses.
Enumerate all 39 types, with configured capability routes, evidence
conditions, missing-evidence diagnostics and recorded-content census.
Supported means at least one configured route has sufficient evidence
for a current request; conditional means configured but lacking such
evidence; unavailable means no configured route or template ownership.
Recorded production history is not a verdict on actual content.

The top-level `evaluated: false` is permanent for this report stub:
reachability, validated production and actual template evaluation are
three distinct things. Do not claim template match, layout fit or
production readiness. AC15/16 are out of scope as completed acceptance
gates. Reuse knowledge-owned predicates and the existing L5 eligibility
fences without creating rows, allocating production, reserving payment
or changing publication/corpus state.

Read permanent refusal, unresolved paid ambiguity and admission
contention from ONE SQL statement snapshot within the read's trip fence.
Reuse its refusal observations (even when empty) for photo coverage,
rather than rereading the ledger. An accepted analysis and a refusal
can coexist; repair ownership is contention, and operator-resolved
ambiguity no longer blocks admission on that account. The census takes
no new settlement-path locks and does not resolve or expire anything.
It is OBSERVATIONAL, not authorization to spend; actual paid admission
must independently recheck its own fences.

**Consequences.** `tests/test_catalog_reachability.py` pins owner-only
access, both URL forms, all types, zero writes by counts and SQL checks,
distinct photo states and deterministic concurrent settlement between
reads. `tests/test_l5_manuscript.py` pins review and publication fences;
`tests/test_surface.py` accounts for the two added routes and the
architecture test is unchanged. No production or template certification.
Known performance risk: recursive evidence authentication under the trip
fence. The Lead's 200-photo, 200-V01-request probe is deliberately a
lower bound without authenticated L1 evidence, not a CI test; environment,
five-run timings and payload size are recorded in PROGRESS.md. Repeat
with authenticated evidence before production deployment. Final CI run
and conclusion belong to the Lead's exact-head gate in PROGRESS.md.


## ADR-0070 — PR-20: artwork production ownership and private publication

*Status: accepted design; batches A–D closed by both reviewers at
`ad719011`; implementation CI 49086020062 green; PR #57 final gate pending.*

**Context.** Producing a representation from the exact selected original
is downstream of semantic selection. The producer must not invent a
new semantic stage, change the selected hero, or publish a component
without the catalog's admitted lifecycle.

**Decision.** Artwork owns the production interface, photos, local
producers, segmentation, independent verification and recovery. Trips
owns authenticated original storage; knowledge owns semantic and spatial
evidence; catalog owns admission, immutable history and publication.
Register verifier callbacks without reversing the module map; catalog
does not import jobs. V01/V07 use the selected photo, V06 the ordered
montage, V10 an anchored detail, V12 the verified real document. V02
is optional local segmentation; no provider call, runtime download or
additional semantic role. The acquisition pins target and effective
configuration, including model and weight identity for V02.

Publish only server-generated private `<trip>/art/<uuid>.png` keys;
never accept client-supplied paths or serve public media. Preparation and
independent raster reconstruction run outside database locks. Admission
and completion hold trip → job → request; the acquisition enters
inside catalog's own durable transaction through `jobs.services.lease_fence`
and checks expiry immediately before commit. No surrounding transaction
around complete. Identical redelivery authenticates the existing output;
changed inputs require authorized replacement, not historical reuse.

**Consequences.** Bounded trip-fenced reconciliation protects current
and historical file references and cleans aged orphan/partial writes.
The separate trip-private segmentation exchange is also reconciled after
the 24-hour grace period, with independent parent and child locks to
protect in-flight work. Tests cover publication/recovery, owner and
revision fencing, expiry, duplicate and changed-input requests, and
abandoned exchanges. The extra real expiry/competing-acquisition test
is non-blocking follow-up, not a claim of a completed pin. No spend.


## ADR-0071 — PR-20: immutable downstream ProductionVerification

*Status: accepted design; batch D closed at `ad719011`; final gate pending.*

**Context.** A raster's output and transformation proof are downstream
facts, not new semantic evidence. Writing them to ordinary Evidence or
changing the semantic corpus would invalidate an upstream plan and
manuscript for no semantic reason.

**Decision.** Catalog's `ProductionVerification` is the immutable
verification record for an admitted request and revision, binding corpus
generation, admitted key, request and semantic digests, exact ordered
original/proxy hashes, effective configuration, measured transformation
manifest, output digest, producer/verifier versions and V02 mask digest
and bytes. Independently reconstruct the proposed output before first
admission; authenticate the immutable proof and actual stored bytes at
completion, reuse and downstream dependency consumption. Interrupted V02
reconstructs from its authenticated pinned mask, not a new inference;
fresh production must match the requested effective configuration. Human
review of that exact mask is independently mandatory. Legacy history
without a local proof is not silently upgraded to verified local output.

No ordinary Evidence rows are created by production; the knowledge
corpus projection remains untouched. Upstream snapshot, plan and
manuscript remain current if their inputs remain the same. Recursive
authentication of dependencies under the trip fence carries a cost;
each verification is bounded and does not perform unbounded raster
processing or inference under those locks.

**Consequences.** Catalog migration `0005_production_verification` is
additive with no backfill; ownership/immutability constraints protect
the proof and require it for new local production history. Reversal
drops downstream proofs and private mask bytes but preserves requests,
files, components and prior production history. Reapplying cannot
recertify the surviving versioned local productions; they fail closed
and need owner-authorized replacement. Lead walked 0004 ↔ 0005 on a
populated lane. Regression pins are in `tests/test_artwork_production.py`
including the populated reversal and upstream preservation test.


## ADR-0072 — PR-20: EXIF-oriented coordinates and named resource bounds

*Status: accepted design; batches A–C closed; final implementation
`ad719011`; final gate pending.*

**Decision.** L1 normalized XYXY refers to the full EXIF-oriented
analysis proxy, not raw camera coordinates. Authenticate the exact
original and reproduce the upload owner's proxy before cropping;
reject mismatches and corrupt sources. The shared exact rational
coordinate conversion in `artwork/photos.py` governs crop and mask
protection: outward floor/ceil on protected rectangles, exact containing
pixel for focal points (endpoint 1 denotes the last pixel). Never
derive coordinates from prose. Unknown protection preserves the full
original with honestly labeled contain/fallback; never stretch,
upscale or cut a required protected region. Convert verified ICC to sRGB,
or use the explicit untagged policy; preserve transparency on white
for photo outputs. Fixed montage cells and explicit padding, not a
geometry solver. Proof records source/destination rectangles, effective
pixels, orientation and color policy; resolution warnings do not claim
physical print quality.

Named bounds in `artwork/interface.py`:
`MAX_INPUT_BYTES` = 20 MiB per original/proxy;
`MAX_INPUT_PIXELS` = 50,000,000 (50 MP);
`MAX_MONTAGE_CELLS` = 4;
`MAX_OUTPUT_EDGE` = 4096 px;
`MAX_OUTPUT_PIXELS` = 16,000,000 (16 MP);
`MAX_ENCODED_BYTES` = 64 MiB;
`MAX_WORKING_BYTES` = 1536 MiB;
`MAX_ICC_BYTES` = 1 MiB;
`MAX_PROTECTION_BOXES` = 200.
Check bounds before working allocations, charge aggregate montage
working memory, decode sources sequentially, and cap encoded writes.

**Consequences.** Geometry, protection, resource, source/color and
producer regression tests are in `tests/test_artwork_geometry.py` and
`tests/test_artwork_photos.py`. Synthetic production examples exercise
JPEG, PNG and WebP in addition to the geometry fixtures. No generated
content, frozen coordinate contract changes or release quality claim.


## ADR-0073 — PR-20: segmentation license, isolation and honest fallbacks

*Status: accepted design; C and D closed after their review rounds;
final implementation `ad719011`; final gate pending.*

**Decision.** Optional V02 only through an installed trusted local
backend and explicitly approved model/version/weights SHA-256, with
host-reviewed license, attribution, commercial use and redistribution.
The cache is local and outside the checkout; verify the actual weight
bytes, no implicit registration, downloader or network. A confirmed
oriented object box seeds a full-source alpha mask. Independently
check alignment, nonempty foreground/background, nonrectangularity
and protected boxes/focal pixel; keep exact source RGB in visible
pixels and erase invisible RGB in the published derivative. Mask
and output are independently bound, and the retained mask has
mandatory human review. A synthetic backend does not establish
real model quality.

The worker is a separate spawned process; `WORKER_TIMEOUT_SECONDS` = 30,
`WORKER_MEMORY_BYTES` = 1536 MiB, `MAX_WEIGHT_BYTES` = 512 MiB;
apply hard address-space, file-size (64 MiB) and zero core-dump
limits before weight/pixel reads. Parent deadline/kill and independent
child deadline cover interrupted execution. Abandoned private exchanges
are recovered under the trip fence with nonblocking exclusive locks;
an active parent's or child's shared lock prevents deletion. Platform
note: on Windows worker isolation is unavailable and segmentation
fails closed with `isolation_unavailable` (designed behaviour).
The Lead's final local selection observed the Windows isolation
failures; Linux CI on `ad719011` enforces real limits and passed.

**Consequences.** Missing permissions, weights, isolation, anchor or
unsafe mask never become ready V02. A same-source V01 is only a
fallback suggestion; unsafe V10 remains honestly labeled original
fallback, not ready detail. V12 fails closed without verified rights
and full-frame legibility at the requested effective pixels, and
never invents lettering or perspective. Segmentation and production
tests cover timeout, validation, exact focal pixels, configuration,
review, pinned-mask recovery and abandoned exchange protection.
No model was installed or downloaded for this PR.


## ADR-0074 — PR-20: read-only local capability reachability

*Status: accepted design; batch D round 2 MERGE at `ad719011`;
implementation CI green; PR #57 final gate pending.*

**Decision.** Extend the PR-19 observational report to the installed
local routes V01/V07 photo crop, V06 montage, V10 anchored photo
detail and V12 documentary artifact. Knowledge's read-only semantic
prerequisites replace legacy transformation-proof requirements for
these actual producer routes, including bounded source selection,
confirmed detail anchor and protected-spatial checks, and V12 rights
and legibility. The report never invokes a renderer, worker or
provider, creates evidence or validates a layout. Optional segmentation
remains unavailable by default without approved model weights/license
and supported worker isolation; do not infer availability from
historical V02 content. Other unavailable routes remain unavailable.

**Consequences.** Supported, conditional and unavailable retain
their PR-19 meanings; `evaluated: false` and recorded-content census
remain observational, not production/readiness or template-fit
certification. Populated production and reachability regressions
assert real local evidence, disabled V02 and no rendering or writes;
the report retains all 39 types and existing L5 eligibility fences.
Synthetic exported examples are not approval of a real book. Final
CI belongs to the Lead's exact records-head gate.

## ADR-0075 — PR-21: graphics ownership and SVG security package

*Status: accepted design; B–E reviewed at `bb62f8e6`; final gate pending.*

**Decision.** Knowledge authenticates the existing typed evidence; artwork
owns deterministic local SVG generation, preparation, independent verifier
and recovery; catalog owns semantic request lifecycle and private durable
publication. No model SVG, network retrieval, new semantic role or new
runtime dependency. Only art-category keys admit SVG; authenticated
private delivery is attachment-only, nosniff, private/no-store and
restrictive content policy. No caller path or external SVG is trusted.
Use the bounded streaming parser and closed element/attribute/value
grammar in `artwork/graphics/svg.py`; refuse DTD, entities (except ordinary
XML escapes), foreign namespaces, scripts, handlers, CSS, arbitrary URLs,
processing instructions and dangling clip references. Serialize text
structurally under the shared storable-text rule. Only vetted internal
clip IDs are allowed. The bounded proof uses authenticated Noto Serif/Lato
font bytes, actual transformed ReportLab text runs, PDFium glyph extents,
text extraction and text-only reference pixel comparison, not a nonblank
raster alone. Occlusion, substituted font, displacement and overflow
fail closed. White text zones are conservative, not support for arbitrary
backgrounds. No runtime font download or font redistribution.

**Limits.** 256 KiB SVG, 1024 elements, depth 16, 24 attributes/element,
8192 characters per attribute and text bound, 4096 aggregate path commands,
240 mm slot edge, 4096 raster edge and 16 million raster pixels. Existing
PR-20 resource limits still apply. The actual synthetic export is a review
input, not a certification; visual review at full size and reduced size
remains the Lead/owner gate. No production change in F.

## ADR-0076 — PR-21: renderer identity and measurement/anchor authentication

*Status: accepted design; B/C and durable E reviewed at `bb62f8e6`.*

**Decision.** The configuration binds canonical physical micrometre geometry,
viewBox, target mapping (300 ppi for durable graphics), renderer and
serialization version, options, effective styles, font and asset hashes,
installed rendering-library versions, authenticated evidence and request
binding. Independent reconstruction precedes admission; exact effective
identity, immutable proof and actual stored bytes govern reuse. Changed
inputs require authorized replacement. I01 is an exact category or
confirmed numeric scale, label and unit; no inferred sentiment score.
I02 is a vetted pictogram with exact label and verified sensory predicate.
I03 requires an explicit confirmed preference; selection of a photo is
not such a preference. I07 requires 2–8 comparable confirmed measurements
with common predicate, unit, period and basis; signed bars preserve zero
and equality, no invented minimum. Nonfinite values, more than 15
significant decimal digits, absolute values above 10^12, nonzero below
10^-12, and ratios that cannot be drawn faithfully are unavailable or
fall back to text. I09 permits 2–6 distinct subjects with authenticated
qualitative values and explicit qualitative label only.

R21-1: the frozen I04 payload lacks the period/basis contract, and numeric
I09 also lacks complete measurement binding. Both remain unavailable;
no default or inferred period/basis/unit, even if an isolated measurement
proof exists. A versioned measurement-evidence binding is a future owner
decision, not a change to the frozen schemas here. I05 uses the confirmed
oriented bbox of the same subject/scope, exact displayed photo production,
source crop, destination padding, orientation, physical placement and clip.
Require complete visible anchor and safe fixed leader/caption area. A
mismatch or unsafe placement falls back to caption; stale displayed
production or placement cannot reuse a proof. I06 uses ordered authenticated
originals and proxies, bounded deterministic equal-size Pillow samples,
color-managed decoding and median-cut quantization (no dither), rank by
population then RGB. 3–8 distinct swatches; at most 12 sources,
256×256 samples/source, 120 million aggregate original pixels,
240 MiB aggregate original/proxy bytes, plus PR-20 per-source bounds.
The verifier independently recomputes swatches; no emotional interpretation,
new Evidence or weakening of the legacy measured_palette predicate.

**Consequences.** Exact source/evidence/configuration authentication is
required on consumption; per-verification work is bounded but recursive
dependency authentication under the trip fence carries a cost. No raster
quantization, SVG rendering or inference under the durable lock.
Performance measurement remains a follow-up. Tests pin altered evidence,
version/geometry identity, signed/extreme values, displayed projection
including asymmetric crop/padding/offset, original/proxy tamper and reuse.

## ADR-0077 — PR-21: decoration preparation contract and template-owned z/clip

*Status: accepted design; D round 2 closed; final gate pending.*

**Decision.** D01 arrow, D02 dash, D03 frame, D04 medallion, D05 decorative
stamp, D06 ribbon, D07 texture and D08 separator are versioned locally
authored geometric assets in `artwork/graphics/assets/`, with CC0 license
and pinned SHA-256 manifest covering assets, styles and placements. The
trusted template library supplies template ID/variant/content digest,
placement ID/type/style, physical rectangle, clip and explicit z-order
and overlap permissions. Resolve trusted content anew at preparation and
independent verification; caller-provided geometry or identity assertions
cannot authorize a decoration. Clip actual polygons against the explicit
rectangle or refuse an empty/unsafe result; protected regions cannot be
obscured; only expressly allowed overlaps and unambiguous stacking.
Credential-like stamp compositions, official emblems, seals, signatures
and text are outside the closed vocabulary.

**Consequences.** `DecorationPlacement`, `PreparedDecoration` and
`DecorationVerification` are separate proof values, not semantic
ComponentRequests, not database rows or prematurely persisted PagePlans.
Exact reconstruction from trusted placement content includes checksums,
version, configuration and output bytes. The local proof layouts are
explicitly proof-only, never selectable production templates. Final
template-selection persistence belongs to the later template integration.
Tests discriminate substituted valid asset/style/placement bytes, clipping,
stacking and forbidden credential-like compositions. No external artwork.

## ADR-0078 — PR-21: V11 relation authentication and textual fallbacks

*Status: accepted design; D/E closed at reviewed implementation heads.*

**Decision.** V11 is a bounded non-geographic schematic, at most 12
confirmed distinct nodes and 24 supported edges. Each relation is
authenticated against the current typed L2 link or exact host-verified
schematic_relation evidence, not merely two confirmed endpoints. Fixed
node legend and relation rows; no geographic coordinates, invented route,
distance or arbitrary adjacency. Empty, duplicate or unsupported edges
cannot certify a connected diagram. If relations are unavailable, return
only authenticated textual place names; an unavailable node is not a
license to invent a name. I08 uses 2–6 confirmed distinct actions with
explicitly verified order; otherwise text. Other fallbacks preserve the
confirmed fact or omit unavailable decoration/palette; no speculative
rendering to make a component ready.

**Consequences.** Every edge remains bound to its exact cited evidence.
The durable verifier checks the current relation closure and stored bytes.
Fallbacks are explicit, not disguised ready SVG outputs. The generation
pin includes supported V11 plus a manifest-only empty-edge text variant,
and the signed chart and qualitative comparison.

## ADR-0079 — PR-21: type-specific verification migration 0006 and reachability integration

*Status: accepted design; E round 2 reviewed at `bb62f8e6`; populated
migration walk confirmed by the Lead; the F records review returned
five LOW corrections, applied by the Lead in the records round 2; the
final records gate pending.*

**Decision.** Extend catalog's immutable ProductionVerification with
type-specific diagram bindings in `0006_graphics_verification`, keeping
0005 and its six photographic types, source checks, mask rules and history
immutability intact. Reserved `local-pr21-svg-*` versions require
matching diagram proof in Python and SQL; source-free graphics bind
typed claims/relations, I05 binds displayed production, I06 exact
ordered original/proxy source identities. SVG goes through the same
durable Component/ProductionRecord/ProductionVerification publication
path, not ordinary Evidence. Independently reconstruct outside locks;
complete's durable acquisition uses jobs.services.lease_fence,
trip → job → request, expiry recheck before commit. No semantic corpus,
snapshot, plan or manuscript change; no transport, ModelCall or budget
mutation. Existing aged trip-fenced orphan/temporary cleanup includes
SVG and respects committed references and active workers. Windows worker
isolation remains unavailable by design (fail closed); no segmentation
activation or runtime model install.

Reverse 0006 transactionally suspends only the proof deletion guard
for the deletion of PR-21 versioned proofs and restores it; preserves
PR-20 proofs and immutable production/component/file history. The
restored 0005 local-* reserved-version requirement and Python checks
mean surviving PR-21 outputs are unverifiable, never legacy-eligible.
Reapplying 0006 does not backfill or recertify them; replacement requires
owner authorization. The populated 0005 ↔ 0006 walk was demonstrated by
the Lead. Older checkpoints lacking authenticated digests/proofs cannot
be promoted to new authenticated checkpoints or silently reused as
authenticated ones; this PR does not retroactively authenticate legacy
checkpoints. PR-19's explicitly weaker unpaid recovery guarantee is
unchanged: a server-owned checkpoint with an exact successful-call and
request binding but absent response digests still recovers without
payment (the binding is to the successful call and the exact request,
not independent response-byte authentication).

**Consequences.** Reachability is observational (`evaluated: false`),
all 39 types retained. Installed diagram routes use read-only semantic
prerequisites, I04 unavailable under R21-1, D renderers proof-only,
segmentation conditional on approved configuration. I05 additionally
requires a current reserved SVG production and immutable displayed
placement verification; authenticated legacy raster I05 does not
enable the SVG route. No read invokes rendering, quantization or
inference and no report certifies template fit or readiness.
Durable integration tests cover non-vacuous SQL branch substitutions,
publication/reuse of I01/I05/I06/V11, invalidated placement/relation,
legacy I05 negative control, recovery, upstream invariance and spend.
Final implementation CI 49157370447 succeeded at `bb62f8e6`.
F generation is COMPLETE at the Lead's artifacts commit `6c35b481`:
28 synthetic artifacts through the actual production path; the exporter
sanitizer drops internal storage-key names (the committed manifests
themselves carry no cache_key; the README names the dropped key only to
document the sanitizer) while keeping the evidence digests; gitleaks
clean; the Lead's collect-only 100; records corrections `ce76ad68` and
the records round 2. The exact final records/artifacts-head gate is
pending.
