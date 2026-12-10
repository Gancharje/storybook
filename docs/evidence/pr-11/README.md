# PR-11 evidence — the interview session, the fix rounds and the integration

Commands run on the development machine (Windows x64) on 2026-12-08 and, for
the integration, 2026-12-09, from the working copy of lane B3 against its own
database (`lanes/t.sh B3`), unless marked otherwise. Nothing here contains
secrets, server addresses or personal paths. The independent review is
`zcode-env/reviews/pr-11-review-v1.md` (outside the repository); its verdict
and the rulings of the Lead are summarised in ADR-0040, items 13 and 14. The
integration onto PR-10's approved head is item 16.

## 1. Environment

No dependency changed. Three migrations of the interview were added in the
rounds — the `none` status of an answer, the idempotency key of the project
(128 characters), `Answer.context_ref` — and are numbered `0008`, `0009` and
`0010` since the integration: the interview's own migrations are `0005`–`0011`,
after PR-10's `0001_plan_funnels` … `0004_plan_replacement`. The session's rows
reference the plan's rows in the app (`interview.plan`, `interview.funnel`,
`interview.stage`, `interview.questionvariant`). `python manage.py
makemigrations --check --dry-run` → no changes, exit 0, on the final head.

## 2. The commands of the review, on the final state of the branch

```
bash lanes/t.sh B3 tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_interview_effects.py tests/test_interview_budget.py \
  tests/test_interview_contract.py tests/test_migrations.py tests/test_architecture.py -q
234 passed in 183.47s                                 exit 0
bash lanes/t.sh B3 tests/test_l3_interview.py tests/test_knowledge.py tests/test_assets_services.py -q
249 passed in 121.61s                                 exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
237 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Before the round, the same interview files stood at 161 passed; after it, the
files of the review carry 234.

## 3. The full suite, once, under the shared lock

```
bash lanes/t.sh B3 -q -p no:cacheprovider
2 failed, 1983 passed, 10 skipped, 184 subtests passed in 966.05s     exit 1
```

Of the two failures, one is environmental and one was fixed in the round:

- `tests/test_settings.py::test_a_malformed_number_stops_the_process_with_a_
  readable_message[PROJECT_BUDGET_USD-abc…]` — the subprocess it starts lost
  its standard streams under the load of the machine (`OSError: [Errno 9] Bad
  file descriptor` in the harness). Run alone once: 7 passed, exit 0. Not
  changed, per the rules of the round.
- `tests/test_core_refs.py::test_the_owners_of_the_kinds_are_registered_when_
  the_application_starts` — the census of the registered kinds had not grown
  with the branch: knowledge answers for `topic` (PR-09) and the interview for
  `answer` (PR-11). The census was brought to the nine kinds of the branch,
  per the test's own design ("grows with every pull request that gives a kind
  its model"); `tests/test_core_refs.py` alone: 35 passed, exit 0
  (commit `d8210f0`).

## 4. What the round changed

Six medium and twelve low findings of the review, each fixed or recorded:

- M1, L10 — one text rule for the answer to a cue and a story alike
  (`_text_problems`): length, surrogates, control characters, format
  characters; a cue of format characters alone is empty.
- M2 — a prompt that waits is served under the revision in force.
- M3 — a stop is checked before any answer, a replay under a used key
  included.
- M4 — the scope rule covers the subject of a draft; the references are
  compared as references (L8).
- M5, L3 — the context-only frame keeps its own stage word, carries
  `context_only`, and a photo chosen there — or on any stage that asks
  something — is `Answer.context_ref`, never the hero.
- M6 — this record, the PROGRESS row, ADR-0040 items 2, 4, 5, 13, 14.
- L1 — the sentence of the 409 `stopped` (the constant was shadowed).
- L2 — the stages passed over before the first prompt count no steps.
- L4 — an L3 `none` option keeps the status `none` (migration `0004`).
- L5 — the key of the project, 128 characters (migration `0005`);
  `expected_revision=""` names no revision; the one-record idempotency is
  recorded as an integration item.
- L6 — a question version of 53 bits.
- L11 — the other counters of `admits` are tested; the cap of funnels is
  answered readably (422 `invalid_contract`) and ends the walk the way the
  steps cap ends it.
- L12 — the interview imports no gateway and no job runner
  (`tests/test_architecture.py`).
- Added by the Lead after the round began: a command sent again is answered
  with its first result, marked `"replayed": True` — the header
  `Idempotency-Key-Replayed` of the API comes from this member.

## 5. The second review and its fix round (2026-12-08, third round)

The second independent review (`pr-11-review-v2.md`, outside the repository)
returned 2 medium and 5 low; W1–W7 were fixed, W8 is PR-12's (ADR-0040 item
15). One migration added: `0007` (one photo in one answer; `context_ref=""`
where a story is checked). The review's commands on the final state of the
round:

```
bash lanes/t.sh B3 tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_interview_effects.py tests/test_interview_budget.py \
  tests/test_interview_contract.py tests/test_migrations.py tests/test_architecture.py -q
248 passed in 168.79s                                 exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
239 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Full suite: not run locally, for CI (the rule of the machine since 22:10;
the Lead runs it on GitHub's runner). The files of the round, each green at
its commit, one pytest process at a time: after W1, `test_interview_effects`
31 passed; after W2, 32; after W3, `test_interview_contract` and
`test_interview_effects` 88; after W4, `test_interview_session` and
`test_interview_stop` 50; after W5, `test_interview_budget` 12 and
`test_interview_transitions` with `test_interview_session` 30; after W6,
`test_interview_records` with `test_interview_stop` 61 and the four files
session/contract/budget/transitions 98; after W7, `test_interview_stop` 35;
after the import sort of ruff, `test_interview_budget` with
`test_interview_effects` 44. The nine files of the review together on the
final state: 248 passed, exit 0 (234 before the round).

## 6. Limits

- The threaded tests run green under the load of the machine; the heartbeat
  and cluster tests of other lanes were not this round's to run alone.
- The plan rows are write-once as of the integration (PR-10's
  `0002_plan_tables_written_once`); the phase check of a resume stays open
  (ADR-0040 item 16). The refusal of a `photo` variant that carries options
  stands at the plan too: PR-10's validation refuses the output before a plan
  is written, and the session refuses the choice on rows written by hand.
- PR-12 (lane E) reads the six names of `travelbook/interview/services.py`
  with the keyword names it calls; the additions of the rounds — the
  `context_only` member of a prompt, the `replayed` marker, the `none`
  status — are additive. W8 (the duplicated sentence of the context-only
  screen, the shared `unstorable()`, the truthful refusal sentences of stop
  and resume) is PR-12's, queued for its rebase round.

## 7. The integration onto PR-10 (2026-12-09)

The lane's 31 own commits were rebased `--onto fa24277`, the approved head of
`tb/pr-10-l3-planner` (last foreign commit `2f5b606`); the planner came with
the base, the lane's copies in `knowledge` are gone, and the interview's own
migrations are `0005`–`0011` after the plan's `0001`–`0004`. The reviewer's
seven items (ADR-0040 item 16) went in one commit each: the imports point at
the planner where it lives; PR-10's seven `tests/test_l3_*.py` win unchanged
(the lane carries an eighth, `tests/test_l3_scale.py`; it was in neither
command of the integration and runs in section 8);
the migrations renumbered with the dependencies the item names; the foreign
keys in-app; `_inside` replaced by `planning.subject_in_scope`; a plan
replaced under the same identity takes the session over; `PlanningBlocked`
carries a cause, the write of a replacement is not a reuse, and fewer than
four steps of the budget left starts no funnel of the replacement. Four tests
that staged plans the validation of PR-10 refuses to write were rewritten onto
the states that exist (the refusal at the plan, the session's own gate on rows
written by hand, a memory gone taking the plan out of force); each asserts the
guarantee under the final division of the two gates. "Nothing was weakened" is
more than this record may say: the fix round after the integration review
rewrote tests again, and section 8 says exactly what R1, R3, R4 and R6 changed.
The module map keeps `gateway` and `jobs` reachable for the app (the
plan's modules are the job); the session modules reach neither.

On the final code, from the working copy, one pytest process at a time:

```
bash lanes/t.sh B3 tests/test_l3_plan.py tests/test_l3_rules.py tests/test_l3_validate.py \
  tests/test_l3_job.py tests/test_l3_interview.py tests/test_l3_prompt.py \
  tests/test_l3_architecture.py -q
257 passed in 58.01s                                  exit 0
```
The seven files are byte-identical to `fa24277` (hashes compared, unchanged);
the eighth, `tests/test_l3_scale.py`, was in neither command.

```
bash lanes/t.sh B3 tests/test_interview_kit.py tests/test_interview_records.py \
  tests/test_interview_session.py tests/test_interview_stop.py \
  tests/test_interview_transitions.py tests/test_interview_effects.py \
  tests/test_interview_budget.py tests/test_interview_contract.py \
  tests/test_core_refs.py tests/test_contracts.py tests/test_architecture.py \
  tests/test_migrations.py tests/test_settings.py -q
533 passed, 1 skipped in 255.49s                      exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
245 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
Ran 35 tests ... OK                                   exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

Full suite: not run locally, for CI (the rule of 2026-12-08 22:10; the six CI
jobs run on the merge).

## 8. The fix round after the integration review (2026-12-09)

The integration review (`zcode-env/reviews/pr-11-integration-review-v1.md`,
outside the repository) returned 2 medium and 8 low; the Lead ruled R1–R10,
one commit each (ADR-0040 item 17). R8 is a record, no code: "fewer than four
steps left gives no replan" is built as "the replacement starts no funnel", so
a replan of such a walk would be paid for and start nothing — the integration
item of PR-14, with a test that the gateway stand-in is not called (ADR-0040
item 17). R2 and R7 are the records: this section, the correction of item 13
(`interview/l3.py` counts funnels, and `planning._over_the_cap` takes a plan
over the cap out of force), the numbering note of item 16 — item 15's
migration numbers, sections 4–5 above and the PROGRESS rows before the
integration carry the pre-integration numbering — and the eighth `test_l3`
file below.

What the round rewrote, ruling by ruling (no test was weakened; each
rewriting adds what it proves):

- R1 — the test of the memory gone calls `services.answer` on the prompt
  that waits as well as `interaction()`: the answer is refused `plan_stale`
  with the cause named, nothing stored, the prompt still waiting,
  unanswered; and each of the three barriers of a photo added under way
  refuses `answer()` too, nothing stored.
- R3 — the counts of the cap refusal are compared with what stood before
  the revision moved (the assertion compared the counts with themselves).
- R4 — the walk's own cap of funnels was reached by no plan in force; a new
  test on rows written by hand drives the walk as the services drive it and
  proves the branch: the funnel past the cap starts no funnel, the
  interview ends with what the two before it showed. The test of the real
  replacement (the cap's two funnels, the end at the order's end) stands.
- R6 — the memory funnel's output refusal asserts the path and the "lies
  outside the scope" of the message; a hand-written memory funnel with a
  chip about another memory refuses the answer at the session, the cause in
  the message; and a test reaches the wrapper that turns a
  `knowledge.services` refusal into 422 `invalid_contract` naming the
  option (a rating whose number is not the value of the claim of the same
  option).
- R9 and R10 changed code, each proved red first: `resume_allowed` is the
  room test `resume` refuses by (the state said allowed where the resume
  was refused by the budget), and a funnel beside the active order is 409
  `funnel_not_active` naming the funnel where a bare `ValueError` was
  raised; the key one past the cap is 129 (the cap is 128), and both photos
  in one answer are refused by the `interview_answer_one_photo` constraint
  itself, on insertion. R5: the fifth migration carries no `initial`.

The lane's `tests/test_l3_*.py` are EIGHT; `tests/test_l3_scale.py` was in
neither command of the integration, and runs here on this head:

```
bash lanes/t.sh B3 tests/test_l3_scale.py -q -p no:cacheprovider
14 passed in 66.20s                                  exit 0
```

The files of the rulings, each green at its commit, one pytest process at a
time: after R1, `test_interview_effects` with `test_interview_session` 49
passed; after R6, `test_interview_effects` 34; after R4, `test_interview_budget`
14; after R9, `test_interview_stop` with `test_interview_contract` 92; after
R10, `test_interview_budget` with `test_interview_records` 41; after R5,
`test_migrations` 5. The five files of the rulings together with the files
the code changes touch, on the final tree, one pytest process at a time:

```
bash lanes/t.sh B3 tests/test_interview_effects.py tests/test_interview_session.py \
  tests/test_interview_budget.py tests/test_interview_records.py \
  tests/test_interview_stop.py tests/test_interview_contract.py \
  tests/test_interview_transitions.py tests/test_migrations.py \
  tests/test_architecture.py -q
257 passed in 156.76s                                exit 0
```

252 on the head before the round: the round adds five proofs (R6 two, R4 and
R10 one each, R9 one). Ruff, format, `makemigrations --check --dry-run` and
the two engineering-kit checks: exit 0. Full suite: not run locally, for CI.

The round is NINE commits. The records above were written at the records
commit; the ninth, `be6c189` — the imports of `tests/test_interview_session.py`
in the shape ruff keeps — came after them, so the battery above ran on the
tree before it. The files of the round ran again on the final head with the
round that follows (section 9).

## 9. The lows round (2026-12-10)

The fourth independent review (`zcode-env/reviews/pr-11-review-v4.md`, outside
the repository) said MERGE on the code and on the ten rulings of section 8;
its one records check (M1) and eight lows were ruled L1–L8 and closed in seven
commits, one per ruling (ADR-0040 item 18). What the round built:

- L1 — a start that is refused names the funnel's place before the session
  changes at all (`start_funnel` asks `_place` first); its docstring names the
  409; the wording of the test and of item 17's clause says what is true: the
  session is saved only with the display, so a refused start reserves nothing
  in the database. A new test catches the 409 as a caller of PR-14 might and
  saves the session it holds in the same transaction: the row comes out
  exactly as it was (red first — the reservation the start had made in memory
  persisted through the save).
- L2 and L3 — the resume proofs pin their premise: the plan in force is
  asserted where "no plan in force" refuses the same way "no room" does; and
  the budget-spent resume runs at a budget of five steps, where the plan
  holds its one funnel and the refusal is the room test's (with the cap at
  two the plan was out of force by the cap — the pin was red first, and the
  docstring corrected with it).
- L4 — the both-photos refusal is matched by the name of the constraint
  (`interview_answer_one_photo`); no other refusal of the database passes
  for it.
- L5 — the test of the walk's own cap says what its plan is — the trip's only
  plan, written by hand, not a replacement — and asserts `stale_cause` "cap"
  before the walk: the premise the hand-driven walk bypasses, pinned.
- L8 — a test reads the migration files (`makemigrations --check` does not
  read `initial`): an explicit `initial = True` appears only where no
  dependency names the migration's own app, so `--fake-initial` cannot skip
  what a dependency follows. What a file alone cannot name — a dependency put
  together at run time — the test does not see, as the architecture test says
  of its own blind spots.
- L6 and L7 — the pointers: the replan item is named at its record (item 17)
  in the evidence README above, and in the Integrate column of PR-14 in
  `docs/dependencies.md`, where the row said none.
- M1 — the ninth commit of section 8, `be6c189`, is named there, and the
  battery ran again on the final head, below.

On the final head, from the working copy, one pytest process at a time:

```
bash lanes/t.sh B3 tests/test_interview_effects.py tests/test_interview_session.py \
  tests/test_interview_budget.py tests/test_interview_records.py \
  tests/test_interview_stop.py tests/test_interview_contract.py \
  tests/test_interview_transitions.py tests/test_migrations.py \
  tests/test_architecture.py tests/test_interview_kit.py -q -p no:cacheprovider
259 passed in 185.44s                                 exit 0
```

257 on the head before the round: the round adds two proofs (L1's refused
start and L8's guard; the other rulings tighten assertions that were already
true). Ruff, format, `makemigrations --check --dry-run` and the two
engineering-kit checks: exit 0. Full suite: not run locally, for CI.

## 10. The move onto PR-10's head `f896a14` (2026-12-10)

The lane then stood on PR-10's head `f896a14` (PR-10's own integration
round of 2026-12-10 onto PR-09's `6378945`, and its records commit); the final
move of section 11 took it on, to PR-10's head that merges and to main. The base
has already paid for the same move on its own tests — commit `7a74c81` — and
this round is that commit's pattern applied to the session's modules.

The merge into `tb/pr-11-interview-session` was concluded as it stood: all
conflicts were already marked resolved (`git -C lanes/B3 ls-files -u` printed
nothing), the scan for conflict markers over `travelbook/`, `tests/`, `docs/`
and `PROGRESS.md` printed nothing, and `git -C lanes/B3 add PROGRESS.md` plus
the merge commit `4b5f014` ("PR-11: the move onto PR-10's head f896a14, the
merge resolved") left `git status --short` empty. The PROGRESS.md the merge
carries says the truth about the base: the PR-11 row reads "stacked on PR-10's
head `f896a14` — the move onto it is merged on the lane (the session's check
of a subject delegates to `planning.subject_in_scope`); review and merge after
PR-10".

What the move broke. The interview's fixtures pay the stand-in photo analysis
through the real job's handler (`tests/test_interview_kit.py::Book.analyse` →
`l1_job.make_handler(Gateway(output), model_id=L1_MODEL)`). With the module
inside a transaction — the world PR-10's base now enforces — that handler
refuses the paid call with `RuntimeError: the analysis of a photo is not run
inside a transaction: a paid call must not hold the row lock of the trip`
(`travelbook/knowledge/l1_job.py:333`). The base's answer (commit `7a74c81`)
is to run such tests outside a transaction via the `runs_the_handler` mark
(`paid_calls_outside_a_transaction`, which asks `transactional_db`) and to
count the readers' SELECTs alone. This round applies it file by file:

- `tests/test_interview_contract.py`, `tests/test_interview_session.py`,
  `tests/test_interview_stop.py`, `tests/test_interview_budget.py`,
  `tests/test_interview_effects.py` — each gains the two imports (`from
  tests.l2 import paid_calls_outside_a_transaction as
  paid_calls_outside_a_transaction` and `from tests.l2 import
  runs_the_handler`), the base's three-line comment, and `pytestmark =
  [pytest.mark.django_db, runs_the_handler]`. None of these files counts its
  queries through `CaptureQueriesContext`, so no `reads_of` helper is needed:
  a bound's number did not change anywhere in this round.
- `tests/test_interview_transitions.py` — found red by the combined run below
  with the same error line (14 errors at setup); a failure of the first kind,
  so the same change applies.

The commands, with counts and exit codes, from the working copy against the
lane's own database (`bash lanes/t2.sh B3`):

```
# RED — the merged tree before the adaptation:
bash lanes/t2.sh B3 tests/test_interview_contract.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_budget.py tests/test_interview_effects.py -q
4 passed, 155 errors in 34.47s (a first run took 45.05s)     exit 1
# every error at the setup of the fixtures, the one line above.

# GREEN — the same command after the adaptation:
bash lanes/t2.sh B3 tests/test_interview_contract.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_budget.py tests/test_interview_effects.py -q
159 passed in 322.61s                                        exit 0

# the transitions file, red inside the combined run, green alone:
bash lanes/t2.sh B3 tests/test_interview_transitions.py -q
14 passed in 29.01s                                          exit 0

# the combined run — the lane's own files and the base's shared ones:
bash lanes/t2.sh B3 tests/test_interview_budget.py tests/test_interview_contract.py \
  tests/test_interview_effects.py tests/test_interview_kit.py \
  tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_l3_interview.py tests/test_architecture.py tests/test_settings.py -q
413 passed, 1 skipped in 387.20s                             exit 0
```

The adaptation is committed as `cf69caf` ("PR-11: the session's tests pay the
stand-ins outside a transaction, and the readers' bound counts reads") and its
transitions part as `55affee`; the records of the move are this section. No
production code changed in the round.

## 11. The final move (2026-12-10)

The merge onto PR-10's final head `1523004a` stands at `de98b42f` — the Lead's
merge, whose three conflicts were resolved by hand:
`travelbook/interview/apps.py` (the app config registers the reference
resolvers of this PR AND the plan of L3, as PR-10 does), `tests/l3.py` (the
docstring) and `tests/test_architecture.py` (the L2 module test of PR-09/10
and this PR's own test, both kept). What the move changed for the tests:
nothing of PR-11's own files — the stand-ins adaptation of section 10
(`runs_the_handler`, `paid_calls_outside_a_transaction`, the base's
three-line comment, the `pytestmark`) holds file by file on the moved head,
where the app config's `ready()` registers the reference resolvers and the L3
handler at the same start. The eight files of PR-11 ran green in one command
before any change was considered: 199 passed in 248.38s, exit 0 — the red
setup errors and the adaptation commit of section 10 were not needed again; no
test file changed in this move. The code head of this round is `de98b42f`
("the head before the records commit"). After the round the Lead merged
PR-10's head that merges, `2973fa19` (`557f91cd`), and then main `87b76d8c`
— the squash of PR-10 (`3b46ab63`: five files that conflicted were kept as
the lane had them, since the lane already carried PR-10; the tree equals the
tree of `557f91cd`). The records that name this base are `55fb5cd0`. On that
head the last review of 2026-12-10 ran (section 12): its low 4 tightened one
test (`5f27a7a3`, the code head that merges) and its three lows of the records
are trued in the records commit that follows it — the head that merges is
named in the pull request.

Step 0's check, ruling by ruling. Each ruling was already built by the lows
round — the commit that built it is named — and verified on this head with its
test green; L1 and L8 were proved red first again on this head, under the
named mutation, restored byte-for-byte (`git -C lanes/B3 diff` prints nothing
for the two files):

- L1 (`ea4151b2`) — `start_funnel` asks `_place` for the funnel's place before
  the first mutation of the session, its docstring names the 409
  `funnel_not_active`, and the wording of the test and of ADR-0040 item 17 says
  what is true: the session is saved only with `_display`, so a refused start
  reserves nothing in the database.
  `test_a_refused_start_leaves_the_session_row_exactly_as_it_was` (with
  `test_a_funnel_outside_the_active_order_is_refused_named_and_nothing_is_displayed`):
  red under the old order restored as a temporary mutation —
  `AssertionError: assert ('street', 2, 7) == ('f01', 1, 3)`,
  `tests/test_interview_budget.py:508` — the reservation the start had made in
  memory persisted through the caller's save — green, 2 passed.
- L2 and L3 (`0790d167`) — the resume proofs pin their premise:
  `assert services.planning.in_force(spicy.trip) is not None` after the limits
  are tightened (`tests/test_interview_stop.py:212` and `:251`), and the
  budget-spent resume runs at `max_system_steps: 5` (`:207`), where the plan
  holds its one funnel and the refusal is the room test's, not the cap's (with
  the cap at two the plan was out of force by the cap — the pin was red first,
  section 9). Green: the two tests, 2 passed.
- L4 (`ab6a4814`) — the both-photos refusal is matched by the name of the
  constraint itself: `pytest.raises(IntegrityError,
  match="interview_answer_one_photo")`, `tests/test_interview_records.py:432`;
  no other refusal of the database passes for it. Green:
  `test_one_photo_in_one_answer_and_none_on_a_story_or_a_skip`, 1 passed.
- L5 (`f14e95ca`) — the test of the walk's own cap says what its plan is — the
  trip's plan, written by hand in `hand_written`, not a replacement — and
  asserts `planning.stale_cause(book.trip, plan) == "cap"` before the walk
  (`tests/test_interview_budget.py:366`): the premise the hand-driven walk
  bypasses, pinned. Green:
  `test_a_plan_whose_next_funnel_would_pass_the_cap_starts_no_funnel`, 1 passed.
- L8 (`c09858f2`) — a test reads the migration files (`makemigrations --check`
  does not read `initial`): an explicit `initial = True` appears only where no
  dependency names the migration's own app, so `--fake-initial` cannot skip
  what a dependency follows. Red under a scratch mutation — an `initial = True`
  line added to
  `travelbook/interview/migrations/0006_answer_status_keeps_its_option.py`,
  never committed, restored byte-for-byte — `AssertionError: assert
  ['interview:0006_answer_status_keeps_its_option.py marks initial and depends
  on its own app'] == []`, `tests/test_migrations.py:210`. Green:
  `test_an_explicit_initial_is_true_only_where_no_dependency_names_its_own_app`,
  1 passed. The last review's low 4 widened the read (`5f27a7a3`, section 12).
- L6 and L7 (`9aa4333f`) — the pointers: the replan item is pointed at its
  record — ADR-0040 item 17, not 16 — in section 8 above, and named in the
  Integrate column of PR-14 in `docs/dependencies.md`, where the row said none
  (the clause "a replan whose replacement starts no funnel is not paid for").
  Verified on this head.
- M1 (records) — the round the fourth review saw was NINE commits on
  `40b84a9`: `a920d3c`, `8ef8793`, `ee0bef1`, `eef570f`, `ca87a27`, `c7c6527`,
  `64ecb70`, `af52c129` (the records) and `be6c189` — the ninth, the imports
  of `tests/test_interview_session.py` in the shape ruff keeps, written after
  the records (verified from `git -C lanes/B3 log`). Section 8 records the
  battery: 257 passed on the tree of that round (252 before it); the session
  file's seventeen tests re-ran with the file on the final heads — section 9's
  259 and the proof below.

The commits of this round: `3a36943b` — the records of the final move;
`55fb5cd0` — the records name the base the lane merges from; then, of the last
review, `5f27a7a3` and the records commit that follows it (section 12). The
rulings themselves were built by the lows round (`ea4151b` … `9aa4333`) and
stand unchanged on the moved head: step 0's check produced nothing to commit.

THE LIVE TRUTH: the interview session makes no model call — everything here is
offline, against the plans the tests write; nothing of PR-11 needs a live
gate.

The proof, one command line, on the head before this section — the eight files
of PR-11 plus the shared ones (`tests/test_l3_architecture.py`,
`tests/test_architecture.py`, `tests/test_contracts.py`,
`tests/test_core_refs.py`, `tests/test_migrations.py`, `tests/test_l3_job.py`):

```
bash lanes/t2.sh B3 tests/test_interview_budget.py tests/test_interview_contract.py \
  tests/test_interview_effects.py tests/test_interview_kit.py \
  tests/test_interview_records.py tests/test_interview_session.py \
  tests/test_interview_stop.py tests/test_interview_transitions.py \
  tests/test_l3_architecture.py tests/test_architecture.py tests/test_contracts.py \
  tests/test_core_refs.py tests/test_migrations.py tests/test_l3_job.py -q
567 passed in 314.16s (0:05:14)                           exit 0
```

The five static commands of rule 10 ran once on the same head, each exit 0:
`ruff check .` — all checks passed; `ruff format --check .` — 305 files already
formatted; `makemigrations --check --dry-run` — no changes detected; the two
engineering-kit checks — OK / PASS. Full suite: not run locally, for CI.

## 12. The last review (2026-12-10)

An independent review of the head `55fb5cd0` (read only, nothing executed; its
verdict and the Lead's rulings are in `pr-11-review-v5.md` on the development
machine): MERGE — nothing high, nothing medium. Every ruling of v4 was closed
with the lines the reviewer read, the three hand-resolved files of the moves
are what they must be, and the records were true to the head in every claim
the reviewer could check.

- Low 4, a test tightened (`5f27a7a3`): the guard of `initial` reads the mark
  as the executor does — everything but `None` and `False` marks a migration.
  Under a scratch mutation `initial = 1` in
  `travelbook/interview/migrations/0006_answer_status_keeps_its_option.py`
  (never committed, restored byte-for-byte: `git -C lanes/B3 status` named the
  test file alone) the old read PASSED the test — the gap — and the new one is
  red: `Left contains one more item:
  'interview:0006_answer_status_keeps_its_option.py marks initial and depends
  on its own app'`, `tests/test_migrations.py:212`. Green: the file, 6 passed.
- Lows 1–3, records: the row of PR-11 in `PROGRESS.md` and section 11 above
  name the heads of the move; "red first" stands for L1 and the L8 pin alone;
  the stale pointers the move left (`f896a14`, evidence section 10, ADR-0040's
  item 19) are trued. Found on the way: two PR-10 rows of the "Pending" table
  that PR-10's own lane had dropped and the merges into this lane kept —
  removed; the PR-10 rows of the lane are main's.
- Low 5, ruled a known low (ADR-0040 item 19; no code): a stop and a resume
  carry no order between them.

The proof on the final code `5f27a7a3` — the command of section 11:

```
567 passed in 275.62s (0:04:35)                           exit 0
```

CI on `55fb5cd0`: run 48573511748, six checks green — 2 918 passed, 4 skipped
in one process (the full suite; the branch's workflow is main's). The head that
merges is run again before the squash.
