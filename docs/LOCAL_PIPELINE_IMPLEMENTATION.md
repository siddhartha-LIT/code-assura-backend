# Local SDLC Pipeline Implementation

> **Implementation history.** This explains the original local flow. Current
> manual and webhook runs enqueue durable execution jobs; the selected worker
> provider executes them. Some "current E2E" settings and frontend polling
> descriptions below reflect the earlier validation period. See
> [current status](CURRENT_STATUS.md) and `app/api/v1/runs.py`.

## Code change

`POST /api/v1/pipelines/{pipeline_id}/local-runs` is the manual entry point. It loads the repository and component configuration, resolves the branch to an exact commit SHA, reads commit metadata, selects a backend-owned pipeline template, publishes an immutable resolved definition, creates one `PipelineRun`, and enqueues a durable execution job. It does not request `pipeline.yaml` from the application repository.

The backend-owned Python template resolves the configured runtime and contains `SOURCE`, `VALIDATE`, `BUILD`, `TEST`, `SECURITY`, `PACKAGE`, and `DEV`. Pipeline identity remains in the Pipeline database record.

The action registry contains `source.checkout@1`, `container.build@1`, `registry.publish@1`, and `azure.container-app.deploy@1`. Checkout fetches the recorded exact SHA with an ephemeral askpass helper, checks out detached `FETCH_HEAD`, and verifies `HEAD`. It contains no workload-specific logic.

Each run uses one directory below `PIPELINE_WORKSPACE_ROOT`. Every ordinary step is Docker `image + argv` with that directory mounted at `/workspace`; argv is passed directly and shell evaluation is rejected. Shell-free file conditions select `requirements.txt`, `pyproject.toml`, `setup.py`, or the no-manifest policy. The shared `.sdlc/venv` is reused by BUILD, TEST, and Python security steps. Reports are written below `/workspace/.sdlc`.

Component configuration owns `dockerfile_directory`, which defaults to `.` and is always repository-relative. `.` resolves to `/workspace/Dockerfile`; for example, `backend` resolves to `/workspace/backend/Dockerfile`, and nested values such as `services/orders` are supported. Absolute paths, Windows drive paths, backslashes, and `..` traversal are rejected before configuration is persisted. The resolved validation command and immutable pipeline definition contain the configured location; the filename remains `Dockerfile`.

`container.build@1` validates the configured directory again and builds with that directory as its context and its `Dockerfile` as `--file`. The Docker CLI process runs in the backend container, so build context and Dockerfile arguments use the backend-visible `PIPELINE_WORKSPACE_ROOT/<run-id>` path (normally `/app/.pipeline-workspaces/<run-id>`). They never use `/var/lib/docker/volumes/...`. Docker-run steps remain separate: their bind-mount source is resolved to the Docker-daemon-visible volume mountpoint and mounted at `/workspace`. The build action generates no Dockerfile. Its immutable build identity contains the source SHA plus the full run UUID and is persisted as both `image_ref` and the compatibility key `image_reference`.

CI flows through `SOURCE -> VALIDATE -> BUILD -> TEST -> SECURITY -> PACKAGE`. PACKAGE runs image build, Trivy image scan, image metadata, ACR publish, then immutable digest capture. Image build remains explicitly strict (`continue_on_error: false`) because no downstream image operation is valid without a local image. Trivy remains non-blocking. For current E2E validation, ACR publish and digest capture each independently set `continue_on_error: true`. `registry.publish@1` still uses the current Azure CLI identity, pushes the existing image, and produces a real registry `sha256` reference only on success; no digest is fabricated.

`continue_on_error` is a real step-level boolean. `true` executes normally and preserves the actual FAILED status, stdout, stderr, and exit code while allowing dependent execution to continue. The containing Stage, Group, and final Pipeline Run also aggregate to FAILED; execution eligibility is evaluated separately from result status. `false` is strict: a failure remains FAILED and blocks dependent execution, whose unexecuted work becomes BLOCKED rather than FAILED. Omitting the property defaults to `false`; strings such as `"true"` are rejected. Tolerated failures are never painted green or converted to PASSED.

Continuous Delivery currently consists of `DEV -> precheck -> deploy -> revision verification -> status validation -> health check`. DEV uses `azure.container-app.deploy@1` for each real operation. For current E2E validation, every DEV step independently sets `continue_on_error: true`: `precheck_dev_deployment`, `deploy_immutable_image`, `verify_revision`, `validate_deployment_status`, and `application_health_check`. A failed step therefore remains visibly FAILED while the next step is attempted. Production can change any individual value to `false` in the backend template without changing orchestration code. Required DEV settings are `ACR_LOGIN_SERVER`, `ACR_REPOSITORY`, `AZURE_RESOURCE_GROUP`, `AZURE_CONTAINER_APP_NAME`, and optionally `APPLICATION_HEALTH_URL`. Credentials are not accepted in pipeline YAML or logged, and Azure results are never fabricated.

GitHub push and pull-request deliveries enter through `POST /api/v1/webhooks/github/{pipeline_id}`. The handler verifies `X-Hub-Signature-256` with constant-time comparison, atomically persists the delivery/event dedupe key, matches repository and target branch, returns HTTP 202, and schedules the same preparation/execution path as manual runs. Webhook is delivery, not a fourth UI trigger.

Run persistence includes repository id, exact SHA, branch, trigger type, initiator, commit author/message/timestamp, PR number, step stdout/stderr/exit code/timestamps, and runtime outputs. Command stdout and stderr are consumed concurrently and checkpointed incrementally while the process runs; final output and exit code remain the executor's authoritative result. This avoids pipe deadlocks and lets API polling observe live output. The frontend polls real runs every second, renders resolved backend groups/stages/steps, and starts manual runs only through `/local-runs`. The old Build-only definition is not used.

## Concurrency and isolation

Execution starts with one atomic database claim: only a `PENDING` run can be conditionally changed to `QUEUED`. A duplicate caller receives HTTP 409 and terminal runs cannot return to `RUNNING`. A local-run HTTP request claims before scheduling its background task. The task and every later checkpoint use fresh SQLAlchemy sessions from `SessionFactory`; a long-running run never retains the request-scoped session or shares a session with another run.

`PIPELINE_MAX_CONCURRENT_RUNS` limits active executions in each backend process and defaults to `4`. Runs beyond that capacity remain claimed and queued until a slot is available. This protects the current local executor only; it is not a distributed queue and does not replace the target Azure Container Apps control plane -> Azure Service Bus -> Linux runner/runner-pool architecture.

Live log chunks are appended to the exact run, stage, and step under a monotonically increasing `log_sequence`. PostgreSQL locks only that StepRun row for each append, rejects duplicate/out-of-order sequence numbers, and never deletes/reinserts the run aggregate. Final stdout, stderr, exit code, redaction, and run-scoped runtime outputs remain authoritative. Migration `d82f4c1ab690` adds the sequence column.

Every run owns `PIPELINE_WORKSPACE_ROOT/<run-id>`, including checkout, `.sdlc/venv`, reports, and temporary output. Cleanup resolves and removes only that exact child. `PIPELINE_CLEANUP_AFTER_RUN` defaults to `false` so artifact/report endpoints retain files; enable it only when immediate post-run deletion is intended. Docker step containers use `--rm`, a name containing run and step identities plus random entropy, the exact run mount, no host-port binding, and Docker's default bridge network. A future service-container design can add one network per run without introducing a shared fixed-name container.

The complete group containing `azure.container-app.deploy@1` is a deployment critical section. Database mode holds a PostgreSQL advisory lock on the normalized DEV resource-group/container-app target using a dedicated connection, so workers serialize the same target while different targets remain independent. In-memory development mode uses the equivalent process-local lock only. The deploy command records the exact `latestRevisionName` returned by that update as this run's `revision_name`; revision, status, and health operations first query that named revision rather than whichever revision happens to be latest.

The Pipeline Run UI uses one shared one-second clock for live Pipeline, Group, Stage, and Step elapsed values. Completed durations freeze at `finished_at`; group timing is derived from real child timestamps. Semantic colors are centralized: PASSED is green, RUNNING blue, FAILED/BLOCKED red, and pending/cancelled states gray. The heart above a card describes flow eligibility, not result: green means flow is allowed, green with a tolerated-failure label means a red failure may continue, and red means flow is blocked.

The run screen separates `SOURCE` through `PACKAGE` under Continuous Integration and `DEV` under Continuous Delivery / Deployment. The selected Stage keeps its Step list beside the tabbed workspace. Logs use semantic content-based levels (success green, info cyan, warning amber, error red, debug gray); stderr alone is not considered proof of an error. Live polling refreshes logs, auto-scroll follows only while the viewer remains near the bottom, and a Jump to latest control appears after manual upward scrolling. Environment is followed by Execution Details, which exposes only available run fields. Artifacts and generated scanner reports use the real metadata, content, and download endpoints.

Scanner stdout and stderr remain normal execution logs. Complete JSON/XML reports are discovered separately from an explicit allowlist under `.sdlc`: JUnit, coverage, Gitleaks, Semgrep, Bandit, pip-audit, Trivy repository, and Trivy image reports. Discovery does not depend on a successful scanner status, so reports from failed non-blocking steps remain available. `GET /api/v1/runs/{run_id}/artifacts` returns metadata; the artifact-id-only `/content` and `/download` endpoints provide report viewing and download. Paths are never accepted from clients, resolved paths must remain inside the run workspace, and report bodies are not stored in PostgreSQL.

## Test / verify

Tests cover YAML safety/interpolation, group execution, separate Docker build/run path handling, root and nested Dockerfile directories, traversal rejection, configured Dockerfile validation, final group and PACKAGE ordering, generic checkout, report discovery after scanner failure, safe report view/download, and backend template selection without application `pipeline.yaml`.

```text
Backend:  pytest -q
Frontend: npx tsc -b
Frontend: npx vite build --configLoader native
```

## Document

This is the DEV-only path. No QA, UAT, or PROD behavior is configured. ACR and Azure Container Apps require an existing authorized Azure identity plus the DEV settings above. Missing configuration or permissions fails the real step; whether later work proceeds is determined only by that step's `continue_on_error` value.
