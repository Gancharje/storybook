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
262 passed in 11.91s                                   exit 0
python -m ruff check travelbook tests
All checks passed!                                     exit 0
python -m ruff format --check travelbook tests
126 files left unchanged                               exit 0
gitleaks protect --staged --redact (before every commit)
no leaks found                                         exit 0
```

The full suite, the image and the security jobs ran in CI on the pull
request; the run and its result are in `PROGRESS.md`.

## 3. What the tests show

- Every example output of the handoff passes its contract; the negative cases
  N01, N03, N08, N09 and N12 are refused with the path and the reason.
- A reference that is dangling, of another trip, inactive, stale or of a kind
  without an owner is told apart; local IDs and the placeholder of an option
  follow their rules.
- A write made for a revision that moved on gets 409 and stores nothing.
- Evidence cannot be changed or removed by the model, by the query set or by
  plain SQL; it leaves only with a deleted trip.
- Two defects found by the tests on the way were fixed: a reference handed
  over as an object instead of text was read as nothing, and the evidence row
  stored the text `None`; a claim retracted between two calls was still
  accepted by a later write, which now re-reads the claim.

## 4. Not done here

No live model call, no coverage target, no mutation testing (owner's fast
track). The resolvers for kinds whose models come with later pull requests
(assets, answers, topics, funnels, units) are supplied by tests until then.
