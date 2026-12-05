---
name: security-and-privacy
description: "Use for auth, private storage, upload, secrets, logging, paid operations, deletion and code review."
---

# security-and-privacy

Read spec/02,06,07,08. Verify owner filter on every lookup, CSRF, private authorized media/download, MIME and decoder/pixel limits, path traversal, sanitized EXIF proxies, prompt injection as data, tombstone immediate access revocation, retention/backup disclosure. Enforce invites and separate deployed spend quota; no paid public endpoint. Scan diff for keys with local Gitleaks or equivalent; no secrets in AGENTS, Skills, logs, tests, subagent messages or external tools. Downloads/vps outside repo; no wholesale copy or cat into logs. Rotate previously shared passwords, prefer limited deploy SSH key. Negative tests cross-owner, replay, stale, oversized/malicious upload, budget race, deletion; offline CI secretless. Never read unrelated files or purchase services.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
