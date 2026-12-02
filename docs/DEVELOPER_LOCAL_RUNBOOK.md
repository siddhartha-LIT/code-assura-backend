# Local developer runbook

Reviewed against backend source on 2 December 2026. This is a Windows/PowerShell guide for a developer database and optional local worker. The deployed CodeAssura Azure DEV apps are described in [current status](CURRENT_STATUS.md); these steps do not alter Azure.

## Prerequisites

Use Python 3.12 in the project environment, Docker Desktop with Linux containers, Git, and PowerShell. Install backend dependencies from `requirements.txt`. A frontend checkout and its npm/Vite version must be matched separately to the deployed frontend commit; that mapping was not verified here.

## Configure and start

From the backend repository:

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
docker compose up -d oltp-db olap-db
python -m alembic.config heads
python -m alembic.config upgrade head
python scripts/run_local.py --no-migrate
```

Use the project Python environment for every Python command. Set `POSTGRES_*`, `CLICKHOUSE_*`, and a stable `CREDENTIAL_ENCRYPTION_KEY` in the untracked `.env`. The source Alembic head was `b8f3c6d1a724` at review; confirm it before migrating. Use `--no-migrate` because the migration was run explicitly. `/health` checks the API; `/ready` checks database compatibility. Do not run integration tests or migrations against Azure DEV/customer databases without a separate reviewed plan.

## Optional local pipeline worker

For pipeline execution, configure `EXECUTION_RUNNER_PROVIDER=LOCAL_DOCKER`, `EXECUTION_RUNNER_MODE=isolated`, `LOCAL_DOCKER_WORKER_TOKEN`, `LOCAL_DOCKER_WORKER_ORGANIZATION_ID`, and `LOCAL_DOCKER_WORKER_API_URL` for the same local API/database. Start Docker, then in a separate shell run:

```powershell
python -m scripts.run_execution_worker
```

The example provider is `DISABLED`; API startup alone cannot execute queued runs. The worker requires a matching tenant/token and advertises readiness through `/api/v1/runners/heartbeat`. For full CI/CD, configure approved registry and Azure bindings separately; a validation-only run has fewer capabilities. Never use production credentials for local experiments.

## Browser authentication

`.env.example` defaults `AUTH_ENABLED=false`. To test OIDC, supply the approved issuer, client, secret and exact callback URI, configure CORS/frontend origins, and use secure cookies except for explicitly allowed local HTTP. Authenticated API requests carry the session cookie; unsafe methods also send `X-CSRF-Token` from the `orvion_csrf` cookie. Apply the identity migrations before enabling invitations, scoped access or shared throttling. Demo auth is off by default and prohibited in production configuration. See [IAM implementation](ENTERPRISE_IAM_ARCHITECTURE_PLAN.md) and [rollout readiness](PHASE5_AUTH_ROLLOUT_READINESS.md).

## Validation

```powershell
python -m pytest -q
ruff check .
ruff format --check .
```

Use an isolated disposable database for tests that require PostgreSQL. Verify exact source SHA, resolved pipeline graph, worker heartbeat, cursor logs, and terminal result when testing a run. Keep `.env`, PATs, OIDC/client secrets, worker tokens and backup archives outside Git.
