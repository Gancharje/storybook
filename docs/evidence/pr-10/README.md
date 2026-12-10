# PR-10 evidence — L3 funnel contracts and planner (lane B2)

Branch `tb/pr-10-l3-planner`; module only, offline (no live call; the live
gate is G1 and the prompt quality of L3 is not measured here). The plan of
the interview is the `interview` app's per ADR-0039 and the agreed layout:
`interview/l3.py`, `interview/planning.py`, `interview/l3_job.py`, the models
`Plan`, `Funnel`, `Stage`, `QuestionVariant` under `interview/models.py`,
tables `interview_plan`, `interview_funnel`, `interview_stage`,
`interview_questionvariant`, migrations `interview/0001_plan_funnels.py`,
`0002_plan_tables_written_once.py` (written-once triggers),
`0003_plan_compaction.py` and `0004_plan_replacement.py`.

## Commits (branch head after this round)

Each commit of the branch once, in order; the coding agent's records commit
is the last of its round, and the Lead's commits after the merges are named
under "The final move". The fifth round
(2026-12-10) starts from `6a71d0c` and lands on `1dc7f53d`.

- `411530e` PR-10: The plan and its funnels
- `627485c` PR-10: The L3 contract and what code proves
- `122d617` PR-10: The planner: the input in force, the plan written once, what the interview reads
- `3eff70c` PR-10: The job of L3 and the seam the runner will register
- `b38b788` PR-10: The contract of L3 proven from the output alone
- `aafa8a9` PR-10: The plan as it is written
- `3978a7b` PR-10: The job of L3 against the stand-ins
- `6851a8e` PR-10: What the interview reads, what L3 is asked, and where the module stands
- `2f5b606` PR-10: One plan, two topics, a memory and the trip context
- `8ce02ad` PR-10: The budget counts the trip context and keeps its own funnel cap, and an empty plan is no plan
- `4381565` PR-10: The plan stands before a late answer is read, the records are canonical, and the interview gets its seam
- `62569a6` PR-10: The tables of a plan are written once, and no test runs on an empty budget
- `d974464` PR-10: The imports of the migration tests come first
- `1e62ef9` PR-10: What one call of L3 is given at two hundred photos, measured and pinned
- `c51cbc0` PR-10: The decision record of the plan
- `d800081` PR-10: The decision record reads cleanly
- `13aee79` PR-10: One call stays: the input is compacted by rungs within a budget of bytes
- `3fb962d` PR-10: The plan moves into the interview, as the agreed architecture says
- `a967904` PR-10: A photo variant asks no draft, the subject of a draft is ranged, and a funnel id reads one way
- `1c141b9` PR-10: The budget counts the context it is told, a plan over the cap of its revision is stale, and a stage is refused as such
- `f4cc30e` PR-10: The memories a plan stands on rule its force, and a replan names what was spent
- `b94c9cc` PR-10: What production measures, the last rung, and what the plan keeps of what it was sent
- `165a1b1` PR-10: What a call was shown is what was sent, and a draft cites nothing else
- `258a4df` PR-10: The budget of one call is validated when the configuration is
- `71a2deb` PR-10: The records of the round, and the subject of a claim stays in its funnel
- `5d8fa89` PR-10: The full suite is CI's, the records say so
- `23bff17` PR-10: The reuse moves the trip, the subject rule is whole, and the payload is checked against the trip
- `97d400c` PR-10: The reuse moves the trip, the subject rule is whole, and the payload is checked against the trip (records/services split from the code+tests of the same change)
- `b0697db` PR-10: The proof covers every write-once path, and the pins say what the constraints weigh
- `e4b4771` PR-10: The fourth-round records
- `1b10323` PR-10: The ladder refusal names the knob and the wait
- `b38a428` PR-10: The handler runs on real rows, and a plan out of force is replaced never reused (O1, O2, O3, O5, O8)
- `1484e68` PR-10: The role prompt states the two enforced rules, and the grounds follow what was sent (O7, O9)
- `94892b8` PR-10: The records of the fifth round
- `3e8e271` PR-10: The reuse after the database's refusal moves the trip too (P1)
- `8ebb919` PR-10: The reuse refusal names its code (P2)
- `cf387a9` PR-10: The reverse of the replacement migration refuses and keeps (P3)
- `fa381b8` PR-10: The context counts alone at the cap, the storage grounds through apply, and a long name is bounded (P4)
- `f9ab506` PR-10: The texts say what the second prompt version is (P7)
- `21eded3` PR-10: The older texts say what is true now (P8)
- `da47e7a` PR-10: The decision records why a plan is replaced and what in force means (P5)
- `dd31542` PR-10: The migration test as the formatter has it
- this file's commit, the records of the sixth round — the last commit (P6); the head these records name is `dd31542`

The move onto PR-09's head `6378945` replayed the commits above (see the
section at the end); its own two are recorded there (`f896a14`, `7a74c81`).
The small round of 2026-12-10 (the two rulings on the moved head) adds:

- `017b73e` PR-10: the call of L3 asks for bare JSON, as L1 and L2 ask their own (R1)
- `210a95f` PR-10: the start registers the handler of the plan, as it registers L1 and L2 (R2)
- `8b7fd44` PR-10: the imports of the registration test sort as ruff reads them
- this file's commit, the records of the third and the fourth rounds — the
  last commit; the head these records name is the one this commit carries
  (see Git)

The fourth round on the small round's head (the review of v6 — FIX FIRST,
no HIGH; the rulings M1–M3 and L1–L4) adds:

- `6510f7eb` PR-10: the repair of the L3 call is paid only while the revision holds (M1)
- `0a8d0870` PR-10: the paid answer of a plan is kept before it is applied (M2)
- `201d88a3` PR-10: the start-up's live half and the runner's delivery have their tests (M3)
- `46879053` PR-10: a pause or a wait of the gateway is no failure of the plan (L1)
- `3a6dd609` PR-10: the maker refuses a blank model id and resolves the setting when made (L2)
- `411e00f1` PR-10: no paid call of L3 inside a transaction (L3)
- `0e9bd578` PR-10: the docstrings say what is true now (L4)
- `6088ea26` PR-10: ruff (the four format hunks and the sorted import of this round's file)

The fifth round on the fourth round's head (the review of v7 — FIX FIRST,
no HIGH; the rulings H1, M1 (a)–(c), L1–L5, L4 carried and recorded)
adds, the head it lands on being `1dc7f53d`:

- `2938a373` PR-10: the gate's test says the design the start-up registers under (H1)
- `72e86e2e` PR-10: the checkpoint of a plan is proved on the road the runner runs (M1 (a))
- `3e5a5355` PR-10: an answer kept under another model is not kept (the twin of L2's binding test) (M1 (b))
- `9744a6c6` PR-10: a kept answer that cannot be read is not kept and the call is asked again (M1 (c), L3)
- `0f317a6d` PR-10: the answer that came too late keeps nothing for the trip (L2)
- `cd259a56` PR-10: the nits of the fifth round (L5)
- `3fd0c2ab` PR-10: ruff
- `1dc7f53d` PR-10: the records of the fifth round (L1)

## The small round of 2026-12-10 (two rulings, lane moved onto PR-09's head)

R1 — the L3 call asks for bare JSON (`017b73e`). `JSON_OUTPUT =
{"type": "json_object"}` is defined in `travelbook/interview/l3_job.py` as L1
(`l1_job.py:81`) and L2 (`l2_job.py:61`) define theirs, and the one logical
call of L3 — the first attempt AND the repair — is asked inside `with
response_format(JSON_OUTPUT):` (`travelbook/gateway/interface.py` frame;
`gateway/interface.py` itself untouched). Test:
`tests/test_l3_job.py::test_the_l3_call_is_asked_in_the_json_output_format_on_every_attempt`
(the twin of the base's L1/L2 tests, real completer over the `Scripted`
transport, NOT_JSON then a valid answer): red first at
`assert script.requests[0].response_format == asked` — `assert None ==
{'type': 'json_object'}`; green after (the whole `tests/test_l3_job.py`, 39
passed then 40 with the R2 test).

R2 — the handler of the plan is registered at the start (`210a95f`).
`InterviewConfig.ready` (`travelbook/interview/apps.py`) calls
`l3_job.register(registry, completer, model_id=l3.configured_model())`, the
completer of the mode exactly as `l2_job.register` builds it for L2 (offline:
`runtime.default_completer()`; live: the `_LazyCompleter` of `l1_job`), and
the model id the settings name for L3 — at this head L3 runs on L2's model
(`deepseek:v4@flash`, the default of `RUNWARE_MODEL_L2` and
`RUNWARE_MODEL_L3`; said in `l3_job.register`'s docstring). The stale
sentences of `travelbook/knowledge/apps.py` say what is true now. Test:
`tests/test_l3_job.py::test_the_plan_is_registered_at_the_worker_start`
(modeled on the base's L1 registration test; offline, no network client — the
completer of the mode is stood in for): red first at `assert "l3" in
job_registry.registered()` — `assert 'l3' in ('l1', 'l1_barrier', 'l2')`;
green after (40 passed in `tests/test_l3_job.py`; `tests/test_architecture.py`
+ `tests/test_settings.py` 200 passed, 1 skipped). The runner's checkpoint
was still not handed over at that head — `l3_job.register` and
`make_handler` had no `checkpoint=`, and L3 checkpointed no answer; the
fourth round hands the runner's checkpoint to the job (M2 below).

## The fourth round of 2026-12-10 (M1–M3, L1–L4, on the small round's head)

M1 — the repair is paid only while the revision holds (`6510f7eb`). The one
call of `travelbook/interview/l3_job.py` passes `still_held=` calling
`trips.revision_in_force(trip, expected_revision=job.revision)` — the same
read the call is opened with, run by the completer before every attempt, the
repair included — and `Repairing.__call__` in `tests/l3.py` takes
`still_held=None` and runs it before building the answer. Test:
`tests/test_l3_job.py::test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt`
(a scripted transport whose first answer moves the trip to revision 2
(`move_on`) and answers NOT_JSON, whose second is valid): red first at
`assert len(transport.requests) == 1` — `assert 2 == 1` — green after:
exactly 1 request, one `ModelCall`, no plan row; the file passed 41 at
this commit (40 at the base; the M1 commit added the one test).
(Today the second attempt was paid after the revision had moved;
`planning.apply` then conflicts with the moved revision anyway, so the
"stored plan" the review expected is not what happens — the red was
the second paid request.)

M2 — a paid answer is kept before `apply` (`0a8d0870`). The maker takes
`checkpoint=` (`jobs.services.checkpoint`); the handler reads `job.result`
for what its exact prompt paid for on an earlier attempt (`ANSWERS_KEY =
"l3_answers"`, the `_prompt_key` of the prompt under the versions,
`_kept_answers` — L2's pattern, one call); `ready()` passes
`job_services.checkpoint` to `register`. Test:
`tests/test_l3_job.py::test_an_answer_the_job_paid_for_is_used_again_when_the_commit_raises`
(`planning.apply` raises once after the call was accepted; the handler is
run twice on one job row): red first at the new signature —
`TypeError: make_handler() got an unexpected keyword argument 'checkpoint'`
(the red seen is the signature's only — the handler took no `checkpoint`
and was refused before anything ran; nothing else was observed) — green
after: one call, the kept answer committed on the second run
(`reused == False`, one accepted plan).

M3 — the live half of `ready()` is run by a test, and a delivered job runs
through the real runner (`201d88a3`). The three twins of L2's registration
tests: (a) a blank `RUNWARE_MODEL_L3` — `ready()` on a cleared registry
raises naming the setting and registers nothing; (b) live mode with
`runtime.default_completer` stood in for by one that raises when called —
`l3` is registered, the stand-in is not called; (c) an `l3` job delivered
through the REAL runner on the registered handler, the test standing
`tests.l3.Model(about)` in for `runtime.default_completer` — one call,
one plan row. Red once for (a): `ready()` made a bare `return` — `DID
NOT RAISE ValueError`; red once for
R1's format test: the `with response_format(JSON_OUTPUT):` at the call site
dedented — `assert None == {'type': 'json_object'}`; both restored
byte-for-byte (the diffs empty) and green after (45 passed at the commit).

L1 — a pause or a wait of the gateway is no failure of the plan
(`46879053`). `_keep_failure` returns for `PAUSE_CODES` and `WAIT_CODES`
(`travelbook.jobs.runner`), as L1's and L2's do. Test (the twin of L2's
`test_a_wait_of_the_gateway_is_no_failure_of_the_grouping_and_costs_no_attempt`):
`tests/test_l3_job.py::test_a_wait_of_the_gateway_is_no_failure_of_the_plan_and_costs_no_attempt`
— the real completer over the `Scripted` transport with the limiter's text
place taken (`busy`), the job through the real runner: red first at
`assert Plan.objects.filter(trip=trip).count() == 0` — `assert 1 == 0` (a
failed row was kept) — green after: no failed row, `waits == 1`,
`error_code == "busy"`, `retryable`, one attempt, nothing asked.

L2 — the maker's model guard (`3a6dd609`). `make_handler` refuses an
explicitly blank `model_id` and resolves `RUNWARE_MODEL_L3` when it is
made, as L1's and L2's makers do. Tests (the twins of L1's): `tests/
test_l3_job.py::test_without_a_model_configured_the_handler_is_refused_when_it_is_made`
and `::test_a_blank_model_id_is_refused_when_the_maker_is_made`: red first —
`DID NOT RAISE ValueError` on both — green after: nothing asked, nothing
kept.

L3 — no paid call inside a transaction (`411e00f1`). `plan(job)` refuses
with `RuntimeError` when `connection.in_atomic_block`, before anything is
read, as L1 and L2 refuse their own — a caller inside a transaction cannot
hold the row lock of the trip across the paid call. Test (the twin of L2's
`test_the_handler_refuses_to_pay_inside_a_transaction`): `tests/
test_l3_job.py::test_the_handler_refuses_to_pay_inside_a_transaction`: red
first — `DID NOT RAISE RuntimeError` — green after: no call, no plan row.

L4 — the docstrings say what is true now (`0e9bd578`): the module docstring
of `l3_job.py` (registration at the application's start with the completer
of the mode and the runner's checkpoint; the gateway's real completer in
production; the runner's refusals known by their codes only) and the
docstring of `tests/l3.py` ("the gateway does not exist on this lane" →
the gateway is exercised through its real completer and limiter, no model
called).

Carried, not built, recorded: nothing enqueues `l3` — PR-11/PR-19 say who
does (the delivered-job test of M3 enqueues a job of its own).

## The fifth round of 2026-12-10 (H1, M1, L1–L5; on the records head `6a71d0c`)

H1 — the gate's test says the design the start-up registers under
(`2938a373`, `tests/test_l3_architecture.py` only; its module-level
assertion collects the nodes unfiltered since `facafd27`, the final move).
The gate's test
`test_the_seam_for_the_runner_is_one_call_with_the_registry_as_an_argument`
was RED at this head: it read the imports of `ready()`'s module level,
where the start-up now imports the gateway, the interview, the jobs and
the L1 completer. It now says the whole ruled design: the module level
of `travelbook.interview.apps` imports `django.apps` alone -- the
unfiltered `ast.Import` and `ast.ImportFrom` nodes of the source above
`def ready`, collected as they are; inside `ready` the bases
are EXACTLY `{"travelbook.gateway", "travelbook.interview",
"travelbook.jobs", "travelbook.knowledge.l1_job"}` (equality, not a
subset — a new base is a decision); and `travelbook.knowledge.apps`
carries no handler of the plan any more. Its RED was the head's own:
the old subset check at the working file's line 99 — 1 failed, 4 passed,
exit 1; green: 5 passed, exit 0. The file joins the lane's final proof
(below).

M1 (a) — the checkpoint of a plan is proved on the road the runner runs
(`72e86e2e`, `tests/test_l3_job.py`). Test
`::test_the_checkpoint_of_a_plan_is_proved_on_the_road_the_runner_runs`
delivers an `l3` job through the REAL runner on the handler `ready()`
registers: `planning.apply` raises once after the call was accepted —
`tasks.run` ends the job FAILED, `support.fresh(job).result` holds the
ONE entry under `l3_answers` — `services.retry` — the next `tasks.run`
SUCCEEDED with ONE call in total (`assert len(gateway.asked) == 1`; one
accepted plan and the failed row of the first attempt:
`counts(trip)[:3] == (1, 1, 3)`). RED first under the mutation —
`checkpoint=job_services.checkpoint` deleted from `interview/apps.py` —
the test failed at `assert len(kept) == 1` (`tests/test_l3_job.py:1339`):
`assert 0 == 1`, nothing was kept without the wiring. The file
was restored byte-for-byte (`git -C lanes/B2 diff --
travelbook/interview/apps.py` prints nothing) and never committed;
green: 1 passed, exit 0.

M1 (b) — an answer kept under another model is not kept (`3e5a5355`).
The twin of L2's binding test (`tests/test_l2_job.py` around 335-375):
Test `::test_an_answer_kept_under_another_model_is_not_kept` — model-a
fails at `apply`, model-b asks again: the kept entry of model-a is not
read under model-b's key — the call is made once more, and the plan is
stamped with model-b (`plan.model_id == "model-b"`, its
`model_call_ids` name the fresh answer). Green as written: 1 passed, 50
deselected, exit 0.

M1 (c) and L3 — a kept answer that cannot be read is not kept, the call
is asked again (`9744a6c6`; `tests/test_l3_job.py` +
`travelbook/interview/l3_job.py`). The twin of L2's damaged-entry test
(`tests/test_l2_job.py` around 431-484): Test
`::test_an_unreadable_stored_answer_is_not_kept_and_the_call_is_asked_again`
damages the stored entry's `model_call_id` into a `[]` (the container that
is not a mapping is the sibling's, built in the final move). RED first — `AttributeError: 'list' object
has no attribute 'replace'` at `l3_job.py:321`: the read of a kept
    entry sat inside the `try`, but the access that raised — `uuid.UUID(kept["model_call_id"])`
    of a `model_call_id` that is a `[]` — was outside the caught set, the
    old `except (KeyError, TypeError, ValueError)` catching no
    `AttributeError`: the error escaped, the job was FAILED (`assert
    Status.FAILED == Status.SUCCEEDED`, `tests/test_l3_job.py:821`; 1
    failed, 51 deselected, exit 1). The read now guards the whole
entry (an `l3_answers` that is not a mapping is treated as empty;
`AttributeError` is in the caught set; a damaged entry is not kept —
W4, the call is asked again, nothing escapes): green — SUCCEEDED, two
calls, the plan names the fresh answer — 1 passed, 51 deselected,
exit 0.

L2 — the answer that came too late keeps nothing for the trip
(`0f317a6d`, `travelbook/interview/l3_job.py`). The module docstring
said a late answer's "reason is kept for the trip" — `_keep_failure`
keeps nothing for a conflict. One true sentence now: a late answer is
refused and nothing is kept for it — "a conflict is no failure of the
plan, and the error goes on to the runner." Proved by the two tests of
the moved revision
(`::test_a_revision_that_moved_during_the_call_refuses_the_late_answer`,
`::test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt`):
2 passed, 50 deselected, exit 0.

L4 — carried, recorded, not built this round: `_prompt_key`,
`_kept_answers` and the read loop exist twice (L2 and L3) and L1 keeps
a third shape; the shared helper of `jobs.interface` de-duplicates two
guards that both exist now — L2's was built in PR-09's merge-gate round —
and is the place where the LOW 6 damage is closed (a follow-up from main
after PR-10 and PR-11 merge; recorded under Known not done).

L5 — the nits (`cd259a56`): `checkpoint` is typed with the module's
`Checkpoint`; `l3.build_prompt(call)` is built once and passed to both
the prompt key and the ask; the duplicate `import json` of the
moved-revision test is gone, and that test now asserts the 409 of the
hook — `assert caught.value.details == {"revision": 2,
"expected_revision": 1}` (the line that proves the 409 is the hook's);
and `docs/decisions.md` item 13 says exactly what was paid for: a wait
or a refusal of the budget paid nothing the job could use;
`result_accepted` means a call of this job was paid for and accepted
already: the gateway refuses the second payment, the job pauses for a
person and keeps no failure row; the answer is used only from the
checkpoint, where the attempt that paid it wrote it. Green: the five
tests of the kept answer and the moved revision — 5 passed, 47
deselected, exit 0.

L1 — the records (this commit): the fourth round's claims corrected
(lines 15-16 name the round's head and its start `6a71d0c`; M1's "45
passed" is 41 at that commit; M2's red is the signature's `TypeError`;
M3 (a)'s red is `DID NOT RAISE ValueError` — the quoted line belonged
to another test — and test (c) stands `Model(about)` in for
`runtime.default_completer`), the mutation red of M1 (a) recorded above,
and this section.

## The final move of 2026-12-10 (the eighth review's rulings and the final truthing)

The code head of this round, before the records commit, is `86c4aef`; the
lane sits on PR-10's head `1dc7f53d` through the Lead's clean merges of
PR-09's head that merges, `5eff922c` (`11c4e052`), and of main `1cafc4f7` —
the squash of PR-09 (`e615181e`: it re-added one stale sentence of
`PROGRESS.md`, dropped again by `406e0819`; no code changed). The head that
merges is named in the pull request. The line numbers below are those of
the head that merges (`l3_job.py` moved six lines in this round's LOW 2).
One commit per ruling:

- N1 — the guard of the answers container is proved (`47ed40f3`,
  `tests/test_l3_job.py`). A sibling of the twin,
  `::test_an_answers_container_that_is_a_list_is_treated_as_empty`,
  damages the job's result into `{l3_job.ANSWERS_KEY: ["damaged"]}` — a
  list that is NOT empty, because the read at `l3_job.py:322` ends in
  `or {}` and an empty list is absorbed there before the guard at
  `:323-324` is reached (the Lead's correction of the review's `[]`; the
  numbers are those of the head that merges — six lines higher when the red
  ran). RED first with the guard deleted: the second run FAILED with
  `AttributeError: 'list' object has no attribute 'items'` at
  `stored.items()` (`l3_job.py:325` at the head) — the failing assertion
  `assert Status.FAILED == Status.SUCCEEDED` at `tests/test_l3_job.py:872`; 1 failed, exit 1. The
  guard restored byte-for-byte (the diff empty); green: SUCCEEDED, two
  asks, the plan names the fresh answer — 1 passed, exit 0.
- L5 — the records say exactly what `result_accepted` is (`faa5b13`):
  `docs/decisions.md` item 13 and the L5 record above now read
  "`result_accepted` means a call of this job was paid for and accepted
  already: the gateway refuses the second payment, the job pauses for a
  person and keeps no failure row; the answer is used only from the
  checkpoint, where the attempt that paid it wrote it." Records only; no
  tests.
- LOW 1 — the module level is pinned as `django.apps` alone (`facafd27`,
  `tests/test_l3_architecture.py`):
  `test_the_seam_for_the_runner_is_one_call_with_the_registry_as_an_argument`
  collects the module-level `ast.Import` and `ast.ImportFrom` nodes
  unfiltered and asserts they are exactly `["django.apps"]` (the old
  `imports_of` dropped every non-travelbook base, pinning "no travelbook
  import" instead); the docstring and the H1 record say what is asserted.
  Green: 1 passed, exit 0.
- LOW 2 — the stale sentences say what is true (`b340ef5a`): the seam
  test's docstring (the registry and the gateway are imported only inside
  `ready`), the maker's docstring (a conflict, a pause or a wait keeps no
  failure — the error goes on, and what it means for the job is the
  runner's), and the `_keep_failure` docstring (that attempt paid nothing
  the job could use; `result_accepted` is the refusal of the second
  payment). Green: the seam test 1 passed, exit 0.
- LOW 3 — the records quote the head (`8a59db5a`): M1 (a)'s red is at
  `tests/test_l3_job.py:1339` — the review's 1289 was measured on
  `1dc7f53d` before this round's sibling moved the lines, and the true
  numbers come from the files at the head — and M1 (c)'s at `:821`; the
  access that raised sat inside the `try`, outside the caught set; and
  the fifth round's commits and its head `1dc7f53d` join the commit list
  above. Records only.
- LOW 5 — one line in the open items (`86c4aef`): the residual
  `(job.result or {}).get(ANSWERS_KEY)` at `l3_job.py:322` is outside any
  guard but unreachable through the runner's own writers. Records only.
- The Lead, after the last re-check (`85bde5ed`): the seam test reads the
  module's top-level imports of the WHOLE file (`ast.parse(source).body`),
  not only the text above `def ready` — an import written after the class
  is module level too. RED once under a scratch `import json` appended to
  `travelbook/interview/apps.py` (never committed; restored byte-for-byte,
  the diff empty): `AssertionError: ['django.apps', 'json']`; green: the
  file's 5 passed.

The commit list of this round:

- `47ed40f3` PR-10: the container test of L3 damages the answers container with a list that is not empty, so the guard's branch is proved red once
- `faa5b13` PR-10: the records say exactly what result_accepted means -- the gateway refuses the second payment, and the answer is used only from the checkpoint
- `facafd27` PR-10: the seam test collects the module-level imports unfiltered and asserts they are django.apps alone, and the record says so
- `b340ef5a` PR-10: the stale sentences say what is true -- the registry and the gateway are imported only inside ready, the reason is kept for the trip but a conflict a pause or a wait keeps no failure, and result_accepted is a refusal of the second payment
- `8a59db5a` PR-10: the records quote the assertions at the head -- test_l3_job.py:1339 and :821 -- the read that raised sat inside the try outside the caught set, and the fifth round's commits and head join the list
- `86c4aef` PR-10: the open items record the residual unguarded read of the answers key -- unreachable through the runner's own writers (LOW 5)
- `2bfae4be` PR-10: the records of the final move — the last commit of the coding agent; the code head before it is `86c4aef`
- the Lead's, after the merges and the last re-check: `11c4e052` (the merge of PR-09's `5eff922c`), `e615181e` (the merge of main `1cafc4f7`), `406e0819` (the progress table drops the sentence the merge re-added), `1523004a` (the records name the base), `85bde5ed` (the seam test reads the whole file's top level), and the records commit that follows it

The final proof, one line: `bash lanes/t2.sh B2 tests/test_l3_job.py
tests/test_l3_interview.py tests/test_l3_architecture.py
tests/test_jobs_worker.py tests/test_jobs_services.py
tests/test_architecture.py tests/test_l2_job.py -q` → 307 passed, exit 0,
on the code head `86c4aef`. The same seven files on the merged lane, before
`85bde5ed`: 307 passed (the Lead); `tests/test_l3_architecture.py` after it:
5 passed. The five static commands, once at the end of the coding agent's
round and once more by the Lead on the head that merges: ruff check, ruff
format --check, `makemigrations --check --dry-run`, the kit self-tests and
the engineering kit — all green (the run is named in the pull request).

The live truth: L3's contract is NOT verified live: no live gate of L3 has
run; the module is tested offline against the contracts of PR-03 and
stand-ins for the gateway; two tests write their own asset rows, and the
tests without stand-ins drive the real runner (PR-05) and the real
completer over a scripted transport.

## What "in force" means (after O2)

A plan is in force when it is the accepted plan of the trip's current
identity — the grouping in force, the scope and the language, under the
versions in force — with the highest replacement number, and it fits the
budget its revision keeps and stands on memories that are still there. When
it does not, it is replaced: the next delivery of the same identity writes a
new row (the next replacement number, naming the plan it replaced), and the
old row stays as it was written.

## The four pinned sizes (production-shaped corpus, bytes)

Whole 1,686,274 — after the first rung 1,322,114 — after the second
314,114 (over the default budget) — at the last rung 79,035 (fits the
300,000-byte budget). Measured and printed by
`tests/test_l3_scale.py::test_the_input_of_a_trip_shaped_like_production_is_measured_and_pinned`
on this round's head, pinned there, and recorded in ADR-0039 item 9.

## Notes

- `stage_status` is PR-05's item: the planner moves the phase only; the
  stage status of `planning_interview` (paused, failed, stale) is set by the
  runner when it exists — recorded for the Lead's integration list.
- The measured query counts of the hot path on this round's head:
  `planning.in_force` 33 queries (bound 33) and `planning.barrier` 33
  queries (bound 40), measured and printed by
  `tests/test_l3_plan.py::test_the_readers_of_a_plan_are_bounded_in_queries`.
- The runtime prompt of L3 is version 2 (`l3_v2.md`): the handoff's `l3.md`
  whole, with the two enforced rules stated at its end; the earlier
  version's hash stays pinned (`tests/test_l3_prompt.py`). The system
  message measures 3,911 bytes; the framing of one call is 12,103 bytes
  (ADR-0039 item 9).
- `services._texts` (the text rule the drafts lean on) waits for PR-08's
  `core.text` rule at integration — recorded, not changed.

## Commands and exit codes

Through the lane wrapper, one pytest process at a time:

- `bash lanes/t.sh B2 tests/test_l3_plan.py tests/test_l3_rules.py tests/test_l3_validate.py tests/test_l3_job.py tests/test_l3_interview.py tests/test_l3_prompt.py tests/test_l3_architecture.py tests/test_architecture.py tests/test_migrations.py tests/test_l3_scale.py tests/test_settings.py -q -p no:cacheprovider` → 453 passed, 1 skipped, exit 0, measured on the tree of this round after the last code commit.
- The sixth round's proofs and the red they saw:
  `test_the_reuse_after_a_collision_moves_the_trip_too` (P1) failed first —
  the phase stayed `planning_interview` — and passed after `apply` calls
  `complete(trip)` on the reuse after a collision; exit codes of the single
  runs: 1 (red), then 0.
  `test_the_reuse_block_rechecks_the_trip_under_the_row_lock` (P2) passed
  with the re-read in place and failed with `l3_job.py`'s re-read removed
  (the code seen was `analysis_incomplete`, not `conflict`); the line was
  restored, the test passed again.
  The migration reverse test (P3), the cap test (P4a), the `apply`
  grounding test (P4b) and the bounded-name test (P4c) passed as written
  (exit 0); the reformat of the migration test re-passed its file (5
  passed, exit 0).
- The full suite: not run locally, for CI (the rule of 2026-12-08 22:10 — full suites run on GitHub's runner, about three minutes, and the merge requires them there). The targeted files above are the local gate.
- `python -m ruff check .` → `All checks passed!`, exit 0. `python -m ruff format --check .` → 226 files already formatted, exit 0 (after reformatting `tests/test_migrations.py`).
- `python manage.py makemigrations --check --dry-run` → `No changes detected`, exit 0.
- `python -I tools/test_check_engineering_kit.py` → `OK` (35 tests), exit 0. `python -I tools/check_engineering_kit.py .` → `PASS`, exit 0.
- The fourth round's proofs, through the lane wrapper (`bash lanes/t2.sh B2 <the tests of each ruling> -q`), red then green: M1 `assert 2 == 1`; M3 (`a`) `DID NOT RAISE ValueError` (a bare `return` in `ready()`) and the R1 format mutation `assert None == {'type': 'json_object'}` — both restored byte-for-byte, diffs empty, re-green; L1 `assert 1 == 0`; M2 `TypeError: ... unexpected keyword argument 'checkpoint'`; L2 and L3 `DID NOT RAISE`; M3 (b)/(c) and L4 green as written. Red exits 1, green exits 0; the whole `tests/test_l3_job.py` grew 45 → 46 → 48 → 49 passed over the round.
- The final proofs on the round heads (before the records commits): the
  fourth round ran `bash lanes/t2.sh B2 tests/test_l3_job.py
  tests/test_l3_interview.py tests/test_jobs_worker.py
  tests/test_jobs_services.py tests/test_architecture.py -q` → 264
  passed, exit 0; the fifth round ran the same final proof with
  `tests/test_l3_architecture.py` joined in (the H1 gate is the lane's
  own now — the file joins the lane's final proof) → 272 passed, exit 0.
  Static once at the end of the round: the five commands of the
  engineering rules → `All checks passed!` and format clean and `No
  changes detected` and `OK` and `PASS`, all exit 0.
- The fifth round's proofs (2026-12-10), through the lane wrapper, red
  then green: H1 `bash lanes/t2.sh B2 tests/test_l3_architecture.py -q`
  → 1 failed, 4 passed, exit 1 (the old subset check at line 99), then 5
  passed, exit 0; M1 (a) under the `apps.py` mutation (the `checkpoint=`
  wiring deleted) → the checkpoint test failed at `assert 0 == 1` (its
  `tests/test_l3_job.py:1339` — nothing kept without the wiring), exit 1,
  the file restored
  byte-for-byte, the test re-ran 1 passed, exit 0; M1 (b) the model-b
  test → 1 passed, 50 deselected, exit 0; M1 (c) before the fix → 1
  failed, 51 deselected, exit 1, after → 1 passed, 51 deselected, exit 0;
  L2 the two moved-revision tests → 2 passed, 50 deselected, exit 0; L5
  the five tests of the kept answer and the moved revision → 5 passed,
  47 deselected, exit 0. `python -m ruff check .` was red once over the
  long line of the plan-proved test (exit 1), formatted, re-green (`All
  checks passed!`, exit 0).

## Decisions recorded

ADR-0039 (this branch, `docs/decisions.md` items 1–12): the plan's shape and
orders; the guards; the budget (four steps per funnel, the trip context
included, `max_initial_funnels`); the empty-plan refusal; the lock (trip row,
then the advisory lock) and reuse before the second call; the rules version;
the input manifest; one call with the rungs of compaction inside
`L3_INPUT_BYTES`, the four pinned sizes of the production-shaped corpus
(item 9); the layout in `interview` (items 8 and 11 name the migrations and
the copied bases); a plan that is out of force is replaced, never reused
(items 5 and 6 — why the identity stays, why a column, what "in force"
means now, and the replacement under the writer's lock); the memories a plan
stands on ruling its force; and `subject_in_scope`, one rule for the plan
and for the session of PR-11.

## Known not done

- The handler `l3` is registered at start-up (`interview.apps.ready`, with
  the completer of the mode and the runner's own checkpoint), and a job
  delivered through the real runner is proved on this branch (M3); nothing
  enqueues `l3` yet — PR-11/PR-19 say who does (carried, recorded).
  `stage_status` of `planning_interview` is the runner's (PR-05).
- `job.payload` carries `spent_steps` and `selected_heroes` when PR-11
  supplies them at a replan.
- The kept-answer read is duplicated: `_prompt_key`, `_kept_answers`
  and the read loop exist twice (L2 and L3) and L1 keeps a third shape
  — the shared helper of `jobs.interface` de-duplicates two guards that
  both exist now (L2's was built in PR-09's merge-gate round) and closes
  the LOW 6 damage; a follow-up from main after PR-10 and PR-11 merge
  (L4, carried and recorded, not built).
- LOW 6 (found by the review of PR-09's part C on 2026-12-10): a kept
  entry whose `usage` is a list that is not empty or a string passes the
  entry guard of both L2 (`travelbook/knowledge/l2_job.py`,
  `kept.get("usage") or {}`) and L3 (`travelbook/interview/l3_job.py`,
  the same line): the entry is kept, and the read of the kept answers
  (`dict(answer.usage or {})`) fails the job after the next call is
  paid. One more condition in the entry guard closes it; it is ruled
  for L2 and L3 together, in the shared helper of L4 (a follow-up from
  main). Not built in this round.
- `(job.result or {}).get(ANSWERS_KEY)` at `travelbook/interview/l3_job.py:322`
  is outside any guard, but the runner's own writers store a mapping or
  nothing under the key, so no other value is reachable (LOW 5, recorded,
  not built).
- The compaction budget, framing and rung measures are re-tuned at
  integration with the model's verified context (spec/07).
- Identical request blocks sent once as a type with its references: not
  built — deduplication would change the serialized input the baseline
  evaluation keeps, and nothing needs it (ADR-0039 item 9).
- The live quality of the L3 prompt is not run (G1).

## The move onto PR-09's head `6378945` (integration round of 2026-12-10)

The lane had forked from an early state of PR-09's lane: the last foreign
commits are `58f7fe0` (PR-08), `112b9d6` and `94967a0` (PR-09's early copies),
and the first own commit `411530e` makes `94967a0` the old base — not
`24045ff` as the brief expected, since that head descends from `94967a0` and
the lane forked below it. The safety branch `tb/backup-pr-10-pre-b9int` was
cut at `fa24277` before anything moved; the rebase `--onto 6378945 94967a0`
replayed 43 own commits (the count before and after is 43);
`git log --oneline 6378945..HEAD` holds `PR-10:` commits only and
`git merge-base --is-ancestor 6378945 HEAD` is true. The moved commit hashes
differ from the ones the sections above name.

Twelve stops, each resolved for the base with this PR's own edit re-applied
on top: `knowledge/apps.py` twice (the base's L1/L2 registration and the L2
budget check kept; this PR's deferral note and "the handler of the plan is
the interview's" kept); `docs/decisions.md` twice (the base's
ADR-0034…0038 kept; ADR-0039 re-added, then amended); `settings/base.py`
(the base's `L2_OUTPUT_TOKENS`/`L2_MAX_CHUNKS` kept; the PR-10 block after);
`PROGRESS.md` five times (the base's rows kept; this PR's row, test bullet
and ADR clause re-applied); `tests/l1.py` twice (the base's docstrings and
both monkeypatch calls kept; the planner sentences appended);
`tests/test_contracts.py` (the base's `PROMPT_REVISIONS` pinning kept; the
skip for `l3_v2` added as the `elif`). Two resolutions left one
`<<<<<<< HEAD` line in the two intermediate records commits (`71a2deb`,
`94892b8`); the head carries none.

The names this PR imports from the base, each found with the same spelling:
`gateway.interface` `Prompt`, `Validator`, `Completer`, `Answer`;
`jobs.interface` `Handler`, `Job`; `knowledge` `l1.Versions`,
`l1.compact` (the base's `compact = _compact`), `l1.payload_contract`,
`l2.Versions`, `analysis.versions_in_force`, `accepted_in_force`,
`active_assets`, `asset_ref_of`, `AnalysisBlocked`, `grouping.Grouping`,
`GroupingBlocked`, `versions_in_force`, `topics_in_force`, `barrier`,
`services.request_problems`, `_value_problems`, `_texts`,
`refs.topic_ref`, `Ref`; `trips.services` `LANGUAGE_CODES`, `limits_of`,
`revision_in_force`, `Phase`, `phase_of` (this PR's own addition),
`move_phase`; `contracts` `REF_KEYS`, `SCOPE_KINDS`, `members`,
`envelope_problems`, loader `schema`, `digest`, `prompt`, `roles`,
`payload_problems`, parsing `NotAnObject`, `parse_output`, problems
`Problem`, `Problems`, `refusal`, reading `Reader`; `core.refs` `KINDS`,
`TRIP_CONTEXT`, `REF_MAX_LENGTH`, `Ref`, `LocalIds`, `Target`, `Verdict`;
`catalog.registry`, `catalog.services`. `LazyCompleter` (the base spells it
`_LazyCompleter`) is imported nowhere by this PR, and `gateway.runtime` not
at all. Migrations: `travelbook/knowledge/migrations/` is byte-identical to
the base (its leaf `0005_grouping_attempt`); this PR's own are
`interview/0001`…`0004` — no collision — depending 0001 (trips
`0002_asset`) → 0002 → 0003 → 0004.

What the moved head asked of the tests (one commit, `7a74c81`): the base's
handlers refuse a paid call inside a transaction (`l2_job._ask`), and the
fixtures of four files pay the stand-in calls of L2 through the real job's
path — 105 results were red with
`RuntimeError: a call of L2 is paid for outside any transaction; the handler
was entered inside one` before the change, and the four files now carry
`runs_the_handler` as the tests of L1 and L2 do; and the bound test of the
readers counts the SELECTs alone (`reads_of`), because the transactional
database logs the handlers' `BEGIN`/`COMMIT`/`SAVEPOINT` entries around them
— the pins `33`/`40` keep the values the fifth and sixth rounds measured,
and the test was seen red once (`assert 39 <= 33`) before the change.

Commands and exit codes at the moved head: `manage.py check` → 0; the moved
modules imported and the seam exercised the way the registry does —
`l3_job.register(registry, <stand-in>)` → `registered operations:
('l1', 'l1_barrier', 'l2', 'l3')` → 0; `bash lanes/t2.sh B2
tests/test_contracts.py tests/test_migrations.py tests/test_settings.py
tests/test_l3_job.py tests/test_l3_plan.py tests/test_l3_scale.py
tests/test_l3_interview.py -q` → 466 passed, 1 skipped, 0 (the files of
every seam the move resolved; the merged loader test was seen red under the
mutation of the `l3_v2` skip — `KeyError: 'prompts/runtime/l3_v2.md'` — and
green after); `ruff check .` → `All checks passed!`, 0;
`ruff format --check .` → 285 files already formatted, 0;
`makemigrations --check --dry-run` → `No changes detected`, 0; the two kit
commands → `OK` and `engineering kit: PASS`, 0. The full suite: not run
locally, for CI.

Reported for the reviewer at the moved head, and taken in the small round
that follows (`017b73e`): the call of L3 passes no `response_format`, where
the base's L1 and L2 ask the JSON output format on every attempt including
the repair (the base's frame since PR-08's live probe and PR-09's T1/T2).
