# Frontend and API integration

Reviewed against backend routes on 2 December 2026. This is the current integration entry point for developers. The exact request/response schemas are the Pydantic models in `app/schemas/` and the OpenAPI document from the **matching backend image**; avoid copying payloads from old examples.

## Base paths and session

The API prefix is `/api/v1`. `/health` and `/ready` are service checks. Browser authentication routes are under `/auth` when `AUTH_ENABLED=true`. Start OIDC with `GET /auth/login`; the provider returns to `GET /auth/callback`. Use `GET /auth/session/me` for the current principal, organization and effective permissions. `GET /auth/workspaces` and `POST /auth/workspaces/{organization_id}/select` support pending or active organization selection. `POST /auth/logout` ends a session.

The session cookie is HttpOnly. The readable `orvion_csrf` cookie supplies the value for `X-CSRF-Token` on unsafe methods; send requests with credentials and the approved origin. The backend applies active-membership, tenant and permission checks even when frontend buttons are hidden. An auth-disabled backend is not a public bypass for protected routes. Pending identity sessions do not grant project access.

| Response | Client behavior |
| --- | --- |
| `401` | Start or renew login; do not replay an unsafe request without a fresh CSRF token |
| `403` | Show access denied for the selected organization/resource |
| `404` | Treat inaccessible or missing tenant resources the same |
| `409` | Show a specific conflict, such as duplicate/last-owner or stale state |
| `422` | Show validation errors using the returned field detail |

## Main route groups

| Area | Representative paths | Source router |
| --- | --- | --- |
| Projects and pipelines | `/projects`, `/projects/{project_id}/pipelines`, `/pipelines/{pipeline_id}` | `projects.py`, `pipelines.py` |
| Repository credentials and connections | `/pipelines/{pipeline_id}/repository-credentials`, `/pipelines/{pipeline_id}/repositories`, `/repositories/{repository_id}/branches` | `repositories.py` |
| Runs and logs | `/pipelines/{pipeline_id}/local-runs`, `/pipelines/{pipeline_id}/runs`, `/runs/{run_id}`, `/runs/{run_id}/logs` | `runs.py` |
| Project delivery | `/projects/{project_id}/release-bundles`, `/projects/{project_id}/cd-configurations`, `/projects/{project_id}/deployments` | `project_delivery.py` |
| Azure connections and bindings | `/azure/...` | `azure.py` |
| Governance | `/governance/...` | `governance.py` |
| Organization and IAM | `/identity/platform/organizations`, `/identity/organizations/{organization_id}/...`, `/identity/organizations/{organization_id}/access/...` | `identity.py`, `access.py` |
| Security, releases, monitoring and performance | `/security/...`, `/releases/{release_id}`, `/monitoring/...`, `/projects/{project_id}/performance/...` | corresponding routers in `app/api/v1/` |

`app/api/v1/router.py` is the complete route inventory. Build API types from the live OpenAPI document or the source schema for the image being deployed; a local newer branch can differ from Azure DEV.

## Run UI contract

A new executable run uses `POST /api/v1/pipelines/{pipeline_id}/local-runs` with the schema in `app/schemas/runs.py`. The API resolves an immutable source commit and definition, creates a run, and enqueues a durable job. Poll `GET /api/v1/runs/{run_id}` for state. Read logs with `GET /api/v1/runs/{run_id}/logs?after_sequence=<cursor>&limit=<n>` and advance using `next_sequence`. Render actual groups, stages, steps and terminal state from the response; an old Build-only placeholder is not the current pipeline.

## Deployment boundary

Azure DEV has active CodeAssura backend/frontend Container App revisions, scaled to zero when inspected on 2 December 2026. Their image digests were observed, but no Git commit-to-image mapping or live frontend API smoke test was verified. Pair frontend and backend commits and test their authenticated flows before distributing a deployment URL. See [current status](CURRENT_STATUS.md).
