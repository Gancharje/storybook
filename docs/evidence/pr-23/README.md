# PR-23 evidence

Commands run on the development machine (Windows x64, Git Bash) on
2026-12-08 against the branch `tb/pr-23-template-library`. Nothing here
contains secrets, server addresses or personal paths. The pinned fonts were
at `TRAVELBOOK_FONT_ROOT`; the handoff folder was named by
`TRAVELBOOK_HANDOFF_DIR` for the runs made before the reference was copied
into the repository, and is no longer needed by any test.

## 1. Environment

No dependency changed. One new file is imported byte for byte from the
handoff: `contracts/templates.json` as `tests/fixtures/handoff/templates.json`
(PR-23), registered in `tests/handoff.py` and compared against
`docs/handoff-baseline.sha256` by `tests/test_contracts.py`. One new schema
beside the documents: `styles.schema.json`, authored here, not copied.

## 2. Targeted tests (final state of the branch)

```
python -m pytest tests/test_templates_library.py tests/test_templates_capacity.py tests/test_architecture.py
185 passed in 3.55s                                   exit 0
python -m pytest tests/test_templates_library.py tests/test_templates_capacity.py tests/test_architecture.py tests/test_contracts.py
307 passed in 3.48s                                   exit 0
python -m ruff check .
All checks passed!                                    exit 0
python -m ruff format --check .
177 files already formatted                           exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                 exit 0
```

The review baseline of the branch was 155 passed for the first three files;
the second review's fixes added 30 tests there and 12 in the contracts suite.
The full suite, the image job and the security jobs run in CI on the pull
request; the run on the final commit and its result go to `PROGRESS.md` at
the merge.

## 3. What the tests show

- The ten documents load and equal the copied reference of the handoff
  always, CI included: geometry, the style and the mode of every slot, and
  the accepted pairs; the six migrations of `MIGRATION_NOTES.md` and the one
  added slot (`scene_label` of S03) stand in explicit tables, and
  `GOLDEN_PAIRS` / `GOLDEN_BINDINGS` pin every pair and the target of every
  binding. No test skips.
- Declared variants replace `default` entirely: `variant_ids()` names them
  and `variant_slots("default")` raises; a template without variants keeps
  the one implicit all-slots choice.
- Every refusal code the module docstring names has its own test -- the
  claim checks itself (`fit_missing` and `dpi_missing` had none).
- A document without `description`, a style table with a string entry, an
  entry without a file and an entry with a non-numeric size are refused with
  their codes instead of crashing the validator; the style table is pinned
  by its own JSON schema and built from well-formed entries only.
- The label of the generated scene is a slot of S03 with both languages; a
  label without one language is a `schema_violation`; the geometry passes
  the overlap rules through the scene's permit.
- The estimate takes the language into account: 279 characters of Latin and
  239 of Cyrillic for the pinned test slot, both advances taken from the
  suite's own boundary; a Cyrillic text of the estimated length fits with
  the fonts; `fits()` decides, the renderer replaces the estimate.
- The lows: a slot id on two pages, `bad_fit` on a text slot, a
  memory-heading bound to two stories, a side with two pages, a corrupt
  font, CRLF and NBSP in the wrapper, a vector map (V11) that demands no
  dpi, absolute paths that no refusal names, a duplicate JSON member, a
  decoration below and above a slot, a rule on a border, text above a
  permitted image, and the empty variant -- each its own test.

## 4. Independent review

Two read-only reviews by independent agents before the merge.

**First round** (before `1d8300f`): found the variant selection incomplete
(the implicit `default` offered next to declared variants and never
validated), the reference geometry compared only with the handoff present
(skipped in CI), the character estimate blind to the language, the label of
S03 missing, and a set of low findings (absolute paths, duplicate JSON
members, schema ranges wider than the loader, the start-up cache, the kind
of a slot read from the prefix of a type id). Their fixes are the commits
up to `1d8300f` and, after the second round re-read them, this branch's
ruling work below.

**Second round** (after `1d8300f`): no high, seven medium (M1-M7), fourteen
low. The medium ones -- M1 the implicit `default` variant, M2 the untested
`fit_missing`/`dpi_missing`, M3 the validator crashing instead of reporting,
M4 the comparison with the reference not running in CI, M5 the label of the
generated scene, M6 the per-language estimate, M7 the records themselves --
and the fourteen low ones are fixed in this branch, each with a regression
test; the rulings of the lead (the name `TemplateRecord`, the variant rule,
the label, the estimate, the copied reference) are recorded in
`docs/decisions.md` (ADR-0052). The lows L5 (the decoration rules and the
frame/mask gap) and L9 (the empty variant) are recorded as gaps in ADR-0052
and pinned by tests here.
