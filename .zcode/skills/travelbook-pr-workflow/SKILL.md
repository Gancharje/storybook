---
name: travelbook-pr-workflow
description: "Use for every PR-00 through PR-36, review, CI, squash merge and session recovery."
---

# travelbook-pr-workflow

Read pr/INDEX, active card, PROGRESS and docs/decisions. Verify remote and dependency status; branch from intended base. Define scope, test plan and evidence before edits. Implement only current PR; no concurrent writers to same files. Run targeted + regression tests and secret scan; review diff independently where possible. Record commands, exit codes, test counts, artifacts and blockers. Fix critical findings before merge. Create actual GitHub PR, verify required CI and squash merge if authorized; record remote merge SHA/URL without extra self-reference commit. Do not label local work as remote completion. Keep PROGRESS before ending; if blocked continue only independent work. No secrets or personal files in GitHub/CI. Do not change PR numbering.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
