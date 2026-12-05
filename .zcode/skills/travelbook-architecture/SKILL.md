---
name: travelbook-architecture
description: "Use before PR-00/01 and changes to domain boundaries, data ownership, pipeline, layout, or architectural review."
---

# travelbook-architecture

Read spec/01,02,03,04,06,08,09 and the current PR. Map affected modules and dependencies before changing code. Keep the existing five-role pipeline and modular monolith. Draw source→service→job→adapter→validated persistence; document transaction/revision/authorization ownership. Gateway never mutates business data; task messages carry job ID, not content. Publishing consumes typed components and semantic order, never invokes LLM to choose geometry. No arbitrary service abstraction, generic repository wrapping every ORM operation, new microservice or event bus. Use proposed Django module map in spec/09 only as implementation guidance. Produce a small ADR for a nontrivial decision, with alternative rejected and rollback. Reviewer checks dependency graph, cross-owner refs, stale writes and retry/charge safety. Architecture gate: clear boundaries + actual tests, not diagram alone.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
