# Backend design as implemented

Reviewed 2 December 2026. This file retains its original Phase 1 name for links, but describes the current source architecture. The initial design proposal remains in Git history.

FastAPI owns the control plane. PostgreSQL schemas `oltp`, `scm`, `identity`, and `integrations` share one Alembic history. Service/domain layers enforce project, tenant, pipeline, release and governance rules; `app/core/container.py` wires persistence adapters. The route inventory is `app/api/v1/router.py`.

A new pipeline run captures an exact source commit and immutable backend-owned definition, then enters the durable execution queue. An explicit worker provider (`DISABLED`, `LOCAL_DOCKER`, or `AZURE`) claims the job; no provider is silently selected. Python and React templates live in `app/templates/`. Docker command execution and registered actions are subject to runner capabilities and security controls. Results, logs and evidence are persisted.

OIDC sessions, organization membership, scoped access and CSRF checks protect browser APIs. Project delivery connects release bundles, digest-pinned images, environment bindings, approvals, QA evidence, promotion, rollback and Azure Container Apps adapters. Governance policies and release-bundle processing exist; the delivery hook uses SHADOW mode in source.

CodeAssura backend/frontend Azure DEV Container Apps are deployed, active and healthy, scaled to zero at the 2 December 2026 inspection. This does not prove this branch is the deployed image, that a pipeline worker is active, or that QA/UAT/PROD delivery is configured. See [current status](../CURRENT_STATUS.md) and [architecture](../architecture.md).

For a new capability, change the domain/service contract, route/schema, migration if needed, permission check, focused tests, documentation, and deployment gate together. Use [pipeline extension guide](../ADDING_PIPELINE_STAGES.md) for stage/action changes. Keep secrets out of templates and never treat an application repository's YAML as trusted executable platform configuration.
