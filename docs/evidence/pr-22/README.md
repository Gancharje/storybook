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
