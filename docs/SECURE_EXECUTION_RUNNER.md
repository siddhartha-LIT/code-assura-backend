# Secure execution runner requirements

Reviewed against source and Azure inventory on 2 December 2026. `EXECUTION_RUNNER_PROVIDER=DISABLED` is the example default. The backend has durable queue and `LOCAL_DOCKER`/Azure provider code, but the queried CodeAssura DEV resource group had no pipeline runner Job; API deployment does not establish active pipeline execution.

The queue is the control plane. A worker must present the correct organization and token/identity, advertise required capabilities, claim a job with lease/fencing, heartbeat during work, and persist terminal state. `ExistingEngineRunner` is a compatibility adapter; it is not by itself a tenant-isolation proof. `EXECUTION_RUNNER_MODE=disabled` is the example default, and legacy host mode requires explicit unsafe opt-in for diagnostics only.

A production isolated runner must verify a tenant/job-dedicated ephemeral workspace, non-root execution, dropped privileges, bounded CPU/memory/process/time/storage, deny-by-default network, short-lived scoped secrets, cancellation of the process tree, immutable input/output digests, cleanup evidence, and fencing against stale claims. External writes need provider-side idempotency and target allowlists. Docker socket access in the API is not an acceptable tenant boundary.

For a local worker, see [local developer runbook](DEVELOPER_LOCAL_RUNBOOK.md). For an Azure pilot, see [runner readiness](AZURE_RUNNER_PHASE4_READINESS.md) and [Azure prerequisites](AZURE_ISOLATED_RUNNER_PREREQUISITES.md). Validate claim/retry/cancel, two-tenant denial, secret redaction and artifact integrity before treating a provider as ready. Source code, Azure app deployment and a live isolated worker are separate facts.
