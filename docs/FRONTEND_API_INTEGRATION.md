# API Integration Guide: Projects, Pipelines & Repositories

This document provides the necessary details for frontend developers to integrate the step-by-step creation flow for Projects, Pipelines, and Repositories in the DevSecOps Backend.

## Hierarchy

```
Project → Pipeline → Repository
```

A **Project** contains **Pipelines**, and each **Pipeline** contains **Repositories**.

In your wizard-like interface, you will call these three endpoints sequentially:
1. Create the Project
2. Create the Pipeline (linked to the Project)
3. Create the Repository (linked to the Pipeline)

All endpoints are relative to the base URL of your API (e.g., `http://localhost:8000/v1`).

---

## Step 1. Create Project

- **Endpoint:** `POST /projects`
- **Status Code:** `201 Created`

### Request

| Field | Type | Required | Constraints |
| :--- | :--- | :--- | :--- |
| `name` | `string` | Yes | Max 200 chars. Strips whitespace. |
| `description` | `string` | No | Defaults to `""`. Max 2000 chars. |

```json
{
  "name": "Frontend E-Commerce App",
  "description": "Web application for the retail division."
}
```

### Response

> Save the `id` — you'll need it as `project_id` in Step 2.

```json
{
  "id": "aaa11111-e89b-12d3-a456-426614174000",
  "name": "Frontend E-Commerce App",
  "description": "Web application for the retail division.",
  "created_at": "2026-09-30T10:25:12.056Z",
  "pipelines": []
}
```

---

## Step 2. Create Pipeline

- **Endpoint:** `POST /projects/{project_id}/pipelines`
- **Status Code:** `201 Created`

### Path Parameters

| Field | Type | Description |
| :--- | :--- | :--- |
| `project_id` | `UUID` | The project ID from Step 1. |

### Request

| Field | Type | Required | Constraints |
| :--- | :--- | :--- | :--- |
| `name` | `string` | Yes | Max 500 chars. Strips whitespace. |
| `description` | `string` | No | Defaults to `""`. Max 2000 chars. |

```json
{
  "name": "Production Deploy Pipeline",
  "description": "Deploys the main branch to production."
}
```

### Response

> Save the `id` — you'll need it as `pipeline_id` in Step 3.

```json
{
  "id": "bbb22222-e21b-34d3-b789-426614174111",
  "project_id": "aaa11111-e89b-12d3-a456-426614174000",
  "name": "Production Deploy Pipeline",
  "description": "Deploys the main branch to production.",
  "current_config_version_id": null,
  "created_at": "2026-09-30T10:30:12.056Z"
}
```

---

## Step 2a. Configure a CI Pipeline Component

After creating a project pipeline named `CI pipeline`, configure its first component:

- **Endpoint:** `POST /ci-pipeline/component/create`
- **Status Code:** `201 Created`
- **Options:** `GET /ci-pipeline/component/options`

Use the pipeline `id` from Step 2 as `pipeline_id`.

```json
{
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "component": "backend",
  "language": "python",
  "framework": "FastAPI",
  "artifact_type": "oci_container"
}
```

The options endpoint returns enum-backed values for `component`, `language`, and `artifact_type`, including the supported component/language combinations. Currently, `backend` supports `python` and `java`; `frontend` supports `react`. Incompatible selections return `422 DOMAIN_VALIDATION_ERROR`. `framework` is a required non-empty string.

The create response contains the saved component's `id`, `pipeline_id`, selections, framework, and `created_at`. To retrieve saved components, call `GET /ci-pipeline/component/{pipeline_id}`.

## Step 3. Create Repository

- **Endpoint:** `POST /pipelines/{pipeline_id}/repositories`
- **Status Code:** `201 Created`

### Path Parameters

| Field | Type | Description |
| :--- | :--- | :--- |
| `pipeline_id` | `UUID` | The pipeline ID from Step 2. |

### Request

| Field | Type | Required | Constraints |
| :--- | :--- | :--- | :--- |
| `provider` | `string` | Yes | e.g. "github", "gitlab". Max 500 chars. |
| `external_id` | `string` | Yes | Repo ID from the provider. Max 500 chars. |
| `full_name` | `string` | Yes | e.g. "org/repo-name". Max 500 chars. |
| `default_branch` | `string` | Yes | e.g. "main". Max 500 chars. |
| `repository_url` | `string` | No | Full URL of the repository. Max 500 chars. |

```json
{
  "provider": "github",
  "external_id": "987654321",
  "full_name": "lohiya/frontend-app",
  "default_branch": "main",
  "repository_url": "https://github.com/lohiya/frontend-app"
}
```

### Response

```json
{
  "id": "ccc33333-e21b-34d3-b789-426614174222",
  "pipeline_id": "bbb22222-e21b-34d3-b789-426614174111",
  "provider": "github",
  "external_id": "987654321",
  "full_name": "lohiya/frontend-app",
  "default_branch": "main",
  "repository_url": "https://github.com/lohiya/frontend-app",
  "created_at": "2026-09-30T10:35:12.056Z"
}
```

---

## Listing APIs

### List Projects (with pipelines included)
`GET /projects?offset=0&limit=25`

### Get Single Project (with pipelines included)
`GET /projects/{project_id}`

### List Pipelines for a Project
`GET /projects/{project_id}/pipelines?offset=0&limit=25`

### List Repositories for a Pipeline
`GET /pipelines/{pipeline_id}/repositories?offset=0&limit=25`

---

## Error Handling

| Status Code | Meaning |
| :--- | :--- |
| `400` | Validation error (missing/invalid fields). |
| `404` | Parent entity not found (e.g. project_id or pipeline_id doesn't exist). |
| `409` | Conflict (e.g. duplicate project name or duplicate pipeline name in the same project). Project names are compared case-insensitively. |
| `422` | Request body format is invalid. |
| `500` | Internal server error. |

For `POST /projects`, a `409 CONFLICT` means that project name already exists in the configured repository; it is not evidence that the application is using in-memory storage. This project is configured with `USE_DATABASE=true`, so it uses the SQL repository and PostgreSQL persistence.
