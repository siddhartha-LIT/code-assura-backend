# Frontend API Integration Guide

> **Historical API examples.** This guide predates OIDC sessions, CSRF,
> organization selection, scoped permissions, and later routes. Protected API
> calls now require an authenticated session and CSRF header for unsafe
> methods. The unauthenticated curl examples below are not current integration
> tests. Use the live OpenAPI contract and [current status](CURRENT_STATUS.md).

> **Compatibility notice:** parts of this endpoint reference describe the
> earlier standard-template/Build-only workflow. The current Python flow uses
> `POST /api/v1/pipelines/{pipeline_id}/local-runs`, backend-owned YAML, Docker
> execution and a SOURCE-through-DEV resolved definition. Start with
> [Current state and team setup](CURRENT_STATE_AND_TEAM_SETUP.md); source code
> wins if this older reference conflicts with it.

Complete reference for wiring the frontend to the DevSecOps backend. Every
endpoint, request/response shape, enum and error code below is taken from the
code in `app/api`, `app/schemas` and `app/domain`. If something here disagrees
with the code, the code wins. Interactive docs are also available at
`http://localhost:8000/docs` (Swagger) while the backend is running.

---

## 1. Setup

| Item | Value |
| :--- | :--- |
| Base URL (local) | `http://localhost:8000` |
| API prefix | `/api/v1` (all endpoints except `/health`) |
| Content type | `application/json` |
| Auth | OIDC-backed session cookie for protected APIs; unsafe methods also require `X-CSRF-Token`. See `app/auth/dependencies.py`. |
| IDs | UUID strings |
| Timestamps | ISO-8601 strings in UTC, e.g. `2026-09-30T10:25:12.056000Z` |

Start the backend: `python scripts/run_local.py` (serves on port 8000 with auto-reload).

### CORS: use a dev proxy

The backend does **not** configure CORS middleware yet, so browser calls from
`http://localhost:5173` (or any other origin) directly to `:8000` will be
blocked. Proxy through your dev server instead and call relative URLs
(`/api/v1/...`).

**Vite** (`vite.config.ts`):

```ts
export default defineConfig({
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/health": "http://localhost:8000",
    },
  },
});
```

**Next.js** (`next.config.js`):

```js
module.exports = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: "http://localhost:8000/api/:path*" }];
  },
};
```

(If you need direct cross-origin calls, ask the backend to add
`CORSMiddleware` in `app/main.py`.)

---

## 2. Conventions

### Pagination

List endpoints accept `offset` (default `0`, min `0`) and `limit` (default
`25`, min `1`, **max `100`**). Values outside those limits return `422`.

Paginated responses use this envelope:

```json
{ "items": [ ... ], "offset": 0, "limit": 25, "total": 42 }
```

> **Exception:** `GET /ci-pipeline/component/{pipeline_id}` returns a **plain
> array**, not the envelope.

### Error envelope

Every error has the same shape:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": [
      { "location": ["body", "name"], "message": "Field required", "type": "missing" }
    ]
  }
}
```

`details` is only present for `VALIDATION_ERROR`. Map `location` (minus the
leading `"body"`) to form fields to show inline errors.

| HTTP | `error.code` | When |
| :--- | :--- | :--- |
| 404 | `NOT_FOUND` | A project, pipeline, credential, repository, run, stage or step does not exist |
| 409 | `CONFLICT` | Duplicate project name (case-insensitive), duplicate pipeline name in a project, identical config already published, repository already connected |
| 409 | `OPERATION_NOT_READY` | Starting a run before a config is published, or execution service not configured |
| 409 | `ILLEGAL_STATE_TRANSITION` | E.g. executing a run that has already finished |
| 422 | `VALIDATION_ERROR` | Request body or query does not match the schema (missing field, too long, unknown field, bad UUID, etc.) |
| 422 | `DOMAIN_VALIDATION_ERROR` | Business rule failed (unsupported component combination, bad repo URL, invalid PAT, invalid pipeline config) |
| 422 | `UNSUPPORTED_OPERATION` | `ADVANCED_DEVOPS_YAML` mode, or a step type the executor can't run |
| 503 | `GIT_PROVIDER_UNAVAILABLE` | GitHub/Bitbucket could not be reached. Retry later. |
| 503 | `CREDENTIAL_ENCRYPTION_NOT_CONFIGURED` | Backend is missing its encryption key (backend config issue) |
| 500 | n/a | Unhandled server error |

> All request bodies **reject unknown fields** (`extra="forbid"`). Sending an
> extra property like `id` or `createdAt` gives a `422 VALIDATION_ERROR`.

---

## 3. Domain model and main flow

```
Project
 └── Pipeline
      ├── CI Components            (backend / frontend stack selection)
      ├── Repository Credentials   (encrypted PATs)
      ├── Repositories             (validated against GitHub/Bitbucket)
      ├── Triggers                  (branch and event configuration)
      ├── Config Versions          (immutable; latest = current)
      │     └── Resolved Definition (read-only stage/step DAG)
      └── Runs
            └── Stage Runs
                  └── Step Runs    (stdout / stderr / exit code)
```

Typical wizard flow:

1. `POST /projects` → save `project.id`
2. `POST /projects/{project_id}/pipelines` → save `pipeline.id`
3. `GET /ci-pipeline/component/options` → fill the dropdowns
4. `POST /ci-pipeline/component/create`
5. `POST /pipelines/{pipeline_id}/repository-credentials` → save `credential.id`
6. `POST /pipelines/{pipeline_id}/repositories` (uses `credential.id`)
7. `GET /repositories/{repository_id}/branches` → populate the branch selector
8. `GET /ci-pipeline/triggers/options` → populate the trigger type selector
9. `POST /ci-pipeline/triggers/create` → save the selected trigger configuration
10. `POST /pipelines/{pipeline_id}/config-versions` → the pipeline becomes runnable
11. `POST /pipelines/{pipeline_id}/runs` → save `run.id`
12. `POST /runs/{run_id}/execute` and poll `GET /runs/{run_id}` for progress

---

## 4. TypeScript types

Copy into `src/api/types.ts`.

```ts
export type UUID = string;
export type ISODate = string;

export interface Page<T> { items: T[]; offset: number; limit: number; total: number; }

export interface ApiErrorBody {
  error: {
    code:
      | "VALIDATION_ERROR" | "DOMAIN_VALIDATION_ERROR" | "NOT_FOUND" | "CONFLICT"
      | "OPERATION_NOT_READY" | "ILLEGAL_STATE_TRANSITION" | "UNSUPPORTED_OPERATION"
      | "GIT_PROVIDER_UNAVAILABLE" | "CREDENTIAL_ENCRYPTION_NOT_CONFIGURED";
    message: string;
    details?: { location: (string | number)[]; message: string; type: string }[];
  };
}

// ---------- Projects ----------
export type ProjectStatus = "not_configured" | "success" | "failed";

export interface ProjectCreate { name: string; description?: string; }
export interface Project {
  id: UUID;
  name: string;
  description: string;
  status: ProjectStatus;
  created_at: ISODate;
  pipelines: PipelineSummary[];
}

// ---------- Pipelines ----------
export interface PipelineCreate { name: string; description?: string; }
export interface PipelineSummary {
  id: UUID;
  project_id: UUID;
  name: string;
  description: string;
  current_config_version_id: UUID | null;
  created_at: ISODate;
}
export type Pipeline = PipelineSummary;

// ---------- CI components ----------
export type ComponentType = "backend" | "frontend";
export type ComponentLanguage = "python" | "react" | "java";
export type ComponentFramework =
  | "FastAPI" | "Django" | "Flask" | "Next.js" | "Vite" | "Spring Boot" | "Quarkus";
export type DatabaseType = "PostgreSQL" | "MySQL" | "MongoDB";
export type MigrationTool = "Alembic" | "Prisma" | "Drizzle" | "Flyway" | "Liquibase";
export type ArtifactType = "oci_container";

export interface ComponentOptions {
  components: ComponentType[];
  languages: ComponentLanguage[];
  languages_by_component: Record<ComponentType, ComponentLanguage[]>;
  frameworks_by_component: Record<ComponentType, Partial<Record<ComponentLanguage, ComponentFramework[]>>>;
  artifact_types: ArtifactType[];
  databases: DatabaseType[];
  migration_tools_by_language: Record<ComponentLanguage, MigrationTool[]>;
  language_versions_by_language: Record<ComponentLanguage, string[]>; // newest first
  default_language_versions: Record<ComponentLanguage, string>;
}

export interface ComponentCreate {
  pipeline_id: UUID;
  component: ComponentType;
  language: ComponentLanguage;
  framework: ComponentFramework;
  artifact_type: ArtifactType;
  database: DatabaseType;
  migration_tool: MigrationTool;
  language_version?: string | null; // omit → language default
}
export interface Component extends Omit<ComponentCreate, "language_version"> {
  id: UUID;
  language_version: string;
  created_at: ISODate;
}

// ---------- Repositories ----------
export type GitProvider = "github" | "bitbucket";

export interface CredentialCreate {
  credential_name: string;
  provider: GitProvider;
  username: string;
  pat_token: string;
  description?: string;
  username_is_secret?: boolean;
}
export interface Credential {
  id: UUID;
  pipeline_id: UUID;
  provider: GitProvider;
  credential_name: string;
  username_is_secret: boolean;
  description: string;
  created_at: ISODate;
} // username and PAT are never returned

export interface RepositoryCreate { provider: GitProvider; credential_id: UUID; repository_url: string; }
export interface Repository {
  id: UUID;
  pipeline_id: UUID;
  provider: GitProvider;
  external_id: string;
  full_name: string;       // "owner/repo"
  default_branch: string;
  repository_url: string;
  credential_id: UUID;
  description: string;
  created_at: ISODate;
}

// ---------- Pipeline triggers ----------
export type TriggerType = "push" | "pull_request" | "webhook" | "manual" | "schedule";
export type WebhookContentType = "application/json" | "application/x-www-form-urlencoded";

export interface TriggerOptions {
  trigger_types: TriggerType[];
  content_types: WebhookContentType[];
}

export interface TriggerCreate {
  pipeline_id: UUID;
  repository_id: UUID;
  trigger_type: TriggerType;
  branch: string;
  webhook_name?: string;
  webhook_url?: string;
  secret_token?: string | null;
  content_type?: WebhookContentType;
  enabled?: boolean;
}

export interface PipelineTrigger {
  id: UUID;
  pipeline_id: UUID;
  repository_id: UUID;
  trigger_type: TriggerType;
  branch: string;
  webhook_name: string;
  webhook_url: string;
  secret_configured: boolean;
  content_type: string;
  enabled: boolean;
  created_at: ISODate;
} // secret_token is encrypted at rest and never returned

export interface PipelineTriggerValidation {
  repository_access_validated: boolean;
  branch_exists: boolean;
  webhook_url_format_validated: boolean | null; // null for non-webhook triggers
}

export interface PipelineTriggerCreateResponse extends PipelineTrigger {
  validation: PipelineTriggerValidation;
}

// ---------- Config versions ----------
export type DefinitionMode = "STANDARD_TEMPLATE" | "ADVANCED_DEVOPS_YAML";

export interface CommandOperationInput {
  type: "command";
  argv: string[];
  working_directory?: string | null;
  timeout_seconds?: number | null;
}
export interface StepInput { id: string; name: string; order: number; depends_on?: string[]; operation: CommandOperationInput; }
export interface StageInput { id: string; name: string; order: number; depends_on?: string[]; steps: StepInput[]; }
export interface PipelineConfiguration { stages: StageInput[]; }

export interface ConfigVersionCreate {
  definition_mode?: DefinitionMode; // default STANDARD_TEMPLATE (the only supported mode)
  configuration: PipelineConfiguration;
  schema_version?: string;          // default "1"
}
export interface ConfigVersion {
  id: UUID;
  pipeline_id: UUID;
  version: number;
  definition_mode: DefinitionMode;
  configuration: PipelineConfiguration;
  content_hash: string;
  schema_version: string;
  created_at: ISODate;
}

export type StepOperation =
  | { kind: "BUILT_IN_ACTION"; action_name: string; action_version: string }
  | { kind: "CONTROLLED_COMMAND"; argv: string[]; working_directory: string | null; timeout_seconds: number | null };

export interface ResolvedDefinition {
  id: UUID;
  config_version_id: UUID;
  content_hash: string;
  schema_version: string;
  stages: {
    stage_id: string; name: string; order: number; depends_on: string[];
    steps: { step_id: string; name: string; order: number; depends_on: string[]; operation: StepOperation }[];
  }[];
}

// ---------- Runs ----------
export type ExecutionStatus =
  | "PENDING" | "QUEUED" | "RUNNING" | "PASSED" | "FAILED"
  | "BLOCKED" | "WAITING_APPROVAL" | "CANCELLED" | "SKIPPED";

export const TERMINAL_STATUSES: ExecutionStatus[] = ["PASSED", "FAILED", "BLOCKED", "CANCELLED", "SKIPPED"];

export interface RunCreate {
  config_version_id?: UUID | null; // omit → pipeline's current config
  source_commit?: string | null;
  source_branch?: string | null;
  trigger_type?: string | null;    // free text, e.g. "manual"
  triggered_by?: string | null;
}

export interface StepRun {
  id: UUID;
  stage_run_id: UUID;
  step_definition_id: string;
  name: string;
  order: number;
  depends_on: string[];
  status: ExecutionStatus;
  command: string[] | null;
  working_directory: string | null;
  timeout_seconds: number | null;
  started_at: ISODate | null;
  finished_at: ISODate | null;
  duration_seconds: number | null;
  exit_code: number | null;
  stdout: string;
  stderr: string;
}

export interface StageCounters {
  total_steps: number; completed_steps: number; failed_steps: number;
  blocked_steps: number; running_steps: number;
}
export interface StageRunSummary {
  id: UUID;
  pipeline_run_id: UUID;
  stage_definition_id: string;
  name: string;
  order: number;
  depends_on: string[];
  status: ExecutionStatus;
  counters: StageCounters;
}
export interface StageRun extends StageRunSummary { steps: StepRun[]; }

export interface RunCounters extends StageCounters {
  total_stages: number; completed_stages: number; failed_stages: number;
  blocked_stages: number; running_stages: number;
}
export interface RunSummary {
  id: UUID;
  pipeline_id: UUID;
  config_version_id: UUID;
  resolved_definition_id: UUID;
  source_commit: string | null;
  source_branch: string | null;
  trigger_type: string | null;
  triggered_by: string | null;
  status: ExecutionStatus;
  created_at: ISODate;
  counters: RunCounters;
}
export interface Run extends RunSummary { stages: StageRun[]; }
```

---

## 5. API client

Copy into `src/api/client.ts`. It has no dependencies (plain `fetch`).

```ts
import type * as T from "./types";

const BASE = import.meta.env.VITE_API_BASE ?? ""; // "" when using the dev proxy
const V1 = `${BASE}/api/v1`;

export class ApiError extends Error {
  constructor(public status: number, public body: T.ApiErrorBody | null) {
    super(body?.error.message ?? `HTTP ${status}`);
  }
  get code() { return this.body?.error.code; }
  /** { name: "String should have at most 200 characters", ... } */
  fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const d of this.body?.error.details ?? []) {
      out[d.location.filter((p) => p !== "body").join(".")] = d.message;
    }
    return out;
  }
}

async function request<R>(method: string, path: string, body?: unknown): Promise<R> {
  const res = await fetch(path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data);
  return data as R;
}

const page = (offset = 0, limit = 25) => `?offset=${offset}&limit=${limit}`;

export const api = {
  health: () => request<{ status: string; service: string }>("GET", `${BASE}/health`),

  // Projects
  listProjects: (o?: number, l?: number) => request<T.Page<T.Project>>("GET", `${V1}/projects${page(o, l)}`),
  getProject: (id: T.UUID) => request<T.Project>("GET", `${V1}/projects/${id}`),
  createProject: (b: T.ProjectCreate) => request<T.Project>("POST", `${V1}/projects`, b),

  // Pipelines
  listPipelines: (projectId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.PipelineSummary>>("GET", `${V1}/projects/${projectId}/pipelines${page(o, l)}`),
  createPipeline: (projectId: T.UUID, b: T.PipelineCreate) =>
    request<T.Pipeline>("POST", `${V1}/projects/${projectId}/pipelines`, b),
  getPipeline: (id: T.UUID) => request<T.Pipeline>("GET", `${V1}/pipelines/${id}`),

  // CI components
  componentOptions: () => request<T.ComponentOptions>("GET", `${V1}/ci-pipeline/component/options`),
  createComponent: (b: T.ComponentCreate) => request<T.Component>("POST", `${V1}/ci-pipeline/component/create`, b),
  listComponents: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.Component[]>("GET", `${V1}/ci-pipeline/component/${pipelineId}${page(o, l)}`),

  // Repository credentials & repositories
  createCredential: (pipelineId: T.UUID, b: T.CredentialCreate) =>
    request<T.Credential>("POST", `${V1}/pipelines/${pipelineId}/repository-credentials`, b),
  listCredentials: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.Credential>>("GET", `${V1}/pipelines/${pipelineId}/repository-credentials${page(o, l)}`),
  createRepository: (pipelineId: T.UUID, b: T.RepositoryCreate) =>
    request<T.Repository>("POST", `${V1}/pipelines/${pipelineId}/repositories`, b),
  listRepositories: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.Repository>>("GET", `${V1}/pipelines/${pipelineId}/repositories${page(o, l)}`),
  getRepository: (id: T.UUID) => request<T.Repository>("GET", `${V1}/repositories/${id}`),
  listBranches: (repositoryId: T.UUID) =>
    request<string[]>("GET", `${V1}/repositories/${repositoryId}/branches`),

  // Pipeline triggers
  triggerOptions: (provider?: T.GitProvider) =>
    request<T.TriggerOptions>("GET", `${V1}/ci-pipeline/triggers/options${provider ? `?provider=${provider}` : ""}`),
  createTrigger: (b: T.TriggerCreate) =>
    request<T.PipelineTriggerCreateResponse>("POST", `${V1}/ci-pipeline/triggers/create`, b),
  listTriggers: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.PipelineTrigger[]>("GET", `${V1}/ci-pipeline/triggers/${pipelineId}${page(o, l)}`),

  // Config versions
  publishConfig: (pipelineId: T.UUID, b: T.ConfigVersionCreate) =>
    request<T.ConfigVersion>("POST", `${V1}/pipelines/${pipelineId}/config-versions`, b),
  listConfigVersions: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.ConfigVersion>>("GET", `${V1}/pipelines/${pipelineId}/config-versions${page(o, l)}`),
  getConfigVersion: (id: T.UUID) => request<T.ConfigVersion>("GET", `${V1}/pipeline-config-versions/${id}`),
  getResolvedDefinition: (id: T.UUID) =>
    request<T.ResolvedDefinition>("GET", `${V1}/pipeline-config-versions/${id}/resolved-definition`),

  // Runs
  createRun: (pipelineId: T.UUID, b: T.RunCreate = {}) =>
    request<T.Run>("POST", `${V1}/pipelines/${pipelineId}/runs`, b),
  listRuns: (pipelineId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.RunSummary>>("GET", `${V1}/pipelines/${pipelineId}/runs${page(o, l)}`),
  getRun: (id: T.UUID) => request<T.Run>("GET", `${V1}/runs/${id}`),
  executeRun: (id: T.UUID) => request<T.Run>("POST", `${V1}/runs/${id}/execute`),
  listStages: (runId: T.UUID, o?: number, l?: number) =>
    request<T.Page<T.StageRunSummary>>("GET", `${V1}/runs/${runId}/stages${page(o, l)}`),
  getStage: (runId: T.UUID, stageId: string) =>
    request<T.StageRun>("GET", `${V1}/runs/${runId}/stages/${encodeURIComponent(stageId)}`),
  getStep: (runId: T.UUID, stageId: string, stepId: string) =>
    request<T.StepRun>(
      "GET",
      `${V1}/runs/${runId}/stages/${encodeURIComponent(stageId)}/steps/${encodeURIComponent(stepId)}`,
    ),
};
```

---

## 6. Endpoint reference

Paths below are relative to `/api/v1` unless noted.

### Summary

| Method | Path | Purpose | Success |
| :--- | :--- | :--- | :--- |
| GET | `/health` *(no prefix)* | Liveness check | 200 |
| POST | `/projects` | Create project | 201 |
| GET | `/projects` | List projects (paginated, includes pipelines) | 200 |
| GET | `/projects/{project_id}` | Get project (includes pipelines) | 200 |
| POST | `/projects/{project_id}/pipelines` | Create pipeline | 201 |
| GET | `/projects/{project_id}/pipelines` | List pipelines | 200 |
| GET | `/pipelines/{pipeline_id}` | Get pipeline | 200 |
| GET | `/ci-pipeline/component/options` | Dropdown options for components | 200 |
| POST | `/ci-pipeline/component/create` | Create CI component | 201 |
| GET | `/ci-pipeline/component/{pipeline_id}` | List components (**plain array**) | 200 |
| POST | `/pipelines/{pipeline_id}/repository-credentials` | Create credential | 201 |
| GET | `/pipelines/{pipeline_id}/repository-credentials` | List credentials | 200 |
| POST | `/pipelines/{pipeline_id}/repositories` | Connect repository | 201 |
| GET | `/pipelines/{pipeline_id}/repositories` | List repositories | 200 |
| GET | `/repositories/{repository_id}` | Get repository | 200 |
| GET | `/repositories/{repository_id}/branches` | List validated repository branches (**plain array**) | 200 |
| GET | `/ci-pipeline/triggers/options` | Trigger type and content type options | 200 |
| POST | `/ci-pipeline/triggers/create` | Save a pipeline trigger | 201 |
| GET | `/ci-pipeline/triggers/{pipeline_id}` | List pipeline triggers (**plain array**) | 200 |
| POST | `/pipelines/{pipeline_id}/config-versions` | Publish config version | 201 |
| GET | `/pipelines/{pipeline_id}/config-versions` | List config versions | 200 |
| GET | `/pipeline-config-versions/{id}` | Get config version | 200 |
| GET | `/pipeline-config-versions/{id}/resolved-definition` | Get resolved stage/step DAG | 200 |
| POST | `/pipelines/{pipeline_id}/runs` | Create run (PENDING) | 201 |
| GET | `/pipelines/{pipeline_id}/runs` | List runs | 200 |
| GET | `/runs/{run_id}` | Get run with stages and steps | 200 |
| POST | `/runs/{run_id}/execute` | Execute run | 200 |
| GET | `/runs/{run_id}/stages` | List stage runs | 200 |
| GET | `/runs/{run_id}/stages/{stage_id}` | Get stage run with steps | 200 |
| GET | `/runs/{run_id}/stages/{stage_id}/steps/{step_id}` | Get step run (logs) | 200 |

There are no update or delete endpoints yet.

---

### 6.1 Health

`GET /health` → `{ "status": "ok", "service": "devsecops-backend" }`

---

### 6.2 Projects

#### `POST /projects`

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `name` | string | yes | 1–200 chars after trimming; unique (case-insensitive) |
| `description` | string | no | ≤ 2000 chars, default `""` |

```json
{ "name": "Frontend E-Commerce App", "description": "Web app for retail." }
```

Response `201`:

```json
{
  "id": "aaa11111-e89b-12d3-a456-426614174000",
  "name": "Frontend E-Commerce App",
  "description": "Web app for retail.",
  "status": "not_configured",
  "created_at": "2026-09-30T10:25:12.056000Z",
  "pipelines": []
}
```

Errors: `409 CONFLICT` (name exists), `422 VALIDATION_ERROR`.

#### `GET /projects?offset=0&limit=25` → `Page<Project>`
#### `GET /projects/{project_id}` → `Project` (404 if missing)

**`status`** is recomputed on every read:

| Status | Meaning |
| :--- | :--- |
| `not_configured` | No pipelines, or some pipeline has no published config, or some pipeline has never run |
| `failed` | All pipelines configured and have run; at least one latest run is `FAILED`, `BLOCKED` or `CANCELLED` |
| `success` | All pipelines configured and have run; no latest run failed |

Use it for the status badge on the project list.

---

### 6.3 Pipelines

#### `POST /projects/{project_id}/pipelines`

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `name` | string | yes | 1–500 chars after trimming; unique within project |
| `description` | string | no | ≤ 2000 chars |

Response `201`:

```json
{
  "id": "bbb22222-e21b-34d3-b789-426614174111",
  "project_id": "aaa11111-e89b-12d3-a456-426614174000",
  "name": "CI pipeline",
  "description": "",
  "current_config_version_id": null,
  "created_at": "2026-09-30T10:30:12.056000Z"
}
```

Errors: `404` (project), `409` (duplicate name), `422`.

`current_config_version_id === null` means no config has been published yet,
so the pipeline cannot run. Use it to gate the "Run" button.

#### `GET /projects/{project_id}/pipelines` → `Page<PipelineSummary>`
#### `GET /pipelines/{pipeline_id}` → `Pipeline`

---

### 6.4 CI pipeline components

#### `GET /ci-pipeline/component/options`

Use this to drive **cascading dropdowns**. Example response (values reflect the
current seed data):

```json
{
  "components": ["backend", "frontend"],
  "languages": ["python", "react", "java"],
  "languages_by_component": {
    "backend": ["python", "java"],
    "frontend": ["react"]
  },
  "frameworks_by_component": {
    "backend":  { "python": ["FastAPI", "Django", "Flask"], "java": ["Spring Boot", "Quarkus"] },
    "frontend": { "react": ["Next.js", "Vite"] }
  },
  "artifact_types": ["oci_container"],
  "databases": ["PostgreSQL", "MySQL", "MongoDB"],
  "migration_tools_by_language": {
    "python": ["Alembic"],
    "react": ["Prisma", "Drizzle"],
    "java": ["Flyway", "Liquibase"]
  },
  "language_versions_by_language": {
    "python": ["3.14", "3.13", "3.12", "3.11"],
    "react": ["24", "22", "20"],
    "java": ["25", "21", "17"]
  },
  "default_language_versions": { "python": "3.13", "react": "24", "java": "21" }
}
```

Dropdown chain:

```
component  → languages_by_component[component]
language   → frameworks_by_component[component][language]
           → migration_tools_by_language[language]
           → language_versions_by_language[language]  (preselect default_language_versions[language])
database   → databases            (independent)
artifact   → artifact_types       (independent)
```

When `component` changes, reset `language` and everything below it. When
`language` changes, reset framework, migration tool and version.

For `react`, `language_version` is the **Node.js** major version. Label it that way in the UI.

#### `POST /ci-pipeline/component/create`

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `pipeline_id` | UUID | yes | Must exist |
| `component` | enum | yes | `backend` \| `frontend` |
| `language` | enum | yes | Must be allowed for the component |
| `framework` | enum | yes | Must be allowed for the language |
| `artifact_type` | enum | yes | `oci_container` |
| `database` | enum | yes | `PostgreSQL` \| `MySQL` \| `MongoDB` |
| `migration_tool` | enum | yes | Must be allowed for the language |
| `language_version` | string | no | Format `^\d+(\.\d+){0,2}$`, ≤ 20 chars, must be supported; omit to use the default |

```json
{
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "component": "backend",
  "language": "python",
  "framework": "FastAPI",
  "artifact_type": "oci_container",
  "database": "PostgreSQL",
  "migration_tool": "Alembic",
  "language_version": "3.13"
}
```

Response `201`: the same fields plus `id`, the resolved `language_version` and `created_at`.

Errors: `404` (pipeline), `422 VALIDATION_ERROR` (value not in enum),
`422 DOMAIN_VALIDATION_ERROR` (valid enums but an unsupported combination,
e.g. `frontend` + `python`, `python` + `Prisma`, `python` + `"3.9"`).

#### `GET /ci-pipeline/component/{pipeline_id}?offset=0&limit=25`

Returns `Component[]`, a **plain array** (no `total`).

---

### 6.5 Repository credentials

Credentials are scoped to a **pipeline**. Create one before connecting a repository.

#### `POST /pipelines/{pipeline_id}/repository-credentials`

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `credential_name` | string | yes | 1–255 chars; a human-readable label |
| `provider` | enum | yes | `github` \| `bitbucket` |
| `username` | string | yes | 1–500 chars |
| `pat_token` | string | yes | 1–4096 chars; stored encrypted |
| `description` | string | no | ≤ 2000 chars |
| `username_is_secret` | boolean | no | default `false`; if `true` the username is also encrypted |

```json
{
  "credential_name": "github-ci-readonly",
  "provider": "github",
  "username": "octocat",
  "pat_token": "ghp_xxx",
  "username_is_secret": true,
  "description": "CI read-only access"
}
```

Response `201`:

```json
{
  "id": "ddd44444-e21b-34d3-b789-426614174333",
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "provider": "github",
  "credential_name": "github-ci-readonly",
  "username_is_secret": true,
  "description": "CI read-only access",
  "created_at": "2026-09-30T10:33:00.000000Z"
}
```

- The PAT and username are **never returned**. Use a password input for `pat_token` and clear it after submitting.
- The PAT is **not validated here**. It is checked when you connect a repository.
- Save `id`. That UUID is the `credential_id` for the next call, **not** `credential_name`.

Errors: `404` (pipeline), `422`, `503 CREDENTIAL_ENCRYPTION_NOT_CONFIGURED`.

#### `GET /pipelines/{pipeline_id}/repository-credentials` → `Page<Credential>`

Use this to show a "select existing credential" dropdown, filtered by the selected provider.

---

### 6.6 Repositories

#### `POST /pipelines/{pipeline_id}/repositories`

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `provider` | enum | yes | Must match the credential's provider |
| `credential_id` | UUID | yes | A credential of **this** pipeline |
| `repository_url` | string | yes | See URL rules below |

**URL rules** (worth checking on the client too):
- `https://` only
- host is exactly `github.com` (GitHub) or `bitbucket.org` (Bitbucket)
- path is exactly `/<owner-or-workspace>/<repo>` (a trailing `.git` is allowed)
- no port, query string, fragment or embedded `user:pass@`

```json
{
  "provider": "github",
  "credential_id": "ddd44444-e21b-34d3-b789-426614174333",
  "repository_url": "https://github.com/lohiya/frontend-app"
}
```

The backend calls GitHub/Bitbucket **synchronously** to validate access, so
show a loading state. Response `201`:

```json
{
  "id": "ccc33333-e21b-34d3-b789-426614174222",
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "provider": "github",
  "external_id": "987654321",
  "full_name": "lohiya/frontend-app",
  "default_branch": "main",
  "repository_url": "https://github.com/lohiya/frontend-app",
  "credential_id": "ddd44444-e21b-34d3-b789-426614174333",
  "description": "Repository description from GitHub",
  "created_at": "2026-09-30T10:35:12.056000Z"
}
```

| Error | Show the user |
| :--- | :--- |
| `404 NOT_FOUND` | Pipeline missing, or credential missing / belongs to another pipeline |
| `422 DOMAIN_VALIDATION_ERROR` | `message` is user-friendly: provider mismatch, invalid URL, "Credentials are invalid or cannot access this repository", etc. |
| `409 CONFLICT` | "Repository is already connected to this pipeline" |
| `503 GIT_PROVIDER_UNAVAILABLE` | "GitHub/Bitbucket is unreachable. Try again." |

#### `GET /pipelines/{pipeline_id}/repositories` → `Page<Repository>`
#### `GET /repositories/{repository_id}` → `Repository`

Tip: pre-fill `source_branch` for runs with `repository.default_branch`.

#### `GET /repositories/{repository_id}/branches`

Returns a plain `string[]` of branch names for a previously validated repository.
The backend uses the repository's saved credential and fetches all provider pages;
the frontend does not send a PAT. Show a loading state while GitHub or Bitbucket
responds. Errors include `404 NOT_FOUND` for a missing repository,
`422 DOMAIN_VALIDATION_ERROR` for provider rejection, and
`503 GIT_PROVIDER_UNAVAILABLE` when the provider cannot be reached.

Example response:

```json
["main", "develop", "release/1.0"]
```

---

### 6.7 CI pipeline triggers

#### `GET /ci-pipeline/triggers/options?provider=github`

Returns the values for the trigger selector. Pass the selected repository's
provider to receive only content types supported by that provider. GitHub
supports JSON and URL-encoded form payloads; Bitbucket supports JSON.

```json
{
  "trigger_types": ["push", "pull_request", "webhook", "manual", "schedule"],
  "content_types": ["application/json", "application/x-www-form-urlencoded"]
}
```

For `provider=bitbucket`, `content_types` is `["application/json"]`. If provider
is omitted, the response includes all supported content type choices.

#### `POST /ci-pipeline/triggers/create`

The selected repository must belong to the specified pipeline. On save, the backend
fetches the repository's branches using its saved credentials and rejects the
configuration if the selected branch is not present. For webhook triggers, the
backend also requires an absolute HTTPS URL with a hostname and rejects embedded
credentials and URL fragments. This is URL-format validation only: it does not
test endpoint reachability or register a webhook with GitHub/Bitbucket.

| Field | Type | Required | Rules |
| :--- | :--- | :--- | :--- |
| `pipeline_id` | UUID | yes | Existing pipeline |
| `repository_id` | UUID | yes | Validated repository belonging to this pipeline |
| `trigger_type` | enum | yes | `push` \| `pull_request` \| `webhook` \| `manual` \| `schedule` |
| `branch` | string | yes | 1–255 chars after trimming |
| `webhook_name` | string | no | ≤ 255 chars; required for `webhook` |
| `webhook_url` | string | no | ≤ 1024 chars; required for `webhook` |
| `secret_token` | string or null | no | ≤ 4096 chars; encrypted at rest, never returned |
| `content_type` | enum | no | `application/json` (all providers) or `application/x-www-form-urlencoded` (GitHub only); defaults to JSON |
| `enabled` | boolean | no | Defaults to `true` |

```json
{
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "repository_id": "ccc33333-e21b-34d3-b789-426614174222",
  "trigger_type": "webhook",
  "branch": "main",
  "webhook_name": "github-webhook",
  "webhook_url": "https://ci.example.com/api/webhooks/pipeline/123",
  "secret_token": "optional-secret",
  "content_type": "application/x-www-form-urlencoded",
  "enabled": true
}
```

Response `201` returns a `PipelineTriggerCreateResponse`, including
`secret_configured` and this validation result, but never the secret value:

```json
{
  "validation": {
    "repository_access_validated": true,
    "branch_exists": true,
    "webhook_url_format_validated": true
  }
}
```

For non-webhook triggers, `webhook_url_format_validated` is `null`. Errors:
`404 NOT_FOUND` if the pipeline or repository is missing or the repository
belongs to another pipeline; `422 DOMAIN_VALIDATION_ERROR` if the selected branch
does not exist, or webhook name/URL is invalid; `503 GIT_PROVIDER_UNAVAILABLE`
if GitHub/Bitbucket cannot validate repository access; and
`503 CREDENTIAL_ENCRYPTION_NOT_CONFIGURED` if a secret is supplied but encryption
is not configured.

#### `GET /ci-pipeline/triggers/{pipeline_id}?offset=0&limit=25`

Returns the pipeline's saved `PipelineTrigger[]` as a plain array (not a page
envelope). The optional pagination parameters accept `offset` ≥ 0 and `limit`
from 1 to 100. Each entry includes its configured branch, event, webhook settings,
enabled state and `secret_configured` flag; the secret itself is never returned.

---

### 6.8 Pipeline config versions

A config version is an **immutable** snapshot of the pipeline's stages and steps.
Publishing one makes it the pipeline's `current_config_version_id`. To edit,
publish a new version (`version` increments 1, 2, 3, ...).

#### `POST /pipelines/{pipeline_id}/config-versions`

```json
{
  "definition_mode": "STANDARD_TEMPLATE",
  "schema_version": "1",
  "configuration": {
    "stages": [
      {
        "id": "build",
        "name": "Build",
        "order": 1,
        "depends_on": [],
        "steps": [
          {
            "id": "install",
            "name": "Install deps",
            "order": 1,
            "operation": { "type": "command", "argv": ["npm", "ci"], "timeout_seconds": 600 }
          },
          {
            "id": "compile",
            "name": "Compile",
            "order": 2,
            "depends_on": ["install"],
            "operation": { "type": "command", "argv": ["npm", "run", "build"] }
          }
        ]
      },
      {
        "id": "test",
        "name": "Test",
        "order": 2,
        "depends_on": ["build"],
        "steps": [
          { "id": "unit", "name": "Unit tests", "order": 1,
            "operation": { "type": "command", "argv": ["npm", "test"], "working_directory": "." } }
        ]
      }
    ]
  }
}
```

Configuration rules (a violation returns `422 DOMAIN_VALIDATION_ERROR`, and the
message names the path, e.g. `stages[0].steps[1].operation.argv must be a list`):

- `stages`: required, non-empty list
- Each stage: `id` (string), `name` (string), `order` (integer), `steps` (non-empty list); `depends_on` is an optional string array of **stage ids**
- Each step: `id`, `name`, `order`, `operation`; `depends_on` is an optional string array of **step ids in the same stage**
- `operation.type` must be `"command"`; `argv` is a non-empty array of non-empty strings; `working_directory` is an optional string; `timeout_seconds` is an optional positive integer
- IDs and orders must be unique, dependencies must exist, and there can be no self-references or cycles
- Stage and step names have no special meaning. The engine only follows the DAG.

Other errors:
- `409 CONFLICT`: an identical configuration (same JSON content) was already published for this pipeline
- `422 UNSUPPORTED_OPERATION`: `definition_mode: "ADVANCED_DEVOPS_YAML"` is not supported yet
- `422 VALIDATION_ERROR`: `configuration` is empty or missing

Response `201` → `ConfigVersion` (includes `version`, `content_hash` and the normalized `configuration`).

#### `GET /pipelines/{pipeline_id}/config-versions` → `Page<ConfigVersion>` (version history)
#### `GET /pipeline-config-versions/{id}` → `ConfigVersion`
#### `GET /pipeline-config-versions/{id}/resolved-definition` → `ResolvedDefinition`

The resolved definition is the backend-validated, ordered DAG. Use it to
**render the pipeline graph** (stages as columns, `depends_on` as edges).
Operations come back as `{ "kind": "CONTROLLED_COMMAND", "argv": [...], ... }`.

---

### 6.9 Runs

#### Run lifecycle

```
PENDING → QUEUED → RUNNING → PASSED | FAILED | BLOCKED | CANCELLED
```

Stages and steps use the same `ExecutionStatus`. Steps or stages that can't
run because a dependency failed end up `BLOCKED` or `SKIPPED`.
Terminal statuses: `PASSED`, `FAILED`, `BLOCKED`, `CANCELLED`, `SKIPPED`.

Suggested badge colors: `PENDING`/`QUEUED` grey · `RUNNING` blue (spinner) ·
`PASSED` green · `FAILED` red · `BLOCKED` orange · `CANCELLED`/`SKIPPED` muted ·
`WAITING_APPROVAL` yellow.

#### `POST /pipelines/{pipeline_id}/runs`

All fields are optional. Send `{}` to run the current config.

```json
{
  "source_branch": "main",
  "source_commit": "a1b2c3d",
  "trigger_type": "manual",
  "triggered_by": "jane@example.com"
}
```

Response `201` → `Run` with `status: "PENDING"` and every stage and step
already created (all `PENDING`), so you can render the full tree right away.

Errors:
- `404`: pipeline (or `config_version_id`) not found
- `409 OPERATION_NOT_READY`: the pipeline has no published config. Prompt the user to publish one.
- `409 CONFLICT`: `config_version_id` belongs to another pipeline

#### `POST /runs/{run_id}/execute`

Starts execution. **This request does not return until the whole run
finishes**, which can take minutes. Its response is the final `Run`.

To show live progress, fire `execute` without awaiting it in the UI, and poll
`GET /runs/{run_id}` every 1–2 s. The backend saves a checkpoint after each
step, so polling shows `RUNNING` stages and steps and their logs as they finish.

```ts
async function runWithProgress(runId: string, onUpdate: (r: Run) => void) {
  const exec = api.executeRun(runId);           // long request
  let done = false;
  exec.finally(() => (done = true));
  while (!done) {
    await new Promise((r) => setTimeout(r, 1500));
    try { onUpdate(await api.getRun(runId)); } catch { /* ignore transient errors */ }
  }
  onUpdate(await exec);                          // final state (throws on API error)
}
```

Errors: `404`, `409 ILLEGAL_STATE_TRANSITION` (run already executed, so only
call execute on `PENDING` runs), `409 OPERATION_NOT_READY` (executor not
configured on the server), `422 UNSUPPORTED_OPERATION`.

#### `GET /pipelines/{pipeline_id}/runs` → `Page<RunSummary>` (run history, newest first; no `stages`)
#### `GET /runs/{run_id}` → `Run` (full tree: stages → steps with logs)
#### `GET /runs/{run_id}/stages` → `Page<StageRunSummary>` (ordered by stage `order`)
#### `GET /runs/{run_id}/stages/{stage_definition_id}` → `StageRun`
#### `GET /runs/{run_id}/stages/{stage_definition_id}/steps/{step_definition_id}` → `StepRun`

`stage_definition_id` and `step_definition_id` are the **string ids from the
config** (e.g. `build`, `install`), not UUIDs. URL-encode them.

Step logs: `stdout` and `stderr` are full strings. Render them in a `<pre>` with
monospace font. `exit_code`, `duration_seconds`, `started_at` and `finished_at`
are `null` until the step runs.

`counters` (on runs and stages) give ready-made numbers for progress bars, e.g.
`completed_stages / total_stages`.

---

## 7. Suggested screens and the calls they need

| Screen | Calls |
| :--- | :--- |
| Projects list | `listProjects` (show `status` badge, `pipelines.length`) |
| Create project | `createProject` → handle `409` inline on the name field |
| Project detail | `getProject` (pipelines are included) |
| Create pipeline | `createPipeline` |
| Pipeline overview | `getPipeline`, `listComponents`, `listRepositories`, `listRuns` |
| Component setup | `componentOptions` → `createComponent` |
| Connect repo | `listCredentials` / `createCredential` → `createRepository` |
| Trigger setup | `listBranches` → `triggerOptions` → `createTrigger` / `listTriggers` |
| Pipeline editor | `listConfigVersions`, `getResolvedDefinition`, `publishConfig` |
| Run history | `listRuns` |
| Run detail / logs | `getRun` (poll while not terminal), `getStep` for one step's logs |

---

## 8. Quick test with curl

```bash
B=http://localhost:8000/api/v1
P=$(curl -s -X POST $B/projects -H 'Content-Type: application/json' -d '{"name":"Demo"}' | jq -r .id)
PL=$(curl -s -X POST $B/projects/$P/pipelines -H 'Content-Type: application/json' -d '{"name":"CI pipeline"}' | jq -r .id)
curl -s -X POST $B/pipelines/$PL/config-versions -H 'Content-Type: application/json' \
  -d '{"configuration":{"stages":[{"id":"s1","name":"Hello","order":1,"steps":[{"id":"t1","name":"echo","order":1,"operation":{"type":"command","argv":["python","--version"]}}]}]}}'
R=$(curl -s -X POST $B/pipelines/$PL/runs -H 'Content-Type: application/json' -d '{}' | jq -r .id)
curl -s -X POST $B/runs/$R/execute | jq '.status, .stages[0].steps[0].stdout'
```
