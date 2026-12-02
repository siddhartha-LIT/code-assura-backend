# Backend Phase-1 Design

> **Historical design baseline.** This proposal predates the implemented
> backend and the CodeAssura Azure DEV deployment. Its approval and gap
> statements are not current status. See [current status](../CURRENT_STATUS.md).

Status: design baseline awaiting approval for coding. Source: approved `BACKEND_REQUIREMENTS_REVIEW.md` plus the confirmed decisions in this task. This document does not select any unapproved infrastructure technology.

## Fixed scope and explicit exclusions

Phase 1 uses Python 3.12 and FastAPI as a control plane, PostgreSQL as the system of record, an abstract queue, and isolated runners. It supports only Python/FastAPI and React/Node application profiles and only Azure Container Apps as the deployment target.

User repositories contain normal application source and metadata. They do not need a Jenkinsfile, pipeline YAML, GitHub Actions/Azure Pipelines workflow, or Dockerfile. Pipeline definitions, YAML, and Docker templates belong to this platform. Phase 1 starts with standard templates, while its model preserves a future authorized Advanced DevOps YAML mode; the YAML engine/editor is not implemented in this phase.

Flutter, Java, .NET, Go, Django, Next.js, Kubernetes, AKS, Argo CD, GitOps, Helm, Jenkins, A/B traffic splitting, and blue-green/canary implementation are outside Phase 1. Blue-green and canary remain future capabilities requiring separate approval.

## 1. Phase-1 architecture

```text
React UI
   |
   | REST commands/queries + abstract live-event channel
   v
FastAPI control plane -------------------- PostgreSQL
   |  authorization, validation,              authoritative metadata/state
   |  orchestration, state machine, audit
   |
   v
QueuePort (technology not selected)
   |
   v
Isolated Runner ------------------------- LogStorePort / ReportStorePort
   | clone, build, test, scan, package,       technology not selected
   | ACR push, ACA deployment
   +---- GitHubPort (future adapter)
   +---- Azure ports (future adapters)
```

The control plane creates intent and owns state. A runner executes untrusted/long-running work and reports facts. FastAPI request processes never clone repositories or execute application commands, including controlled custom YAML commands, scanners, container builds, or deployments. PostgreSQL is authoritative for business and execution state; external stores, when selected, hold large log/report bodies referenced by metadata.

Initial delivery is a modular monolith for the control plane with explicit ports between domain/application logic and infrastructure. This preserves simple transactions while allowing queue, storage, identity, GitHub, Azure, and runner implementations to change independently.

The platform-definition flow is deliberately shared by both authoring modes:

```text
Standard Template OR future Authorized DevOps YAML
  -> schema + permission + action/command validation
  -> immutable PipelineConfigVersion
  -> immutable ResolvedPipelinePlan snapshot
  -> PipelineRun -> data-driven StageRun -> StepRun -> isolated Runner
```

## 2. Backend module boundaries

| Module | Owns | Must not own |
|---|---|---|
| Identity & tenancy | authenticated principal, workspace context, memberships, authorization ports | Entra-specific protocol details in domain logic |
| Projects | project lifecycle and workspace ownership | repository credentials or execution state |
| Repositories | repository connection metadata, branch selection, analysis result | GitHub SDK calls outside adapter |
| Pipelines | pipeline aggregate, standard/custom definition mode, draft validation, publish/version rules, triggers | mutable run history or pipeline files in application repositories |
| Templates | standard template catalog, action catalog, compatibility/permission checks, deterministic plan and Docker-template resolution | execution or user-repository files |
| Runs | run creation, orchestration, status derivation, cancel/retry commands | command execution |
| Logs & events | event ingestion/order/idempotency, log metadata and read contracts | unredacted secrets |
| Artifacts | immutable artifact identity/evidence | environment-specific rebuilds |
| Delivery | environments, promotions, deployments, gates, approvals, rollback intent | provider SDK calls outside adapter |
| Integrations | non-secret connection metadata and secret references | plaintext secret values |
| Audit | immutable actor/action/result records | operational logs as an audit substitute |
| Runner protocol | job envelope, lease/heartbeat/cancel/result contracts | queue-vendor or isolation-vendor assumptions |

Cross-module changes go through application services and domain events, not direct modification of another module's tables.

## 3. Core domain models

All primary entities use opaque IDs, workspace ownership where applicable, creation/update timestamps, and optimistic concurrency/version fields where user edits can race.

| Model | Essential data and invariants |
|---|---|
| `Workspace` | tenant boundary; name and lifecycle state |
| `User` / `Membership` | external subject identity and workspace role reference; exact RBAC roles remain undecided |
| `Project` | workspace, name, description, lifecycle state |
| `Repository` | project, provider, provider repository ID/full name, default branch, connection reference; no token |
| `RepositoryAnalysis` | repository, commit SHA, detected profile/signals, warnings, analyzer version, result time |
| `Pipeline` | repository, name, current published configuration version, enabled flag |
| `PipelineConfigVersion` | immutable published configuration; definition mode (`STANDARD_TEMPLATE` or future `ADVANCED_DEVOPS_YAML`), source definition/reference, canonical validated form, schema/version/content hash, author/time |
| `Trigger` | pipeline/config version, type, enabled flag, filters/configuration; secret reference only where needed |
| `PipelineRun` | pipeline/config snapshot, commit SHA, trigger context, status, timestamps, cancellation and retry lineage |
| `StageRun` | run, canonical stage key, sequence, status, timing, failure summary |
| `StepRun` | stage, stable step key, sequence, required/conditional flags, status, timing, normalized result |
| `ExecutionAttempt` | step/run attempt number, runner/lease reference, exit code, failure class, timings; append-only outcome |
| `RunEvent` | source event ID, run/stage/step IDs, sequence, type, payload metadata, occurrence/ingestion times |
| `LogStream` / `LogSegment` | step/attempt, byte or sequence boundaries, redaction status, storage reference/checksum |
| `Artifact` | producing run, type, ACR repository/tag, immutable digest, commit SHA, metadata/provenance references |
| `Environment` | project, ordered type (`DEV`, `QA`, `UAT_PREPROD`, `PROD`), display name, policy reference |
| `DeploymentTarget` | environment, provider=`AZURE_CONTAINER_APPS`, non-secret Azure resource identifiers |
| `Gate` / `Approval` | policy evaluation and human decision with actor, comment, evidence, and timestamps |
| `Promotion` | artifact, from/to environment, gate, status, actor/reason |
| `Deployment` | artifact digest, environment/target, ACA revision and operation metadata, status, health result |
| `Rollback` | failed/current deployment, selected stable deployment/revision/digest, actor/reason, outcome |
| `Integration` / `SecretReference` | provider, scope, non-secret metadata; opaque secret-store reference only |
| `WebhookDelivery` / `AuditEvent` | deduplication/troubleshooting metadata; immutable security/business audit record |

Execution statuses use only `PENDING`, `QUEUED`, `RUNNING`, `PASSED`, `FAILED`, `BLOCKED`, `WAITING_APPROVAL`, `CANCELLED`, and `SKIPPED`. Configuration/integration lifecycle states use separate enums and must not overload execution status.

## 4. Relationships between models

```text
Workspace 1---* Project 1---* Repository 1---* Pipeline
                                       Pipeline 1---* PipelineConfigVersion
                                       Pipeline 1---* Trigger
                                       Pipeline 1---* PipelineRun
PipelineRun *---1 PipelineConfigVersion (immutable snapshot reference)
PipelineRun 1---* StageRun 1---* StepRun 1---* ExecutionAttempt
PipelineRun 1---* RunEvent
StepRun/Attempt 1---* LogSegment
PipelineRun 1---* Artifact

Project 1---* Environment 1---1 DeploymentTarget
Artifact 1---* Promotion 1---1 target Environment
Environment/Gate 1---* Approval
Artifact 1---* Deployment *---1 Environment
Deployment 1---* Rollback (each rollback points to a stable Deployment)

Workspace/Project 1---* Integration 1---* SecretReference
```

A pipeline has exactly one repository in Phase 1. A project may contain multiple repositories/pipelines. A run belongs to one pipeline and one immutable configuration version. Its resolved plan records the exact ordered stages/steps plus all template/action/Docker-template versions used. A deployment always consumes an existing artifact digest.

## 5. Pipeline configuration/version model

Pipeline editing uses mutable drafts and immutable published versions. The model supports two platform-owned definition modes:

- `STANDARD_TEMPLATE`: the default Phase-1 mode. A user selects the Python/FastAPI or React/Node starter template and supplies typed configuration/approved overrides.
- `ADVANCED_DEVOPS_YAML`: a future mode for authorized DevOps engineers to edit a platform-owned YAML definition. The YAML remains in the platform configuration store, never in the application repository. Phase 1 preserves this representation and authorization boundary but does not implement its parser/editor/execution path.

Version flow:

1. Create a draft from empty/default configuration or a published version.
2. Validate the selected definition mode. Standard mode validates typed configuration. Future YAML mode must validate schema; permissions; unique stage/step IDs; dependencies; built-in action names; controlled command specifications; variables, references, and secret references; required fields; timeout/resource limits; profile compatibility; triggers; gates; build/package/promotion options; and environment references.
3. Publish atomically as the next version and update `Pipeline.current_config_version_id`.
4. A run snapshots the published version ID, canonical definition/content hash, exact ordered resolved stages/steps, action/template versions, commit SHA, and resolved-plan hash.
5. Editing later creates another version; it never changes existing runs.

Minimum canonical configuration, regardless of authoring mode:

```text
identity: name, description
source: repository_id, configured branch/ref policy, working_directory
application: profile_id, runtime/tooling selections, detected values + explicit overrides
pipeline: ordered stages; ordered steps; dependencies; built-in actions or controlled command specifications
ci: variables, tools, test/security controls, timeouts/resource-profile references
test: enabled suites and threshold-policy references
security: enabled control-policy references
package: OCI artifact, Docker-template selection/parameters, ACR connection reference
triggers: push | pull_request | manual | webhook | schedule configurations
delivery: environment/promotion stages, gate/threshold-policy references, build/package/deployment options, normal-safe strategy
secrets/environment: reference IDs only
```

Configuration contains no secret values. Advanced YAML is authored by an authorized DevOps engineer but remains a platform-owned versioned definition, not a repository-supplied pipeline. Every edit creates a new version and audit record. Exact runtime/package-manager defaults, YAML permissions, controlled-command policy, override permissions, and policy thresholds must be approved before the corresponding fields receive production defaults.

## 6. Pipeline Run -> Stage -> Step model

Creating a run performs one transaction that records run identity and its deterministic plan, then records/enqueues dispatch intent reliably. The plan contains ordered stage and step instances derived from the published configuration and pinned template/action catalogs. Stage IDs, count, order, and dependencies are data; the engine does not hard-code a fixed CI stage list.

The standard-template default CI order is:

`SOURCE -> VALIDATE -> BUILD -> TEST -> SECURITY -> PACKAGE -> QUALITY_GATE`

The standard-template default CD order is:

`DEV -> DEV_GATE -> QA -> QA_GATE -> UAT_PREPROD -> PROD_GATE -> PROD`

These are defaults, not engine constraints. Future authorized YAML may split or add stages—for example `UNIT_TEST`, `INTEGRATION_TEST`, `SONARQUBE`, `SECRET_SCAN`, `SBOM`, or `TRIVY`—and reorder them where validated dependencies permit. CI and CD use the same generic `StageRun`/`StepRun` machinery. Gate stages contain policy-evaluation and, where configured, approval steps. Deployment stages contain deploy, observe, verify, and record steps. Stable unique IDs and explicit dependencies drive orchestration; display names are presentation metadata.

The API returns, rather than asks the UI to derive:

- canonical stage and step status;
- `total_steps`, `terminal_steps`, `passed_steps`, and `failed_steps`;
- started/finished/duration timestamps;
- current runnable/active step;
- normalized failure code and user-safe summary.

`terminal_steps/total_steps` is the progress counter. A stage is not PASSED merely because all currently visible steps appear complete; backend dependency and gate rules decide it.

## 7. State machine and allowed state transitions

The same base transition rules apply to run, stage, step, deployment, and promotion executions, with eligibility restrictions by entity type.

| From | Allowed next states | Meaning |
|---|---|---|
| `PENDING` | `QUEUED`, `WAITING_APPROVAL`, `BLOCKED`, `SKIPPED`, `CANCELLED` | dependency/policy evaluation decides eligibility |
| `QUEUED` | `RUNNING`, `FAILED`, `CANCELLED` | dispatch succeeds, exhausts an infrastructure policy, or is cancelled |
| `RUNNING` | `PASSED`, `FAILED`, `CANCELLED` | execution reports a terminal outcome |
| `WAITING_APPROVAL` | `PASSED`, `FAILED`, `CANCELLED` | approval, rejection, or cancellation |
| `PASSED` | none | terminal |
| `FAILED` | none | terminal; retry creates a linked new run in Phase 1 |
| `BLOCKED` | none | terminal for that run because a dependency/gate failed |
| `CANCELLED` | none | terminal |
| `SKIPPED` | none | terminal intentional omission |

Rules:

- Only the orchestration application service may change aggregate execution state; runner events are validated facts, not direct database writes.
- Commands and runner events require idempotency keys/event IDs. Duplicate or out-of-order events cannot regress state.
- `WAITING_APPROVAL` is valid only for a manual gate/approval step and its containing gate stage/run aggregation.
- Gate rejection maps to `FAILED`; dependent stages become `BLOCKED`. The decision is separately recorded as `REJECTED` on `Approval`, not added to the execution-status enum.
- Phase-1 retry creates a new `PipelineRun` with `retried_from_run_id` and the same commit/config/template snapshot unless the user explicitly starts a new run. Historical terminal records never reopen.

Aggregate derivation precedence is deterministic: active cancellation -> `CANCELLED`; required failure -> `FAILED`; waiting gate -> `WAITING_APPROVAL`; active child -> `RUNNING`; queued child -> `QUEUED`; dependency failure -> `BLOCKED`; all applicable required children passed and optional children passed/skipped -> `PASSED`; otherwise `PENDING`.

## 8. Failure, blocking, and cancellation behavior

| Situation | Required behavior |
|---|---|
| Step command exits unsuccessfully | attempt and Step Run `FAILED`; Stage Run `FAILED`; not-yet-started sibling steps become `SKIPPED` if no longer required; downstream stages become `BLOCKED` |
| Security/quality gate fails | gate `FAILED`; no DEV deployment; all delivery stages `BLOCKED` |
| Deployment/health verification fails | environment stage `FAILED`; later environments `BLOCKED`; record rollback eligibility, but do not silently claim success |
| Approval rejected | Approval=`REJECTED`, gate execution=`FAILED`, later environments=`BLOCKED` |
| User cancels | persist cancellation request, signal queue/runner, terminate active attempt, mark active/queued/pending executable work `CANCELLED`; preserve already terminal children |
| Cancellation races with completion | first valid terminal outcome wins according to transaction/event ordering; audit both requests/events |
| Runner lease/heartbeat lost | active attempt `FAILED` with infrastructure failure classification after the approved timeout; remaining dependency chain blocks; user/system may create a linked retry run |
| Optional/conditional step not selected | `SKIPPED`, not `BLOCKED` |
| Upstream requirement not met | `BLOCKED`, never `SKIPPED` |

Provider errors, application/test failures, policy failures, timeouts, cancellations, and platform/infrastructure failures use stable failure categories. API responses expose safe summaries and correlation IDs, while sensitive details remain in protected logs.

## 9. Template resolver architecture

`TemplateCatalogPort` exposes platform-owned, versioned standard templates. `ActionCatalogPort` exposes versioned built-in actions and their input/output/capability schemas. `PipelinePlanResolver` is deterministic and side-effect free.

Inputs: published configuration version and definition mode, canonical validated definition, repository analysis/confirmed overrides, caller authorization context captured at publish time, platform compatibility policy, and catalog versions.

Resolution:

1. Validate supported profile (`python-fastapi` or `node-react`) and definition-mode permission.
2. In standard mode, expand the selected starter template: common SOURCE, VALIDATE, SECURITY, QUALITY_GATE, and PROMOTION actions plus profile BUILD, TEST, and PACKAGE actions.
3. In future advanced mode, parse the platform-stored YAML into the same canonical model; never load pipeline YAML from the application repository.
4. Validate unique stage/step IDs, graph acyclicity, dependencies, variables/references, action/command permissions, parameters, required fields, capabilities, timeouts/resources, secret references, gates, and delivery constraints.
5. Pin every built-in action, standard template, and Docker-template version/digest. Convert each allowed custom command into a typed runner step with no control-plane execution path.
6. Emit a `ResolvedPipelinePlan` containing exact ordered stages/steps, dependencies, action/command specifications, declared inputs/outputs, pinned versions, and plan hash.

The immutable resolved plan is stored with the run and is unaffected by later YAML/configuration edits. Templates/YAML cannot contain provider credentials; steps request named capabilities/secret references that the runner resolves just in time. Adding another language later means registering profile actions/templates, not creating a second engine.

The future built-in action catalog can include stable names such as `git.checkout`, `runtime.setup`, `cache.restore`, `security.sast`, `security.sca`, `security.sbom`, `container.build`, `acr.push`, and `aca.deploy`. Controlled command steps can represent commands such as `pytest`, `ruff check .`, `alembic check`, `npm ci`, `npm test`, and `npm run build`; these examples confer no automatic permission and execute only in the isolated runner after validation and snapshotting.

## 10. Python/FastAPI template responsibilities

As the default starter template, the profile must:

- validate that confirmed Python/FastAPI project signals and working directory are coherent;
- select an approved Python 3.12 environment and approved dependency/lock-file behavior;
- install dependencies using the selected approved tool and isolated cache scope;
- run configured lint/format/type checks without inventing tools absent from the approved profile/configuration;
- run configured unit, integration, API, coverage, and migration checks;
- normalize test/coverage outputs and failure categories;
- identify application start module/command, port, and health endpoint from detection plus approved overrides;
- pass only declared build outputs and metadata to PACKAGE;
- request `python/fastapi.Dockerfile` from the Docker-template resolver and build an OCI image in the runner workspace.

Exact dependency manager, default commands, test tools, port/start-command detection, and allowed standard/advanced command overrides remain approval inputs; the template must not guess them silently. Future advanced YAML may replace or reorder these default stages/steps while using the same validated action/command and runner contracts.

## 11. React/Node template responsibilities

As the default starter template, the profile must:

- validate `package.json`, React signals, working directory, and a supported lock file;
- select the approved Node runtime and package manager deterministically from configuration/lock-file policy;
- perform lock-respecting dependency installation with an isolated cache scope;
- run configured lint, type-check, unit/integration tests, and coverage commands;
- execute the configured production build and validate its output path;
- normalize test/coverage outputs and failure categories;
- pass only the declared production output and metadata to PACKAGE;
- request `node/react.Dockerfile` from the Docker-template resolver and build an OCI image in the runner workspace.

Exact Node version, package-manager policy, scripts, build output, container serving/runtime model, and allowed standard/advanced command overrides require approval before implementation of this profile. Future advanced YAML may replace or reorder these default stages/steps while using the same validated action/command and runner contracts.

## 12. Docker-template resolver architecture

`DockerTemplateCatalogPort.resolve(profile_id, template_version)` supports exactly:

- `python-fastapi -> python/fastapi.Dockerfile`
- `node-react -> node/react.Dockerfile`

The resolver returns immutable template content/reference, version/digest, a typed parameter schema, and required build-context contract. It rejects unknown parameters and paths outside the checked-out working directory.

The runner creates a fresh temporary build context, copies/renders the selected platform template there, supplies only allow-listed parameters and secret mounts, builds, records template digest/build metadata, and deletes the workspace. It never writes or commits the generated Dockerfile to the source repository. User Dockerfiles may be detected for information but are neither required nor selected by default in Phase 1.

## 13. Runner interface

The runner protocol is versioned and transport-neutral:

```text
RunnerJob: job_id, run_id, plan_hash, plan_reference, attempt, lease data
RunnerControl: heartbeat(job_id), poll_cancel(job_id), renew_lease(job_id)
RunnerReporter: emit_event(event), append_redacted_log(segment), complete(result)
RunnerCapabilities: supported protocol/action/template versions and resource profiles
```

Requirements:

- authenticate runner identity and authorize it only for its leased job;
- fetch an immutable plan by reference and verify its hash/signature;
- create one isolated workspace per run; check out the exact commit SHA;
- enforce approved CPU/memory/disk/time/network constraints through the eventual isolation implementation;
- obtain scoped, short-lived credentials only when a step requires them;
- execute only pinned built-in action versions or controlled custom commands already authorized, schema-validated, and frozen in the immutable plan; never accept arbitrary serialized code directly from the queue;
- redact logs before transmission, emit ordered events, heartbeat, observe cancellation, and report exit/failure details;
- clean workspace, processes, mounts, and credentials on every terminal path.

The runner hosting/isolation technology is deliberately unspecified.

## 14. Queue abstraction/interface

`QueuePort` requires these semantics without naming a broker:

```text
publish(job_reference, idempotency_key)
claim(worker_id, capabilities) -> leased job or none
renew(lease_id)
ack(lease_id)
release_or_fail(lease_id, reason)
request_cancel(job_id)
```

The queued payload contains identifiers, immutable hashes, routing/capability labels, and trace context—never secrets, editable YAML, or a mutable full pipeline configuration. Delivery is assumed at-least-once, so claim, start, event ingestion, and completion are idempotent. Lease/heartbeat, dead-letter/poison-job handling, ordering scope, delay/retry limits, and backpressure are required interface behaviors; their exact values and technology remain unapproved.

Run creation and queue publication must avoid the database/queue dual-write gap through a durable dispatch-intent/outbox boundary, independent of the selected broker.

## 15. Log/event model

Structured events and raw logs are separate:

```text
RunEvent:
  event_id, run_id, stage_run_id?, step_run_id?, attempt_id?
  source, source_sequence, event_type, status?, occurred_at, ingested_at
  safe structured payload, schema_version, correlation_id

LogSegment:
  stream_id, attempt_id, sequence range, timestamps
  storage reference or bounded content, byte count, checksum, redaction status
```

Events drive validated state transitions; log text never drives state. Ingestion deduplicates by source/event ID and maintains per-attempt sequence. Gaps are visible and recoverable. Runner-side redaction is mandatory before transport, with defense-in-depth validation at ingestion.

REST provides authoritative snapshots and paginated historical events/logs. `LiveEventPort` provides resumable updates from a cursor; the exact SSE/WebSocket/broker-backed implementation is not selected. `LogStorePort` and `ReportStorePort` hide the unapproved storage technology. Retention is configurable policy but cannot be finalized until approved.

## 16. Frontend <-> backend API groups

| API group | High-level capabilities |
|---|---|
| Identity/workspaces | current principal, workspace context, memberships/capabilities |
| Projects | create/list/get/update/archive project |
| Repositories | connect/list/get/validate/analyze repository and select branch/commit policy |
| Pipelines | create/get/update draft, select standard template or future authorized YAML mode, validate/publish/list versions, inspect validation errors/resolved snapshot, configure triggers |
| Runs | start/list/get/cancel/retry; return backend-derived summaries/counters |
| Stages/steps | ordered detail, attempts, normalized result/evidence links |
| Events/logs | snapshot, cursor-based events, paginated/streamed redacted logs |
| Artifacts | artifact metadata, digest, commit, evidence/provenance references |
| Environments | environment order, target metadata, policy and readiness |
| Gates/approvals | pending work, approve/reject with comment and idempotency |
| Promotions/deployments | request/get history/status; rollback command/history |
| Integrations | create/test/disable non-secret GitHub/Azure metadata; manage secret references |
| Audit | authorized searchable audit history |

Mutation commands require authorization, expected version where relevant, and idempotency keys. API schemas expose canonical uppercase execution statuses and never accept frontend-computed status, counters, duration, health, digest, or approval identity.

## 17. GitHub adapter/interface only

No GitHub integration is implemented in this design. `SourceProviderPort`/`GitHubAppPort` must eventually support:

```text
begin_installation(workspace, callback_context)
resolve_installation(installation_id)
list_repositories(installation_id, cursor)
list_branches(repository_id, cursor)
validate_access(repository_id, ref)
resolve_commit(repository_id, ref) -> immutable SHA
issue_checkout_credential(repository_id, job_scope) -> short-lived credential handle
verify_webhook(headers, raw_body)
normalize_webhook(payload) -> delivery/event/repository/ref/SHA metadata
```

Persist installation/repository IDs, permissions summary, selected branch policy, delivery ID, and event metadata—not installation tokens. Future trigger matching supports Push, Pull Request, Manual, Webhook, and Schedule. GitHub App ownership, editions, permissions, event filters, fork/PR rules, and concurrency policy remain approval inputs.

## 18. Azure adapter/interface only

No Azure integration is implemented in this design. Provider-neutral application services depend on four ports:

- `CloudIdentityPort`: obtain short-lived scoped identity for a named operation; concrete Entra/RBAC model unapproved.
- `SecretResolverPort`: resolve a Key Vault reference into runner/deployment scope without returning it to the UI or persisting it in a job.
- `ContainerRegistryPort`: authenticate, push/tag as needed, resolve/verify immutable ACR digest, and inspect metadata.
- `ContainerAppsPort`: inspect target/current revisions, deploy a digest, observe operation/readiness/health, activate the normal-safe revision, and restore a recorded stable revision/digest.

Adapter requests contain typed resource IDs, artifact digest, allowed runtime configuration references, idempotency/correlation IDs, and expected current state. Responses contain provider operation IDs and normalized status/health/revision metadata. Azure SDK objects and error types do not cross the adapter boundary.

## 19. Artifact model

Phase 1's deployable artifact is an OCI container image. Required fields:

- producing run, configuration/plan hash, commit SHA, profile and platform-template version;
- ACR registry/repository and human-readable tag for discovery;
- canonical immutable image digest (required before deployability);
- created timestamp, size/media metadata where available;
- test/security/SBOM/provenance/signature references and quality-gate result;
- lifecycle/retention policy reference, without selecting retention duration.

The digest is immutable and unique within its registry/repository identity. Tags are never used as deployment identity. An artifact becomes promotion-eligible only after PACKAGE passes, the digest is verified/persisted, and QUALITY_GATE passes. Environment configuration is not baked into the artifact.

## 20. Environment/promotion model

Each project has an ordered logical environment set: `DEV`, `QA`, `UAT_PREPROD`, `PROD`. Display text may use “UAT” or “Pre-Prod,” but the canonical type is stable. Each environment points to one Phase-1 ACA deployment target and a policy reference.

Promotion is a control-plane command over an existing artifact:

```text
artifact digest -> eligibility/gate check -> target environment deployment
                -> verification -> record stable deployment -> next gate
```

The standard-template forward path is DEV -> QA -> UAT_PREPROD -> PROD. Future authorized YAML may configure promotion/deployment stages and options, but it cannot bypass Phase-1 invariants: Azure Container Apps is the only target, gates/permissions remain enforced, and promotion cannot change commit, image repository, or digest or invoke BUILD/PACKAGE. Each promotion records source environment/deployment, target, gate evidence, actor/system reason, and idempotency key. DEV automatic/manual behavior and later-environment approval policy remain unapproved.

## 21. Gate/approval model

`Gate` is the immutable evaluation instance for one run/artifact/environment boundary. Its policy snapshot contains automated checks and an optional approval requirement. Automated evidence includes test, coverage, security, compliance, artifact readiness, and deployment-health results without fixing thresholds here.

`Approval` records gate ID, decision (`APPROVED` or `REJECTED`), authenticated actor, effective workspace role/capability, comment, timestamp, and request/idempotency metadata. It never accepts actor identity from the frontend body.

Behavior:

- unmet automated rule -> gate `FAILED`;
- automated rules pass and no human approval -> gate `PASSED`;
- automated rules pass and human decision is required -> `WAITING_APPROVAL`;
- authorized approval -> `PASSED`; rejection -> `FAILED`;
- downstream environment remains `BLOCKED` until gate passes.

Exact thresholds, approver roles/separation of duties, expiration, re-approval, and environment automation matrix must be approved before gate coding beyond the generic model.

## 22. Deployment/rollback model for Azure Container Apps

Only the normal/safe ACA flow is in Phase 1:

1. Validate target and that the artifact digest is promotion-eligible.
2. Record current ACA revision/digest and latest platform-designated stable deployment.
3. Request deployment of the exact ACR digest through `ContainerAppsPort` using allowed runtime/secret references.
4. Record Azure operation and resulting revision identifiers.
5. Observe readiness and run the approved health/smoke verification.
6. Activate/confirm the revision through the eventual approved normal-safe ACA behavior.
7. Mark deployment PASSED and stable only after verification; otherwise mark FAILED and expose rollback eligibility.

Rollback is an explicit, authorized, audited command. It selects a previously recorded stable deployment for the same target, verifies its digest/revision still exists, asks the adapter to restore it, observes health, and records a new rollback/deployment outcome. It never rebuilds an image and never mutates the historical failed deployment.

Automatic rollback, definition of stable/readiness, timeouts, database migration behavior, and traffic activation details remain unapproved. Blue-green and canary are extension points in a future `DeploymentStrategyPort`; they receive no Phase-1 state or traffic model. A/B is deferred.

## 23. Security boundaries

| Boundary | Controls required by design |
|---|---|
| Browser -> API | Entra-authentication adapter later, server-derived tenant/actor, authorization on every resource, validation, CSRF/session controls as selected, rate limits |
| Workspace -> workspace | workspace key on owned records, scoped repositories/queries, non-guessable IDs, cross-tenant denial tests |
| Control plane -> queue | signed/authenticated job reference, no secrets, immutable hash, idempotency, least-privilege publisher identity |
| Queue -> runner | runner authentication/capabilities, job-scoped lease, plan verification, replay protection |
| Runner -> untrusted source | hard isolation, resource/timeout limits, controlled filesystem and egress, protected host/control credentials |
| Runner -> credentials/cloud | just-in-time short-lived scoped credentials, secret references, no credential persistence, cleanup/revocation |
| Runner -> logs/events | redact before transmission, bounded payloads, sequence/idempotency, authenticated ingestion |
| Platform -> GitHub/Azure | provider adapters, least privilege, webhook verification, SSRF-safe endpoints, audit/correlation IDs |
| Artifact -> environment | verified immutable digest, gate authorization, no mutable tag deployment, provenance/evidence linkage |

Custom YAML and commands, variables/references, working directories, URLs, paths, build arguments, environment names, and template parameters are untrusted inputs. Publishing advanced YAML requires an authorized DevOps capability and audit record. Validation must reject duplicate IDs, invalid/missing/cyclic dependencies, unknown actions, malformed command specifications, invalid secret references, and unsafe timeout/resource requests. Commands require policy validation, path confinement, execution without unsafe shell composition, output limits, and runner-only execution. Control-plane, runner/build, deployment, and application runtime identities remain separate.

## 24. Suggested FastAPI project/module structure

This is a boundary map, not an instruction to create files yet:

```text
app/
  main                 # composition root only
  api/                  # HTTP schemas, dependencies, routers, error mapping
    v1/
  core/                 # configuration, IDs/time, shared errors; no business aggregates
  identity/             # tenant context, authorization ports/policies
  projects/
  repositories/
  pipelines/
  templates/
  runs/
  artifacts/
  delivery/             # environments, gates, approvals, promotions, deployments
  integrations/
    github/             # ports now; adapter later
    azure/              # ports now; adapter later
  audit/
  runner_protocol/      # job/event/result contracts
  infrastructure/
    persistence/        # PostgreSQL repositories/unit of work
    queue/              # QueuePort implementation later
    storage/            # LogStorePort/ReportStorePort implementations later
    live_events/        # implementation later
  workers/              # separate process entry/composition, never imported into API execution path
tests/
  unit/ contract/ integration/ security/
```

Within each business module, separate `domain`, `application`, `ports`, and infrastructure/API adapters where useful. Domain code must not import FastAPI, database ORM, queue clients, GitHub/Azure SDKs, or runner implementations. API models are not persistence models; both map to domain/application contracts.

## 25. Exact Phase-1 implementation order

| Order | WHAT to build | WHY it comes first | WHAT depends on it | WHAT remains postponed |
|---|---|---|---|---|
| 0 | Approve the coding blockers listed below; freeze glossary, IDs, status/transition rules, configuration schema v1, and API error/idempotency conventions | Schema and authorization choices are expensive to reverse | Every persisted/API behavior | All implementation |
| 1 | Python 3.12/FastAPI project skeleton and quality/test conventions; module/port boundaries only | Gives one composition point without committing to providers | All code | DB tables, queue/runner, integrations |
| 2 | Pure domain models and unit-tested generic state machine for Project -> Repository -> Pipeline -> Run -> data-driven Stage -> Step, immutable config/resolved-plan versioning, failure/cancel/block/linked-retry rules | Authoritative invariants and non-fixed stage topology must exist before transport/persistence | Persistence, API, orchestrator, runner events, future YAML mode | Infrastructure/provider and YAML-engine implementations |
| 3 | PostgreSQL persistence interfaces, approved mapping/migrations for core aggregates, transaction/unit-of-work and dispatch-intent/outbox records | Durable identity/state is required before commands or jobs | CRUD API, enqueue reliability, audit | PostgreSQL hosting selection/optimization |
| 4 | API contracts for projects, repositories, standard-template pipeline drafts/publishing, version/validation/resolved-snapshot reads, runs/stages/steps, errors, pagination, idempotency, and backend-derived counters | Replaces frontend-local authority and stabilizes a contract extensible to advanced YAML | Frontend integration, future YAML mode, and provider flows | YAML editor/parser, live transport choice, rich UI work |
| 5 | Orchestration application services and runner protocol; event ingestion/idempotency; abstract QueuePort, LogStorePort, ReportStorePort, LiveEventPort | Proves workflows without choosing infrastructure | Queue adapter, runner, live logs | Vendor choices and production scaling |
| 6 | Selected queue implementation and minimal isolated runner implementation after their technologies are approved; controlled built-in demo action only | Validates control/execution separation, leases, cancellation, logs, cleanup | Real CI actions and repository analysis | Broad action catalog/autoscaling |
| 7 | Repository analyzer plus deterministic standard-template and built-in-action catalogs/resolver for only Python/FastAPI and React/Node; generic canonical plan model and configuration confirmation/override validation | Creates reproducible plans and the extension seam required by future advanced YAML | Profile actions, Docker resolver, later YAML parser/validator | Advanced YAML engine/editor, held profiles and arbitrary plugins |
| 8 | Python/FastAPI and React/Node SOURCE/VALIDATE/BUILD/TEST actions using approved runtime/tool defaults; normalized reports | Establishes supported CI functionality | Security/package/gates | Flutter, Java, .NET, Go, Django, Next.js |
| 9 | Approved security actions and generic quality-gate evidence evaluation | Prevents packaging/deployment of disallowed output | Artifact eligibility and delivery | Advanced policy/waiver engine |
| 10 | Docker-template resolver and the two approved platform Docker templates; isolated OCI build metadata | Produces containers without repository Dockerfiles | ACR artifact publication | More templates/user Dockerfile execution |
| 11 | GitHub App adapter and Push/PR webhook handling after ownership/permissions are approved; then Manual/Webhook/Schedule trigger adapters | External triggers require stable idempotent run orchestration | Automated source runs | Other SCM/CI providers |
| 12 | Entra/Key Vault/ACR adapters after identity/RBAC is approved; push once and persist verified digest | Establishes secure immutable artifact | ACA deployment/promotion | Multi-registry/multi-cloud |
| 13 | ACA adapter and DEV normal-safe deploy, health/history, explicit rollback after deployment semantics are approved | Proves the sole Phase-1 target before multi-environment complexity | Later promotions | Blue-green, canary, A/B |
| 14 | QA/UAT_PREPROD/PROD gates, approvals and same-digest promotion after approval matrix is approved | Completes build-once delivery with audit | End-to-end acceptance | Alternate strategies/targets |
| 15 | Production hardening: approved retention/cleanup, observability, quotas, backup/restore, failure drills, threat/security tests | Makes the validated path operable and supportable | Production release | Advanced DevOps YAML engine/editor, advanced marketplace, multi-cloud, deferred profiles |

### Decisions that block coding

The first pure project setup could begin after a repository/package/tooling convention is accepted, but domain and persistence coding should not proceed until these are confirmed:

1. Tenant identity baseline: Entra-only versus temporary local authentication, workspace identity source, minimum role/capability set, and whether Phase 1 requires organization/workspace entities from day one.
2. Standard-template defaults: supported Python and Node versions/tooling, package-manager/lock-file rules, default build/test commands, React container serving model, monorepo scope, and allowed standard-mode overrides.
3. Minimum security/gate policy: required scanners/evidence and which threshold fields must exist in schema v1. Exact numeric thresholds may remain configuration.
4. Environment gate baseline: whether DEV is automatic after CI and which of QA/UAT_PREPROD/PROD require human approval; minimum approver capability/separation required in schema v1.

Queue/broker, runner hosting/isolation, PostgreSQL hosting, object/log storage, detailed Entra/RBAC, production approval matrix, blue-green/canary behavior, Flutter target, retention durations, and the detailed Advanced DevOps YAML permission/controlled-command policy remain explicitly undecided. They block their respective adapters, production milestones, or future YAML engine—not the initial pure domain/state-machine work, provided interfaces remain as defined above.

### Recommended first coding task after approval

Create the Python 3.12/FastAPI project skeleton and implement the provider-free domain package with unit tests for:

- canonical execution status and allowed transitions;
- Project -> Repository -> Pipeline identities, immutable `PipelineConfigVersion`, definition mode, and immutable resolved-plan snapshot references;
- PipelineRun -> data-driven StageRun -> StepRun aggregation, arbitrary validated stage IDs/order/dependencies, and derived counters/status;
- failure, blocking, cancellation, gate waiting/rejection, and linked-run retry behavior.

Do not add database, queue, runner, GitHub, Azure, YAML parser/editor/engine, or Docker-template implementations in that first task.
