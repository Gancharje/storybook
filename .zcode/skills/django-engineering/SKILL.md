---
name: django-engineering
description: "Use when implementing Django apps, services, ORM, API, transactions, migrations, jobs and tests."
---

# django-engineering

Read spec/01,02,06,09. Use version-pinned official Django/Celery docs, Context7 if enabled. Prefer Django ORM, explicit application services, thin views/tasks, small pure validators, adapter interfaces only at actual external boundaries. Enforce constraints and owner-filtered access, check revision and state under appropriate transaction/lock; enqueue after commit, reconcile orphan jobs, do not hold lock over network. Persist idempotency key and result/usage; use compare-and-set on stale revision; concurrency test with actual PostgreSQL (not SQLite). Avoid unbounded N+1, full media reads, expensive work in request thread. Test clean migration and upgrade from prior revision; safe deletion and rollback. Verify permission, CSRF, conflict, duplicate delivery, budget race, worker failure. Record migration/backfill and test evidence. Follow spec/09 architecture checklist, no new framework merely to enforce style.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
