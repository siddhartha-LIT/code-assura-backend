# Secure execution runner prerequisites

> **Source and deployment scope (2 December 2026):**
> `EXECUTION_RUNNER_PROVIDER` also defaults to `DISABLED` in `.env.example`.
> CodeAssura backend/frontend Azure DEV deployment does not verify a live
> isolated pipeline runner. See [current status](CURRENT_STATUS.md).

The durable queue is the control plane. `ExistingEngineRunner` is a compatibility
adapter and is not a tenant-isolation boundary. Worker startup therefore defaults
to `EXECUTION_RUNNER_MODE=disabled`; there is no automatic host fallback.

A production `isolated` adapter must provide, and attest before accepting a job:

- a tenant/job-dedicated ephemeral sandbox and workspace;
- non-root execution, read-only base filesystem, dropped capabilities and no
  privileged mode or host Docker socket;
- enforced CPU, memory, process, storage and wall-clock limits;
- deny-by-default network policy with explicit destination allowlists;
- short-lived, job-scoped secret delivery without returning secrets in logs;
- cancellation that terminates the complete process/container tree within a
  bounded grace period;
- immutable input image and output artifact digest verification;
- workspace/container cleanup and auditable completion evidence;
- fencing with the queue claim attempt so stale workers cannot publish results.

Until that adapter is configured, unsafe build/scan requests fail closed. The
legacy host mode requires both `EXECUTION_RUNNER_MODE=legacy_host` and
`ALLOW_UNSAFE_LEGACY_HOST_EXECUTION=true`; it is for compatibility diagnostics
only and is not approved for tenant workloads. Docker socket requests are denied
even in that mode.

Cancellation prevents further cooperative work, but already completed external
side effects cannot be rolled back automatically. Such actions require their own
idempotency keys and provider-side fencing.
