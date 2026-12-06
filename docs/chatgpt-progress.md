# Independent ChatGPT implementation track

This track uses the merged PR-00–03 foundation at `19fddaf1b6b03de67644bf22ffee481da13d6988` (including PR #5). It is isolated from GLM's `tb/*` branches and `main`. Do not merge this draft into main while the two implementations are being compared. Integration target: `chatgpt/mvp`.

## Iteration 1 — PR-06 independent transport slice

Added the actual bounded Runware HTTP wire adapter, private image data URI construction, strict decoding via the existing contracts, usage/cost receipt, explicit pre-send authorization hook, and conservative no-retry handling. Added 28 offline tests. The transport is NOT a complete PR-06 or a production Completer. It has no application entry point. The PR-07 persistent ledger, verified role/parameter configuration, consent and call history are still required before live use.

Local isolated transport check: 28 passed (Python 3.13/HTTPX MockTransport/Pillow, extracted v1.4 fixture and schema, minimal local compatibility harness for the already inspected gateway/contract interfaces). This is not a full checkout test: direct clone/network and Django dependencies are unavailable in the local execution environment. Full repository CI and independent review remain pending. No real API calls, credentials, spend or VPS changes.

Next: finish PR-04/05 prerequisites in independent branches; wire complete PR-06 with model policy, offline fixture adapter and persistent model call records; implement PR-07 atomic shared budget. Never reset or duplicate the existing global $5 cap. Coordinate with GLM before any live tests or deploy; no shared production writes. Preserve handoff v1.4 scope, 200 photos, 39 components, five layers, fixed templates and the existing PR gates. No PR is marked complete by this slice.
