# PR-08 — L1 real visual analysis pipeline: evidence

**SYNTHETIC TEST ONLY.** Nothing here is a photograph or anybody's data: the
photos of the tests are drawn by `tests/tools/make_photos.py`, the outputs of
L1 are hand-authored fixtures (`tests/fixtures/handoff/l1/`), and no model was
ever called on this branch. `overlay-example.png` is drawn from those fixtures.

## What was built

The L1 layer of `travelbook/knowledge`: the prompt and the versions of an
analysis (`l1.py`), the job of one photo and the barrier (`l1_job.py`), the
writer of the records (`analysis.py`), the bbox QA overlay
(`overlay.py`, `manage.py l1_overlay`), and the progress route and page
(`api/l1.py`, `web/l1.py`). The records live in `travelbook/knowledge/models.py`;
the decisions are `docs/decisions.md`, ADR-0037. The gate of the storage rule
is `core.text.unstorable` — the one rule of a storable text lives in
`travelbook/core/text.py` (the lowest layer, which every app may import),
said by the validator, applied by the knowledge services and by the catalog's
`text_problems`, and handed on by `contracts.checks`. The pinned fonts are
loaded by `travelbook/core/fonts.py`, which never lets Pillow search the
system's font directories.

## What was tested (all offline, against the lane's own database)

- The validator and the prompt: what the host accepts of an output of L1
  (`tests/test_l1_validate.py`), what the model is sent
  (`tests/test_l1_prompt.py`).
- The job end to end (`tests/test_l1_pipeline.py`): what is stored — the
  analysis, observations, object candidates, evidence with provenance, the
  requests — that refused outputs, moved revisions and removed photos leave
  nothing behind, the record is written once down to a trigger, two writers
  for one photo store one analysis, exactly one generation of an analysis is
  in force whichever prompt version is back (the test runs A, B, then A
  again), and every generation makes the request for the photo itself. The
  parity property has its own tests: what the pre-call validator refuses, the
  writer refuses with the same verdict, per fixture case and for the cases of
  the review rounds (forward request references, unstorable characters in
  every free text).
- The barrier (`tests/test_l1_barrier.py`): the counts, what is run again, the
  photos that are not ready yet (the barrier refuses while any active photo is
  not ready), removed photos, and the real road of the retry.
- The progress route and page (`tests/test_l1_progress.py`), on real photos;
  the overlay command and its picture (`tests/test_l1_overlay.py`); the
  storage keys and the pinned-font loader `travelbook/core/fonts.py`
  (`tests/test_storage.py`, `tests/test_core.py`); the blank-setting
  refusals and the 503 of a deployment without a model; the migrations, the
  architecture map and the knowledge services (`tests/test_migrations.py`,
  `tests/test_architecture.py`, `tests/test_knowledge.py`).

Six independent reviews were fixed in this branch: the first (9 findings),
the second (FIX FIRST — 0 high, 4 medium, 11 low; rulings T1–T8), the third
(FIX FIRST — 0 high, 1 medium, 7 low; rulings F1–F9), the fourth (FIX FIRST —
0 high, 1 medium, 7 low, of `eb793c5`), the fifth (MERGE, of `05e3709`,
before the rebase) and the sixth (FIX FIRST — one medium, the CI failure: no
process could start in `LLM_MODE=live`; the rest low, of the rebased lane
`045fda2`), fixed by the round on `045fda2`. Each finding has its regression
test or the change it names. After the sixth round the lane was synced onto
PR-07's final head `09a557b` — the 35 own commits rebased over the last
foreign commit `4cd4636` (five conflicts, all in the records; no code
conflict) — and the integration items were committed one per item: a
refusal the runner pauses on (`budget_exhausted`, `budget_frozen`,
`result_accepted`) is no failure of the photo — the job ends PAUSED with
the gateway's sentence, nothing paid, no failed row, no second call (item
(e), closed); K6 closed by the start's own refusals (a started process
resolves its completer without a `ConfigError`); a wait of the gateway
(`busy`, `attempt_underway`) is no failure either and costs the job no
attempt (V7); V5 needed no change. ADR-0037 records the amendment.

## Commands (development machine, lane database `lane_b8`)

The sync round, at its final head — PR-08's thirteen test files:

    bash ../../lanes/t.sh B8 tests/test_l1_pipeline.py tests/test_l1_validate.py \
      tests/test_l1_prompt.py tests/test_l1_barrier.py tests/test_l1_progress.py \
      tests/test_l1_overlay.py tests/test_storage.py tests/test_core.py \
      tests/test_contracts.py tests/test_knowledge.py tests/test_surface.py \
      tests/test_settings.py tests/test_architecture.py -q -p no:cacheprovider
    → 715 passed, 5 skipped, exit 0

PR-07's named files, byte-identical to the base, green:

    bash ../../lanes/t.sh B8 tests/test_budget_guard.py tests/test_budget_commands.py \
      tests/test_limiter.py tests/test_gateway_completer.py tests/test_gateway_config.py \
      tests/test_jobs_worker.py tests/test_jobs_services.py tests/test_migrations.py \
      -q -p no:cacheprovider
    → 385 passed, 1 failed, exit 1 — the failure is
    `test_the_heartbeat_keeps_the_lease_while_the_handler_runs`, real threads
    and real clock: it passed alone once, failed alone on the next run with
    the code identical (the file is byte-identical to the base; the same
    false failure PR-07's third round recorded). Environmental, not changed.

    ruff check . → "All checks passed!"
    ruff format --check . → "243 files already formatted"
    DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_b8 \
    DJANGO_SETTINGS_MODULE=travelbook.settings.test \
    python manage.py makemigrations --check --dry-run → "No changes detected"
    python -I tools/test_check_engineering_kit.py → OK
    python -I tools/check_engineering_kit.py . → "engineering kit: PASS"

The first version of the sync's start test mixed `override_settings` with
`monkeypatch` on the same settings keys and leaked `MODEL_CONFIG_PATH` into
the process — seen as the failure of `test_a_relative_path_is_taken_from_the_project_root`
in the first batch run; the live configuration is set with `monkeypatch`
alone since (`bbebcb0`), and the batch is green at the final head. The
sixth round's batch (nine files → 424 passed, 1 skipped, exit 0) and its
lint are on the earlier records. CI decides the batch and the full suite,
on the head the Lead pushes.

## The overlay artifact

`overlay-example.png` is a real output of `manage.py l1_overlay`: two drawn
fixture photos were added through `trips.services.add_assets`, analysed
through the real job with the fixture outputs, and the command wrote the
overlays into the private storage; one of them is copied here. The picture
shows the photo with the box of the object candidate the analysis located
(the cup: 0.2 0.25 0.7 0.8) and the line above it saying what the number
stands for — written in the pinned font of `TRAVELBOOK_FONT_ROOT` (the
repository's `.fonts`, fetched by `tools/fetch_fonts.py`). Where the fonts
are missing, the legend says so — the labels are withheld, and the boxes
and their numbers are drawn. The test of the pinned legend skips with
"the pinned fonts are not fetched here (tools/fetch_fonts.py)" where the
fonts are not on the machine.

Regenerate it with the command of the repository, on any trip whose photos
are analysed (a trip is prepared offline the way the tests of
`tests/test_l1_overlay.py` prepare theirs — with the stand-in of
`tests.l1.Photos` for the readable photo ids of the fixtures — drawn photos
stored for real, analysed through the job with the fixture outputs). From
the lane root, with the project venv:

    DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_b8 \
    DJANGO_SETTINGS_MODULE=travelbook.settings.test \
    python -m manage l1_overlay <trip id> --model <model id>

The command prints, per photo, the key of its overlay in the private
storage; the artifact is one of those files, copied here. The full suite:
in CI on the head the Lead pushes.

## Not run

Offline done; gate G1 (live model) not run — no live call was made, and none
is authorised for this branch.
