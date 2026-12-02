# Orvion AI DevSecOps — Local Developer Runbook

This runbook reproduces the working Windows development setup used for the
DevSecOps frontend, backend, databases, and durable pipeline worker. Follow the
first-time setup once, then use the daily startup procedure after a restart.

> **Status (2 December 2026):** The setup below reflects the 27 October 2026
> reference laptop and has not been rerun end to end for this review. The
> backend now also includes invitation, pending-session, scoped-access, and
> optional demo-auth migrations. Before enabling those features locally, apply
> the current Alembic head in a reviewed development database and check
> `.env.example` for `AUTH_THROTTLE_ENABLED`, `AUTH_SESSION_IDLE_SECONDS`,
> `IDENTITY_INVITATION_EXPIRY_HOURS`, and `DEMO_AUTH_ENABLED`. Demo auth is
> disabled by default and prohibited in production configuration.

> Never commit `.env`, PATs, OIDC secrets, Azure client secrets, worker tokens,
> database passwords, or generated pipeline workspaces.

## 1. What must be running

The local platform is not only a frontend and an API. A usable pipeline setup
has five runtime processes/services:

| Service | Local address | Purpose |
| --- | --- | --- |
| React/Vite frontend | `http://127.0.0.1:5175` | Browser UI and API proxy |
| FastAPI backend | `http://127.0.0.1:8000` | API/control plane |
| PostgreSQL 18 | host `127.0.0.1:5433` → container `5432` | Durable transactional data |
| ClickHouse | `127.0.0.1:8123` | Analytics data |
| `LOCAL_DOCKER` worker | heartbeat to backend every 15 seconds | Executes queued pipelines |

If the worker is missing, the UI reports:

```text
runner is not ready: LOCAL_DOCKER worker heartbeat expired
```

## 2. Reference development versions

These are the versions used by the working Windows laptop on 27 October 2026.
Use these versions or compatible newer patch versions:

| Dependency | Reference version |
| --- | --- |
| Windows | Windows 10/11, 64-bit |
| Git | 2.55.0 |
| Docker Desktop / Engine | 29.7.2, Linux containers |
| Docker Compose | 5.4.0 |
| Miniconda | 26.5.3 |
| Backend Python | **3.12.14** (do not use the system Python 3.14) |
| Node.js | 24.21.0 |
| npm | 11.19.0 |
| Azure CLI | Required for local Azure/ACR execution |

Docker Desktop must use the WSL 2/Linux-container engine and the developer's
account must be permitted to access the Docker daemon.

## 3. Install prerequisites

Install and restart Windows when an installer requests it:

1. Git for Windows.
2. Docker Desktop with WSL 2 integration and Linux containers enabled.
3. Miniconda.
4. Node.js 24 LTS/current compatible with Vite 8.
5. Azure CLI.
6. A modern browser.

Verify from PowerShell:

```powershell
git --version
docker --version
docker compose version
conda --version
node --version
npm --version
az version
docker version
```

`docker version` must show both Client and Server. If Server is missing, start
Docker Desktop and wait until its engine is ready.

## 4. Clone the compatible repositories

Keep the two repositories in separate directories:

```powershell
New-Item -ItemType Directory -Path C:\work\orvion -Force
Set-Location C:\work\orvion

git clone https://github.com/LohiyaAI/DevSecOps-Backend.git
git clone https://github.com/LohiyaAI/DevSecOps-Frontend.git
```

Checkout the branches/commits containing the coordinated release. At the time
this runbook was written, the working trees were based on:

```text
Backend branch:  feature/pipeline-concurrency-safety (base HEAD 8703d6b)
Frontend branch: sid-dev-fe                         (base HEAD 47b50bb)
```

There are coordinated uncommitted changes on the source laptop. After those
changes are pushed, use the final published branch or release tag supplied by
the maintainer; do not assume the base commit alone contains every feature.

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
git switch <backend-release-branch>
git pull --ff-only

Set-Location C:\work\orvion\DevSecOps-Frontend
git switch <frontend-release-branch>
git pull --ff-only
```

Do not mix an old backend with a new frontend. Their APIs, pipeline templates,
CD environments, security screens, and DORA endpoints evolve together.

## 5. Backend Python environment

Create the same Python 3.12 environment:

```powershell
conda create -n sdlc-backend-py312 python=3.12.14 -y
conda activate sdlc-backend-py312
Set-Location C:\work\orvion\DevSecOps-Backend
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python --version
```

Expected Python major/minor: `3.12`. All application dependencies are pinned in
`requirements.txt`.

## 6. Backend configuration and secrets

Create the local file from the tracked template:

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
Copy-Item .env.example .env
```

Generate unique values; never copy another developer's secrets:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put the first result in `CREDENTIAL_ENCRYPTION_KEY` and the second in
`LOCAL_DOCKER_WORKER_TOKEN`. Keep the Fernet key stable and backed up securely:
changing it makes already-stored Git credentials unreadable.

Use this local runtime baseline in `.env`:

```dotenv
USE_DATABASE=true
POSTGRES_USER=admin
POSTGRES_PASSWORD=<unique-local-password>
POSTGRES_DB=devsecops
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5433

CLICKHOUSE_USER=admin
CLICKHOUSE_PASSWORD=<unique-local-password>
CLICKHOUSE_DB=devsecops_olap
CLICKHOUSE_HOST=127.0.0.1
CLICKHOUSE_PORT=8123

CREDENTIAL_ENCRYPTION_KEY=<generated-fernet-key>

EXECUTION_RUNNER_MODE=isolated
EXECUTION_RUNNER_PROVIDER=LOCAL_DOCKER
LOCAL_DOCKER_WORKER_TOKEN=<generated-worker-token>
LOCAL_DOCKER_WORKER_ORGANIZATION_ID=<organization-uuid>
LOCAL_DOCKER_WORKER_API_URL=http://127.0.0.1:8000
LOCAL_DOCKER_HEARTBEAT_SECONDS=15
LOCAL_DOCKER_HEARTBEAT_TTL_SECONDS=45
LOCAL_DOCKER_CPU_LIMIT=2
LOCAL_DOCKER_MEMORY_LIMIT=2g
LOCAL_DOCKER_PIDS_LIMIT=256
LOCAL_DOCKER_USER=65532:65532
LOCAL_DOCKER_SOURCE_IMAGE=alpine/git:2.47.2

CORS_ORIGINS=http://localhost:5175,http://127.0.0.1:5175
AUTH_POST_LOGIN_REDIRECT=http://localhost:5175/devops/dashboard
AUTH_POST_LOGOUT_REDIRECT=http://localhost:5175/sign-in
OIDC_REDIRECT_URI=http://localhost:8000/auth/callback
```

Port `5433` intentionally avoids a common local PostgreSQL conflict. Compose
maps it to PostgreSQL's container port `5432`. If `5433` is unavailable, choose
one other unused host port and keep `.env` consistent.

Keep the logging, queue, artifact, retention, and safety values from
`.env.example`; do not delete them when adding local values.

### Authentication mode

The reproduced laptop uses browser OIDC authentication:

```dotenv
AUTH_ENABLED=true
OIDC_PROVIDER_NAME=<display-name>
OIDC_ISSUER_URL=<authorized-issuer>
OIDC_CLIENT_ID=<authorized-client-id>
OIDC_CLIENT_SECRET=<secret-from-secure-channel>
OIDC_SCOPES="openid profile email"
OIDC_ALLOW_INSECURE_LOCALHOST=true
AUTH_COOKIE_SECURE=false
```

Register this redirect URI in the identity provider:

```text
http://localhost:8000/auth/callback
```

Obtain the OIDC values from the platform administrator through the approved
secret manager. Do not put them in Git, chat, screenshots, or documentation.

After the first successful login, obtain the user's organization UUID through
the authenticated UI/API or the local database and set the same UUID in
`LOCAL_DOCKER_WORKER_ORGANIZATION_ID`. The worker only serves that organization.
Restart both backend and worker after changing it.

For isolated backend development without company OIDC, `AUTH_ENABLED=false` is
possible only if the team's development authorization policy permits it. It is
not equivalent to the reproduced authenticated setup.

### Azure and real ACR/Container Apps execution

For validation-only CI, Azure writes may stay disabled. For the full PACKAGE
and CD path, the developer needs an authorized non-production Azure account and
the exact resources configured in the application.

```powershell
az login
az account set --subscription <approved-subscription-id-or-name>
az account show --output table
az acr list --output table
```

Local Azure CLI execution requires:

```dotenv
AZURE_ALLOW_LOCAL_CLI_AUTH=true
PROJECT_DEPLOYMENT_EXECUTION_ENABLED=true
PROJECT_DEPLOYMENT_APPROVED_RESOURCE_IDS=<comma-separated-exact-resource-ids>
```

Keep `AZURE_RUNNER_EXECUTION_ENABLED=false` unless the separate Azure runner has
been explicitly approved. Configure Azure connections, subscriptions, resource
groups, ACR bindings, ACA managed environments, Container Apps, and ACA Jobs in
the platform UI. Never store registry passwords in `.env`; the implementation
uses authorized Azure identity/token flows.

The signed-in identity needs only the permissions approved for its tasks, for
example read/discovery, ACR build/push, Container App revision update, job
execution, and read-only log retrieval. IAM changes are an administrator task.

GitHub/Bitbucket PATs are entered through the platform credential UI and stored
encrypted. They are not backend environment variables. Grant the minimum repo
read permissions required by the selected repository.

## 7. First-time database initialization

Start Docker Desktop first, then start only the databases:

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
docker compose up -d oltp-db olap-db
docker compose ps
```

Wait until both containers are healthy. Apply migrations once for a fresh
database, and again only after pulling a revision that contains new migrations:

```powershell
conda run -n sdlc-backend-py312 python -m alembic.config upgrade head
conda run -n sdlc-backend-py312 python -m alembic.config current
```

Do not run migrations for an ordinary laptop restart. Do not use
`docker compose down -v`; `-v` deletes local projects, encrypted credentials,
pipeline configurations, run history, approvals, and security evidence.

## 8. Frontend installation

The lockfile is the source of truth. Use `npm ci`, not `npm install`:

```powershell
Set-Location C:\work\orvion\DevSecOps-Frontend
npm ci
npm run build
```

Vite is configured in `vite.config.ts` for port `5175` and proxies `/api`,
`/auth`, and `/health` to `http://localhost:8000`. No local frontend API URL is
required.

## 9. Daily startup after a reboot

Use four PowerShell windows. Keep the backend, worker, and frontend terminals
open while developing.

### Terminal 1 — databases

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
docker compose up -d oltp-db olap-db
docker compose ps
```

### Terminal 2 — backend API

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
conda run -n sdlc-backend-py312 python scripts/run_local.py --no-migrate
```

This starts Uvicorn with reload on port `8000`. `--no-migrate` is deliberate
for daily startup.

### Terminal 3 — durable pipeline worker

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
conda run -n sdlc-backend-py312 python -m scripts.run_execution_worker
```

Use the module form (`python -m ...`). Running the script file directly can
fail to resolve the `app` package on Windows. The worker must remain running;
the backend API does not replace it.

### Terminal 4 — frontend

```powershell
Set-Location C:\work\orvion\DevSecOps-Frontend
npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:5175/`.

## 10. Readiness verification

Run these checks before starting a pipeline:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-WebRequest http://127.0.0.1:5175/ -UseBasicParsing | Select-Object StatusCode
docker compose ps
docker version
az account show --output table
```

Expected backend response:

```json
{"status":"ok","service":"devsecops-backend"}
```

In the UI, open **Execution Runners** and verify `LOCAL_DOCKER` is ready with a
recent heartbeat and no blockers. A heartbeat older than 45 seconds blocks new
runs. The worker advertises validation capabilities when Docker is ready, and
full publish capabilities only when local Azure CLI authentication is enabled.

## 11. Configure and run a pipeline

Before a full run, verify all of the following:

1. The project and component exist.
2. Component type/language is Python or React as supported by the backend
   templates.
3. Dockerfile Directory is relative to the checked-out application repository:
   `.` for a root Dockerfile, or a path such as `backend`/`services/orders`.
4. A repository connection, encrypted credential, repository, branch, and exact
   component binding are saved.
5. The selected ACR and image repository belong to the component.
6. Selected CD environments have their own ACA targets, ports, health paths,
   secrets, migration settings, and approval gates.
7. Azure CLI login, subscription, and approved resource allowlist are current.
8. Backend, worker, Docker daemon, PostgreSQL, ClickHouse, and frontend are all
   running.

The standard worker checks out the exact commit, executes the backend-owned
pipeline template, uses isolated Docker containers, persists logs/results, and
promotes immutable image digests. Scanner images (Gitleaks, Semgrep, Trivy) and
language/dependency images may be downloaded on the first run, so it is slower
and requires internet access.

Old runs are immutable. Pulling new code or changing a configuration does not
rewrite their definitions or logs; create a new run to test new behavior.

## 12. Development validation before pushing

Backend:

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
conda run -n sdlc-backend-py312 python -m ruff check app tests
conda run -n sdlc-backend-py312 python -m pytest
```

Frontend:

```powershell
Set-Location C:\work\orvion\DevSecOps-Frontend
npm ci
npm run lint
npm run build
```

Run focused tests for changed functionality before the full suites.

## 13. Shutdown and restart

Stop the foreground frontend, worker, and backend with `Ctrl+C` in their own
terminals. Stop databases without deleting data:

```powershell
Set-Location C:\work\orvion\DevSecOps-Backend
docker compose stop oltp-db olap-db
```

Restart them using section 9. Avoid terminating the worker during an active
pipeline. If that happens, wait for the execution lease to expire and use the
existing retry controls; do not edit database statuses manually.

## 14. Common failures

| Symptom | Cause and action |
| --- | --- |
| `LOCAL_DOCKER worker heartbeat expired` | Start Docker Desktop, backend, then `python -m scripts.run_execution_worker`; verify the token and organization UUID match `.env`. |
| Worker says Docker daemon unavailable | Start Docker Desktop, select Linux containers, and confirm `docker version` shows Server. |
| `No module named app.core` | Start the worker with `python -m scripts.run_execution_worker` from the backend root. |
| `No module named uvicorn` | The wrong Python is active. Use `conda run -n sdlc-backend-py312 ...` and install `requirements.txt`. |
| Backend cannot connect to PostgreSQL | Ensure `devsecops-oltp` is healthy and `.env` uses host port `5433`. |
| Port already in use | Stop the conflicting process; do not silently change only one side of a proxy/database mapping. |
| Frontend cannot reach API | Verify backend port `8000`, frontend port `5175`, and Vite proxy configuration. |
| OIDC login loop/cookie missing | Verify registered redirect URI, issuer/client values, localhost insecure setting, cookie secure setting, and both frontend origins in CORS. |
| Git checkout fails | Verify saved PAT/repository authorization and branch; never put the PAT in pipeline YAML. |
| ACR/package fails | Verify Azure login, subscription, component ACR binding, Dockerfile directory, Docker daemon, and exact resource permissions. |
| Wrong Dockerfile/application built | Dockerfile Directory must resolve inside the checked-out application repository; never point it at the Orvion backend workspace. |
| Azure deployment blocked | Check `PROJECT_DEPLOYMENT_EXECUTION_ENABLED`, exact approved resource IDs, saved environment target, and Azure RBAC. |
| First security scan is slow | Scanner/container databases and images are being downloaded. Keep Docker/network available and allow the bounded run to finish. |
| Old page shows old stages/logs | Historical runs are immutable. Create a new full CI/CD run. |

## 15. Data and secret handling

- `.env` and `secrets/` stay local and git-ignored.
- Gitleaks findings must remain redacted; never paste detected values.
- Do not copy PostgreSQL volumes between developers as a setup shortcut.
- Do not share the worker token, Fernet key, PAT, OIDC secret, Azure tokens, or
  database password.
- Use exact tenant/project-scoped credentials and non-production Azure targets.
- Back up the Fernet key in the approved secret manager.
- Use `docker compose down` only when needed, and never add `-v` unless the
  intentional goal is irreversible local-data deletion.

## 16. Quick daily checklist

```text
[ ] Docker Desktop is ready (Linux engine)
[ ] devsecops-oltp is healthy
[ ] devsecops-olap is healthy
[ ] backend /health returns 200
[ ] LOCAL_DOCKER worker heartbeat is current
[ ] frontend returns 200 on port 5175
[ ] Azure CLI is logged in for PACKAGE/CD runs
[ ] correct organization, project, component, repo, branch, and ACR are selected
```

