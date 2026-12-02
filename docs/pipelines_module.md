# Pipelines module

Reviewed 2 December 2026. This module covers projects, components, immutable pipeline configurations, resolved definitions, runs, stage/step execution and logs. The source of truth is PostgreSQL `oltp`; the API is protected by an authenticated organization principal and resource permissions.

| Area | Main source |
| --- | --- |
| Projects and pipelines | `app/api/v1/projects.py`, `app/api/v1/pipelines.py` |
| Components and profile configuration | `app/api/v1/ci_pipeline.py` |
| Runs, retries and cursor logs | `app/api/v1/runs.py`, `app/services/pipeline_run_service.py` |
| Durable queue and worker | `app/services/execution_queue_service.py`, `scripts/run_execution_worker.py` |
| Backend-owned templates | `app/templates/python-pipeline.yaml`, `app/templates/react-pipeline.yaml` |
| Project release/delivery | `app/api/v1/project_delivery.py`, `app/services/project_delivery_service.py` |

`POST /api/v1/pipelines/{pipeline_id}/local-runs` creates an executable run after capability and eligibility checks, then enqueues a durable job. Existing runs keep their resolved definition. Poll `/api/v1/runs/{run_id}` and cursor logs; do not hard-code stage counts or synthesize a Build-only placeholder. The default example worker provider is disabled, so execution needs explicit worker setup.

Use [pipeline implementation](LOCAL_PIPELINE_IMPLEMENTATION.md), [stage extension guide](ADDING_PIPELINE_STAGES.md), and [frontend API integration](FRONTEND_API_INTEGRATION.md). The CodeAssura Azure DEV app deployment does not verify a pipeline run or worker; see [current status](CURRENT_STATUS.md).
