# PR-00 — Inventory and implementation lock

Date: 2026-12-05. Scope: facts found while setting up the engineering environment,
before any product code exists. Nothing here is a claim that the MVP works: gates
are listed at the end with their real status. No secrets, credentials, server
addresses or personal paths appear in this document (see `AGENTS.md`).

## 1. Handoff package (the technical baseline)

| Item | Value |
|---|---|
| Package | `TravelBook_MVP_Handoff_v1.4_ZCode.zip` |
| Archive SHA-256 | `5d33f6fe…2c943` (full digest in `docs/handoff-baseline.sha256`, a sha256sum-format manifest) |
| Integrity | 129 of 129 files listed in `SHA256SUMS.txt` verified; 130 files total |
| Location | Outside the repository; path recorded by the user-level variable `TRAVELBOOK_HANDOFF_DIR` |
| `tools/validate_handoff.py` | PASS (all four blocks): 37 PR cards in dependency order, 8 JSON Schemas, 9 example outputs, 39 component types, 10 reference templates, 6 documented legacy slot-role mismatches, Runware candidate IDs, stage budgets, 11 skills, 5 agents, 8 immutable prompt hashes, 21 unexecuted eval case specifications |
| `tools/estimate_runware_cost.py` | PASS — planning arithmetic only: baseline book $0.2513585, with 25% reserve $0.314198125. Not measured usage |
| `tools/install_zcode.py` | Dry run then `--apply`: 17 project files copied into this repository, byte-identical to the package, idempotent re-run, no conflicts |
| Older packages on disk | v1.0 and v1.3 exist but are superseded and were not used |

Environment note: the validator must be started in Python UTF-8 mode
(`python -X utf8`) on a Windows machine with a cp1251 system locale, because its
third block calls `read_text()` without an explicit encoding. The package was not
modified.

## 2. Repository baseline

| Item | Value |
|---|---|
| Repository | `Gancharje/storybook` (public; the owner chose the name, the product is TravelBook) |
| Default branch | `main` |
| Before PR-00 | One commit `f7f40d2` "Initial commit" containing a one-line README; no code, no workflows, no branch protection |
| Access | Owner access through the GitHub CLI (push, pull requests, merge, settings) |
| Transport | SSH with an existing account-level key, configured for this clone only (`core.sshCommand`) |
| GitHub Actions | Enabled for the repository |
| Merge settings at inventory time | Merge, squash and rebase commits all allowed — changed by PR-00, see ADR-0011 |

## 3. Development machine

| Component | Found | Consequence |
|---|---|---|
| OS | Windows 11 (10.0.26200), x64 | Tests that need POSIX behaviour run in CI |
| Git / GitHub CLI | git 2.54.0, gh 2.92.0 | OK |
| Python | 3.12.10 (system), 3.14.5 also installed; uv 0.13.8 | Project pins Python 3.12 |
| Node.js | 24.15.0, npm 11.12.1 | Used for tooling only |
| Docker | Not installed; WSL not installed | Compose builds and image tests run in CI and on the server; installing Docker Desktop needs administrator rights (owner decision) |
| PostgreSQL | 16 installed as a Windows service, SCRAM authentication, no local role for development | Tests use a private cluster started with the shipped `initdb` on a separate port (ADR-0003) |
| Redis | Not installed | Broker-dependent tests run in CI with a real Redis; unit tests use eager mode |
| Fonts | No Noto Serif or Lato on the system | Fetched under the SIL Open Font License into a local font root, not committed (section 7) |
| OpenSSH | 10.3 | OK |

## 4. ZCode environment

| Item | Status |
|---|---|
| Model | GLM-5.4 (Z.AI coding plan) — the development agent, not a runtime model |
| Reasoning effort | Levels `low`, `high`, `max`. The owner instructed maximum effort for this project (ADR-0016), where the handoff suggests high or normal. The value chosen in the session slider cannot be read from inside the session |
| Context window | Recommended 500K for GLM-5.4, applied automatically by smart configuration; no overrides configured |
| Tool Search | Currently off. Switching it to Auto (Settings → Behavior and tools) loads tool definitions on demand and lowers token usage when many MCP servers are installed; it is a user-level setting that applies to new sessions |
| Goal Mode | Available (`/goal <objective>` in the composer); it is started by the user, one goal per session |
| Project Skills | 11 installed in `.zcode/skills/`, discovered by ZCode at workspace scope and load-tested with a real invocation |
| Subagents | 5 installed in `.zcode/agents/`; take effect after `/reload` or a new session |
| MCP: Context7 | Was failing: the stdio server launched through `npx` needed 49.4 s to answer `initialize`, longer than the 30 s default. Reconfigured to the HTTP endpoint; handshake 0.7–1.6 s, `resolve-library-id` returned real results |
| MCP: Playwright | Was failing for the same reason. Reinstalled locally, pinned to `@playwright/mcp` 0.0.86 and started directly with Node and the installed Chrome in headless mode; start 1–10 s, 25 tools, real navigation and screenshot verified |
| Plugins | `github` 0.1.4, `mimosa` 1.0.4, `computer-use` enabled; built-in `browser-use`, `pdf`, `documents`, `presentations`, `spreadsheets`, `image-search`, `skill-creator`, `zcode-guide` available |
| Official marketplace | 75 plugins reviewed. None targets Django, prompt engineering, LLM evaluation, code analysis, performance testing or deployment beyond `github`. No additional plugin installed (ADR-0007) |

## 5. Runware (provider)

Key: present outside the repository, supplied by the owner. Only its presence was
checked. It is not loaded into any environment yet; it will be placed in a
git-ignored local environment file in PR-07, after the budget guard exists.

Official documentation was read on 2026-12-05 (no API calls, no spend):

| Model ID | Modalities | Price per 1M tokens (input / cached / output) | Context | Notes |
|---|---|---|---|---|
| `google:gemma@4-31b` | text, image and video input → text | $0.102 / $0.012 / $0.297 | 256K | Zero Data Retention listed as available; OpenAI Chat Completions format |
| `deepseek:v4@flash` | text → text | $0.076 / $0.014 / $0.153 | 1M (384K max output) | "Zero retention"; thinking and non-thinking modes; JSON output |

| Model ID | Billing | Published measurements | Limits |
|---|---|---|---|
| `runware:400@4` (FLUX.2 klein 4B) | compute time | 1024²·4 steps ≈ $0.0011; 2048²·4 steps ≈ $0.0033; reference edit 1024² ≈ $0.0021 | steps 1–50 (default 4); width/height 128–2048 in steps of 16; 1–4 reference images; Zero Data Retention listed as available |
| `alibaba:qwen-image@2.1-turbo` | per image | ≈ $0.014133 per output | width/height 192–4096, area 0.26–4.19 MP, aspect 1:8–8:1; 1–10 reference images; prompt extension and thinking are switches; no Zero Data Retention statement on the page |

These values match the candidate snapshot shipped with the handoff. They are
documentation, not verified account capabilities: structured-output support,
parameter names, real token counts for photos, rate limits and actual charges
are first measured in PR-07 under its $0.25 cap. The missing Zero Data
Retention statement for the Qwen image route is a consent item before any real
photo is sent to that model.

## 6. Hosting (production target)

The owner-provided Linux VPS is recorded in a credentials file outside the
repository. Only the structure of that file was inspected: connection details,
an SSH account with a password, control-panel details and instructions. One
readiness check was made: the SSH port answers. No login, no change. The
password was transmitted in a file, so it must be rotated and replaced by a
dedicated deploy key before PR-35 (ADR-0010). Provider, address, domain and
hosting details are deliberately not published here.

## 7. Reference tests (legacy v0.3 prototype)

Run in an isolated copy with Python 3.12.16, reportlab 5.1.3, Pillow 13.0.0,
svglib 2.5.0, pypdf 7.2.0 and the fonts below.

| Command | Result |
|---|---|
| `engine.py` | exit 0 — ten templates rendered (`V00 A01 A02 A03 S01 S02 S03 S04 S05 S06`), 15 checks passed |
| `planning.py` | exit 0 — all checks true; scenario of 20 topics + 4 stories gives 24 narrative + 4 service pages = 28; service and padding pages are only counted, not rendered |
| Regenerated `tests.json`, `planning_tests.json` | Semantically equal to the archived copies (only line endings differ) |
| Regenerated `bindings.json` | 11 leaves differ in the last floating-point digit of `draw_w` / `draw_h` (platform arithmetic), content identical |
| Regenerated PDFs | 10 and 3 pages, 180 × 240 mm, Lato and Noto Serif subsets embedded; the archived proofs additionally embed Times-Roman (different library version) |

Evidence logs: `docs/evidence/pr-00/`. These are regression references for the
new implementation, not tests of it.

Fonts (SIL Open Font License), fetched at build time from the official
repositories and verified by SHA-256; never committed:

| File | Source | SHA-256 |
|---|---|---|
| `Lato-Regular.ttf` | google/fonts `ofl/lato` | `d636e468…b251` |
| `Lato-Bold.ttf` | google/fonts `ofl/lato` | `8a0aace7…be1` |
| `Lato-Italic.ttf` | google/fonts `ofl/lato` | `e399c44e…786` |
| `Lato-BoldItalic.ttf` | google/fonts `ofl/lato` | `62c1b7f0…cc8` |
| `NotoSerif-Regular.ttf` | notofonts/noto-fonts `hinted/ttf/NotoSerif` | `c8f669ce…c05` |
| `NotoSerif-Bold.ttf` | notofonts/noto-fonts `hinted/ttf/NotoSerif` | `3b2086a8…7d` |
| `NotoSerif-Italic.ttf` | notofonts/noto-fonts `hinted/ttf/NotoSerif` | `0ea81d6b…ea` |
| `NotoSerif-BoldItalic.ttf` | notofonts/noto-fonts `hinted/ttf/NotoSerif` | `4fb87371…ec` |

Full digests are listed in ADR-0004.

## 8. Contracts against the legacy prototype

The validator confirms the six slot-role mismatches documented in the
handoff's migration notes (`V00` caption, `A01`/`A02`/`A03` impression, `S06`
two headings). They are handled by versioned type-role pairs in PR-23; the
baseline geometries and regression behaviour are kept. Known legacy gaps that
constrain the new design: a hardcoded gastronomy rubric, source references
checked only for being non-empty, service and padding pages not rendered, an
in-memory interview budget that replays receipts after stop, centre crops
without subject protection, a renderer without ownership checks, simplistic
line wrapping, no model calls. See `docs/architecture-review.md`.

## 9. Stack (locked in PR-01)

Versions found on PyPI on 2026-12-05 and locked together in PR-01
(`pyproject.toml`, `uv.lock`: 91 third-party packages with hashes for all
platforms, plus the project itself, which is not built and has none; the
licence of each package is recorded in `docs/dependency-licenses.json`):

| Package | Version | Note |
|---|---|---|
| Django | 5.2.20 | Latest 5.2 LTS patch. 6.1.4 exists but is not the LTS line the specification asks for |
| celery / redis | 5.7.0 / 8.2.0 | Worker and broker client |
| psycopg | 3.3.9 | PostgreSQL driver, binary wheels |
| Pillow | 13.0.0 | Image decoding and proxies |
| pydantic / jsonschema | 2.14.4 / 4.26.0 | Typed input models and local schema validation |
| reportlab / svglib | 5.1.3 / 2.5.0 | PDF renderer |
| pypdfium2 | 5.15.2 | PDF rasterisation for thumbnails and QA (ADR-0005) |
| openai | 3.65.0 | Client for the Runware OpenAI-compatible endpoint, retries disabled |
| pytest / pytest-django | 9.2.0 / 4.14.0 | Tests |
| ruff | 0.17.6 | Lint and format |
| gunicorn | 27.0.1 | WSGI server |
| django-environ | 0.14.0 | Settings from environment variables |
| whitenoise | 6.12.0 | Static files served by the application (added in PR-01) |
| fonttools / pypdf | 4.69.1 / 7.2.0 | Glyph coverage and PDF text checks (QA) |
| bandit / pip-audit / gitleaks | 1.9.4 / 2.10.1 / binary | Security checks in CI and before pushes |
| coverage | 7.18.0 | Test coverage (development only, added in PR-01) |

## 10. Budget and gates

Live development budget: $5.00 authorized in total (stage caps PR-07 $0.25,
PR-08 $0.10, PR-22 $0.50, PR-32 $1.50, PR-33 $2.00, fix reserve $0.75), tracked in
`docs/budget-ledger.json`. Spent so far: $0.00551595 — the ledger's spent
total (settled $0.00501595, estimated $0.00050), the Lead's authorized live
runs of PR-07 and PR-08. No paid call was made for this inventory.

| Gate | Status | Reason |
|---|---|---|
| G0 offline end-to-end and tests | not run | PR-01 provides the bootstrap only; the offline end-to-end run is PR-31 |
| G1 live L1–L5 on Runware | blocked | Key not yet in an environment; live calls wait for the budget guard (PR-07) |
| G2 real trip with owner's photos | blocked | The 18 Shanghai photos are not available as a verified set; needed from the owner before PR-33 |
| G3 live Runware art generation | not run | Adapter arrives in PR-22 |
| G4 human artistic review | not run | Needs a complete book and the owner as reviewer |
| G5 print-on-demand | out of scope | — |
| G6 deployed MVP over HTTPS | blocked | Server reachable; login, DNS and deployment wait for PR-35/36 |

## 10a. Deviations from the handoff's defaults

| Topic | Handoff default | This project | Record |
|---|---|---|---|
| Font delivery | System packages | Fetched at build time, pinned by commit and hash | ADR-0004 (reported to the owner) |
| PDF rasteriser | PyMuPDF or poppler | pypdfium2, within "as compatible" | ADR-0005 |
| Reasoning effort | High for architecture, normal for repetitive work | Maximum, on the owner's instruction | ADR-0016 |
| Machine tests | Local Docker Compose | CI is the authority: no local Docker or Redis | ADR-0013 |
| Independent review | Project reviewer with enforced tool allowlist | PR-00 reviewed by a general-purpose subagent with the definition applied | ADR-0017 |
| Module list | Nine suggested apps | Plus the low-level `catalog` module | ADR-0014 |
| Analysis progress without a model | The handoff names no status for it | HTTP 503 `not_configured` on the progress route and page (not in the status list of spec/02:30): the deployment must configure the model; the person cannot retry, and a trip that is not theirs is still a 404. Unreachable in a started process: a blank setting ends every process's start at the registration of the handlers (`knowledge.apps.KnowledgeConfig.ready`), so no request of a started process can meet the branch — it guards the route, not a state the deployment can be in | ADR-0037, item 5 |

## 11. Items that need the owner

1. Done on 2026-12-05: the session was reloaded; the five project subagents and the two repaired MCP servers are attached, so reviews use the project reviewer from PR-01 on.
2. Optional: switch Tool Search to Auto to reduce token usage in long sessions.
3. Optional: install Docker Desktop (administrator rights) to run Compose locally; otherwise CI is the authority for image and broker tests.
4. Confirm, or reject, the font delivery of ADR-0004 (download instead of system packages).
5. Contract gap: the text makes a period mandatory for I04 and I09, but their payloads have no period field (ADR-0015). Handled conservatively until answered.
6. Before PR-33: provide the real trip photos (the 18 Shanghai photos or an alternative set) and written answers.
7. Before any real photo is sent to Runware: confirm that Zero Data Retention is activated for the organisation on the routes used, and approve or reject the Qwen image route, which has no such statement.
8. Before PR-36: make the domain name resolve to the server, and say which remaining stage or the reserve pays for the deployed live smoke test (deployment creates no budget).
9. Before PR-35: approve rotation of the transmitted VPS password and creation of a dedicated deploy key.
10. The language of the pages (PR-02, ADR-0030): the specification names none, and the pages of PR-02 are in English. Say whether the interface should follow the language of the trip (Russian or English), the language of the browser, or stay English. Until then every new page stays in English; the catalogue and its tests come with the pull request that takes the decision.
11. Information, no decision needed (PR-02, ADR-0027): a forgotten passphrase is reset by the owner on the server with Django's own `python manage.py changepassword <name>`. Nothing in the application offers a self-service recovery: the specification names none and there is no mail transport.
