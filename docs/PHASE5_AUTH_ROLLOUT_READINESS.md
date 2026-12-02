# Authentication rollout readiness

Source review: 2 December 2026. This is the current checklist; the 18 October 2026 project-count inventory has been removed because it cannot establish current ownership in any database.

## Source capabilities

The backend contains OIDC sessions, organization invitations and switching, identity-claim review, role and team grants, CSRF enforcement, and tenant-bound API dependencies. The source Alembic head is `b8f3c6d1a724` in the project environment. `.env.example` leaves auth, shared throttling, and demo auth disabled by default.

## Environment gate

Before enabling auth for a specific environment:

1. Confirm the deployed image/source revision and database migration head match. Keep a recoverable backup and reviewed rollback plan.
2. Inventory projects with `scripts/inventory_legacy_project_ownership.py` using read-only credentials. Map each legacy project to a verified organization; never infer ownership from a repository name or email. The current project count and mapping are unknown from this repository.
3. Configure the approved OIDC issuer, client, redirect URI, HTTPS cookie policy, CORS origins, and post-login/logout destinations. Verify discovery and callback with the actual provider.
4. Provision or invite users using verified identity claims. Test invitation expiry/replay, pending workspace selection, organization switching, member suspension, and last-owner rules.
5. Test permissions on projects, pipelines, runs, logs, artifacts, governance, and deployment routes, including cross-tenant and scoped-access denials. Check CSRF on unsafe browser requests.
6. Enable optional throttling only after its migration is applied and trusted ingress CIDRs are configured. Keep demo auth disabled in production.
7. Record the frontend/backend integration and operational evidence before opening the environment to customer users.

Azure DEV Container Apps are deployed, but the 2 December 2026 read-only check did not establish their auth flags, database revision, or image-to-commit mapping. See [current status](CURRENT_STATUS.md).
