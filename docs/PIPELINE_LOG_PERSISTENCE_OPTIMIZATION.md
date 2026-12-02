# Pipeline Log Persistence and Operations

> **Implementation record (11 October 2026), reviewed 2 December 2026.**
> The log storage design remains relevant, but its original rollout revision
> and unauthenticated-API assumptions below have been superseded. Current run
> log routes use session and tenant authorization; see
> [current status](CURRENT_STATUS.md) and `app/auth/dependencies.py`.

## Architecture

```text
executor callback
  -> stateful streaming secret redaction
  -> per-step count/byte/quota buffer
  -> stable pending-record UUID
  -> transaction: lock PipelineRun, lock StepRun, allocate sequences,
                  append rows, update counters, commit
  -> cursor API / compatibility API
```

`oltp.step_log_entries` is append-only. PostgreSQL owns the durable step and
run sequences. Unique keys on the record UUID, `(step_run_id, sequence)`, and
`(pipeline_run_id, run_sequence)` enforce retry identity and ordering. The
scoped cursor index `(pipeline_run_id, step_run_id, run_sequence)` supports
live filtering. Lock order is always PipelineRun then StepRun: writers to one
run serialize briefly for its cursor; different runs do not share a lock.

Pending UUIDs are created before the first write and survive bounded retries.
After an unknown commit acknowledgement, resending the UUIDs returns their
original rows. Reusing an identity with different stream, content, run, or step
is rejected. The buffer removes data only after every UUID is acknowledged.

`sequence` is consecutive within a step. `run_sequence` is consecutive within
a run and is the public cursor. stdout/stderr share both orderings. Streaming
redaction can delay a partial line, so the contract is the order of completed,
safe-to-persist records rather than individual OS byte reads.

## Capacity and flush policy

| Setting | Default |
| --- | ---: |
| `PIPELINE_LOG_BATCH_SIZE` | 50 entries |
| `PIPELINE_LOG_FLUSH_INTERVAL_SECONDS` | 0.5 seconds |
| `PIPELINE_LOG_BATCH_MAX_BYTES` | 262144 bytes |
| `PIPELINE_STEP_LOG_MAX_BYTES` | 10485760 bytes |
| `PIPELINE_RUN_LOG_MAX_BYTES` | 104857600 bytes |
| `PIPELINE_LOG_PREVIEW_MAX_BYTES` | 262144 bytes |
| `PIPELINE_LOG_DETAIL_MAX_ENTRIES` | 2000 per step |
| `PIPELINE_EXECUTOR_CAPTURE_MAX_BYTES` | 262144 bytes |

Entry content is capped at 65,536 characters in domain and database checks.
Count and byte thresholds independently flush. Partial batches flush after
500 ms and on success, failure, cancellation, or task unwinding. Executor
captures, engine previews, API reconstruction, and frontend live accumulation
are bounded. The frontend retains at most 10,000 deduplicated cursor records.

Step quota truncation persists an explicit marker and sets `logs_truncated`.
A run-quota database rejection is a visible execution error, never silent loss.
Four total persistence attempts use exponential backoff. Timer failures retain
the exact pending objects. Exhaustion is logged and propagated. Buffer metrics
expose flush/retry/persisted/pending entry and byte counts.

Committed rows have PostgreSQL durability. In-memory batches are not crash
durable. A hard process kill can lose the current pre-commit batch (normally at
most 50 entries, 256 KiB, or 500 ms of quiet output). Controlled task shutdown
and cancellation close the buffer; a power/process kill cannot.

## Reconciliation, security, and formatting

Final-output reconciliation follows these rules:

1. identical content adds nothing;
2. an untruncated final capture with the streamed prefix adds only its suffix;
3. a final prefix already streamed adds nothing;
4. differing non-empty content is preserved with a diagnostic marker;
5. a truncated final preview never replaces authoritative callbacks.

Known values and common bearer tokens, password/token assignments, URI
credentials, PostgreSQL URLs, and DSNs are redacted before buffering. A bounded
stateful window protects secrets split across callbacks. API mapping redacts
again. Cursor `content` retains the redacted diagnostic representation;
`message` removes ANSI sequences, collapses carriage-return progress updates,
and explicitly truncates extremely long display lines. stderr is not
automatically ERROR; semantic content determines level.

## Legacy and API compatibility

Historical `step_runs.stdout`/`stderr` columns remain. If structured rows are
later added, reads preserve legacy content followed by new ordered records.
Existing endpoints retain `stdout`, `stderr`, and `log_entries`. Detail reads
batch-load stages/steps and a bounded newest-record window, returning
`logs_truncated` when more exist. Stage/step routes reuse one aggregate load.

Live consumers use:

```text
GET /api/v1/runs/{run_id}/logs
  ?after_sequence={last_run_sequence}&limit={1..1000}[&step_run_id={uuid}]
```

Results contain `entries`, `next_sequence`, and `has_more`. Records are ordered
by `run_sequence > after_sequence`. Run existence and optional step ownership
are checked, preventing cross-run step reads. Current routes also require an
authenticated principal and authorized run/log access. Keep tenant checks on
the full run and artifact API surface when changing this cursor route.

## Migration and rollback

`f4c9a1e27b63` follows the existing `d82f4c1ab690` migration. It additively
creates counters and `oltp.step_log_entries`, cascade ownership foreign keys,
stream/positive-sequence/content-length checks, and required indexes. It does
not rewrite or delete historical output.

Controlled rollout:

1. verify a backup, stop scheduling, and drain active runs;
2. confirm `alembic heads` reports the expected head for the deployed source
   (the original 2026-10-11 rollout head was `f4c9a1e27b63`);
3. review SQL, then run `alembic upgrade head` through the migration job;
4. verify constraints/indexes and execute one canary pipeline;
5. monitor retries, lock waits, WAL, cursor latency, and quota markers;
6. restore normal scheduling.

Downgrade deletes new log rows/counters and is destructive for post-upgrade
logs. Prefer rolling application code back while leaving the additive schema.
Export new logs before any DB downgrade and never downgrade with active runs.

## Measured isolated PostgreSQL result

On 2026-10-11 a disposable PostgreSQL 18 container—not the development DB—was
migrated from empty to `f4c9a1e27b63`. A 10,000-record workload used 50-record
batches and 250-record cursor pages:

| Measurement | Result |
| --- | ---: |
| emitted / persisted / observed | 10000 / 10000 / 10000 |
| loss / duplicate UUIDs | 0 / 0 |
| commits | 200 |
| time / throughput | 17.858 s / 560.0 records/s |
| WAL | 9,143,400 bytes |
| Python peak (`tracemalloc`) | 2,089,160 bytes |
| cursor pages | 40 |
| cursor mean / p95 / max | 12.003 / 18.269 / 53.992 ms |

Acceptance was zero loss/duplicates, exactly 200 commits, peak below 16 MiB,
cursor p95 below 100 ms, and throughput above 250 records/s; all passed. No
equivalent pre-change WAL benchmark exists, so no before/after WAL percentage
is claimed. The deterministic 1,000-entry test verifies 20 commits versus the
former line-at-a-time design's approximately 1,000.

These local results are not capacity guarantees. Repeat on production-like
storage, pooling, and concurrency before setting SLOs.

A second clean PostgreSQL 18 upgrade verified `alembic check` with no pending
operations after aligning the ORM repository foreign-key metadata with the
already-existing migrations. Explicitly enabled PostgreSQL integration tests
cover same-step concurrency, different run/step isolation, idempotent retry,
commit-acknowledgement loss, rollback, and cancellation flushing.

## Operations and related contracts

Tests cover real PostgreSQL migration, simultaneous same-step writers,
different steps/runs, commit-ack loss, rollback, idempotency, cursor paging,
legacy-plus-new output, cancellation/exception tails, flush policies, quotas,
bounded capture, cross-chunk redaction, reconciliation, API compatibility,
scanner commands, runtime-secret contracts, and Docker cache isolation.

Alert on exhausted retries, sustained retry/flush latency, quota markers,
cursor p95 above SLO, unexpected WAL/lock waits, orphaned RUNNING runs, and
Trivy cache permission/update failures. During DB failure: pause scheduling,
preserve workspaces, restore connectivity, inspect redacted errors, and retry
only externally idempotent work. Stable log UUIDs make replay of committed
batches safe; pre-commit buffers do not survive process restart.

Dependency detection has exclusive requirements/pyproject/setup/no-manifest
branches and matching install precedence. Ruff, Mypy, Semgrep, Bandit, and
Trivy exclude generated/vendor/runtime paths while retaining first-party
findings. Failed scanner steps remain FAILED even when `continue_on_error`
permits later work. Semgrep uses its native `--error` behavior so a completed
scan with findings is not incorrectly presented as a clean passed step; its
JSON report remains available.

Trivy scans share only the runner vulnerability-DB volume mounted at
`/root/.cache/trivy/db`; workspace/artifact caches are not shared. Missing
cache configuration fails clearly. Trivy still controls DB freshness and
updates; updates are not disabled.

The 2026-10-11 real cache validation downloaded 121.04 MiB on a cold repository
scan (34.288 s), then reused the same database for a warm scan (1.766 s). Both
reported the same three HIGH/CRITICAL findings. Two simultaneous warm scans
completed successfully in 1.420 s with identical findings. Cache files were
root-owned and mode 0644 inside the isolated runner volume. A real image scan
of `python:3.12-slim` completed in 29.030 s and returned 45 HIGH/CRITICAL
findings with exit code 1. All validation volumes were disposable and removed.

`DATABASE_URL` uses an explicit `${workspace_env.DATABASE_URL}` reference. The
app declares it in `.env.example`; the runner secret provider/environment
supplies it. Application `.env` files are never read or copied for injection.
ACR/Azure destinations are runner settings, not YAML credentials. Publication
must produce an immutable digest before DEV; missing config/output fails
visibly and normal dependency semantics block unsafe promotion.

At the original review, remaining limitations included the pre-commit hard-kill
window, synchronous SQL commit inside the execution loop, no retention/deletion
job, and buffer metrics not connected to deployment telemetry. Authentication
and tenant authorization were subsequently added in source; reassess other
items against the current implementation before treating them as open gaps.
