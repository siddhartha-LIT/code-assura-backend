# Backend requirements and current coverage

Reviewed against source on 2 December 2026. This replaces the early frontend wireframe review as the current developer requirements map. A requirement marked present in source still needs runtime verification before being claimed operational.

| Requirement area | Current source entry point | Verification boundary |
| --- | --- | --- |
| Projects, repositories, pipelines, immutable runs | `app/api/v1/projects.py`, `repositories.py`, `pipelines.py`, `runs.py` | Use a tenant-scoped E2E run with exact SHA and resolved definition |
| GitHub webhook and credential protection | `app/api/v1/webhooks.py`, `app/core/security.py` | Validate signature, replay, tenant binding and secret redaction |
| Durable execution and logs | `app/services/execution_queue_service.py`, `app/services/pipeline_run_service.py` | Verify worker claim/retry/cancel, cursor logs and persistence |
| Auth, tenancy and access | `app/auth/`, `app/api/v1/identity.py`, `access.py` | Verify provider, DB head, permissions and CSRF in target environment |
| Release and environment delivery | `app/api/v1/project_delivery.py`, `app/services/project_delivery_service.py` | Verify bindings, gates, digest, ACA revision and health per environment |
| Governance and audit | `app/api/v1/governance.py`, `app/services/governance_service.py` | Verify tenant-scoped policy evaluation, ledger and frontend workflow |
| Azure integration | `app/api/v1/azure.py`, `app/services/runners/azure.py` | Verify approved identity, exact resources and isolated runner separately |

The source includes Python and React backend-owned templates and Azure Container Apps deployment contracts. CodeAssura DEV backend/frontend applications are present in Azure, but the queried resource group has no CodeAssura runner Job. A DEV application deployment is not proof of an end-to-end pipeline or production release. See [current status](../CURRENT_STATUS.md).
