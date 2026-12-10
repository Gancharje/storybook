# PR-09 evidence

Commands run on the development machine (Windows x64, the private PostgreSQL
cluster the repository names at `127.0.0.1:5433`) on 2026-12-09, on the
integration round of the lane onto the final PR-05, PR-06/07 and PR-08
(rebased onto `7605a96`; the head the records commit rides on is `65fc3b8`).
Nothing here contains secrets, credentials or personal paths.

## 1. Environment

No dependency changed. The module was built offline; the live gate of
2026-12-10 made 19 paid calls, recorded in section 9 and in the ledger
(`docs/budget-ledger.json`, stage PR-09). L2 is written and tested offline
against the contracts of PR-03, the runtime prompts of the baseline,
and stand-ins for the assets service and the gateway (`tests/l1`,
`tests/l2`) — except two tests that drive the seam with PR-04 on real
uploaded rows (`tests/test_l2_with_photos.py`). The runtime prompts are the
v1.3 baseline byte for byte; `tests/test_l2_prompt.py` pins
`BASELINE_PROMPT_VERSION` to their SHA-256.

Every command below runs from the repository through the lane wrapper,
`PYTHONIOENCODING=utf-8 bash lanes/t.sh B <files> -q -p no:cacheprovider`,
against the lane's own database. One pytest process at a time; the full
suite is not run locally, for CI.

## 2. Targeted tests (one process per command; the code head of the merge-gate
round is `12951dc7` and the records commits follow it)

```
bash lanes/t.sh B tests/test_l2_grouping.py …
  55 passed                                            exit 0
bash lanes/t.sh B tests/test_l2_prompt.py tests/test_l2_records.py \
    tests/test_l2_scale.py tests/test_l2_topics.py tests/test_l2_validate.py \
    tests/test_l2_with_photos.py tests/test_contracts.py
  398 passed                                           exit 0
bash lanes/t.sh B tests/test_l2_job.py
  15 passed                                            exit 0
bash lanes/t.sh B tests/test_contracts.py tests/test_core.py \
    tests/test_l2_validate.py        (after the one-copy fix)
  329 passed, 2 skipped                                exit 0
bash lanes/t.sh B tests/test_l2_grouping.py tests/test_knowledge.py
  128 passed                                           exit 0
bash lanes/t.sh B tests/test_core_refs.py tests/test_surface.py \
    tests/test_architecture.py tests/test_jobs_services.py
  178 passed                                           exit 0
bash lanes/t.sh B tests/test_budget_guard.py tests/test_budget_commands.py \
    tests/test_limiter.py tests/test_gateway_completer.py \
    tests/test_l1_pipeline.py tests/test_gateway_config.py   (PR-07, PR-08)
  312 passed                                           exit 0
bash lanes/t.sh B tests/test_jobs_worker.py tests/test_jobs_services.py \
    tests/test_migrations.py
  141 passed, 1 failed                                 exit 1
bash lanes/t.sh B tests/test_settings.py
  136 passed, 1 skipped                                exit 0
```

The one failure is
`tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
— real threads and the real clock under this machine's load; it failed alone
twice after the batch, the same false failure the rounds of PR-07 and PR-08
recorded. It is environmental and not changed.

The full suite: not run locally, for CI — in CI on the head the Lead pushes
(the merge requires its six green checks).

Collected, per module of this pull request: `tests/test_l2_grouping.py` 55
tests; `tests/test_l2_job.py` 15; `tests/test_l2_records.py` 21;
`tests/test_l2_scale.py` 11; `tests/test_l2_topics.py` 19;
`tests/test_l2_validate.py` 103; `tests/test_l2_prompt.py` 36;
`tests/test_l2_with_photos.py` 2; `tests/test_contracts.py` carries the one
parametrized test of the shared rule of a storable text (84 rows: every
member of Cc the rule refuses, the nine bidi controls, a lone surrogate, the
kept line breaks and format characters, and `named`).

## 3. What the integration round changed (on top of the four reviews)

- The runner (PR-05) registers `l2` at the application's start and enters
  the handler outside any transaction; a blocked barrier
  (`analysis_incomplete`, `not_grouped`, `grouping_stale`) pauses the job
  with the layer's sentence, and a real `conflict` stays stale
  (`tests/test_l2_job.py`).
- The gateway (PR-06/07) binds the completion bound and the reserve of an
  `l2` call to `L2_OUTPUT_TOKENS`, and the input budget holds to the
  context the dated snapshot documents for the configured model when it is
  smaller (`runtime.documented_context`); the validator hands the gateway at
  most `MAX_REPORTED` problems.
- The gateway's pause codes are no failure of the grouping: a budget refusal
  ends the attempt paused, with no failed grouping and nothing paid.
- The checkpoint of PR-05 keeps the answer of every paid call with the job,
  keyed by the exact bytes of its prompt; an attempt that runs again answers
  what it paid for from the checkpoint — a prompt of one job is paid for
  once (PR-07's note (c)). On the moved head the key carries the versions in
  force (model, prompt, configuration — W3), and a stored answer that cannot
  be read again is not kept: the call is asked again, and what a committed
  answer that could not be written is, the gateway's own `result_accepted`
  pause says (W4).
- PR-08's parity: one copy of the storable rule (`core.text.unstorable`
  handed on by `contracts.checks`; the rebase's auto-merge had carried a
  second local copy back into `checks.py` — removed, found by the round's
  lint), the validators' words the words of `services._text`, and the corpus
  is what `trips.services.assets_ready` hands over — a photo still being
  normalised is counted among the waiting, not grouped quietly without.
- The attempt of a job is kept only as the column holds it (1 < attempt ≤
  32767, else None) and a delivery past the runner's cap (`max_attempts`)
  pays for no new call.

## 4. What the tests show

- The corpus is grouped whole when it fits one call, and otherwise in chunks
  (oldest first, each photo in exactly one chunk, nothing cut) with one
  reconciliation call over the complete index; the fit of the index is
  estimated after every chunk, so a corpus that cannot be reconciled stops
  after the first chunk that proves it (PE-06 accepted and refused).
- Coverage: the union of the topics covers all 18 and all 200 photos; a
  photo in no topic, an object outside its topic's photos, a reference
  outside what the call was shown, an invented place, and an output too
  large to be complete are each refused whole, never cut (N02, PE-04,
  PE-05).
- Nothing is paid for a result that cannot be written: reuse before any
  call, the revision read again under the lock of the trip row before every
  call — the lock is still held while the grouping is looked for, proved by
  a `FOR UPDATE NOWAIT` probe from a third connection — the index checked
  between chunks, `L2_MAX_CHUNKS` refused before the first call, a plan or
  an index that fits no call refused with `context_exceeded`, a handler
  entered inside a transaction refusing to pay.
- The grouping is written once: one transaction under the advisory lock and
  the unique constraint of the database, duplicate delivery stores one
  grouping, a refused or conflicting answer stores nothing, the rows leave
  only with a deleted trip. The barrier reads the revision and looks for the
  grouping in one transaction under the trip row lock.
- The one rule of a storable text (`core.text.unstorable`, handed on by
  `contracts.checks`) refuses exactly a lone surrogate, a control character
  other than newline, tabulator and return, and the bidirectional controls,
  named by code point; every other format character — the zero-width joiner
  of a family emoji, the soft hyphen among them — and a CRLF ending are kept
  as typed, in a topic title, in an analysis description and in a component
  text. It is said by the validators of an answer with the words the writers
  say it with, and said again by the services when they write.
- Two tests drive the seam with PR-04 on real uploaded rows: the grouping
  reads the photos the trip really holds through `trips.services.assets_ready`
  and adds a member by the reference of a real row.
- The runner seam: the registration at the start, the blocked barrier paused
  and not stale, the budget refusal kept as no failure, the chunk answered
  from the checkpoint on the second attempt, the unreadable stored answer
  not kept and its call asked again.

## 5. Known limits

- Every size in the tests (the budget that splits a corpus into chunks) is
  derived from the same estimator the plan uses, so the chunking tests prove
  the splitting logic, not the real token bounds; the measured numbers come
  with the live gate of PR-32.
- Offline only: the live gate of PR-32 has not been run; the live gate of
  2026-12-10 made 19 paid calls on this pull request, recorded in section 9
  and in the ledger (`docs/budget-ledger.json`, stage PR-09).
- The full suite runs in CI on the head the Lead pushes; the targeted set
  above is what the development machine ran.

## 6. Records

`docs/decisions.md`, ADR-0038, amended with the integration (the runner's
registration and pause, the gateway's binding and pause codes, the
checkpoint and reuse, PR-08's parity) and with what still waits (the
enqueuer, the superseded grouping's requests in PR-19, the measure of
PR-32). The waits of the gateway and the unreadable stored answer are said
by what holds on the moved head (W1, W4), not as deferrals.

## 7. The move onto PR-08's final head, and the seven rulings (2026-12-10)

The lane moved onto PR-08's eighth-round head `70354c6`:
`git rebase --onto 70354c6 7605a96` over the 34 own commits, with the union
driver for `PROGRESS.md` and `docs/decisions.md`. Three conflicts:
`docs/dependencies.md` twice (the base's rows for PR-08 and PR-09 kept —
they describe this head), `travelbook/knowledge/l1_job.py` (the base's
`_LazyCompleter` kept; PR-09's own docstring sentence about L2 sharing the
lazy shape re-applied), `travelbook/gateway/runtime.py` (the base's tail
kept; PR-09's `documented_context` seam re-applied, `__all__` merged).
No duplicate heading, `lanes/` row, ADR heading or long line in the records
after the union. The safety ref before the move: `tb/backup-pr-09-pre-b8`
at `baf03cf`.

The names PR-09 imports from the base's modules were checked against
`70354c6`; one was wrong: `l2_job.py` imported `LazyCompleter`, which the
base spells `_LazyCompleter` (the ImportError broke every process start at
`l2_job.py:538` — seen red before the fix). Every other name
(`gateway.interface`, `runtime.mode`, `jobs.registry`, `jobs.interface`,
`PAUSE_CODES`, `jobs.services.checkpoint`/`pause`, `core.refs`,
`l1.compact`, `l1.payload_contract`, `l1_job.register`) matched.

Every new or rewritten test was seen red on the code before its change:
the live-path test through `register()` and the runner (ImportError at
`l2_job.py:538`), the JSON-format test (`assert None == {'type':
'json_object'}` at `tests/test_l2_job.py:483`), the wait test (a
`Grouping (failed)` row at `tests/test_l2_job.py:312`), the
revision-moves test (`len(transport.requests) == 1` failed with 2 at
`tests/test_l2_job.py:588`), the model-changes test
(`['chunk:2/2', 'reconciliation']` vs the three calls at
`tests/test_l2_job.py`), the unreadable-answer test (`'fenced' ==
Status.SUCCEEDED` at `tests/test_l2_job.py:444` against the old code),
the start-up check test (`DID NOT RAISE ImproperlyConfigured`). W5 sharpens
a test of a rule that stands; no red applies to it.

Commands on the final head, one process per command, exit codes as shown:

```
bash lanes/t.sh B tests/test_l2_grouping.py tests/test_l2_job.py \
    tests/test_l2_prompt.py tests/test_l2_validate.py
  216 passed                                            exit 0
bash lanes/t.sh B tests/test_l1_pipeline.py tests/test_gateway_config.py \
    tests/test_contracts.py                            (PR-08's files, unchanged)
  331 passed                                            exit 0
bash lanes/t.sh B tests/test_jobs_worker.py
  60 passed                                             exit 0
bash lanes/t.sh B tests/test_architecture.py tests/test_migrations.py
  65 passed                                             exit 0
python -m ruff check .                 All checks passed!   exit 0
python -m ruff format --check .        263 files already formatted   exit 0
DATABASE_URL=…/lane_b python manage.py makemigrations --check --dry-run
  No changes detected                                   exit 0
python -X utf8 tools/test_check_engineering_kit.py     OK     exit 0
python -X utf8 tools/check_engineering_kit.py .        engineering kit: PASS   exit 0
pytest --collect-only -q tests/test_l2_grouping.py \
    tests/test_l2_job.py tests/test_l2_validate.py    180 collected   exit 0
```

`git diff 70354c6 HEAD` on PR-08's own files is empty for: the budget
ledger, `docs/dependencies.md`, both evidence READMEs of PR-07 and the
PR-08 one, the probe fixture, `tests/l1.py`, `test_budget_commands.py`,
`test_gateway_config.py`, `test_jobs_services.py`, `test_l1_prompt.py`,
`test_l1_validate.py`, both engineering-kit tools, `contracts/prompts/l1.md`,
`gateway/completer.py`, `gateway/interface.py`, `gateway_probe`,
`jobs/registry.py`, `jobs/services.py`, and `l1_probe`. What PR-09's own
commits add on top of the base there, each named: `gateway/config.py` the
`l2` binding of `output_bound`, `gateway/runtime.py` `documented_context`
(both of the budget-binding commit); `jobs/interface.py` the naming of
`max_attempts`; `tests/handoff.py` the L2 fixtures of the first commit;
`tests/test_l1_pipeline.py` a new format-character test;
`tests/test_contracts.py` the rule said for every member of Cc;
`knowledge/l1_job.py` one docstring sentence (the T1 touch: the base's
`_LazyCompleter` spelling kept, PR-09's sentence about L2 sharing the lazy
shape re-applied). The records (`PROGRESS.md`, `docs/decisions.md`) carry
both lanes' sections, unioned and deduped.

The full suite: not run locally, for CI.

## 8. The gate of the grouping, and the stage of the live calls (2026-12-10)

The Lead runs the live gate of L2 while PR-08 finishes (the paid calls are
the Lead's; the lane made none). The gate is
`python manage.py l2_probe --live --trip <id> --stage PR-09`: one grouping
of all the photos of the trip through the real handler and the real runner,
one JSON document of ids and counts (photos in scope and accepted, the job
with the runner's `reason` when it paused, the grouping's themes as ids with
member counts, photos outside every theme, the chunks and their sizes, the
calls with their outcome and cost), exit 0 only when a grouping was accepted
by this run's calls. `--offline [--fixtures <directory>]` rehearses it over
synthetic answers (`tests/fixtures/knowledge/probe/l2.json` covers a
rehearsal corpus of three, `tests.l2.Corpus`); `--input-tokens N` lowers the
budget of one call for the run, so a small corpus is split and the
reconciliation call runs. `--stage` is checked before anything is queued
against the labels the process knows; `--offline` refuses a live-mode
process (the paid client of `completer_of_mode` — PR-08's tenth round
replaces the refusal with a public read of the fixture completer, adopted at
this lane's final move).

The stage PR-09 (cap 0.10 USD) is in the kit's owner-authorization table and
the ledger's stage lists, created by the Lead on 2026-12-10 inside the
authorized total of 5.00 USD, under the owner's confirmation of 2026-12-10
quoted in the ADR. Tests of this round, each red once before its fix
(`bash lanes/t2.sh B … -q`): the stage table (the kit self-test:
`KeyError: 'PR-09'`), the stage typo (`Regex pattern did not match … Actual
message: '--trip names no active trip'` — the probe ran past the unknown
label), the offline-in-live refusal (`Actual message: 'AssertionError:
offline: an HTTP client or a socket was made'` — the naive
`completer_of_mode` built the paid client). Green at the end of the round:
the probe tests of the new block in `tests/test_budget_commands.py`
(7 in the first green run, the stage and the refusal after their fixes —
fifteen at the head of that round, eighteen at the head that merges), the
kit self-tests 37 OK. The wider files and the full suite: CI.

## 9. The live gate (2026-12-10, 02:47-03:15 MSK, head f7e7fd2)

The Lead ran the live gate of L2 on 2026-12-10 from 02:47 to about 03:15 MSK,
in lane B, on head `f7e7fd2` (the lane's head before the final move onto
`main`); the model-call rows sit in lane B's database with stage `PR-09`.
The gate is `manage.py l2_probe --live --trip <id> --stage PR-09`.

L1 (`google:gemma@4-31b`) over the 12 drawn scenes of the rehearsal trip
`5726da05-c464-420b-847b-f8c828cfe96a`: 11 photos accepted — 7 at the first
attempt, 4 by the gateway's one repair. The desert scene failed
`invalid_output` twice (first attempt and repair); its job's retry made NO
call; the operator removed that photo (revision 4 -> 5). Rows: 17 paid calls
= 6 failed `invalid_output` (12 816 input tokens, 2 006 output tokens, actual
0.00190303 USD) + 11 succeeded (23 781 input tokens, 4 613 output tokens,
actual 0.00379577 USD). Ledger entries `L-0024` … `L-0040`, settled at the
rows' actual amounts (PR-09's settled_actual 0.00569880 USD).

L2 (`deepseek:v4@flash`, the product's own default):

- Job 1 paused at the barrier `analysis_incomplete`: right at that moment one
  photo had no accepted analysis (no model-call row).
- Job 2: two `context_exceeded` refusals — the operator's `--input-tokens`
  12000 and 18000 were below the 16 000-token reserve. Not a defect:
  no model-call row.
- The third run (30 000) ended UNKNOWN `timeout` after the transport's 60 s:
  model call `6ea1dd81-ec6b-4bd8-9d46-154453bd9ea0`, its row estimates
  0.00404978 USD (the row's `input_bound`: 16 000 × 0.153/M + 21 076 ×
  0.076/M — one of the gate's two attempts, cut by its own bound), and the
  gateway's budget ledger HOLDS 0.00506223 USD for it (entry `L-0041`, state
  unknown). NOT resolved — that is the person's decision (`budget_resolve`).
- The fourth run (a scratch 240 s timeout) ended `rate_limited` after about
  4 minutes and was not charged (entry `L-0042`, settled at 0.00000000; the
  row's estimate was 0.00430742, its `input_bound`: 16 000 × 0.153/M +
  24 466 × 0.076/M — the gate's other attempt, cut by its own bound). The
  attempts were exhausted.
- A fifth run on gemma was refused at start-up: the snapshot pins L2 to
  `deepseek:v4@flash`.

RESULT, stated in exactly the Lead's words: **"L2's contract is NOT verified
live — two calls, no answer."**

The Lead ruled that the lane merges with this recorded as not verified; the
follow-up is a new live gate of L2 once the timeouts of R2 are deployed
(PR-32 measures tokens and the reserve).

Where each finding landed:

- R1: `rate_limited` is a wait, not a spent attempt — `WAIT_CODES` in
  `travelbook/jobs/runner.py` (`busy`, `attempt_underway`, `rate_limited`: no
  attempt is spent; past `MAX_WAITS` a pause) — commit `a6418d8`.
- R2: a call's timeouts are the deployment's settings
  (`RUNWARE_TEXT_TIMEOUT_SECONDS` 60, `RUNWARE_VISION_TIMEOUT_SECONDS` 90,
  read by `travelbook/gateway/transport.py` at its start, refused at start-up
  when not a positive number) and `l2`'s output bound is sized to the answer
  a chunk needs (`L2_OUTPUT_TOKENS`, default 6000) — this round, commit
  `c019f11`; what R2 changed for L2 the merge-gate round brought back: the
  bound STAYS 16 000 (`L2_OUTPUT_TOKENS` 16 000, `OUTPUT_TOKENS["l2"]`
  8 000) — one call may carry the whole corpus (200 photos, about 5 600
  estimated tokens of ids alone), so the reserve is sized for the largest
  answer, not for a chunk of thirty; the number is an estimate the live gate
  did not measure (two calls, no answer); PR-32 calibrates it.
- R5: the probe of l2 reaches the trip through its own module's accessor
  `analysis.trip_of` — this round, commit `db4c65c`.

The hold that awaits the person's decision: entry `L-0041` reserves
0.00506223 USD for the UNKNOWN `timeout` call — the row's estimate is
0.00404978 and the hold adds the reserve of a quarter. It is not resolved:
that is the person's decision (`budget_resolve`).

## 10. The final round (2026-12-10: the merge's check, R2, R5, the records)

On the final head of the lane `d968538` (= `main` `e884b40` merged in), with
the seven dirty files of ruling R2 and its tests. One test process at a time;
each command through the lane wrapper `bash lanes/t2.sh B … -q`:

```
bash lanes/t2.sh B tests/test_jobs_worker.py tests/test_jobs_services.py -q
  148 passed                                         exit 0   (the merge's check)
bash lanes/t2.sh B tests/test_gateway_config.py tests/test_settings.py -q
  187 passed, 1 skipped                              exit 0   (R2)
bash lanes/t2.sh B tests/test_gateway_transport.py tests/test_l2_job.py -q
  71 passed                                          exit 0   (R2)
bash lanes/t2.sh B tests/test_architecture.py -q -k test_no_violation_of_the_module_map
  1 failed                                           exit 1   (RED, R5: "l2_probe:61 imports
  travelbook.trips.models.Trip …" — the violation of the module map that reddened CI 48433533351)
bash lanes/t2.sh B tests/test_budget_commands.py -q \
    -k test_the_l2_probe_refuses_a_trip_without_an_analysis_of_l1
  1 failed                                           exit 1   (RED: "DID NOT RAISE CommandError")
bash lanes/t2.sh B tests/test_budget_commands.py -q \
    -k test_the_l2_probe_refuses_a_trip_without_an_analysis_of_l1
  1 passed, 58 deselected                            exit 0   (GREEN, after R5's fix)
bash lanes/t2.sh B tests/test_architecture.py -q
  62 passed                                          exit 0   (R5)
bash lanes/t2.sh B tests/test_budget_commands.py -q
  59 passed                                          exit 0   (R5, the probe's test file)
bash lanes/t2.sh B tests/test_l2_job.py -q                     (after the ruff fix)
  23 passed                                          exit 0
python -m ruff check .          first run: 1 error (E501, tests/test_l2_job.py:555);
                                after the fix: "All checks passed!"   exit 0
python -m ruff format --check . "264 files already formatted"        exit 0
python manage.py makemigrations --check --dry-run   "No changes detected"  exit 0
python -X utf8 -I tools/test_check_engineering_kit.py    37 OK       exit 0
python -X utf8 -I tools/check_engineering_kit.py .   "engineering kit: PASS"  exit 0
```

Ruling M2 of the merge-gate round: the bound STAYS 16 000
(`L2_OUTPUT_TOKENS` 16 000, `OUTPUT_TOKENS["l2"]` 8 000); what R2 changed for
L2 is the reason it is 16 000 — one call may carry the whole corpus (200
photos, about 5 600 estimated tokens of ids alone), so the reserve is sized
for the largest answer, not for a chunk of thirty; the number is an estimate
the live gate did not measure (two calls, no answer); PR-32 calibrates it.

The ledger entries `L-0024` … `L-0042` were generated from the 19 model-call
rows (read-read-only, then printed by a scratch snippet; no amount computed
by hand): the 17 L1 rows settled at their actual amounts (sum 0.00569880),
`L-0041` the UNKNOWN `timeout` hold (0.00506223, state unknown, awaiting the
person's decision), `L-0042` the `rate_limited` run (settled 0.00000000 —
the engineering kit accepts a zero settled entry, so the row stays in the
ledger, "not charged" in its observed, rather than only in this README).
`stages["PR-09"]`: settled 0.00569880, unknown 0.00506223, cap 0.10.
`totals`: settled_actual 0.01071475, estimated 0.00050, unknown 0.00506223,
spent 0.01627698, remaining 4.98372302 — each checked against the kit.

## 11. The merge-gate round (2026-12-10)

One commit per ruling; each new or rewritten test was seen red on the code
before its change, then green.

- **M2 `7ff54635`** — the bound of the `l2` call is 16 000 again:
  `travelbook/settings/base.py` (`L2_OUTPUT_TOKENS` default 16 000),
  `travelbook/gateway/config.py` (`OUTPUT_TOKENS["l2"]` 8 000; the comments
  say why), pins in `tests/test_settings.py` and `tests/test_l2_prompt.py`
  (16 000 / 8 000), and the R2 test rewritten in `tests/test_l2_job.py` as
  `test_the_bound_of_l2_holds_the_answer_of_a_whole_corpus`: a `plan` of 200
  photos with canonical ids makes ONE call, and the bound is at least the
  4 999 estimated tokens of those ids plus 8 000. RED against the untouched
  6 000 default: `assert 6000 >= (4999 + 8000)` failed (that run: 5 failed,
  59 passed). GREEN: in part A's four-file run below (259 passed, 1 skipped).
  (The 4 999 was the ids space-joined; part D's LOW 2 made the test measure
  them as the answer carries them — 5 600.)
- **M1 `d37575da`** — `travelbook/gateway/runtime.py` (`call_ids_of`, the
  call rows of this process),
  `travelbook/knowledge/management/commands/l2_probe.py`,
  `tests/test_budget_commands.py`: `test_an_older_grouping_is_not_this_runs_proof`.
  RED under the mutation: `assert 'accepted' is None` failed (the exit stayed
  0). The kept grouping is chosen by `model_call_ids__contained_by` (jsonb
  containment: the grouping's ids are all among this run's call rows) — the
  coding agent's reading of "chosen by that overlap", named here as such.
  GREEN: `tests/test_budget_commands.py` 64 passed.
- **L1 `fbe7282c`** — `travelbook/jobs/services.py` (`_queued` writes
  `waits=0` when a job is queued for a new series),
  `tests/test_jobs_worker.py`:
  `test_a_job_that_paused_for_waits_counts_anew_when_it_is_resumed`. RED:
  `tests/test_jobs_worker.py:1117` `assert row.waits == 0` — after the
  resume the row still read `MAX_WAITS` and the run paused again (21 →
  pause). GREEN: 1 passed.
- **L2 `42fe03c4`** — the docstrings of `travelbook/jobs/runner.py`
  (`_verdict`) and of `test_a_rate_limited_call_waits_and_then_succeeds_untouched`
  say a wait on a job's first delivery leaves `attempts` 1 because
  `jobs_job_attempts` forbids 0. No behaviour change; the file: 64 passed.
- **L3 `7ffd9117`** — `tests/test_architecture.py`,
  `test_the_module_of_l2_reaches_the_model_only_through_the_interfaces`:
  the assertion stands on the pairs the import collector makes (`l2` and
  `grouping` never import `("travelbook.jobs", "registry" | "services")`;
  `l2_job` imports `registry` at its top and `services` inside `register()`
  and nothing else of `travelbook.jobs`). RED: a scratch mutation (never
  committed, restored byte-for-byte) adding `from travelbook.jobs import
  runner` as the first line of `register()` of
  `travelbook/knowledge/l2_job.py` — `tests/test_architecture.py:820`
  `assert inside == {"services"}` got `{'runner', 'services'}`. GREEN:
  1 passed.
- **L4 `0a819dab`** — `l2_probe.py`: the stage check runs only for a stage
  the run names, as `l1_probe` does; test
  `test_the_offline_rehearsal_needs_no_stage_under_stage_caps`. RED:
  `CommandError` was raised (`assert code is None, out` failed). GREEN:
  `tests/test_budget_commands.py` 64 passed.
- **L5 `b14f0f32`** — `l2_probe.py`: the catch-all prints the kind of an
  unexpected error alone; test
  `test_the_l2_probe_prints_the_kind_of_an_unexpected_error_alone`. RED:
  `assert code is None, out` failed (a traceback was printed). GREEN:
  `tests/test_budget_commands.py` 64 passed.
- **L6 `dcb71280`** — `l2_probe.py`: `ran_here` — whether THIS process
  claimed and ran the job; an accepted grouping is this run's proof only
  then, else the document says so and the command exits 1; test
  `test_a_job_another_worker_took_is_said_and_exits_at_one`. RED: four
  untouched tests saw the code become 1. GREEN:
  `tests/test_budget_commands.py` 64 passed.
- **L7 `7266a46a`** — `l2_probe.py`: `accepted_analyses` counts photos with
  an accepted analysis under the versions in force (the docstring says what
  the model answered reaches the document); test
  `test_accepted_analyses_count_photos_not_rows_of_every_generation`. RED:
  `assert 3 == 4`. GREEN: `tests/test_budget_commands.py` 64 passed.
- **L8 `a3fc2b0f`** — `travelbook/gateway/budget.py` (`worker_window()`;
  `TRANSPORT_TIMEOUT_SECONDS = worker_window()`; `budget_resolve` calls the
  function), `travelbook/gateway/management/commands/budget_reconcile.py`
  (`_classify` calls `budget.worker_window()`), `tests/test_budget_guard.py`:
  `test_a_prepared_row_within_the_window_is_still_with_its_worker_under_a_raised_timeout`.
  RED: `tests/test_budget_guard.py:1195` — "DID NOT RAISE LookupError" (the
  window was the constant 90; a row started 100 s ago was ended). GREEN:
  1 passed. The default window is 120 s (max(60, 90) + 30; was 90).
- **L9 `199dd40a`** — `travelbook/gateway/config.py` (`problems()`: the
  timeout check runs whatever the snapshot says),
  `tests/test_gateway_config.py`:
  `test_an_unreadable_snapshot_does_not_swallow_a_bad_timeout`. RED:
  `tests/test_gateway_config.py:529` — only `['MODEL_CONFIG_PATH: cannot be
  read']` was named. GREEN: 2 passed.
- **Part C `111ed4ce`, `f5cb3790`** — the ruling of PR-10's L3 applied to L2
  (a damaged entry is not kept, W4): `travelbook/knowledge/l2_job.py` — an
  answers container that is not a mapping is treated as empty, and the read
  of a kept entry catches `AttributeError` too, so no exception escapes the
  handler and the call is asked again. Tests in `tests/test_l2_job.py`:
  `test_a_kept_answer_whose_model_call_id_is_a_list_is_not_kept_and_the_call_is_asked_again`
  (RED on the code before the change: the job FAILED with
  `AttributeError: 'list' object has no attribute 'replace'`; the assertion
  `assert tasks.run(str(job.pk)) == Status.SUCCEEDED` failed) and
  `test_an_answers_container_that_is_a_list_is_treated_as_empty`. The second
  test's damage is a list that is not empty (`["damaged"]`): with an empty
  list it passed without the guard too (the read's own `or {}` absorbs an
  empty container), so the Lead strengthened it and saw it RED under the
  mutation "the two guard lines deleted" — the second run FAILED with
  `AttributeError` (`assert Status.FAILED == Status.SUCCEEDED`); the file
  restored byte-for-byte (`git diff` empty). GREEN: the whole
  `tests/test_l2_job.py`, 25 passed.
- **Part D — the re-check of the round's code (FIX FIRST: M1 open on two
  points, one weakened assertion, five lows), closed in two worktrees and
  joined in `12951dc7`.**
  - N1, M1's first miss `569b056b` — an OLDER FAILED grouping whose
    `model_call_ids` is empty was contained by any set and, when this run
    kept no row of its own, was printed as this run's. The kept filter now
    carries `created_at__gte=job.created_at`: only a row made by this job or
    after it can be this run's. Test
    `test_an_older_failed_grouping_is_not_this_runs_proof`. RED:
    `assert document["grouping"]["status"] is None` — actual `'failed'`.
  - N2, M1's second miss `843ce9cc` — the status read pinned:
    `test_a_stale_job_is_said_and_proves_nothing` (the grouping is applied,
    the job is moved on before `finish` runs, so `finish` writes STALE; the
    document says so,
    `accepted_in_this_run` false, exit 1). RED with the status clause
    deleted (a scratch edit, restored): `assert True is False`.
  - N3, a weakened assertion `47e6e944` — `tests/test_architecture.py`: the
    import rule of L2 fails on the dotted-module form of the runner's names
    too (`travelbook.jobs.services`, `travelbook.jobs.registry`; for `l2_job`
    only outside `register()`). RED: a scratch mutation (never committed)
    importing a real name of `travelbook.jobs.services` into
    `travelbook/knowledge/l2.py` — `AssertionError: travelbook.knowledge.l2`;
    restored byte-for-byte.
  - LOW 1 `cb8e5af5` — the L8 test's row starts 130 s ago (past the
    import-time window of 120, inside the raised 150) and pins
    `budget_reconcile._classify` under the same override. RED with
    `worker_window()` replaced by the import-time constant (scratch,
    restored): "DID NOT RAISE LookupError".
  - LOW 2 `e8f50d28` — the bound test measures the 200 ids as the answer
    carries them (`json.dumps`): 5 600 estimated tokens; the comment in
    `travelbook/gateway/config.py` says that figure; 5 600 + 8 000 = 13 600,
    under the bound of 16 000.
  - LOW 3 `890dad41` — `l2_probe.py`: the build catches
    `(ValueError, ImproperlyConfigured)`, so a cap that cannot be read is
    named; test `test_the_l2_probe_says_why_a_cap_cannot_be_read`. RED with
    the old clause: the message was `'ConfigError'`. After the last re-check
    the test also forbids the network (`no_network`) and asserts that no job
    and no call row was written.
  - LOW 4 `b4e0faeb` — `asked_in_this_run` is 0 unless the job was made AND
    ran here; the L6 test asserts the 0 beside `ran_here: false`. RED:
    `assert 1 == 0`.
  - LOW 5 `9d50cc9d` — `travelbook/gateway/runtime.py`: `__all__` lists
    `call_ids_of`.

The proof of the round, as the two coding reports recorded it:

- Part A (lane B)'s four-file run (`tests/test_budget_commands.py
  tests/test_settings.py tests/test_l2_prompt.py tests/test_l2_job.py`):
  259 passed, 1 skipped.
- Part B (lane B9)'s five-file run (`tests/test_jobs_worker.py
  tests/test_jobs_services.py tests/test_architecture.py
  tests/test_budget_guard.py tests/test_gateway_config.py`): 311 passed.
- The two halves joined in `2a414ade` (a merge, no conflict); CI run
  48551578288 was green on it, all six jobs (the Lead read it).
- Part C joined in `a88be440` (a merge, no conflict).
- Part D: lane B — `tests/test_budget_commands.py` 67 passed; lane B9 —
  `tests/test_architecture.py tests/test_budget_guard.py
  tests/test_l2_job.py` 135 passed; joined in `12951dc7` (a merge, no
  conflict).
- The five static commands of each part green.
- CI of the head that merges: named in the pull request by the Lead, who
  pushes it and reads the run; nothing later is claimed here.

Open items (decided in this round):
- No photo cap per chunk and no per-call derivation of the bound — PR-32's
  calibration may build it.
- Found by the review of part C, recorded in PR-10's open items too: a kept
  entry whose `usage` is a list that is not empty or a string passes the
  entry guard (L2 here, L3 in PR-10) and fails the job after the next call
  is paid; and the outer `job.result` is read outside any guard (unreachable
  through the runner's own writers). Both close together in a shared helper
  for L2 and L3 — a follow-up from main.
- Found by the last re-check (MERGE, no new blocker): a FAILED grouping with
  no calls, written by a LATER job of the same trip while this run is still
  going, would still be printed under `grouping` (the exit stays 1) —
  `revision=job.revision` in the kept filter would remove it; and the import
  rule of L2 refuses the dotted names of `travelbook.jobs` but not the
  package itself (`import travelbook.jobs`). Both are older than this round
  and wait for the same follow-up.
