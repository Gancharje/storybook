# PR-08 — L1 real visual analysis pipeline: evidence

**SYNTHETIC TEST ONLY.** Nothing here is a photograph or anybody's data: the
photos of the tests are drawn by `tests/tools/make_photos.py`, the outputs of
L1 are hand-authored fixtures (`tests/fixtures/handoff/l1/`), and the only
live calls ever made on this branch's code are the Lead's probe and gate runs
of 2026-12-09/10 on drawn photos — nothing of a person was sent, and every
call is recorded in `docs/budget-ledger.json`, stage `PR-08`.
`overlay-example.png` is drawn from those fixtures.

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
PR-07's merged base — `main` at `df872d1` — and the integration items were
committed one per item (on this head: `009def6`, `b80d0d4`, `7cbcb6f`,
`c7b7dbf`), with the round's linting (`a9c43e2`) and the records (`a74d7ef`):
a refusal the runner pauses on (`budget_exhausted`, `budget_frozen`,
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

PR-07's named files, byte-identical to the base — one wall-clock failure,
the machine's, not a red code:

    bash ../../lanes/t.sh B8 tests/test_budget_guard.py tests/test_budget_commands.py \
      tests/test_limiter.py tests/test_gateway_completer.py tests/test_gateway_config.py \
      tests/test_jobs_worker.py tests/test_jobs_services.py tests/test_migrations.py \
      -q -p no:cacheprovider
    → 385 passed, 1 failed, exit 1 — the failure is
    `test_the_heartbeat_keeps_the_lease_while_the_handler_runs`, real threads
    and real clock: it passed alone once, failed alone on the next run with
    the code identical (the file is byte-identical to the base; the same
    false failure PR-07's third round recorded). Environmental, not changed,
    and never counted as green here: CI is the authority on this file.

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
alone since (`c7b7dbf`), and the batch is green at the final head. The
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

## The live probe

The Lead ran the first real paid L1 calls on 2026-12-09 (17:57–18:06), on
this round's starting head `a74d7ef`, through the wrapper, the real gateway,
guard and runner, on the first drawn photo of the example (`asset:p01`,
640x480, one flat colour). Every output was scanned for the key before it
was read; nothing of a person was sent. The findings, and what this round
changed because of them:

1. **Without a JSON output format the first live call cannot pass** (HIGH).
   `google:gemma@4-31b` answered a correct object inside a Markdown fence;
   the parser refused it `not_json`; the repair was fenced too. Four runs,
   eight paid calls, eight `invalid_output`, no accepted analysis. Changed
   (ruling L1): the L1 handler asks its logical call inside the gateway's own
   `response_format({"type": "json_object"})` frame — every attempt and the
   repair carry the format, which is part of what the logical call is (the
   fingerprint moves with it). The frame moved to `gateway.interface`
   (re-exported by `gateway.completer`), the one gateway module a layer may
   import under ruling D; the parser stays strict — the format only makes
   the model answer bare JSON. Seen red first on the scripted transport
   (`response_format` was `None` on both attempts), green after.
2. **A local id written as `obs:1`** (HIGH). With the format asked, the
   answer came back bare JSON and the validator refused one thing:
   `$.observations[0].local_id` — a colon marks a typed id that already
   exists (`asset:p01`), not a new local id. Changed (ruling L2): the prompt
   states the form of a NEW local id in one explicit sentence with examples
   (`obs_1`, `obj_1`, `req_1`) — letters, digits, `_` or `-` only, and that a
   colon is the mark of a typed id that already exists, never of a new local
   id. The schema and the validator are unchanged. This is a new prompt
   version: the revision is recorded in `tests/handoff.PROMPT_REVISIONS`, the
   v1.3 baseline stays the immutable A/B baseline
   (`docs/handoff-baseline.sha256`). The version that runs moved
   `10ae7b9a…` → `e3873986…` → `289bdc39…` (pinned at
   `tests/test_l1_prompt.py:30`); the `l1.md` copy's own hash moved
   `f70152c4…` → `1a4cbf1b…` → `cd4c788a…`.
3. **The repair answered `{}`** (MEDIUM, open). With one thing refused, the
   repair answered an empty object (3 output tokens) and was refused
   `missing_field`. Nothing changed in the gateway's repair this round:
   recorded as an open item for PR-32's calibration (one observation).

The money of the probe: six settled calls 0.00145507 USD and two whose
amounts the scratch probe's writer lost, recorded as estimated 0.00050 USD —
stage `PR-08`, cap 0.10, in `docs/budget-ledger.json` (entries `L-0005` …
`L-0012`).

The gate of the round is `manage.py l1_probe --live --trip <anchor trip id>
--asset <asset ref> [--stage <label>]` (and `--offline` over the fixture
answers): one analysis of one photo through the real handler and the real
runner, a document of the job, the analysis row and the call rows, exit 0
only when the analysis is ACCEPTED. The finding PR-07 carried (gemma's vision
`invalid_contract` on the live gate) has the cause of finding 1 — the gate's
vision call asked no JSON output format; the gate asks it since this round
(L5) — to be confirmed by the Lead's re-run of that gate.

Open items recorded in ADR-0037: finding 3 above (L3, for PR-32); the budget
refusal of a retryable failure costs the job one attempt — the pause branch
keeps the attempt where the wait branch gives it back (M5) — carried to the
jobs follow-up PR from `main`, no code change in this round.

## The live gate of the ninth round

The Lead ran the paid gate on the eighth round's head `70354c6`
(2026-12-09 23:54 — 2026-12-10 00:08; `google:gemma@4-31b`, stage `PR-08`,
cap 0.10; every output scanned for the key before it was read — none).
Seven paid calls, 0.00205148 USD in all (entries `L-0013` … `L-0019`),
and the first accepted analyses:

| Run | Photo | Job | Calls | Cost (USD) |
|---|---|---|---|---|
| 1 | photo 1 (`landscape.jpg`) | failed `invalid_contract` | 2, both `invalid_output` | 0.00021785 + 0.00029674 |
| 2 | photo 1 again | the SAME job printed, no call | 0 | 0 |
| 3 | photo 2 | **accepted** at the first attempt | 1 | 0.00036100 |
| 4 | photo 1, re-encoded copy A | failed `invalid_contract` | 2 | 0.00036576 + 0.00022326 |
| 5 | photo 1, re-encoded copy B | **accepted** by the repair | 2 | 0.00021805 + 0.00036882 |
| A | photo 1, fresh re-encoded copy, on the pushed head `1fc8c86` | **accepted** by the repair | 2 | 0.00021980 + 0.00039596 |
| B | photo 1, second fresh re-encoded copy, on `1fc8c86` | refused `invalid_contract` | 2 | 0.00021999 + 0.00044189 |

The three findings, and what the ninth round changed because of them:

1. **A normal answer is cut off at the bound** (HIGH, ruling N1). Run 4's
   first answer was a complete, correct object with FIVE objects; the
   provider cut it at `finish_reason: length` — `max_output_tokens` 500 —
   inside the fifth object, and the photo ended FAILED `invalid_contract`.
   About 110 tokens per object in the trip's language (Russian): a full
   object list does not fit in 500. Changed: `OUTPUT_TOKENS["l1"]` is 2000
   (`travelbook/gateway/config.py`, the reasoning in the comment at the
   table), and the L1 prompt is a NEW version (`289bdc39…`, pinned at
   `tests/test_l1_prompt.py:30`; the `l1.md` copy's own hash `cd4c788a…`
   after `1a4cbf1b…`; the v1.3 baseline stays the immutable A/B baseline, the
   revision is recorded in `tests/handoff.PROMPT_REVISIONS`) that states the
   size it is asked for — at most 8 observations, at most 8 objects, at most
   3 requests — where "a few meaningful" invited an exhaustive answer. The
   reservation and the cap derive from the constant; one L1 call is now
   estimated at about 0.0016 USD at the snapshot's prices (input $0.102,
   output $0.297 per million; the input part of the estimate is unchanged,
   the output reservation rose by (2000−500) × $0.297/M = 0.00044550).
2. **The repair of a cut-off answer could not succeed** (MEDIUM, ruling N2).
   Its sentence said only "Return the complete object, and nothing else" —
   the model, that could not fit the answer in the bound once, answered
   `{}` — and the note carried the refused answer's problems one line per
   place: run 4's refusal of `{}` was reported once per required field, so
   five identical `missing: …` lines went to the model as if they were five
   problems. Changed (`travelbook/gateway/completer.py`): the truncated
   sentence asks for the COMPLETE object and says to make it shorter —
   fewer objects and observations — if it must be, to fit; the note lists
   each DISTINCT problem once. Nothing else of the repair changes: one
   repair per call, the same problems, the same categories.
3. **The gate's document said nothing of what this run did** (MEDIUM,
   ruling N3). Run 2 — the gate run again for the photo of run 1 — printed
   the OLD failure as if it were this run's and did not say that no call
   was made. Changed (`l1_probe.py`): the document carries
   `asked_in_this_run` — false and the job's status when `enqueue` answers
   a job an earlier run made (the gate runs nothing; the exit stays at 1,
   since no analysis was accepted in THIS run), true when this run made the
   job. An operator asks an ended job's work again through the jobs API's
   retry (`jobs.services.retry(trip, job_id)`: a failed, canceled or stale
   job of the revision in force); the gate adds no retry of its own.

What the accepted answers show: `asset_id` kept, `local_id` of the form
`obs_1`, `obj_1` (the eighth round's L2 holds), descriptions in the trip's
language, boxes in [0,1] — the form is right on this head; run 3 was
accepted at the first attempt (485 output tokens, under the old bound of
500), run 5 by the one repair, the first proof the repair brings an answer
back.

**N1 is proven on the pushed head `1fc8c86`.** The Lead ran the paid gate
again on 2026-12-10 (01:07–01:08) on two fresh re-encoded copies of the
photo that was cut off (runs A and B above; both `asked_in_this_run` true;
every output scanned for the key — none). Run A: the first answer was `{}`
(2 output tokens) and the one repair answered a complete object with SIX
objects in 579 output tokens — more than the old bound of 500 — and it was
ACCEPTED: an analysis that would have been cut off at 500 is accepted at
2000. Run B: the first answer was `{}` (3 output tokens); the one repair
answered six objects in 734 output tokens but wrote its first key as
`)asset_id` — a stray leading character on the first key of an object, the
same class as the `-asset_id` of run 1 — and the job was refused
`invalid_contract`, nothing stored, the cost recorded. The refusal of run B
carried two problems, each distinct once — the ninth round's N2 behaving
live.

Open items for PR-32's calibration, with this evidence: the empty object
`{}` — 5 of the 15 recorded answers of the live runs, brought back by the
repair twice (runs 5 and A), not brought back twice (run 4; run B's repair
failed on the stray key); the stray leading character on the first key of
an object — 3 of the 15 recorded answers carry it, by answers: run 1's two
on `70354c6` (as `-asset_id` and as `-local_id`; the first element of
`observations` and of `objects` was not an object either, and the raw text
was not kept: the gate keeps nothing of an answer) and run B's repair on
`1fc8c86` (as `)asset_id`); calibration on real photographs (G2), none of
this drawn set being one. On the snapshot's default L1 model, 2 of the 4
jobs that called ended FAILED `invalid_contract` (5 of the 7 paid attempts
were refused — the four of the two failed jobs, and run 5's first, mended
by its repair), and a retry cannot re-ask (`attempts_exhausted`, the 422
branch of `gateway/completer.py`) — such a photo stays unanalysed until a
new revision analyses it again. With runs A and B, 3 of the 6 jobs that
called.

The money of the ninth round and its follow-up: eleven settled calls —
0.00205148 USD on `70354c6` (entries `L-0013` … `L-0019`; run 2 made no
call and has no entry) and 0.00127764 USD on `1fc8c86` (entries `L-0020` …
`L-0023`) — stage `PR-08`, cap 0.10, in `docs/budget-ledger.json`.

## Not run

The live gate of this round (`l1_probe --live`) is the Lead's — it ran on
the eighth round's head `70354c6` (runs 1–5 above) and again on the pushed
final head `1fc8c86` (runs A and B); nothing in the repository calls a
provider on its own. G1's proof for findings 1 and 2 is the Lead's accepted
analyses (runs 3, 5 and A); N1's proof is run A.
