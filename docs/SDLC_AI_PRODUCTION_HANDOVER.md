# Production handover and Azure DEV deployment

Reviewed 2 December 2026 against backend source and read-only Azure CLI results. This is the current developer handover. It does not certify production readiness.

## Observed deployment

The CodeAssura DEV backend and frontend Container Apps in `rg-lohiya-dev-codeassurasec` had active, healthy revisions configured for all traffic. Both were scaled to zero at inspection. A `cj-codeassura-migration-dev` Container Apps Job exists. Image digests and revision names are recorded in [current status](CURRENT_STATUS.md). No HTTP health probe, live database query, image-to-commit attestation, or worker execution test was performed in this review.

## Source capabilities and runtime gates

| Area | Source status | Runtime evidence still needed |
| --- | --- | --- |
| OIDC, sessions, tenant and scoped permissions | Implemented in `app/auth/` and identity APIs | Live provider, flags, session/CSRF and cross-tenant tests |
| Durable execution queue and worker adapters | Job enqueue, lease/worker and provider code exist | Active worker, execution, retry, cancellation and isolation tests |
| Pipeline templates and security scans | Python and React templates and action engine exist | Complete run with scanner evidence and digest-pinned artifact |
| Project delivery and promotion | Bundle, approval, QA evidence, environment and rollback code exists | Target bindings, approvals, deployed ACA revision and health per environment |
| Governance and audit | Policies, ledger, readiness and SHADOW hook exist | Tenant data, integrity checks and frontend workflow |
| Logs and observability | Persisted cursor logs, metrics/tracing and local overlay code exist | Live scrape/export, retention, alerts and operator access |
| Artifact durability | Workspace and storage-related adapters exist | Approved target storage, retention, authorization and restore evidence |

The example configuration disables authentication, Azure runner execution, project deployment execution, throttling, demo auth, and the default worker provider. Verify the live environment separately; do not infer its settings from `.env.example`.

## Release and recovery procedure

1. Record reviewed source commits, immutable image digests, configuration version and migration head. Build and sign/attest images through the approved process.
2. Back up the target database and encryption keys separately. Run migrations once as a controlled job and check database head before routing traffic to the matching API revision.
3. Verify `/ready`, authenticated API access, worker readiness, run/log persistence, target Azure binding, and exact revision/health after any deployment.
4. Exercise rollback compatibility before replacing a live revision; a database migration may make an old image incompatible.
5. Keep DEV deployment claims separate from production readiness. The queried Azure subscription did not establish a CodeAssura production environment or a complete production E2E run.

See [architecture](architecture.md), [auth rollout](PHASE5_AUTH_ROLLOUT_READINESS.md), [CD environment status](CD_ENVIRONMENT_AUDIT.md), and [secure runner requirements](SECURE_EXECUTION_RUNNER.md).
