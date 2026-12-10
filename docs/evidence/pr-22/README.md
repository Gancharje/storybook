# PR-22 evidence

Commands run on the development machine (Windows x64), one pytest process at
a time under the load rules of 2026-12-08/09, against the lane's own
database (`lane_v`). Nothing here contains secrets, server addresses or
personal paths. The full suite is not run locally — it runs in CI, on the
head the Lead pushes.

## 1. The live gate: NOT RUN

**The live gate did not run.** There is no provider key and no authorized
session in this environment; the brief and the rules forbid a live call in
this round. Nothing was spent: the ledger stands at zero for this PR, and
every test ran in offline mode (scripted transports, a replaced HTTP step,
synthetic pictures made by the tests themselves). What the live gate —
`manage.py art_probe --live --stage PR-22`, the Lead's, later, through the
budget guard — must still show, and nothing here proves:

- the exact shapes of the provider's answers (`data`, `errors`,
  `imageBase64Data`, `seed`, `cost`) against what the transport reads;
- the handling of `imageBase64Data` at the sizes the profiles ask for;
- the real charges (`cost` per call, the ceilings of
  `ART_COMPUTE_CEILINGS_PATH` against the operator's document) and the
  latency of a submit-plus-poll;
- that the four smokes pass under the stage cap (PR-22: $0.50 of the
  shared $5.00), the Qwen ones only with the route confirmed.

## 2. The integration round (Step A)

The lane's own commits were replayed onto the new base `5c2bcbb` (main
`4cd4636` with PR-05's real runner and PR-06's gateway, PR-07's final head
`09a557b`, PR-20's approved head `946bc30`):

```
git rebase --onto 5c2bcbb 3005f08
→ six own commits replayed, six conflicts resolved        exit 0
git merge-base --is-ancestor 5c2bcbb HEAD                 exit 0
```

Conflicts resolved (the new base's code wins where the file belongs to
PR-05/06/07/20; PR-22's own edit re-applied on top):

| File | The base's side | PR-22's side | Kept |
|---|---|---|---|
| `travelbook/gateway/transport.py` | `OVERLOADED` in `__all__` | the QWEN constants in `__all__` | both |
| `tests/test_gateway_transport.py` | `import logging` | `import uuid` | both |
| `travelbook/gateway/models.py` | `gateway_call_one_prepared` unique constraint | `gateway_call_task_uuid` unique constraint | both (migration `0003` stands past the base's leaf `0002`; no renumbering needed) |
| `travelbook/gateway/config.py` | `ROLE_SETTINGS`, `MAX_SNAPSHOT_BYTES` | the `CEILINGS` setting | both |
| `tests/test_gateway_completer.py` | the `private_text` naming of the fault test | the old `provider_words` naming | the base's naming; PR-22's art.py skip stays only until ruling 5 removes it |
| `docs/decisions.md` | the final ADR-0034 … ADR-0049 | ADR-0051 appended after ADR-0033 | the base's ADRs, ADR-0051 re-applied after them |

Integration fixes the rebase itself demanded (in the ruling-1 commit): the
final `data_uri` reads what a reference's bytes claim, so the tests' fake
reference bytes became real pictures; the final limiter takes `seconds`;
the final guard prices a row by `config.version()`, so the road writes the
digest as `config_version` (ruling H), and the ledger holds an unknown
cost at `reserved_amount(estimate)` — the core's margin — not the bare
estimate. `MAX_ART_ATTEMPTS` is removed as a dead knob (settings, core
config, `.env.example`, the settings tests) with ruling 1.

## 3. The fix round (the rulings, one commit each)

Own commits after the rebase, in order, each with its tests seen RED on
the code before the change (the red runs named), then green:

```
d0d752b PR-22: one attempt per delivery - the cap counted from the rows,
        a rate limit handed to the runner          (ruling 1; RED: the five
        new delivery tests failed on the in-road retry, 5 failed/1 passed)
db602b5 PR-22: every unknown fate of the road reads outcome_unknown - the
        gate stops on it and on a refused key      (ruling 2; RED: the
        server_error and protocol categories answered provider_unavailable,
        the gate ran past a refused key, 3 failed)
51343b5 → amended as 3defd14 PR-22: nothing not run escapes the poll - a
        task the provider accepted ends unknown, never at zero
        (ruling 3 / H2; RED: the three poll shapes and the road test
        answered rate_limited or refused, 4 failed)
488498e PR-22: a delivery whose worker died is answered by polling the
        UUID its row keeps - never a second submit (ruling 4 / H3; RED:
        the dead-worker rows were settled unknown and refused, 2 failed)
57ff839 PR-22: the gateway stores nothing - the road returns the validated
        bytes and the caller stores them           (ruling 5 / M6; RED: the
        architecture pin found travelbook.gateway.art importing
        core.storage, 1 failed)
d0d0caa PR-22: a picture refused locally is a failed attempt at the cost
        the provider named, never the standing result (ruling 6 / H4; RED:
        the row answered succeeded, 2 failed)
2f48f61 PR-22: the road of a transport that can pay is never made without
        the guard, and the person's figure ends an unpaid-known call once
        (ruling 7 / H6+H5; RED: make_art_caller wrapped a PAID transport
        without a guard, 1 failed; the H5 pin was green at once — PR-07's
        resolve already writes the figure, as the ruling says)
b08d848 M1: the body's errors are read as their catalog says - a conflict
        by its code is polled, a named overload keeps its wait
        (RED: 3 failed — the conflict by code hit server_error, the named
        overload lost its retryAfter, a status answer's body named no wait)
3cf90ec M2: the seed key is omitted where no seed was named
        (RED: generator_problems rejected seed null, 1 failed)
e7b6672 M3: a palette and every other mode is converted before the rebuild
        (RED: a palette PNG read back as (0, 0, 0), its indices, 1 failed)
3cc63b0 M4: the settings of the art road are validated at start-up
        (RED: a truthy route string passed, "0.000000001" and "1E+400"
        admitted, a numeric source admitted, problems read the process's
        own ceilings path, 4 failed)
1b59ad3 → amended as 416dbeb M5: the sides, the seed and the byte bound of
        the prompt are read before any arithmetic, and a reference proves
        it is stripped
        (RED: qwen height 0 raised ZeroDivisionError, bool/negative/string
        and oversized seeds passed, no prompt bound, EXIF and XMP passed,
        5 failed)
79b9010 L1: the guard is told nothing of an attempt it refused
        (RED: the guard was told of the end of an attempt it refused,
        1 failed)
bda37f5 L2: a pin that an endless wait names no wait - the road makes no
        wait of its own (green at once: the base's `_seconds` keeps a wait
        only finite; the in-road sleep of the old L2 is gone with ruling 1)
99eb543 L3: the record names where its cost comes from and that it is
        generated, and ceilings stand for compute-billed models alone
        (RED: no cost_source and origin on the record; a fixed-billed
        model took a ceiling, 2 failed)
433b1d2 L4: the address is checked before any request - only https, no
        local, private or reserved host - and the failures of the polls
        honour the deadline (RED: thirteen forbidden addresses were posted
        to, the http step checked nothing, failing polls raised their 5xx
        past the deadline, 15 failed)
```

M6 (the storage exception pinned) is ruling 5's commit: the architecture
test `test_the_gateway_road_imports_no_storage` pins that no road module
under `travelbook/gateway/` imports `core.storage` — the operator commands
under `management/` are callers (the gate stores what it accepts, as
ruling 5 names the gate a caller) and stand outside the pin; the
completer's storage scan no longer skips `art.py`. M7 (the gate's tests
and its stop on a refused key) is ruling 2's commit. M8 is the records
(the last commit of the round).

## 4. Tests at the round's head

Every count is the output of exactly the command printed, one pytest
process at a time, from
`bash lanes/t.sh V <files> -q -p no:cacheprovider`:

```
tests/test_gateway_art.py tests/test_gateway_art_transport.py
tests/test_gateway_completer.py tests/test_architecture.py
→ 282 passed                                             exit 0
tests/test_jobs_services.py tests/test_settings.py
tests/test_gateway_config.py
→ 257 passed, 1 skipped                                  exit 0
tests/test_budget_guard.py tests/test_budget_commands.py
tests/test_migrations.py tests/test_gateway_record.py
tests/test_limiter.py
→ 132 passed                                             exit 0
tests/test_jobs_worker.py
→ 1 failed, 59 passed                                    exit 1
tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs
→ 1 failed in 15.08s   (alone; again alone after a pause: 1 failed, 72s)
tests/test_artwork.py tests/test_catalog.py
→ 172 passed                                             exit 0
```

`tests/test_jobs_worker.py::test_the_heartbeat_keeps_the_lease_while_the_handler_runs`
is the known environmental flake of this machine (the load rules of
2026-12-08 name it): it failed inside the batch and twice alone, under
this machine's load with the real clock. It is reported as environmental
and never changed; CI judges it.

PR-20's test files are unchanged by this round and green on this head
(`tests/test_artwork.py`, `tests/test_catalog.py` above); PR-07's
`tests/test_limiter.py` green above; the settings, record, budget and
migration files of the base green above.

## 5. Lint, migrations, kit

```
python -m ruff check .                    → All checks passed!   exit 0
python -m ruff format --check .           → 249 files already formatted, exit 0
python manage.py makemigrations --check --dry-run
                                          → No changes detected  exit 0
python -I tools/test_check_engineering_kit.py
                                          → OK                   exit 0
python -I tools/check_engineering_kit.py .
                                          → PASS (283 files hygiene-scanned,
                                            budget ledger within 5.00 USD) exit 0
```

## 6. Records

ADR-0051 in `docs/decisions.md` is corrected statement by statement against
the code of this head (the delivery model and the rows-counted cap, the
outcome table's refused picture and poll rows, the storage moved to the
caller, the ceilings' compute rule and bounds, the start-up validation,
the address rule, the guard rule, the gate's stops). `docs/dependencies.md`
already carries the PR-22 row (`Write: 06, 20; Integrate: 07; Merge after:
20; External: live art gate ≤ $0.50`) — nothing was added. `PROGRESS.md`
carries the PR-22 entry of this round.

## 7. The security round (S1, S2)

The security job of CI (run 48344760365 on `e7c4e68`, job `security`, the
other five jobs green) named one finding: bandit B310 at
`travelbook/gateway/transport.py:739` — the `urlopen` of `_urllib_post`.
The first request was checked against the address rule, but `urllib` follows
a 30x on its own, with no look at the target a redirect names. The round
adopted the repository's own idiom (`tools/fetch_fonts.py`,
`tools/check_pins.py`, `tools/check_licenses.py`): one opener of the module,
built with a `_CheckedRedirect` handler whose `redirect_request` refuses any
hop `_endpoint_fault` refuses (raising `URLError` with the fault) and
otherwise delegates to the parent; `_urllib_post` opens through that opener
(`_opener.open`), never through the global `urlopen`. Commit `d660f77`.

The ruling names `tests/test_gateway_transport.py` for the new tests; the
tests of `check_image_endpoint` themselves live in
`tests/test_gateway_art_transport.py`, which was run as well (it pins
`_urllib_post` directly). The four new tests stand in
`test_gateway_transport.py`, after the SDK road's own redirect test.
(Corrected by the round of 2026-12-10, F2: the handler no longer asks any
question of any hop and never delegates to the parent — no redirect is
followed at all; see section 8.)

Red first (`bash lanes/t.sh V tests/test_gateway_transport.py -q
-p no:cacheprovider -k "redirect_off_https or local_or_private or
parents_request or checked_opener"`): **6 failed, 48 deselected** on the
code before the change — the tests name `transport._CheckedRedirect` and
`transport._opener`, which did not exist. For the three handler tests (a)–(c)
a red by refusal was not possible without the handler — the old code had no
hook in the redirect path at all; a direct call of the parent's
`urllib.request.HTTPRedirectHandler().redirect_request` for the same hops
returned the follow-on `Request` (a plain-http target and loop-back and
private targets alike), which is the old behaviour the handler now refuses.
Test (d) failed on the old code at the monkeypatch (`_opener` missing); with
the opener in place it pins that the step asked the opener — with the
timeout — and that the global `urlopen`, replaced by an alarm, is never
asked.

Counts and commands at this head, one pytest process at a time:

```
bash lanes/t.sh V tests/test_gateway_transport.py tests/test_gateway_art.py
     tests/test_gateway_completer.py tests/test_gateway_art_transport.py
     tests/test_architecture.py -q -p no:cacheprovider
                                          → 336 passed            exit 0
python -m ruff check .                    → All checks passed!    exit 0
python -m ruff format --check .           → 250 files already formatted, exit 0
python manage.py makemigrations --check --dry-run
                                          → No changes detected   exit 0
python -I tools/test_check_engineering_kit.py
                                          → OK (35 tests)         exit 0
python -I tools/check_engineering_kit.py .
                                          → PASS (285 files hygiene-scanned,
                                            budget ledger within 5.00 USD) exit 0
python -m bandit --quiet --severity-level medium --recursive travelbook
     tools --config pyproject.toml        → no findings           exit 0
```

Bandit's own metrics at this head: medium 0, high 0 — the finding is
closed, not silenced. Six low findings remain, below the gate the job runs
and all pre-existing (five in `tools/pg_cluster.py`, one
`assert_used` in `travelbook/gateway/completer.py`; no file of this round
holds one). Proof the scan still sees the shape: the pre-change file read
from git and fed to the same bandit flags the same B310 (`<stdin>:739`).

Records (S2): ADR-0051 gained item 10 — a redirect is followed only to an
address the road may post to, the check of the first request for every hop;
`PROGRESS.md` carries the round. `docs/dependencies.md`: nothing was added
(no new dependency; the opener is the standard library's). Nothing was
spent and no live call was made; section 1 above still holds for this head.

## 8. The fix round after the second review (F1–F7, L1–L8), 2026-12-10

The second independent review (`pr-22-review-v2.md`, verdict FIX FIRST) was
built one commit per ruling on head `7158dc7`. Every ruled test was seen
red on the code before its change, then green. The exact failing lines:

- F1 `test_a_dead_worker_s_poll_that_is_refused_ends_unknown` —
  `assert ('provider_refused', False) == ('outcome_unknown', False)`; the
  429 case failed as `rate_limited` — 3 red, then 3 green.
- F2 `test_a_redirect_is_an_answer_not_a_hop` — `assert road.asked ==
  [BASE]`, the left side four hops longer: the foreign host was followed —
  1 red, then 1 green. This test REPLACES the pin of section 7 that a
  redirect to a foreign host is followed: the ruling, not a weakening.
- F3 the five spelling addresses and the foreign host — `Failed: DID NOT
  RAISE ImproperlyConfigured` each — 6 red, then 19 green (the
  parametrized refusal list). The transport tests' stand-in base address
  became the host the snapshot's api_base names; no test of the road opens
  a socket either way.
- F4 `test_an_accepted_call_is_never_paid_again` — `Failed: DID NOT RAISE
  ApiError` (the second attempt was paid) — 1 red, then 1 green.
- F5 `test_a_figure_no_column_keeps_ends_the_call_unknown` —
  `decimal.InvalidOperation` escaped at `art.py:552` — 1 red, then 1 green.
- F6 `test_the_person_s_rule_takes_the_longest_attempt_bound` — `Failed:
  DID NOT RAISE CommandError` (120 s stood past the 90 s vision bound) —
  1 red, then 1 green.
- F7 `test_a_reported_cost_settles_the_call_at_it` — `assert '' ==
  'provider'` — 1 red, then 1 green.
- L1 `test_the_poll_asks_with_the_time_it_has_left` and
  `test_the_poll_makes_no_call_past_its_deadline` — `assert 100.0 <= 5.0`
  and `assert 2 == 1` — 2 red, then green.
- L2 `test_a_row_written_between_the_read_and_the_write_is_refused_underway`
  — the raw `IntegrityError ... gateway_call_one_prepared` escaped (the
  test reads the mapping under its own savepoint, the way a call in
  autocommit runs), and
  `test_a_row_settled_between_the_reserve_and_the_start_pays_nothing` —
  `Failed: DID NOT RAISE ApiError` — 2 red, then 2 green.
- L3 `test_a_road_that_cannot_be_addressed_is_refused_before_the_row` —
  `Failed: DID NOT RAISE ConfigError`, both parametrizations — 2 red, then
  2 green.
- L4 `test_a_colour_key_is_kept_as_the_alpha_it_names` —
  `{'alpha_channel': False, 'transparent_pixels': False} != {...: True}` —
  2 red, then 2 green.
- L5 `test_a_reported_seed_outside_the_provider_s_bound_names_none` —
  `assert 4294967296 is None`, `assert -1 is None` — 3 red, then 4 green.
- L6 `test_the_gate_stops_on_a_refused_picture` — `assert None ==
  'invalid_output'` — 1 red, then 1 green.
- L7 `test_a_delivery_of_a_job_whose_revision_moved_pays_nothing` and
  `test_a_job_of_another_trip_is_refused_before_a_row` — the first failed
  as `TypeError: ... unexpected keyword argument 'still_held'`; the
  second's red was not that TypeError (its call passes no hook) — re-run
  under the check disabled, the call of another trip was not refused: a
  row was written and the delivery proceeded to a transport with no
  script, ending `ApiError` (internal), the `ValueError` never raised
  (L1: the record says what was actually run and seen) — 2 red, then 2
  green.
- L8 is a record: the per-model figure the budget reserves —
  `price.per_image`, the operator's ceiling for a compute-billed model, the
  snapshot's fixed candidate price otherwise — whatever the sides are,
  while the snapshot's own measurements triple from 1K to 2K; the per-size
  figures are PR-32's calibration item (ADR-0051, item 5).
- Tests made exact (one commit): the category named per status instead of
  compared with the function that produces it; the bomb asserted by its own
  guard ("does not decode"), not the size rule its declared 30000 x 30000
  trips anyway; the metadata test answers with text chunks and a profile of
  the provider's own, so the empty info is the stripping; the ledger's
  spend and the report's `accepted_outputs` asserted where they never were;
  the real module opener pinned as holding the checked redirect handler;
  and the two poll tests drive the categories directly, the deadline one
  the three failures cannot outlive. The ruling names the mutation as the
  proof: the poll conversion deleted under the driven tests reads
  `assert 'rate_limited' == 'timeout'` and `assert ('rate_limited', True)
  == ('outcome_unknown', False)`; restored exactly, then green. The dead
  `urlopen` alarm was removed with its ADR sentence — patching the global
  `urlopen` guarded nothing the module's own opener does not.

The final green run, once, on the round's final tree:

```
bash lanes/t2.sh V tests/test_gateway_art.py tests/test_gateway_art_transport.py
     tests/test_gateway_transport.py tests/test_gateway_config.py
     tests/test_architecture.py tests/test_budget_commands.py
     tests/test_budget_completer.py -q        → 366 passed            exit 0
python -m ruff check .                        → All checks passed!    exit 0
python -m ruff format --check .               → 250 files already formatted
                                                                      exit 0
python manage.py makemigrations --check --dry-run
                                              → No changes detected   exit 0
python -I tools/test_check_engineering_kit.py → OK (35 tests)         exit 0
python -I tools/check_engineering_kit.py .    → PASS (285 files hygiene-scanned,
                                                budget ledger within 5.00 USD)
                                                                      exit 0
```

Full suite: not run locally, for CI. `docs/dependencies.md`: nothing was
added. Nothing was spent and no live call was made; section 1 above still
holds. The live gate (cap 0.50) remains the Lead's, after this round.

## 9. The fourth review (M1, M2, L1–L6), 2026-12-10

The fourth review (`pr-22-round-v4.md`, the additions and the rulings M1,
M2, L1–L6) was built one commit per ruling on head `2ac8f48`. The runtime
change this round is one line of behaviour in each of two fences and one
in the key check; the rest is records. Every ruled test was seen red on
the code before its change, then green; the mutations of the pins were
restored byte-for-byte (proven by `git -C lanes/V diff` printing nothing on
the mutated files). The exact failing lines:

- M1 `test_the_fence_fails_closed_when_the_snapshot_names_no_api_base` —
  `Failed: DID NOT RAISE ImproperlyConfigured`, both parametrizations
  (the empty answer and the ConfigError; the fence answered None and the
  silent 200 opener let the post through) — 2 red, then 2 green. The pin
  `test_a_forbidden_snapshot_base_is_still_refused_by_the_address_fence`
  (c) — the snapshot's own `api_base` named `https://127.0.0.1/v1`, equal
  to `RUNWARE_BASE_URL`, still refused behind it by the address fence —
  red under the mutation `_endpoint_fault` answers None
  (`Failed: DID NOT RAISE ImproperlyConfigured`), green restored; the
  existing foreign-host pin (d,
  `test_a_foreign_host_is_refused_before_any_request`) stayed green. One
  change in `_base_host_fault`: the empty answer and the ConfigError of a
  snapshot that names no `api_base` now both answer the fault ("the image
  road posts to the host of the model snapshot's api_base, and the
  snapshot names none") through both uses, the check the configuration
  serves and the step that posts. `config.py` was not edited; the tests
  monkeypatch `transport.config.api_base`.
- M2 `test_check_refuses_a_blank_key_by_name` —
  `Failed: DID NOT RAISE ImproperlyConfigured` (the blank key raised the
  transport's `TransportError(REFUSED)`, not the named refusal `check()`
  promises) — 1 red, then 1 green. `check()` maps that category to
  `ConfigError("RUNWARE_API_KEY is not set: the image road has no
  credential")`. The key is read once, in `_bearer`; inside an attempt the
  blank key stays `TransportError(REFUSED)`, pinned by the unchanged
  `test_without_a_key_the_attempt_is_refused_before_any_request`.
- L1 the record at section 8 above, the two L7 tests: the second's red is
  now recorded as it was actually run and seen — its call passes no hook,
  so the recorded `TypeError: ... unexpected keyword argument 'still_held'`
  could not apply to it; re-run under the trip check disabled, the call of
  another trip was not refused: a row was written and the delivery
  proceeded to a transport with no script, ending `ApiError` (internal),
  the `ValueError` never raised.
- L2 the docstring of `test_the_deadline_ends_the_polling_even_when_the_polls_keep_failing`
  now says what the test does (the deadline given has already passed when
  the first poll would be built, so the polling makes no request of its own
  and the attempt ends with the deadline's unknown). The ruling's
  parenthetical "(no redirect is followed)" matches no test in this file,
  in this or any earlier round (`git log -S` finds no redirect test here);
  the docstring says what the test does, and the redirect rule itself stays
  pinned where it lives, in `test_gateway_transport.py`.
- L3 `test_still_held_runs_without_a_job_and_a_refusal_pays_nothing` —
  `Failed: DID NOT RAISE ValueError` (the caller's `still_held` check was
  skipped for a call without a job and the refusal never came) — 1 red,
  then 1 green. `art.py` now runs `still_held` whenever one is given,
  with a job or without one, as the completer runs it.
- L4 `test_the_http_step_opens_with_the_checked_opener_not_the_global_urlopen`
  gained the assertion that no handler of the module's own opener is a
  redirect handler that follows — `Failed: no handler of the module's own
  opener may follow a redirect` when the `_CheckedRedirect` handler is
  removed from the real opener — 1 red, then 1 green.
- L5 (a) the "no … private … host" records: `docs/decisions.md` item 1
  (the address rule) is trued — it now names the M1 refusal too
  ("whatever `RUNWARE_BASE_URL` says: the host is the snapshot's alone to
  name, and no other fence answers for a snapshot that names none"). The
  other three locations were verified true as history and left alone:
  decisions.md item 8's tail (the guard is told nothing of an attempt it
  refused; the HTTP step is the module's own opener), README section 7
  (the S1 round's record, with the F2 correction note beside it), and
  `PROGRESS.md:130-131` (S1's record, superseded by the F2 record that
  follows it). (b) the tRNS colour-key test
  `test_a_colour_key_is_kept_as_the_alpha_it_names` (and the palette one)
  on this Pillow 13:
  `bash lanes/t2.sh V tests/test_gateway_art.py -q -k "colour_key or
  palette_picture"` → 3 passed; the road keeps the key through its small
  mode guard (`art.py:324-327`) — a finding needs no new guard, and the
  test pins the kept key.
- L6 `docs/decisions.md` ADR-0051, item 9 names the `invalid_output`
  stop of the gate among its stops ("at a picture this build refused after
  it was paid for").

The commits of this round (newest first): `5d482bc` (L5 — the address
record and the colour-key verification), `0223b24` (L6), `2cf02e7` (L1),
`1488ea7` (L2), `a891f7c` (L4), `0c00216` (L3), `8664706` (M2),
`be43159` (M1); `7ca8f4a` is `PR-22: ruff`, the formatter's two signature
wraps in the two test files it named, re-run green. L6's commit precedes
L5's: the L6 edit was already in the tree when L5(a) audited the records
and trued item 1 — the theme of L5's commit is the L5 records themselves.
Ruff's rewrap changed no assertion, only layout; the round's RED lines
above were seen on the pre-rewrap text of the same assertions.

The final green run, once, on the round's final tree:

```
bash lanes/t2.sh V tests/test_gateway_art_transport.py tests/test_gateway_transport.py
     tests/test_gateway_art.py -q          → 211 passed            exit 0
python -m ruff check .                     → All checks passed!    exit 0
python -m ruff format --check .            → 250 files already formatted
                                                                   exit 0
python manage.py makemigrations --check --dry-run
                                            → No changes detected  exit 0
python -I tools/test_check_engineering_kit.py → OK (35 tests)      exit 0
python -I tools/check_engineering_kit.py .  → PASS (285 files hygiene-scanned,
                                               budget ledger within 5.00 USD)
                                                                   exit 0
```

(The formatter's first pass named the two signatures; `7ca8f4a` reformats
them, and the checks above ran after it, on the final tree.) Full suite:
not run locally, for CI. Nothing was spent and no live call was made;
section 1 above still holds. The live gate (cap 0.50) remains the Lead's,
after this round.
