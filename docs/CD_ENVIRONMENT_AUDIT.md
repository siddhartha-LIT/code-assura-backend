# Orvion AI — Complete CD Environment Audit

> **Status (2 December 2026): Historical audit.** Findings below reflect the
> 25 October 2026 source review. They have not been revalidated against the
> current frontend, deployment environment, or subsequent backend changes.

Date: 2026-10-25  
Scope: static, read-only audit of frontend, backend, persistence, Azure adapter, executor, and tests. No tests or live Azure operations were run.

## Status legend

- **IMPLEMENTED**: connected production code exists and focused automated coverage exists.
- **PARTIAL**: useful code exists, but orchestration, UI/API wiring, evidence, or coverage is incomplete.
- **MISSING**: no usable end-to-end contract exists.
- **UNVERIFIED**: code exists, but no live-environment evidence was found during this audit.

## Architecture finding

Two CD configuration stacks coexist:

1. **Pipeline-level legacy stack** — `app/domain/deployments.py`, `app/services/deployment_service.py`, `deployment_targets`, and `cd_configuration_versions`. It supports **DEV only**. Pipeline configuration/history pages still read this stack.
2. **Project-level delivery stack** — `app/domain/project_delivery.py`, `ProjectCDWizard.tsx`, `ProjectDeploymentExecutor`, and `project_*` persistence. It supports **DEV, QA, UAT, PROD**, multi-component matrices, approvals, QA evidence, and manual execution.

The active seven-step wizard is `ProjectCDWizard`, but after saving project-level configuration it navigates to a page that reads the legacy pipeline-level configuration API. This split is the main reason existing capability appears missing.

## Environment audit matrix

Abbreviations: **W** wizard/configuration; **M** multi-component/ACA targets; **I** immutable promotion; **D** secrets/migrations/jobs; **V** deployment/revision/health/logs/timestamps; **G** QAOps/approvals/promotion; **R** failure/retry/rollback/history; **UI/T** API/UI/tests.

| Environment | W | M | I | D | V | G | R | UI/T | Live Azure |
|---|---|---|---|---|---|---|---|---|---|
| **DEV** | **IMPLEMENTED**: seven-step project wizard; legacy wizard also exists | **PARTIAL**: manual project deployments support many components/dependencies; automatic Full CI/CD selects only one component | **IMPLEMENTED**: release bundle plus digest-pinned ACA update, no rebuild | **PARTIAL**: per-binding secrets/jobs and real ACA Job execution; expected schema revision verifier is rejected as unsupported | **IMPLEMENTED/PARTIAL**: real deploy, exact revision/image, health/smoke, Phase 1/2 logs and timestamps; deployment history has only aggregate `created_at/updated_at` | **PARTIAL**: DEV readiness is calculated, but it does not create/promote QA | **IMPLEMENTED/PARTIAL**: persisted failures, coarse deployment retry, component rollback, history; cancel does not stop an in-flight Azure operation | **PARTIAL**: strongest backend tests and live pipeline UI; project/legacy UI split remains | **Verified previously for one DEV component deployment/migration/revision/health. New Log Analytics retrieval remains live-unverified.** |
| **QA** | **IMPLEMENTED** in project wizard/model | **IMPLEMENTED in code**: per-component QA bindings and managed environment | **PARTIAL**: a QA deployment can reuse a bundle digest, but no DEV→QA promotion transaction/predecessor validation exists | **PARTIAL/UNVERIFIED**: generic per-environment jobs/secrets work in code; schema verifier missing | **PARTIAL/UNVERIFIED**: generic real executor works, but manual QA execution has no PipelineRun observer, `step_log_entries`, stage timestamps, or usable log UI | **PARTIAL**: HMAC QA evidence and QA approval/digest checks exist; QAOps page and evidence submission/handoff are not connected | **PARTIAL**: generic retry/rollback/history; no promotion-resume workflow | **PARTIAL**: APIs and deployment UI exist; only QA gate/evidence unit coverage, no QA execution/API/frontend test | **Required** |
| **UAT** | **IMPLEMENTED** in project wizard/model | **IMPLEMENTED in code** | **PARTIAL**: same bundle can be selected manually; no verified QA→UAT chain | **PARTIAL/UNVERIFIED** | **PARTIAL/UNVERIFIED**: generic executor, no UAT pipeline stages/log persistence/timestamps | **PARTIAL**: UAT approval gate exists; no automatic resume/promotion | **PARTIAL**: generic operations only | **PARTIAL**: selectable in deployment UI; no environment-specific execution/API/frontend tests | **Required** |
| **PRE-PROD** | **MISSING** as a distinct environment; one legacy label conflates “UAT / PRE-PROD” | **MISSING** | **MISSING** | **MISSING** | **MISSING** | **MISSING** approval gate/type | **MISSING** | **MISSING** from enums, schemas, wizard catalog, APIs, pipeline groups, and tests | **Required after implementation** |
| **PROD** | **IMPLEMENTED** in project wizard/model | **IMPLEMENTED in code** | **PARTIAL**: manual bundle deployment, no enforced UAT/PRE-PROD→PROD predecessor chain | **PARTIAL/UNVERIFIED** | **PARTIAL/UNVERIFIED**: generic executor, no PROD pipeline stages/log persistence/timestamps | **PARTIAL**: production approval exists; no promotion state machine or resume | **PARTIAL**: generic retry/rollback/history | **PARTIAL**: selectable in deployment UI; no PROD execution/API/frontend tests | **Required** |

## Feature evidence and exact gaps

### 1. Dynamic seven-step configuration

- **Reusable:** `ProjectCDWizard.tsx`, `ProjectCDConfigurationWrite`, `publish_configuration()`, `ProjectCDConfigurationModel`.
- Project wizard dynamically builds every selected environment × component binding and restores saved versions.
- **Gaps:** PRE-PROD absent. Pipeline-level configuration/history still use the DEV-only legacy APIs. No frontend wizard tests.

### 2. Multi-component projects and ACA destinations

- **Reusable:** `ProjectCDWizard`, `ProjectCDConfiguration.__post_init__`, `publish_configuration()`, `dependency_layers()`.
- Validates exact environment/component matrix, authorized connection/subscription/resource group, managed environment, app, registry, identity, and ACA Job ownership.
- **Gap:** automatic Full CI/CD chooses `components[-1]` and creates a one-component DEV bundle/deployment; project-wide automatic handoff is not implemented.

### 3. Immutable digest promotion

- **Reusable:** `ReleaseService`, `create_bundle()`, `_digest_image_reference()`, `deploy_component()`, rollback digest validation.
- **Gap:** deployments can manually reuse a bundle, but there is no promotion entity/state machine proving environment N+1 came from the successful deployment in environment N. No automatic promotion; pipeline YAML ends at DEV GATE.

### 4. Secrets, migrations, ACA Jobs

- **Reusable:** `MigrationMapping`, environment bindings, `run_migration()`, shared-database migration locks, Azure job execution-ID polling, Log Analytics retrieval.
- **Gaps:** `expected_revision` explicitly fails because no approved verifier-job contract exists. No QA/UAT/PROD live tests. `required_qa_evidence` is applied as a blocker to every environment even though evidence can only be attached to QA, which can deadlock non-QA deployments.

### 5. Deployment verification, logs, timestamps

- **Reusable:** `AzureContainerAppsDeploymentAdapter`, `ProjectDeploymentExecutor`, `PipelineRunService.record_delivery_stage()`, `step_log_entries`.
- **Gaps:** observer-backed step logs/timestamps are connected only through automatic DEV. Direct project deployment API execution passes no observer, so QA/UAT/PROD do not get pipeline-stage logs/timestamps. Migration logs may remain embedded in JSON records and are not rendered. Failed revision startup logs are not exposed by project deployment UI. Executor messages and stage IDs are hard-coded to DEV semantics.

### 6. QAOps, approvals, readiness

- **Reusable:** `record_approval()`, `record_qa_evidence()`, digest-map checks, HMAC verification, approval/evidence persistence.
- **Gaps:** `/devops/qa-environment` and Approvals/Promotions routes are placeholders. UI can approve/reject and show evidence counts, but cannot submit authenticated QA evidence. “Promotion readiness” is a DEV log decision, not an executable promotion. Policies are global booleans, not environment-specific gate policies.

### 7. Failure, retry, rollback, history

- **Reusable:** persisted deployment/component/migration errors, dependency blocking, failed/partial re-execution, digest-only component rollback, idempotency, deployment history.
- **Gaps:** retry is whole-deployment/coarse; component retry UI is disabled. Cancel changes local state and is checked between dependency layers but does not cancel a running ACA Job/PATCH. Rollback history is stored inside mutable component JSON rather than a dedicated immutable operation record. No cross-environment recovery/promotion behavior.

### 8. API/UI/tests

- **Reusable:** complete project delivery API surface in `app/api/v1/project_delivery.py`; client methods exist; `ProjectDeployments.tsx` connects create/execute/cancel/approve/rollback/history.
- **Gaps:** global Approvals/Promotions and QAOps routes are placeholders. Project wizard save redirects to legacy pipeline configuration history. No frontend tests were found. No focused project-delivery HTTP authorization/serialization suite was found. Executor tests are overwhelmingly DEV; QA covers gate/evidence only; UAT/PROD execution coverage is absent.

## Existing functionality that must be preserved

1. Working automatic DEV flow, its ten stage cards, timestamp correction, real `step_log_entries`, and CI→CD polling behavior.
2. Build-once digest capture, release evidence, immutable bundle records, and digest-pinned deploy/rollback checks.
3. Tenant/project authorization, Azure discovery validation, exact target/resource-group/environment validation, and approved write allowlist.
4. Versioned configuration saves that perform no deployment or Azure write.
5. Multi-component dependency ordering, independent components, one migration owner per shared database, and migration locks.
6. Honest REAL/SIMULATION separation; simulation must never produce live revision/health evidence.
7. Persistent deployment, approval, QA evidence, failure, and idempotency records.
8. Existing DEV live adapter, health/smoke checks, bounded log ingestion retries, redaction, and log quotas.

## Actual gaps, prioritized

### P0 — correctness/integration

1. Select one authoritative CD configuration path for UI reads/writes; connect project wizard history/environments pages to project APIs without deleting legacy DEV data.
2. Add a promotion workflow linking source deployment, target environment, the same bundle/digest map, gates, and resumable state. Current deployments are independent manual records.
3. Fix automatic Full CI/CD project scope: assemble all eligible project components instead of selecting one component.
4. Scope QA evidence blockers to QA and make approval policy environment-specific; otherwise non-QA deployments can be permanently blocked.

### P1 — environment completeness

5. Add distinct PRE-PROD across enum/schema/frontend/gates/tests. The project DB uses strings and does not itself require a new table, but application contracts do require changes.
6. Connect observer/log persistence and stage timing for manual/promoted QA/UAT/PRE-PROD/PROD executions; remove DEV-hard-coded messages.
7. Connect QAOps evidence ingestion UI/service handoff and the Approvals & Promotions page to existing APIs.

### P2 — operational depth

8. Add verifier-job contract for `expected_revision`.
9. Add precise component/stage retry and real ACA Job cancellation semantics.
10. Add immutable rollback-operation history and expose console/startup logs in deployment UI.
11. Keep blue/green and canary disabled until real traffic-shift execution and rollback are implemented.

## Required focused tests

1. Frontend seven-step save/restore for every environment × component matrix and correct project API routing.
2. Project-delivery HTTP tests: tenancy, permissions, serialization, idempotency, all environments.
3. Promotion tests: exact bundle/digest preservation, predecessor success, gate wait/resume, duplicate requests.
4. Automatic multi-component DEV handoff with mixed dependency graphs and independent pipelines.
5. QA evidence applies only to QA; UAT/PRE-PROD/PROD approval mappings and rejection paths.
6. Generic executor contract tests parameterized across DEV/QA/UAT/PRE-PROD/PROD, including migration failure, revision failure, health failure, logs, and timestamps.
7. Retry/cancel/rollback/history concurrency tests.
8. Live Azure smoke validation per non-DEV environment after configuration and IAM are approved.

## Minimal implementation batches

1. **UI contract alignment:** route project wizard/version/environment views to project APIs; add frontend tests. No executor change.
2. **Policy correctness:** environment-scoped approvals/QA evidence and parameterized backend tests.
3. **Promotion core:** persisted source→target promotion using the same bundle/digests; no pipeline graph changes yet.
4. **Automatic project scope:** multi-component DEV handoff while preserving current DEV behavior.
5. **PRE-PROD contract:** enum/schema/UI/gate support plus tests; reuse existing string-backed tables where safe.
6. **Environment execution evidence:** generic stage observer/log/timestamp wiring for QA/UAT/PRE-PROD/PROD.
7. **UI operations:** connect Approvals & Promotions and QAOps views; expose history/logs/retry/rollback.
8. **Live validation:** read/write tests only against explicitly approved QA, UAT, PRE-PROD, then PROD targets.

## Live-validation conclusion

- **DEV:** core deployment behavior has prior live evidence; the newest Log Analytics retrieval still requires a new live run.
- **QA/UAT/PROD:** code support exists but live behavior is **UNVERIFIED**.
- **PRE-PROD:** implementation is required before live validation.

