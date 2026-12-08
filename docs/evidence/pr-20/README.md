# PR-20 evidence

Commands run on the development machine (Windows x64, one pytest process at
a time under the load rules of 2026-12-08) against the lane's own database,
unless marked "CI". Nothing here contains secrets, server addresses or
personal paths.

## 1. Environment

No dependency was added. The lock file is unchanged; the producers of the
photo types use Pillow alone, as PR-04 already brought it. The registry, the
schemas and the fixtures of the handoff are unchanged. `docs/dependencies.md`
already carries the PR-20 row (`Write: 04, 19; Merge after: 19`); nothing
was added to it by this fix round.

## 2. Targeted tests (final state of the branch)

```
bash lanes/t.sh D tests/test_artwork.py tests/test_artwork_cutout.py
     tests/test_artwork_photos.py tests/test_artwork_production.py
     tests/test_architecture.py
65 + 39 + 38 + 44 passed                            exit 0
python -m ruff check .
All checks passed!                                  exit 0
python -m ruff format --check .
14 files already formatted                          exit 0
```

The full suite, `makemigrations --check --dry-run` and the engineering-kit
checks ran once on the final state; their results are in `PROGRESS.md`.

## 3. What the tests show

- The hero is the exact photo the request names: opened by the key of its
  own `trips.Asset` row, its bytes must carry the hash the record names; a
  swapped file, a removed file and a removed photo are refused by name, and
  a look-alike photo of the same trip is never substituted.
- The photos of every test are real `trips.Asset` rows made through the
  upload service of PR-04 (`add_assets`); an MPO original -- which the
  intake accepts -- is uploaded through the service and produced.
- Every photo type is registered with its origin, its producer, its
  geometry (place, focal point, subjects, assets, byte size) and its
  provenance; the file is what the catalog measured, and the original is
  untouched.
- A refusal of the production ends the job as a 422 that is never asked
  again, with the reason and the payload path; a place the type does not
  take is refused before any file is read, and the request stays queued.
- A job delivered twice answers its checkpoint and makes nothing twice; a
  stale job settles its request by a compare-and-set on the request's
  revision and leaves no component and no file; a registration that ends in
  a database error leaves its file in place.
- A protected subject is not cut: a panorama with nothing that says where
  to cut keeps the whole photo (`fit: contain`, origin document); the frame
  moves to hold a subject and gives the cut up when it cannot.
- A montage shows each photo whole in its own cell with a gap; any tile
  scaled up reports `below_target`; one photo named twice is refused.
- The cutout is made only while a licensed local model runs here; its alpha
  is real (opaque subject, transparent around it) and inset by one pixel;
  a crop wearing a mask is refused.
- A document (V12) is saved as a PNG; a produced file is under
  `MAX_IMAGE_BYTES`; a produced file is resampled once or never.

## 4. Decisions of the fix round

`docs/decisions.md`, ADR-0049: the refusal that ends a job, the
compare-and-set that settles a request, the orphans of an unknown commit
(PR-30), the byte size in the geometry, what is located, the contain
fallback of the panorama, the consent of the trip, and `production.enqueue`
awaiting its caller in the layout PRs. Reported to the Lead, not changed
here: the lock order inside `catalog.lifecycle` (the request row before the
trip row in `register_file` and its sibling moves), and a `byte_size`
column of `catalog.Component`, whose geometry carries the size meanwhile.
