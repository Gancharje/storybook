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

The index order is kept as the order of merging: it is consistent with every
dependency below. "—" means none. "Base" is PR-03: schemas, prompts, examples,
registry, knowledge records and the reference resolution.

| PR | Write | Integrate | Merge after | External |
|---|---|---|---|---|
| 04 Upload | PR-02, PR-03 | — | 03 | — |
| 05 Jobs | base | — | 04 | — |
| 06 Gateway | base, 05 | — | 05 | key for a live check (07, 32) |
| 07 Budget | 06 | — | 06 | live gate ≤ $0.25 |
| 08 L1 analysis | base, 07 | 04, 05 | 07 | — |
| 09 L2 grouping | base | 08 | 08 | — |
| 10 L3 funnels, planner | base | 05, 06, 09 | 09 | — |
| 11 Interview session | 10 | 07 | 10 | — |
| 12 Interview interface | the HTTP contract of the spec | 11 | 11 | — |
| 13 L4 extraction | base | 11, 07, 05 (the jobs sync — built on this head) | 11 | — |
| 14 L4 dispatch | 10, 11, 13 | 11 (a replan whose replacement starts no funnel is not paid for) | 13 | — |
| 15 Snapshot, correction | 13, 14 | — | 14 | — |
| 16 L5 plan | base | 15, 07 | 15 | — |
| 17 L5 writing | base, the plan unit of schema `l5_plan` | 16, 07 | 16 | — |
| 18 L5 review, generation API | 17 | 16, 07 | 17 | — |
| 19 Component lifecycle | base | 15 (the available requests) | 15 | — |
| 20 Photos, crops, headers | 04, 19 | — | 19 | — |
| 21 Infographics, decor | base, 19 | — | 20 | — |
| 22 Art provider | 06, 20 | 07 | 20 | live art gate ≤ $0.50 |
| 23 Template library | the template files of the handoff | — | 19 | — |
| 24 Themes, collections | 23 | 20, 21 | 23 | — |
| 25 Stories, book pages | 23 | 24 | 24 | — |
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

PR-11 (interview session), fix rounds of 2026-12-08 and the integration onto
PR-10 of 2026-12-09: no new runtime dependency. The interview reads the
idempotency-key rule of the trips service (`travelbook/trips/rules.py`, one key
of the whole project) and, as before, the limits of the revision
(`trips.services.limits_of`). PR-10 is a write dependency, in the app since the
integration: the session runs on the planner of `travelbook/interview`
(`l3`, `planning`, `l3_job`, models `Plan`, `Funnel`, `Stage`,
`QuestionVariant`, migrations `0001_plan_funnels` … `0004_plan_replacement`,
under which the interview's own migrations are `0005`–`0011`), and what a
person chose is stored through `knowledge.services` as before. Settled by the
integration: the write-once plan rows (PR-10's `0002_plan_tables_written_once`)
and the refusal of a `photo` variant that carries options (PR-10's validation).
What PR-11 still waits for from other pull requests is in ADR-0040 item 16: the
phase check of `resume` against `trips.move_phase` — which PR-12 could NOT
bind: no service on `main` moves a trip into the phase of the interview
(`planning_interview`), so every interview runs in the phase `draft`; the
check waits for the service that makes that move (PR-19, the lifecycle;
ADR-0041) — and the one-record idempotency of the project at the integration of the
runner.

PR-12 (2026-12-08, fix round; integrated onto PR-11 on 2026-12-09; its last round on 2026-12-10): written
against the contract stub of PR-11, with the stand-in of
`tests/interview_standin.py` held to that contract; the integration took the
session of the base whole (`travelbook/interview/services.py`, migrations
`0001`–`0011` of `interview`), added no migration of its own and patched the
stand-in to the contract's six functions. The two `tests/*_real.py` modules
walk the page and the API against `travelbook.interview.services` itself,
unskipped since the integration, with the kit of PR-11's lane. What the
session already mirrors of what the stub's round expected: a stage may carry
`context_only: true` (said once on the page, in other words than the
eyebrow's `stage_label`), and a replay is marked (`"replayed": true` on the
result, answered by the endpoint as the `Idempotency-Key-Replayed` header,
as the trips API marks one). The page removes the characters a person cannot
see (`Cf`, `Cc`) with a local rule that follows the session's text rule; the
shared `unstorable()` (`travelbook/core/text.py`, on the base since PR-08)
is not that rule — it keeps a soft hyphen and a zero-width space — so one
rule of a storable text for the session and the page is owed (ADR-0041).

PR-13 (L4 extraction; moved onto `main` on 2026-12-10, its jobs sync built
there): no new runtime dependency. L4 lives in `travelbook.interview` (`l4`,
`l4_job`, the row `interview.Extraction`, migration `interview/0012_extraction`
after the session's `0011`), and the trip's records are read through
`knowledge.services` (`claims_standing`, `claims_of_subject`,
`memories_standing`, `object_inputs`). The jobs sync the lane deferred is
built on `main`'s runner, gateway and budget: the boundary asks for the one
job of the operation through `jobs.services.enqueue`; the answer of a paid
call is kept in the runner's checkpoint before it is applied, under the
versions it was accepted in; the state reads the newest job of the operation
through `jobs.services.newest_of`; the handler is registered at the start
beside the plan's; and one road of the extraction for a trip is held by a
`busy` wait of the layer, raised when a job of the trip that started earlier
still runs (`jobs.services.running_before`). Nothing of that deferral is
open, so PR-14 and PR-15 are not gated by it. The lease, the attempts
ending and the redelivery of one job are the runner's, tested there. The
output bound of one call (`OUTPUT_RESERVE`, 8000) stands in the layer, tied
by a test to the bound the gateway names for `l4`: the layer reads no module
of the gateway beyond its interface. What PR-13 takes from the jobs beyond
`enqueue` and `checkpoint` is two reads written for it in
`travelbook/jobs/services.py` (`newest_of`, `running_before`), because the
module map lets no module import another module's models; the runner itself
is unchanged. PR-14's lane (`B14`) was written on the layout before the
move — L4 under `travelbook/knowledge/`, with migrations `0005`–`0008`
— and takes its own move onto `main` when it is next; none of its files may
overwrite the modules as they stand on `main`.
