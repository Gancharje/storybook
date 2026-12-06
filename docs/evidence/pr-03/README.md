# PR-03 evidence

Commands run on the development machine (Windows x64) on 2026-12-06 against
the private PostgreSQL cluster, unless marked "CI". Nothing here contains
secrets, server addresses or personal paths.

## 1. Environment

No dependency changed. New files imported byte for byte from the handoff:
eight schemas, eight runtime prompts, the component registry and eleven
synthetic examples; `tests/test_contracts.py` compares each SHA-256 with
`docs/handoff-baseline.sha256`.

## 2. Targeted tests (final state of the branch)

```
python -m pytest tests/test_core_refs.py tests/test_contracts.py tests/test_knowledge.py tests/test_architecture.py
275 passed in 11.55s                                  exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
162 files already formatted                           exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
gitleaks protect --staged --redact (before every commit)
no leaks found                                        exit 0
```

The full suite, the image and the security jobs ran in CI on the pull
request; the run on the final commit and its result are in `PROGRESS.md`.

## 3. What the tests show

- Every example output of the handoff passes its contract; the negative cases
  N01, N03 and N08 are refused with the path and the reason by the contract
  checks; a malformed quote (N09) and a record of another trip (N12) are
  refused by the services that write a claim, an excerpt or a request.
- A reference that is dangling, of another trip, inactive, stale or of a kind
  without an owner is told apart; local IDs and the placeholder of an option
  follow their rules.
- A write made for a revision that moved on gets 409 and stores nothing, and
  the writer holds the row of its trip until it commits (watched from a second
  connection).
- Evidence cannot be changed or removed by the model, by the query set, by
  plain SQL or by an insert that turns into an update; it leaves only with a
  deleted trip — also when the trip holds corrections and a component.
- Two defects found by the tests on the way were fixed: a reference handed
  over as an object instead of text was read as nothing, and the evidence row
  stored the text `None`; a claim retracted between two calls was still
  accepted by a later write, which now re-reads the claim.

## 4. Independent review

One read-only review by an independent agent before the merge (85 tool calls,
nothing executed): no high, four medium, ten low. Fixed here, each with a
regression test (the block "Found by the independent review" in
`tests/test_knowledge.py`, one test each in `tests/test_contracts.py` and
`tests/test_core_refs.py`):

- medium: an excerpt was kept as exact when no cited answer could be read;
  the revision check did not lock the row; three protected relations kept a
  deleted trip alive; a list constraint checked one column of four;
- low: unchecked parameters of a host-made request; the rule of the text
  bypassable through `catalog`; a caller-supplied `verified`; exceptions
  instead of problems on malformed types; the size limit of an output; the
  spellings of a UUID; the search path of the trigger function.

Left as they are, on purpose: a local ID declared by the host's own code is
trusted when it is mapped (by design); a redelivered job that would double
records is the subject of PR-05 and PR-08 — no entry point reaches these
services before them.

## 5. Not done here

No live model call, no coverage target, no mutation testing (owner's fast
track). The resolvers for kinds whose models come with later pull requests
(assets, answers, topics, funnels, units) are supplied by tests until then.
