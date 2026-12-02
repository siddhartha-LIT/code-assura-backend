# Azure isolated runner pilot prerequisites

Reviewed 2 December 2026. CodeAssura backend/frontend applications are deployed in Azure DEV, but the queried `rg-lohiya-dev-codeassurasec` resource group has no CodeAssura pipeline runner Job. The existing `cj-codeassura-migration-dev` Job is a database migration Job, not a pipeline worker.

For an isolated Azure runner pilot, bind an approved organization Azure connection to an exact subscription/resource group, dedicated managed environment and manual-trigger Job, digest-pinned non-root runner image, ACR task/registry, private artifact container, control-plane identity and workload identity. Verify CPU/memory/replica/time limits, private networking, diagnostic routing, least-privilege ARM and data-plane actions, secret delivery, and retention. The stored resource allowlist must exactly match the intended targets.

Use the backend's read-only runner readiness checks before enabling execution. A GET-only readiness result cannot prove artifact write, network isolation, image runtime behavior, or retention; those need separate controlled tests. `.env.example` leaves `AZURE_RUNNER_EXECUTION_ENABLED=false` and `EXECUTION_RUNNER_PROVIDER=DISABLED`. Never enable execution based solely on the API/frontend Container Apps existing.

Before a pilot run, confirm the deployed source/database revision, approved identity and resource binding, worker claim fencing, heartbeat, cancellation, log/secret redaction, artifact digest and cleanup. Record the real Azure execution ID and outcome. See [Azure runner readiness](AZURE_RUNNER_PHASE4_READINESS.md), [secure runner](SECURE_EXECUTION_RUNNER.md), and [current status](CURRENT_STATUS.md).
