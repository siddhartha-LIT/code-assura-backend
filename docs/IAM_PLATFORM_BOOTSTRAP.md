# Platform administrator bootstrap

Source review: 2 December 2026. The backend has `platform_admin` role support and platform organization APIs; it does not create a first platform administrator automatically. This is an operator procedure, not an application startup step.

1. Identify the exact target environment and verify its deployed backend revision, Alembic revision, and a recoverable database backup.
2. Obtain the administrator's approved OIDC issuer and stable subject from a verified identity record. Email alone is insufficient. Record a second reviewer for the identity and authority decision.
3. In one reviewed database transaction, create or reuse a dedicated platform organization, create or locate the matching `identity.users` row, and create one active `identity.organization_memberships` row with role `platform_admin` in that organization. Do not add a customer-organization membership.
4. Verify the administrator can list organization metadata and provision an organization with a first-owner invitation, while customer project, run, log, and governance access remains denied without separate membership.
5. Record the actor, target environment, decision, database change, and test result in the approved operations audit trail. Revoke through a reviewed membership update if needed.

First-owner invitations require verified identity binding, a single-use token, and secure delivery. `IDENTITY_INVITATION_EXPIRY_HOURS` defaults to 72 in source. Confirm the actual setting and migration state in the target deployment before use. See [IAM implementation](ENTERPRISE_IAM_ARCHITECTURE_PLAN.md) and [current status](CURRENT_STATUS.md).
