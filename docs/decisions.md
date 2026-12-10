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

*Status: accepted (PR-06)*

**Context.** Five layers ask a model for JSON. The provider is reached
over a network with a key; a call costs money; an answer can be cut,
malformed or a tool call; a request can be lost after the provider
received it. The owner funded the provider's account and authorized
spending only through named caps. The specification (spec/07) asks for no
retry of the client library, no guessed usage, strict local validation, an
offline mode for the tests and the CI, and a dated snapshot of the models
in place of a table built into the code.

**Decision.**

1. `gateway.complete` is the one completer. A layer hands over a prompt,
   the name of its contract and its own validator, and gets back an answer
   that satisfies all three — or an `ApiError`. A layer never imports an
   adapter, never sees a provider address and never holds a key
   (`gateway.interface`); it takes the completer as an argument.
2. The model configuration is read from the dated snapshot
   `config/runware_models.json`: the handoff's file byte for byte, checked
   by hash, the one file of `config/` that ships in the image. Nothing is
   inferred, completed from a built-in table or routed to another model. A
   model the snapshot does not list is not used; an operation whose setting
   is empty has no model; a process refuses to start on a broken snapshot.
   Its prices and context sizes are the candidate values of the day, not
   measured limits; every row records the version of the snapshot it was
   estimated with.
3. A transport sends one request and returns one answer, or raises
   `TransportError`. It never retries: the client library's own retries are
   off, and there is no second model and no cheaper route.
   `RunwareTransport` is the OpenAI SDK with an explicit timeout and no
   streaming; an image travels as a data URI of bytes the caller gave —
   never an address. `FixtureTransport` is the offline adapter: it answers
   from recorded fixtures, opens no socket, and raises `no_fixture` when
   nothing fits; it never invents an answer. A `TransportError` is a
   category of a fixed list and a fixed sentence: the key, a header, the
   body of the provider and the prompt never reach its text.
4. `ModelCall` is one row per attempt. It is written once as `prepared`
   before the provider is asked — the fingerprint of the request, the
   versions, the model, the price snapshot and an estimate that is an upper
   bound — and settled once, field by field. It holds no key, no prompt
   text, no answer and no image; `error_category` is of a fixed list;
   `actual_cost_usd` stays empty while the cost is not known.
5. The sequence of a logical call. Nothing is written or asked while the
   call cannot be made. The row is written. The guard reserves (ADR-0036).
   One attempt is made with no database lock held. The answer is checked
   for a complete finish, one JSON object, the contract and the layer's
   validator. When it is refused and an attempt is left, one repair is
   made: the same request with the problems added. There is no third call,
   and no repair after a timeout, a lost connection or a 5xx: the fate of
   that call is unknown. Every row is settled with what the provider
   reported, and the guard is told.
6. An estimate is an upper bound and never an actual. Actual usage is only
   what the provider reported; an actual cost is that usage at the prices
   of the snapshot, or a cost the provider returned. Where nothing was
   reported the actual stays unknown, and the estimate is what the budget
   keeps. Token counters stay empty rather than guessed.
7. `LLM_MODE` has two values and no way from one to the other at run time.
   Offline — the default — a completer answers from fixtures and nothing
   of the live transport is made: no client, no socket, no key. Live needs
   the key and a guard.
8. The budget guard and the image call are seams of this record:
   `gateway.interface.Guard` and `Transport.infer_image` exist as
   declarations only, and PR-07 and PR-22 write them.

**Consequences.** A layer is tested with a stand-in completer and works
with the real one without a change; a layer is integrated, not finished,
until the real gateway has run through it. No live call was made under
this record: the live gate waits for a key and an authorized session, and
the parameters the provider accepts (`response_format`, reasoning, the
maximum completion) are probed under a cap and written into a later
snapshot. The estimate of a call with a picture is the planning number of
the specification (2,270 tokens a photograph), not a provider constant. A
lost request stays charged at its estimate until a person ends it
(ADR-0036).

## ADR-0036 — The budget stands in front of every paid call

*Status: accepted (PR-07)*

**Context.** The owner authorized 5.00 USD for the development in all, in
caps per stage (0.25 for PR-07, 0.50 for PR-22, 1.50 for PR-32, 2.00 for
PR-33, and a reserve of 0.75 for documented fixes). The provider bills
independently of the application: a request that timed out may have been
charged. Without one place that decides, every layer would make its own
rule, and a defect in any of them could spend the balance.

**Decision.**

1. `BudgetLedger` is one row: spent, reserved and unknown USD; the counts
   of logical calls, paid attempts and accepted outputs; the tokens the
   provider reported; the same three amounts per stage; `frozen` with its
   reason and the call that froze it. The totals are written as they
   happen, under the lock of the row, and are never recomputed from the
   calls: a deleted trip takes its calls with it, and that frees nothing.
   Money is `Decimal` of eight places everywhere.
2. `BudgetGuard` is the guard of the gateway. `reserve` checks every cap
   in one transaction that locks the row of the ledger and adds the
   estimate of the call to `reserved_usd` — only when all of them have
   room; a refusal changes nothing. `settle` moves the reservation in one
   locked transaction: at a known cost it becomes `spent_usd`; at an
   unknown one it becomes `unknown_usd` and stays charged — a request that
   timed out is never settled to zero. Money moves once per reservation.
3. The caps, in the order they are checked. First what lets a call be made
   at all: spending frozen; `PROJECT_BUDGET_USD` unset, which blocks live
   calls; the stage of the call when stage caps are configured — a call
   that names no stage, or one the file does not know, is refused; the
   price — a call is reserved only at the price of the dated snapshot its
   row carries, so a model or a price the snapshot does not give, or an
   estimate that is not a positive bound, blocks. Then the room, each cap
   against what counts for it plus the estimate: `PROJECT_BUDGET_USD`, the
   stage's cap, `DEV_TOTAL_BUDGET_USD`, `MAX_LLM_CALLS`, `MAX_PROJECT_TOKENS`.
4. A refusal is a 429 that is not retryable, with `pause` true, of one of
   two codes: `budget_exhausted` — the cap and the cause are in its
   details — or `budget_frozen`. The job runner pauses the job on these
   codes (ADR-0034); a person resumes it.
5. An attempt that cost more than was reserved for it is charged in full
   and freezes spending: no new paid attempt until a person lifts the
   freeze. A call of unknown fate is ended by a person only. Nothing here
   releases, moves between stages or resets anything on its own.
6. What a person does is written down. `BudgetDecision` is written only by
   the commands that change the ledger — what was run, about which call,
   the figure, who ran it and why — and no code changes or deletes a row.
7. The limiter is of one process: `MAX_VISION_CONCURRENCY`,
   `MAX_TEXT_CONCURRENCY` and `MAX_ART_CONCURRENCY` paid calls in flight,
   counted apart. A call that cannot get a place at once is refused — 429,
   `busy`, retryable, with `retry_after_seconds` — and not queued: there is
   no bound on how long a queue would wait. The counts are a setting of
   the project, not a claim about the provider's limits; a place taken in
   one process is invisible to another.
8. The commands. `budget_report`: the ledger as numbers (`--json`).
   `budget_reconcile`: lists what a person may reconcile — the frozen
   state, the calls of unknown fate or cost, and those reserved and never
   settled — and writes nothing. `budget_resolve <id> --actual-usd <x>`
   or `--uncharged --reason "<why>"`: ends a call at the provider's figure
   or as not charged. `budget_unfreeze --reason "<why>"`: lifts a freeze.
   A reason that looks like a secret is refused. `gateway_probe --live
   --stage <s>`: per candidate model one tiny text call, one vision call
   with a synthetic picture and one strict JSON call, each a reserved and
   settled call through the guarded completer; it refuses to start without
   live mode, the key, the project budget and a cap for the stage.
   `gateway_probe --offline`: the same three calls over the fixtures, a
   rehearsal that keeps nothing.
9. The jitter of a rate-limit wait comes from the clock of the jobs — the
   system's source — as every other wait of the runner does.

**Consequences.** An unpriced model is not used live: `runware:400@4` is
billed by compute and the snapshot holds measurements, not a price, so a
call to it is refused until the operator supplies an approved ceiling
(PR-22). The charge of the provider cannot be guaranteed to stay under the
estimate of the application; the freeze is what stops the spend when it
does not. A stage that is not named in the caps file blocks its calls, so
a new stage is added to the file by a person. The limiter bounds one
process: two workers may hold twice the places. No live call was made
under this record: the probe waits for a key and an authorized session.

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
   the whole surface of `interview.services` (`__all__`). Every refusal is an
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
   nothing (`none`, `unknown` of L3) is stored as an answer that says so: it
   keeps its id in `option_ids` and stands alone in a multiple choice.
5. Stop and resume. A stop is written before anything else is answered or
   shown: after it, `interaction` shows nothing and `answer` is 409
   `stopped`; a stop that comes again changes nothing; a finished interview
   is not stopped. A prompt that waits stays pending through a stop and is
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

**Consequences.** The six functions are the whole surface PR-12 calls; the
pages stay free of the interview's rules. Duplicate clicks and reloads charge
nothing twice: a prompt is displayed once and a command stores once. The
triggers are specific to PostgreSQL, the database of the project. The tests
walk real photos through the real jobs of L1 and L2 and a plan of L3 against
stand-ins of the gateway; no model is called, and nothing in the module calls
one -- the scheduled boundary of L4 arrives with PR-13.

## ADR-0042 — PR-13: the extraction of a boundary, canonical memories, and the action that waits

*Status: accepted (PR-13)*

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
   transaction that stored an answer that *ended a funnel* or *gave the
   person's own words* (`interview.services._store`: `following is None or
   choice.text`), and the transaction that kept a voluntary story
   (`story()`). A structured click alone -- an option chosen, a photo
   picked -- starts nothing: its answers are covered by the boundary that
   ends their funnel, or by this one when words came with it. The job is the
   durable operation `l4`, asked for inside that transaction
   (`knowledge.l4_job.boundary`); the runner's message leaves at the commit,
   as PR-05 does.
2. What a run covers. Every answer the trip holds that no applied extraction
   lists. The boundary names references only -- `answer:<id>`, and the
   funnel and stage each was asked in -- in the payload of the job, hashed
   into its logical key; identical boundaries are one job. The handler reads
   the uncovered answers back from the store under the trip's lock in a
   short transaction, so a boundary that repeats itself asks once, and a
   boundary after a failed run covers what the failure left.
3. The row. `knowledge.Extraction` is written once (the model refuses, the
   query set refuses, the trigger of migration `0006` refuses again): the
   trip, the revision, the input hash -- SHA-256 of the covered answers'
   references --, the answer references, the prompt and configuration
   versions, the calls (one per chunk), the counts (claims stored, claims
   left out as duplicates, memories created and updated, requests stored),
   the proposed action and its fallbacks, and nothing else. One applied
   extraction per `(trip, input_hash, prompt_version, config_version)`; a
   failed attempt is a row of its own with a failure safe to show, and a
   409 (the revision moved on) keeps no row at all.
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
   `invalid_contract`, never asked again. `exact_excerpt` is word for word
   in one of the answers the claim cites, compared after NFC normalisation
   with every run of whitespace collapsed to one space (`contracts.quotes`);
   the originals are the covered answers -- what the person chose or said --
   so an excerpt of what the person was offered and did not choose cannot
   pass. Event and context photos are real, active photos of the trip, and
   `existing_ref` a memory of this trip in force. A request is checked as
   PR-11 checks a draft (`knowledge.services.request_problems`, producer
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
   fact, one claim, more evidence. A claim that contradicts a claim in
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
8. The state a page shows. `knowledge.l4.extraction_state(trip)` answers
   `{pending, failed, last}`: how many answers of the newest boundary wait
   for an extraction (what the newest `l4` job named and no applied
   extraction lists -- read through `jobs.payload_of_latest`, the one new
   read `jobs/services.py` got), how many wait behind a failed run that is
   still the newest thing that happened, and the state of the last run.
   `answer()` returns it as `job_state` at a boundary and None otherwise;
   `story()` always returns it; a replay returns the first story with the
   state as it stands now -- a reading, not a stored result. PR-11's tests
   that asserted the story answered `{"answer_id"}` alone are corrected to
   the two members.
9. Spending. One logical call per chunk, through the completer the handler
   was given; nothing here builds a transport or holds a key. The answer of
   a chunk is checkpointed with the job (`jobs.checkpoint`) before it is
   applied: a worker that dies between the call and the write is followed by
   a redelivery that reads the checkpoint and pays nothing again. The lease
   is honoured before every call and before every write -- lost, the run
   stops, nothing more is paid, nothing is written by the worker that lost
   it. A refused call -- the budget, the attempts -- leaves the answers
   uncovered and the reason on the row, and the next boundary covers them.
   A group of answers that fits no call is refused `context_exceeded`
   before any call and recorded once, so that it is not asked for again
   under the same versions; the other groups proceed. `knowledge/apps.py`
   gives the registry a maker: the completer of the gateway is built once,
   lazily, at the first job -- never in a web process. Offline it answers
   from fixtures. The handlers of L1, L2 and L3 are not registered on this
   lane.

**Consequences.** The answers of a stage are extracted once, whatever asked
for them; nothing said is lost to a failed call or a stopped interview, and
nothing is paid for twice. The plan in force is read (`planning.in_force`)
and the answers are read through the reference registry, so this module
imports no record of the interview; the pending count therefore counts what
the newest boundary named, and an answer given after it is not counted until
the boundary that ends its stage. Which claims contradict which is decided
by code only where code can see it -- the same subject, scope and predicate
-- and nowhere else. What is PR-14's: the dispatch of the stored actions,
the branches, and the counters the budget holds for them.

## ADR-0044 — PR-15: the complete snapshot, and the commands of the person over it

*Status: accepted (PR-15)*

**Context.** After the interview, L5 plans and writes from "the complete
project snapshot" (spec/01): every id of the corpus, or its explicit
diagnostic; the originals exactly as stored; what the person protects and what
the person excludes; the requests that can still be chosen. The person
corrects a word, takes a record of the trip out of the book, protects one,
and withdraws a protection (spec/02, `POST /trips/{id}/corrections`: the
spec's referenced fact, answer and memory; the photo is this card's own
addition); a change
of the source is a new revision and invalidates what was built downstream,
history retained (spec/01). PR-16 consumes the snapshot; its conventions are
ruled in advance (R2 of the brief): stamped with the trip and the revision,
built per `(trip, revision)`, owners resolved one query per kind, the order
of everything deterministic, `trip_context` a list of answer rows. The
adaptive actions of PR-14 are written in another lane at the same time; the
snapshot needs nothing of their code, and every use the card names for them
(what a proposed action became) arrives at the rebase.

**Decision.**

1. The record. `knowledge.Correction` is one command of the person:
   `correct`, `exclude`, `protect`, `unprotect`, the reference it names, and
   -- with a correction alone -- its words, checked by
   `contracts.checks.unstorable` (the one rule of a storable text, imported
   here through `knowledge.upstream`, the one file the rebase corrects when
   the rule moves to `core.text`). Written once, as every word of the person
   is: the model refuses, the query set refuses, and nothing rewrites it. The
   row keeps `idempotency_key` and `request_hash` as its receipt. What a
   command may name is the matrix of `knowledge.corrections`: a correction
   of an answer, a claim or a memory; an exclusion of those or of a photo; a
   protection and its withdrawal of a claim (the spec's "referenced fact"),
   an answer, a memory or a photo. The spec names the photo for no command:
   the photo of an exclusion, a protection or a withdrawal is this card's own
   addition, kept because the person speaks of photos, not of rows.
   Migration `0007`. Migration `0008` gives the table the trigger of the
   written-once tables: the database refuses an `UPDATE`, and a `DELETE`
   unless the trip of the row is gone. Its own reverse drops only the
   trigger; the reverse of `0007` drops the table, and every command with it.
   The numbers are this lane's on PR-13's base alone (L9): PR-14 merges first
   and holds a `0007` of its own in `knowledge`, so at the integration these
   are renumbered `0008`-`0009` -- no rule of the rows changes with the
   number.
2. The revision. A command brings the trip to its next revision first
   (spec/01: a change of the source is a new revision), through the new public
   `trips.services.advance_revision(trip, reason)`, with the new reason
   `Revision.Reason.CORRECTED` -- named at `trips.services.REASON_CORRECTED`
   so another module passes it without reaching into the trips models. What
   was queued for the revision the trip leaves is stale from that moment
   (PR-05's `jobs.revision_advanced`), in the same transaction under the
   trip's lock. No phase moves.
3. What a command takes out of force is named, never guessed. The requests
   that cited the record -- in `source_refs`, or as subject or scope -- and
   could still be chosen (`catalog.services.SELECTABLE`) stand `excluded`
   (`catalog.services.EXCLUDED`); the vocabulary is catalog's, reached
   through its services. The plans of the interview that cited it -- a funnel
   about it, or a member of a variant's drafts or photo choices -- are what
   `corrections.plans_using` answers and what the receipt lists; a plan row
   is never rewritten, it is in force for a corpus that no longer stands
   (`knowledge.planning` answers None for it, the barrier of the interview
   names the cause `corrected`, and nothing reuses it). Nothing here replaces
   the plan: the re-plan is the interview's (PR-11), as the second review
   ruled. A corrected or
   excluded answer takes the memories made from it out of force (`active`
   false), a corrected claim takes the memories holding it, and a claim the
   person had stated whose every source left force loses that confirmation,
   the memories holding it following: the set is closed once, memories first,
   then what cites them, by one function of the store,
   `knowledge.services.invalidate` -- the only code that flips
   `Memory.active`. Every other record keeps its force: a corrected memory is
   a memory
   with a correction carried alongside; an excluded memory is a memory the
   book may not use -- both stay in the corpus, the exclusion among
   `excluded_refs`. A protection and its withdrawal take nothing out of
   force.
4. The state is read, not stored. `corrections.state(trip)` folds the rows
   of the trip by the revision each command made -- a wall clock may step
   back, the revision a command made cannot: the last protection or
   withdrawal wins, an exclusion has no way back, the newest correction of a
   reference is the one carried. The person's heroes -- the photos an answer
   chose, with the revision of the choosing -- reach the reader separately: a
   hero is protected unless the person withdrew that protection by name after
   the choosing (a hero chosen after the withdrawal stands -- the later word
   wins), and an explicit exclusion stands over both (AC13).
5. The commands of the person are answered by the endpoint of the trip's
   owner, through `trips.answer_request`: the `Idempotency-Key` is the
   command's key, a command sent again is answered with its first answer and
   stores nothing twice, the same key for another command is 409, and the
   `Expected-Revision` header is compared under the lock. The trip of
   another person is 404 before anything of the command is read; a record a
   change took out of force is 409. The receipt names what the command took
   out of force -- the requests, the memories, the claims, the plans --, and
   the queued extractions it took stale; with one of those, the route has the
   interview ask its boundary again for the answers the jobs covered, at the
   revision the command made (AC23), and the receipt carries the state of the
   extractions beside them.
6. The snapshot. `editorial.snapshot.build(trip, revision=None)` hands over
   `Built(document, hash)`: the document stamped with `document_version`,
   `trip_id`, `revision` and, last, the `input_hash` -- the SHA-256 of the
   document without the hash, so that a plan built on it is known by the
   exact corpus it was made for. The sections, in fixed order:
   `trip_context` and `raw_answers` (the answers of the reserved trip scope,
   and the rest -- each with its original exactly as `Answer.original()`
   stores it, its kind, status, funnel, stage, its hero, and the correction
   of the person beside it), `photo_descriptions` (every active photo with
   its accepted description, observations and objects), `topics`, `claims`
   (with the `source_refs` the store holds), `memories` (with
   `original_answer_refs`, and `event_asset_refs` and `context_asset_refs`,
   disjoint as
   L4 kept them), `available_component_requests` (only what can still be
   chosen), `component_capabilities` (the unit kinds, text types and roles,
   each read from the contract `l5_plan` -- the contract L5 answers to),
   `text_capacity_bands` at the top level, where the contract of the snapshot
   names it (spec/03:25; the second document version, `DOCUMENT_VERSION = 2`),
   `protected_refs` and `excluded_refs` (in-force records only; the claims in
   force count as records, so an excluded claim is named among
   `excluded_refs`, stands in `claims`, and is named by no diagnostic; a
   protection of a record no longer in force, and a corrected claim that
   later left force, are named among the diagnostics),
   `editorial_preferences` (empty: no record of a preference
   exists yet) and `coverage` (the counts of every kind, and the
   diagnostics). The same corpus builds the same bytes: every list is ordered
   by the store, and nothing in the document carries a moment of the day.
7. The owners are read per kind, once for the kind (R2): the row of the trip
   read again through `trips.row_in_force` (the builder trusts no instance),
   the photos through
   `trips.assets_ready`, the analyses of the same rows through
   `analysis.accepted_in_force` (the photos handed over: read once),
   the topics through `grouping.topics_in_force`, the answers through the new
   `interview.reading.answers_of` (one query, the prompts, funnels, stages
   and revisions with them), the claims, the memories with their claims, the
   observations and the objects of the accepted analyses through the new
   `knowledge.reading`, the requests through the catalog's services, the
   commands once. A trip of two hundred photos costs thirteen queries; the
   test holds the builder to fourteen.
8. The privacy of what is sent. Nothing shaped like a key of the private
   storage (the one grammar of `core.storage`, any category, any form), and
   nothing shaped like an address, is put in front of a model -- in a bare
   string, in an item of a list, or in an item of an object, which the scan
   walks as it walks a list. An address is a scheme with its target -- glued
   to a word of any language too --, a host with or without its scheme, or a
   mailbox; the name of a file of the trip is no address. The words of the
   person are exempt: an
   answer that carries an address is the person's own words, kept and quoted
   as they were given, and so is the text of a correction -- a choice without
   typed words carries the labels the plan showed, and those are the plan's
   texts, scanned like every other. Every other text
   is scanned as it is placed; a text that carries such a shape is emptied in
   the document and named among the diagnostics (`storage_key`, `address`),
   so that every id of the corpus is in the snapshot or named by one. The
   diagnostics of a build, each with its stable code: `unanalyzed` (a photo
   without an accepted analysis under the versions in force),
   `not_selectable` (a request the book can no longer choose),
   `out_of_force` (a memory a command took out of force), `not_active` (a
   protection or exclusion of a record that no longer stands), and the two
   codes of the scan.
9. For PR-16: build inside the transaction that holds the trip's row, commit
   the plan for the revision the document names -- a document of an earlier
   revision refuses (409), a command of the person after the build changes
   the revision and with it the stamp. A unit cites what the sections carry;
   `protected_refs` it covers or names as excluded by the person;
   `excluded_refs` it omits with their reasons.

**Amended (the third review round of PR-15, 2026-12-09; rulings Q1-Q14).**

1. What a command names out of force, besides the record it names, was decided
   by one function of the store, `knowledge.services.named_refs_of` (Q1): the
   memories made from a corrected or excluded answer, and the memories holding
   a corrected claim, read from the rows whatever their `active` stands at.
   The receipt of the command and `corrections.invalidated_plans`, which
   `knowledge.planning` reads, name the plans that cite that one set; a
   funnel about a memory whose answer was corrected stands in force no more.
   (The function per record was removed in the fourth round, W3; its
   successor is `named_refs_of_trip`, and the receipt reads per command
   since F6.)
2. A deactivation keeps its reason (Q2): `Memory.inactive_reason` stands
   beside `active` (migration `0009`, after `0008` -- the model had no place
   for it; at the integration the two are renumbered, the fourth round's item
   8, L9), written by `invalidate` alone with the flip it explains -- what
   the command was, its action and its target, and, when a claim that lost
   its confirmation took the memory, that claim. The snapshot's `out_of_force`
   diagnostic carries it in its detail. The effect the second round built
   stands: the memory is deactivated, and nothing rebuilds it.
3. A command names every live job the trip holds -- queued, paused, running,
   or failed and waiting to be asked again (`jobs.waiting_of`, Q3) -- of every
   layer (Q5), read after the revision in force is taken, under the lock of
   the trip. Only the interview's boundary is asked again for them (SN3,
   AC23).
4. The job of L3 asks the same gate `planning.apply` asks before it hands a
   plan back as reused (Q4): a plan a command named raises `plan_stale` with
   the cause `corrected`, and no call is made for it. PR-10's gate replaces
   this at the integration. `planning.overview` says a named plan is out of
   force with the cause `corrected` (Q9).
5. The reach of a command follows the scope of a request too (Q6), and is
   read by one query filtered by the references (`catalog.services.citing`,
   Q14) -- not every selectable request loaded under the trip's lock; the
   plans a command named are read the same way, a funnel by its scope and the
   variants through a match anywhere in their JSON (`jsonb_path_exists`) --
   no plan's variants loaded but the matching ones. The counts of queries
   stay the same with one request and with fifty, with one plan and with
   fifty.
6. The builder's whole read is one transaction (Q7): the row of the trip is
   locked for the build, and a write that takes the row waits until the build
   is done. When the caller opened no transaction, the build opens one;
   inside the caller's, the caller's lock -- taken here with the row --
   covers the read, and no savepoint of its own is opened.
7. The modules of `knowledge` import each other at module level in one
   direction only (Q8): a test parses the package's imports and refuses a
   cycle. The cycle this round found (`corrections` -> `l4` -> `planning`) is
   broken by the receipt's naming every layer's job -- the import of `l4` had
   no other use -- and the test holds the line.
8. The scan knows three shapes alone (Q10): a KEY by the grammar of
   `core.storage`; an ADDRESS -- a scheme (glued to a word of any language
   too), a host the web names itself, a mailbox, a port, a path or a query
   after a dotted name; a BARE DOTTED NAME that a host could be -- every
   label letters, digits or a hyphen of any alphabet, the last label two
   letters or more, and none of what a host is not: a file name
   (`config.py`), a name with a title (`Mr.Smith`), a number (`1.2.3`), a
   name whose last label begins with the capital. The KEYS of an object are
   scanned like values are. `component_capabilities` carries the unit kinds,
   the text types and the text roles, and the bands of capacity stand at the
   top level of the document, not repeated in the capabilities (Q13).
9. What is not here, and stands as an open item with the owner (Q12): a
   corrected answer is not extracted again -- it is covered by the applied
   extraction that took it first (`knowledge/l4.py`, the `covered` set of
   `pending`), so its memories stay out of force: the specification's "simple
   safe invalidation of the downstream snapshot". Regenerating the L4 layer
   of a corrected answer is not built in the MVP. The write of the request
   status `excluded` moves to PR-19's lifecycle at its merge (recorded for
   that integration, with the review's list for PR-19 and PR-20). This item
   held for an applied extraction only: the fourth round's item 2 below
   covers the corrected answer before any extraction is applied.

**Amended (the fourth review round of PR-15, 2026-12-09; rulings W1-W6 of
`zcode-env/reviews/pr-15-review-v3.md`).**

1. A memory the closure took out of force names the plans that cite it (W1):
   the per-trip read `knowledge.services.named_refs_of_trip` -- written in
   the fourth round, where the third round had read the rows command by
   command (`named_refs_of`, removed since) -- returns every memory of the
   trip that is inactive (`Memory.active` false), read in one query;
   `invalidate` is their only writer, so every such memory was named by a
   command. A plan about a memory deactivated through the demotion chain --
   holding a claim whose every source left force -- is named by the receipt
   of the command and stands in force no more (`planning.in_force` answers
   None for it). The receipt of a command and `knowledge.planning` read the
   same function. (The receipt half of that sentence is superseded by the
   fifth round's item 5, F6: the receipt names what THAT command took out of
   force, per command; `invalidated_plans` stays the one trip-wide read.)
2. An answer a `correct` names is covered before its extraction is applied
   (W2, the money rule "no paid call on a corrected input"):
   `knowledge.l4.pending` reads the corrections once -- one query -- and
   leaves the answer out of the run; when the boundary named nothing else, no
   call is made. The corrected words ride on the row of the command, as
   every word of the person does; regenerating the L4 layer from them stays
   unbuilt in the MVP (item 9 of the third round, open with the owner).
3. What the person excluded stands out of the contexts (W2): `l4._read` and
   the input of L3 (`planning.snapshot`) leave out what
   `corrections.state(trip).excluded` names -- the excluded memory out of the
   memories, the excluded claim out of the claims (the claims a memory holds
   included), the excluded photo out of the photos of every topic --, and an
   excluded memory is no scope of a branch of L3. The record keeps its row
   and stands named among the excluded references of the snapshot, as before.
4. The plans the commands named are read once per trip (W3):
   `corrections.invalidated_plans` folds `named_refs_of_trip` -- one query
   for the command rows, one each for the memories made from the answers and
   holding the claims, one for the inactive memories -- whatever the command
   rows number; `invalidate` names the receipt's plans by the same function.
   (The receipt clause of that sentence is superseded by the fifth round's
   item 5, F6: per command.) The demotion of the closure compares with every
   reference out of force in the trip (L3): a claim confirmed on two answers
   stands when one of them is corrected and loses the confirmation when the
   other follows (`_out_of_force_refs`: the command rows' targets and the
   inactive memories).
5. A diagnostic never carries the text it refused (W4): a private shape found
   in the KEY of an object is named by the place it rode in on
   (`field[key N]`), and what stood under the emptied key is named the same
   way -- the key itself, a storage key or an address, does not reach the
   model through `coverage.diagnostics`.
6. What the scanner's three classes do not cover (L5), and no class is added
   in this round: a local path (`/etc/`, `C:\`), a `file:` or `s:` scheme,
   and an IP that passes as a number (`10.0.0.1` is a bare dotted name whose
   labels are all digits). The words of the person are exempt, as before.
7. The re-ask of the interview's boundary (SN3) fires when any live job was
   named, of every layer (L6): with nothing uncovered the handler returns
   before any call -- it costs one row and one worker run, no paid call (the
   third review's answer). The session it asks through is the interview of
   the trip the command named -- one interview stands for a trip.
8. The migrations of this lane are numbered on PR-13's base alone (L9): PR-14
   merges first and holds a `knowledge/migrations/0007` of its own, so at the
   integration this lane's `0007`-`0009` (`correction`,
   `correction_written_once`, `memory_inactive_reason`) are renumbered
   `0008`-`0010` -- no rule of the rows changes with the number.

**Consequences.** History is kept: no command rewrites a row, and every
answer, memory and request a command touched stays exactly as it was, with the
command beside it. The snapshot costs a bounded number of queries and no paid
call; the person's own words reach the model untouched and nothing else
carries a key or an address -- in the document, and not through the
diagnostics either. An answer the person corrected, or excluded, is never
paid for again (the fifth round's item 1), and what the person excluded
reaches no context of L4 and no input of L3 -- with no exception since the
sixth round (its item 3): the photo a standing memory keeps among its own
event and context photos is named in the context of L4 no more, while the
row of the memory keeps its photos, and the snapshot names them as the row
holds them.
What is not here: the interview's pages do not
show the trip context yet (the snapshot splits its answers for the display
that will); a command does not replace the plan -- the plan a command
cited is named out of force, the interview is planned again by the
interview (PR-11), and whether a command mid-interview must stop the session
at once is the owner's question, recorded below;
the bands of capacity carry no numbers (the contract names none, and none are
invented); the rights/consent flag per photo that spec/02 names is an open
question with the owner -- recorded, and no column invented for it (R4);
the L4 layer of a corrected answer is not regenerated (the third round's
item 9, open with the owner: the corrected words ride on the row of the
command, and nothing builds from them yet).
What is PR-14's (the dispatch of the actions a boundary stored) does not
block the snapshot; at the rebase its records join the corpus it will
describe.

**Amended (the fifth review round of PR-15, 2026-12-09; rulings F1-F9 of
`zcode-env/reviews/pr-15-review-v4.md`).**

1. An answer an `exclude` names is covered before its extraction is applied,
   as an answer a `correct` names is (F1; the fourth round's item 2 held for
   a `correct` alone): `knowledge.l4.pending` reads the corrections of both
   actions in the one query and leaves the answer out of the run -- no paid
   call on what the person barred from the book, and no memories made from it
   stand after the run.
2. A photo the person excluded is no asset of the input of L3 (F2):
   `planning.snapshot` skips it where the assets are built, and its
   observations are no related ones; a variant that offers the photo is
   refused before anything is stored, and the trip can be planned under the
   grouping again.
3. In the context of L4 a claim that names an excluded record as its subject
   or its scope stands out, as an excluded claim does (F4): an answer that
   echoed it would be refused after the paid call. The validator refuses a
   photo the person excluded among the event or context photos of a memory
   (F2: `validate` reads the excluded references once, `_memory_problems`
   refuses). The one exception, named with the consequences above: a photo a
   standing memory keeps among its own event and context photos is named in
   the context still, for the memory keeps its row whole. (That exception is
   removed by the sixth round's item 3.)
4. The run and the page cover by the one read (F3): `l4.covered_refs` is the
   one helper of `pending` and `extraction_state`, and an answer a correction
   covers waits no more -- the page says `pending 0`.
5. The receipt of a command names the plans that cite what THAT command took
   out of force, per command (F6): `invalidate` reads
   `plans_citing(trip, {named_ref, *gone})` -- the target of the command and
   the memories it deactivated, the demotion chain included (W1) -- in the
   same three queries. It supersedes the fourth round's item 4, which named
   the receipt by the trip-wide function; `invalidated_plans` still reads
   once per trip (W3) and names the plans of every command, and the receipt
   keeps saying what the command took out of force.
6. The demotion of the closure compares with what the `exclude` commands
   name, of every kind, and with the `correct` commands of an answer or a
   claim (F7): a corrected memory keeps its force -- it is a memory with a
   correction --, and the memory a `correct` names is no part of what a claim
   may lose its confirmation to. It supersedes the sentence of the fourth
   round's item 4 that compared with the command rows' targets.
7. Where a read takes the newest row, the id breaks the tie of one moment
   (F9): `planning.latest`, `planning._why` and the last extraction of
   `extraction_state` order by `created_at`, then `pk`; the test of the
   catalog reads the selectable requests as a set, as the store's total order
   (`created_at, pk`) intends.

**Amended (the sixth review round of PR-15, 2026-12-10; rulings M1 and L1-L7
of `zcode-env/reviews/pr-15-review-v5.md`).**

1. The page reads the covered answers once (M1): `extraction_state` hoists
   `covered_refs(trip, named_refs)` out of the comprehension that counted the
   waiting answers, which asked the two queries of the read once per answer
   named -- a full interview cost on the order of a hundred queries. The
   count of the read is the same for one answer and for five.
2. An excluded memory is extended by no reader (L1): `existing_ref` is
   refused for a memory the person excluded -- the refusal the photos of a
   memory already get --, and `merge_memory` does not extend one (the store
   reads the exclusion's set, the rows of the `exclude` commands, where the
   import of `corrections` would run the wrong way round). The row keeps its
   state: `active` stands, the exclusion is the set the readers honour. A
   story that names the memory is kept -- the words of the person stand --
   but the extraction of that story cannot reach for the memory.
3. The drafts and the inputs of the plan name no record the person excluded
   (L2): `services.request_problems` takes a `barred` parameter -- both
   readers of the drafts hold the set, `l4.validate` and `planning.validate`
   --, and refuses a request whose subject, scope, sources or payload
   references name a barred record; `_claim_problems` refuses a claim draft
   whose subject or scope is one; `known_claims` leaves out a claim that
   names an excluded record as its subject or its scope, and
   `available_requests` leaves out a request that names one -- the reach a
   command reads (subject, scope, sources). A request about an excluded
   record is stored no more as `candidate` for PR-16 to offer.
4. The excluded photo a standing memory keeps is named in the context of L4
   no more (L3): the memory's own event and context photo lists leave what
   the person excluded out, for the store reads the stored row where it
   proves what it proves (`_merge_problems`), and the row keeps its photos
   whole. The one exception the fifth round named stands removed (the fifth
   round's item 3 carries the mark).
5. The demotion of the closure repeats until nothing flips (L4): a claim
   confirmed on a corrected answer and on a memory that the chain takes only
   after the first pass -- because it holds a claim demoted in that pass --
   loses its confirmation in the second; the receipt names it.
6. A hero that is no asset of the input is the named refusal `plan_input`,
   not retryable (L6): an excluded photo, a removed one -- a hero chosen is
   an active photo of the trip, so an excluded one is none -- makes no valid
   plan, and the runner answers by planning again, not by asking the same
   input twice. No caller passes heroes yet; the refusal stands ready.
7. The claims of the standing memories are one read for them all (L7), in
   the context of L4 as in the snapshot's read: not one query per memory.
8. The records say what the code says: the docstrings of
   `corrections.invalidated_plans` and `named_refs_of_trip` name the receipt
   as per command (F6), the module docstring of `corrections` names no
   exception for the photos a standing memory keeps, and the comparison of
   the last extraction with the newest applied one breaks the tie of one
   moment by the id (`created_at, pk`, F9's tiebreak taken past the reads).

**Consequences.** A deployment alerts by the exit of `budget_report`; a person
sees what to act on from `budget_reconcile` and from the decisions of the
report. The bounds of an estimate stay ADR-0035's; the margin of the
reservation is what the caps count and what the freeze compares against. The
`import random` the first review named for PR-22's lane (its L15) stays that
lane's item: recorded here, not changed here.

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
12. The catch-up onto `main` (`df872d1`: PR-04, PR-05, PR-06, PR-07) makes
    the runner, the gateway and the guard the real neighbours of the plan.
    The handler runs as the runner runs it: the paid call under no open
    transaction (a `transaction=True` test takes the trip's row with `FOR
    UPDATE NOWAIT` while the model answers); `lease_is_ours` -- a new
    function of this pull request in `jobs.services`, beside the checkpoint
    -- is run before the call and again before the write; what the gateway
    answers is kept with the job by `checkpoint` before the write, so a
    worker that stops between the call and the write is answered from the
    checkpoint and a redelivery asks once. The handler is registered once,
    from the `ready` of the app (`editorial.l5_job.register`), the way the
    ruling on the registration of the L1 handler has it: offline the
    completer of the mode is made at the start; live a lazy completer
    resolves `runtime.default_completer()` on its first call and keeps what
    resolved, and nothing is resolved and nothing is paid while the process
    starts. `operation="l5_plan"` is a known operation of the gateway, and
    the dated snapshot prices its model -- the row of `deepseek:v4@flash`
    (0.076 and 0.153 USD per million tokens, snapshot
    `1.1-candidate-2026-12-05`); the input bound is held, in a test, against
    the context that row documents, with the gateway's own estimate. One
    logical call per job is the gateway's key -- the job is in every call
    the handler makes -- and every call goes through the guard, which the
    runtime builds structurally. A budget refusal pauses the job and is no
    failure of the plan (a test); a `ConfigError` first seen inside a job --
    what remains after PR-07's start-up verification, a blank per-operation
    model setting -- is kept as a plain failure that is asked again and pays
    nothing (K6's case, decided on PR-07's final wiring). The kinds whose
    owners the snapshot asks grew with PR-04's `asset`; the owners of
    `answer`, `topic` and `funnel` are PR-15's integration. This lane's
    copies of the shared character rule give way to the one copy in
    `contracts.checks` as `main` has the file, with the call sites of
    `catalog`, `knowledge` and the tests re-applied on `main`'s versions;
    `shaped_like_key` stays a new function of this pull request in
    `core.storage`.

**Consequences.** A job delivered twice is answered from the database: one
plan is stored, whatever the gateway answers. The caveat of item 1 holds:
two live handlers of one job can both pay, and the second payment is
stopped only by the gateway's key for one logical call -- which now exists
(PR-06/07), with the job in it. The host refuses a snapshot whose protected
records are gone rather than paying for a plan that cannot be accepted.
The runner, the gateway and the guard are real on this head; the stand-ins
that remain are the test's completer (a layer's tests take one, as the
interface says) and the builder of the snapshot of a revision, which is
PR-15's. Until its integration binds the builder, the registered handler
refuses its job with 422 `invalid_input` before anything is built,
resolved or paid -- a job no one queues yet ends visibly failed and costs
nothing. The character bound is held against the context the dated
snapshot documents for the model that prices `l5_plan`; a candidate
context is not a measured one. The structural keys of the snapshot -- the
names and suffixes this lane takes for "a key, a path, an address and the
lists of them" -- are this lane's guess until PR-15 names its own; they
give way there, with a contract test on its real output, lists of file
keys included.

**What is left open.** The detail batches of spec/03: the compact manifest
says what was cut, and nothing of it is retrievable in this pull request.
The builder of the snapshot of a revision, its structural keys, the
contract test on its real output and the owners of `answer`, `topic` and
`funnel` are PR-15's integration; the reader's move to
`editorial/reading.py` goes with it. Not in this round, and said so: the
snapshot conventions of PR-15, PR-17 and PR-24.

**Amended (the move onto PR-15's head `f640d72`, 2026-12-10; the
integration list of the third review, and PR-17's seventh review F4, F5,
F6, F9, F1 -- one item, one sentence).** The lane stands on PR-15's base
now (backup `tb/backup-pr-16-pre-b15` at `d5e0acb`), and the items are
held here. I1: PR-15 keeps no key set -- her builder scans every text it
places and empties an address by her own grammar, the person's words
exempt -- and the reader keeps that rule (one copy, hers), the guessed
`STRUCTURAL_KEYS` gone. I2: `trip_context` as PR-15 really builds it -- a
list of answer rows -- is accepted to the point of the call, and a shape
that is no list, or a row that names no record of its kind, is refused
before anything is asked. I3: the owners the integration brought
(`asset`, `answer`, `topic`) are named in the table of the owners of
`core.refs`, the funnel of the trip context is the reserved scope asked
of no resolver, and the read of the input is one query per kind, held to
fourteen queries for two hundred photos by the base's own test on this
head. I4: `protected_refs` are of in-force records only by PR-15's own
functions (`_person_refs` -- an exclusion over a protection, a protection
of what no longer stands named among the diagnostics), no second
definition of hers here; proven by her test, no code changed. I5: the
contract test of the plan's input on PR-15's real output -- the real
document accepted to the call -- and the list rule of U1 on that shape,
lists of file keys included, refused at the item. I6a: the checkpoint of
the plan keeps `prompt_version`, and a kept answer of another version is
not kept -- the model is asked again, and the answer is stored under the
version it answered under. I6b: the fence of a paid call (`_held`) holds
only when the lease is ours AND the trip stands in the revision the job
was made for -- the base's `lease_is_ours` answers and the handler
raises on it -- and a revision that moved before the call is not paid.
I6c: a kept answer whose input has moved is not kept -- asked again from
the input the job has now, instead of a 422 that every retry repeats and
dead-ends the job with. I6d: the handler refuses to run inside a
transaction (`RuntimeError` before the first paid call), with a test of
the guard itself, and every test of this lane that enters the handler
runs it the way the runner does -- outside the test's transaction -- no
assertion dropped, none weakened. I6e: the deleted-trip test enters the
handler -- the job is claimed while the trip stands, the trip is removed
after, and the 409 the test reads is the handler's own, red under the
ruled mutation. I7: the maker of the plan handler reads the model of the
operation at the start -- a blank `RUNWARE_MODEL_L5` ends the
registration with the makers' `ValueError`, nothing registered, never a
per-job retry of a start-up mistake (the residual call-time
configuration problems -- a model the snapshot does not list, or one
without prices -- remain failures asked again, as item 12 has it).
What is still open here: the `ready` of the app registers the handler
with the unbuilt-snapshot stand-in -- binding
`editorial.snapshot.build` into `l5_job.register` is the Lead's wiring
call, and the reader stays a section of `editorial/snapshot.py` beside
the builder (the ADR's earlier move to `editorial/reading.py` is not
taken; the brief's items named no module move); and the base's gateway
carries no `still_held` parameter, so the between-attempts lease check
of the old base is not run -- the handler checks before the call and
before the write, and the lazy completer forwards no such argument.
