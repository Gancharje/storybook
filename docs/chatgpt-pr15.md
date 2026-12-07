# PR-15 — Complete knowledge snapshot and correction (draft)

Base: accepted PR-14 squash 9e7d222. Normative source: external v1.4 handoff PR-15, spec/01–03, AC13/23, spec/09. Scope of this commit: source capture only.

- Domain readers preserve complete L1 corpus, L2 membership, L3/L4 originals, active claims/memories, all current L1–4/host requests and excluded IDs.
- Editorial snapshot is private, content-addressed and stamped with source revision; stable index and explicit diagnostics. No L5 call or semantic choice.
- Chosen non-context hero protected. Pending/failed story originals retained and marked incomplete.
- Integration tests authored in tests/test_editorial_snapshot.py; normal CI to run migrations and regression.

Remaining: user correction/exclusion/protection API, historical source carry-forward and stale dependency invalidation, explicit preferences/optional Trip Context and capacity bands, complete reference/quote/coverage acceptance including larger collection. No narrative or layout in PR-15. No external API costs or independent reviewer. CI pending.

Initial CI 47881830089 confirmed migrations and engineering/security/secret gates. Ruff rejected two long lines; corrected. Functional and Docker results were not yet confirmed at the time of this patch. Do not mark accepted.
