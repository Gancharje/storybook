# Dependencies of the 37 pull requests, by kind

The handoff's PR index records one kind of dependency. On the owner's
instruction of 2026-12-06 each is sorted into the kind it really is, so that a
pull request is not mistaken for forbidden to start. The scope of the 37 pull
requests, their branches, their reviews and their squash commits are unchanged.

| Kind | Meaning | Consequence |
|---|---|---|
| **Write** | Code that must exist before this pull request can be written at all: there is no contract to write against | Wait for it |
| **Integrate** | Can be written now against an agreed interface or an existing JSON contract; must be wired to the real implementation and tested with it before it is accepted | Write now, wire later |
| **Merge after** | The order on `main` that keeps every squash commit complete and green | The order of the index |
| **External** | Something the owner or the outside world provides | Named as a blocker |

PR-21 adds no runtime dependency: its renderers measure their text with
ReportLab, already a runtime dependency; fonttools stays a development
tool. (Recorded 2026-12-08, the seventh round of PR-21.)

PR-28 adds no runtime dependency either: the renderer draws with ReportLab
and Pillow, already pinned, rasterizes thumbnails with pypdfium2, already
pinned (ADR-0005); pypdf, which reads the rendered bytes back in the test
suite, stays a development dependency and is not carried by the production
image (`uv sync --locked --no-dev`). One setting is added,
`PREFLIGHT_HARD_PPI` (environment, default false: the proof profile's ppi
warning against the print profile's hard gate). The PR-28 row of the table
is unchanged. (Recorded 2026-12-10.)

The index order is kept as the order of merging: it is consistent with every
dependency below. "—" means none. "Base" is PR-03: schemas, prompts, examples,
registry, knowledge records and the reference resolution.

| PR | Write | Integrate | Merge after | External |
|---|---|---|---|---|
| 04 Upload | PR-02, PR-03 | — | 03 | — |
| 05 Jobs | base | — | 04 | — |
| 06 Gateway | base, 05 | — | 05 | key for a live check (07, 32) |
| 07 Budget | 06 | — | 06 | live gate ≤ $0.25 |
| 08 L1 analysis | base | 04, 05, 07 | 07 | — |
| 09 L2 grouping | base | 08 | 08 | — |
| 10 L3 funnels, planner | base | 09 | 09 | — |
| 11 Interview session | 10 | 07 | 10 | — |
| 12 Interview interface | the HTTP contract of the spec | 11 | 11 | — |
| 13 L4 extraction | base | 11, 07 | 11 | — |
| 14 L4 dispatch | 10, 11, 13 | — | 13 | — |
| 15 Snapshot, correction | 13, 14 | — | 14 | — |
| 16 L5 plan | base | 15, 07 | 15 | — |
| 17 L5 writing | base, the plan unit of schema `l5_plan` | 16, 07 | 16 | — |
| 18 L5 review, generation API | 17 | 16, 07 | 17 | — |
| 19 Component lifecycle | base | 15 (the available requests) | 15 | — |
| 20 Photos, crops, headers | 04, 19 | — | 19 | — |
| 21 Infographics, decor | base, 19 | — | 20 | — |
| 22 Art provider | 06, 20, 21 | 07 | 21 | live art gate ≤ $0.50 |
| 23 Template library | the template files of the handoff | — | 19 | — |
| 24 Themes, collections | 23 | 20, 21 | 23 | — |
| 25 Stories, book pages | 23, 21 | 20, 24 | 24 | — |
| 26 Slot matcher | 19, 23, 24, 25 | — | 25 | — |
| 27 Page planner | 26 | 16, 18, 20, 21, 22 | 22, 26 | — |
| 28 PDF renderer | 27 | — | 27 | — |
| 29 Preview, correction UI | the templates of PR-01, the HTTP contract | 15, 18, 28 | 28 | — |
| 30 Deletion, reliability | 04, 05, 07 | 29 | 29 | — |
| 31 Offline end-to-end | every product pull request | all before it | 30 | — |
| 32 Live smoke, calibration | base, 06, 07 | 31 | 31 | live ≤ $1.50 |
| 33 Real trip | 22, 31 | 32 | 32 | the owner's photographs (G2); live ≤ $2.00 |
| 34 Hand-off, operations | nothing (draft from PR-01 on) | 30–33 for the final facts | 33 | — |
| 35 Deployment configuration | 01 | 30, 31, 34 | 34 | deploy key and host name for PR-36 |
| 36 Deploy and verify | 35 | 32, 33 | 35 | server access by key; host name |

What this changes in practice: a lane starts a pull request as soon as its
"Write" column is on its branch, with a stand-in for everything in its
"Integrate" column; the stand-in is replaced by the real implementation, and
the tests run again, before the pull request is opened. A module is reported as
"implemented, waiting for integration" until then.

Nothing was added to the dependencies of any pull request by PR-17's fix
round (2026-12-08): no new runtime dependency, no new package. The round adds
one setting, `WRITE_UNITS_PER_JOB` (environment, default 40), and PR-18 —
already written against this branch — stays "Write: 17, Integrate: 16, 07,
Merge after: 17" as the table says.

Integration items PR-19 left recorded (ADR-0048): the fields for a unit, a
period and a scale arrive with PR-13 and PR-23 — until then I04, I07 and I09
fall back to their text; PR-22 binds `generator.model_call` to a real
model-call record and owns retry's attempt cap and budget hook; PR-17
selects its own text requests into the lifecycle; PR-25 gives
`reachability_report` the library and the profile.
