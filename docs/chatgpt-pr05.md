# Independent PR-05 — durable jobs (draft)

Adds durable Job rows with the agreed six-field logical key, enqueue after transaction commit, lease token and heartbeat, bounded attempts, explicit safe retry, fail-closed orphan recovery, current-revision compare-and-set and cancellation. Broker receives only UUID. PreparedResult.apply runs inside the final CAS transaction, so future domain handlers must prepare outside the lock and persist accepted data only inside apply. Never perform paid I/O inside apply.

Reconciliation task configured for Celery beat; production scheduler/Compose integration and true broker restart tests remain pending. A missing handler is a visible failure, not a mock success. No provider handlers wired, no paid calls. This PR starts from chatgpt/mvp independently of PR-04; final integration remains dependent on PR-04. New PostgreSQL tests submitted to CI, no pass claim until the run is inspected. Progress endpoint and explicit owner-authorized retry API still to wire. No change to main, GLM branches or VPS.

## Resumed independent implementation, 2026-12-06

Initial CI [47664494622](https://github.com/Gancharje/storybook/actions/runs/47664494622): 873 passed, 1 failed, 3 skipped (test exit 1); the single architecture failure was the explicit Celery task-name strings. Ruff formatting also failed in five files. Commit `5643d3908532f4a03d82aa6b393d668f401a0e25` applies the actual CI format diff and uses Celery's default registered names, keeping the architecture test unchanged. No deployment using the old names occurred on this track.

This change locks the trip row during enqueue; adds current-revision aggregate progress to the existing owner-checked GET trip endpoint (no payload or provider result returned); adds PostgreSQL concurrent enqueue/claim and API isolation tests; and adds one Compose scheduler to run reconciliation periodically. Actual CI for the new head is pending. The explicit retry endpoint with request idempotency, actual worker restart/recovery smoke and integration with PR-04 remain open. No budget or provider requests; no secrets or VPS modifications.
