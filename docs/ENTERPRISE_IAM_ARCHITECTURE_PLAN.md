# CodeAssura AI enterprise IAM — Batch 0 proposal

> **Status (2 December 2026): Original proposal with later implementation.**
> Sections describing the "current" system and future batches retain their
> 25 November 2026 planning baseline. The repository now contains migrations
> for shared throttling, invitations, pending sessions, scoped access, and demo
> credentials (`e4b9a62f013d` through `b8f3c6d1a724`), plus corresponding
> auth and identity APIs. Source presence does not confirm that migrations were
> applied, features enabled, or frontend and deployment flows verified. Review
> the current code and environment before treating a proposed batch as pending
> or complete.

Approval recorded on 25 November 2026: Batch 0 was conditionally approved;
Batch 1 could proceed, while later batches required their own review. That
approval did not itself authorize an identity migration or customer policy
assignment. This paragraph records the original decision, not today's rollout
status.

## Approved refinements for Batch 1

- Keep the existing verified issuer/subject pair as the login key. Entra tenant ID and object ID are additional verified bindings for future invitation redemption; email alone never authorizes access. Existing users remain mapped by their established issuer/subject.
- A future restricted pre-session may hold a verified identity while invitation redemption or organization selection is pending. It grants no project, component, environment or customer-data permissions and requires a separate reviewed persistence contract.
- Component and environment are independent dimensions under a project. Effective access must intersect both scopes where an action targets both, including an explicit PROD grant. A delegated administrator may grant only permissions and scopes within their own delegation boundary.
- Session and permission revocation must use shared PostgreSQL-backed state across ACA replicas. Existing PostgreSQL single-use authorization state and session revocation remain the Batch 1 baseline; no process-local replacement is permitted.
- Proposed invitation expiry is 72 hours; resend invalidates the earlier secret; delivery is manual until an approved email integration exists. Invitation workflows begin in Batch 2.
- Proposed session idle timeout is 30 minutes and maximum lifetime is eight hours. The current flow has a fixed eight-hour maximum but no idle timeout. Do not change active-session semantics until the idle-timeout storage and compatibility plan is approved.
- Existing Microsoft Entra OIDC remains the initial provider. Additional providers and SCIM are future extensions. Platform administrators receive no implicit customer access. Approval and DevGovOps SHADOW semantics remain unchanged.
- Batch 1 uses the live sign-in component, existing Inter/theme tokens and structured stdout logging. Identity audit records, operational logs, pipeline logs and DevGovOps evidence retain distinct purposes.
- Batch 1 implementation uses the existing `identity.auth_sessions.last_seen_at` and a new-session metadata marker for a 30-minute idle timeout. Older sessions keep their established absolute expiry; new sessions refresh activity at most every five minutes. The existing eight-hour cap remains.
- Shared login/callback throttling uses the additive `identity.auth_throttle_buckets` migration `e4b9a62f013d`. It is intentionally disabled until that migration is applied by separate authorization; enabling it afterwards requires `AUTH_THROTTLE_ENABLED=true` and trusted ingress CIDRs configured for the deployment. No local fallback limiter is used.

## 1. Existing foundation and confirmed gaps

| Area | Reuse | Gap |
| --- | --- | --- |
| OIDC and sessions | `app/auth/{oidc,flow,routes,stores}.py`: code flow, PKCE, nonce, state, PostgreSQL single-use state, session cookies, CSRF and logout | Callback returns one generic rejection; invitation redemption, organization choice and explicit login-error states are absent. |
| Identity | `app/models/identity.py`: organizations, issuer/subject users, membership statuses, sessions, service principals and identity audit events | `SqlIdentityResolver` requires a pre-provisioned identity and exactly one active membership; multiple organizations cannot complete login. Membership `invited` requires an existing user. |
| RBAC | `app/auth/permissions.py`, `app/auth/dependencies.py`: seven fixed roles, permission checks and tenant-bound principals | No scoped grants, teams, expiry, effective-access API or central role catalog; frontend `AuthContext.can()` special-cases owner. |
| Resources | Existing project, component, CD environment, pipeline and deployment models | No unified project/component/environment access grant or backend scope resolver. Existing environment values must remain dynamic. |
| UI | `App.tsx`, `DevOpsNavigation.tsx`, `AuthPreview`, shared brand/styles and Inter tokens | Organizations & Access is explicitly unavailable; no functional administration route. Some legacy signup/password modals exist and must not be reused as OIDC enrollment. |
| Audit | `identity.audit_events` and governance ledger | IAM mutations need consistent actor, scope, outcome and correlation logging. Governance SHADOW ledger remains separate. |

Current identity tests cover pre-provisioned login and tenant model constraints (`tests/unit/test_auth_persistence.py`, `test_identity_tenancy_models.py`, `tests/task2/test_project_authorization.py`). They do not prove invitation or multi-organization workflows.

## 2. Hierarchy and trust boundaries

`Platform → Organization → Project → Component / Environment → pipeline, release, deployment, artifact`.

Organization ID is mandatory on every customer resource and authorization query. A person can hold several organization memberships; the session is bound to exactly one selected membership. A platform administrator can provision tenants but receives no customer-data grant by default. Project and component IDs must be resolved within the selected organization. Environment is the configured string, including custom values; no fixed DEV-only permission check.

## 3. Authentication and onboarding decision

Keep the existing OIDC provider abstraction, issuer/subject identity key, state/nonce/PKCE and PostgreSQL session store. Login first verifies the provider token. If the issuer/subject is known, enumerate active memberships and require organization selection when more than one exists. Switching organization revalidates membership, rotates the session and CSRF token, invalidates the old session and refreshes frontend permissions and caches.

For a new identity, redemption requires an unexpired invitation plus a verified provider identity. The email is a delivery hint and must not by itself grant access: require an issuer-approved verified email claim **and** the invitation's bound tenant/identity requirements, or an administrator-approved stable issuer/subject binding. If Entra does not supply a usable verified email claim, fail with a clear pending-verification state; do not auto-link. Consume the invitation and create/link user + membership in one transaction using row locking and a unique pending-invitation constraint. Never expose invitation token hashes or OIDC errors to the UI. Successful callback enters organization choice or the workspace; denial shows access guidance.

Initial organization setup uses a separate platform-admin authority and an explicit first-owner invitation. No open registration, password form or automatic platform-admin tenant membership. MFA/Conditional Access stays with the IdP. Additional OIDC providers, SAML and SCIM remain extension points, not active capabilities.

## 4. Permission model and initial matrix

Permission = action; role = versioned permission set; grant = principal + role + scope + optional expiry. Resolve direct and team grants by resource ancestry, then apply explicit deny/mandatory separation rules; default deny. Existing role strings remain valid during migration. Roles below are proposed, not currently implemented.

| Built-in role | Initial authorized scope / actions |
| --- | --- |
| Platform Super Admin | Platform tenant provisioning only; customer access requires separate auditable grant |
| Organization Owner | Tenant settings, membership and owner transfer; last-owner guard |
| Organization Admin | Tenant membership and settings, excluding owner transfer and platform operations |
| Project Admin | Assigned project settings and membership grants |
| DevOps Engineer | Assigned pipelines, runners and DEV deployments; PROD by explicit environment grant |
| Developer | Assigned project read, permitted CI trigger and logs |
| QA Engineer | Assigned testing/evidence actions; no implicit deployment rights |
| Security Engineer | Scoped security findings and policy actions |
| Release Manager | Scoped release and promotion operations, subject to gates |
| Change Approver | Scoped approval decisions, subject to SoD and quorum |
| Architect / Policy Owner | Scoped architecture standards and policies |
| SRE / Operations Engineer | Scoped monitoring, incident and recovery operations |
| Risk Owner | Scoped risk and exception actions |
| Privacy Officer | Scoped data/privacy policies and evidence |
| Auditor | Scoped read-only evidence and audit |
| Viewer | Scoped read-only project overview |

No role alone bypasses resource ownership, approval SoD or policy gates. Exact permission matrix and privileged combinations require product/security approval before activating grants.

## 5. Database proposal and compatibility

Reuse `identity.organizations`, `users`, `organization_memberships`, `auth_sessions`, `service_principals`, `audit_events`, plus existing project/component/CD tables. Add only migration-managed tables needed for each batch:

1. `organization_invitations`: organization, normalized delivery address, intended issuer/subject when known, role/grant proposal, digest of single-use secret, expiry, status, inviter, accepted user and timestamps. Partial unique pending invitation per tenant/address/target; digest unique; check expiry and tenant FKs. No raw token storage.
2. `teams`, `team_memberships`, `role_definitions`, `role_permissions`, `access_grants`: tenant FKs, principal and resource scope, expiry and uniqueness/indexes. Built-in role definitions are seeded through controlled versioned migration/configuration; do not overwrite existing memberships.
3. Only if needed, `external_identities` for additional providers; current issuer/subject pair remains authoritative in Phase 1. `organization_memberships` remains the active session boundary.

Migration sequence: additive tables and indexes → dual-read compatibility for existing roles → backfill only after reviewed tenant mapping → switch authorization → optional cleanup in later approved release. Existing sessions/projects and audit records remain valid. Inspect current Alembic head and duplicate data before preparing each migration; apply none without separate approval. Downgrades must not erase newly created identity/audit records automatically.

## 6. Proposed authenticated API contracts

Use `/api/v1/identity` for tenant IAM operations. All lists are server paginated and filtered by verified session organization; mutations require CSRF, explicit permission and audit event.

| Contract | Purpose |
| --- | --- |
| `GET /organizations` and `POST /organizations/{id}/switch` | Authorized memberships and session rotation |
| `GET /organizations/{id}/overview` | Real member/project/invitation counts and recent access events |
| `GET/POST /organizations/{id}/invitations`, `POST /{invitation_id}/revoke`, `/resend` | Permission-checked, idempotent invitation management |
| `POST /auth/invitations/redeem` | Authenticated OIDC redemption; no raw identity claim supplied by browser |
| `GET /organizations/{id}/members`, `PATCH /members/{id}` | Paginated membership status/role changes with last-owner and session revocation rules |
| `GET /organizations/{id}/roles`, `/permissions`, `/effective-access` | Built-in roles, future custom roles and server-calculated access |
| `GET/POST /organizations/{id}/teams`, `/grants` | Team and scoped access management when Batch 4 is ready |
| `GET /organizations/{id}/audit` | Paginated, sanitized tenant IAM activity |

Use 401 for missing session, 403 for insufficient permission, 404 for inaccessible resources, 409 for duplicate/last-owner conflicts and 410 for expired/redeemed invitations. Return no account-existence clues from public login flow. Keep current `/auth/login`, `/auth/callback`, `/auth/session/me`, `/auth/logout` contracts compatible.

## 7. Frontend navigation and screen inventory

Activate existing Administration → Organizations & Access only after its API works. Within that workspace: Overview, Members, Invitations, Roles & Permissions, Teams, Projects, Identity Providers, Service Accounts, Security, Audit. General settings, integrations and retention link to existing functional pages or remain visibly unavailable. Do not duplicate CI/CD, deployments, governance or project pages.

Project workspace adds a Settings entry with Members & Teams, Components, Environments and existing repository, pipeline, secrets, governance, approvals, retention and activity links as each capability becomes real. Existing organization/project switchers, breadcrumbs and sidebar remain in the app shell. The login page uses the present brand and Microsoft button, invitation guidance, contextual expiry and safe denial messages.

## 8. Premium UI specification and reuse

Reuse `src/index.css` Inter and color tokens, `OrvionBrand`, current app shell, `DevOpsNavigation`, AuthContext and existing tables/forms. Build an administration workspace with a compact header, organization context, member/invitation counts from API, task-oriented tabs and a right-side detail drawer. Avoid new full-screen layouts and decorative metrics.

Members table: avatar initials, identity, role, team, scope, status, last activity and restrained row menu; search/filter/sort/pagination on server. Invite drawer: address → role/scope/team/project/environment → expiry → effective-access summary → confirm. Roles view: grouped permission matrix, inherited/direct source, privileged warnings and member count. Audit: timestamp, actor, action, resource, outcome and correlation ID with expandable sanitized detail. At laptop width collapse secondary columns into the details drawer; tablet uses horizontal table scroll only where unavoidable. Light/dark tokens, keyboard focus, semantic labels, text statuses and confirmation dialogs are required. Only backend-authorized actions render; 403 remains handled after any stale client permission state.

## 9. Security and audit

Rate-limit login initiation and invitation redemption using a shared store. Bind every auth state to its browser cookie and consume once. Verify issuer/audience/nonce before tenant selection. Rotate session on switch and privilege change; revoke sessions when membership is suspended/revoked. Serialize concurrent invitation acceptance, grant updates and last-owner transfer. Prevent cross-tenant IDs and privilege escalation in service-layer checks. Record success/failure for login, invitation, member, role, team, switch, service account and denied privileged operation in identity audit without secrets or raw invitation tokens. Keep governance SHADOW ledger and pipeline retention separate.

## 10. Dependency-ordered implementation and acceptance

| Batch | Deliverable | Acceptance |
| --- | --- | --- |
| 1 | Login errors, safe callback UX, shared login throttling and session logging | Existing-user login/logout, replay/expiry and multi-replica tests |
| 2 | Organization provisioning, invitation schema/API and first-login redemption | Wrong identity, expiry, replay and concurrent redemption denied; audit persisted |
| 3 | Member lifecycle and organization switcher | Two memberships work; switch rotates session; suspension revokes access; last owner retained |
| 4 | Teams, role catalog, scoped grants and effective access | Direct/team inheritance, expiry and privilege-escalation tests |
| 5 | Project/component/environment authorization | DEV-only user denied PROD/API direct access; existing resources stay tenant isolated |
| 6 | Administration UI, permission-aware navigation and scoped forms | API-connected desktop/tablet screens, keyboard access, no fake actions |
| 7 | Service-account/integration scopes | Workload identity is least-privileged, auditable and separate from user sessions |
| 8 | Identity audit, access reviews and retention protections | Privileged actions traceable; audit survives run retention |
| 9 | Authenticated end-to-end and security regression | New and old users, multi-tenant/role paths, PostgreSQL persistence, accessibility and compatibility verified |
| 10 | SCIM/SAML/additional OIDC design only | Separate approved provider contracts; no implied active support |

## 11. Decisions required before Batch 1/2

1. Who holds platform-level tenant-creation authority and how is the first admin bootstrapped without customer-data access?
2. Which Entra tenant(s) and verified identity attributes may redeem email-addressed invitations? Require a stronger binding if verified email is unavailable.
3. Approve the initial role/permission matrix, especially PROD deployment, owner transfer and delegation.
4. Approve invitation TTL, resend limits, access expiry defaults and email delivery provider; secure manual distribution may be used only under an approved workflow.
5. Approve additive migration design and separate execution window. No existing records are changed by this proposal.
