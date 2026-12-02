# Current State and Team Setup

> **Historical snapshot (8 October 2026).** Branch names, feature gaps, and
> setup claims below describe that audit date. They do not describe the current
> CodeAssura Azure DEV deployment or the latest backend source. See
> [current status](CURRENT_STATUS.md) for the 2 December 2026 review.

Audited: 2026-10-08 (Asia/Calcutta)

At the audit date, this document described two adjacent repositories:

```text
D:\SDLC-devsecops-backend\DevSecOps-Backend
D:\SDLC-devsecops-frontend\DevSecOps-Frontend
```

It explains what each repository owns, why one machine can show only `Build`
while another shows the complete pipeline, and how every teammate can produce
the same result.

## 1. Audited Git state

The following remote heads were verified directly against GitHub on the audit
date:

| Repository | Shared branch | Full-pipeline branch |
| --- | --- | --- |
| Backend | `dev` at `afde99a` | `sid-dev` at `c30d817` |
| Frontend | `dev` at `62c7095` | `sid-dev-fe` at `520d080` |

The full-pipeline implementation is committed and pushed, but it is not yet in
either shared `dev` branch. The preferred team resolution is to review and
merge `sid-dev` into backend `dev`, and `sid-dev-fe` into frontend `dev`.

Until those merges happen, teammates must explicitly use both feature
branches. Mixing old and new branches is not a supported combination.

## 2. What each repository owns

### Backend

The backend is the system of record. It owns:

- Projects, pipelines, component configuration and supported runtime options.
- Encrypted Git credentials and validated GitHub/Bitbucket repositories.
- Branch resolution and immutable commit metadata.
- Trigger configuration and GitHub webhook signature/delivery validation.
- Immutable configuration versions and resolved pipeline topology.
- Run, stage and step state, logs, timestamps, exit codes and outputs.
- The backend-owned Python pipeline YAML.
- Git checkout, Docker execution, image build, ACR push and Azure deployment.
- Discovery and safe download of selected `.sdlc` reports.

PostgreSQL uses two schemas:

| Schema | Data |
| --- | --- |
| `oltp` | Projects, pipelines, components, configs, runs and triggers |
| `scm` | Repository credentials and repository connections |

ClickHouse setup creates analytics tables, but no production code currently
writes run data into them.

### Frontend

The frontend is a React 19, TypeScript and Vite application. It owns:

- Project and pipeline creation screens.
- Component, repository and trigger configuration forms.
- Calls to the backend using relative `/api/v1` URLs through the Vite proxy.
- Starting manual local runs.
- Polling active runs every 1.5 seconds.
- Rendering backend-provided groups, stages, steps, statuses and logs.

The current run page is data-driven. It does not generate the real SOURCE,
BUILD, SECURITY or DEV topology itself. The disabled legacy static CD display
is separate from the backend-provided `DEV` group.

## 3. The complete runtime flow

```text
User creates project and pipeline
  -> component configuration is saved
  -> encrypted credential is saved
  -> repository is validated with GitHub or Bitbucket
  -> repository branch and trigger are selected
  -> user clicks Run Pipeline
  -> frontend POSTs /pipelines/{id}/local-runs
  -> backend resolves branch to an exact commit SHA
  -> backend reads app/templates/python-pipeline.yaml
  -> config values are validated and interpolated
  -> immutable config and resolved definition are stored
  -> run/stage/step records are created
  -> execution is scheduled as a FastAPI background task
  -> frontend polls GET /runs/{id}
  -> exact SHA is checked out into a per-run workspace
  -> container and built-in action steps execute in dependency order
  -> every checkpoint and log is persisted
  -> frontend renders the persisted topology and current state
```

The backend-owned Python groups are:

```text
SOURCE -> VALIDATE -> BUILD -> TEST -> SECURITY -> PACKAGE -> DEV
```

They currently expand to 29 stages, including checkout, dependency detection,
tests, scanners, image build, ACR publication, Azure deployment, revision
verification and health checking.

## 4. Why some machines show only Build

This is deterministic and has two independent causes.

### Cause A: branch mismatch

Frontend `dev` still publishes this placeholder configuration at the end of
the wizard:

```text
Build
  -> Build
     -> echo "Configure build steps"
```

Frontend `sid-dev-fe` removes that publication and uses `/local-runs` instead.
Backend `dev` does not have `/local-runs`; backend `sid-dev` does.

Therefore both repositories must be updated together.

### Cause B: run definitions are immutable database records

A run permanently references the configuration version used to create it.
Changing branches or editing the YAML does not rewrite an existing run.

Consequently:

- An old Build-only run always displays Build only.
- A run created by the older seed script displays its synthetic stages.
- A new `/local-runs` run displays the current backend-owned pipeline.

The audited local database contained all three forms. One pipeline had an old
successful Build-only run and newer full-pipeline runs. This proves that the
UI output is driven by run data, not browser cache.

## 5. Exact steps for identical output

### Option A: before the branches are merged

Use the complete branch pair:

```powershell
# In the backend repository:
git switch sid-dev
git pull --ff-only origin sid-dev

# In the frontend repository:
git switch sid-dev-fe
git pull --ff-only origin sid-dev-fe
```

Confirm the expected commits:

```powershell
# In the backend, this should print c30d817...
git rev-parse HEAD

# In the frontend, this should print 520d080...
git rev-parse HEAD
```

### Option B: after both pull requests are merged

Use `dev` in both repositories and verify that the merge commits contain the
full-pipeline commits:

```powershell
git switch dev
git pull --ff-only origin dev
git branch --contains c30d817   # backend
git branch --contains 520d080   # frontend
```

### Configure and start the backend

```powershell
Set-Location D:\SDLC-devsecops-backend\DevSecOps-Backend
Copy-Item .env.example .env     # only when .env does not already exist
```

Set a stable `CREDENTIAL_ENCRYPTION_KEY` in `.env`, then run:

```powershell
docker compose down
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

Do not use `docker compose down -v` unless intentionally deleting all local
database and pipeline data.

For a native backend instead:

```powershell
python -m pip install -r requirements.txt
alembic upgrade head
python scripts/run_local.py
```

### Start the frontend

```powershell
Set-Location D:\SDLC-devsecops-frontend\DevSecOps-Frontend
npm ci
npm run dev
```

The Vite application proxies `/api` and `/health` to
`http://localhost:8000`.

### Create the data required by `/local-runs`

In the UI:

1. Create or select a project.
2. Create a pipeline.
3. Save a Python backend component and runtime version.
4. Set the repository-relative Dockerfile directory: `.` for a root
   Dockerfile, `backend` for `backend/Dockerfile`, and so on.
5. Save a GitHub or Bitbucket credential.
6. Connect and validate the repository.
7. Select a real branch.
8. Save a manual trigger, or configure a signed GitHub push/PR trigger.
9. Click **Run Pipeline**.
10. Open the newly returned run ID.

Do not judge the result by reopening an older run. The new run should contain
groups from SOURCE through DEV.

### Verify through the API

```powershell
$run = Invoke-RestMethod http://localhost:8000/api/v1/runs/<new-run-id>
$run.stages | Select-Object order, name, status

$definition = Invoke-RestMethod `
  "http://localhost:8000/api/v1/pipeline-config-versions/$($run.config_version_id)/resolved-definition"
$definition.groups | Select-Object order, name
```

Expected group names:

```text
SOURCE
VALIDATE
BUILD
TEST
SECURITY
PACKAGE
DEV
```

## 6. Required runtime dependencies

The full execution path needs more than application source code:

- PostgreSQL with all Alembic migrations applied.
- A persistent Fernet key for Git credentials.
- Network access to the selected Git provider.
- Docker Engine access from the backend.
- A valid application Dockerfile at the configured directory.
- Network access for runner images and Python tool installation.
- An authenticated Azure CLI identity for ACR and Container Apps.
- `ACR_LOGIN_SERVER`, `ACR_REPOSITORY`, `AZURE_RESOURCE_GROUP` and
  `AZURE_CONTAINER_APP_NAME` for PACKAGE and DEV.

Without Azure settings, earlier CI groups can run but ACR/DEV will fail. That
is a real execution failure, not a frontend rendering problem.

## 7. Strengths

- Clear API, service, domain and persistence separation.
- Both PostgreSQL and in-memory repository implementations.
- Immutable configuration and run snapshots support reproducibility.
- DAG and state-transition validation is framework-independent and tested.
- Exact Git SHA resolution prevents branch movement during a run.
- Credentials are encrypted and never returned by API responses.
- Commands use argv arrays rather than shell strings.
- Repository and Dockerfile paths are checked against traversal.
- Ordinary steps run in declared Docker images with one shared workspace.
- Platform-sensitive operations are explicit registered actions.
- Runtime values and action outputs are persisted and interpolated narrowly.
- Scanner reports are discovered through an allowlist and served without
  accepting arbitrary client paths.
- Frontend run rendering and polling use real backend data.

## 8. Limitations and risks

### Security

- The application has no user authentication or authorization.
- The legacy standard-config and execute endpoints can represent host
  commands; they must not be exposed to untrusted clients.
- Docker Compose mounts the Docker socket and runs the backend as root for
  local execution, which provides host-level capability.
- The current stack is a trusted-development deployment, not an
  internet-facing production runner.

### Reliability and scale

- FastAPI background tasks are in-process and not durable across restarts.
- There is no external queue, worker leasing, retry policy or multi-worker
  coordination.
- Long-running Docker/Azure operations can occupy an API worker.
- Some built-in subprocess paths do not consistently enforce the configured
  command timeout.

### Product coverage

- The executable backend-owned template supports Python only.
- React and Java appear in the component catalogue but cannot start this local
  pipeline successfully.
- Deployment ends at DEV. QA, UAT, PROD, approvals and promotion are absent.
- ClickHouse ingestion and analytics APIs are absent.
- Artifact viewing exists in the backend but is not fully surfaced by the
  frontend.

### Pipeline policy

- Ruff, mypy, pytest/coverage and scanners use `continue_on_error`; their
  failures are visible but do not block PACKAGE or DEV.
- Coverage threshold is currently resolved as `0`.
- The test/security toolchain is installed during each run with unpinned tool
  versions.
- Semgrep `auto` and dependency installation require external network access.
- Azure revision verification selects the first active revision; it does not
  yet prove that the returned revision corresponds to the newly deployed
  digest when multiple revisions are active.

### Data and documentation

- Local PostgreSQL volumes differ between developers; pulling Git does not
  copy another developer's projects, credentials, configurations or runs.
- `seed_dev_v1.ps1` creates an older synthetic multi-stage definition. It is
  useful as sample data but is not the backend-owned Python pipeline.
- Older audit documents describe earlier commits and should not be treated as
  current behavior when they conflict with this guide or source code.

## 9. Troubleshooting matrix

| Symptom | Likely cause | Resolution |
| --- | --- | --- |
| Only `Build` is visible | Old frontend published placeholder config, or an old run was opened | Update both repositories and create a new local run |
| `/local-runs` returns 404 | Backend is still on `dev` at `afde99a` | Switch to/merge backend `sid-dev` and restart |
| Run button is disabled | No connected repository, branch or component | Complete the configuration wizard |
| Credential operation returns 503 | Missing/wrong Fernet key | Set the original stable `CREDENTIAL_ENCRYPTION_KEY` |
| Repository validation fails | PAT scope, provider access or network problem | Verify token repository-read access and connectivity |
| Dockerfile validation fails | Wrong `dockerfile_directory` | Use a repository-relative directory containing `Dockerfile` |
| Docker step cannot start | Docker daemon/socket/volume unavailable | Verify Docker Desktop, socket mount and Compose volume |
| PACKAGE fails | Docker build, Trivy, ACR settings or Azure login missing | Inspect step stderr and backend environment |
| DEV fails | Azure resource settings/permissions missing | Configure the four required Azure values and login identity |
| Old run stays unchanged | Expected immutable behavior | Start a new run; do not mutate historical records |
| UI and API disagree | Wrong frontend/backend pair or stale process | Verify commits, rebuild backend, restart Vite, then inspect run API |

## 10. Verification commands

Backend:

```powershell
python -m pytest -q
ruff check .
ruff format --check .
```

Frontend:

```powershell
npm ci
npm run lint
npm run build
```

At audit time the backend default interpreter lacked `pytest`, so no new full
backend test result was produced on that interpreter. Install
`requirements.txt` or activate the correct environment before treating a test
failure as a source failure.

## 11. Source-of-truth files

For the complete workflow for adding a group, stage, step, action, variable or
report, use [Adding pipeline groups, stages and steps](ADDING_PIPELINE_STAGES.md).

| Concern | File |
| --- | --- |
| Backend application wiring | `app/core/container.py` |
| Backend-owned Python pipeline | `app/templates/python-pipeline.yaml` |
| YAML validation/resolution | `app/services/pipeline_yaml.py` |
| Manual run preparation | `app/services/local_pipeline_service.py` |
| Execution ordering/checkpoints | `app/services/execution/engine.py` |
| Checkout/build/publish/deploy actions | `app/services/execution/actions.py` |
| Frontend API client | `src/api/client.ts` in the frontend repository |
| Frontend run startup | `src/pages/DevOps/PipelineRunLayout/PipelineRunLayout.tsx` |
| Frontend topology rendering | `src/pages/DevOps/PipelineRun/PipelineRun.tsx` |

When documentation disagrees with implementation, these files and the current
API responses take precedence.
