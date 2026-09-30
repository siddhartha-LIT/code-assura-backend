# API Integration Guide: Projects & Pipelines

This document provides the necessary details for frontend developers to integrate the Project Creation and Pipeline Creation APIs from the DevSecOps Backend.

All endpoints are relative to the base URL of your API (e.g., `http://localhost:8000/v1`).

---

## 1. Project Creation API

Creates a new project in the system.

- **Endpoint:** `/projects`
- **Method:** `POST`
- **Success Status Code:** `201 Created`

### Request Payload (`ProjectCreateRequest`)

| Field | Type | Description | Constraints |
| :--- | :--- | :--- | :--- |
| `name` | `string` | The name of the project. | **Required**. Max 200 characters. Strips whitespace. |
| `description` | `string` | A description of the project. | Optional. Defaults to `""`. Max 2000 characters. |

**Example Request:**
```json
{
  "name": "Frontend E-Commerce App",
  "description": "Web application for the retail division."
}
```

### Response Payload (`ProjectDetailResponse`)

**Example Response:**
```json
{
  "id": "123e4567-e89b-12d3-a456-426614174000",
  "name": "Frontend E-Commerce App",
  "description": "Web application for the retail division.",
  "created_at": "2026-09-30T10:25:12.056Z"
}
```

---

## 2. Pipeline Creation API

Creates a new pipeline under a specific repository. 

> [!IMPORTANT]
> The repository must already exist, and you will need its `repository_id` (UUID) to create a pipeline.

- **Endpoint:** `/repositories/{repository_id}/pipelines`
- **Method:** `POST`
- **Success Status Code:** `201 Created`

### Path Parameters

| Field | Type | Description |
| :--- | :--- | :--- |
| `repository_id` | `UUID` | **Required**. The unique identifier of the repository where the pipeline will be created. |

### Request Payload (`PipelineCreateRequest`)

| Field | Type | Description | Constraints |
| :--- | :--- | :--- | :--- |
| `name` | `string` | The name of the pipeline. | **Required**. Max 500 characters. Strips whitespace. |
| `description` | `string` | A description of the pipeline. | Optional. Defaults to `""`. Max 2000 characters. |

**Example Request:**
```json
{
  "name": "Production Deploy Pipeline",
  "description": "Deploys the main branch to the production environment."
}
```

### Response Payload (`PipelineDetailResponse`)

**Example Response:**
```json
{
  "id": "987e6543-e21b-34d3-b789-426614174111",
  "repository_id": "123e4567-e89b-12d3-a456-426614174000",
  "name": "Production Deploy Pipeline",
  "description": "Deploys the main branch to the production environment.",
  "current_config_version_id": null,
  "created_at": "2026-09-30T10:35:12.056Z"
}
```

---

## Error Handling

If a request fails, the API will typically respond with standard HTTP error codes. You should handle these appropriately in the frontend:
- **`400 Bad Request`**: Validation error (e.g., missing required fields, exceeding character limits). The body will contain standard FastAPI validation error details.
- **`422 Unprocessable Entity`**: Request body format is invalid or missing entirely.
- **`404 Not Found`**: In the case of the Pipeline Creation API, if the provided `repository_id` does not exist.
- **`500 Internal Server Error`**: Something went wrong on the backend.
