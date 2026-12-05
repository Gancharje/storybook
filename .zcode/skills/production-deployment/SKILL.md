---
name: production-deployment
description: "Use for PR35/36, Docker Compose, CI release, F3 Cloud VPS and HTTPS, backup/restore or rollback."
---

# production-deployment

Read spec/08,06,07 and PR35/36. Use already purchased F3 Cloud server, verify OS/resources/hostname/SSH host key and network to GitHub/Runware/registry; no purchase. Read only required access credentials via protected mechanism; prefer deploy key/user, verify access before changing auth/firewall. Docker Compose with persistent private volumes, Caddy HTTPS, secure Django settings, postgres/redis internal-only; health/readiness not sensitive. `manage.py check --deploy` production settings, migrations, backup and actual restore on isolated synthetic environment. Release exact SHA; separate public landing and invite-gated paid functions, deployment budget separately authorized. No private media in CI. Verify actual external HTTPS workflow, record URL/SHA/tests and failures. G6 blocked if hostname/TLS/access unavailable, do not report localhost success. Rollback with documented migration compatibility.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
