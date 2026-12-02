# Authentication and tenancy schema

Current source review: 2 December 2026. This file retains its Phase 1 filename for existing links; it describes the implemented schema rather than the original proposal. Database migration state in a specific environment must be checked separately.

## Owned data

`app/models/identity.py` defines organizations, users, organization memberships, teams, team memberships, role definitions, access grants, invitations, sessions, pending identity sessions, identity claims, OIDC authorization requests, throttle buckets, service principals, demo credentials, and audit events. These tables live in the PostgreSQL `identity` schema. Projects carry an organization owner in `oltp`; repository and run access is checked through their project/pipeline ancestry.

One Alembic history covers the backend-owned schemas. `python -m alembic.config heads` reported `b8f3c6d1a724` in the project environment at this review. Migrations include the original identity foundation `2d7f9a4c6b81`, shared throttling `e4b9a62f013d`, invitations `a9e1c7b2d640`, pending sessions `c3b8e1a5f902`, scoped access `f2d6a8c4b917`, and demo credentials `b8f3c6d1a724`. Confirm the revision on the target database before enabling dependent features.

## Browser flow and authorization

`app/auth/routes.py` implements login, callback, invitation start, workspace discovery and selection, session introspection, and logout. OIDC state and sessions are stored in PostgreSQL. `app/auth/dependencies.py` resolves the session, checks CSRF for unsafe methods, requires active membership, and enforces tenant and permission boundaries. `app/api/v1/identity.py` and `access.py` provide organization administration and scoped access APIs.

Email is a delivery and display attribute; invitation redemption and access decisions use verified identity claims and stored organization state. Session expiry, activity, revocation, and organization switching are handled by the auth store. The actual live OIDC provider, secrets, feature flags, and applied migration revision are deployment settings, not facts implied by this source tree.

## Configuration and verification

`.env.example` defaults `AUTH_ENABLED=false`, `AUTH_THROTTLE_ENABLED=false`, and `DEMO_AUTH_ENABLED=false`; demo auth is prohibited in production configuration. Set an approved OIDC issuer/client/callback and HTTPS cookie policy before enabling browser auth. Run the auth unit tests and isolated PostgreSQL tests, then verify login, logout, invitation redemption, switching, CSRF denial, and cross-tenant denial against the intended staging environment. See [current source and Azure DEV status](CURRENT_STATUS.md) for what has actually been observed.
