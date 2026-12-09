# PR-23 evidence

Commands run on the development machine (Windows x64, Git Bash) on
2026-12-08 against the branch `tb/pr-23-template-library`. Nothing here
contains secrets, server addresses or personal paths. The pinned fonts are
at `TRAVELBOOK_FONT_ROOT`; the handoff folder was named by
`TRAVELBOOK_HANDOFF_DIR` for the runs made before the reference was copied
into the repository, and is no longer needed by any test.

## 1. Environment

No dependency changed. One new file is imported byte for byte from the
handoff: `contracts/templates.json` as `tests/fixtures/handoff/templates.json`
(PR-23), registered in `tests/handoff.py` and compared against
`docs/handoff-baseline.sha256` by `tests/test_contracts.py`. One new schema
beside the documents: `styles.schema.json`, authored here, not copied.

## 2. Test runs

Targeted runs of the review files, at each round's fixes and at the final
state of the branch:

```
python -m pytest tests/test_templates_library.py tests/test_templates_capacity.py tests/test_architecture.py
185 passed in 3.55s        (after the second-round fixes, head 756ddb2)   exit 0
199 passed in 7.44s        (during the third-round fixes)                 exit 0
205 passed in 17.94s       (after the third-round fixes, head 14eba43)    exit 0
164 passed in 149.89s      (library and capacity, during the fourth)      exit 0
python -m pytest tests/test_templates_library.py tests/test_templates_capacity.py tests/test_architecture.py tests/test_contracts.py
307 passed in 5.26s        (after the second-round fixes)                 exit 0
328 passed in 13.66s       (after the third-round fixes)                  exit 0
334 passed                 (final state; the counts per file are in PROGRESS.md)   exit 0
python -m ruff check .
All checks passed!                                                        exit 0
python -m ruff format --check .
210 files already formatted                                               exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                                     exit 0
```

CI on the reviewed head `14eba43`: the six jobs of the pull request green
(the `pull_request` run 48138710790); the fourth round's records-and-tests
commit rides on it, and CI runs there too.

Full regression runs. The Lead ran the whole lane at the merge head
`4250987` on this machine before the machine was rebooted for memory:

```
bash lanes/t.sh T -q -p no:cacheprovider        (run by the Lead at 4250987)
1648 passed, 10 skipped, 1 failed                              exit 1
```

The one failure is the wall-clock heartbeat test of the jobs app; it fails
the same way on `main` on this loaded machine and is environmental, not a
defect of this branch (the file is untouched here). Since 2026-12-08 22:10
the rule is amended: the full suite is no longer run on this computer --
the six CI jobs of the pull request run it on GitHub's runner in about
three minutes, and the merge requires them anyway -- so no full suite was
run locally for the fix round of the third review; its CI run is the
record, and the one failure above is reported as environmental.

## 2b. The measured margins of the style table (PR-26's baseline)

`tests/tools/capacity_table.py` measures, with the pinned fonts, what the
planning estimate gives every token of the style table in the suite's own
60 x 40 mm slot: the lines the slot holds and the characters the estimate
plans with. PR-26 builds `text_capacity_bands` from these numbers; a
changed font, a changed Pillow or a changed scale moves them, and the
command to refresh the table is the command below.

```
python tests/tools/capacity_table.py        (TRAVELBOOK_FONT_ROOT at the pinned fonts)
token        script    face                           size  leading  lines  characters
body         latin     noto/NotoSerif-Regular.ttf       11       16      7         154
body         cyrillic  noto/NotoSerif-Regular.ttf       11       16      7         137
caption      latin     lato/Lato-Regular.ttf           9.5       13      8         216
caption      cyrillic  lato/Lato-Regular.ttf           9.5       13      8         201
episode      latin     noto/NotoSerif-Regular.ttf       13       19      5          93
episode      cyrillic  noto/NotoSerif-Regular.ttf       13       19      5          83
intro        latin     noto/NotoSerif-Italic.ttf        13       18      6         114
intro        cyrillic  noto/NotoSerif-Italic.ttf        13       18      6         102
literary     latin     noto/NotoSerif-Regular.ttf       15       23      4          64
literary     cyrillic  noto/NotoSerif-Regular.ttf       15       23      4          57
quote        latin     noto/NotoSerif-Italic.ttf        23       29      3          32
quote        cyrillic  noto/NotoSerif-Italic.ttf        23       29      3          28
small        latin     lato/Lato-Regular.ttf           8.5       11     10         301
small        cyrillic  lato/Lato-Regular.ttf           8.5       11     10         281
title        latin     noto/NotoSerif-Regular.ttf       30       34      3          24
title        cyrillic  noto/NotoSerif-Regular.ttf       30       34      3          21
title_small  latin     noto/NotoSerif-Regular.ttf       24       29      3          30
title_small  cyrillic  noto/NotoSerif-Regular.ttf       24       29      3          27
                                                              exit 0
```

## 3. What the tests show

- The ten documents load and equal the copied reference of the handoff
  always, CI included: geometry, the style and the mode of every slot, the
  accepted pairs, and the subject bindings with their role scopes; the six
  migrations of `MIGRATION_NOTES.md` and the one added slot (`scene_label`
  of S03) stand in explicit tables; `GOLDEN_PAIRS` and `GOLDEN_BINDINGS`
  pin every pair and the target of every binding; `kinds` and the sections
  are pinned per template. No test skips.
- Declared variants replace `default` entirely: `variant_ids()` names them
  and `variant_slots("default")` raises; a template without variants keeps
  the one implicit all-slots choice. An empty variant is refused with its
  own code.
- Every refusal code the module docstring names has its own test -- the
  claim checks itself (`fit_missing` and `dpi_missing` had none).
- A document without `description`, of another version, with a label that
  is not an object, or whose labelled slot also declares pairs, binds
  itself or would be droppable, is refused with its codes instead of
  crashing the validator; the style table is pinned by its own JSON schema,
  built from well-formed entries only, of the pinned generation, with a
  boolean no size and no member of another name.
- The label of the generated scene is a slot the template owns: no pairs,
  no binding, over the generated scene it labels under a permit, both
  languages measured with `fits()`; the closure of a variant runs both
  ways through it; `free_area` names the part of the scene no text sits
  over, and the renderer fits the picture outside that band. Because the
  labels are measured at load, the start needs the pinned fonts: a font
  root without them is refused by `ready()` itself (`FontMissing`).
- The estimate measures the average advance of the script's calibration
  sentence with the slot's own face at its own size, times the fill factor
  1.4. For this text -- the prose built to `characters` characters,
  paragraphs included -- it fits in every token of the pinned table, in
  both scripts, and the largest fitting text stays inside the band of one
  and six tenths times the estimate; the languages of the book map to
  scripts in code; `fits()` decides what prints.
- The lows: a slot id on two pages, `bad_fit` on a text slot, every subject
  edge between two memory groups (the cross-wired and the swapped S06), a
  side with two pages, a corrupt font, a no-break space carried literally
  and CRLF as one break, a vector map (V11) that demands no dpi, no path of
  the machine in any refusal and the sentences in `LibraryError`, a
  duplicate JSON member, style or dpi on a slot of the wrong kind, a style
  table of another generation, a golden file that fell away, a member
  outside `$.styles` in a schema path, and the start-up count after the
  first use -- each its own test.

## 4. Independent review

Four read-only reviews by independent agents before the merge.

**First round** (before `1d8300f`): found the variant selection incomplete
(the implicit `default` offered next to declared variants and never
validated), the reference geometry compared only with the handoff present
(skipped in CI), the character estimate blind to the language, the label of
S03 missing, and a set of low findings (absolute paths, duplicate JSON
members, schema ranges wider than the loader, the start-up cache, the kind
of a slot read from the prefix of a type id). Fixed in the commits up to
`1d8300f`.

**Second round** (after `1d8300f`, the branch as left by the first round's
fixes): no high, seven medium (M1-M7), fourteen low. M1 the implicit
`default` variant, M2 the untested `fit_missing`/`dpi_missing`, M3 the
validator crashing instead of reporting, M4 the comparison with the
reference not running in CI, M5 the label of the generated scene, M6 the
per-language estimate, M7 the records -- and the fourteen low ones were
fixed in the commits `8326161`..`756ddb2` of this branch, each with a
regression test; the rulings of the lead (the name `TemplateRecord`, the
variant rule, the label, the estimate, the copied reference) are recorded
in `docs/decisions.md` (ADR-0052).

**Third round** (after the Lead merged `main`, head `4250987`): FIX FIRST,
no high, four medium (N1-N5), fifteen low. N1 the `label` member opened
M3's hole again (a label that is not an object crashed the validator); N2
made the ownership exclusive and visible (no pairs, no binding, `Slot.owned`,
generated host only, both texts measured, closure both ways); N3 made the
estimate a measured, conservative per-face and per-script estimate, with the fill factor
and the language map; N5 made a permitted text reserve its rectangle
(`free_area`, the rule for PR-28 and the question to PR-22); N4 made every
subject edge between two memory groups a refusal. The fifteen lows (the
start-up count, the records' history, the golden scope wording, the
bindings compared with the reference, the version of a document and of
styles.json, the paths and sentences of the refusals, the style schema
paths and the boolean size, the no-break space, the empty variant, style or
dpi of the wrong kind, the missing golden file, kinds and sections pinned)
are fixed in the commits after `4250987`, each with a regression test; the
rulings are recorded in ADR-0052.

**Fourth round** (on the reviewed head `14eba43`, CI green there): FIX
FIRST by one records-and-tests commit -- no high, no medium, ten low (nine
new, and L-c not closed). Z1 the golden tests iterate `GOLDEN_IDS` alone;
Z2 the schema refuses the three binding members beside a `label` and a fit
alone is refused; Z3 `missing_template_file` names a file whose id is not
its stem's; Z4 `free_area` answers for a variant, and the largest piece by
area is the renderer's rule; Z5 the start needs the pinned fonts and says
so; Z6 the sweep runs over the pinned style table with a band, Noto
tripwires, doubling invariants and the margins tool of `tests/tools/`;
Z7 the wording says what 1.4 leaves and what the number is; Z8 the library
is read once; Z9 and Z10 these records. Fixed in the commits after
`14eba43`. The reviewer asked for no further review once this is in.

## 5. What the next pull requests must know

From ADR-0052 and the code of this branch (the records are the authority;
this section only travels with the lane):

- **PR-24 (template coverage).** A new template is one JSON document under
  `travelbook/publishing/templates` beside the ten; the golden tests are
  scoped to `GOLDEN_IDS`, so it breaks none of them, and it needs its own
  golden-table entries only when the Lead adds it to the golden set. An
  owned (labelled) slot is authored with `label`, `required: true`, no
  `accepted_pairs`, no binding member; it sits over a generated slot and is
  exempt from the every-variant coverage rules. A page without slots and an
  honest kind for service and padding pages are still open (ADR-0052, item
  11, PR-25's and PR-24's gaps).
- **PR-26 (the planner).** The planning bands come from the estimate;
  `tests/tools/capacity_table.py` and its recorded output in section 2b
  are the measured baseline, and the language of a text maps to a script
  with `capacity.script_of` (`ru` Cyrillic, `en` Latin, others refused).
  What a given text actually fits is measured with `capacity.fits` -- the
  estimate never decides a text away. The slots of one choice are
  `record.variant_slots(variant_id, page)`; owned slots appear there but
  are no component ask, and `free_area(..., variant_id=...)` answers for
  the choice.
- **PR-27 (the visual review of pages).** The S03 pages show the generated
  scene with its label band and the template's words; what the review can
  recompute about the picture's room is `library.free_area` -- nothing of
  the geometry is derived anywhere else.
- **PR-28 (the renderer).** It draws `Slot.label` on the owned slots (both
  languages, on the slot's rect, in the slot's style), fits the picture
  into the largest free piece by area -- on S03 that is (14, 61, 152, 72) mm
  -- and never tiles the pieces; it replaces the capacity estimate with its
  own measurement, and the class name `PageTemplate` is its own
  (`TemplateRecord` is the library's record).
- **PR-22 (the art provider).** The ask for the S03 scene carries the
  aspect of the largest free area, 152 x 72 mm, so the generated picture
  keeps its subject out of the band the label reserves.

## 6. The catch-up onto the final base (2026-12-09, lane T)

The lane carries early copies of the PRs below it, so the catch-up merged
instead of rebasing, one merge per head: PR-19's final head `7aec832` first
(the catalog and the artwork modules take that final state; the lane's early
copies give way), then `main` `df872d1` (PR-07's final, squashed; the
budget, the gateway and the jobs take main's state). Nothing of PR-23's own
was re-applied by hand and nothing was renumbered: PR-23 owns no migration,
no copied constant and no stand-in for a helper the base provides. Its
modules read `catalog.rules.rule(...)`, `catalog.registry.get(...)` and the
setting `TRAVELBOOK_FONT_ROOT`, all as the final base keeps them; the
artwork doors `schedule` and `retry` stay public on PR-19's final head
(ADR-0048, item 12), and nothing of PR-23 calls them.

```
bash lanes/t.sh T tests/test_templates_library.py tests/test_templates_capacity.py \
  tests/test_architecture.py tests/test_contracts.py -q -p no:cacheprovider
343 passed in 173.86s                                                    exit 0
bash lanes/t.sh T tests/test_catalog.py tests/test_knowledge.py tests/test_artwork.py \
  tests/test_migrations.py -q -p no:cacheprovider
244 passed in 38.33s                                                     exit 0
bash lanes/t.sh T tests/test_budget_guard.py tests/test_budget_completer.py \
  tests/test_budget_commands.py tests/test_limiter.py tests/test_gateway_completer.py \
  tests/test_gateway_record.py tests/test_gateway_runtime.py tests/test_migrations.py \
  tests/test_architecture.py tests/test_settings.py tests/test_gateway_config.py \
  tests/test_jobs_support.py tests/test_jobs_services.py tests/test_jobs_worker.py \
  -q -p no:cacheprovider
617 passed, 1 skipped, 1 failed in 531.45s                               exit 1
  (the failure is tests/test_jobs_worker.py::
   test_the_heartbeat_keeps_the_lease_while_the_handler_runs; the file
   alone: 1 failed, 59 passed in 146.02s -- the real clock under this
   machine's load, the same false failure PR-07's and PR-19's records
   carry; environmental, not changed)
python -m ruff check .
All checks passed!                                                       exit 0
python -m ruff format --check .
241 files already formatted                                              exit 0
python manage.py makemigrations --check --dry-run
No changes detected                                                      exit 0
python -I tools/test_check_engineering_kit.py
OK                                                                       exit 0
python -I tools/check_engineering_kit.py .
engineering kit: PASS                                                    exit 0
```

PR-19's and PR-07's named test files are byte for byte as their final heads
keep them (`tests/test_catalog.py`, `tests/test_knowledge.py`,
`tests/test_artwork.py`, `tests/test_architecture.py` equal to `7aec832`;
the fourteen PR-07 files equal to `df872d1`). The full suite is not run on
the development machine; it runs in CI on the head the Lead pushes.
