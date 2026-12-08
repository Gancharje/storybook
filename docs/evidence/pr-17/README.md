# PR-17 evidence

Commands run on the development machine (Windows x64) against the lane's own
PostgreSQL database (`lane_c`), on 2026-12-08. Nothing here contains secrets,
server addresses or personal paths. No live model call was made: the completer
of the gateway is a stand-in under `tests/`, and every text in the fixtures is
synthetic.

## 1. State of the branch

`tb/pr-17-literary-writing`, stacked on the PR-16 branch (an older `main`: no
jobs app, no gateway on it yet). PR-17 as written is commit `94bbe19`; this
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
  `main`): `quote_start`/`quote_end` on the manuscript block with their two
  check constraints, and `text_version` on the plan with its check. No
  migration numbered 0003 was added — PR-18 owns that number downstream.
  `makemigrations --check` passes; the test database is created through the
  changed migration on every run.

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
  stays the later one. The text version of the plan counts the unit writes
  stored for it, one more after each write, and the preview API and the page
  state it.
- Format characters (zero width, bidi, the soft hyphen) are refused where
  control characters are, in the writing's validator and in the catalog's
  `text_problems`.

## 5. Decisions recorded, and what is left open

ADR-0046 records the choices: the checks before the first paid call; evidence
fail-closed; the tolerance of the bands (re-validated with PR-23); the rule of
quoted passages and the offsets of an exact quote; the service guard of the
unit tie (no database constraint is possible without remaking the plan's
models); the 409 of a replayed superseded call; the protected pre-check and
the `missing_protected` dead end (the bounded rewrite of spec/03:25 is not
done); "one writer, written once" by the services and the ORM guard, with no
trigger on the manuscript rows; the definition of `text_version`; the one
reader of the capacity bands.

## 6. Not done here

No live call, no independent review yet (one is asked before the merge, per
the workflow), no rebase onto `main` — the integration items of the review
are for the rebase. The reviewer's test commands both pass on the final tree;
their counts are in section 2.
