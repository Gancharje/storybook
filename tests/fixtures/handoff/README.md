# Synthetic examples of the handoff (test fixtures)

The files under `examples/` here are byte-for-byte copies of the `examples/`
directory of the TravelBook handoff v1.4 ZCode, copied in PR-03.

**They are synthetic test data, hand-authored for the handoff. They are not
the output of a live model, and they are not anybody's memories, text or
photos.** The fixture itself says so: `context_fixture.json` carries the label
`SYNTHETIC TEST ONLY`.

## How the copies are checked

- Every file's SHA-256 equals the line of the same path in
  `docs/handoff-baseline.sha256` (the section "synthetic_examples"). The test
  `tests/test_contracts.py` compares them on every run, and fails on a file in
  this directory that is not listed there.
- `.gitattributes` keeps the bytes of `tests/fixtures/handoff/**` as they are:
  no end-of-line conversion, on any platform. The files have the CRLF line
  endings and the UTF-8 encoding of the handoff.
- The files are never edited here. A change to an example is a new handoff
  version and a new baseline.

## How the tests read them

`tests/handoff.py` reads an example and supplies what `context_fixture.json`
names for a trip. The readable ids of the examples (`asset:p01`,
`object:cup`, `answer:a05`) are aliases for server-generated ids, as the
handoff's `examples/README.md` says: a test lets a photo, an answer or a topic
exist under that id, and maps the id of a record with a model (an object, a
claim, a memory, a request) to the record it made from the example.

`negative_cases.json` lists twelve mutations; the table `NEGATIVE_CASES` in
`tests/test_contracts.py` says which pull request rejects each one, and the
ones marked PR-03 are run there.

Never add a file to this directory that is not listed in that test. Never put
a real person's text or a real photo here.

## The `editorial/` folder — synthetic snapshots and plans of L5 (PR-16)

`editorial/` holds the input and output fixtures of the L5 global literary
plan, hand-written for the tests of PR-16 (`tests/test_editorial_plan.py`,
`tests/test_editorial_input.py`, `tests/test_editorial_apply.py`). They are
**synthetic test data** in the same sense as the examples above: not the
output of a live model, and not anybody's memories, text or photos. Each
snapshot says so itself, under the key `label`: `SYNTHETIC TEST ONLY`.

- `sparse_snapshot.json` is the context of the handoff's own `l5_plan`
  example read as the input of L5, so the handoff's example plan must be
  accepted against it; `rich_snapshot.json` and `rich_plan.json` are a
  second pair written for the richer cases (PE-13: two themes, a protected
  hero, a protected story without a photo).
- These files are **not** handoff copies: they are not listed in
  `docs/handoff-baseline.sha256` and the baseline test does not scan this
  folder. They may be edited as the tests evolve; a change to the handoff's
  own examples above is not.

Never put a real person's text or a real photo here either.
