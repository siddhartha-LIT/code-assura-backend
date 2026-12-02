# Pipeline log persistence and operations

Reviewed against source on 2 December 2026. This document describes current log behavior; use [current status](CURRENT_STATUS.md) for the deployment verification boundary.

## Storage and cursor

`oltp.step_log_entries` is append-only. Each record has stable identity and per-step/run sequence numbers. Writers serialize updates to a run's log counters and checkpoint redacted output; retries reuse record identity to avoid duplicate rows after an uncertain acknowledgement. The log route is `GET /api/v1/runs/{run_id}/logs?after_sequence=<cursor>&limit=<n>`, with optional stage/step filters. The response contains `entries`, `next_sequence`, and `has_more`.

`app/api/v1/runs.py` requires authorized run-log access. `app/auth/dependencies.py` enforces an authenticated active membership and the run's tenant boundary; a step filter must belong to the requested run. Output is redacted before persistence and again before response formatting. The user interface should advance by `next_sequence`, deduplicate by entry ID if retrying, and stop polling when the run is terminal and `has_more=false`.

## Migration and operations

The original log migration was `f4c9a1e27b63`, but it is **not** the current source head. `python -m alembic.config heads` reported `b8f3c6d1a724` at this review. Never pin a new deployment to the original log revision. Run migrations once through a controlled job, check database/source compatibility, and keep a verified backup.

On a database write failure, pause scheduling, preserve the run workspace, inspect redacted errors, and retry only externally idempotent work. A hard process kill can lose an uncommitted log buffer even though committed rows remain durable. Verify cursor order, concurrent writers, tenant denial, truncation/retention, worker restart and artifact links with an isolated test database before changing log persistence.

Tests and implementation entry points: `app/services/pipeline_run_service.py`,
`app/crud/crud_run.py`, `app/api/v1/runs.py`,
`tests/task3/test_log_persistence.py`, and
`tests/integration/test_postgres_log_persistence.py`. Do not point tests at
Azure DEV data.
