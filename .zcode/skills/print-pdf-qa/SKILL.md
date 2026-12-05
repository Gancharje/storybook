---
name: print-pdf-qa
description: "Use for ReportLab rendering, print dimensions, PDF preflight and whole-book artistic acceptance."
---

# print-pdf-qa

Read spec/04,05 and current template contracts. Inspect every rendered page and whole contact sheet; check dimensions/bleed/safe areas per configured proof profile, fonts embedded and glyphs, actual effective DPI, text overflow, image crop, alpha, overlap, no placeholder. Check protected content, provenance, correct current revision and ordered pages. Render actual PDF using available PDF rasterization utilities; record page IDs and measurements, visual review and fix. Tests for multilingual/long text and no-fit cases. Do not claim POD readiness (G5 outside scope). G4 owner/human review of actual book and literary/design rubric, not self-rated pass. Never publish user PDF in public CI.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
