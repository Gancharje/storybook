# PR-20 evidence

Commands run on the development machine (Windows x64), one pytest process at
a time under the load rules of 2026-12-08/09, against the lane's own
database. Nothing here contains secrets, server addresses or personal
paths. The branch head of this round is `5881bdc`; the full suite is not
run locally — it runs in CI, on the head the Lead pushes.

## 1. Environment

No dependency was added; the lock file is unchanged. PR-19's fix round
(`f201e94`) is merged into the lane (no-ff, `feace76`): the catalog's lock
order, the rules from `components.json`, written-once components, the
certainty of a located object. The registry, the schemas and the fixtures
of the handoff are unchanged. `docs/dependencies.md` already carries the
PR-20 row (`Write: 04, 19; Merge after: 19`); nothing was added to it by
either fix round.

## 2. Tests (final state of the branch)

Every count below is the output of exactly the command printed, in the
working copy, from `bash lanes/t.sh D <files> -q -p no:cacheprovider`:

```
tests/test_catalog.py tests/test_knowledge.py tests/test_artwork.py
tests/test_artwork_cutout.py tests/test_artwork_photos.py
tests/test_artwork_production.py tests/test_architecture.py
tests/test_migrations.py
→ 434 passed                                            exit 0
```

"Before" in the sections below counts the same eight files: 307 passed at
the head the second review read (`3ce78d3`, after the first fix round);
416 passed at the head the third review read (`53986f1`, after the second
fix round). The rounds added the tests of the rulings and re-pinned the
ones that passed while behaviour was broken.

```
python -m ruff check .            → All checks passed!      exit 0
python -m ruff format --check .   → 215 files already formatted   exit 0
python manage.py makemigrations --check --dry-run
                                  → No changes detected     exit 0
python -I tools/test_check_engineering_kit.py
                                  → OK                      exit 0
python -I tools/check_engineering_kit.py .
                                  → engineering kit: PASS   exit 0
```

## 3. What the tests show

- One lock order (Y1): a person's exclusion and a job's file registration
  race on two connections, repeated — the trip's row first, the request's
  second, and the database ends neither.
- Every end of a job settles its request (Y2, Y4, Y6): the handler fails it
  on a refusal, a 422, an unsupported type, a place outside the slot; a
  worker that lost the lease settles nothing; a retryable failure leaves
  the request queued; the ends without the handler — a revision advance, a
  cancel, an exhausted job — are settled by `production.reconcile(trip)` at
  the next read, and a job still live leaves its request queued.
- The cutout's alpha is the mask the checks passed (Y3): a rectangle inset
  by one pixel is refused; the file's alpha is the validated mask, shade
  for shade. `MemoryError` is never a refusal (Y5).
- The cut, the document, the sizes (Y8–Y11): a place below the rules'
  print minimum is refused; an object the analysis only supposes is not
  scheduled as located; a four-clause BSD text is read as BSD-4 and
  refused; pixels and bytes are checked again after the decode.
- The catalog's own measurement (Y12, Y16): a component's byte size is
  what `files.measure` measured, not the producer's number; a storage
  trouble is never a refusal; `produce_component` runs through the runner
  with a real job row, and a redelivered message answers its checkpoint
  without producing twice.
- The hero is the exact photo the request names (a real `trips.Asset` made
  through the upload service of PR-04; an MPO original is one of them, and
  the tests assert the file is an MPO of two frames); a protected subject
  is not cut; a panorama with nothing that says where to cut is contained,
  not cut blind; a montage shows each photo whole in its own cell.
- The consent of the trip is the rule of record: the service refuses a trip
  without it, and the production guard stands behind what the service can
  never hold (Y14; the per-asset flag is OPEN with the owner).

## 4. Decisions of the fix rounds

`docs/decisions.md`, ADR-0049, as amended in the third round: the ends of a
job and their settles (items 1 and 4), the checkpoint (3), the one lock
order (4 and the consequences), no byte-size column and when one is needed
(6), what is located (7), the contain fallback and the renderer's duty (8),
the consent of the record and the OPEN per-asset flag (9), and the ask for
production — its caller and its order (10). Reported upward during the
second round and settled by the merge: the catalog's lock order is
PR-19's, trip first.
