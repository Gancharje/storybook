# PR-15 evidence

Draft [PR #52](https://github.com/Gancharje/storybook/pull/52),
`tb/pr-15-snapshot`, base `86708551` (PR-14 squash).
Implementation head `89c2cb82ee60824e4ffd8287ec9a273f5c47246b`, before the records commit.
ADR-0045/0046 are provisional until the merge gate. The earlier
snapshot lane is not the evidence for this pull request.

## What ships

- A: independent corpus enumeration, original text and displayed labels,
  source index, classified diagnostics, historical versus selectable material.
  Protection is asset-level; obsolete requests and unsupported evidence
  are retired with diagnostics.
- B: immutable KnowledgeSnapshot rows, per-trip monotonic versions,
  deterministic complete-input digest, trip lock and current-only reuse.
- C: POST `/api/v1/trips/{id}/corrections` (correct/exclude/protect),
  append-only Correction rows, owner/revision validation and receipt-first
  idempotency; original answers unchanged, typed overlays, dependency
  traversal, atomic revision and corpus-generation advance.
- D: discarded-edge hashes (including missing targets, provenance and
  status), revision/generation checks before allocation, and pinned
  `require_current` guard for consumption/publication. Unaffected material
  remains eligible; downstream callers must hold their outer transaction
  through the final write.

## Commits before the records

| SHA (unambiguous prefix) | First line |
|---|---|
| `2b8e7568` | PR-15: the amended design and the decisions of the snapshot |
| `04386f30` | PR-15: tests of the corpus projections and the source coverage |
| `e7109211` | PR-15 A: the corpus projection and the source index |
| `3d303862` | PR-15: tests of the snapshot versions |
| `9e8c7991` | PR-15 B: the snapshot rows, the digest and the materialization |
| `31a36387` | PR-15 A: tests of the coverage enumeration and the diagnostics |
| `0d2a0ceb` | PR-15 A FIX: the coverage enumerates independently |
| `7aa2172a` | PR-15 A FIX: the original text and the labels separate |
| `bce1a6f3` | PR-15 A FIX: the diagnostics classify severity and account for the dropped |
| `2dc2c1a1` | PR-15: tests of the A strengthenings |
| `d0d8c13c` | PR-15: tests of the corrections |
| `bf555031` | PR-15 C: the corrections endpoint, the records and the invalidation |
| `81a03f1e` | PR-15 A: tests of the hero-request severity and the evidence eligibility |
| `cb4615c2` | PR-15 A FIX: the protection is asset-level and the eligibility propagates |
| `864328bd` | PR-15 A: tests of the reverse coverage and the hero nonselectability |
| `336c1406` | PR-15: tests of the invalidation and the late publication |
| `89c2cb82` | PR-15 D: the discarded-edge digest and the late-publication fence |

## Lead's local checks

Reported selections, not commands executed by the connector coder.
Portable pytest selectors below identify the files; exact local wrappers,
flags, elapsed times and separate exit codes were not supplied.

| Batch / head | Selection and result |
|---|---|
| A `04386f30` → `e7109211` | 6 RED → 6 passed (corpus) |
| B `3d303862` → `9e8c7991` | 15 RED → 15 snapshot cases within 21 corpus/snapshot passed |
| A fixes `bce1a6f3` | corpus and snapshot: 27 passed |
| A strengthenings `2dc2c1a` | corpus and snapshot: 33 passed |
| C `d0d8c13c` → `bf555031` | 12 RED (Resolver404) → 45 corpus/snapshot/corrections passed |
| A reread `81a03f1e` → `864328bd` | exactly two new defect pins RED; rest passed → 47 editorial passed |
| D `336c1406` → `89c2cb82` | 6 RED / 3 GREEN (invalidation file) → all 56 editorial passed |

Reproduction selectors (run at the appropriate named commit):

```text
python -m pytest tests/test_editorial_corpus.py -q
python -m pytest tests/test_editorial_snapshot.py -q
python -m pytest tests/test_editorial_corpus.py tests/test_editorial_snapshot.py -q
python -m pytest tests/test_editorial_corrections.py -q
python -m pytest tests/test_editorial_corpus.py tests/test_editorial_snapshot.py tests/test_editorial_corrections.py -q
python -m pytest tests/test_editorial_invalidation.py -q
python -m pytest tests/test_editorial_invalidation.py tests/test_editorial_corrections.py tests/test_editorial_corpus.py tests/test_editorial_snapshot.py -q
```

The Lead reports clean local statics and `makemigrations --check` at
`89c2cb82` (also clean migration check after B). The usual static
selectors are `python -m ruff check .`, `python -m ruff format --check .`
and `python manage.py makemigrations --check --dry-run`; the precise
local invocations and formatter count were not supplied. The editorial
migration walk reported after B was fresh; the interview walk was
proven earlier. No populated editorial forward/reverse/forward run
has been supplied for the completed A–D implementation. The migrations
are editorial 0001/0002 and trips 0003/0004; the final migration and
broader regression verification remain part of the Lead's gate.

## Exact-head CI

Implementation head `89c2cb82`:
[CI #462](https://github.com/Gancharje/storybook/actions/runs/48891554087).
When read before these records, engineering-kit, secret-scan and
security passed; lint failed on inherited I001
(`tests/test_editorial_corrections.py:9`) and DJ008
(`travelbook/editorial/models.py:56`); test and docker were running.
No new Ruff-check findings in D. The Lead's clean local statics are
separate evidence, not a green run on the pushed tree. CI on the records
commit must be read separately; it cannot be recorded in that same
commit in advance.

## Limits and gate

The code reviewer's connector could not see the repository during the
design reading; the Lead confirms the spec/02 endpoint wording from
the pack. The Lead closed A–D on the reported local evidence; the final
whole-PR independent reviews and exact-head green CI are outstanding.
The tests cover the correction API and selected lock interleavings,
not every possible schedule. No live model call, narrative/layout,
actual publishing writer or deployment is introduced. The publication
guard is for future consumers, which must keep the trip lock through
the write. The Lead alone controls the merge.
