# Synthetic plans for the tests of the interview (PR-11)

Hand-authored outputs of L3 for the tests of `travelbook.interview`. They are
**synthetic**: written to make a plan take each of its paths once, not the
output of a live model, and not anybody's memories, photos or words.

Every file carries `"label": "SYNTHETIC TEST ONLY"` and holds its output under
`l3`, in the shape of `contracts/l3.schema.json` as the real contract requires
it. The references are the readable ids of the handoff's examples
(`topic:food`, `topic:street`, `memory:m01`, `asset:p01`, `asset:p02`); a test
maps them to the canonical references of its own trip (`tests.test_interview_kit`).
The photos behind them are real uploads of the synthetic images under
`fixtures/photos`.

| File | What it makes a plan do |
|---|---|
| `transitions.json` | `kitchen`: its first stage passes straight to the third (a stage skipped); `street`: its third stage does not apply (never shown); `homeward`: about a memory, it ends after its first stage |
