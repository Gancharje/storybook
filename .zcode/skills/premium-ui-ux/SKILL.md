---
name: premium-ui-ux
description: "Use for landing, photo upload, interview, progress, preview and correction UI; PR12 and PR29 in particular."
---

# premium-ui-ux

Read spec/02,04,05; implement one focused task per screen, polished typography and spacing, readable mobile, keyboard navigation, clear progress, errors and retry. Do not demand mandatory narrative or invent image choices; stage 3 picks actual photo, voluntary story always available as specified. Preserve exact user content. Render real Django data; no fake preview. Define design tokens and reusable HTML/CSS components without adding SPA or dependencies just for styling. Browser tests at mobile/desktop, real labels and focus, upload/skip/stop/resume/preview/correction/download. Save sanitized screenshots and inspect them; not just DOM assertions. Maintain visual restraint and no generic dashboard/AI filler. User-visible factual content and private thumbnails authorized; no generated decorative UI confused with documentary photo.

Use the normative handoff path recorded in PR-00. These instructions never override spec/contracts, owner scope, permissions, or budget.
