# CodeAssura backend

FastAPI control plane for projects, source repositories, CI/CD pipelines, security evidence, delivery, governance, and identity. Pipeline definitions are owned by this backend. PostgreSQL holds application state; Azure integrations publish images and deploy immutable digests to Container Apps.

**Current reference:** [Backend and Azure DEV status](docs/CURRENT_STATUS.md), reviewed 2 December 2026. Azure has ready CodeAssura DEV backend and frontend revisions. The live image-to-Git-commit mapping, production readiness, and runtime feature flags have not been verified.

## Source architecture

- API routes: `app/api/v1/router.py`; browser auth: `app/auth/` and `app/auth/routes.py`.
- PostgreSQL schemas: `oltp`, `scm`, `identity`, and `integrations`, managed by one Alembic history.
- Pipeline templates: `app/templates/python-pipeline.yaml` and `app/templates/react-pipeline.yaml`.
- A manual run starts with `POST /api/v1/pipelines/{pipeline_id}/local-runs`. It resolves source and configuration, creates a run, and enqueues a durable execution job. Webhooks use the same queue path.
- An explicitly configured worker provider executes queued jobs. `EXECUTION_RUNNER_PROVIDER=DISABLED` is the example default; `LOCAL_DOCKER` and Azure runner implementations exist with separate prerequisites.
- Project delivery supports environment bindings, approvals, QA evidence, promotion, and rollback in source. Runtime use depends on configured resources and gates.
- OIDC sessions, organization invitations and selection, identity APIs, and scoped access exist. Authentication and optional throttling or demo auth are controlled by environment settings.

## Local development

See the [Windows developer runbook](docs/DEVELOPER_LOCAL_RUNBOOK.md) for backend,
database, local worker, and browser auth setup. Match the frontend checkout and
Azure settings separately. A minimal backend setup is:

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
docker compose up -d oltp-db olap-db
python -m alembic.config upgrade head
python scripts/run_local.py --no-migrate
```

Replace the example `POSTGRES_PASSWORD` and `CLICKHOUSE_PASSWORD` with unique
local values, and set a stable `CREDENTIAL_ENCRYPTION_KEY` in `.env` before
starting. The `--no-migrate` option uses the explicit migration step above.
Never commit
`.env`, credentials, or local database backups. The example worker provider is
disabled; configure and run a worker separately to execute pipelines. For
containerized API startup, use `docker compose up --build` after configuring
`.env`.

## Verification

```powershell
python -m alembic.config heads
python -m pytest -q
ruff check .
ruff format --check .
```

Run tests with the project Python environment. Database integration tests require an isolated disposable database, not a live deployment database.

## Documentation

- [Current source and Azure DEV status](docs/CURRENT_STATUS.md)
- [Architecture](docs/architecture.md)
- [Local setup](docs/DEVELOPER_LOCAL_RUNBOOK.md)
- [Pipeline extension guide](docs/ADDING_PIPELINE_STAGES.md)
- [Pipeline implementation](docs/LOCAL_PIPELINE_IMPLEMENTATION.md)
- [Observability](docs/OBSERVABILITY.md)
- [Frontend API integration](docs/FRONTEND_API_INTEGRATION.md)

The guides under `docs/` were reconciled with the 2 December 2026 source and
Azure DEV observations. Confirm image and database revisions before treating
source features as deployed behavior.
