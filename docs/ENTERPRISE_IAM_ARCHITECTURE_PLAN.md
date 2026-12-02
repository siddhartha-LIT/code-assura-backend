# Enterprise IAM implementation and rollout

Reviewed against backend source on 2 December 2026. This file supersedes the original Batch 0 proposal in the working tree; the earlier decision record remains available in Git history.

## Implemented in source

| Capability | Main implementation |
| --- | --- |
| OIDC login, session and workspace selection | `app/auth/routes.py`, `flow.py`, `stores.py`, `sessions.py` |
| Organization members, invitations and identity claims | `app/api/v1/identity.py`, `app/auth/invitations.py`, `memberships.py`, `claims.py` |
| Role catalog, teams, grants and effective access | `app/api/v1/access.py`, `app/auth/scoped_access.py`, `permissions.py` |
| Shared login/callback throttling | `app/auth/throttle.py`, migration `e4b9a62f013d` |
| Demo credentials for controlled development | `app/auth/demo.py`, migration `b8f3c6d1a724` |
| Database models and audit | `app/models/identity.py`, `app/auth/stores.py` |

The corresponding migrations are additive and end at source head `b8f3c6d1a724` at this review. Code presence does not prove that they were applied in Azure DEV or that the frontend uses every route.

`app/models/identity.py` defines organizations, users, memberships, teams,
role definitions, grants, invitations, active and pending sessions, identity
claims, OIDC authorization requests, throttle buckets, demo credentials,
service principals, and audit events in the `identity` schema. Projects carry
their organization owner in `oltp`.

## Access rules

An authenticated principal is bound to an active organization membership. API dependencies check tenant ownership and permissions. Component and environment grants are additional scopes for applicable actions. Platform administrator authority is distinct from customer project access. Invitation tokens are single-use and expire; email alone does not grant membership. Unsafe browser requests need a CSRF token.

## Rollout checks

1. Compare the deployed image's Git revision and migration head with this source; do not assume the latest branch is live.
2. Verify the target database revision, backups, OIDC issuer/client/redirect, secure cookies, and trusted proxy configuration.
3. Confirm `AUTH_ENABLED` and optional throttle/demo settings in the deployment without exposing secret values. Demo auth must remain disabled in production.
4. Test existing and invited users, multi-organization selection, session revocation, last-owner protection, scoped grants, and cross-tenant denial in the target environment.
5. Confirm frontend routes, error states, and administrator screens against the deployed API. Record approval and evidence before enabling customer access.

Azure DEV backend/frontend Container Apps exist, but their live IAM settings and image-to-commit mapping were not verified in the [current status review](CURRENT_STATUS.md). SCIM, SAML, additional providers, and a full customer rollout are separate capabilities and should not be inferred from these routes.
