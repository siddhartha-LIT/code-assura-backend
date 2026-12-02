# Platform administrator bootstrap (review required)

Batch 2 intentionally creates no platform administrator automatically. A database
administrator must obtain separate approval before creating the first one.

1. Verify the database host, port, database, schema, Alembic revision and a
   recoverable backup. Apply the reviewed invitation migration separately.
2. Obtain the administrator's verified Entra issuer and stable `sub` from an
   approved identity record. Email alone is insufficient. Record two-person
   review of the identity and intended platform authority.
3. In one reviewed database transaction, create a dedicated platform
   organization, or reuse an approved dedicated one; create or locate the
   matching `identity.users` row; then create one active
   `identity.organization_memberships` row with role `platform_admin` in that
   organization. Confirm no customer-organization membership is added.
4. Verify the new administrator can list organization metadata and provision
   an organization with a first-owner invitation, but cannot read customer
   projects, runs, logs or governance records. Record the bootstrap decision
   and database change in the approved operations audit trail.

`platform_admin` has no customer-data permissions. First-owner invitations
require an administrator-bound issuer and subject, expire according to
`IDENTITY_INVITATION_EXPIRY_HOURS` (default 72), and require manual secure
delivery. The recipient redeems the token before Microsoft sign-in.

Do not run this procedure against the original DEV database until explicitly
approved. Revocation requires a separately reviewed membership update.
