# PR-00 evidence

Commands run on the development machine (Windows x64) on 2026-12-05. Paths are
abbreviated. Nothing here contains secrets, server addresses or personal paths.

## 1. Handoff package

```
$ sha256sum -c SHA256SUMS.txt            → 129 OK, 0 failed (exit 0)
$ python -I -X utf8 <handoff>/tools/validate_handoff.py   → exit 0
PASS: 37 PR cards, 8 JSON schemas, 9 example outputs, 39 component types, 10 reference templates,
      6 documented legacy mismatches; original archive CRC and copied files verified.
PASS: Runware candidate IDs, 5 role mappings, 2 art profiles, 5 transport fixtures, stage budgets,
      offline defaults and PR dependencies.
PASS: 37 PRs, deploy/GitHub requirements present, bulk photo scope deferred by owner,
      200-photo limit preserved.
PASS: 11 skills, 5 agent definitions, 8 immutable prompt hashes, 21 unexecuted eval case
      specifications, architecture and bootstrap docs.
$ python -I -X utf8 <handoff>/tools/estimate_runware_cost.py → exit 0
L1 0.076008
L2_L5 0.0401525
FLUX_edit 0.0504
Qwen_art 0.084798
Total USD 0.2513585 with 25% reserve 0.314198125
$ python -I -X utf8 <handoff>/tools/install_zcode.py --repo <repo>          → dry run, 17 would be copied
$ python -I -X utf8 <handoff>/tools/install_zcode.py --repo <repo> --apply  → 17 copied, exit 0
$ python -I -X utf8 <handoff>/tools/install_zcode.py --repo <repo>          → 17 identical (idempotent)
```

Without UTF-8 mode the validator stops with `UnicodeDecodeError` in its third
block on a machine with a cp1251 system locale (`read_text()` without an
encoding). The package was not modified.

The cost figures are planning arithmetic for one 200-photo book, not measured
usage.

The baseline manifest `docs/handoff-baseline.sha256` is generated from the
handoff files by a script, never typed by hand (two hand-typed digests were
wrong before the generator existed) and checked with the standard tool:

```
$ sha256sum -c  (section agent_kit, run from the repository root)        → 17 OK
$ sha256sum -c  (all other sections, run from the handoff root)          → 58 OK
```

## 2. Reference tests (legacy v0.3 prototype)

Environment: CPython 3.12.16, reportlab 5.1.3, Pillow 13.0.0, svglib 2.5.0,
pypdf 7.2.0, lxml 6.2.1. Fonts supplied through `TRAVELBOOK_FONT_ROOT`
(Noto Serif from notofonts at commit `88da0baa`, Lato from google/fonts at
commit `f3b885d`; hashes in ADR-0004). Each font was downloaded a second time
from the pinned commit and compared byte for byte: 8 of 8 identical.

Run location: a fresh extraction of the reference archive into an empty
directory. Python was started with `-I`; the directory was added to
`sys.path` explicitly because `planning.py` imports `engine`. Both scripts
write into their own directory, so only the copy was modified.

```
$ python -I engine.py      → exit 0
['V00', 'A01', 'A02', 'A03', 'S01', 'S02', 'S03', 'S04', 'S05', 'S06'] 15 checks passed

$ python -I planning.py    → exit 0
template_selection_from_kind: V00, A01, A02, A03, S01, S02, S03, S04, S05, S06
scenario_20_topics_4_stories: status ok, narrative_pages 24, service_pages 4,
                             padding_pages 0, total_pages 28
sparse_topic_fallback: V00
mandatory_missing_blocks / budget_cap_blocks / branch_depth_cap /
idempotent_reservation / user_stop_blocks: all True
```

Comparison of the regenerated outputs with the archived copies:

| File | Result |
|---|---|
| `tests.json`, `planning_tests.json` | Semantically equal; only CRLF versus LF line endings |
| `bindings.json` | 11 leaves differ in the last floating-point digit of `draw_w` / `draw_h` (for example `26.0` versus `26.000000000000004`); content identical |
| `templates_proof.pdf` | 10 pages, 180 × 240 mm, Lato-Regular and NotoSerif-Regular subsets embedded |
| `sequence_proof.pdf` | 3 pages, 180 × 240 mm, same fonts |

The archived proofs additionally embed Times-Roman; the regenerated ones do not
(a different reportlab or svglib build). No check depends on it.

The fifteen renderer checks: ten templates rendered; same content selects A01
and A02; repeatable; no photo selects scene; no visual selects literary
fallback; missing detail, no hero, wrong subject caption, overflow, missing
evidence, incomplete comic and wrong story attachment are rejected; a failed
scene falls back to text; a mandatory failed scene is not silently dropped;
sequence count equals the sum of pages.

## 3. ZCode MCP repair

```
ZCode log:     mcp.server.failed  durationMs 30404 / 30350 / 30394  (default timeout 30000 ms)
Baseline:      Context7 via "npx -y @upstash/context7-mcp"  → initialize answered after 49374 ms
               "npx -y @playwright/mcp@latest --version"    → 6056 ms before any browser launch
Fixed Context7 (HTTP):      initialize 734–1562 ms; tools: resolve-library-id, query-docs;
                            resolve-library-id(django) returned real library entries
Fixed Playwright (local):   initialize 992–1345 ms; 25 tools; browser_navigate(example.com) 4372 ms;
                            browser_take_screenshot produced a PNG
Skills:        11 project Skills discovered at workspace scope; one real invocation succeeded.
Subagents:     not attached in the running session (they need /reload or a new session).
```

## 4. Repository and server readiness

```
$ gh api repos/<owner>/<repo>   → public, default branch main, owner access, Actions enabled
$ python -I peek_structure.py <vps file> --tcp
tcp: <masked>:22 OPEN           (structure only; no value printed; no login)
```

## 5. Engineering kit checks

```
$ python -I tools/check_engineering_kit.py .     → exit 0
engineering kit: PASS — 11 skills, 5 agents, 17 kit files match the handoff baseline, 5 documents,
budget ledger within 5.00 USD, baseline manifest, 27 files hygiene-scanned

$ python -I tools/test_check_engineering_kit.py  → exit 0
Ran 30 tests in 3.7s — OK

$ gitleaks dir . --redact                       (8.30.1, default rules, no allowlist)
no leaks found
```

The first hand-written JSON manifest produced one false positive in Gitleaks
(a path containing `api` next to a 64-hex digest). A trial allowlist proved
too broad, because conditions inside one Gitleaks allowlist are combined with
"or". Instead of suppressing, the manifest was moved to sha256sum format,
where the digest comes first; the default rules are used unchanged.

## 6. Repository settings

```
PATCH /repos/<owner>/<repo> → {"allow_auto_merge":false,"allow_merge_commit":false,
  "allow_rebase_merge":false,"allow_squash_merge":true,"delete_branch_on_merge":true,
  "squash_merge_commit_message":"PR_BODY","squash_merge_commit_title":"PR_TITLE"}
PUT /repos/<owner>/<repo>/actions/permissions → {"enabled":true,"allowed_actions":"all",
  "sha_pinning_required":true}
```

The ruleset that protects the default branch is created before this pull
request is merged; its API result is quoted in the pull-request description.

## 7. Independent review

Two read-only passes were made by general-purpose subagents, because the
project reviewer attaches only after `/reload` (ADR-0017: independent, tool
allowlist not enforced, no secret-bearing context).

* Contracts against the text specification: the schemas, examples and catalog
  agree with each other; against the prose one narrow conflict, ten
  ambiguities and naming drift. Findings and rulings: `docs/architecture-review.md`,
  section 14.
* This pull request: verdict "not ready to merge" — five high, nine medium and
  several low findings, no leaked secret. All high and medium findings were
  fixed before the merge; the list is in the pull-request description. The
  tests of section 5 were written in response to the finding that the checker
  could be bypassed by accident.
