# Azure pipeline runner readiness

Reviewed 2 December 2026. This document is about the isolated Azure pipeline runner, not the CodeAssura API/frontend Container Apps.

## Current observation

The CodeAssura DEV backend and frontend Container Apps are deployed in `rg-lohiya-dev-codeassurasec`; both revisions were active and healthy but scaled to zero when inspected. `az containerapp job list` showed `cj-codeassura-migration-dev` in that resource group and **no CodeAssura runner Job** there. This read-only inventory does not prove that no runner exists in another subscription or execution provider, and it does not verify a pipeline run.

The backend includes Azure runner adapter and binding/readiness code in `app/services/runners/azure.py`, `azure_rest.py`, `azure_blob.py`, `app/services/azure_runner_binding_service.py`, and `app/api/v1/azure.py`. `.env.example` sets `AZURE_RUNNER_EXECUTION_ENABLED=false` and `EXECUTION_RUNNER_PROVIDER=DISABLED`. Code presence is not proof of live binding or execution.

## Minimum pilot checks

1. Confirm an organization-owned Azure connection, exact subscription and resource allowlist, dedicated managed environment and manual-trigger Job, ACR task/registry, private artifact container, and identity bindings.
2. Verify network isolation, non-root digest-pinned runner image, CPU/memory/time limits, secret delivery, logging destination, and data-plane permissions.
3. Use the read-only readiness API and inspect each result. It must not mark untested network, artifact write, image behavior, or retention controls as verified.
4. Enable execution only after reviewed configuration and run a bounded test that checks claim fencing, logs, cancellation, cleanup and tenant isolation.

See [Azure runner prerequisites](AZURE_ISOLATED_RUNNER_PREREQUISITES.md), [secure execution runner](SECURE_EXECUTION_RUNNER.md), and [current Azure DEV status](CURRENT_STATUS.md). The migration `c5a91e7d4f20` exists in source; check the actual database revision before relying on binding tables.
