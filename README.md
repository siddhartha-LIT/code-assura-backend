# DevSecOps Platform Backend

FastAPI backend for the DevSecOps platform. It stores projects and pipeline
configuration, integrates with GitHub and Bitbucket, resolves immutable
pipeline definitions, executes CI steps in Docker, publishes images to Azure
Container Registry, and deploys the resulting digest to Azure Container Apps.

> Start here if different machines show different pipeline stages:
> [Current state and team setup](docs/CURRENT_STATE_AND_TEAM_SETUP.md).
> It covers both the backend and the adjacent frontend repository, the exact
> branch requirements, database/run immutability, known strengths and gaps,
> and the steps needed to reproduce the full pipeline.

## Current implemented flow

```text
Project
  -> Pipeline
  -> Component and runtime configuration
  -> Encrypted Git credential and validated repository
  -> Manual or GitHub-triggered run
  -> Exact commit resolution and checkout
  -> Backend-owned Python pipeline
  -> Docker-based validation, build, test and security scanning
  -> Docker image build and ACR publication
  -> Immutable digest deployment to Azure Container Apps DEV
```

The backend-owned Python definition is
[`app/templates/python-pipeline.yaml`](app/templates/python-pipeline.yaml). Its
groups are:

```text
SOURCE -> VALIDATE -> BUILD -> TEST -> SECURITY -> PACKAGE -> DEV
```

The normal manual entry point is:

```http
POST /api/v1/pipelines/{pipeline_id}/local-runs
```

Do not publish the former one-step `Build` placeholder from the frontend. That
creates an immutable Build-only configuration and is the reason older runs
show only one section.

## Architecture

```text
FastAPI routes
    -> application services
    -> framework-free domain rules
    -> repository ports and CRUD adapters
    -> PostgreSQL or in-memory storage

Pipeline execution
    -> exact Git SHA checkout
    -> per-run workspace
    -> Docker container commands or registered platform actions
    -> persisted run/stage/step checkpoints and logs
```

| Area | Implementation |
| --- | --- |
| API | FastAPI and Pydantic v2 |
| Primary persistence | PostgreSQL, schemas `oltp` and `scm` |
| ORM and migrations | SQLAlchemy 2 and Alembic |
| Git integration | GitHub and Bitbucket through `httpx` |
| Secret storage | Fernet encryption for repository credentials |
| CI runner | Docker containers using an isolated run workspace |
| Image publication | Docker and Azure CLI to ACR |
| DEV deployment | Azure Container Apps |
| Analytics | ClickHouse schema setup exists; runtime ingestion is not wired |

Service composition is in `app/core/container.py`. `USE_DATABASE=true` selects
PostgreSQL; `USE_DATABASE=false` selects volatile in-memory repositories.

## Repository layout

```text
DevSecOps-Backend/
|-- alembic/                 migrations for the oltp and scm schemas
|-- app/
|   |-- api/                 health and versioned HTTP routes
|   |-- core/                settings, DI, security and error handling
|   |-- crud/                PostgreSQL and in-memory repositories
|   |-- domain/              entities, DAG validation and run state rules
|   |-- models/              SQLAlchemy models
|   |-- schemas/             API request and response models
|   |-- services/            configuration, Git, execution and artifacts
|   `-- templates/           backend-owned pipeline YAML
|-- docs/                    architecture and integration documentation
|-- scripts/                 local run and database setup helpers
|-- tests/                   contract, repository, task and unit tests
|-- docker-compose.yml       PostgreSQL, ClickHouse, migrations and API
`-- Dockerfile               backend plus Docker/Git/Azure CLI tooling
```

## Local setup

For the complete Windows workstation setup—including exact prerequisites,
databases, OIDC/Azure configuration, frontend, durable pipeline worker, daily
restart procedure, verification, and troubleshooting—see
[`DEVELOPER_LOCAL_RUNBOOK.md`](docs/DEVELOPER_LOCAL_RUNBOOK.md).

Create `.env` from `.env.example` and set a stable Fernet key:

```powershell
Copy-Item .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Place the generated value in `CREDENTIAL_ENCRYPTION_KEY`. Losing or replacing
the key makes existing stored Git credentials unreadable.

### Docker Compose

```powershell
docker compose up --build
```

This starts PostgreSQL, ClickHouse, the one-shot Alembic migration service, and
the backend at `http://localhost:8000`. Swagger is available at
`http://localhost:8000/docs`.

The runner requires access to the Docker daemon. Compose mounts the host Docker
socket and the named pipeline-workspace volume into the backend container.

### Native process

```powershell
python -m pip install -r requirements.txt
docker compose up -d oltp-db olap-db
alembic upgrade head
python scripts/run_local.py
```

The adjacent frontend expects the backend on port `8000` and proxies `/api`
and `/health` through Vite.

## Required configuration for the full DEV path

Repository configuration requires `CREDENTIAL_ENCRYPTION_KEY`. ACR publication
and Azure Container Apps deployment additionally require:

```text
ACR_LOGIN_SERVER
ACR_REPOSITORY
AZURE_RESOURCE_GROUP
AZURE_CONTAINER_APP_NAME
APPLICATION_HEALTH_URL        optional
```

Authentication is taken from the existing Azure CLI or managed identity and
the Docker credential store. Registry passwords must not be placed in pipeline
YAML.

## Tests and lint

```powershell
python -m pytest -q
ruff check .
ruff format --check .
```

The audited machine's default Conda interpreter did not have `pytest`
installed, so install `requirements.txt` or activate the project environment
before running verification.

## Important current limitations

- Application authentication and authorization are not implemented.
- Runs use in-process FastAPI background tasks, not a durable worker queue.
- Only Python has a backend-owned executable pipeline template.
- QA, UAT and PROD promotion are not implemented; deployment ends at DEV.
- Several test and security steps are deliberately non-blocking through
  `continue_on_error`.
- ClickHouse tables can be created, but the API does not ingest analytics.
- Mounting the Docker socket gives the backend significant host privilege; do
  not expose this development deployment to untrusted users.

## Documentation

- [Adding pipeline groups, stages and steps](docs/ADDING_PIPELINE_STAGES.md) -
  end-to-end extension flow, examples, affected files, tests and rollout
- [Current state and team setup](docs/CURRENT_STATE_AND_TEAM_SETUP.md) - source
  of truth for cross-repository setup and output parity
- [Local pipeline implementation](docs/LOCAL_PIPELINE_IMPLEMENTATION.md) -
  detailed execution behavior
- [Architecture](docs/architecture.md)
- [Pipelines module](docs/pipelines_module.md)
- [Repositories module](docs/repositories_module.md)
- [Frontend API integration](docs/FRONTEND_API_INTEGRATION.md) - broad endpoint
  reference; sections describing the former Build-only workflow are historical
