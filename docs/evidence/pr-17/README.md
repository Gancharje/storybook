# PR-17 evidence

Commands run on the development machine (Windows x64) against the lane's own
PostgreSQL database (`lane_c`), on 2026-12-08. Nothing here contains secrets,
server addresses or personal paths. No live model call was made: the completer
of the gateway is a stand-in under `tests/`, and every text in the fixtures is
synthetic.

## 1. State of the branch

Sections 1–10 were written on the lane's own history, before the
integration: the commit hashes they name belong to that dropped history,
and none of them is an ancestor of this head — the same changes stand on it
under the hashes of the cherry-pick (section 11). `tb/pr-17-literary-writing`
is stacked on PR-16's final head `d5e0acb`, which itself stands on `main` at
`df872d1`: the jobs app and the gateway of PR-04..07 are real on it. PR-17
as written is commit `94bbe19` (of the old history); this
fix round, after the independent review v1 (6 medium, 9 low), is thirteen
commits, in the order of the review's rulings:

```
aa9f417  the handler checks the trip before the first paid call (M2)
9ba2e17  evidence fails closed; a citable ref is sent with its record (M1)
b53a62f  every wanted unit proves its input before the first paid call (M3)
92c8f07  a quote that can cite no answer with an original is refused (L5)
7b663f0  a cap on the units one writing job writes (M4)
8969590  a stated tolerance on the word bands; one reader of the bands (M5+L9)
222a841  format characters are refused where control characters are (L4)
58d9fb1  a passage in quotes is the words of a cited answer, exact_quote or not
b720e31  a verified quote keeps its place in the original (L7)
bb907ec  a block fills a text spec of its own unit; the service is the guard (L1)
da6a20b  a replayed call never returns a superseded manuscript (L2)
8731358  a protected source no wanted unit can cite fails the job before the first call (L3)
998befd  the manuscript has a version: the unit writes stored for the plan (L8)
```

The records (ADR-0046, this file, PROGRESS, dependencies) follow in one more
commit. The items of the review named "Integration items for the rebase onto
main" are not part of this round, by the brief.

## 2. Targeted tests (final state of the branch)

```
python -m pytest tests/test_editorial_write.py tests/test_editorial_write_input.py \
  tests/test_editorial_written.py tests/test_manuscript_preview.py \
  tests/test_surface.py tests/test_architecture.py tests/test_migrations.py
250 passed                                            exit 0

python -m pytest tests/test_editorial_plan.py tests/test_editorial_input.py \
  tests/test_contracts.py tests/test_web_pages.py tests/test_api_trips.py
303 passed, 1 skipped                                 exit 0

python -m pytest tests/test_editorial_write.py tests/test_editorial_write_input.py \
  tests/test_editorial_written.py tests/test_manuscript_preview.py
79 passed                                             exit 0
```

Before the round, the same four PR-17 files (write, write_input, written,
preview) ran 174 tests; after the round they run 190, plus the new cases
scattered over the plan, knowledge and preview files. The full suite ran once,
under the shared lock of the machine (one full suite at a time):

```
python -m pytest -q -p no:cacheprovider
1202 passed, 10 skipped, 184 subtests passed in 762.60s   exit 0

python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
186 files already formatted                           exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py
OK                                                    exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

## 3. Configuration and migration

- New setting `WRITE_UNITS_PER_JOB` (environment, default 40), validated as a
  positive integer with the neighbouring limits (`core.config`), named in
  `.env.example` and read in `travelbook/settings/base.py`.
- `editorial/migrations/0002_manuscript.py` was changed in place (it is not on
  `main`): `quote_start`/`quote_end` on the manuscript block, with the
  constraint that an exact quote carries its place and it runs forwards, and
  that a block that is no exact quote carries none. No migration numbered
  0003 was added — PR-18 owns that number downstream. The lane's database is
  rebuilt from zero after the restack: PR-16's round edited `0001` in place
  on its side, and the tests create the database through the migrations on
  every run. `makemigrations --check` passes.

## 4. What the tests show

- Nothing is paid for a job that cannot succeed: a deleted or moved trip, a
  plan over the unit cap, a unit that makes no input (even late in the book),
  and a protected source no wanted unit may cite all fail with
  `completer.asked == []`.
- A citable source is never sent as nothing: the answers of the trip's
  context are looked up where they live, a reference without a record refuses
  the unit, and `may_cite` always travels with the record and the original.
- The word bands are approximate: the boundary tests sit at low − t and
  high + t and one word beyond each; the handoff's own eight-word story
  passes under the lane's band without the test rewriting the band.
- Every quoted passage is the words of a cited answer, `exact_quote` or not;
  a verified exact quote stores its place in the original, and the stored
  rows are enough to compare the two again.
- A replayed call of a superseded write is answered 409; the write in force
  stays the later one. The number of the write in force is the version of
  the text of the unit, and the preview API and the page state it.
- What the records of a trip and the texts of components cannot keep as it
  was typed is refused twice, in the same words: a lone surrogate, a control
  character, and the bidirectional controls. Every other format character is
  kept as it was typed — the zero-width joiner of a family emoji, the
  zero-width space, the soft hyphen — and the comparison of a quote drops
  the format characters from both sides, while the word count reads the
  zero-width marks U+200B–U+200D as separators.

## 5. Decisions recorded, and what is left open

ADR-0046 records the choices: the checks before the first paid call, and
again before every unit; evidence fail-closed; the tolerance of the bands
(re-validated with PR-23); the rule of quoted passages, the offsets of an
exact quote, and the one reader of the quotation marks; the unit tie refused
by the service — on the paths of today by the validator — and by nothing in
the database of this PR (the trigger is PR-16's to add, queued); the 409 of a
replayed superseded call and of a replay for a moved input; the protected
pre-check and the `missing_protected` dead end (the bounded rewrite of
spec/03:25 is not done); "one writer, written once" by the services and the
ORM guard, with no trigger on the manuscript rows and the plan rows with one
(ADR-0045); the version of the text of a unit is the number of its write in
force; the one reader of the capacity bands.

## 6. Not done here

No live call, no independent review yet (one is asked before the merge, per
the workflow), no rebase onto `main` — the integration items of the review
are for the rebase. The reviewer's test commands both pass on the final tree;
their counts are in section 2.

## 7. Second fix round (after the independent review v2: 1 medium, 5 low, 10 notes)

Seven rulings (X1–X7), one commit each, on top of the first round:

```
799fc92  one reader of the quotation marks, shared with the review (X1)
11b3c11  a band never admits fewer than one word (X2)
098e69d  the version of the text is carried by the write, and no plan row is ever updated (X3)
c62c041  the trip and the plan in force are checked again before every unit is paid (X4)
d778dfa  the guard of the unit tie says what refuses, and where (X5)
4b49ac9  a long quoted passage is named by its first sixty characters (X6)
91e0419  a drifted replay is a conflict; a verified quote runs forwards in its original (X7)
```

The records follow in one more commit; they speak of the head at the end.

What changed, in short:

- X1: one `quoted_runs` helper now lives in `travelbook/contracts/quotes.py`
  (this PR writes it; the review of L5 imports it at the rebase with one
  shared test table). Five mark pairs — «…», „…“, “…”, ‘…’, straight "…" —; a
  straight-quoted passage may cross a line break; a run of one word counts
  when it has a letter; an unclosed mark takes the rest of the block. Before
  it, the writer saw only «…», „…“ and straight "…", and an English “…”
  passage was stored unchecked.
- X2: the tolerance of a band never admits fewer than one word (a non-empty
  text without a word is refused).
- X3: `text_version` moved from the plan row to the manuscript row — the
  write carries the version of the text it supersedes plus one, 1 for the
  first write; no plan row is ever updated (`_WrittenOnce.update` refuses
  everything again). The lane's migration `0002` was changed in place: the
  column is on the manuscript table, nullable, with no version invented for
  stored rows. The preview states the version per unit; the page shows it in
  the heading of each unit.
- X4: the revision in force and the plan in force are checked again before
  every unit is paid, not once for the job. The handler's protected
  pre-check stays; its comment says what it is: the plan's own check,
  repeated on the snapshot of this job.
- X5: the ADR says the truth about the cross-unit block: refused by the
  service (on the paths of today by the validator, `unknown_spec`), not by
  the database in this PR; the trigger is PR-16's to add, queued.
- X6: a quote refusal names the passage by its first sixty characters.
- X7: a replayed call for a moved input answers 409 `conflict`
  (`DRIFTED_CALL`), which the runner classes as final — before, it raised
  `ValueError`. An exact quote's stored place runs forwards
  (`end > start`), and a block that is no exact quote carries no place: one
  database constraint says both. The two fixtures now say the same of the
  short band of a story: both `sparse_snapshot.json` and `rich_snapshot.json`
  hold `[8, 40]` — the numbers are the lane's invention, and the low end was
  moved from 20 to 8 by the first round so that the handoff's own example
  story, eight words, passes without a test rewriting the band; the high end
  was brought from 80 to 40 in this round so that both fixtures agree.

Commands of the round (one pytest process at a time), all exit 0:

```
python -m pytest tests/test_editorial_write.py tests/test_editorial_write_input.py \
  tests/test_editorial_written.py tests/test_manuscript_preview.py \
  tests/test_surface.py tests/test_architecture.py tests/test_migrations.py
255 passed

python -m pytest tests/test_editorial_plan.py tests/test_editorial_input.py \
  tests/test_contracts.py tests/test_web_pages.py tests/test_api_trips.py
303 passed, 1 skipped

python -m ruff check .
python -m ruff format --check .
python manage.py makemigrations --check --dry-run
python -I tools/test_check_engineering_kit.py
python -I tools/check_engineering_kit.py .
```

full suite: not run locally, for CI. (A full suite started through the
wrapper before the rule of 22:10 waited out the shared lock, ran and
completed with pytest exit 0; no further full suite was run, and none is
claimed.) The merge gate is the CI run on the pushed head.

## 8. The restack round (after the independent review v4: 0 high, 0 medium,
4 low, 5 notes — merge after the restack)

PR-16's fix round (`441dbed`) is merged with `--no-ff` (merge commit
`2686203`; conflicts resolved by hand in `PROGRESS.md` and
`docs/decisions.md`, both sides kept: PR-16's row and ADR-0045, PR-17's row
and ADR-0046). Rulings R1–R7, one commit each:

```
587e42f  the write is aligned with PR-16: stamped snapshots, plan read
         before the revision, pure check outside the transaction (R1)
638ae6d  the number of the write is the version of the text; the counter
         column goes (R2)
c2042b8  one predicate for the plan in force, at the loop and at the store (R3)
290fe22  the handlers refuse to run inside a transaction (R4)
8340535  the shared unstorable/named; the comparison drops the invisible
         marks; the evidence (R5, R6, R7)
```

In short: the write snapshot is stamped as the plan's is, and the store
refuses a view stamped for another trip or revision; `apply_write` checks
the pure writing before its transaction and reads the plan in force before
the revision, whose row is locked; the version of the text of a unit is the
number of its write in force (the counter column is gone, the migration
changed in place, the database rebuilt from zero); one predicate
(`services.plan_in_force`) decides "the plan in force is still this plan"
at the loop and at the store; both handlers refuse to run inside a
transaction; what a text can keep as it was typed is one shared rule
(`contracts.checks.unstorable`/`named`) said twice in the same words, the
quote comparison drops every format character from both sides, and the word
count reads U+200B–U+200D as separators. The lane's handler tests run with
`transaction=True`, as the handlers refuse the per-test transaction of the
other tests.

Commands of the round, all exit 0, the first on the database rebuilt from
zero (`--create-db`):

```
python -m pytest tests/test_editorial_write.py tests/test_editorial_write_input.py \
  tests/test_editorial_written.py tests/test_manuscript_preview.py \
  tests/test_surface.py tests/test_architecture.py tests/test_migrations.py
267 passed

python -m pytest tests/test_editorial_plan.py tests/test_editorial_input.py \
  tests/test_contracts.py tests/test_web_pages.py tests/test_api_trips.py
346 passed, 1 skipped

python -m pytest tests/test_editorial_apply.py tests/test_knowledge.py
128 passed
python -m pytest tests/test_web_pages.py
39 passed, 1 skipped

python -m ruff check .
python -m ruff format --check .
python manage.py makemigrations --check --dry-run
python -I tools/test_check_engineering_kit.py
python -I tools/check_engineering_kit.py .
```

full suite: not run locally, for CI.

## 9. The small round after the restack (review v5: rulings R8–R10)

```
db3cd63  the writer's prompt carries the sentence about quotation marks, as
         the next version (R8)
18fc022  PR-16's third and fourth rounds merged in (R9: `8a90014`, `--no-ff`)
04e8203  the merged handler tests run outside a transaction, and the store's
         words stand (R9 follow-up)
```

- R8: one helper for the quoted runs (`contracts.quotes.quoted_runs`) and
  one threshold — a run of one word that has a letter is a quotation, a run
  without a letter (a number, a date) is not. A format character inside a
  run neither hides it nor splits it: `normalize` drops every `Cf` character
  from both sides of the comparison. The refusal says what the prompt says:
  a title, a name or a sign is written without quotation marks. The
  sentence is carried by the NEXT VERSION of the writer's prompt
  (`prompts/next/l5_write.v2.md`, read by `loader.prompt_next`); the copied
  prompt of the handoff is never edited, and the hash the baseline holds for
  it stays. The recorded prompt version hashes the copied text and the next
  version together, so a manuscript names exactly what it was written under.
- R9: PR-16's third and fourth rounds (`c95bf25`, then its head `8a90014`)
  merged with `--no-ff`; the record conflicts keep both sides; the shared
  rule of `contracts.checks` is one copy (both lanes had added the same
  text); the store's wording of the refusal ("which cannot be kept as it was
  typed") stands, and the three handler tests of PR-16's fourth round run
  with `transaction=True`, as the handlers refuse the per-test transaction
  of the others. Recorded, not this lane's work: PR-16's lane takes the
  `transaction=True` marks and the `plan_handler` error; `Manuscript.number`
  is the version of a unit's text, and PR-18 keys on `Manuscript.id` of the
  write in force.
- R10: this file and `PROGRESS.md` name the heads and the rounds, and the
  version of a unit's text is called by its name: the number of the write.

The merge fallout, aligned in three follow-up commits of the old history
(`660a444`, `04e8203`, then `8996d49`: the `Book` fixture and the deleted
trip's read — hashes of the dropped history, section 1): their changes stand
on this head under `a62ca7f` (the shared rule of the texts restored),
`0d4d22f` (the merged handler tests on the runner's terms) and `ed4ee31`
(the deleted trip's read), and the `Book` fixture is the one of the
rewritten world of the tests (section 11):
`checks.py` keeps ONE copy of the shared `unstorable`/`named` (both lanes
had added the same text); the store's wording of the refusal ("which cannot
be kept as it was typed") stands and the tests say it; the handler tests of
PR-16's fourth round run `transaction=True` here, as the handlers refuse the
per-test transaction of the others; the `Book` fixture now makes the objects
and observations a snapshot names (PR-16's merged snapshot refuses a
snapshot of the wrong trip — a name without a record — instead of leaving it
out); and a deleted trip's read of the plan in force answers None, so the
writing handler reads the trip in force first, as the plan handler reads it,
and refuses a deleted trip with 409 `conflict` before the first paid call —
the small round's 422 answer was corrected in the lows round (section 10,
R12).

Commands of the round, all exit 0 (one pytest process at a time). The pytest
line ran on the final tree of the lows round (section 10), whose code is
this round's code; the counts are of that run, through `lanes/t.sh C`:

```
python -m pytest tests/test_editorial_write.py tests/test_editorial_write_input.py \
  tests/test_editorial_written.py tests/test_manuscript_preview.py \
  tests/test_contracts.py tests/test_editorial_apply.py tests/test_knowledge.py \
  tests/test_editorial_plan.py tests/test_editorial_input.py tests/test_surface.py \
  tests/test_architecture.py tests/test_migrations.py tests/test_web_pages.py
# -> 722 passed, 1 skipped in 222.46 s (exit 0)

python -m ruff check .
python -m ruff format --check .
python manage.py makemigrations --check --dry-run
python -I tools/test_check_engineering_kit.py
python -I tools/check_engineering_kit.py .
```

full suite: not run locally, for CI.

## 10. The lows round (after the independent review v6: MERGE — 4 lows, 6 notes)

The rulings R11–R16 of the review (`pr-17-review-v6.md`), one commit per
group, the records last. The tree the review read stood clean at `06c177b`,
the small round's R13 commit; that commit had left one test red (the
recorded version of a write was compared with a hash that did not include
the separator) and ADR-0046 without the mechanism — both completed first.

- R13, completed (`6b2f48a`): the hash a stored write is compared with is
  taken over the copied file, the neutral separator and the next version
  together; ADR-0046 item 12 records the versions baseline, the separator in
  the hashed identity, the consequence for the reuse rule (a unit written
  under another version counts as another prompt: a redelivered job pays
  again — none exists before release), and that a next version is a new file
  and one baseline line, never an edit and never code. The next version's
  text and its hash line stand as `06c177b` wrote them (the text first, the
  hash after, once); nothing of either is edited in this round.
- R11 (`dcbe500`): the two tests of the loop check wrap
  `write_handlers.write_unit` and move the trip, and replace the plan, once
  the FIRST unit of a delivery is stored; they assert one call of the model,
  409, and `ONE_UNIT` stored. Seen red: with the loop check of
  `write_handlers.py` deleted (the trip in force and the plan in force
  before the next unit), both fail — the second unit was asked (2 failed,
  exit 1); restored, both pass.
- R12 (`cb07d56`): the writing handler reads the trip in force before the
  plan, as `plan_handler` does; a deleted trip is 409 `conflict` ("The trip
  was deleted."), nothing asked, nothing stored
  (`test_the_handler_refuses_a_trip_that_was_deleted_before_the_model_is_asked`).
- R16 (`39cba84`): the store drops the plan read it did not use; the
  preview's view pairs the instance's revision with that revision's plan;
  the dead `Snapshot` re-wrap in the handler is gone; an unstamped write
  snapshot is refused (`UNSTAMPED_MESSAGE`), as the plan's store refuses
  one, and a snapshot stamped for another trip is refused when it is read,
  by its owners
  (`test_a_write_whose_snapshot_is_stamped_for_another_trip_or_names_nothing_is_refused`,
  `test_a_write_for_what_is_no_record_of_any_trip_is_refused`, and the
  stamped sources of the store tests).
- R15 (`f9b4bcb`): the rule's home exports the whole sentence
  (`contracts.checks.unstorable_message`), and the three places import it —
  the writing's validator, the catalog's `text_problems` and the knowledge
  `_text`. The claim "in the same words" is true now
  (`test_a_text_with_a_character_that_cannot_be_stored_is_refused`,
  `test_the_catalog_refuses_the_same_characters_in_a_stored_text`).
- R14 (the records commit): ADR-0046's two stale passages corrected (the
  marks rule is carried by the next version; only the tolerance stays open
  with PR-23), this section, the counts of section 9, the docstring of the
  system-message test (the host writes the separator, not an instruction),
  `quotes.py`'s three intentional equalities, and `PROGRESS.md`.

Commands of the round, through `lanes/t.sh C`, one pytest process at a time,
all exit 0: the thirteen files of section 9 — 722 passed, 1 skipped in
222.46 s; the eight files of the round — 488 passed in 190.89 s;
`ruff check .`, `ruff format --check .` and `makemigrations --check
--dry-run` — each exit 0. full suite: not run locally, for CI.

## 11. The integration round (the lane onto PR-16's head)

The lane was moved onto the final state of PR-16. The new base is `d5e0acb`
(the head of PR-16's lane: the real job runner with the lease and the
checkpoint — `jobs.services.lease_is_ours`, `jobs.services.checkpoint` —,
the registered plan handler, the gateway's guard, standing on `main` at
`df872d1`). The last foreign commit of the lane's old history was `8a90014`;
the forty own `PR-17:` commits after it were cherry-picked onto the base in
their order, one at a time, with the records union driver
(`core.attributesFile=W/zcode-env/union-attributes.txt` for every pick).
The two merge commits of the old lane — `2686203` and `18fc022`, the heads
of PR-16's earlier rounds merged in — were dropped: each brought PR-16 only,
and the new base is PR-16 final. Every kept commit was applied once; none
was skipped. `git merge-base --is-ancestor d5e0acb HEAD` exits 0, and
`git log --oneline d5e0acb..HEAD` names `PR-17:` subjects only. A local
safety branch `tb/backup-pr-17-pre-c16` holds the old head; it goes when
the round ends. One repair commit of the round (`a62ca7f`) restores the
shared rule of the texts that a dedup commit of the old lane took away with
the base's own copy: on this base the rule stands once, at the top of
`contracts/checks.py`, where PR-16 put it.

Conflicts, resolved by hand — the base's code wins wherever the file
belongs to a PR below, and PR-17's own edit is re-applied on it:

| File | The base had | PR-17's commits wanted | Kept |
|---|---|---|---|
| `travelbook/api/urls.py`, `tests/test_surface.py` | the routes of PR-04/PR-05 (`jobs`, the assets) and their rows of `THE_TABLE` | the manuscript routes and rows added | both: the base's routes stand, the manuscript's are appended |
| `travelbook/core/config.py` | the positive caps of PR-05's jobs | `WRITE_UNITS_PER_JOB` in `_POSITIVE_CAPS` | both, the new cap after the jobs' |
| `travelbook/catalog/services.py` | the shared `unstorable`/`named`, the base's words | (rounds) an inline refusal of the format characters, then the shared rule with other words, then `unstorable_message` | the base's home; the final wording said through `unstorable_message` |
| `travelbook/contracts/checks.py` | the shared rule at the top | the rule appended, then "one copy" of it again | one copy, the base's own position; `unstorable_message` from the last pick |
| `travelbook/editorial/handlers.py` | the plan handler as PR-16 final left it — no transaction guard of its own | the plan handler's transaction guard, and its test in `tests/test_editorial_apply.py` | the guard stood over the base's handler for the integration round; the fix round (section 12) gave the file back to the base's bytes — the guard was PR-16's to carry |
| `travelbook/editorial/models.py` | `job_id` on the plan (PR-16 final) | `text_version` on the plan, then on the write, then the column gone | the base's `job_id` stands; PR-17's last state equals the base |
| `PROGRESS.md`, `docs/decisions.md` | PR-16's current records (ADR-0045 with its item 12, the catch-up) | the old lane's rows and bullets, a copy of ADR-0045 | the base's sections stand; PR-17's own records (ADR-0046 and its amendments, this file) are applied on them |

The migration `editorial/0002_manuscript` stands after the base's leaf
(`editorial/0001_initial`), depending on `("catalog", "0001_initial")` and
`("editorial", "0001_initial")` — nothing to renumber.

The items of the round:

- The fence of a paid job, as the plan handler takes it, holds for the
  writing now (`manuscript.write_unit`): the lease is ours before the call
  and before the write, the gateway runs it again before every attempt
  (`still_held=jobs.lease_is_ours`), and what a call gave is kept with the
  job (`jobs.checkpoint`, under `unit_answer:<unit ref>` with the input
  hash) before anything is written — a worker that dies between the call
  and the write never pays twice; a redelivery asks once. `job` is
  required: a paid write is a job of the runner. The runner's semantics
  serve the handler unchanged, and are tested through `tasks.run` (the
  runner's own entry): a 422 fails once and is not asked again, a 409 ends
  the job STALE, a refusal of the guard pauses it and is no failure of the
  unit. Seen red first: without the fence, the five new tests ran 3 passed,
  2 failed (exit 1) — the crash-and-retry test asked the model for the
  first unit a second time, and no checkpoint was kept with the job.
- The tests of the lane take the base as it stands. The queue of a test
  process is eager on this base (`JOBS_EAGER=True`): the handler tests that
  claim a job take the `broker` fixture, as the base's own do (thirteen
  tests of `test_editorial_apply.py`). The stand-in job of the writing
  tests is a real row of the jobs app — running, leased by the test —
  because the fence holds against the row (`stand_in_job` of
  `test_editorial_written.py`; two tests stand a job up twice, so the
  stand-in operation name is one of a kind). The world of the tests
  answers the requests of a snapshot on this base through its installed
  resolvers, and the manual registration of a request resolver is gone.
- The review lists applied on this base: the write handler stamps the
  snapshot and the store refuses one unstamped or stamped for another trip
  or revision; `current_plan` is read outside transactions; the manifest
  mode is read from `input_mode`, never from `compaction`; a band offered
  without a word range is refused through one reader
  (`snapshot.band_range`); `trips.services.revision_in_force` is read
  before the plan and before every unit is paid. Left to the rounds that
  own them: the registration and the enqueueing of `l5_write` (PR-18's
  flow, kept for PR-18 by the reviews v4 and v6), the token bound of the
  gateway (PR-07), the snapshot builder and its structural keys (PR-15),
  the ten points of the consistency list for PR-18 (reviews v2 and v6).

Commands of the round, through `lanes/t.sh C`, one pytest process at a
time, on the final tree: the eight files the round touches
(`test_editorial_written`, `test_editorial_apply`, `test_contracts`,
`test_editorial_write`, `test_editorial_write_input`,
`test_manuscript_preview`, `test_surface`, `test_migrations`) → 447 passed,
exit 0 (125.27 s). `ruff check .` → exit 0; `ruff format --check .`
(251 files) → exit 0; `makemigrations --check --dry-run` → no changes,
exit 0; `tools/test_check_engineering_kit.py` and
`tools/check_engineering_kit.py .` → PASS. PR-16's and PR-07's own test
files are byte-identical to the base (`git diff d5e0acb HEAD` over
`test_editorial_input`, `test_editorial_plan`, `test_core_refs`,
`test_architecture`, `test_editorial_jobs`, `test_jobs_worker`,
`test_jobs_services`, `test_settings`, `test_budget_guard`,
`test_budget_commands`, `test_gateway_config` is empty); they were not run
here -- CI is their proof, and CI's first run on the integration head
(`809f259`) was red in `test_editorial_jobs` at the plan handler's guard,
which was this lane's to carry: the guard went back to PR-16's lane in the
fix round (section 12), and `travelbook/editorial/handlers.py` is
byte-identical to the base again, while `test_editorial_apply.py` stands
against it by the `transaction=True` marks of section 9 and one test fewer
(the guard's). full suite: not run locally, for CI.

## 12. The fix round after the integration (review v7: the two CI failures
of the integration head, two mediums, lows)

CI on the integration head `809f259` (run 48404200543) was red with two
failures of `tests/test_editorial_jobs.py` — the plan handler's transaction
guard raising inside the tests' own transaction — and the independent
review (`pr-17-review-v7.md`) read two mediums (F1, F2) and lows off the
head. Rulings F1–F8, one commit each, the records last. Only the tests the
round writes or changes ran here, each red once and green once, through
`lanes/t2.sh C` (the rule of 2026-12-10 00:40); everything else is CI's.

- F1 (`858f3a5`): `travelbook/editorial/handlers.py` went back to the
  bytes of `d5e0acb` (verified against lane C16's copy of the base); the
  plan handler's guard test in `tests/test_editorial_apply.py` is dropped
  with the guard it tested, and the helper that test alone used with it;
  the writing handler's guard (`write_handlers.py`) and its test stay. The
  red was CI's own: the two failures of run 48404200543
  (`assert Status.FAILED == Status.PAUSED`, `assert 0 == 1`). The
  "byte-identical / not run here" sentence of section 11 says what is true
  now.
- F6 (`677daba`): `still_held` holds only when the lease is ours AND the
  revision in force is the one the write was made for — the read the
  handler makes before every unit; the repair after a move of the trip is
  not paid. Seen red first through the new `Fenced` stand-in, which runs
  `still_held` before every attempt of the call as the gateway's interface
  promises (the plain stand-in never ran it): the trip moved between the
  refused attempt and the repair, and the repair ran —
  `assert inner.attempted == [ref]` failed with two attempts (exit 1);
  green after, 1 passed.
- F4, F5 (`17be516`): the checkpoint keeps the version of the prompt
  beside the input hash, and a kept answer of another input, or under
  another version, is not kept — the unit is asked again from the input it
  has now (the 422 that dead-ended every retry is gone). Seen red first,
  both in one run (2 failed, exit 1): the retry applied the kept answer of
  the moved input and ended 422 again
  (`assert tasks.run(str(job.pk)) == Status.SUCCEEDED`), and the moved
  version did not ask the unit again. The version test's red was then
  re-seen clean — its stand-in version was first given a value the store's
  constraint refuses (a version is two SHA-256 hashes joined by a plus),
  which failed it under the fix as well; with the value shaped, the fix
  reverted for one run only, the failing line is the asked list
  (`assert [prompt.selector for prompt in inner.asked] == [...two asks...]`);
  the fix restored byte-for-byte, and both passed, 1 passed each.
- F3 (`125c999`): the three lease tests — a cancel between units leaves
  the second unit unasked; a cancel before the repair, through
  `still_held`, leaves the repair unpaid; a lease lost between the
  checkpoint and the write stores nothing. Seen red under the mutation the
  ruling names (the three `lease_is_ours` calls of `write_unit` and the
  `still_held` argument deleted: 3 failed, exit 1 — the second unit asked,
  the repair paid, one unit stored over the cancel), then
  `travelbook/editorial/manuscript.py` restored byte-for-byte from HEAD
  (`git checkout HEAD --`, git's own command), and 3 passed.
- F7, F8 (`1528794`): the store's unre-checked lease said in ADR-0046 item
  13; the stale records trued — the hashes of sections 1–10 named as the
  dropped history's (section 1), the base named (`d5e0acb`, standing on
  `main` at `df872d1`: the jobs app and the gateway are real on it),
  `8996d49`'s changes under their new hashes (`a62ca7f`, `0d4d22f`,
  `ed4ee31`), the conflict table's `handlers.py` row, the runner-real
  docstrings of `test_editorial_written.py` and `write_handlers.py`
  (nothing registers `l5_write`: PR-18's item), the counts of the lanes
  line and ADR-0046 named in `PROGRESS.md`.

The records commit of the round amends ADR-0046 (items 11
and 13), adds this section, and amends the PR-17 row of `PROGRESS.md`.
Commands: the red/green runs named above (exit 1 red, exit 0 green); the
round's checks ran once at the end — `ruff check .`, `ruff format --check
.`, `makemigrations --check --dry-run` and the two engineering-kit
commands, exit 0 (the counts in `PROGRESS.md`). `tests/test_editorial_jobs.py`
is untouched here — CI is its proof. full suite: not run locally, for CI.
