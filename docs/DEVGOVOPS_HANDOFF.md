# DevGovOps developer handoff

Updated 2 December 2026 from current backend source. Use this with [governance implementation and verification](DEVGOVOPS_GAP_ANALYSIS.md) and [current Azure DEV status](CURRENT_STATUS.md).

## Code ownership

- Governance HTTP contracts: `app/api/v1/governance.py`.
- Policy, evaluation, ledger, risk/change/exception and readiness rules: `app/services/governance_service.py`, `app/domain/governance.py`, `app/governance/`.
- Persistence and schemas: `app/crud/crud_governance.py`, `app/models/governance.py`, `app/schemas/governance.py`, Alembic migrations.
- Delivery connection: `app/services/project_delivery_service.py` invokes governance release-bundle processing in SHADOW mode.
- Permissions: `app/auth/dependencies.py` and `app/auth/permissions.py`.
- Tests: governance, policy, release-readiness and evidence suites in `tests/unit/`.

## What to verify in a target environment

1. Match image digest and source commit; confirm database head and migration success.
2. Confirm auth and governance permissions for owner, operator, reviewer and denied roles.
3. Exercise versioned policy publication/assignment, evaluation and ledger integrity with tenant-scoped data.
4. Trace a release from exact source SHA and image digest through security/quality evidence, approval and deployment status.
5. Verify frontend API use and rendered states against the deployed backend.

The current review observed CodeAssura DEV backend/frontend Container Apps, not a complete governance E2E run. Do not report the old 64-item scoring as current coverage. Production enforcement or compliance claims need separate runtime evidence and authorization.
