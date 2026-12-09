# PR-19 evidence

Commands run on the development machine (Windows x64) on 2026-12-08 in lane
D19 against that lane's own PostgreSQL database, unless marked otherwise.
Nothing here contains secrets, server addresses or personal paths. The PR's
decisions are ADR-0048; the review this fix round answers is
`zcode-env/reviews/pr-19-review-v1.md` (outside the repository).

## 1. Environment

No dependency changed. One migration added,
`travelbook/catalog/migrations/0003_component_written_once.py`: the
written-once trigger of a component (update, insert, delete), the request
status trigger extended to inserts, an index on the component's `cache_key`
and a GIN index on its `source_refs`. A test compares the trigger's table of
moves with `catalog.lifecycle.TRANSITIONS`, move by move.

## 2. Targeted tests (final state of the branch)

```
bash lanes/t.sh D19 -q -p no:cacheprovider tests/test_catalog.py tests/test_knowledge.py tests/test_artwork.py
230 passed                                            exit 0
bash lanes/t.sh D19 -q -p no:cacheprovider tests/test_catalog.py tests/test_knowledge.py tests/test_artwork.py tests/test_architecture.py tests/test_migrations.py
282 passed                                            exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format .   (then --check .)
4 files reformatted, 201 unchanged                    exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
```

The full suite ran once under the shared lock before the records commit; its
result is in `PROGRESS.md`.

## 3. What the fix round changed, finding by finding

- H1: no rule says whether a book may go without a type; a rule table that
  carries a type-level necessity does not start (test with a stray flag).
  Necessity is the chosen variant's business (ADR-0048, PR-23, PR-25).
- H2: a unit, a period and the bounds of a scale are grounded only where a
  cited record carries them; I04, I07 and I09 are unavailable and fall back
  to their text until the fields arrive (PR-13, PR-23). One claim cited
  twice inside I07, I08 and I09 is refused. The three tests the review
  named are here.
- M1: one lock order — the trip's row first, the request's second — in
  approve, schedule, retry, text_target and register_file; a repeated
  exclude-against-add_text race on real PostgreSQL ends with an answer and
  no `DeadlockDetected`.
- M2, L4, L14: a component is written once (model guard, trigger on update,
  insert and delete; a row leaves only with a deleted trip); a request is
  born a candidate; the review outcome has a service
  (`catalog.services.review`); `cache_key` and `source_refs` are indexed.
- M3, L3: the cache key covers the dependencies' facts (the named request's
  status and its component's content hash, active flag and review status);
  the claims of a memory enter the key sorted by reference.
- M4: `register_file` takes the capability profile and refuses, with 409, a
  production with no producer; "ready" requires that producer. The tests
  that registered under a profile without one use one that has it.
- M5: one source per fallback row — the catalog's own column, with V02
  (V01/V10, never generated art) and V12 (omitted, never a photo) where
  spec/04 wins, and I07/I09 to T05 only; the test names the source of every
  row.
- L1: `add_text` and `register_file` name the trip and answer to the locked,
  current row; the type, origin, producer and cutout alpha are said again
  under the lock.
- L2: schedule and retry re-check the payload and the capability under the
  lock; `producible` is no longer a caller's word.
- L5: text is written for a selected request only (approved or queued); a
  candidate is approved first; the status table and the trigger refuse
  candidate → ready. L6: a panel action is one the person confirmed, as a
  story scene's is. L7: a document is a real PDF (starts `%PDF-`, ends
  `%%EOF`, trailing whitespace allowed), the decoded format matches the
  key's suffix, the byte and pixel caps of a photo hold, and the measured
  size is kept.
- L9: `loosened()` is gone — the artifact test stores through the services;
  HOST_FIELDS is all nine names; every type refuses a wrong value, not only
  an extra member; a malformed local id is refused on both roads in.
- L10: the test revision helper writes a revision the way the services do
  (under the trip lock, limits in force, `jobs.revision_advanced`).
- L12, L16: a non-object request item is answered with a 422, not a crash; a
  reference is compared as it is written — either spelling of a UUID is the
  same claim.
- L13, L15: `evidence.facts` reads a real photo (pixels, size, format) and
  its docstring says which kinds still have no model; the docstrings of
  `catalog.services` and `in_force_problems` say what the code does now
  (the current contract is re-run; `spec_version` is not compared).

## 4. Independent review

One read-only review before the fix round (GLM-5.4, nothing executed):
verdict FIX FIRST — 2 high, 6 medium, 17 low; no owner-isolation hole, no
reachable paid or generated path. Every finding is answered above; the
review's integration items are recorded in ADR-0048: a bulk reference read
(L8 — the resolvers answer one reference at a time, so the cost of one
resolver call per distinct reference stands until a bulk read exists), the
model-call binding of PR-22, the unit/period/scale fields of PR-13 and
PR-23, and the reachability report of PR-25. The retry attempt cap, the
budget hook and contract versioning are out of this pull request's scope
(L11, recorded in the same ADR).

A second read-only review of the fixed head (GLM-5.4): verdict MERGE —
0 high, 0 medium, 10 low. Its lows are taken in a small round on top of
`f201e94`, one commit each, in the order of the review's rulings (P1…P10):
grounding by value per cited record, the caps before hashing and decoding
with the PDF sanity check that is not a parser, the lock of the request's
row alone with the revision in hand, migration `0003`'s reverse restoring
what `0002` made, the dependencies said again at make time, canonical
reference comparison, the profile port as a Protocol of the catalog and
nothing stored ready without a producer, each named test proving its name,
and the docstrings as the code is now.

## 5. The fourth round (from PR-20's review), and its follow-up

Two findings of PR-20's third review live in PR-19's files, and PR-19
merges first, so they are ruled here and taken on top of the small round:

- A storage that FAILS to read a file that is there -- permissions, an I/O
  error -- goes through `register_file` as the `OSError` it is: the attempt
  is asked again (the job runner's), never a 422 for what the content is
  not at fault for; a refusal of the content stays a 422. An ABSENT file is
  another thing, ruled in the follow-up: a key that was never saved stays
  absent, it is the producer's defect, and it is refused with its reason
  ("the file is not in the private storage"). The file a failed attempt
  leaves is an orphan, recorded for PR-30 (ADR-0048, consequences). Tests:
  `test_a_transient_storage_error_is_asked_again_not_refused` (a
  `PermissionError` of the storage; red without the fix, green with it: the
  same attempt asked again makes the component), the absent-file case of
  `test_a_file_that_is_not_there_or_not_of_the_type_is_refused` and of
  `test_no_generated_path_exists_in_this_build` (both back to the 422 with
  its named reason).
- The one door to a production: `schedule` is called by the layout's
  `enqueue` only, inside its transaction (PR-20 closes the door); a request
  left queued by a caller that stopped after `schedule` is the door's
  defect, not the lifecycle's. What the lifecycle promises is stated in
  ADR-0048 (item 9) and in the docstring, and held by
  `test_a_request_scheduled_and_left_there_is_not_stranded`: the
  lifecycle's own services end a queued request -- failed and asked again,
  or excluded -- or make it.

This README and `PROGRESS.md` name the head the round ends at; the records
commit of the round is the head of the branch.
