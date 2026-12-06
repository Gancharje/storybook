# Independent PR-04 — photo normalization

Scope: independent implementation on chatgpt/*; no changes to main or GLM's branches. Base: 19fddaf1b6b03de67644bf22ffee481da13d6988.

Implemented bounded stream ingestion, filename validation, real JPEG/PNG/WebP decoding, format detection, decoded pixel limits, animation rejection, orientation, original and proxy checksums, clean 1600px JPEG proxy and 320px thumbnail. No GPS/time extraction in this slice. No duplicate suppression. White matte for transparency; aspect ratio preserved; no upscaling. This module returns original bytes and derivatives, but does not yet write storage or DB records.

Validation: python -m pytest -q tests/test_photo_normalization.py -> 25 passed (0.31s) in isolated local environment with real Pillow. Tests cover original byte equality, metadata removal, orientation dimensions, sizes, hashes, corrupt/empty/unsupported/animated files, path-like names and guard boundaries. Full repository CI, formatting, database migration/service, transaction quota, idempotency, removal, API/UI and persistent storage tests are pending. This is not a completed PR-04.

User supplied credentials out of band. None read into code or transmitted to GitHub. No live calls, no VPS changes, zero AI spend. Live budget remains shared with GLM; do not use separate $5 allowances. No deployment until owner coordinates isolation.
