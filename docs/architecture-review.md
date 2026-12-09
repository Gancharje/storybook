# Architecture review — Django modular monolith

Written in PR-00, before any application code, and corrected after an
independent review. It reviews the design against the normative specification
(system architecture, data/API, LLM contracts, art/layout, operations,
engineering) and fixes the implementation structure that PR-01 … PR-36 follow.
It does not change the product: exactly five runtime semantic roles (L1–L5),
Django as orchestrator, deterministic publishing.

Section 14 records a separate consistency pass over the contracts, with a
ruling for each finding. Section 16 lists what remains open.

## 1. Shape

One Django project, one deployment unit, one PostgreSQL database, Redis as the
broker, Celery workers for long work, a private file store. No microservices,
no event bus, no generic repository layer over the ORM, no CQRS. Django
orchestrates and validates; it never decides semantic meaning, never scores or
ranks content by heuristic, never chooses geometry, and is not a sixth
intelligence layer.

Three kinds of code, strictly separated:

| Kind | Where | Rule |
|---|---|---|
| Domain | `services.py` of each app | Owns transactions, authorization, state transitions and invariants. The only place that writes domain data. |
| Adapters | `gateway/`, storage, renderer, queue | Own all I/O: provider HTTP, files, PDF, broker. No business rules. The gateway never mutates domain data. |
| Entry points | views, forms, API serializers, Celery tasks | Thin: parse, authenticate, call one service, render. No logic. |

## 2. Module map and dependency rules

Modules are organised in layers. A module may import only modules of the same
or a lower layer, and inside a layer only what the table below lists. "Trip"
references from lower layers are lazy model references (`"trips.Trip"`), not
imports.

```
entry     api · web                                 thin HTTP entry points
  │
  ▼
layer 4   publishing                                 no gateway: never calls a model
  │
  ▼
layer 3   artwork ──► editorial                      producers and lifecycle · L5
  │                 │
  ▼                 ▼
layer 2   interview ──► knowledge ──► gateway        L3/L4 · L1/L2/evidence · provider
  │                 │                 │
  └─────────────────┴─────────────────┘
  │
  ▼
layer 1   catalog · jobs · trips ──► accounts        records · queue · project and files
  │           │        │
  └───────────┴────────┼──────────────┐
  ▼                    ▼              ▼
layer 0   contracts ──► core ◄────────┘              schemas and validators · shared kernel
```

| Module | Owns | May import |
|---|---|---|
| `core` | Typed reference syntax, reference resolver registry, error types, clocks, private storage interface, safe HTTP client, pagination; settings validation and the readiness probe | nothing |
| `contracts` | JSON Schemas, typed input models, local validators | `core` |
| `accounts` | User, Invite, sign-up gate, ownership helper | `core` |
| `trips` | Trip, Revision, phase state machine, Asset, private uploads | `core`, `accounts`, `jobs` |
| `jobs` | Job model, task registry, enqueue-after-commit, leases, reconciler | `core` only |
| `gateway` | Provider adapters (Runware, offline fixture), ModelCall, money ledger, price and model snapshot, telemetry | `core`, `contracts`, `jobs` |
| `catalog` | Static component registry (39 types), payload validation, ComponentRequest and Component records | `core`, `contracts`, `trips` |
| `knowledge` | L1, L2, Evidence, Claim, Memory, topics, snapshots, corrections | `core`, `contracts`, `trips`, `jobs`, `gateway`, `catalog` |
| `interview` | L3 plan, session, step budget, interactions, answers, L4 dispatch | `core`, `contracts`, `trips`, `jobs`, `gateway`, `catalog`, `knowledge` |
| `editorial` | L5 plan, writing, review; EditorialPlan, NarrativeUnit | `core`, `contracts`, `trips`, `jobs`, `gateway`, `catalog`, `knowledge`, `interview` |
| `artwork` | Component lifecycle, producers (crops, vector, generated art), artifacts | `core`, `contracts`, `trips`, `jobs`, `gateway`, `catalog`, `knowledge`, `editorial` |
| `publishing` | Template library, slot matcher, page planner, renderer, preflight, Publication | `core`, `trips`, `jobs`, `catalog`, `editorial`, `artwork` |
| `api`, `web` | HTTP entry points | services of every module, never adapters directly |

Why the record layer is separate: L1–L5 create component requests as they
analyse and interpret, long before anything is produced. `catalog` holds those
records and the static registry, so `knowledge`, `interview` and `editorial`
can write requests without depending on the producers in `artwork`.

Why `jobs` imports nothing: it references the trip lazily, and every domain app
registers its handlers in the task registry at start-up. That keeps
`trips → jobs` the only direction and the graph acyclic.

Reference resolution: `core.refs` parses the syntax only. Each owning module
registers a resolver for its kinds at start-up; resolution always checks that
the target belongs to the same trip and is active, and answers with a verdict
(`RESOLVED`, `RESERVED`, `DANGLING`, `INACTIVE`, `STALE`, `UNOWNED`) instead of
a bare `None` (PR-03, ADR-0032). `core` imports no domain module.

`core` also does no input or output, with the exceptions that are fixed here
so that they do not grow. The readiness probe (`core.health`, behind
`/readyz`): "Can this process serve" belongs to no domain module, so the probe
opens a database connection of its own and runs one query, checks that the
private storage directory exists and is writable, and asks the broker once.
Each step is bounded in time, and the probe answers within ten seconds
whatever the services do (ADR-0020); it closes its connection afterwards and
contains no business logic. The private file back end (`core.storage`, since
PR-02, ADR-0029): it is the one place that turns a key into a path, and it is
constructed by the service that opens or writes a file, never by a rule. The
log filter of the probe's own line (`core.log`, ADR-0030). `core.config`
judges the settings object it is given and touches nothing else; `core.clock`
reads the clock; `core.errors` is a type.

A module reads another module's data only through that module's service or
query functions and never writes it. Since PR-01 a test (`tests/test_architecture.py`,
ADR-0024) parses every module under `travelbook/`, follows each import to the
module the name really comes from and fails on any import outside the table
above, on an import of another module's `models`, on a dynamic import or a
project module named in a string in domain code, and on any use of Celery
outside the project files and `jobs`. The test cannot see an alias made by
assignment, a module name assembled at run time, or a model named by label;
those cases are left to review.

Celery tasks are defined only in `jobs` and dispatch by `operation` to the
registered handlers. A broker message carries the job ID and nothing else: no
photos, no text.

## 3. Data model mapping

Server-generated UUIDs, UTC timestamps, every mutable entity scoped by trip and
owner. JSON columns hold versioned payloads only after schema validation.

| Specification entity | Model (module) | Integrity notes |
|---|---|---|
| Trip | `Trip`, `Revision`, `RevisionAsset` (trips) | Owner FK; consent timestamp; phase, stage status and `current_revision`; limits snapshot per revision; tombstone timestamp; `RevisionAsset` lists which accepted analysis each active asset uses in a revision |
| Asset | `Asset` (trips) | Trip FK; unique (trip, content hash) among active; private original and proxy keys; oriented dimensions; whitelisted EXIF only; `active` flag |
| ModelCall | `ModelCall` (gateway) | Trip FK; unique idempotency key; modality, provider model, price snapshot, reserved / actual / estimated amounts and cost state; task UUID for art; never a key or a raw payload |
| Job | `Job` (jobs) | Trip FK; unique logical key; status; lease owner and expiry; attempt; result reference; safe error |
| ComponentRequest, Component | `ComponentRequest`, `Component` (catalog) | Typed payload validated against the registry; origin, generator, hash and provenance on every artifact |
| Evidence | `Evidence` (knowledge) | Typed source identity, target reference, revision, original payload, provenance |
| PhotoAnalysis | `PhotoAnalysis` (knowledge) | One accepted result per active asset, content hash and prompt/model version |
| Observation, ObjectCandidate | `Observation`, `ObjectCandidate` (knowledge) | Stable public IDs; optional normalized bounding box; visible/uncertain flags |
| Topic, membership, relation | `Topic`, `TopicMembership`, `TopicRelation` (knowledge) | Many-to-many; overlapping membership allowed; singleton topics allowed |
| Funnel, Stage, QuestionVariant | `Funnel`, `Stage`, `QuestionVariant` (interview) | Scope is a topic, a memory or the reserved trip-context scope; parent and depth; immutable once displayed |
| InterviewSession, budget, interaction | `InterviewSession`, `StepLedger`, `Interaction` (interview) | Stop flag; reserved and spent counters; unique idempotency key per interaction |
| Answer | `Answer` (interview) | Immutable; question version; option IDs or real hero asset or free text; status |
| Claim, Memory | `Claim`, `Memory` (knowledge) | Status never escalated by the model; event and context photo sets are disjoint |
| Narrative, NarrativeUnit | `EditorialPlan`, `NarrativeUnit` (editorial) | Ordered units, source references, protected items; written once; no template IDs or coordinates |
| Publication, PagePlan | `Publication`, `PagePlan`, `Page` (publishing) | Narrative version, library version, exact geometry, manifest, approval |
| Idempotency record | `ApiRequest` (core) | Owner, trip, key, body hash, stored response; unique (owner, trip, key) |

Typed references use the fixed convention `kind:id` with eleven kinds: `asset:`,
`observation:`, `object:`, `topic:`, `funnel:`, `answer:`, `claim:`, `memory:`,
`request:`, `component:`, `unit:`. `funnel:trip_context` is a reserved scope
reference supplied by the host, never a displayed funnel. Temporary `local_id`
values from a model response are mapped to canonical IDs inside the same
transaction that commits that response and never survive it. The model-provided
placeholder `claim:optionN` is legal only inside an L3 request draft, must point
into the same option's claim drafts, and is replaced when the option is chosen.

Database constraints express real invariants: unique logical keys, unique
idempotency keys, one accepted analysis per active asset and version, disjoint
event/context photo sets (enforced in the service and covered by a test),
non-negative counters, bounded coordinates.

## 4. Trip state machine

Phase and stage status are separate fields. Stage status is one of `ok`,
`paused` (budget), `failed` (retryable or terminal), `stale` (a dependency
changed). Every transition is performed by the domain service named in the
last column; job handlers in `jobs` call those services and never change state
themselves.

| From | Event | Guard | To | Authority |
|---|---|---|---|---|
| — | trip created with consent | authenticated user | `draft` | `trips.services.create_trip` |
| `draft` | files stored, normalisation pending | — | `ingesting` | `trips.services.add_assets` |
| `ingesting` | all pending normalisations settled | — | `draft` | `trips.services.normalisation_settled` |
| `draft` | analyse requested | ≥ 1 active asset, none pending; snapshot sealed | `analyzing` | `trips.services.start_analysis` |
| `analyzing` | every active asset has an accepted analysis | — | `grouping` | `knowledge.services.analysis.complete` |
| `grouping` | topics persisted with full coverage | — | `planning_interview` | `knowledge.services.grouping.complete` |
| `planning_interview` | plan persisted and validated | — | `interviewing` | `interview.services.planning.complete` |
| `interviewing` | finish action by L4, user clicks finish, or plan exhausted | plan exists | `interview_closed` | `interview.services.finish` |
| `interviewing` | generate requested | plan exists; see generate guard | `interview_closed` then `editing` | `editorial.services.generate` |
| `interview_closed` | resume requested | budget available | `interviewing` | `interview.services.resume` |
| `interview_closed` | generate requested | see generate guard | `editing` | `editorial.services.generate` |
| `editing` | narrative accepted by validation and review | — | `producing` | `editorial.services.accept_narrative` |
| `producing` | publication rendered with preflight | — | `rendered` | `publishing.services.render_complete` |
| `rendered` | approve requested | publication is the current successful revision | `approved` | `publishing.services.approve` |
| `draft` … `interview_closed` | photo added | user action | `ingesting` | `trips.services.add_assets` |
| `draft` … `approved` | photo removed or excluded | user action | `draft` | `trips.services.remove_asset` |
| `interviewing` | answer, claim or memory corrected, protection changed | user action | `interviewing` | the route `POST /api/v1/trips/{id}/corrections`, through `knowledge.corrections.create` |
| `interview_closed` … `approved` | answer, claim or memory corrected, protection changed | user action | `editing` | the route `POST /api/v1/trips/{id}/corrections`, through `knowledge.corrections.create` |
| any | budget exhausted | automatic | phase unchanged, stage status `paused` | `trips.services.mark_paused` |
| `paused` | cap raised and resume requested | — | stage status `ok` | `trips.services.resume` |
| `failed` | retry by job ID succeeds | job eligible | stage status `ok` | domain service of the job |
| any | delete | confirmation | tombstone: access revoked at once | `trips.services.delete_trip` |

Generate guard: a plan must exist. If a story the user marked as protected is
still waiting for extraction because the budget is exhausted, generation is
refused with an explicit message (the user resumes or withdraws protection).
Other pending stories generate a visible warning and are listed as omitted.
After a photo change the trip waits for an explicit analyse request; unchanged
analyses are reused, so nothing is paid twice.

## 5. Revisions, invalidation and compare-and-set

Every trip has an integer `current_revision` and an immutable `Revision` row
per number (reason, asset count, configuration and prompt/model versions).
`RevisionAsset` records, per revision, the accepted analysis each active asset
uses. Assets, analyses, plans, narratives and publications are stamped with the
revision they belong to.

| Source change | New revision | Invalidated from |
|---|---|---|
| Photo added | yes | L1 for the new asset only; L2, L3, L4-derived data that cites the new material, L5, publication |
| Photo removed or excluded | yes | L1 for that asset; L2, L3, L4-derived data that cites it, L5, publication |
| Answer, claim or memory corrected or excluded | yes | what cites it -- the memories made from an answer, the memories holding a corrected claim, the claims that lost the person's confirmation, the requests that named it or a memory taken out of force as their subject, their scope or among their sources, the plans that cite what one function of the store names: the record, the memories made from a corrected or excluded answer, the memories holding a corrected claim --, L5, publication (ADR-0044, amended) |
| Protection changed | yes | nothing of the corpus (the jobs queued for the revision the trip leaves are stale, PR-05) |

Originals, answers and earlier evidence are never overwritten; corrections
append and supersede. When a new revision is analysed, an L1 job first looks
for an accepted analysis with the same content hash and the same prompt, model
and configuration versions and links it through `RevisionAsset`; only assets
without one reach the provider. Removing one photo of two hundred therefore
costs no L1 call, adding one costs exactly one.

A worker commits a result only inside a transaction that locks the trip row and
confirms `job.revision == trip.current_revision`, the trip is not deleted and
the job is still leased. Otherwise the result is stored as `stale` and nothing
is published. A publication can only be approved if it belongs to the current
revision; older drafts stay downloadable and are labelled with their revision.

## 6. Job lifecycle

Logical key: `(trip, revision, operation, input_hash, prompt_version, config_version)`,
unique in the database. Creating a job for an existing key returns the existing
job, so redelivery and repeated clicks are harmless.

```
            create (in the caller's transaction)
                       │
                   queued ◄──────────────────────┐
                       │ on_commit enqueue          │ bounded retry with backoff
                       ▼                            │ and Retry-After jitter
        claim: queued → running (lease, heartbeat)  │
                       │                            │
      ┌────────────────┼───────────────┬────────────┤
      ▼                ▼               ▼            ▼
  succeeded        paused         canceled        failed
                 (budget,         (user)        (retryable → queued,
                  user, unknown                 or terminal)
                  outcome)
                       │
                       └── stale: revision moved on, result discarded
```

| Concern | Rule |
|---|---|
| Enqueue | Only in `transaction.on_commit`. The reconciler re-enqueues any job that is still `queued` after the grace period, whether the message was never published or was lost afterwards. |
| Claim | One atomic update `queued → running` with lease owner and expiry. A second delivery of a running or finished job is a no-op. |
| Lease | At least twice the provider timeout plus a fixed margin; the heartbeat extends it. |
| Expired lease | The reconciler branches on the paid-call state of the attempt: nothing sent to the provider — re-queue if attempts remain; response already stored — re-queue for validation only; sent with no response — the call is marked unknown and the job is paused for reconciliation, never re-queued automatically. |
| Attempts | Bounded per operation; paid operations allow two attempts in total including a repair. |
| Result first | A provider response is stored privately before it is validated and before the domain commit. |
| Redelivery | Idempotent by logical key and by stored result; no duplicate domain record, no duplicate reservation. |
| Cancel and delete | Cancellation is cooperative: checked at lease boundaries. Deletion tombstones first, then cancels and cleans up. |
| Retry by job ID | Allowed only for a failed job whose failure was not billed (local validation, rendering) or was definitively rejected by the provider before processing. A paid job that used its attempts is not retried until the attempt cap is raised explicitly; it is never retried automatically. |

## 7. Paid-call lifecycle

```
validate input
   │
   ▼  transaction 1 (short; locks in fixed order: global, stage, trip)
job still current? budget reserve (conservative maximum, price snapshot) → ModelCall = reserved
   │
   ▼  commit — no database lock is held from here on
provider call (timeouts, SDK retries disabled, concurrency slot per role)
   │
   ▼  transaction 2
store raw response privately; record usage; settle actual / estimated / unknown
   │
   ▼
schema validation + service validators ──invalid──► one repair attempt (new reservation, attempt + 1)
   │ valid
   ▼  transaction 3 (compare-and-set on revision and lease)
commit domain results; job succeeds
```

| Outcome | Handling |
|---|---|
| Explicit rejection before processing (bad request, authentication) | Reservation released; failure category recorded; terminal or retried after a configuration fix |
| Rate limit or server error with `Retry-After` | Bounded retry with jitter inside the attempt budget; each real attempt is reserved separately |
| Timeout or lost connection | Outcome unknown: the reserved amount stays held and is marked unknown; no automatic retry |
| Invalid or truncated output | One repair attempt with concise validation errors, then explicit failure |
| Actual cost above the reservation | Spending for the project and stage is frozen until reconciled |
| Missing or unverified price | The live call is blocked |
| Cap exhausted | Job paused with data intact; the user may raise the cap and resume |

Reservation locks the global, stage and trip ledger rows in that fixed order,
so concurrent trips cannot overspend a shared cap. Money is `Decimal`; a
reservation uses the serialized prompt plus image tokens plus the maximum
output at the verified price. Unknown cost is never settled to zero.

Live calls exist only when all of these hold: `LLM_MODE=live` (default is
`offline`), a key in the environment, `PROJECT_BUDGET_USD` set (unset blocks
live), a verified price for the model, and the call counters `MAX_LLM_CALLS`
and `MAX_PROJECT_TOKENS` not exceeded. The configuration is validated at
start-up and snapshotted per revision. The trip's consent timestamp records
that photos and stories are sent to the named provider; without consent no
processing is scheduled.

For image generation the task UUID is generated and persisted before the first
transmission and reused for every poll or recovery; a new UUID is never created
for a network recovery.

## 8. Transactions, locking and idempotency

| Situation | Mechanism |
|---|---|
| Client mutation | `Idempotency-Key` required; the stored record keeps owner, trip, key, body hash and response. Same key and same body replays the response; a different body returns 409 |
| Stale client | `expected_revision` and, for answers, `question_version` are compared with the server state under the lock; a mismatch returns 409 and nothing is written |
| State transition, revision bump, step counters | `select_for_update()` on the trip or session row, re-check phase and revision, then write |
| Paid reservation | Short transaction with the fixed lock order of section 7; no lock during network I/O |
| Worker result commit | Compare-and-set on revision and lease (section 5) |
| Interview display | Repeated retrieval returns the current interaction and never reserves a second step |
| Interview budget | All counters checked in one transaction under the session lock; spent prompts are never refunded; stop is persisted and checked before any display |
| Story after stop | A voluntary story submitted after stop is saved verbatim first; extraction runs only if the call budget allows, otherwise it waits as pending; it never resumes the interview |
| L1 barrier | Counts accepted analyses against active assets; refuses 17 of 18; retries only failed assets |
| Concurrency | Worker concurrency 2; per-role slots (vision 2, text 2, art 2) tracked in Redis with expiry and reconciled |

## 9. Storage and permission boundaries

* Originals, proxies, derivatives, generated art and PDFs are private. Keys are
  generated by the server (`<trip id>/<category>/<uuid>.<suffix>`, ADR-0029),
  never by a model or a client. Path traversal, symlinks and external references
  are rejected.
* Access is only through owner-checked views; there is no public media route.
  Unauthenticated and foreign users receive 404. Since PR-02 one function
  opens a file (`trips.services.open_private_file`), and the page route
  `/trips/{id}/files/{key}` ends in it.
* Uploads: per-file magic-byte and decoder validation, JPEG/PNG/WebP only, size
  and pixel limits, decompression-bomb guard; SVG, archives and unknown formats
  are rejected individually without failing the batch.
* Proxies sent to the provider: re-encoded, oriented, EXIF stripped unless
  fields were explicitly allowed, bounded to a working resolution.
* Provider URLs are never shown to users or logged. If a provider returns a URL
  instead of bytes, the download goes through the safe HTTP client: HTTPS only,
  host allowlist, resolved address checked against loopback, private, link-local
  and reserved ranges, redirects re-validated, size and content-type capped.
* A storage interface (`core.storage`) hides the local backend so that an
  S3-compatible backend can be added later without touching domain code.

## 10. API and UI

JSON API under `/api/v1/`, session authentication, CSRF on every state change,
errors as `{code, message, details, retryable, job_id}` with the status codes
fixed in the specification (400, 401/403, 404 for foreign objects, 409, 413,
422, 429, 202 for queued work). The server-rendered UI calls the same services.
Health and readiness endpoints disclose nothing about users or configuration.

Since PR-02 (ADR-0027 … ADR-0030): the error is raised by a service as
`core.errors.ApiError` and rendered by `api.http.ApiView` in that one shape;
a request without a session is 401 and never a redirect; from `/api` on, the
handlers of 400, 403, 404 and 500 answer in the shape — the CSRF failure view
included, and a body over the limit of the server as 413 — elsewhere with an
HTML page. Ownership is applied inside the trip services, never by an entry
point. Registration is by invitation in production (`SIGNUP_MODE`). The
exception behind a 500, and what Django reports as a security event (a host
that is not allowed, a failed CSRF check, a body over the limit of the
server), are written to the error stream in every profile, once each; the 4xx
lines of the request log are not. What Django refuses in its own middleware
is one line without a traceback (`core.log`); what leaves an endpoint
uncaught is a 500 with its traceback, except a security event, which is 400
and one line with the place it happened. The error pages read nothing — no
session, no database, no stylesheet — and carry a small style of their own.
Every route of the root configuration is named in one test
(`tests/test_surface.py`).

## 11. Failure and recovery matrix

| Failure | Detected by | Behaviour | Recovery |
|---|---|---|---|
| Broker unavailable at enqueue, or message lost after publish | Job still `queued` after the grace period | Job stays `queued` | Reconciler re-enqueues |
| Worker crash before the provider call | Lease expiry, nothing sent | Job re-queued if attempts remain | Automatic |
| Worker crash after the provider replied, before commit | Lease expiry, response stored | Re-validated from storage | No second paid call |
| Worker crash during the provider call | Lease expiry, sent without response | Call marked unknown, reservation held, job paused | Reconciliation; never a blind retry |
| Provider timeout | Client timeout | Reservation held as unknown | Manual or configured reconciliation |
| Provider rate limit | HTTP 429, `Retry-After` | Backoff with jitter inside the attempt budget | Automatic |
| Provider outage | HTTP 5xx | Bounded retry, then `failed` retryable | Retry by job ID |
| Invalid model output | Local validation | One repair, then `failed` | Retry by job ID under the attempt rule of section 6 |
| Revision changed while a job ran | Compare-and-set | Result marked `stale` | New revision's own job |
| User stops the interview | Stop flag | Pending invitations and branches are not shown; replay cannot reopen | Explicit resume |
| User deletes the trip | Tombstone | Access revoked at once; jobs cancel; files removed by cleanup | Not recoverable; documented in UI |
| Budget exhausted | Reservation check | Jobs `paused`, data intact | Raise cap, resume |
| Pause versus worker race | Transaction on trip row and job status | Cancelled or paused job cannot commit | — |
| Provider cost above reservation | Settlement | Spending frozen | Reconcile against provider usage |
| Render fails | Preflight | Publication `failed` with diagnostics; previous draft remains | Non-destructive retry |
| Migration failure on release | Release script | Health check fails | Rollback to the previous compatible version or restore the backup |
| Redis data loss | Reconciler | Stuck `queued` jobs are re-enqueued | Automatic |
| Host loss | Backups | — | Restore from the off-host encrypted backup; RPO/RTO measured in PR-36 |

## 12. Security review

Owner filters on every route, queryset and file access; invite-only
registration and paid processing in production; no keys in the browser, in
templates, in logs or in CI; no raw prompts or stories in normal logs; error
messages without internals; `DEBUG` off, exact allowed hosts, secure cookies,
HTTPS and proxy headers trusted from the reverse proxy only; model output is
untrusted data and can never set an owner, a verified status, a cost, a path, a
URL or an SQL fragment; text found in images and answers is quoted data, not
instructions; the provider is called with no tools. Deployment settings are
checked with Django's deploy checklist in PR-35.

## 13. Performance and scalability

The product is sized for one to two hundred photos per trip on a single host.
Consequences: one analysis call per photo with bounded proxies; L2 and L5
contexts chunked with a complete coverage manifest when they do not fit;
originals handed to L4 and L5 only where needed; list and batch paths assert
their query counts in tests; thumbnails for every list; indexes on trip,
revision, status, logical key and idempotency key; media never loaded into
memory in bulk. Scaling path is a bigger worker pool and object storage, not a
redesign.

## 14. Contracts consistency pass

An independent read-only pass compared the JSON Schemas, the prompts and the
examples with the text specification and with the component catalog. Schemas,
examples and catalog agree with each other: all nine example outputs and all
four request payloads validate, and the 39 catalog IDs equal the 39 payload
branches. Against the prose the pass found one narrow conflict, several
ambiguities and naming drift. None needs a product change; each has a ruling
below. Rulings are reversible engineering decisions, recorded in
`docs/decisions.md`.

### 14.1 Conflict

**Catalog activation versus payload for claim-bearing types.** The catalog lists
I04, I05 and I07 as activatable at L1–L4, I08 at L1 and L4, I09 at L2–L4, but
their payloads require `claim_ref`, and L1 and L2 neither receive nor emit
claims. *Ruling:* the component types offered to a layer are the catalog
activation intersected with the evidence that exists at that layer. L1 and L2
are offered only visual types whose references they can ground; claim-bearing
types are offered from L3 on. The host never invents a missing reference.

### 14.2 Ambiguities and rulings

| Finding | Ruling | PR |
|---|---|---|
| Answer statuses (`answered/skipped/unknown/declined/not_applicable`) differ from L3 option statuses (`answered/unknown/declined/not_tried/none`); `not_tried` appears only in the architecture text | Answer status gains `not_tried`. Option `unknown`, `declined`, `not_tried` map directly; `answered` and the exclusive `none` are answers and persist only their declared drafts | PR-10, PR-11 |
| The catalog activates text types at L1–L4, while the specification has the host build text components from L5 output | A text request from L1–L4 is accepted only when its text is an exact substring of a cited answer or equals a label or value of a cited claim in the same response; model-written prose exists only from L5 | PR-03, PR-13 |
| Capacity bands are named but never defined numerically | Bands are measured from the template library with the real fonts and handed to L5 as `text_capacity_bands`; `micro/short/medium/long` map to those ranges per role | PR-16, PR-23 |
| Period is mandatory for I04, I07 and I09, but I04 has no period field and I09 has none | I07 carries its period. For I04 and I09 the period is grounded from the referenced claims; if none can be grounded the request is unavailable and falls back to text. Flagged to the owner as a contract gap | PR-21 |
| L5 write blocks carry no role or scope | Role and scope come from the plan text spec that the block cites; exactly one block per spec | PR-17 |
| Optional L3 fallback roots have no schema field | `backlog_order` is the fallback list | PR-10 |
| `scope_kind: trip` accepts any funnel reference | A trip scope must reference exactly `funnel:trip_context`; enforced by the validator | PR-10 |
| Observation local IDs exist in L1 but the exception list does not name them | Observation local IDs are legal in the L1 response and are mapped like the others | PR-08 |
| The legacy `templates.json` lacks most fields the template contract requires | The versioned library adds them; the ten baseline geometries stay golden tests | PR-23 |
| "S03 scene labelled" has no label slot | The versioned S03 gets one | PR-23 |

### 14.3 Service validators

JSON Schema cannot express most invariants: of the package's twelve negative
cases only two are rejected by the schemas alone. Service validators enforce,
per layer:

* **Shared:** every reference exists, belongs to the same trip and is active;
  local IDs are unique per response and used only for the documented kinds; a
  reference has no surrounding whitespace (the schema anchors accept a trailing
  newline); lists that must be unique are checked for duplicates; type and role
  pair according to the catalog; payload fields equal the referenced evidence;
  `claim:optionN` stays inside L3 request drafts.
* **L1:** bounding box finite with `xmin < xmax` and `ymin < ymax`; the asset is
  the input asset. A photo that cannot be interpreted gets an honest
  observation marked uncertain or a failed analysis with a per-photo retry,
  never invented content.
* **L2:** the union of topic assets equals all active assets; objects belong to
  a member asset; relation endpoints resolve.
* **L3:** stages 1–4 in order; `next_stage` points forward; exactly one unguarded
  variant per stage; guards cite earlier options of the same funnel; the photo
  kind lists real allowed assets; the active set fits the budget reservation.
* **L4:** event and context assets are disjoint; an exact excerpt is a substring
  of a cited answer; a `stated` claim has an answer source; an existing memory
  reference is real and its old sources are preserved; data is persisted even
  when the action is refused.
* **L5:** the plan covers every protected reference and avoids excluded ones;
  one opening and one closing at most; an exact quote is verbatim; word counts
  stay inside the band; a critical review issue blocks.

### 14.4 Smaller points carried into the PRs

Naming drift is resolved in code in favour of the schemas on the wire
(`asset_id`, `description`, `context_asset_ids`) and of the data model for
statuses (L4 certainty `stated` becomes claim status `user_confirmed`). Template
IDs and component type IDs are separate namespaces. I05 anchors to its subject
reference; V08 requires confirmed action claims on the referenced memory. V05,
T06, T08 and T09 have no baseline slot and receive variants with the library.
The mapping from unit kind to template family is defined in the versioned
library. The catalog CSV files carry a byte-order mark and CRLF line endings and
are read accordingly.

## 15. Test strategy

pytest with pytest-django against real PostgreSQL (a private cluster locally,
service containers in CI). Covered by tests from the first PR that introduces
the behaviour: duplicate job delivery, concurrent budget reservation on two
trips against one cap, worker killed before, during and after the provider
call, cross-owner access, stale `expected_revision`, replay with a different
body, stop versus worker, stale render approval, cancellation, restore after
worker restart, migration from the previous state, one new paid call when a
photo is added and none when one is removed, query counts on list and batch
paths, the module import rules of section 2, the six legacy slot-role
mismatches as golden geometry tests, and a contact sheet reviewed by a human
for every rendered book.

## 16. Open points

For the named PR:

| PR | Point |
|---|---|
| PR-01 | Resolved: stack locked (ADR-0018), image and Compose layout (ADR-0022). The reconciler schedule moves to PR-05, where the reconciler exists |
| PR-02 | Resolved: accounts, trips, storage and the error shape (ADR-0027 … ADR-0030). Abuse protection and the invitation throttle move to PR-30, where the handoff names them; `Idempotency-Key` and `expected_revision` come with PR-05 |
| PR-05 | The compare-and-set of a worker's commit. Since PR-03 a stale writer is refused with 409 by `trips.services.revision_in_force` (ADR-0032) |
| PR-03 | Resolved: contracts, prompts and registry imported and hash-checked; references resolved by their owners; evidence written once down to a trigger (ADR-0032). The resolvers of the kinds without a model come with their pull requests |
| PR-07 | Price snapshot format, conservative estimation formula, reconciliation of unknown outcomes |
| PR-11, PR-14 | Exact counters and release rules of the step budget under races |
| PR-15 | Resolved: what a command of the person takes out of force is closed once, memories first, by `knowledge.services.invalidate` (ADR-0044); the re-plan is the interview's. Still the owner's: whether a command mid-interview must stop the session at once |
| PR-21 | Period grounding for I04 and I09 (contract gap, flagged to the owner) |
| PR-22 | Reference-image constraints per art model (dimensions versus reference images) |
| PR-35 | Reverse proxy, backup target and restore drill; DNS for the hostname. Seen in PR-02, to settle there: a `Content-Security-Policy` for the HTML pages, which must let the small inline style of the error pages through (by hash) — they carry their own style because the manifest of a broken release must not stop an error page; a download that lasts longer than the worker's 30 seconds (the proxy buffers, or the route streams differently); the access log that keeps the 4xx answers the application does not write (ADR-0030) |

For the owner:

* The deployed live smoke test (PR-36) must be funded from a remaining stage or
  the documented reserve; deployment creates no new budget.
* Zero Data Retention must be activated for the organisation on the routes used
  before any real photo is sent.
* The Qwen image route has no Zero Data Retention statement and needs explicit
  approval before real photos are used with it.
