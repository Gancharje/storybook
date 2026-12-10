# PR-15 evidence

Commands run on the development machine (Windows x64) on 2026-12-09 against
the lane's own database (`lane_b15`, PostgreSQL 16 on `127.0.0.1:5433`),
through the lane wrapper. Nothing here contains secrets, server addresses or
personal paths. No live model call was made: the snapshot is built by the host
alone, and the tests walk real photos, answers, claims and memories through
the real jobs of L1 and L2, the plan of L3 (the synthetic fixtures of the
handoff) and the interview itself (`tests.test_interview_kit`, `tests.l4`).
The request rows a correction excludes are the tests' own stand-ins for the
producers (PR-19 owns their lifecycle). **Full suite: not run locally, for
CI** (the rule of 2026-12-08 22:10).

## 1. Environment

No dependency changed. Four migrations were added:
`travelbook/trips/migrations/0003_alter_revision_reason.py` (the new revision
reason `corrected`), `travelbook/knowledge/migrations/0007_correction.py`
(the `Correction` row of a command of the person),
`travelbook/knowledge/migrations/0008_correction_written_once.py` (the
written-once trigger of the second review, SN9: an `UPDATE` is always
refused, a `DELETE` unless the trip of the row is gone; its own reverse drops
only the trigger, and the reverse of `0007` drops the table with every
command on it) and `travelbook/knowledge/migrations/0009_memory_inactive_
reason.py` (the reason a memory the closure deactivated keeps beside the
flip, Q2 -- what the command was, and the claim that no longer stands
confirmed, when one took it). The numbers are this lane's on PR-13's base
alone (L9 of the fourth round): PR-14 merges first and holds a `0007` of its
own in `knowledge`, so at the integration this lane's `0007`-`0009` are
renumbered `0008`-`0010` -- no rule of the rows changes with the number.
`manage.py makemigrations --check --dry-run`: no changes detected (exit 0).

## 2. The tests of this pull request

Round 1 (the commits up to `fe7415b`, before the first review's fix rounds
and the second review):

```
bash lanes/t.sh B15 tests/test_corrections.py -q -p no:cacheprovider
16 passed                                            exit 0
bash lanes/t.sh B15 tests/test_editorial_snapshot.py -q -p no:cacheprovider
15 passed                                            exit 0
bash lanes/t.sh B15 tests/test_api_corrections.py -q -p no:cacheprovider
12 passed                                            exit 0
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py -q -p no:cacheprovider   (after ruff/format)
43 passed                                            exit 0
```

What they prove, against the acceptance the brief rules on (R1, one line per
clause):

- every id of the corpus is in the snapshot or named by an explicit
  diagnostic — `test_the_corpus_of_a_walked_trip_is_whole` (real photos,
  answers, claim and memory of a walked trip; counts per kind; empty
  diagnostics), `test_a_photo_without_an_accepted_analysis_is_named`
  (`unanalyzed`),
  `test_only_requests_that_can_still_be_chosen_are_included`
  (`not_selectable` for the rest);
- the original quote is preserved as it was stored —
  `test_the_original_is_kept_and_the_correction_rides_alongside` (the words
  before and after a correction, the stamp's hash changing with the corpus),
  `test_the_original_stands_and_the_correction_rides_alongside`;
- the scope and the owner are right — `test_the_snapshot_of_one_trip_holds_nothing_of_another`
  (two trips; nothing of the other trip in the document),
  `test_a_record_of_another_trip_is_not_found` (404),
  `test_the_trip_of_another_is_not_found` (through the API);
- a change invalidates what was built downstream —
  `test_a_corrected_memory_takes_the_plans_that_used_it_out_of_force`
  (a plan with a funnel about the memory: named in the receipt and by
  `invalidated_plans`), `test_a_correction_excludes_the_requests_that_cited_it`
  (status `excluded`, the request that did not cite it untouched),
  `test_a_corrected_answer_takes_its_memories_out_of_force`,
  `test_an_excluded_answer_takes_its_memories_out_of_force`,
  `test_what_a_command_took_out_of_force_is_named` (the `out_of_force`
  diagnostic), `test_a_stale_revision_is_conflict_and_writes_nothing`
  (service) and the same-named test of the API file
  (`tests/test_api_corrections.py::test_a_stale_revision_is_conflict_and_writes_nothing`:
  the header compared under the lock, nothing written);
- a hero the person selected is protected unless the person withdraws it
  (AC13, AC23) — `test_a_hero_is_protected_until_the_person_withdraws_it`
  (protected by the choosing alone, withdrawn by name, an exclusion standing
  over a protection, the excluded memory still in the corpus),
  `test_a_hero_is_withdrawn_by_name`, `test_a_protection_and_its_withdrawal_take_nothing_out_of_force`;
  nothing protected is silently dropped — a protection of a record that no
  longer stands is named (`not_active`), the person's commands are folded in
  the order they were written (`test_the_state_folds_the_rows_in_the_order_they_were_written`).

The R2 conventions, each with its test: the stamp (`document_version`,
`trip_id`, `revision`, `input_hash`) and the builder's signature
`(trip, revision)` — `test_a_snapshot_is_built_for_the_revision_the_trip_stands_in`
(409 for an earlier one); one query per kind, bounded on two hundred photos —
`test_the_queries_do_not_grow_with_the_photos` (**measured: 13 queries** for a
corpus of 200 photos, 198 of them added as rows for the test; the assert holds
the builder to 14); real rows — the whole file walks the real kit;
`trip_context` a list of answer rows —
`test_answers_of_the_trip_context_stand_apart` (the display rows written by
hand: the interview of this lane does not show the trip context yet);
`event_asset_refs` and `context_asset_refs` —
`test_the_corpus_of_a_walked_trip_is_whole`; the order of everything
deterministic, the same corpus the same bytes —
`test_the_same_corpus_builds_the_same_document`; only selectable requests —
the not-selectable named in the diagnostics; `protected_refs` name active
records only — the `not_active` diagnostic; the privacy of what is sent —
`test_no_private_shape_reaches_the_model_and_own_words_are_exempt` (a key of
the private storage made by `core.storage.new_key` in a memory's summary and
constraints, an address in an object label: both emptied and named; the
person's own answer that carries a URL passes verbatim); the capabilities —
`test_the_capabilities_are_the_contract_of_the_plan` (the bands `micro`,
`short`, `medium`, `long`, the text types T01–T10, the unit kinds, read from
the contract `l5_plan`, never invented).

The API (`tests/test_api_corrections.py`): the route answers its owner only;
the key of the command replays its first answer (`Idempotency-Key-Replayed`)
and never stores twice; the same key for another command is 409; a body that
is not JSON and a command without its key are 400; the trip of another is 404
even when the command would be legal there; the CSRF middleware answers a
POST without a token before the route is reached.

## 3. Regression (the files the changes touch)

```
bash lanes/t.sh B15 tests/test_architecture.py::test_no_violation_of_the_module_map \
     tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py -q -p no:cacheprovider
44 passed                                            exit 0
bash lanes/t.sh B15 tests/test_knowledge.py tests/test_core_refs.py -q -p no:cacheprovider
105 passed                                           exit 0
bash lanes/t.sh B15 tests/test_architecture.py tests/test_migrations.py \
     tests/test_contracts.py -q -p no:cacheprovider
193 passed                                           exit 0
bash lanes/t.sh B15 tests/test_trips_services.py tests/test_upload_api.py \
     tests/test_api_trips.py tests/test_surface.py tests/test_knowledge.py \
     -q -p no:cacheprovider
214 passed                                           exit 0
bash lanes/t.sh B15 tests/test_l4_job.py tests/test_l4_validate.py \
     tests/test_l4_records.py tests/test_interview_contract.py \
     -q -p no:cacheprovider
90 passed                                            exit 0
```

Two corrections the regressions asked for, both additive: the route table of
`tests/test_surface.py` lists the two new patterns of the route (the table
exists exactly so that a route is listed on purpose); the module map refused
another module's models read directly, and the reads moved to the new
`knowledge.reading` and `interview.reading` (one query per kind, which R2
asked for anyway) and to `catalog.services.SELECTABLE`/`EXCLUDED` (the
vocabulary of the request statuses stays catalog's). `tests/test_surface.py`
and `tests/test_editorial_snapshot.py` were written with this pull request or
extended by it; no existing assertion was weakened.

## 4. Checks

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 301 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK                 exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS exit 0
```

## 5. Known limitations (stated, not hidden)

- **Open question with the owner (R4):** the per-asset rights/consent flag
  that spec/02 names (`Asset ... rights/consent`) is not invented and no
  column was added; the trip's consent remains the rule of record. Recorded
  as open in ADR-0044.
- `editorial_preferences` is an empty object in the document: no record of an
  editorial preference exists yet; the key is in the shape so PR-16 holds it.
- The capacity bands carry no numeric ranges: the contract names the four
  bands, and no numbers are invented for them.
- The interview of this lane does not display the trip context; the snapshot
  splits its answers (`trip_context` against `raw_answers`) for the display
  that will, and the test of the split writes the display rows by hand, as
  that display will store them.
- A command of the person does not replace the plan: the plan the command
  cited is named out of force (receipt and `invalidated_plans`), the barrier
  of the interview names the cause `corrected`, nothing reuses it, and the
  re-plan is the interview's (PR-11), as the second review ruled. Whether a
  correction mid-interview must stop the session at once is an open question
  for the owner, recorded in ADR-0044 and `docs/architecture-review.md`.
- The plans' out-of-force state is computed, not written (a plan row is
  written once); nothing of PR-14's dispatch was needed, and its records join
  the corpus at the rebase.
- Carried (ruled at the integration of PR-16 and PR-19, with both lanes in
  view): a plan in force whose draft names a request the person excluded
  directly in the catalog offers an option that can only be refused --
  `tests/test_interview_effects.py::test_a_draft_that_no_longer_names_a_
  record_refuses_the_whole_answer` pins today's behaviour.
- Carried (open, the eighth review's residual): a story naming a deactivated
  memory still carries the reference in `entry_of`.
- Carried (open, the eighth review's residual): the L5 snapshot carries
  every selectable request with no excluded-record filter
  (`travelbook/editorial/snapshot.py:310-312`) -- PR-16's lane to rule.
- Full suite: not run locally, for CI (the Lead pushes the head; the result
  is CI's, and no number is invented here).

## 6. The second review round (2026-12-09, ruling `zcode-env/reviews/pr-15-review-v1.md`)

The first review's verdict was FIX FIRST (3 high, 7 medium, 8 low). Each
ruling (SN1–SN15) has its own commit on the branch, and every ruling named a
test: SN1, SN2, SN3 and SN6 were written first and were seen red before their
commit (SN1: 1 failed of 16; SN2, SN3 and SN6: 8 failed of 24 in
`tests/test_corrections.py`; the API test of SN3: 1 failed of 14, and red in
the harness too until the stand-in models of the kit were named in its
settings, as every other file of the lane does). One per ruling:

- SN1 — `test_an_excluded_claim_is_in_excluded_refs_and_named_by_no_diagnostic`:
  an excluded claim stands in `claims`, in `excluded_refs`, named by no
  diagnostic.
- SN2 — `test_a_plan_a_command_named_is_out_of_force` (the barrier names
  `plan_stale` with reason `corrected`),
  `test_a_plan_a_command_named_is_never_reused` (a second output for the same
  input is refused 409).
- SN3 — `test_a_command_names_the_jobs_it_took_stale`,
  `test_a_command_without_queued_jobs_names_none` (service);
  `test_a_command_asks_the_boundary_again` (the route has the interview ask
  its boundary again at the new revision, AC23),
  `test_a_command_on_a_trip_without_an_interview_asks_nothing`.
- SN4 — `test_a_label_of_a_choice_is_scanned_like_the_plans_text`: a label
  carrying a key is emptied and named.
- SN5 — `test_the_document_carries_the_capabilities` (the bands at the top
  level, `DOCUMENT_VERSION = 2`).
- SN6 — `test_a_memory_holding_a_corrected_claim_is_taken_out_of_force`,
  `test_a_claim_whose_only_source_left_force_is_uncertain`,
  `test_a_claim_whose_other_source_stands_keeps_its_confirmation`,
  `test_the_closure_runs_down_the_whole_chain` (the set closed once, memories
  first); the flip of `Memory.active` moved into
  `knowledge.services.invalidate`.
- SN7 — `test_a_stale_instance_of_the_trip_builds_nothing`,
  `test_a_deleted_trip_builds_nothing`.
- SN8 — `tests/test_catalog.py` (new file, the catalog's own):
  `test_the_selectable_requests_of_a_trip_are_the_ones_that_can_be_chosen`,
  `test_the_requests_of_one_trip_hold_nothing_of_another`,
  `test_an_exclusion_takes_only_the_rows_that_could_still_be_chosen`,
  `test_an_exclusion_of_nothing_writes_nothing`; the status write is
  `catalog.services.exclude`.
- SN9 — `test_a_correction_is_written_once_by_the_database` (an `UPDATE` and
  a `DELETE` refused by the database, migration `0008`; the rollback note in
  ADR-0044).
- SN10 — `test_the_corpus_of_a_walked_trip_is_whole` (a claim carries
  `source_refs`, a memory `original_answer_refs`).
- SN11 — `test_an_address_is_named_in_the_shapes_the_web_writes_it` (a bare
  host, a mailbox, an address glued to a word of the person's language; the
  name of a file of the trip is no address),
  `test_a_private_shape_inside_an_object_is_walked_item_by_item`,
  `test_the_key_shape_is_the_storages_own` (the one grammar of
  `core.storage`, every category and form).
- SN12 — `test_the_state_folds_by_the_revision_each_command_made` (a wall
  clock stepped back an hour between two commands: the later revision wins);
  `create` wraps itself in a transaction (landed with SN3's commit).
- SN13 — `test_the_queries_do_not_grow_with_the_photos` (every kind grown,
  **measured: 13 queries**, the assert holds the builder to 14; the photos
  are read once — `analysis.accepted_in_force` takes the rows read),
  `test_a_hero_chosen_after_the_withdrawal_of_it_stands_protected`,
  `test_a_corrected_claim_that_later_left_force_is_named`,
  `test_the_corpus_of_a_walked_trip_is_whole` (a memory with an event and a
  context photo asserted).
- SN14 — `test_a_claim_may_be_protected_and_the_protection_withdrawn` (the
  refusal of the first round flipped); a protection and a withdrawal take
  nothing out of force, now also for the requests and the plans that cite the
  record (the ADR's own word, aligned in code and asserted in
  `test_a_protection_and_its_withdrawal_take_nothing_out_of_force`).
- SN15 — `advance_revision` and `REASON_CORRECTED` in `trips.services`'s
  `__all__`; ADR-0044 corrected (the photo is the card's addition, not the
  spec's; the next-plan promise goes), the evidence README of round 1
  corrected (the stale-revision test of the API is named as it is), the row
  of PR-15 in `docs/dependencies.md` (written on 13, integrated with 14),
  `docs/architecture-review.md` (the source-change table split, the open
  point resolved), `docs/inventory.md` section 11 (the rights/consent flag as
  the owner's item 12).

```
bash lanes/t.sh B15 tests/test_corrections.py tests/test_api_corrections.py \
     tests/test_editorial_snapshot.py -q -p no:cacheprovider
65 passed                                            exit 0
bash lanes/t.sh B15 tests/test_catalog.py tests/test_knowledge.py tests/test_l4_job.py \
     tests/test_interview_contract.py tests/test_architecture.py tests/test_migrations.py \
     -q -p no:cacheprovider
197 passed                                           exit 0
bash lanes/t.sh B15 tests/test_trips_services.py tests/test_interview_session.py \
     tests/test_l3_plan.py tests/test_core.py tests/test_surface.py -q -p no:cacheprovider
113 passed                                           exit 0
bash lanes/t.sh B15 tests/test_interview_records.py tests/test_interview_effects.py \
     tests/test_interview_transitions.py tests/test_l4_records.py -q -p no:cacheprovider
91 passed                                            exit 0
bash lanes/t.sh B15 tests/test_catalog.py tests/test_knowledge.py tests/test_l4_job.py \
     tests/test_interview_contract.py tests/test_architecture.py tests/test_migrations.py \
     tests/test_trips_services.py -q -p no:cacheprovider    (after ruff/format)
246 passed                                           exit 0
bash lanes/t.sh B15 tests/test_corrections.py tests/test_api_corrections.py \
     tests/test_editorial_snapshot.py -q -p no:cacheprovider   (after ruff/format)
65 passed                                            exit 0
```

## 7. Checks (final state of the branch)

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 305 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
```

The full suite is not run on this computer (the rule of 2026-12-08 22:10);
the Lead pushes the head and reads the six checks of CI.

## 8. The third review round (2026-12-09, ruling `zcode-env/reviews/pr-15-review-v2.md`)

The third review's verdict was FIX FIRST (0 high, 4 medium, 11 low). An agent
began this round and died with the runtime: it committed nothing, and the round
was redone from the clean head `655c165`. Each ruling (Q1-Q14) has its own
commit on the branch, and every ruling named a test. One per ruling:

- Q1 — `test_a_plan_citing_a_memory_of_a_corrected_answer_is_out_of_force`
  (`tests/test_corrections.py`): a funnel about a memory, the answer the memory
  was made from corrected -- the receipt named the plan and `planning` did not;
  seen red first (1 failed of 28). The set a command names is now one function
  of the store (`knowledge.services.named_refs_of`, read from the rows whatever
  `active` stands at); `corrections.invalidated_plans` folds it over the rows,
  and the receipt and `planning` read the same set.
- Q2 — `test_the_closure_runs_down_the_whole_chain` keeps both halves and
  asserts the reason of each deactivation (the chain's second memory names the
  corrected claim and the command), `test_what_a_command_took_out_of_force_is_named`
  (`tests/test_editorial_snapshot.py`, rewritten from `detail: None` to the
  reason -- the test that enshrined the old shape asserts the new one);
  both seen red first (2 failed). The reason is `Memory.inactive_reason`,
  migration `0009` after `0008` -- the model had no place for it (renumbered
  at the integration with its siblings, the fourth round's L9) -- written by
  `invalidate` alone beside the flip it explains, read by the snapshot's
  `out_of_force` diagnostic.
- Q3 — `test_a_command_names_a_running_job_and_asks_the_boundary_again`,
  `test_a_command_names_a_job_that_waits_for_its_retry`: seen red first (2
  failed). `jobs.waiting_of` takes a running job and a failed one that waits
  for its retry; the boundary of the interview is asked again when any live
  job was named.
- Q4 — `test_the_job_of_l3_does_not_return_a_named_plan_as_reused`: seen red
  first (1 failed). The handler of L3 asks the same gate `planning.apply`
  asks (`planning.named_plans`, now public) before it returns a plan as
  reused, and no call is made for it; PR-10's gate replaces this at the
  integration.
- Q5 — `test_a_command_names_the_live_jobs_of_every_layer`,
  `test_the_waiting_jobs_are_read_after_the_revision_is_taken` (the order of
  the two reads recorded through stand-ins): both seen red first. `waiting_of`
  is read after `revision_in_force`, under the trip lock; the receipt names
  every live job of every layer.
- Q6 — `test_a_request_scoped_to_a_memory_taken_out_of_force_is_excluded`:
  seen red first (1 failed). The reach follows the scope of a request too.
- Q7 — `test_a_write_that_takes_the_trips_row_waits_for_the_build`
  (`tests/test_editorial_snapshot.py`, two connections, a read of the build
  gated by an event, the write held off under a `lock_timeout` of 300 ms and
  free after the build commits): seen red first. `build` runs its whole read
  in one transaction with the row of the trip locked; inside a transaction of
  the caller's (PR-16), the caller's lock -- taken with the row -- covers the
  read, and no savepoint of its own is opened (the count of the builder's
  queries stays 13).
- Q8 — `test_the_modules_of_knowledge_import_each_other_one_way_only`
  (`tests/test_architecture.py`, the imports parsed with `ast`): seen red
  first, the cycle named -- `corrections -> l4 -> planning -> corrections`.
  The only use of the `l4` import was the operation name of the queued
  extraction, and the receipt of Q5 names every layer's job: the edge went
  with Q5's commit, and the test holds the line.
- Q9 — `test_the_overview_of_a_named_plan_names_the_cause`: seen red first
  (the overview said `current`). `planning.overview` answers `stale` with the
  cause `corrected` for a plan a command named.
- Q10 — `test_an_address_is_emptied_in_every_shape_alone` (a URL, a `www.`
  host, a bare host, a Cyrillic host, a mailbox, a URL glued to a Cyrillic
  word, a port and a path after a dotted name),
  `test_a_file_a_title_a_number_and_a_name_are_no_address` (`config.py`,
  `Node.js`, `Mr.Smith`, `1.2.3` pass; `и т.д.`, `видео.mp4`, `St.Gallen`
  too), `test_a_key_in_a_dict_key_is_emptied`: all three seen red first --
  the scanner of the second round emptied `config.py`, `Node.js` and
  `Mr.Smith` and missed `пример.рф`. The scan now knows three classes alone
  (a KEY, an ADDRESS, a BARE DOTTED NAME) and walks the keys of an object
  like its values.
- Q11 — no change: `test_the_queries_do_not_grow_with_the_photos` grows rows
  of every kind (the photos, their analyses with their observations and
  objects of the real L1 job, the topics of the real L2, the answers, the
  claims, the memories, the requests, a command of the person) and holds the
  builder to 14 queries (13 measured; re-measured after Q7). The evidence
  README's section 6 says what the test does.
- Q12 — recorded, no code: ADR-0044 amended, item 9 (a corrected answer is
  not extracted again -- it is covered by its applied extraction, so its
  memories stay out of force: the specification's "simple safe invalidation";
  regenerating the L4 layer of a corrected answer is not built in the MVP and
  is an open item with the owner), and the write of the request status moves
  to PR-19's lifecycle at its merge. `PROGRESS.md` carries it.
- Q13 — `test_the_document_carries_the_capabilities` extended (the
  capabilities do not repeat the bands; seen red first);
  `docs/architecture-review.md` describes the code (the route of the commands
  instead of the service that does not exist, and the invalidation table with
  the scope and the one function's set); `PROGRESS.md`'s row of the second
  round corrected (27 corrections stood on the reviewed head, not 22) and the
  migrations test named below.
- Q14 — `test_the_reach_of_a_command_costs_the_same_whatever_the_requests`,
  `test_the_named_plans_cost_the_same_whatever_the_plans` (one and fifty;
  the counts flat). The count tests passed before the change too -- the old
  read was a constant few queries that loaded every row; the change bounds
  the load: `catalog.services.citing` reads the requests a command reaches by
  one query filtered by the references, and `plans_citing` reads a funnel by
  its scope and the variants through a match anywhere in their JSON
  (`jsonb_path_exists`) -- no plan's variants loaded but the matching ones.

## 9. Commands (final state of the branch)

```
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py tests/test_catalog.py -q -p no:cacheprovider
83 passed                                            exit 0
bash lanes/t.sh B15 tests/test_architecture.py tests/test_migrations.py -q -p no:cacheprovider
57 passed (test_migrations.py::test_models_have_no_missing_migration among them)   exit 0
bash lanes/t.sh B15 tests/test_knowledge.py -q -p no:cacheprovider
70 passed                                            exit 0
bash lanes/t.sh B15 tests/test_l3_job.py tests/test_l3_plan.py -q -p no:cacheprovider
59 passed                                            exit 0
bash lanes/t.sh B15 tests/test_jobs_services.py -q -p no:cacheprovider
78 passed                                            exit 0
```

## 10. Checks (final state of the branch)

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK (35 tests)      exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS  exit 0
```

No new runtime dependency; nothing paid is started by this pull request; no
live model call and no network call was made. The full suite is not run on
this computer (the rule of 2026-12-08 22:10); the Lead pushes the head and
reads the six checks of CI.


## 11. The fourth review round (2026-12-09, ruling `zcode-env/reviews/pr-15-review-v3.md`)

The lane took the third review's findings (4 medium, 9 low) over fresh at
`5976404`; the Lead's rulings W1-W6 bind. One commit per ruling, the lows one
each (L5 and L9 are records and stand in this section and in the ADR). The
full suite is not run locally, for CI.

- W1 — `test_a_plan_about_a_memory_the_chain_took_out_of_force_is_named`
  (`tests/test_corrections.py`): the chain's second memory -- deactivated
  through the demotion chain -- plus a funnel about it; seen red first
  (1 failed: the receipt named no plan). The one function of the store returns
  every inactive memory of the trip too (`memories_out_of_force`, one query;
  `invalidate` is their only writer); the receipt names the plan and
  `planning.in_force` takes it out of force.
- W2 — two parts, one commit.
  (a) `test_an_answer_corrected_before_its_extraction_is_not_sent`,
  `test_no_call_is_made_when_every_answer_the_boundary_names_is_corrected`
  (`tests/test_l4_job.py`): seen red first (2 failed). `l4.pending` reads the
  corrections once (one query) and treats an answer a `correct` names as
  covered -- the corrected words are not sent, and no call is paid for them.
  (b) `test_what_the_person_excluded_stands_out_of_the_context`
  (`tests/test_l4_job.py`),
  `test_what_the_person_excluded_stands_out_of_the_input_of_l3`
  (`tests/test_l3_plan.py`): seen red first (2 failed). `l4._read` and the
  input of L3 leave out what `corrections.state(trip).excluded` names -- the
  memory out of the memories, the claim out of the claims (a memory's own
  claims included), the photo out of every topic list -- and an excluded
  memory is no scope of a branch. Done as ruled at that head; the fifth round
  closed what the head left: (a) the excluded answer (F1) and (b) the assets
  and observations of the input of L3, the photos a memory of L4 may keep and
  the claims that name an excluded record (F2, F4) -- section 12 below.
- W3 — `test_the_named_plans_cost_the_same_whatever_the_plans` rewritten: the
  cost test gains command rows (it lacked one), one command row of each kind
  in the first read and fifty-two in the second; seen red first on the
  pre-W3 code (108 queries against 8, run once with the source stashed back).
  `invalidated_plans` folds `named_refs_of_trip` -- one query for the command
  rows, one each for the two memory sets and the inactive ones -- and
  `invalidate` names the receipt's plans by the same function. The per-record
  `named_refs_of` is gone; the ADR names its successor.
- W4 — `test_a_key_in_a_dict_key_is_emptied` flipped to the place without the
  key (`payload.город[key 0]`); seen red first (1 failed). The diagnostic of
  a dict key names `field[key N]`, and what stood under the emptied key is
  named the same way.
- L1 — `test_the_reach_of_a_command_costs_the_same_whatever_the_requests`
  asserts the database does the filtering (`status` an `IN` of the selectable
  ones, `source_refs` a containment `@>`); red demonstrated against a
  temporary Python-filtered `catalog.citing` (1 failed), then restored. The
  plan cost test gains its command row with W3.
- L2 — `test_a_plan_is_named_through_a_variant_that_holds_the_photo`
  (`tests/test_corrections.py`): a photo only a variant offers, after
  `exclude asset:`; red demonstrated against a temporary `plans_citing` that
  matched `options` and `guard_option_ids` only (1 failed), then restored.
- L3 — `test_a_claim_confirmed_on_two_answers_is_demoted_when_the_second_
  follows`: seen red first (1 failed: the claim stayed `user_confirmed`). The
  demotion compares with every reference out of force in the trip
  (`_out_of_force_refs`: the command rows' targets and the inactive
  memories), not with one command's reach.
- L4 — the lock timeout of `test_a_write_that_takes_the_trips_row_waits_for
  _the_build` stands for its transaction alone (`SET LOCAL` inside the
  block); no session-wide state is left on the connection.
- L5 — recorded (ADR-0044, fourth-round item 6): the scanner's classes do not
  cover a local path, a `file:` or `s:` scheme, an IP that passes as a
  number; no new class in this round.
- L6 — `boundary_again` takes the interview of the trip the command named
  (the reverse of its one-to-one, not an unordered `.first()`); the re-ask
  firing for a job of another layer is pinned by
  `test_the_re_ask_takes_the_interview_of_the_trip_and_fires_for_any_layer`
  and recorded in the ADR (fourth-round item 7): one row, one worker run, no
  paid call. The session is one-to-one with the trip, so the change is
  explicitness where the review saw an unordered read; recorded, not hidden.
- L7 — `test_the_overview_of_a_named_plan_names_the_named_plan`: seen red
  first (1 failed: the newest's plan_id was answered). The overview of a
  named plan answers the named plan's own fields.
- L8 — wording: `live_job`'s docstring no longer says the runner does not
  exist on this lane; the Q8 import test's docstring says the parse sees the
  top-level statements alone.
- L9 — recorded: the migration renumbering at the integration, in ADR-0044
  (the fourth round's item 8 and the two migration sentences), section 1
  above and the Q2 bullet of round 3.

Commands of the round (through the lane wrapper, against `lane_b15`):

```
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py tests/test_catalog.py -q -p no:cacheprovider
88 passed  (83 before the round)                     exit 0
bash lanes/t.sh B15 tests/test_architecture.py tests/test_migrations.py -q -p no:cacheprovider
57 passed                                            exit 0
bash lanes/t.sh B15 tests/test_knowledge.py tests/test_l3_job.py \
     tests/test_l3_plan.py tests/test_jobs_services.py -q -p no:cacheprovider
208 passed                                           exit 0
bash lanes/t.sh B15 tests/test_l4_job.py tests/test_l4_records.py tests/test_l4_validate.py -q -p no:cacheprovider
71 passed                                            exit 0
bash lanes/t.sh B15 tests/test_corrections.py tests/test_knowledge.py -q -p no:cacheprovider   (after ruff)
112 passed                                           exit 0
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK                  exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS  exit 0
```

One environmental note: the first run of the round's four files answered
`1 failed, 82 passed` -- `test_catalog.py::
test_the_selectable_requests_of_a_trip_are_the_ones_that_can_be_chosen`, an
ordering flake under the machine's load (two rows sharing `created_at`, the
`pk` tiebreak a UUID); run alone it passed (4 passed) and it passed in every
later run of the file. The test was not changed. No database
`connection timeout expired` was met. The full suite is not run on this
computer; the Lead pushes the head and reads CI.

## 12. The fifth review round (2026-12-09, rulings F1-F9 of
`zcode-env/reviews/pr-15-review-v4.md`)

The lane took the fourth review's findings (1 medium to fix at once, 1 latent
medium, 7 low) over fresh at `f3ab249`; the Lead's rulings F1-F9 bind. One
commit per ruling, records last. The full suite is not run locally, for CI.

- F1 — `test_an_answer_excluded_before_its_extraction_is_not_sent`
  (`tests/test_l4_job.py`), the `exclude` twin of the W2 (a) test: seen red
  first (1 failed: the excluded answer still covered). `l4.pending` reads the
  corrections of both actions in the one query (`action__in`); the module
  docstring of `corrections` says so, and names the one exception the memory
  rows keep.
- F2 — two parts, one commit. `test_an_excluded_photo_is_no_asset_of_the_
  input_and_no_hero_of_a_variant` (`tests/test_l3_plan.py`) and
  `test_a_photo_the_person_excluded_is_refused` (`tests/test_l4_validate.py`):
  seen red first (2 failed). `planning.snapshot` skips a barred asset where
  `assets` is built (one `continue`, its observations dropped with it), and
  `l4.validate` reads the excluded references once and `_memory_problems`
  refuses the photo among event and context photos alike.
- F3 — `test_an_answer_a_correction_covers_is_not_counted_as_waiting`
  (`tests/test_l4_job.py`): seen red first (1 failed: `pending` stayed 1).
  `l4.covered_refs` is the one helper `pending` and `extraction_state` cover
  by: the run and the page say the same.
- F4 — `test_a_claim_naming_an_excluded_record_stands_out_of_the_context`
  (`tests/test_l4_job.py`): seen red first (1 failed: the claim still shown).
  `_usable` in `l4._read` leaves out a claim that names an excluded record as
  its subject or its scope, on its own and among a standing memory's claims.
- F5 — `test_what_the_person_excluded_stands_out_of_the_context` extended
  (`tests/test_l4_job.py`): the excluded claim rides in a second, standing
  memory, and its `claims` carry it no more. Red demonstrated against a
  temporary removal of the linked-claims filter in `_read` (1 failed), then
  restored (the tree holds the filter; the commit carries the test only).
- F6 — `test_a_second_command_names_only_its_own_plans`
  (`tests/test_corrections.py`): red on the pre-F6 code (the second command's
  receipt named the first command's plan too). `invalidate` reads
  `plans_citing(trip, {named_ref, *gone})`, per command, the same three
  queries; `invalidated_plans` still reads once per trip (W3). The reach cost
  test gains a second command row: its setup first sat inside the capture
  (a test bug, fixed), then the counts differed by the one request write the
  first command made and the second had not -- the second memory carries its
  own citation now, and the two commands cost the same.
- F7 — `test_a_claim_confirmed_on_a_corrected_answer_and_a_corrected_memory_
  stands` (`tests/test_corrections.py`): seen red first (1 failed: the claim
  flipped to `uncertain`). `_out_of_force_refs` compares with the `exclude`
  targets of every kind and the `correct` targets of an answer or a claim;
  a corrected memory keeps its force.
- F8 — records: the fourth round's commit count corrected (eleven ruling
  commits `8d6e673`..`8b0c38a`, not nine), section 1 above names `0009`
  (four migrations), the W3 bullet counts fifty-two command rows, the W2
  bullet names what the fifth round closed of (a) and (b); the ADR no
  present tense for the removed `named_refs_of`, and the promises "in no
  context" made true for the claims and the input of L3 with the one
  exception named (a standing memory's own event and context photos) --
  `docs/decisions.md`, the fifth-round amendment.
- F9 — `test_two_rows_of_one_moment_are_read_in_the_same_order_twice`
  (`tests/test_l3_plan.py`): two plans, two failures and two extractions of
  one frozen moment are read as the newest by `created_at`, then `pk`, twice
  the same. `planning.latest`, `planning._why` and the last extraction of
  `extraction_state` order with the `-pk` tiebreak. The catalog test reads
  the selectable requests as a set (F9; the flake section 11 ends with was
  this test, saying an insertion order the id decides). No red: the order
  before was arbitrary, not wrong by construction, so the test pins the
  ruled order.

Commands of the round (through the lane wrapper, against `lane_b15`):

```
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py tests/test_catalog.py -q -p no:cacheprovider
90 passed  (88 before the round)                     exit 0
bash lanes/t.sh B15 tests/test_l4_job.py tests/test_l3_plan.py tests/test_l4_validate.py \
     -q -p no:cacheprovider
82 passed  (76 before the round)                     exit 0
bash lanes/t.sh B15 tests/test_architecture.py tests/test_migrations.py \
     tests/test_knowledge.py tests/test_l3_job.py -q -p no:cacheprovider
154 passed                                           exit 0
bash lanes/t.sh B15 tests/test_catalog.py -q -p no:cacheprovider
  three times in a row, one process each: 4 passed, 4 passed, 4 passed
                                                     exit 0 each
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py     -> OK (35 tests)      exit 0
python -I tools/check_engineering_kit.py .        -> engineering kit: PASS  exit 0
```

No database `connection timeout expired` was met, and the ordering flake of
section 11 did not return (the file passed every run of the round). The full
suite is not run on this computer; the Lead pushes the head and reads CI.

## 13. The sixth review round (2026-12-10, rulings M1 and L1–L7 of
`zcode-env/reviews/pr-15-review-v5.md`)

The fifth review's verdict was FIX FIRST on one line: one medium in its own
line (M1), the rest lows none of the round introduced. The lane took them over
fresh at `d058df0`; the Lead's rulings bind. One commit per ruling, records
last, true for the final head. The full suite is not run locally, for CI.
The proof set: the reviewer's seven files plus `tests/test_architecture.py`
and `tests/test_migrations.py`, ruff, format, `makemigrations --check
--dry-run`, the two engineering-kit commands.

- M1 — `test_the_state_costs_the_same_whatever_the_boundary_named`
  (`tests/test_l4_job.py`): seen red first (1 failed; the exact line:
  `assert len(five.captured_queries) == len(one.captured_queries)` --
  `assert 16 == 6`). `extraction_state` hoists
  `covered_refs(trip, named_refs)` once; the comprehension reads the set. The
  page asked the two queries of the read once per answer named -- a full
  interview, on the order of a hundred queries.
- L1 — two tests, one commit. `test_a_memory_the_person_excluded_is_refused`
  (`tests/test_l4_validate.py`): seen red first (1 failed; the exact line:
  `assert codes(found) == ["ref"]` -- the head accepted the answer whole).
  `test_a_merge_does_not_extend_a_memory_the_person_excluded`
  (`tests/test_corrections.py`): seen red first (1 failed; the exact line:
  `Failed: DID NOT RAISE ApiError` at the `refused` helper,
  `tests/test_corrections.py:83`). `_memory_problems` refuses `existing_ref`
  naming a memory the person excluded -- the refusal the photos of a memory
  already get (F2) --, and `merge_memory` refuses the store's own read of the
  exclusion's set (`_excluded_refs`: the rows of the `exclude` commands, one
  query, where the import of `corrections` would run the wrong way round).
  The row keeps its state (`active` stands; the set the readers honour is
  the commands', and an exclusion has no way back -- `corrections.state`
  folds the rows, and nothing of the fold removes one --, so the store keeps
  the row and the readers keep it out; `test_l4_validate.py::test_an_
  excluded_memory_is_refused` stays as it is; the seventh round trued this
  sentence -- it said the set was reversible, F5).
- L2 — three tests, one commit. `test_a_request_naming_a_record_the_person_
  excluded_is_refused` (`tests/test_l4_validate.py`): seen red first (1
  failed; the exact line: `assert codes(found) == ["ref"]` -- the request was
  accepted whole). `test_the_inputs_of_l3_carry_no_claim_or_request_the_
  exclusion_bars` (`tests/test_l3_plan.py`): seen red first (1 failed; the
  failing line: `assert str(refs.claim_ref(claim)) not in {row["id"] for row
  in barred.source.known_claims}` -- a claim about the excluded photo still
  stood in the known claims). `test_a_draft_about_a_record_the_person_
  excluded_is_refused` (`tests/test_l3_plan.py`): seen red first (1 failed;
  the exact line: `Failed: DID NOT RAISE ApiError` at the `refused` helper,
  `tests/test_l3_plan.py:87` -- the claim draft about the photo was accepted
  and the plan stored). Built as ruled: `services.request_problems` takes
  `barred` (both readers hold the set: `l4.validate` passes the set it reads
  already, `planning.validate` reads it once), and refuses a request whose
  subject, scope, sources or payload references name a barred record;
  `_claim_problems` refuses a claim draft whose subject or scope is one;
  `known_claims` leaves out a claim naming an excluded record as its subject
  or scope; `available_requests` leaves out a request naming one -- the reach
  a command reads (subject, scope, sources). Nothing was stored on the red
  drafts' road after the fix (the `counts` assertions hold).
- L4 — `test_a_claim_confirmed_on_a_corrected_answer_and_on_a_memory_the_
  chain_takes_later` (`tests/test_corrections.py`), the test the reviewer
  names: seen red first (1 failed; the exact line: `assert later.status ==
  "uncertain"` answering `AssertionError: assert 'user_confirmed' ==
  'uncertain'`). The demotion repeats until nothing flips: each pass reads
  what the last wrote, the holders of the pass's demoted claims leave force
  with their reason (Q2), and the chain stops at the pass that demotes
  nothing. The receipt names every claim the chain demoted and every memory
  it took.
- L6 — `test_a_hero_the_person_excluded_later_is_a_named_refusal` and the
  rewritten assertions of
  `test_the_input_names_the_heroes_chosen_so_far_and_the_budget_that_remains`
  (`tests/test_l3_plan.py`). The red here is the old test's own: the test
  that enshrined the bare `ValueError` was seen red first against the named
  refusal (1 failed; the exact line: its `with pytest.raises(ValueError,
  match="active photo")` answering `ApiError: a hero chosen is an active
  photo of the trip: asset:ghost`), and was rewritten to assert the refusal,
  as the rules require for a test that pins the found-broken behaviour; the
  new test of the excluded hero was written with the change (before it, the
  same snapshot raised the bare `ValueError` the old test caught).
  `planning.snapshot` raises `ApiError("plan_input", ..., 422,
  retryable=False)` naming the heroes that are no assets of the input;
  nothing reads `plan_input` and nothing plans again here -- the runner
  answers a 422 with FAILED, `retryable: False` (`jobs/runner.py`), and the
  interview plans again when it is asked for (F8; the seventh round trued
  this sentence -- it said a runner answers by planning again).
- L7 — `test_the_context_reads_the_claims_of_every_memory_once`
  (`tests/test_l4_job.py`), in the style of M1's: seen red first (1 failed;
  the exact line: `assert len(three.captured_queries) ==
  len(first.captured_queries)`). `_read` prefetches the claims of the
  standing memories -- one read for them all, as the memories are one.
- L3 — the extension of `test_what_the_person_excluded_stands_out_of_the_
  context` (`tests/test_l4_job.py`): seen red first (1 failed; the exact
  line: `assert excluded["photo"] not in carried["event_asset_ids"]`
  answering `assert 'asset:4017...' not in ['asset:4017...']`). Ruled
  condition held: the stored row is still read for the problems
  (`_merge_problems` reads `held.event_asset_ids` and `held.context_asset_
  ids`), so the two lists of the context leave the excluded photo out while
  the row keeps its photos whole (asserted against the store). The one
  exception the fifth round named stands removed; the records say so.
- L5 (records, last) — the docstrings of `corrections.invalidated_plans` and
  `knowledge.services.named_refs_of_trip` say the receipt names its own
  reach, per command (F6), and `invalidated_plans` is the one trip-wide read
  the planning makes; the module docstring of `corrections` names no
  exception for the photos a standing memory keeps; `decisions.md` marks the
  superseded sentences (the third round's item 1, the fourth round's items 1
  and 4, the fifth round's item 3 and the consequences' "one exception") and
  carries the sixth-round amendment; the comparison of the last extraction
  with the newest applied one in `extraction_state` breaks the tie of one
  moment by the id (`(created_at, pk) > (created_at, pk)`), as every
  newest-row read of the diff does (F9's tiebreak taken past the reads).

Commands of the round (through the lane wrapper, against `lane_b15`):

```
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py tests/test_catalog.py tests/test_l4_job.py \
     tests/test_l3_plan.py tests/test_l4_validate.py tests/test_architecture.py \
     tests/test_migrations.py -q -p no:cacheprovider
238 passed  (229 before the round; +9 tests: M1 1, L1 2, L2 3, L4 1, L6 1, L7 1)
                                                     exit 0
bash lanes/t.sh B15 tests/test_l4_job.py -q -p no:cacheprovider
28 passed   (after M1, L7)                           exit 0
bash lanes/t.sh B15 tests/test_l4_validate.py tests/test_l3_plan.py tests/test_l4_job.py -q -p no:cacheprovider
87 passed   (after L2)                               exit 0
bash lanes/t.sh B15 tests/test_l4_validate.py tests/test_corrections.py tests/test_knowledge.py -q -p no:cacheprovider
137 passed  (after L1; test_knowledge.py holds the other merge_memory tests)
                                                     exit 0
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_api_corrections.py -q -p no:cacheprovider
88 passed   (after L4)                               exit 0
bash lanes/t.sh B15 tests/test_l3_plan.py -q -p no:cacheprovider
38 passed   (after L6)                               exit 0
bash lanes/t.sh B15 tests/test_l4_job.py tests/test_l4_validate.py -q -p no:cacheprovider
51 passed   (after L3)                               exit 0
bash lanes/t.sh B15 tests/test_corrections.py tests/test_editorial_snapshot.py \
     tests/test_catalog.py -q -p no:cacheprovider
77 passed   (after L2, before the L4 commit)         exit 0
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -X utf8 tools/test_check_engineering_kit.py -> OK (35 tests)     exit 0
python -X utf8 tools/check_engineering_kit.py .   -> engineering kit: PASS  exit 0
```

Commits of the round, one per ruling in the ruled order: `8935719` (M1),
`db1ec61` (L1), `e3fe22c` (L2), `93a02a8` (L4), `3dc7e7d` (L6), `b2bb6ba`
(L7), `3ddef94` (L3), and the records commit (this section, the ADR's
sixth-round amendment, `PROGRESS.md`).

No new runtime dependency, no live model call, no network call, no spending.
No database `connection timeout expired` and no ordering flake was met. The
full suite is not run on this computer (the rule of 2026-12-08 22:10); the
Lead pushes the head and reads CI.

## 14. The round of the CI finding (2026-12-10, run 48414494780 on `b8560e6`)

CI on the sixth round's head: 2 failed, 2584 passed, 3 skipped, the other five
jobs green. The two red are
`tests/test_interview_effects.py::test_a_draft_that_no_longer_names_a_record_
refuses_the_whole_answer` and `::test_what_an_earlier_draft_made_is_taken_
back_when_a_later_one_is_refused`, both `PlanningBlocked` with the cause
`corrected` (`travelbook/knowledge/planning.py:691`, `raise
PlanningBlocked("corrected")` in `barrier`) -- the same two were red on the
fifth round's head `d058df0` (run 48401343457).

**The finding.** The file is PR-11's, untouched since `ee0bef1`; the cause
entered with the fourth round's W1 (`8d6e673`), which added the trip's
inactive memories to what the commands of the person name
(`named_refs_of_trip`, `travelbook/knowledge/services.py:962`, through
`memories_out_of_force`, services.py:887). The tests' helper `excluding`
(`tests/test_interview_effects.py:452` of that head) wrote
`Memory.objects.filter(pk=...).update(active=False)` directly -- a state the
services cannot write (`invalidate` is the only writer of the flip, and it
writes a `Correction` row beside it), which the W1 read answers with "a
command of the person named it". The drafts of the two staged options name the
memory, so `plans_citing` matches the plan (`travelbook/knowledge/
services.py:822-839`), `invalidated_plans` names it
(`travelbook/knowledge/corrections.py:275-286`), and the barrier refuses the
screen and the answer with `corrected` (`travelbook/interview/services.py:562,
884`) before the `invalid_contract` refusal can be reached.

**The road.** The tests' staging is what aged, not the code: every
production state answers the read as W1 states it, and the staging's own
premise -- "the plan made while it existed is still the plan in force (a plan
is known by the topics of the trip, not by its memories)", the helper's
docstring at that head -- is superseded by W1 (a plan about a memory taken out
of force stands in force no more, `decisions.md` 1826-1838). No staging
through the services can keep the drafts naming the memory with the plan in
force: the plan's options carry the drafts, so any plan that still names the
memory is named itself (the W3 read folds the whole trip), and `planning.
validate` refuses a new plan whose drafts name what the person excluded (L2,
`travelbook/knowledge/planning.py:416-419`). The tests were re-staged with
the record that leaves force outside the named set: a request of the trip
that cited the memory (the stand-in row the corrections' own tests write,
`tests/test_corrections.py:397-417`) stands `excluded` by the closure of a
real `exclude` of the story (`catalog.citing` at
`travelbook/catalog/services.py:323-340` and `catalog.exclude` at
`travelbook/catalog/services.py:363-375`), and the drafts name that request.
The plan was read as citing none of what the command took, and stayed in
force -- the reason the round then believed, and a gap the seventh round
closed: the receipt named the request the closure stood `excluded`, but
neither read that names a plan named a request until F2 made them (section
15). The answer is refused by the store as before: `record_claim` and
`create_request` read
the request as no longer in force (`travelbook/catalog/refs.py:26`,
`status != EXCLUDED`). Every assertion is kept verbatim: the 422
`invalid_contract`, the option id, the paths `$.subject_ref` and
`$.options[0].request_drafts[0].subject_ref`, `current(book) is not None`,
and the unchanged counts. The helper `excluding` is gone (its premise is the
thing that aged); the `Memory` import went with it.

Commands (through the lane wrapper, against `lane_b15`; the minimum local
proof, this round's two tests only):

```
bash lanes/t2.sh B15 tests/test_interview_effects.py \
     -k "draft_that_no_longer_names or earlier_draft_made" -q
2 failed, 23 deselected (before the re-stage; the red line is the
`PlanningBlocked` above)                              exit 0
bash lanes/t2.sh B15 tests/test_interview_effects.py \
     -k "draft_that_no_longer_names or earlier_draft_made" -q
2 passed, 23 deselected (after the re-stage)          exit 0
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py -> OK (35 tests)          exit 0
python -I tools/check_engineering_kit.py .    -> engineering kit: PASS  exit 0
```

Commit of the round: `8a5babf` (the two tests re-staged; this section and
`PROGRESS.md` are the records commit). The wider files and the full suite:
CI.

## 15. The seventh review round (2026-12-10, rulings F1–F9 and F8 of
`zcode-env/reviews/pr-15-review-v6.md`, head `f640d72`)

One commit per ruling, records last. The minimum local proof through
`t2.sh`, each ruled test alone; red once before its fix, green once after.

- F1 — `test_a_request_the_closure_took_out_of_the_book_is_no_available_one`
  (`tests/test_l3_plan.py`): seen red first (1 failed; the exact line:
  `assert str(services.ref_of(asked)) not in {row["id"] for row in
  barred.source.available_requests}` -- the request the closure stood
  `excluded` still rode in `available_requests`). `_requests` reads
  `catalog.selectable(trip)` -- the catalog's own definition of what can
  still be chosen; no second list of statuses in `planning`.
- F2 — `test_a_plan_citing_a_request_the_closure_excluded_is_out_of_force`
  (`tests/test_corrections.py`): seen red first (1 failed; the exact line:
  `assert receipt["invalidated"]["plans"] == [str(plan.id)]` answering
  `assert [] == [...]`). The excluded requests join both reads: the
  receipt's `plans_citing` takes `taken["requests"]` into its set, and
  `named_refs_of_trip` folds the new catalog read `citing_excluded` -- the
  requests that stand `excluded` and cite what a command named. The two
  re-staged interview tests stage what is left and true: the person excludes
  the request directly in the catalog (`catalog.exclude(trip, [R])` -- no
  command row, nothing named, the plan stays in force), and the stand-in
  `ComponentRequest.objects.create` gave way to the public maker
  (`knowledge.create_request`, the V08 payload naming the memory the scene
  stands on -- same subject, scope, source, status); every assertion kept
  verbatim (2 passed, 23 deselected; their red is the CI round's, section
  14). The helper `barred` is gone: the third of the three false sentences
  leaves with the helper it stood on.
- F3 — `test_a_draft_whose_reference_is_spelled_otherwise_is_refused_all_
  the_same` (`tests/test_interview_effects.py`, where P01 is the kit's real
  upload, so the upper-cased spelling is one the reader normalizes): seen
  red first (1 failed; `Failed: DID NOT RAISE ApiError` at the kit's
  `refused` helper -- the draft whose subject spelled the excluded photo's
  id upper-cased was accepted). `_claim_problems` compares the `Ref` the
  reader returned, as `services._barred_request_problems` and
  `l4._memory_problems` do.
- F4 — `test_a_request_whose_sources_the_exclusion_bars_is_no_available_one`
  (`tests/test_l3_plan.py`): the test that pins the sources leg -- a topic
  request whose `source_refs` name the excluded photo is no available one
  (seen red once under the mutation the eighth round names (N1) -- the
  sources condition removed at `planning.py:294-298`, restored byte-for-byte
  -- and green once with the three legs of a request the closure did not
  take, 4 passed: the test stands its request after the command now, and the
  sources leg alone keeps it out of the input). For claims the asymmetry
  stands on purpose -- a claim whose
  subject or scope is in force may stand on its other sources, while a
  request's sources are all the evidence it has; the sentence is owed at the
  final truthing and is not said here twice.
- F5 — `test_a_memory_the_person_excluded_takes_no_claims`
  (`tests/test_knowledge.py`): seen red first (1 failed; `Failed: DID NOT
  RAISE ApiError` at the `refused` helper, `tests/test_knowledge.py:65`).
  `add_claims` holds the clause the other writers hold, and `_excluded_refs`
  is gone -- one definition of the set remains (`_out_of_force_refs`), the
  clause of `merge_memory` reads it. The sixth round's record said "the
  reversible set" (section 13, L1): there is no way back
  (`corrections.state` -- an exclusion has no way back, nothing of the fold
  removes one); the sentence says so now.
- F6 — `test_a_story_of_a_memory_the_person_excluded_names_it_no_more`
  (`tests/test_l4_job.py`): seen red first (1 failed; the exact line:
  `assert entry.data()["memory_ref"] is None` answering `assert
  'memory:cc76...' is None` -- the excluded memory's reference rode in the
  payload). `entry_of` drops `memory_ref` when the memory is barred;
  `pending` reads the exclusion's set once and hands it to the entries and
  the context alike.
- F7 — `test_a_failure_of_one_moment_with_the_plan_is_shown_by_the_id`
  (`tests/test_l3_plan.py`): seen red first (1 failed; the exact line:
  `assert said == {...}` answering `assert None == {...}` -- the failure
  written under the frozen moment of the plan itself was swallowed).
  `_why` compares `(created_at, pk)`, the order the newest-row reads take.
- F9 — `test_the_refusal_names_the_unknown_heroes_bounded`
  (`tests/test_l3_plan.py`): seen red first (1 failed; the exact line:
  `assert named.endswith("; and 2 more")` -- the message joined the caller's
  seven heroes whole). `HEROES_NAMED = 5`, `HERO_NAMED_MAX_LENGTH = 80`, the
  rest counted; the details carry the heroes whole.
- F8 (records) — "16 queries for five answers" says six: the M1 test's
  second boundary names the six answers the trip holds
  (`tests/test_l4_job.py::test_the_state_costs_the_same_whatever_the_
  boundary_named`); "a runner answers by planning again" said what nothing
  does -- nothing reads `plan_input`; the runner answers a 422 with FAILED,
  `retryable: False` (`jobs/runner.py`). The sentence of the L6 bullet
  above, the same sentence in the PR-15 row of `PROGRESS.md`, and item 6 of
  ADR-0044 say that now.

The three false sentences of F2 trued: the reason of the CI round's
re-staging (section 14) and the same sentence in the PR-15 row of
`PROGRESS.md` carry the mark -- the closure's receipt named the request, but
neither read that names a plan named a request until F2 made them --, and
the third left with the helper. CARRIED (the Lead rules it at the
integration of PR-16 and PR-19, with both lanes in view): a plan in force
whose draft names a request the person excluded directly in the catalog
offers an option that can only be refused --
`tests/test_interview_effects.py::test_a_draft_that_no_longer_names_a_
record_refuses_the_whole_answer` pins today's behaviour.

Commands (through the lane wrapper, against `lane_b15`; once at the end, the
five files the round changed, in one process):

```
bash lanes/t2.sh B15 tests/test_l3_plan.py tests/test_corrections.py \
     tests/test_interview_effects.py tests/test_knowledge.py \
     tests/test_l4_job.py -q
215 passed                                             exit 0
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py -> OK (35 tests)          exit 0
python -I tools/check_engineering_kit.py .    -> engineering kit: PASS  exit 0
```

Commits of the round: `9d9bb0f` (F1), `6580fb4` (F2), `72e2e25` (F3),
`bc1e6da` (F4), `e13b6c6` (F5), `6768c80` (F6), `42cb361` (F7), `e6380d8`
(F9), and this section with `PROGRESS.md` and `docs/decisions.md` as the
records commit. The wider files and the full suite: CI. The full truthing of
ADR-0044 and `PROGRESS.md` stays the lane's final move before the merge.

## 16. The eighth review round (2026-12-10, rulings N1–N5 of
`zcode-env/reviews/pr-15-review-v7.md`, head `061a10c`)

One commit per ruling, records last. The minimum local proof through
`t2.sh`, each ruled test alone; red once under the named mutation, the file
restored byte-for-byte (`git diff -- <file>` empty), green once.

- N1 — the three barred legs of `planning._requests` are reached by
  requests the closure did not take: the person excludes first, the request
  stands after the command, still a candidate, and the leg alone keeps it
  out of the input. `test_a_request_whose_subject_the_exclusion_bars_is_no_
  available_one`, `test_a_request_whose_scope_the_exclusion_bars_is_no_
  available_one` and the sources leg
  `test_a_request_whose_sources_the_exclusion_bars_is_no_available_one`
  (`tests/test_l3_plan.py`); the sixth round's L2 test and the F4 test
  re-stood their requests after the command, neither claiming a pin it does
  not make. The sources leg seen red once under its named mutation -- the
  sources condition removed at `travelbook/knowledge/planning.py:294-298`,
  the file restored byte-for-byte -- 1 failed
  (`tests/test_l3_plan.py:524`: the sources-bearing request still in
  `available_requests`); the four tests green once, 4 passed, exit 0.
- N2 — `tests/test_l4_job.py:658` and `docs/decisions.md:1965` say six now
  (the boundary named six answers, F8 trued the count), and the docstring
  of `test_a_hero_the_person_excluded_later_is_a_named_refusal`
  (`tests/test_l3_plan.py`) says what the runner answers: FAILED,
  `retryable: False` -- the interview has no path that plans, it refuses
  through `planning.barrier`. The two tests green, 2 passed, exit 0.
- N3 — `test_the_refusal_names_the_unknown_heroes_bounded` asserts a
  literal ceiling on `len(caught.value.message)` (<= 500) besides the
  module's constants: 1 passed, exit 0. Wording only: no red available.
- N4 — `test_citing_excluded_reads_each_place_alone_and_nothing_else`
  (`tests/test_catalog.py`) pins the public read `catalog.citing_excluded`:
  the ref is matched in each of its three places alone, a request of
  another trip is not matched, a request that can still be chosen is not
  matched. Red once under a scratch mutation -- the `.filter(status=EXCLUDED)`
  removed, the file restored byte-for-byte -- 1 failed
  (`tests/test_catalog.py:130`: the candidate row was matched, an extra
  item in the found set); green once, 1 passed, exit 0.
- N5 — wording and cites say what the code does:
  `travelbook/knowledge/services.py:960-964` (a request excluded over the
  catalog with no command behind it names nothing here while nothing it
  cites is named by a command; the read adds it when one of its citations
  is), the plans bullet of the module docstring of `knowledge.corrections`
  and its `invalidated_plans` docstring (a request the closure stood
  `excluded` joins the list a draft can name, F2), the stray line break of
  the `planning.snapshot` docstring joined, and the stale cite
  `travelbook/catalog/services.py:343-355` trued to `citing` (`:323-340`)
  and `exclude` (`:363-375`). Wording only: no test changed.

Proof (one run, the files of the rulings and the modules the wording
touched):

```
bash lanes/t2.sh B15 tests/test_l3_plan.py tests/test_corrections.py \
     tests/test_interview_effects.py tests/test_knowledge.py \
     tests/test_l4_job.py tests/test_catalog.py \
     tests/test_architecture.py -q
276 passed                                             exit 0
```

Checks (final state of the branch):

```
python -m ruff check .            -> All checks passed!                 exit 0
python -m ruff format --check .   -> 306 files already formatted        exit 0
python manage.py makemigrations --check --dry-run -> No changes detected exit 0
python -I tools/test_check_engineering_kit.py -> OK (35 tests)          exit 0
python -I tools/check_engineering_kit.py .    -> engineering kit: PASS  exit 0
```

Commits of the round: `86b00df` (N1), `61060cc` (N2), `c434e5b` (N3),
`ddcefe6` (N4), `0d80300a` (N5), and this section as the records commit.
`PROGRESS.md:60` and the round-7 F4 record in this file were trued with N1
(the round's only PROGRESS edit), and the two carried residuals of the
eighth review join the open items of section 5. The wider files and the
full suite: CI. The full truthing of ADR-0044 and `PROGRESS.md` stays the
lane's final move before the merge.
