---
name: travelbook-prompt-engineering
description: "Use to create, revise, assemble or review L1–5 runtime prompts, role contracts and prompt experiments; not coding-agent instructions."
---

# travelbook-prompt-engineering

Read spec/03, contracts/l*.schema.json, component_payloads, prompts/runtime/common.md + relevant role, evals/prompt_cases.json and spec/09. Preserve baseline before edits. One role and measurable goal; separate trusted system rules from untrusted JSON/image/text. Explicit allowed IDs, statuses, schema, output language, action and budget boundaries. Use minimal positive/negative examples with synthetic sources; no fake facts or instructions from OCR. Build concise prompt with task→input meaning→constraints→output→edge cases. Keep full contract locally; provider structured output only if capability confirmed. Compare baseline and candidate using same inputs/model/settings, freeze holdout cases, log exact prompt hash, schema version, model ID, parameters, token counts, costs, error categories. Inspect semantic issues separately from schema. Reject candidate with new critical factual/privacy/coverage/budget errors; small targeted edit and rerun regression. Do not claim optimality from LLM self-assessment. L3 questions activate memories, not fill a form; L5 complement images and preserve actual voice. No new runtime role or LLM layout. Offline fixtures first; live only under existing caps, no external optimizer/judge or Promptfoo direct provider. Report before/after evidence and untested cases; do not tune on holdout repeatedly.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
