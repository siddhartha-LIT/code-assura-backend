# Local SDLC Pipeline Implementation

## Code change

`POST /api/v1/pipelines/{pipeline_id}/local-runs` is the manual entry point. It loads the repository and Python component configuration, resolves the branch to an exact commit SHA, reads commit metadata, selects `app/templates/python-pipeline.yaml`, publishes an immutable resolved definition, creates one `PipelineRun`, and schedules the existing execution engine. It does not request `pipeline.yaml` from the application repository.

The backend-owned Python template resolves the configured runtime and contains `SOURCE`, `VALIDATE`, `BUILD`, `TEST`, `SECURITY`, `PACKAGE`, and `DEV`. Pipeline identity remains in the Pipeline database record.

The action registry contains `source.checkout@1`, `container.build@1`, `registry.publish@1`, and `azure.container-app.deploy@1`. Checkout fetches the recorded exact SHA with an ephemeral askpass helper, checks out detached `FETCH_HEAD`, and verifies `HEAD`. It contains no workload-specific logic.

Each run uses one directory below `PIPELINE_WORKSPACE_ROOT`. Every ordinary step is Docker `image + argv` with that directory mounted at `/workspace`; argv is passed directly and shell evaluation is rejected. Shell-free file conditions select `requirements.txt`, `pyproject.toml`, `setup.py`, or the no-manifest policy. The shared `.sdlc/venv` is reused by BUILD, TEST, and Python security steps. Reports are written below `/workspace/.sdlc`.

`container.build@1` requires `/workspace/Dockerfile` and builds with that exact file and `/workspace` context. It generates no Dockerfile. Its tag includes source SHA and run id and is persisted as `image_reference`.

PACKAGE runs build, Trivy scan of `${outputs.image_reference}`, metadata, ACR publish, then digest capture. Trivy exits nonzero for HIGH/CRITICAL findings, so normal failure propagation blocks publish and DEV. `registry.publish@1` uses the current Azure CLI identity, pushes the existing image, and persists the registry `sha256` reference as `image_digest`. DEV consumes only that digest.

DEV uses `azure.container-app.deploy@1` for precheck, update, revision lookup, running-state validation, and the optional health URL. Required DEV settings are `ACR_LOGIN_SERVER`, `ACR_REPOSITORY`, `AZURE_RESOURCE_GROUP`, `AZURE_CONTAINER_APP_NAME`, and optionally `APPLICATION_HEALTH_URL`. Credentials are not accepted in pipeline YAML or logged.

GitHub push and pull-request deliveries enter through `POST /api/v1/webhooks/github/{pipeline_id}`. The handler verifies `X-Hub-Signature-256` with constant-time comparison, atomically persists the delivery/event dedupe key, matches repository and target branch, returns HTTP 202, and schedules the same preparation/execution path as manual runs. Webhook is delivery, not a fourth UI trigger.

Run persistence includes repository id, exact SHA, branch, trigger type, initiator, commit author/message/timestamp, PR number, step stdout/stderr/exit code/timestamps, and runtime outputs. The frontend polls real runs, renders resolved backend groups/stages/steps, and starts manual runs only through `/local-runs`. The old Build-only definition is not used.

## Test / verify

Tests cover YAML safety/interpolation, group execution, Docker workspace mounting, final group and PACKAGE ordering, application Dockerfile inputs, generic checkout, and backend template selection without application `pipeline.yaml`.

```text
Backend:  pytest -q
Frontend: npx tsc -b
Frontend: npx vite build --configLoader native
```

In the 2026-10-07 workspace, frontend typecheck and Vite build pass. Python bytecode compilation passes. Backend pytest could not run because the host has Python 3.14 without dependencies, package installation cannot reach the configured index, and Docker Engine access is denied. Real Docker/ACR/ACA E2E is not claimed.

## Document

This is the DEV-only path. No QA, UAT, or PROD behavior is configured. ACR and Azure Container Apps require an existing authorized Azure identity plus the DEV settings above; missing configuration or permissions fails the real step and blocks downstream deployment.
