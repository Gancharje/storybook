# PR-20 evidence

Commands run on the development machine (Windows x64), one pytest process at
a time under the load rules of 2026-12-08/09, against the lane's own
database. Nothing here contains secrets, server addresses or personal
paths. The head of the sixth fix round's code is `2ba2e00` (the records
commit follows it); the full suite is not run locally — it runs in CI, on
the head the Lead pushes. Sections 1–4 record the third round's evidence
(counts kept current by the rounds after it); section 5 is the fifth
round's, after the fourth fix round; section 6 is the sixth round's, after
the fifth fix round.

## 1. Environment

No dependency was added; the lock file is unchanged. PR-19's fix round
(`f201e94`), its small round (`75011f0`) and its fourth round (`5b8ff34`)
are merged into the lane (no-ff, `feace76`, `1e87ae6`, `5a8a673`): the
catalog's lock order, the rules from `components.json`, written-once
components, the certainty of a located object. The registry, the schemas
and the fixtures of the handoff are unchanged. `docs/dependencies.md`
already carries the PR-20 row (`Write: 04, 19; Merge after: 19`); nothing
was added to it by any fix round.

## 2. Tests (the head of the sixth fix round)

Every count below is the output of exactly the command printed, in the
working copy, from `bash lanes/t.sh D <files> -q -p no:cacheprovider`:

```
tests/test_catalog.py tests/test_knowledge.py tests/test_artwork.py
tests/test_artwork_cutout.py tests/test_artwork_photos.py
tests/test_artwork_production.py tests/test_architecture.py
tests/test_migrations.py
→ 446 passed                                            exit 0
```

"Before" in the sections below counts the same eight files: 307 passed at
the head the second review read (`3ce78d3`, after the first fix round);
416 passed at the head the third review read (`53986f1`, after the third
fix round); 439 passed at the head the fifth review read (`5c2269c`, after
the fifth fix round). The rounds added the tests of the rulings and
re-pinned the ones that passed while behaviour was broken.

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

## 5. The fifth fix round (after the fourth fix round)

The fourth independent review read head `b3cb234`: FIX FIRST — 0 high,
1 medium, 7 low (DD1–DD8). The rulings, each by its letter, and what
answers it:

- **DD1** (medium): `production.retry` answers a dead job when the same
  place is passed. The door looks the newest job up first and re-queues it
  when no place is given or the place asked for is the job's own; another
  place makes a new job. Test `test_the_same_place_through_the_door_runs_the_dead_job_again`
  ran RED first (the door answered the still-failed row), then green
  through the runner.
- **DD2**: the four-clause licence is named by its advertising clause —
  `all advertising materials mentioning`, the phrase that ends the
  three-clause licence's third clause no longer decides. The fixtures
  carry the SPDX texts of both licences (`BSD_3`, `BSD_4` in
  `tests/tools/photos.py`); a real BSD-3 text read BSD-4 before the fix
  (shown against the old logic) and reads BSD-3 now; BSD-4 stays refused
  (fail-closed unchanged). Tests: `test_the_spdx_texts_of_the_two_licences_are_named_right`,
  `test_a_four_clause_license_is_read_as_what_it_is_and_refused`.
- **DD3**: the two race tests hold the maker BEFORE the trip's row is
  taken and assert that the exclusion ends. On the old request-first
  order, made temporarily in `lifecycle.text_target` and
  `lifecycle.register_file`, both tests failed with a real PostgreSQL
  deadlock ("OperationalError: deadlock detected" on
  `catalog_componentrequest`, both tests, 21 s) within their timeouts;
  restored, both pass (2 passed, 43 s).
- **DD4**: the constancy test reconciles one trip that holds one and then
  five waiting requests — the query count stays 3
  (`test_the_reconciliation_reads_the_trip_once_what_ever_the_queue`).
- **DD5**: the ask makes the job before the request's row is locked (a
  refusal under the lock rolls the job back with the transaction);
  `artwork.services.schedule` is private (`_schedule`, out of `__all__`),
  so no public door leaves a request queued without a job. Test
  `test_no_public_function_leaves_a_request_queued_without_a_job`: the
  state only the lifecycle's own move makes is produced by no public
  function as it stands; the ask gives it the job and the runner makes it
  ready.
- **DD6**: a bad montage tile is refused about `$.payload.asset_ids`
  through the per-tile helper (`yield from`), and the helper is let go
  with its source: a stand-in `read` proves the previous source is
  collected before the next photo decodes, and fails on the old single
  generator. Tests: `test_a_bad_tile_is_refused_about_the_photo_the_payload_names` (red first),
  `test_a_montage_holds_one_photo_while_the_next_decodes`.
- **DD7** (for PR-19's lane to cherry-pick; the commit touches only
  `travelbook/catalog/files.py` and `tests/test_catalog.py`): `files.measure`
  opens the picture once, outside the decoder's refusals — an `OSError` of
  the storage is never "does not decode". The transient test also fails
  the second open (the one that carries the header and the pixels), red on
  the old two-open form, green restored
  (`test_a_transient_storage_error_is_asked_again_not_refused`).
- **DD8** (records): this section; ADR-0049 item 4 (the lock order as the
  code holds it — the trip's row, then the request's, then the job's; the
  reconciliation after the revision check, not "at the top"; the fence's
  unfenced branch recorded as the stand-ins' only); item 10 (the doors'
  caller contract, `production.retry` recorded); the checkpoint docstring
  completed in `production._kept` ("what a redelivery must not pay for
  twice"); `PROGRESS.md` — the lane rows, the fifth-round bullet, the
  layout caller note.

Counts, one pytest process at a time, exactly the commands printed:

```
bash lanes/t.sh D tests/test_catalog.py tests/test_knowledge.py
     tests/test_artwork.py tests/test_artwork_cutout.py
     tests/test_artwork_photos.py tests/test_artwork_production.py
     tests/test_architecture.py tests/test_migrations.py
     -q -p no:cacheprovider
→ 439 passed            exit 0        (434 at `b3cb234`, before the round)

python -m ruff check .            → All checks passed!            exit 0
python -m ruff format --check .   → 215 files already formatted   exit 0
python manage.py makemigrations --check --dry-run
                                  → No changes detected           exit 0
```

The seven commits of the round, in order: `7e1a1af` (DD1), `7549199`
(DD2), `f5c2731` (DD3), `9ffac34` (DD4), `f02663d` (DD5), `5c9d7da`
(DD6), `f31c430` (DD7); the records commit follows. Full suite: not run
locally, for CI.

## 6. The sixth fix round (after the fifth fix round)

The fifth independent review read head `5c2269c`: MERGE — 0 high, 0
medium, 4 low (E1–E5). The rulings, each by its letter, and what answers
it:

- **E1**: `production.retry` compares the raw target with the newest job
  only — a place above the type's longest side is stored reduced by
  `place_of` (a header asked as (1800, 600) is a job of [1795, 598]), so
  the same place through the door missed its job and answered the dead row
  as it is. The door now looks the job up by `payload__contains` of the
  request and the place as `place_of` gives it; with no place given, the
  newest job of the request, as before. A place the type does not take is
  422 at the door. Tests: `test_the_reduced_place_of_a_header_runs_its_dead_job_again`
  and `test_of_two_dead_jobs_the_older_place_runs_its_own_job` ran RED
  first (the door answered the still-failed row), then green through the
  runner; the six door tests beside them re-pinned green.
- **E2**: `artwork.services.retry` becomes `_retry`, out of `__all__` —
  the move is the door back in's own, as `schedule` already is the ask's.
  Tests: `test_schedule_and_retry_are_not_public_on_the_services` ran RED
  first (`retry` was public), green after the rename (call sites:
  `production.retry`'s one caller, the docstring of `lifecycle.retry`, and
  the tests that name the move);
  `test_an_approved_request_that_cannot_be_made_leaves_no_job_row` proves
  the ask's order on the statements' effect — an approved request that
  cannot be made gets the 409 and leaves no job row (green first: the
  order DD5 made, the proof was missing).
- **E3**: the one order read on the statements, in the manner of the
  catalog's own lock test: `test_the_doors_lock_the_trip_first_and_make_the_job_before_the_request`
  — in `enqueue` and in `retry` the first `FOR UPDATE` is on `trips_trip`;
  in `enqueue` the `INSERT INTO "jobs_job"` comes before `FOR UPDATE OF
  "catalog_componentrequest"`. Green first: the order the doors hold, the
  proof was missing.
- **E4** (PR-19's lane cherry-picks it; the commit touches only
  `travelbook/catalog/files.py` and `tests/test_catalog.py`): a read error
  of the decode — an `OSError` with the system's own error number, raised
  by `image.load()` after the file was opened — is the storage's and not
  the content's: it raises as it is, and the attempt is asked again. The
  two refusals that are the content's stay (an absent file at the first
  open; a picture the decoder's own word refuses). Tests:
  `test_a_read_error_in_the_middle_of_the_decode_is_asked_again_not_refused`
  ran RED first (the transient error left as the 422 that says the file
  does not decode); `test_a_transient_storage_error_at_the_hashing_open_is_asked_again_not_refused`
  proves the hashing's own open the same way (green first: the behaviour
  held, the proof was missing).
- **E5** (records): this section; the reconcile docstring says the call
  follows the revision check of `availability`, not "at the top";
  ADR-0049's status and item 10 (the move is `_retry`, the job looked up
  by the place as `place_of` gives it); `PROGRESS.md` — the lane rows, the
  sixth-round bullet, the third round's commits named as the log holds
  them, the fourth round's C2 and C4 marked as history (DD3 and DD2 of the
  fifth round supersede them).

Counts, one pytest process at a time, exactly the commands printed:

```
bash lanes/t.sh D tests/test_catalog.py tests/test_knowledge.py
     tests/test_artwork.py tests/test_artwork_cutout.py
     tests/test_artwork_photos.py tests/test_artwork_production.py
     tests/test_architecture.py tests/test_migrations.py
     -q -p no:cacheprovider
→ 446 passed            exit 0        (439 at `5c2269c`, before the round)

python -m ruff check .            → All checks passed!            exit 0
python -m ruff format --check .   → 215 files already formatted   exit 0
python manage.py makemigrations --check --dry-run
                                  → No changes detected           exit 0
```

The six commits of the round, in order: `a2bd493` (E1), `3736825` (E2),
`dd407b3` (E3), `92c98a0` (E4), `2ba2e00` (the E3 test's line, formatted);
the records commit follows. Full suite: not run locally, for CI.
