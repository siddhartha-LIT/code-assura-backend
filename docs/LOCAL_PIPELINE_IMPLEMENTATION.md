# Local pipeline implementation

Reviewed against `app/api/v1/runs.py`, `app/services/`, and backend-owned templates on 2 December 2026.

## Creation and execution

`POST /api/v1/pipelines/{pipeline_id}/local-runs` requires an authenticated principal with pipeline execution permission and a ready runner capability. It selects a repository and branch, resolves the exact source SHA and component profile, prepares an immutable resolved definition from a backend-owned template, creates a `PipelineRun`, and enqueues a durable execution job. GitHub webhook delivery uses the same queue. The worker provider is selected explicitly through `EXECUTION_RUNNER_PROVIDER`; the example default is `DISABLED`, so an API process alone does not execute queued work.

The templates are `app/templates/python-pipeline.yaml` and `react-pipeline.yaml`. Their stage/step graph is persisted with each run; changes to templates affect only new runs. Source checkout verifies the recorded SHA. Ordinary command steps use controlled Docker image/argv execution and a run workspace; registered actions handle source checkout, image build/publication and Azure deployment. Step failures remain visible even if an approved `continue_on_error` policy permits dependent work.

## Results and delivery

Execution state, run/stage/step timestamps, logs and outputs are persisted. The cursor log API is `GET /api/v1/runs/{run_id}/logs`; it checks authorization and optional step ownership. Registry publication must produce an immutable digest; missing output is not fabricated. Project release bundles and deployment records connect digest, source commit, security/test evidence, environment binding, approvals and promotion gates. See [CD environment status](CD_ENVIRONMENT_AUDIT.md) for which runtime claims have actually been checked.

Log entries use stable IDs and run/step sequence numbers in append-only
`oltp.step_log_entries`. Consumers advance by `next_sequence` and continue
while `has_more` is true. Redaction occurs before persistence and again when
formatting API responses. Use an isolated database to test concurrent writers,
cursor order, retries, and tenant/step denial.

## Developer verification

1. Confirm the source/database revision and worker provider, heartbeat, tenant binding and capability readiness.
2. Start a run in the intended mode and inspect exact source SHA, resolved template and immutable configuration.
3. Check queue claim, stage/step transitions, cursor logs, redaction and terminal result.
4. For a delivery run, verify registry digest, release bundle, approval/evidence checks and exact Azure revision/health.
5. Keep local `LOCAL_DOCKER` results distinct from an Azure isolated runner claim. CodeAssura Azure DEV app deployment does not verify either pipeline worker.

See [current status](CURRENT_STATUS.md) and [secure runner prerequisites](SECURE_EXECUTION_RUNNER.md).
