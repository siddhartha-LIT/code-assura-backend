# CD environment and delivery status

Reviewed against backend source and Azure CLI on 2 December 2026. This is a current source/deployment assessment; it replaces the October gap matrix. Frontend behavior and end-to-end deployments to QA, UAT, or PROD were not reverified.

## Backend delivery path

`app/api/v1/project_delivery.py` exposes project release bundles, CD configurations, deployments, approvals, QA evidence, retry/cancel, and rollback routes. `app/services/project_delivery_service.py` validates immutable bundle/digest identity, configuration and environment bindings, approval and QA evidence gates, and promotion ancestry. `app/services/project_deployment_executor.py` executes the configured Azure target. `PROJECT_DEPLOYMENT_EXECUTION_ENABLED=false` is the example default; exact resource allowlists and Azure identity are required for writes.

The backend-owned Python/React pipeline templates provide CI and DEV paths. A successful source-level capability does not mean a target environment is configured or enabled. The exact run and project delivery outcome must be checked through persisted API records and Azure revision/health evidence.

| Environment | Source capability | Deployment evidence in this review |
| --- | --- | --- |
| DEV | Automatic handoff and project deployment code, with resource binding and readiness gates | CodeAssura backend/frontend application Container Apps are deployed in DEV; this is **not** evidence of a fresh project deployment or pipeline run |
| QA | Project delivery configuration, evidence, approval and promotion code | No CodeAssura QA delivery run verified |
| UAT | Project delivery configuration, approval and promotion code | No CodeAssura UAT delivery run verified |
| PROD | Project delivery configuration, approval and promotion code | No CodeAssura production run verified |

## Azure DEV observation

The `rg-lohiya-dev-codeassurasec` resource group contains active, healthy CodeAssura backend and frontend Container App revisions and a `cj-codeassura-migration-dev` Job. Both app revisions were scaled to zero when inspected. The migration Job's existence does not establish the database's current Alembic revision. See [current status](CURRENT_STATUS.md) for revision names and image digests.

## Validation before sharing a deployment claim

1. Match the deployed image digest to a reviewed source commit and record the database revision.
2. Verify the target resource binding, approved identity, secret delivery, and execution flags without printing secret values.
3. Run a representative pipeline and inspect its exact source SHA, immutable image digest, gates, logs, and release bundle.
4. Execute a target-environment deployment and verify the resulting ACA revision, image digest, health, approval/evidence chain, rollback record, and persisted status.
5. Repeat for each environment that is claimed as operational. Do not use the DEV application deployment as evidence for QA/UAT/PROD promotion.
