# SDLC AI production handover

> **Historical snapshot (11 October 2026).** The implementation and blocker
> table below predates OIDC/IAM APIs, the durable execution queue, and the
> CodeAssura Azure DEV deployment. It is not a current production readiness
> assessment. See [current status](CURRENT_STATUS.md). Azure DEV deployment
> alone does not establish production readiness.

Last reviewed: 2026-10-11

This document records the implementation, deployment gates, and decisions as
reviewed on the date above. Status labels mean:

- **IMPLEMENTED**: present in source.
- **TESTED**: exercised during the current production-completion review.
- **PARTIAL**: useful implementation exists but does not meet the production requirement by itself.
- **NOT IMPLEMENTED**: no production implementation exists.
- **BLOCKED**: implementation requires an organizational or infrastructure decision.

## Readiness summary

| Area | Status | Evidence or reason |
| --- | --- | --- |
| Pipeline definition and action execution | IMPLEMENTED / TESTED | Backend-owned YAML, controlled argv execution, action registry, and unit suite. |
| Append-only logs and cursor API | IMPLEMENTED / TESTED | PostgreSQL migration, bounded buffer, stable entry IDs/sequences, `/api/v1/runs/{run_id}/logs`, unit and isolated PostgreSQL tests. |
| Frontend incremental logs | IMPLEMENTED / TESTED | Cursor polling, UUID deduplication, run-sequence ordering, stage isolation, legacy snapshot fallback; TypeScript and Vite builds pass. |
| Schema/startup gate | IMPLEMENTED / TESTED | Controlled Compose migration, advisory migration lock, startup revision check, `/ready`, isolated full-chain migration. |
| Authentication, RBAC, tenant isolation | BLOCKED | Approved OIDC provider, issuer/audience, tenant model, roles, and service identities are not defined. APIs are not production-safe until this is resolved. |
| Durable pipeline worker | BLOCKED | Execution still originates from FastAPI `BackgroundTasks`; Service Bus namespace/queue, managed identity, lease/SLA, and worker topology are not approved/configured. |
| Durable artifact storage | BLOCKED | Artifacts are discovered from local run workspaces. Azure Storage account/container, identity, authorization, retention, and malware/content policy are not approved/configured. |
| Production observability | PARTIAL | Liveness/readiness and application logs exist; metrics backend, tracing, alert routes, SLOs, and audit sink are undefined. |

Production readiness is therefore **BLOCKED**. Do not expose the API publicly.

## Platform architecture

The React/Vite frontend calls the FastAPI backend under `/api/v1`. The backend uses service/domain/repository layers. PostgreSQL stores project, configuration, trigger, run, and append-only log state. Git connection data is separated into the `scm` schema. Pipeline definitions are resolved by the backend; the application repository does not supply an executable `pipeline.yaml`.

Current execution flow:

1. An API or webhook creates a `PipelineRun` from an immutable resolved definition and source commit.
2. The API claims the run and schedules `PipelineExecutionService.execute_claimed` with FastAPI `BackgroundTasks`.
3. The execution engine prepares a run-specific workspace, checks out the exact commit, evaluates the stage/step DAG, and executes controlled argv commands or registered actions.
4. Output is redacted, buffered with bounded batch settings, and appended to PostgreSQL with per-step and per-run ordering.
5. The frontend fetches the run snapshot and incrementally polls cursor-based log pages, deduplicating by entry UUID and ordering by `run_sequence`.
6. Reports are generated beneath the run workspace and exposed by artifact list/content/download APIs.

Step 2 is not durable across API-process failure. Step 6 is not durable if the workspace host or volume is lost.

## Frontend/backend contracts

The API prefix is `/api/v1`. Important contracts are:

- `GET /health`: process liveness only.
- `GET /ready`: database availability and exact Alembic-head compatibility in database mode.
- `GET /api/v1/runs/{run_id}`: run, groups/stages/steps, status, metadata, and legacy log fields.
- `GET /api/v1/runs/{run_id}/logs?after_sequence=<n>&limit=<n>`: incremental `entries`, `next_sequence`, and `has_more`.
- `GET /api/v1/runs/{run_id}/stages/{stage_definition_id}`: selected stage detail.
- `GET /api/v1/runs/{run_id}/stages/{stage_definition_id}/steps/{step_definition_id}`: selected step detail.
- `GET /api/v1/runs/{run_id}/artifacts`: paginated run artifacts.
- `GET /api/v1/runs/{run_id}/artifacts/{artifact_id}/content`: text report content.
- `GET /api/v1/runs/{run_id}/artifacts/{artifact_id}/download`: file response.

Errors use `{ "error": { "code": "...", "message": "...", "details": [...] } }`. The frontend also safely handles legacy FastAPI `detail` responses while deployments converge. It does not fall back from the incremental log API to obsolete full-log polling.

The run page preserves the existing overview, group/stage cards, manual selection, live statuses/timers, stdout/stderr, reports, artifact downloads, filters, scrolling, and copy/download log controls.

## Database schema and migration chain

At the 11 October 2026 review, Alembic had one head: `f4c9a1e27b63`.

Relevant tail:

```text
9c4e2f1a6b73 -> 31fa8c29b6e1 -> d82f4c1ab690 -> f4c9a1e27b63
```

- `31fa8c29b6e1`: component Dockerfile directory.
- `d82f4c1ab690`: step log sequence precursor.
- `f4c9a1e27b63`: append-only `oltp.step_log_entries`, run counters, constraints, and indexes.

Core `oltp` tables include projects, pipelines, pipeline configuration versions, resolved definitions, components/options, triggers/deliveries, pipeline runs, stage runs, step runs, and step log entries. `scm` owns repository credentials and repository connections.

Online Alembic execution uses a PostgreSQL session advisory lock so two migration jobs cannot advance the same database concurrently. Compose treats migration as a one-shot phase and starts the backend only after successful completion. The application also compares the database revision set to the source migration head during startup and fails closed on mismatch. `/ready` returns 503 when the database is unavailable or incompatible.

Historical runs remain readable through legacy stdout/stderr fields when no append-only entries exist. New log entries must not be duplicated into both display paths.

### Controlled development migration runbook

Do not run this until an operator approves the maintenance window.

1. Confirm no pipeline run is `QUEUED`, `RUNNING`, or otherwise active.
2. Record `alembic current` and confirm the expected source head with `alembic heads`.
3. Review generated SQL and the migration source, especially the new foreign keys/indexes.
4. Create a PostgreSQL backup outside the database volume, verify the backup can be listed/read, and record its checksum and retention location.
5. Run `alembic upgrade head` once with the migration identity.
6. For that historical review, confirm `alembic current` is `f4c9a1e27b63`, inspect constraints/indexes, start the matching backend image, and require `/ready` to return 200. For a current deployment, derive the expected revision from the matching source image.
7. Run API/log smoke tests before re-enabling pipeline starts.

Rollback is restore-oriented. The `f4c9a1e27b63` downgrade drops append-only rows and counters, so do not downgrade a database containing new logs unless data loss is explicitly accepted. Prefer rolling the application forward; if rollback is mandatory, stop writers and restore the verified backup together with the matching application image.

## Pipeline action registry and lifecycle

Registered built-in actions:

- `source.checkout@1`: resolves repository credentials internally and checks out the requested immutable commit.
- `container.build@1`: builds with a validated repository-relative Dockerfile directory and captures the local/immutable image reference.
- `registry.publish@1`: publishes to the configured ACR target.
- `azure.container-app.deploy@1`: deploys the produced image and validates revision/health contracts.

All other template operations use controlled argv values. Shell command strings, `shell -c`, eval-style Python/Node execution, unsafe working-directory escape, and application `.env` copying are prohibited. Strict failures block dependent work; `continue_on_error` preserves a failed step while allowing the approved downstream graph to continue. Application scanner/test findings remain visible as application failures and must not be reclassified as platform success.

The standard Python flow covers SOURCE, VALIDATE, BUILD, TEST, SECURITY, PACKAGE, and DEV, including Ruff, Mypy, pytest/coverage, Gitleaks, Semgrep, Bandit, pip-audit, Trivy repository, Trivy image, container build, registry publication, and Azure Container Apps deployment contracts.

## Logging architecture

Each pending entry has a stable UUID. PostgreSQL allocates sequences atomically under row locks, enforces uniqueness, and stores stream, semantic level, content, and creation time. Batches are bounded by entry count, elapsed time, and bytes. Defaults are 50 entries, 500 ms, and 256 KiB per batch. Step/run limits and preview/detail limits bound memory and response work.

The buffer flushes on threshold, quiet interval, normal completion, execution failure, and cooperative cancellation. Redaction occurs before persistence. Stable UUIDs make an acknowledgement-loss retry idempotent. Cursor reads use `run_sequence` and do not reconstruct the full run log.

An unavoidable crash window remains between receiving process output and the database commit. Meeting a zero-loss SLA requires the durable worker to spool/ack output through approved durable infrastructure. Retention and archival policy are also not defined.

## Artifact and report architecture

The backend discovers JUnit, coverage, Gitleaks, Semgrep, Bandit, pip-audit, Trivy repository, and Trivy image reports inside a validated run workspace. Paths are traversal-protected and artifact IDs are stable. The frontend lists real API results, scopes them to the selected stage, renders supported report content, and downloads through the backend endpoint.

This is **PARTIAL**: local workspace/volume storage is not production durability. The approved storage adapter should expose put, metadata/list, streamed get, delete, and retention operations. An Azure Blob implementation should use managed identity, a private container, run/project-prefixed keys, conditional/idempotent uploads, validated content types and sizes, encryption, private endpoints where required, lifecycle retention, and audited short-lived authorization. API authorization must be enforced before issuing or streaming content. No storage account or credentials were invented in this change.

## Durable worker and queue design

The target design is **BLOCKED**, pending approval. The recommended boundary is:

1. API transaction creates a run plus durable dispatch/outbox record.
2. A dispatcher publishes the run ID to Azure Service Bus using managed identity and records dispatch state.
3. A separate worker receives in peek-lock mode, atomically claims a lease/version on the run, renews both broker and database leases, and executes in the isolated Docker runner.
4. State transitions and output are idempotent. Duplicate delivery observes the existing lease/terminal state and does not execute twice.
5. Transient failure abandons or schedules a bounded retry; poison messages dead-letter with audit context.
6. Cancellation is durable state checked between and during steps. Timeouts terminate child containers/processes and flush logs.
7. Graceful shutdown stops intake, cancels/finishes within policy, flushes logs, releases ownership safely, and lets uncompleted messages redeliver.
8. A recovery reconciler finds expired leases/interrupted runs and either resumes from an approved boundary or marks them failed; it never guesses that an arbitrary command is replay-safe.

Required decisions: Service Bus namespace/queue and DLQ policy, managed identities, worker hosting and network, max concurrency, visibility/lock renewal, retry/backoff/dead-letter thresholds, execution/cancellation timeouts, resume policy per action, and log-loss/recovery SLA.

## Authentication, authorization, tenants, and audit

Production authentication and authorization are **NOT IMPLEMENTED / BLOCKED**. Current routes must remain private/local.

The required approved design must specify:

- OIDC provider, issuer(s), API audience, accepted signing algorithms, JWKS/key-rotation behavior, and clock skew.
- Tenant claim/source, project membership model, and whether projects can span tenants.
- Roles and action matrix (suggested concepts only: viewer, developer/operator, project admin, platform admin).
- Service principals/workload identities for dispatcher, worker, migrations, storage, and deployments.
- Audit event schema, immutable destination, retention, privacy classification, and incident access.

After approval, authentication middleware must validate signature, issuer, audience, expiry/not-before, and token type. Server-side membership/RBAC checks must scope every project, repository, connection, credential, pipeline, run, log, report, artifact, action, webhook, and administrative query. Never trust a client-supplied user or tenant ID. Add negative tests for unauthenticated access, cross-project IDs, cross-tenant IDs, role escalation, artifact/log enumeration, and service-identity boundaries.

## Security and configuration

Configuration is environment-driven. Non-secret variables are documented in `.env.example`; secret values must come from an approved secret manager or deployment secret mechanism and must not be committed.

Current variable groups:

- Runtime/database: `USE_DATABASE`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`.
- Analytics: `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_DB`.
- Git/security: `CREDENTIAL_ENCRYPTION_KEY`, `UPSTREAM_TIMEOUT_SECONDS`, `CORS_ORIGINS`.
- Execution: `PIPELINE_WORKSPACE_ROOT`, `PIPELINE_MAX_CONCURRENT_RUNS`, `PIPELINE_CLEANUP_AFTER_RUN`, `DOCKER_WORKSPACE_VOLUME`, `DOCKER_COMMAND_TIMEOUT_SECONDS`, `TRIVY_DB_CACHE_VOLUME`.
- Logs: `PIPELINE_LOG_BATCH_SIZE`, `PIPELINE_LOG_FLUSH_INTERVAL_SECONDS`, `PIPELINE_LOG_BATCH_MAX_BYTES`, `PIPELINE_STEP_LOG_MAX_BYTES`, `PIPELINE_RUN_LOG_MAX_BYTES`, `PIPELINE_LOG_PREVIEW_MAX_BYTES`, `PIPELINE_LOG_DETAIL_MAX_ENTRIES`, `PIPELINE_EXECUTOR_CAPTURE_MAX_BYTES`.
- Delivery: `ACR_LOGIN_SERVER`, `ACR_REPOSITORY`, `AZURE_RESOURCE_GROUP`, `AZURE_CONTAINER_APP_NAME`, `APPLICATION_HEALTH_URL`.

The current Python settings still contain local-development defaults for database identities/passwords. Compose also provides local defaults. These are not acceptable production secret defaults; production manifests must explicitly supply secret-backed values, and a future environment-profile decision should make insecure defaults fail closed outside local development.

Rotate the credential-encryption key only with an approved decrypt/re-encrypt procedure and a verified backup; losing it makes stored repository credentials unreadable. Rotate database, OIDC, Service Bus, storage, ACR, and deployment identities using overlap where supported, validate readiness/worker access, then revoke the old version. Never log token, DSN, PAT, or key values.

## Local setup and validation

1. Copy `.env.example` to the ignored `.env` and set local-only values.
2. Generate and retain a Fernet `CREDENTIAL_ENCRYPTION_KEY`.
3. Verify `docker compose config` before startup.
4. Start the controlled stack with `docker compose up --build`; `migrate` must complete before `backend` starts.
5. Require `/health` and `/ready` to return 200 before testing the UI.
6. Start the frontend with its configured API base URL.

Validation commands:

```powershell
conda run -n sdlc-backend-py312 python -m pytest tests --ignore=tests\integration -q
conda run -n sdlc-backend-py312 ruff check .
conda run -n sdlc-backend-py312 alembic heads
npx tsc -b
npx vite build --configLoader native
npm run lint
git diff --check
```

PostgreSQL tests require an explicitly isolated, disposable database and both `RUN_POSTGRES_LOG_TESTS=1` and `TEST_POSTGRES_DATABASE_URL`. Never point those tests at the development or production database.

## Deployment, recovery, and operations

Build immutable backend/frontend artifacts from the same reviewed source revisions. Run migrations as a single controlled job with a least-privilege migration identity; do not run them independently in every web replica. Start API replicas only after migration success and require readiness before routing traffic. Roll application revisions back only to versions compatible with the database head.

Back up PostgreSQL with documented RPO/RTO, encrypted off-site retention, and recurring restore drills. Back up the credential-encryption key separately under restricted access. Durable object storage must have versioning/soft delete and lifecycle policy. Queue recovery must include DLQ alarms and replay approval. Workspace loss is currently artifact loss, so it is not an acceptable production recovery design.

Operational work still required: structured JSON log policy/correlation IDs, metrics exporter and dashboards, traces, alerts for readiness/schema mismatch/migration failure/DB pool saturation/queue age/DLQ/worker lease expiry/log flush errors/artifact upload failures, resource requests/limits, autoscaling policy, audit retention, vulnerability/patch policy, and tested incident/DR runbooks.

## Test evidence from this review

- Backend non-PostgreSQL suite: **234 passed**.
- Focused schema/readiness/error tests: **8 passed**.
- Isolated PostgreSQL migration at that review: base through `f4c9a1e27b63` succeeded; that review's head was confirmed.
- Real PostgreSQL integration: **4 passed** against an isolated disposable PostgreSQL 18 database for concurrent writers, stable retry IDs/rollback, cursor pagination, run/step isolation, and terminal cancellation flush.
- Frontend TypeScript: passed.
- Frontend Vite production build: passed.
- Frontend ESLint: 0 errors, 5 pre-existing hook dependency warnings.
- Backend container image: current source and Dockerfile built successfully with the pinned Python 3.12 base digest; the temporary verification tag was removed afterward.
- Browser E2E: no Playwright/Cypress suite is configured; not run.
- Full real pipeline, Docker scanner run, ACR/ACA deployment, load test, authentication tests, worker recovery tests, and object-storage tests: not run or not implementable until the blockers above are resolved.

## Remaining work and approval gates

1. Approve OIDC provider/claims, tenant model, RBAC matrix, service identities, and audit destination.
2. Approve Service Bus and worker topology/SLA, then replace API `BackgroundTasks` as the production execution path.
3. Approve Azure Blob account/container, identity/network, retention, scan/content limits, and download model; implement the storage adapter.
4. Approve a development maintenance window and backup location, then back up and migrate the development database from `d82f4c1ab690` to `f4c9a1e27b63`.
5. Add authorization/isolation, worker restart/retry/cancel, object storage, browser E2E, full runner/scanner, load, and disaster-recovery validation.
6. Define production environment profiles so development credential defaults cannot be accepted in production.

Until items 1–3 are completed and validated, both production deployment and public exposure remain blocked.
