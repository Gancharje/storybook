# TravelBook

TravelBook turns a traveller's own photos and a short interview into a personal
illustrated book: five runtime language-model roles analyse the photos, plan the
interview, interpret the answers and write the narrative, and a deterministic
layout engine sets the book in fixed templates. Django orchestrates and
validates; it does not decide meaning.

Status: **PR-00, inventory and implementation lock** — no application code yet.
Work is delivered as 37 small pull requests (PR-00 … PR-36); see
[`PROGRESS.md`](PROGRESS.md) for the current state and
[`docs/architecture-review.md`](docs/architecture-review.md) for the design.

| Document | Purpose |
|---|---|
| [`PROGRESS.md`](PROGRESS.md) | Where the project is and what happens next |
| [`docs/inventory.md`](docs/inventory.md) | Environment, baseline, gates and open items |
| [`docs/architecture-review.md`](docs/architecture-review.md) | Modules, data, state, jobs, paid calls, failure matrix |
| [`docs/decisions.md`](docs/decisions.md) | Decision records |
| [`docs/budget-ledger.json`](docs/budget-ledger.json) | Shared ledger of paid provider calls during development |
| [`AGENTS.md`](AGENTS.md), [`.zcode/`](.zcode/) | Instructions, Skills and subagents for coding agents |

Development commands, the local environment and deployment instructions arrive
with PR-01 and the following pull requests.

No secrets, private photos, stories or generated books with personal content
belong in this repository.
