# Outputs of L2 for the tests of PR-09 (synthetic)

**SYNTHETIC TEST ONLY.** The files here were hand-authored for PR-09 from the
case specifications of `evals/prompt_cases.json` of the handoff (PE-04 to
PE-06). They are not outputs of a live model, and they are not anybody's
photo, text or memories. Nothing here was copied from the handoff: the copies
of the handoff are under `examples/` and `tests/fixtures/handoff/README.md`
says how they are checked.

`cases.json` says of each file whether the host accepts it, or where and with
what code it refuses it, and which half of a case no validator can judge
(`semantic`: left to live and human review, status `not_run`). PE-06 is a
holdout case whose corpus is made by `tests/l2.py`: the runtime prompts are
never changed to make it pass.

The readable ids (`asset:p01`, `object:cup`, `observation:ob2`) stand for
canonical ids, as the examples of the handoff say.

Never put a real person's text or a real photo here.
