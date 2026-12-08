# TravelBook — everyday commands. Each target is a thin wrapper; the README
# lists the same commands for machines without make.

PYTHON := .venv/bin/python
ifeq ($(OS),Windows_NT)
PYTHON := .venv/Scripts/python.exe
endif

.PHONY: setup env deps fonts pg-init pg-start pg-stop pg-status migrate run worker \
        test coverage lint format check audit build up down logs clean

## One-time: virtual environment, fonts, .env with generated secrets.
setup: deps env fonts

env:
	$(PYTHON) tools/make_env.py

## Install exactly the locked dependencies (uv.lock); fails if the lock is stale.
deps:
	uv sync --locked

## Fetch and verify the pinned fonts into .fonts (ADR-0004).
fonts:
	$(PYTHON) tools/fetch_fonts.py

## Private PostgreSQL cluster for development and tests (ADR-0025).
## "init" creates the cluster, starts it and creates the database.
pg-init:
	$(PYTHON) tools/pg_cluster.py init

pg-start:
	$(PYTHON) tools/pg_cluster.py start

pg-stop:
	$(PYTHON) tools/pg_cluster.py stop

pg-status:
	$(PYTHON) tools/pg_cluster.py status

## Apply migrations to the local database.
migrate:
	$(PYTHON) manage.py migrate

## Development server on http://127.0.0.1:8000 (local settings, debug on).
run:
	$(PYTHON) manage.py runserver

## Local worker, with beat (``-B``): the periodic reconciler of the jobs runs
## inside it, as in the Compose stack. Needs a broker (REDIS_URL); there is
## none without Docker. The profile is named: an entry point that was not told
## which one to use starts with the production settings.
worker:
	DJANGO_SETTINGS_MODULE=travelbook.settings.local $(PYTHON) -m celery -A travelbook worker -B -l INFO

## Tests against the private cluster (start it first: make pg-init).
test:
	$(PYTHON) -m pytest

coverage:
	$(PYTHON) -m coverage run -m pytest
	$(PYTHON) -m coverage report

## Ruff: lint, then formatting.
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

format:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m ruff format .

## Everything that does not need Docker: lint, kit, licences, pins, Django check, tests.
check: lint
	$(PYTHON) -I tools/check_engineering_kit.py .
	$(PYTHON) tools/check_licenses.py
	$(PYTHON) tools/check_pins.py
	$(PYTHON) manage.py check
	$(PYTHON) -m pytest

## Security tools: Bandit (medium and high) on application code and tools,
## pip-audit on the lock.
audit:
	$(PYTHON) -m bandit --quiet --severity-level medium --recursive travelbook tools --config pyproject.toml
	uv export --frozen --no-emit-project --no-annotate --format requirements.txt --output-file requirements-audit.txt
	$(PYTHON) -m pip_audit --disable-pip --requirement requirements-audit.txt
	$(RM) requirements-audit.txt

## Docker: build the image and run the production-like stack on port 8000.
build:
	docker build -t travelbook:local .

up:
	docker compose up -d --build --wait --wait-timeout 240

down:
	docker compose down

logs:
	docker compose logs -f

clean:
	$(PYTHON) tools/pg_cluster.py stop
