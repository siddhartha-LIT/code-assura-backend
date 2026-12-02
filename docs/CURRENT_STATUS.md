# Current backend and Azure DEV status

Reviewed on 2 December 2026 against the `feature/pipeline-concurrency-safety`
source branch and read-only Azure CLI output. This page describes observed
source and infrastructure state; it does not certify production readiness or
prove that the live images were built from this branch.

## Source implementation

- FastAPI serves versioned APIs for projects, pipelines, runs, releases, delivery, governance, identity, scoped access, monitoring, and integrations. `app/api/v1/router.py` is the route inventory.
- PostgreSQL uses the `oltp`, `scm`, `identity`, and `integrations` schemas under one Alembic history. `python -m alembic.config heads` reported `b8f3c6d1a724` in the project Conda environment on this review date. Confirm the expected head before any migration; do not use a revision copied from a historical handoff.
- OIDC browser authentication, PostgreSQL sessions, organization invitations and selection, IAM APIs, scoped access, and optional demo credentials exist in source. `AUTH_ENABLED`, `AUTH_THROTTLE_ENABLED`, and `DEMO_AUTH_ENABLED` default to `false` in `.env.example`. Source presence does not establish the live Azure setting or applied database revision.
- New manual and webhook pipeline runs enqueue execution jobs. Worker provider selection is explicit through `EXECUTION_RUNNER_PROVIDER`; the example default is `DISABLED`. A separate `LOCAL_DOCKER` worker and an Azure runner adapter exist. Do not infer live worker readiness from the API deployment.
- Backend-owned Python and React pipeline templates exist. Project delivery code has approval, QA evidence, rollback, and promotion paths. Exact environment availability depends on configuration, binding, approvals, and runtime verification.

## Azure DEV deployment observed

Read-only Azure CLI queries on 2 December 2026 used subscription `subscription-LohiyaAI-Azure` (`870f8134-85c4-4dd8-b598-9882b99bf6e8`). In resource group `rg-lohiya-dev-codeassurasec`:

| Container App | Latest ready revision | Provisioning | Traffic | Image |
| --- | --- | --- | ---: | --- |
| `ca-codeassura-backend-dev` | `ca-codeassura-backend-dev--0000011` | Succeeded | 100% latest | `acrcodeassuradev6609.azurecr.io/codeassura/backend@sha256:ee0528a15b7ac522e71f7666bf7e1172d3a6dae9f4a815dddfdafc6f28804397` |
| `ca-codeassura-frontend-dev` | `ca-codeassura-frontend-dev--0000004` | Succeeded | 100% latest | `acrcodeassuradev6609.azurecr.io/codeassura/frontend@sha256:a36b7b83989824bf9678000e53869f24d692c500ca9aefa09529347dbb326fb5` |

This verifies deployed, active, healthy revisions configured for 100% of traffic
in Azure DEV. The revision inventory reported **ScaledToZero with zero replicas**
for both apps at inspection time; a request would need to start a replica. The
backend ingress is internal; the frontend has an external FQDN. These queries
did not perform an HTTP health check or verify authentication settings, database
migration state, worker status, production deployment, or a Git commit-to-image
mapping. The latest source commit may be newer than these images. The same
resource group has a `cj-codeassura-migration-dev` Container Apps Job, but
its existence does not establish the current database revision. The queried
resource group had no CodeAssura pipeline runner Job.

## Documentation use

All Markdown guides in this repository have been reconciled to the source and
the Azure observations above for developer sharing. Start with
[README](../README.md), [architecture](architecture.md),
[local setup](DEVELOPER_LOCAL_RUNBOOK.md),
[frontend API integration](FRONTEND_API_INTEGRATION.md),
[pipeline implementation](LOCAL_PIPELINE_IMPLEMENTATION.md),
[auth rollout](PHASE5_AUTH_ROLLOUT_READINESS.md),
[CD environment status](CD_ENVIRONMENT_AUDIT.md), and
[production handover](SDLC_AI_PRODUCTION_HANDOVER.md). The original dated
audits and design proposals remain available in Git history; the current
working-tree files state what source and Azure evidence establish today.
