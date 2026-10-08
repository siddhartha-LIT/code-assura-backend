# Local SDLC Pipeline Implementation

## Code change

`POST /api/v1/pipelines/{pipeline_id}/local-runs` is the manual entry point. It loads the repository and Python component configuration, resolves the branch to an exact commit SHA, reads commit metadata, selects `app/templates/python-pipeline.yaml`, publishes an immutable resolved definition, creates one `PipelineRun`, and schedules the existing execution engine. It does not request `pipeline.yaml` from the application repository.

The backend-owned Python template resolves the configured runtime and contains `SOURCE`, `VALIDATE`, `BUILD`, `TEST`, `SECURITY`, `PACKAGE`, and `DEV`. Pipeline identity remains in the Pipeline database record.

The action registry contains `source.checkout@1`, `container.build@1`, `registry.publish@1`, and `azure.container-app.deploy@1`. Checkout fetches the recorded exact SHA with an ephemeral askpass helper, checks out detached `FETCH_HEAD`, and verifies `HEAD`. It contains no workload-specific logic.

Each run uses one directory below `PIPELINE_WORKSPACE_ROOT`. Every ordinary step is Docker `image + argv` with that directory mounted at `/workspace`; argv is passed directly and shell evaluation is rejected. Shell-free file conditions select `requirements.txt`, `pyproject.toml`, `setup.py`, or the no-manifest policy. The shared `.sdlc/venv` is reused by BUILD, TEST, and Python security steps. Reports are written below `/workspace/.sdlc`.

Component configuration owns `dockerfile_directory`, which defaults to `.` and is always repository-relative. `.` resolves to `/workspace/Dockerfile`; for example, `backend` resolves to `/workspace/backend/Dockerfile`, and nested values such as `services/orders` are supported. Absolute paths, Windows drive paths, backslashes, and `..` traversal are rejected before configuration is persisted. The resolved validation command and immutable pipeline definition contain the configured location; the filename remains `Dockerfile`.

`container.build@1` validates the configured directory again and builds with that directory as its context and its `Dockerfile` as `--file`. The Docker CLI process runs in the backend container, so build context and Dockerfile arguments use the backend-visible `PIPELINE_WORKSPACE_ROOT/<run-id>` path (normally `/app/.pipeline-workspaces/<run-id>`). They never use `/var/lib/docker/volumes/...`. Docker-run steps remain separate: their bind-mount source is resolved to the Docker-daemon-visible volume mountpoint and mounted at `/workspace`. The build action generates no Dockerfile. Its tag includes source SHA and run id and is persisted as `image_reference`.

PACKAGE runs build, Trivy scan of `${outputs.image_reference}`, metadata, ACR publish, then digest capture. The configured quality and scanner steps retain their real FAILED status, output, and exit code but are non-blocking through `continue_on_error`; infrastructure steps remain strict. `registry.publish@1` uses the current Azure CLI identity, pushes the existing image, and persists the registry `sha256` reference as `image_digest`. DEV consumes only that digest.

DEV uses `azure.container-app.deploy@1` for precheck, update, revision lookup, running-state validation, and the optional health URL. Required DEV settings are `ACR_LOGIN_SERVER`, `ACR_REPOSITORY`, `AZURE_RESOURCE_GROUP`, `AZURE_CONTAINER_APP_NAME`, and optionally `APPLICATION_HEALTH_URL`. Credentials are not accepted in pipeline YAML or logged.

GitHub push and pull-request deliveries enter through `POST /api/v1/webhooks/github/{pipeline_id}`. The handler verifies `X-Hub-Signature-256` with constant-time comparison, atomically persists the delivery/event dedupe key, matches repository and target branch, returns HTTP 202, and schedules the same preparation/execution path as manual runs. Webhook is delivery, not a fourth UI trigger.

Run persistence includes repository id, exact SHA, branch, trigger type, initiator, commit author/message/timestamp, PR number, step stdout/stderr/exit code/timestamps, and runtime outputs. The frontend polls real runs, renders resolved backend groups/stages/steps, and starts manual runs only through `/local-runs`. The old Build-only definition is not used.

Scanner stdout and stderr remain normal execution logs. Complete JSON/XML reports are discovered separately from an explicit allowlist under `.sdlc`: JUnit, coverage, Gitleaks, Semgrep, Bandit, pip-audit, Trivy repository, and Trivy image reports. Discovery does not depend on a successful scanner status, so reports from failed non-blocking steps remain available. `GET /api/v1/runs/{run_id}/artifacts` returns metadata; the artifact-id-only `/content` and `/download` endpoints provide report viewing and download. Paths are never accepted from clients, resolved paths must remain inside the run workspace, and report bodies are not stored in PostgreSQL.

## Test / verify

Tests cover YAML safety/interpolation, group execution, separate Docker build/run path handling, root and nested Dockerfile directories, traversal rejection, configured Dockerfile validation, final group and PACKAGE ordering, generic checkout, report discovery after scanner failure, safe report view/download, and backend template selection without application `pipeline.yaml`.

```text
Backend:  pytest -q
Frontend: npx tsc -b
Frontend: npx vite build --configLoader native
```

## Document

This is the DEV-only path. No QA, UAT, or PROD behavior is configured. ACR and Azure Container Apps require an existing authorized Azure identity plus the DEV settings above; missing configuration or permissions fails the real step and blocks downstream deployment.
