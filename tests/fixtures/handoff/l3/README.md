# Outputs of L3 for the tests of PR-10 (synthetic)

**SYNTHETIC TEST ONLY.** The files here were hand-authored for PR-10 from the
case specifications of `evals/prompt_cases.json` of the handoff (PE-07 to
PE-09) and from its negative case N04. They are not outputs of a live model,
and they are not anybody's photo, text or memories. Nothing here was copied
from the handoff: the copies of the handoff are under `examples/` and
`tests/fixtures/handoff/README.md` says how they are checked. `n04_generated_image.json`
is the handoff's own synthetic example `l3.json` with one generated ID added
to the photos of stage 3.

`cases.json` says of each file whether the host accepts it, or where and with
what code it refuses it, and which half of a case no validator can judge
(`semantic`: left to live and human review, status `not_run`). The budget
half of PE-09 (eleven visual funnels active while forty steps remain) is made
by `tests/l3.py`, so that the trip can be given any number of topics: the
runtime prompts are never changed to make a case pass.

The readable ids (`asset:p01`, `topic:food`, `memory:m01`) stand for canonical
ids, as the examples of the handoff say.

Never put a real person's text or a real photo here.
