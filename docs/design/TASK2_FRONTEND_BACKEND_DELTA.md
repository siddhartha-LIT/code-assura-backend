# Task 2 Frontend/Backend Delta and Implementation Plan

> **Historical implementation plan.** Git revisions, UI gaps, and decisions
> below belong to the Task 2 baseline. See
> [current status](../CURRENT_STATUS.md) for later backend and Azure DEV facts.

## Review baseline

- Frontend `dev` was clean and fast-forwarded from `f3d8b8e3dbd2e7dc53416c46ee534d0030c034f1` to `6aa3cc114d163ca05b8f49e8f46977b93cb77d23` (`Implement CD configuration workflow`).
- The update changes six UI files. The material change is a seven-step CD configuration wireframe in `src/pages/DevOps/PipelineConfiguration/PipelineConfiguration.tsx`.
- The frontend still has no API client/service layer. Projects use `localStorage`; pipelines, runs, counters, logs, statuses, dates, health, and deployment data remain hard-coded.
- Task 1 baseline: 31 tests pass. The domain is immutable, provider-independent, and supports arbitrary validated stage/step graphs.

## Delta classification

| Class | Frontend area | Task 2 disposition |
|---|---|---|
| A - Task-1 domain | Project -> Repository -> Pipeline hierarchy; immutable config/resolved definition; Run -> Stage -> Step; canonical statuses; arbitrary names/dependencies | Reuse without replacing domain objects with API models. |
| B - Task-2 API/application | Project, repository, pipeline, configuration-version, resolved-definition, and run list/detail contracts; manual run record creation; pagination; consistent errors; derived counters | Implement now with thin routes, Pydantic schemas, services, ports, and an explicitly non-production in-memory adapter. |
| C - Future task | GitHub authorization/validation, all automatic triggers, credentials/secrets, repository analysis, log streaming/storage, build execution, integrations, deployment history, Azure resources, approvals, promotion, rollback | Exclude from Task 2. The current UI remains a wireframe for these areas. |
| D - Frontend inconsistency | CI says Kubernetes; CD offers AKS/Kubernetes and AWS/GCP; A/B is selectable; registry contains ingress/port/replica/traffic fields; PAT/password and Jenkins wording remain; UI statuses omit most canonical states | Do not shape backend architecture around these values. Phase 1 remains Azure Container Apps only; A/B is deferred. |
| E - Decision required later | Meaning of pipeline health, typed standard-template payload, trigger filters, workspace/auth boundary, approval matrix, log transport/storage, deployment/scaling semantics | Record as unresolved, but none blocks provider-neutral Task-2 contracts. |

## Current frontend contract observations

- Routes: project list/create/detail, add/create pipeline, shared CI/CD configure route, and pipeline-run detail. Integrations and Build History are navigation labels, not routes.
- Project creation collects `name` and `description`.
- Pipeline creation collects a name and description, but does not persist them.
- Repository setup presents GitHub, repository URL, credential selection, and simulated validation. Secrets must not enter the generic repository response contract.
- CI presents Python/FastAPI, OCI container, PostgreSQL/Alembic, five trigger types (Push, Pull Request, Webhook, Manual, Schedule), and an outdated Kubernetes delivery target.
- Pipeline cards expect branch, repository, environment, health, last deployment, and status. Only repository/branch/latest run status fit Task 2; health and deployment fields remain future.
- Run detail expects commit, branch, trigger actor, status, duration, ordered stages/steps, counters, and logs. Task 2 supplies immutable references, metadata when provided, canonical status, topology, and derived counters. Duration/events/logs remain future.
- The new CD wizard contains Azure connection/runtime/environment/promotion concepts, but also unapproved multi-cloud/AKS/Kubernetes, blue-green/canary/A-B, and misplaced registry runtime controls. No CD endpoint is added in Task 2.

## Task-2 implementation plan

### Files to create

```text
src/app/application/
  container.py
  errors.py
  ports.py
  services.py
src/app/adapters/memory/
  repositories.py
src/app/api/
  dependencies.py
  errors.py
  schemas/{common,projects,repositories,pipelines,runs}.py
  v1/{router,projects,repositories,pipelines,runs}.py
tests/unit/application/
tests/unit/api/
tests/contract/
```

`__init__.py` files are added where packages require them. Existing domain files receive only additive metadata needed by the current contract: repository URL, pipeline description, and run source/trigger timestamps. `main.py` and `api/router.py` become composition/router entry points.

### Endpoint groups

- `POST/GET /api/v1/projects`; `GET /api/v1/projects/{project_id}`
- `POST/GET /api/v1/projects/{project_id}/repositories`; `GET /api/v1/repositories/{repository_id}`
- `POST/GET /api/v1/repositories/{repository_id}/pipelines`; `GET /api/v1/pipelines/{pipeline_id}`
- `POST/GET /api/v1/pipelines/{pipeline_id}/config-versions`; `GET /api/v1/pipeline-config-versions/{config_version_id}`
- `GET /api/v1/pipeline-config-versions/{config_version_id}/resolved-definition`
- `POST/GET /api/v1/pipelines/{pipeline_id}/runs`; `GET /api/v1/runs/{run_id}`
- `GET /api/v1/runs/{run_id}/stages`; stage detail and step detail reads

All growing lists use `{items, offset, limit, total}`. API schemas are distinct from domain objects. Configuration publication stores canonical JSON and a server-calculated content hash; Advanced DevOps YAML is rejected as unsupported until its approved engine exists. Resolved definitions are readable through HTTP and registerable through an internal application use case, not accepted as frontend-authored topology.

### Services and ports

- Project, repository-connection, pipeline, configuration-version/resolved-definition, and pipeline-run services.
- Matching repository protocols with add/get/list operations and immutable replacement where current configuration changes.
- The development adapter is labeled in-memory and is injected at the composition root. It is not represented as production persistence.
- Run creation resolves one exact immutable configuration and definition, builds matching StageRun/StepRun records, and records optional commit/branch/trigger metadata. It does not enqueue or execute anything.

### Errors and tests

- Stable error envelope for request validation, not found, conflict, domain validation/topology, illegal transition, and unsupported operation.
- Tests cover schema validation, CRUD/list/detail contracts, pagination, services, not-found/conflict handling, error mapping, arbitrary graphs/names, immutable references, and run/stage/step counters derived from execution state.
- The complete Task-1 and Task-2 suite will run in `sdlc-backend-py312`.

## Explicit exclusions

No PostgreSQL/ORM/migrations, queue, runner, customer commands, YAML engine, GitHub implementation/webhooks, Azure SDK/ACR/ACA/Key Vault, authentication/RBAC, scanners, Docker builds/templates, deployments, promotions, or frontend changes are part of this task.
