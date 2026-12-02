# Phase 5 authentication rollout readiness

> **Historical inventory (18 October 2026).** Project counts, ownership state,
> and the statement that organization switching is absent must not be used as
> current facts. The backend now has workspace selection and organization
> switching routes. Re-run the inventory against the intended database before
> any rollout decision; see [current status](CURRENT_STATUS.md).

Generated from a read-only local database inventory on 2026-10-18. No ownership was assigned. Every proposed owner remains **operator review required**.

## Legacy ownership inventory

All 20 projects are currently unowned (`organization_id IS NULL`), covering 25 pipelines and 73 runs. They correctly remain inaccessible to tenant users.

| Project | Pipelines | Runs | Repository evidence | Proposed organization |
|---|---:|---:|---|---|
| SDLC-AI | 1 | 3 | siddhartha-LIT/BI-BACKEND | Review required |
| Outlet-ai | 2 | 5 | siddhartha-LIT/medicalai-backend | Review required |
| PHARMA-AI | 2 | 0 | None | Review required |
| OUTlet | 2 | 7 | siddhartha-LIT/medicalai-backend | Review required |
| agvregbe | 1 | 0 | None | Review required |
| vision-ai | 1 | 0 | None | Review required |
| medicalai | 1 | 0 | None | Review required |
| Pharma AI | 1 | 1 | None | Review required |
| string | 0 | 0 | None | Review required |
| sai | 0 | 0 | None | Review required |
| QAOPS | 1 | 0 | None | Review required |
| PHARMA-AIIIIII | 5 | 31 | siddhartha-LIT/pharma-backend-sdlctest | Review required |
| DevOps | 1 | 0 | None | Review required |
| Teams | 1 | 3 | siddhartha-LIT/pharma-backend-sdlctest | Review required |
| BI-project | 3 | 12 | siddhartha-LIT/bi-backend-live | Review required |
| QAOPS-AI | 1 | 11 | siddhartha-LIT/bi-backend-live | Review required |
| f | 1 | 0 | None | Review required |
| kirana-project | 0 | 0 | None | Review required |
| vision | 0 | 0 | None | Review required |
| orvioin-AI | 1 | 0 | None | Review required |

Repository similarity is evidence for review, not proof of tenant ownership. An operator must identify the legal organization, confirm each project/repository relationship, record approval, then perform a separately reviewed backfill.

## Staging activation checklist

- Keep `AUTH_ENABLED=false` until the checklist and ownership review are complete.
- Configure `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, optional `OIDC_AUDIENCE`, and `OIDC_SCOPES`; validate discovery and JWKS against the chosen provider.
- Register the exact HTTPS callback (`OIDC_REDIRECT_URI`) and logout destination. Set `AUTH_POST_LOGIN_REDIRECT` and `AUTH_POST_LOGOUT_REDIRECT` to the staging frontend origin.
- Keep `AUTH_COOKIE_SECURE=true`; terminate TLS end-to-end, allow credentials only from the exact staging frontend in `CORS_ORIGINS`, and retain HttpOnly session plus strict CSRF cookie/header handling.
- Provision active users and exactly one active organization membership per user before login. The current resolver rejects multiple memberships; no organization-switch API exists.
- Projects, pipelines, repositories, triggers, runs, logs, reports and artifacts inherit project tenancy. Public option/health routes expose no tenant data.
- GitHub webhooks remain non-browser ingress: require the configured per-trigger HMAC secret and verify the pipeline/trigger/repository binding and replay controls before staging.
- Background execution currently inherits an already-authorized run. Introduce scoped service principals before exposing any independent machine-to-machine API; never reuse browser sessions.
- Activate only after frontend and backend share an HTTPS origin policy, the 20 legacy decisions are approved, auth regression tests pass against PostgreSQL, and rollback is documented.
