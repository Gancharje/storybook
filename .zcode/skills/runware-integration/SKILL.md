---
name: runware-integration
description: "Use for Runware gateway, image/vision transport, model capabilities, API usage and cost accounting."
---

# runware-integration

Read spec/07, config/runware_models.json, examples/runware and spec/06. Check exact model route/capability/price from official docs; do not assume JSON or vision flags. All paid operations go through one gateway and persistent budget ledger (stage/project/global). Reserve conservative cost before call, no row lock during HTTP. Unknown outcome remains reserved; use verified async taskUUID/poll recovery, never blind retry. Persist raw result privately then validate/commit. Record cost actual vs estimate and usage, request ID, latency, retries and model config hash. No hidden SDK retries, auto model switch, auto topup or calls from CI. Validate real alpha, resolution and media provenance. Offline fixtures are not live evidence. Stage caps: PR07 .25, PR22 .50, PR32 1.50, PR33 2.00, shared reserve .75; $5 overall and consent required. Stop if spend cannot be bounded.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
