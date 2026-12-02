# DevGovOps implementation and verification

Reviewed against backend source on 2 December 2026. This replaces the November gap scoring as the current developer reference. No current compliance percentage is claimed because the original denominator and test evidence have not been re-audited end to end.

## Implemented source areas

`app/api/v1/governance.py` and `app/services/governance_service.py` provide governance policy definitions and versions, validation/publishing/retirement, assignments and evaluations, risk profiles and assessments, change and exception records, release readiness, operational evidence, traceability, KPIs, and audit ledger access. Catalogs live in `app/governance/`. Project delivery calls governance processing in SHADOW mode when release bundles are created. The governance route is protected by authentication and governance permissions.

## Verification boundary

The existence of a route, model, migration, or unit test is source evidence only. This review did not verify a live customer policy assignment, ENFORCING activation, browser workflow, Azure integration, or compliance certification. CodeAssura DEV app deployment does not change that boundary.

| Area | Source evidence | Needed before claiming operational coverage |
| --- | --- | --- |
| Policy lifecycle and evaluation | Governance routes, service, models and tests | Apply migrations and exercise tenant-scoped policies with real target data |
| Risk, change, exception and approval | Governance API/service and project delivery hooks | Verify user permissions, state transitions and audit evidence in the target environment |
| Release readiness and traceability | Readiness, evidence, traceability and KPI routes | Validate the full CI/CD and promotion chain against actual release records |
| Audit ledger | Ledger write/query/verify code | Check persistence, retention, integrity and operator access in the deployed database |
| Frontend governance | Backend API exists | Verify deployed frontend screens and API calls separately |

For current Azure DEV revisions and image limitations, see [current status](CURRENT_STATUS.md). For route inventory, inspect `app/api/v1/governance.py` and live OpenAPI from the matching deployed backend.
