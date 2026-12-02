# Frontend and backend integration handoff

Reviewed 2 December 2026. The current frontend Git revision was not inspected or matched to the Azure image in this review; this file records the backend contracts that the frontend must integrate with.

1. Use the matching backend's OpenAPI document and `app/schemas/` to generate request/response types. The old anonymous Build-only examples are obsolete.
2. Start and inspect OIDC sessions through `/auth/login`, `/auth/callback`, `/auth/session/me`; support pending workspace selection and send `X-CSRF-Token` on unsafe requests.
3. Treat organization and permission data from the server as authoritative. Handle 401, 403, 404, 409 and 422 without assuming hidden buttons are security controls.
4. Start executable runs with `POST /api/v1/pipelines/{pipeline_id}/local-runs`. Render the resolved backend topology, statuses and log cursor from `/runs/{run_id}` and `/runs/{run_id}/logs`.
5. Use project delivery APIs for release bundles, environment configuration, deployment actions, approvals and QA evidence. Show runtime readiness and blockers returned by the backend; do not infer success from an Azure application shell.
6. Verify frontend forms and navigation for identity, scoped access and governance against the deployed API and image revision.

The CodeAssura DEV backend/frontend Container Apps were active and healthy, scaled to zero during the 2 December 2026 Azure inspection. Their image-to-Git mapping and frontend E2E behavior were not verified. See [frontend API guide](../FRONTEND_API_INTEGRATION.md) and [current status](../CURRENT_STATUS.md).
