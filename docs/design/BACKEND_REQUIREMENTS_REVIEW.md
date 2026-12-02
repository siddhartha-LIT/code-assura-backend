# Backend Requirements Review

> **Historical requirements review.** Frontend and backend observations below
> describe the original review, not the implemented system. See
> [current status](../CURRENT_STATUS.md).

Scope: analysis only. Reviewed `E:\SDLC-Frontend` source/configuration and `DevSecOps_Platform_Backend_Handoff_v1_Azure_Container_Apps.docx`. No backend, integration, template, Dockerfile, or frontend implementation was created.

## 1. What the frontend currently represents

The frontend is a React 19 + TypeScript + Vite wireframe (`E:\SDLC-Frontend\package.json`). Routes in `src/App.tsx` cover authentication/workspace onboarding, project creation/list/detail, pipeline creation/configuration, and one pipeline-run view.

- Projects are stored only in browser `localStorage`; seeded cards, pipeline details, run stages, counters, status, logs, users, and dates are hard-coded (`src/pages/DevOps/NewProject.tsx`, `Projects.tsx`, `ProjectDetails/ProjectDetails.tsx`, `PipelineRun/PipelineRun.tsx`).
- The configuration wizard models Component -> Repository -> Trigger. It displays Python/FastAPI, OCI container, PostgreSQL/Alembic, GitHub repository validation, credentials, and Push/PR/Webhook/Manual/Schedule triggers (`PipelineConfiguration/PipelineConfiguration.tsx`).
- Integrations and Build History appear only as inactive navigation items. There are no dedicated CI/CD, deployment, environment, approval, artifact, Container Registry, or Azure configuration routes.
- The run page visually matches the seven requested CI stages and exposes stage/step cards plus a static log terminal. There is no CD flow UI.
- Authentication/workspace screens are client-side flows for email/password, Owner/Member membership, workspace setup, tool selection, and invitations (`src/pages/Nexa/Nexa.tsx`, `src/components/modals/`). Microsoft Entra sign-in is not represented.
- There is no API client/service folder, network data access, shared domain-model layer, or generated API types. Types are small component-local interfaces.
- The frontend repo contains no product requirement DOCX and only the stock Vite `README.md`. The substantive requirement document is the DOCX in this backend repo.

## 2. End-to-end user flow

Target flow:

1. Authenticate with Entra and select an authorized organization/workspace.
2. Create/select a project and install/authorize the platform GitHub App.
3. Select repository and default branch; backend validates access and analyzes the repository.
4. Confirm/override detected language, framework, runtime, package manager, working directory, test tooling, port, and health endpoint.
5. Configure triggers, CI/security controls, quality gates, Azure environment targets, and promotion/approval policy.
6. Save a versioned pipeline configuration; backend resolves platform-owned pipeline and Docker templates.
7. Trigger manually or via a verified push, PR, webhook, or schedule event.
8. Backend creates a run for an exact commit, enqueues it, and exposes authoritative live stage/step status and logs.
9. Runner executes CI, pushes one image to ACR, and records its immutable digest.
10. After gates, deploy/promote that same digest through DEV -> QA -> UAT/Pre-Prod -> PROD; record ACA revisions, health, approvals, history, and rollback target.

The existing UI implements navigation and local demonstrations of only parts of steps 1, 2, 5, and 8.

## 3. Backend capabilities implied by the UI

- Workspace/organization membership, roles, invitations, and project tenancy.
- Project and pipeline CRUD, configuration drafts/validation/versioning, and pipeline health summaries.
- GitHub authorization, repository/branch discovery, connection validation, repository analysis, and trigger matching.
- Credential/integration metadata with test-connection operations and secret references.
- Run start/cancel/retry; deterministic stage/step state; counters derived from step records; build/deployment history.
- Live and historical step logs, durations, commit/branch/actor/trigger metadata, normalized failures, and pagination/filtering.
- Artifacts, quality/security evidence, gates/approvals, environments, deployments, promotion, and rollback.
- Notifications/alerts and complete audit history for privileged actions.

## 4. Requirement/UI inconsistencies

- **Wrong phase target:** pipeline configuration displays `Kubernetes` as Delivery Target (`PipelineConfiguration.tsx:448-455`), and workspace setup offers Kubernetes and Jenkins (`WorkspaceSetupModal.tsx:312-316`). Phase 1 must present GitHub plus Azure services/Container Apps, not Jenkins/Kubernetes as execution architecture.
- **Jenkins-derived credentials:** `Global (Jenkins, nodes, items...)` and broad global credential scope appear at `PipelineConfiguration.tsx:1277-1285` and `1388-1396`. Replace the concept with tenant/project/integration scopes and least privilege; do not reproduce Jenkins semantics in the backend.
- **Repository credential model:** username/password and PAT-like labels dominate while GitHub App is selectable but non-functional. GitHub App installation authorization and short-lived tokens should be the primary model; generic secrets need a separately governed use case.
- **Repository-owned assumptions:** VALIDATE includes `Dockerfile / IaC detection` (`PipelineRun.tsx:67`). Detection may be informational, but a user Dockerfile/IaC must not be required; the platform template selection/result should be explicit.
- **Status vocabulary:** UI types support only passed/running/pending and display `Success`; the required canonical enum also includes queued, failed, blocked, waiting approval, cancelled, and skipped. UI labels may map `PASSED` to “Success,” but API values must remain canonical.
- **Counters/state:** current TEST `2/5` is consistent with two passed and one running, and pending `0/5` cards are consistent in the inspected source. No completed card with an incorrect count was found. However, all counts and status fields are independently hard-coded, so the backend contract must derive stage status/counters from Step Runs and the frontend must not calculate or persist them.
- **Dates/data conflict:** hard-coded future dates, pipeline health, environment, and success summaries are unrelated to route/project data. Treat all as mock content.
- **GitOps/Argo/AKS/Helm and A/B:** none were found on the pipeline execution screen. They remain explicitly deferred. A/B traffic split was not found and must not enter Phase 1.
- **Container Registry Runtime/Networking:** no Container Registry screen exists, so this reported issue cannot be verified. If added, registry configuration should contain registry identity/repository/access settings; app runtime, ingress, port, scaling, and networking belong to the ACA environment/deployment target.
- **Azure mismatch/missing UI:** no Service Principal, Managed Identity, Workload Identity/OIDC, ACR, Key Vault, Container Apps target, revision, promotion, or rollback screen exists. The UI therefore does not yet substantiate the Azure requirements.
- **Document scope drift:** the handoff DOCX lists Flutter detection/templates and asks for Flutter defaults. Per current direction, Flutter packaging/template work is on hold. Its generic “advanced progressive delivery deferred” wording also needs reconciliation with the requested initial consideration of standard, blue-green, and canary deployments.

## 5. Missing backend requirements

- Tenant boundary and RBAC matrix (viewer/operator/approver/admin), separation of duties, and authorization for secrets, run actions, approvals, and production promotion.
- Precise pipeline/config versioning, immutability of runs, template compatibility/version pinning, and migration/deprecation policy.
- Allowed state-transition table, retry semantics (step/stage/full run), cancellation races, runner-loss recovery, concurrency controls, idempotency, and duplicate-trigger behavior.
- Monorepo support and safe override schema: working directory, commands, paths, runtime/package manager, port/health check, resource profile, timeouts, build arguments, and environment references.
- Gate policy: thresholds, evidence, who may approve, expiry, rejection/re-approval, and automatic versus manual promotions.
- Log/event ordering, reconnect/resume protocol, redaction guarantees, retention, search/download limits, and artifact/SBOM/test-report retention.
- Runner trust/isolation model, network egress policy, base images/tool versions, cache poisoning controls, quotas, cleanup, and provenance/signing requirements.
- Environment topology and Azure naming/resource ownership; deploy-time configuration versus artifact configuration; database migration policy.
- Availability/observability objectives, backup/restore, audit retention, notification channels, rate limits, and cost/usage controls.

## 6. Recommended architecture

Use a modular FastAPI control plane backed by PostgreSQL, with a durable queue/broker and separately deployed isolated runners. FastAPI owns validation, authorization, configuration/version resolution, orchestration/state transitions, audit, and read APIs; it never runs repository commands in request processes. Store large logs/reports in object storage and their indexes/metadata in PostgreSQL. Publish structured runner events through an authenticated, idempotent ingestion path; expose REST plus SSE initially (WebSocket only if bidirectional needs justify it). Keep GitHub and Azure behind provider adapters so the core state machine and generic pipeline engine are provider-independent, while Phase 1 enables only GitHub and ACA.

Queue/broker, object storage, runner isolation technology, and deployment topology are implementation decisions requiring approval rather than assumptions.

## 7. Suggested domain models

- Identity/tenancy: `Organization/Workspace`, `User`, `Membership`, `Role`, `Invitation`.
- Configuration: `Project`, `RepositoryConnection`, `RepositoryAnalysis`, `Pipeline`, `PipelineConfigVersion`, `Trigger`, `Schedule`, `TemplateVersion`.
- Execution: `PipelineRun`, `StageRun`, `StepRun`, `RunEvent`, `LogStream/LogChunk`, `ExecutionAttempt`.
- Evidence/artifacts: `TestReport`, `SecurityFindingSummary`, `SBOM`, `Artifact` (ACR repo/tag/digest/commit/provenance).
- Delivery: `Environment`, `DeploymentTarget`, `Deployment`, `ContainerAppRevision`, `Gate`, `Approval`, `Promotion`, `Rollback`.
- Integrations/governance: `Integration`, `SecretReference`, `WebhookDelivery`, `AuditEvent`, `Notification`.

Runs must reference immutable commit, configuration version, and resolved template versions. Deployments must reference an existing artifact digest, never initiate a rebuild.

## 8. Suggested API groups (high level)

`auth/me/workspaces`, `projects`, `repository-connections/repository-analysis`, `pipelines/config-versions/triggers`, `runs/stages/steps/events/logs`, `artifacts/evidence`, `environments/deployments/promotions/rollbacks`, `gates/approvals`, `integrations/secrets`, `github/installations/webhooks`, `azure/connections/targets`, and `audit/notifications`.

Use commands for mutations such as start, cancel, retry, approve, reject, promote, and rollback; require idempotency keys where retries or external deliveries can duplicate actions. Do not expose secret values.

## 9. Pipeline/template architecture

- One generic, versioned pipeline schema and state machine composes common SOURCE, VALIDATE, SECURITY, QUALITY GATE, and PROMOTION actions with technology-specific BUILD/TEST/PACKAGE actions.
- Initial supported profiles: `python/fastapi` and `node/react`. Keep Flutter, Java, .NET, Go, Django, and Next.js inactive until separately approved.
- Repository analysis suggests a profile; the user confirms safe overrides. Persist structured configuration, not user-repository CI YAML.
- Resolve and snapshot template/action versions when a run is created so reruns are reproducible.
- Platform-owned Docker templates are rendered only into an isolated workspace. Record template version and build parameters; never commit the generated file to the user repository.
- PACKAGE builds and pushes once, records digest/provenance/SBOM/signature status, and makes that artifact the sole input to promotion.

## 10. Runner/execution architecture

1. Control plane validates eligibility, snapshots config/templates, creates run/stage/step records, and enqueues a signed job reference.
2. Runner claims with a lease/heartbeat, creates a fresh isolated workspace, obtains short-lived scoped credentials, and checks out the exact commit.
3. Runner executes allow-listed actions with CPU/memory/disk/time/network limits and streams sequence-numbered structured events plus redacted logs.
4. Control plane validates idempotency and legal state transitions, persists authoritative state, and fans out live updates.
5. Runner uploads reports/artifact metadata, destroys workspace/credentials, and acknowledges completion. Lease expiry produces an infrastructure failure eligible for controlled retry.

Cancellation must propagate to the worker; downstream steps become CANCELLED or BLOCKED/SKIPPED according to an approved transition policy. Application code is untrusted and must not share the FastAPI host or long-lived cloud credentials.

## 11. GitHub integration requirements

- GitHub App installation flow, installation/repository IDs, authorized repository and branch listing, minimum permissions, installation suspension/revocation handling, and short-lived installation tokens.
- Webhook endpoint with signature verification, delivery-ID idempotency, replay protection, payload/event storage policy, diagnostics, and mapping for push/PR events.
- Trigger filters for branches, PR actions, paths/monorepos, drafts/forks, and optional concurrency/cancel-superseded policy.
- Manual and scheduled runs must still resolve an immutable commit SHA and record actor/source.
- Repository connection testing and analysis must run outside request processing when slow; never store PATs by default when a GitHub App can be used.

## 12. Azure Container Apps requirements

- Store tenant/subscription/resource-group, ACA managed environment/app, ACR, region, and non-secret identity/resource IDs per environment.
- Resolve Key Vault references at execution/deployment time; prefer workload federation/managed identity where deployment topology supports it. Service Principal credentials are a controlled fallback, not the default.
- Push one OCI image to ACR, verify and persist the immutable digest, then deploy that digest (not a mutable tag) to distinct DEV/QA/UAT/PROD targets.
- Create/update ACA revisions; configure allowed environment values, secrets references, ingress/port, probes, scaling/resource profile; poll operation and revision health; record Azure operation/correlation IDs.
- Record current and prior stable revision/digest and support explicit audited rollback without rebuild.
- Model standard safe deployment first. Blue-green and canary need precise ACA revision/traffic behavior, health criteria, bake time, abort, and rollback rules before implementation. A/B is deferred.

## 13. Security/credential concerns

- Entra authentication and backend-enforced tenant RBAC; never trust frontend roles or workspace IDs.
- Separate control-plane, runner/build, deployment, and application-runtime identities with least-privilege Azure RBAC.
- Persist only secret references and encrypted provider material when unavoidable; never return credentials or generated webhook secrets after initial creation. The current UI's revealable static secrets must not define the API.
- Short-lived GitHub/Azure credentials, webhook signature verification, CSRF/session protection as applicable, audit of integration changes and privileged actions.
- Redact exact and transformed secrets before logs leave the runner; prevent secrets in errors, events, reports, cache layers, and build provenance.
- Validate URLs against SSRF, repository and archive paths against traversal, overrides/build args against injection, and outbound runner traffic against an approved egress policy.
- Isolate untrusted builds, scan outputs/images, protect caches, apply quotas/timeouts, and define cleanup/retention and incident revocation procedures.

## 14. Questions/decisions requiring approval

1. **Identity/tenancy:** Is Entra-only authentication required for MVP, and what workspace roles and production-approver separation are required? Retain any local password flow?
2. **Infrastructure choices:** Which PostgreSQL hosting, durable queue/broker, object/log storage, live-event transport, and runner isolation/hosting model are approved?
3. **GitHub:** Who owns the GitHub App, which GitHub edition(s) are supported, and what minimum permissions/event/filter/concurrency policy is approved?
4. **Application profiles:** Confirm exact Python/FastAPI and React/Node runtime/package-manager/test defaults, monorepo support, and whether user command overrides are allowed in MVP. Confirm Flutter is fully excluded.
5. **Security/gates:** Which scanners are mandatory, their severity/coverage/license thresholds, artifact signing/provenance requirement, and failure-waiver process?
6. **Promotion:** Which gates are automatic/manual, who can approve each environment, whether rejected/expired approvals can be retried, and whether DEV deploys automatically after CI?
7. **Azure topology/identity:** Exact tenant/subscription/resource groups/regions/ACA targets/ACR/Key Vault and naming convention; choose managed identity versus workload federation per control plane and runner. Is Service Principal fallback permitted?
8. **Deploy/rollback:** Define “zero-downtime,” stable revision, health/smoke criteria, migration handling, automatic versus manual rollback, and whether blue-green/canary are MVP or follow-on. A/B remains deferred.
9. **Data policy:** Log/event/artifact/SBOM/audit retention, download/access rules, repository payload retention, backup/restore objectives, and sensitive-data residency.
10. **Frontend contract:** Should Build History and Integrations become routes in the first contract, and when will CD environments, approvals, artifacts, Azure target, deployment history, and rollback UX be specified?

## 15. Prioritized backend implementation order

| Priority | Build | Why / dependencies | Postpone |
|---|---|---|---|
| 0 | Approve decisions above; write API/state-transition and tenancy/RBAC contract | Prevents schema and security rework; all later work depends on it | Provider implementation |
| 1 | FastAPI control-plane skeleton, migrations, core Project -> Repository -> Pipeline -> Run -> Stage -> Step persistence, canonical statuses, audit foundation | Establishes authoritative backend state and immutable configuration references | Extra languages, Azure deployment |
| 2 | Frontend-facing CRUD/read contracts, validation, derived counters, history pagination, mockable REST + SSE contract | Replaces local/hard-coded authority and fixes status semantics | Rich dashboards/notifications |
| 3 | State machine/orchestrator, idempotent commands/events, cancellation/retry/lease rules | Required before executing untrusted jobs or accepting webhooks | Advanced policy engine |
| 4 | Durable queue plus isolated minimal runner, structured events, redacted logs, limits/cleanup | Proves control/execution separation safely | Autoscaling optimization and broad caches |
| 5 | Repository analyzer and versioned resolver for only Python/FastAPI and React/Node | Enables platform-owned behavior with user confirmation | Flutter/Java/.NET/Go/Django/Next.js |
| 6 | CI actions, initial security tools/gates, reports/SBOM; platform Docker templates; build and local artifact metadata | Produces a policy-checked container without repository CI/Docker files | Plugin marketplace and arbitrary actions |
| 7 | GitHub App connection and verified push/PR webhooks; manual/schedule/webhook triggers | Depends on idempotent runs, runner, RBAC, and approved permissions | GitLab/Jenkins/Azure DevOps providers |
| 8 | ACR push, digest/provenance persistence, Key Vault/identity integration | Creates the immutable promotion unit | Multi-registry/multi-cloud |
| 9 | ACA DEV deployment, revision/health/history and basic standard-safe rollback | Proves Phase-1 deployment target and stable-revision semantics | Blue-green/canary until semantics approved |
| 10 | QA/UAT/PROD targets, gates/approvals, same-digest promotion, audited rollback | Depends on artifact identity, environment policy, RBAC, and DEV deployment | A/B, GitOps, Argo CD, AKS, Helm |
| 11 | Hardening: HA/observability, quotas, retention, backup/restore, security testing, runner scaling | Production readiness after end-to-end correctness | Multi-cloud and advanced marketplace |

