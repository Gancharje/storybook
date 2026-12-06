TravelBook turns a traveller's own photos and a short interview into a personal
illustrated book: five runtime language-model roles analyse the photos, plan the
interview, interpret the answers and write the narrative, and a deterministic
layout engine sets the book in fixed templates. Django orchestrates and
validates; it does not decide meaning.

Status: **PR-02, accounts and private project storage** — a person creates an
account, signs in and out, and creates and sees their own trips; the private
file storage and the error shape of the API are in place. Photos, analysis
and the book arrive with the following pull requests. Work is delivered as 37
small pull requests (PR-00 … PR-36); see [`PROGRESS.md`](PROGRESS.md) for the
current state and [`docs/architecture-review.md`](docs/architecture-review.md)
for the design.

## Requirements

* Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.13.8 (the version is
  enforced; it installs exactly the locked dependencies from `uv.lock`).
* PostgreSQL 16 or newer for development and tests: either Docker, or the
  PostgreSQL command-line programs (`initdb`, `pg_ctl`, `postgres`, `psql`,
  `pg_isready`, `createdb`) for the private cluster described below. On Windows
  the path of that cluster (the repository, by default) must consist of ASCII
  letters only: PostgreSQL there cannot handle other characters in it.
* Redis is not needed on the development machine. Tests run tasks in process;
  the broker is exercised by the Compose stack in CI, and task code is tested
  against a real broker from PR-05 on.

## Quick start without Docker

```sh
uv sync --locked                           # virtual environment from uv.lock
.venv/bin/python tools/make_env.py         # .env with generated secrets, and the
                                           # private storage directory (never committed)
.venv/bin/python tools/fetch_fonts.py      # pinned fonts into .fonts/
.venv/bin/python tools/pg_cluster.py init  # creates the private cluster on
                                           # 127.0.0.1:5433, starts it, creates the database
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

On Windows the interpreter is `.venv\Scripts\python.exe`. With `make` the same
steps are `make setup`, `make pg-init`, `make migrate`, `make run`.

The application answers on `http://127.0.0.1:8000/healthz` (liveness) and
`http://127.0.0.1:8000/readyz` (readiness: the database answers and the private
storage directory is writable; otherwise 503). `http://127.0.0.1:8000/` leads
to the sign-in page.

### Accounts

A person makes an account with a name and a passphrase of their own choice.
There is no default account. In development anybody can sign up; on a server
an account needs an invitation, a single-use code made with:

```sh
.venv/bin/python manage.py createinvite        # prints the code once
```

The code is shown once and stored only as its hash; it expires after
`INVITE_VALID_DAYS` (14) days. Production settings refuse to start unless
sign-up is by invitation (`SIGNUP_MODE` is fixed there, not read from the
environment).

## Production-like stack with Docker Compose

```sh
cp .env.example .env                    # set DJANGO_SECRET_KEY and POSTGRES_PASSWORD
docker compose up -d --build --wait     # migrations run before web and worker
curl http://127.0.0.1:8000/readyz
docker compose exec worker celery -A travelbook inspect ping
docker compose down
```

The stack uses the production settings: debug off, secure cookies, no public
database or broker port, one image for web and worker, started as an
unprivileged user, sign-up by invitation only. Only the variables that
`compose.yaml` names are taken from the environment or from an untracked
`.env` (the two secrets, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`,
`SECURE_SSL_REDIRECT`); the rest of a development `.env` never reaches a
container. The reverse proxy and TLS are added with the deployment PR; with
the default `SECURE_SSL_REDIRECT=true` the application answers the two probes
over plain HTTP and redirects every other request to HTTPS.

## Tests and checks

```sh
.venv/bin/python -m pytest              # against the private cluster (DATABASE_URL overrides)
.venv/bin/python -m coverage run -m pytest && .venv/bin/python -m coverage report
.venv/bin/python -m ruff check . && .venv/bin/python -m ruff format --check .
.venv/bin/python tools/check_licenses.py
.venv/bin/python tools/check_pins.py
.venv/bin/python -I tools/check_engineering_kit.py .
.venv/bin/python manage.py check
```

CI runs the same checks on every pull request, in six jobs: `engineering-kit`,
`secret-scan`, `lint`, `security` (licences, image pins, Bandit, pip-audit),
`test` (PostgreSQL and Redis service containers) and `docker` (image build and a
full Compose stack). No job has a secret and no job calls a paid service;
package registries, the font host and the security advisory databases are
reached over the network.

## Layout

| Path | Purpose |
|---|---|
| `travelbook/settings/` | `base` (environment), `local`, `production`, `test` |
| `travelbook/core/` | Shared kernel: configuration validation, readiness probe, private storage, API errors |
| `travelbook/accounts/` … `publishing/` | Domain modules in layers (`docs/architecture-review.md`, section 2) |
| `travelbook/contracts/` | Schemas and typed input models (later PR) |
| `travelbook/api/`, `travelbook/web/` | HTTP entry points: the JSON API (`/api/v1/`) and the pages |
| `tests/` | pytest suite, including the import rules of the module map |
| `tools/` | Development helpers (standard library only) |
| `deploy/` | Container entry point; deployment scripts follow |
| `docs/evidence/` | Commands and results per pull request |

## Configuration

Every setting comes from the environment; `.env.example` lists all names with
blank secrets. The configuration is validated when Django starts in every
process (web, worker, management commands). Three rules matter most:

* Live provider calls are off by default. `LLM_MODE=live` or
  `ART_PROVIDER=runware` needs a key, a `PROJECT_BUDGET_USD` cap and an existing
  model configuration file, otherwise the process refuses to start; outside a
  deployment it also needs `DEV_TOTAL_BUDGET_USD`, the development authorisation.
* The owner-approved caps can be lowered for tests, never raised:
  `MAX_PHOTOS` up to 200, `MAX_BOOK_PAGES` up to 80.
* A server or worker process that was not told which profile to use
  (`DJANGO_SETTINGS_MODULE`) starts with the production settings and refuses to
  run without a signing key. Only `manage.py` defaults to local development.
* Sign-up is `open` in development and by invitation (`invite`) in production,
  where the profile fixes the mode; an invitation always expires.

## Documents

| Document | Purpose |
|---|---|
| [`PROGRESS.md`](PROGRESS.md) | Where the project is and what happens next |
| [`docs/inventory.md`](docs/inventory.md) | Environment, baseline, gates and open items |
| [`docs/architecture-review.md`](docs/architecture-review.md) | Modules, data, state, jobs, paid calls, failure matrix |
| [`docs/decisions.md`](docs/decisions.md) | Decision records |
| [`docs/dependency-licenses.json`](docs/dependency-licenses.json) | Licence of every locked package |
| [`docs/image-pins.json`](docs/image-pins.json) | Digests of the base, PostgreSQL, Redis and uv images; commits of the GitHub Actions |
| [`docs/budget-ledger.json`](docs/budget-ledger.json) | Shared ledger of paid provider calls during development |
| [`AGENTS.md`](AGENTS.md), [`.zcode/`](.zcode/) | Instructions, Skills and subagents for coding agents |

No secrets, private photos, stories or generated books with personal content
belong in this repository.
