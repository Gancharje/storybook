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
    -- The cap of initial funnels of the revision: a plan may hold more
    active funnels than the budget admits (the validation of L3 counts steps
    only), so the walk answers the cap the way it answers the steps cap --
    the interview finishes, with everything it answered --, and
    `start_funnel` refuses a start past the cap with a readable 422
    `invalid_contract` (`{"reason": "funnel_limit"}`), the way a branch of
    PR-14 starts a funnel. The validation of L3 (PR-10) must not accept a
    plan with more active funnels than the cap; that is PR-10's change, not
    here.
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
    and the answers alike.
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

**Consequences.** The six functions are the whole surface PR-12 calls; the
pages stay free of the interview's rules. Duplicate clicks and reloads charge
nothing twice: a prompt is displayed once and a command stores once. The
triggers are specific to PostgreSQL, the database of the project. The tests
walk real photos through the real jobs of L1 and L2 and a plan of L3 against
stand-ins of the gateway; no model is called, and nothing in the module calls
one -- the scheduled boundary of L4 arrives with PR-13.

## ADR-0042 — PR-13: the extraction of a boundary, canonical memories, and the action that waits

*Status: accepted (PR-13)*

Read this record in two parts: items 1–9 and the passages between are the
pre-integration lane -- items 1, 3, 8 and 9 trued to the present tense of
this head at the truthing round of 2026-12-10 --; the passage at the end --
the integration onto PR-11's head -- is what holds on this head.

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
   durable operation `l4`. The job asked for inside that transaction, its
   message leaving at the commit as PR-05's does, is the jobs sync's: on
   this head `interview.l4_job.boundary` answers the state alone and asks
   for nothing (the integration passage below carries the list).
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
   `{pending, failed, last}`: how many answers wait for an extraction -- on
   this head every answer of the trip no applied extraction lists, read
   from the store alone; when the runner is here, what the newest `l4` job
   named narrows the count and the job's own state is answered with it, the
   newest row read once -- that narrowing is the jobs sync's --, how many
   wait behind a failed run that is still the newest thing that happened,
   and the state of the last run. A job of a revision the trip left stands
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
   trip's extraction is held by the attempt that runs, whichever job was
   made first: a job delivered while another of the same trip and operation
   is running under an unexpired lease says "not now" -- the attempt that
   started running first holds the road, the handler asks before anything is
   paid, the runner queues the job again and the attempt is not consumed
   (`job_deferred`, the named outcome of `jobs.interface`); when the
   deferred job runs, its pending set is read again, so the answers both
   boundaries named are paid for once. The outcome is raised by a handler
   that has seen another attempt of the same work running -- a handler that
   raised it always would loop without spending: the runner queues the job
   again, the reconciler hands it over, and nothing caps the loop (pinned
   by the tests of the jobs sync, recorded here, not changed). The answer
   of a chunk is checkpointed with the job (`jobs.checkpoint`) before it is
   applied: a worker that dies between the call and the write is followed
   by a redelivery that reads the checkpoint and pays nothing again. The
   lease is honoured before every call and before every write -- the
   checkpointed answer, the rows of a refused group, the row of a failure
   -- lost, the run stops, nothing more is paid, nothing is written by the
   worker that lost it. Of all this road, the call, the write and the
   failure row stand on this head; the lease, the checkpoint, the deferral
   and `job_deferred` are the jobs sync's, not here yet (the integration
   passage below carries the list), and their tests run there. What is
   still paid for twice, told plainly: a death while the call runs, or
   between its return and the checkpoint, pays the chunk again on the
   redelivery; the checkpoint is kept with the job, so a chunk a cancelled
   or terminal job paid for is paid again by the next boundary. Only a
   provider-side key for the same answers closes this. A refused call --
   the budget and the attempts of the runner among the causes -- leaves the
   answers uncovered and the reason on the row, and the next boundary
   covers them. A group of answers that fits no call is refused
   `context_exceeded` before any call and recorded once, so that it is not
   asked for again under the same versions; the other groups proceed.
   `interview/apps.py` names the maker the registration hands the registry
   (`register_maker`, restored): the completer is built once, lazily, at
   the first job -- never in a web process. Offline it answers from
   fixtures. Nothing registers `l4` yet -- the registration is the jobs
   sync's -- and the handlers of L1, L2 and L3 are not registered either.

**Consequences.** The answers of a stage are extracted once, whatever asked
for them; nothing said is lost to a failed call or a stopped interview, and
the only chunks paid for twice are the ones the spending item tells: a death
while the call runs or between its return and the checkpoint, and a chunk a
cancelled or terminal job paid for. The plan in force is read (`planning.in_force`)
and the answers are read through the reference registry, so this module
imports no record of the interview; the pending count therefore counts what
the newest boundary named, and an answer given after it is not counted until
the boundary that ends its stage. Which claims contradict which is decided
by code only where code can see it -- the same subject, scope and predicate
-- and nowhere else. What is PR-14's: the dispatch of the stored actions,
the branches, and the counters the budget holds for them. The reads
`jobs.latest_of` and `jobs.payload_of_latest` name no production caller on
this branch -- `extraction_state` reads through `latest_with_payload`, and
the tests reach `payload_of_latest` alone: they are PR-05's public surface
on main, no card of this pull request removes them, and their tidy-up
belongs to the jobs from main.

**Recorded for later (the round of the third review).** What this pull
request leaves to the rounds it waits for, none of it this branch's to
change: the interface's `Job` carries no `lease_owner` and the jobs services
read it through `getattr` -- the field joins the jobs sync; a failed or
paused job keeps the raw validated answer in `jobs_job.result` (PR-05's
runner clears it on a non-retryable failure), and the real-clock heartbeat
test of the jobs joins the integration list with it: the jobs sync after
PR-07 and a small fix pull request from main. The jobs services the
knowledge app now reads -- `older_running` and `latest_with_payload`, beside
`checkpoint` and `lease_is_ours` -- join the jobs sync list as well. In
`jobs/reconcile.py` (`_lost_workers`, the stale branch) a job of a revision
the trip left is not queued again and not ended failed -- nobody ran it --
and the few words of the comment there are all that says why; more words are
the jobs sync's to give.

**The integration onto PR-11's head (the round of 2026-12-09).** The lane's
40 own commits after the last foreign commit (`8c58134`) were cherry-picked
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
