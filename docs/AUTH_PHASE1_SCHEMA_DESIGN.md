# Orvion AI authentication and tenancy schema design

> **Status (2 December 2026): Historical Phase 1 design.** The opening statement
> below describes this design phase, not the current backend. The repository now
> contains identity migrations beginning with `2d7f9a4c6b81`, authenticated
> `/auth` routes, organization invitations, workspace selection, scoped access,
> and additional IAM migrations through `b8f3c6d1a724`. Check the current
> migrations and `app/auth/`, `app/api/v1/identity.py`, and
> `app/api/v1/access.py` before using this as an implementation guide. Database
> migration and deployment status are environment-specific.

At the time of this design, no migration was included and no endpoint was
authenticated by this phase.

## OIDC browser flow

Use Authorization Code with PKCE (`S256`), unpredictable `state` and `nonce`, and
strict issuer, audience, signature, expiry, and nonce validation. The callback
creates an opaque server-side session. The browser receives only a `Secure`,
`HttpOnly`, `SameSite=Lax`, `__Host-` cookie. Provider access, ID, and refresh
tokens remain encrypted server-side. State-changing requests require CSRF
protection. Configuration is fail-closed whenever authentication is enabled.

## Proposed tables

- `identity.organizations`: UUID, unique slug, display name, lifecycle status,
  created/updated timestamps.
- `identity.users`: UUID, verified issuer + subject unique pair, normalized email,
  display name, status, last login, created/updated timestamps.
- `identity.organization_memberships`: organization/user pair, role, status,
  invited/created/updated timestamps. Unique per organization and user.
- `identity.sessions`: opaque identifier digest, user, active organization,
  encrypted provider-token envelope where required, CSRF digest, expiry,
  revocation, client metadata, created/last-seen timestamps.
- `identity.service_principals`: organization, name, status, credential digest or
  workload-identity subject, allowed scopes, created/rotated timestamps.
- `identity.audit_events`: organization, actor type/id, action, resource type/id,
  decision, sanitized metadata, request correlation, immutable timestamp.
- `oltp.projects.organization_id`: nullable UUID foreign key during migration;
  becomes non-null only after reviewed ownership backfill.

Pipelines inherit the project organization. Runs inherit the pipeline/project
organization, and stages, steps, logs, reports, and artifacts inherit the run.
Authorization queries must begin with the verified session organization and join
through this chain. Client-supplied organization IDs are filters, never identity.

## Migration and rollout

1. Add identity schema/tables and nullable project ownership in a reversible
   migration; do not backfill automatically.
2. Inventory legacy projects and require an administrator-approved ownership map.
   Quarantine ambiguous rows rather than assigning an arbitrary tenant.
3. Backfill descendants from verified project ownership and validate counts.
4. Introduce audit-only authorization telemetry, then protect read endpoints,
   downloads, writes, and execution endpoints in controlled stages.
5. Issue least-privilege service identities to workers before enforcing run access.
6. Make project ownership non-null only after the orphan report is empty.

## Required security tests before activation

Cover unauthenticated and invalid-token denial; cross-tenant denial for projects,
pipelines, runs, logs, reports, and artifact content/downloads; role and
project-level permissions; authorized-only aggregates; CSRF, expiry and revocation;
server-side report redaction; audit events; and explicitly authorized worker flows.
No role, including platform administrator, receives tenant data access implicitly.
