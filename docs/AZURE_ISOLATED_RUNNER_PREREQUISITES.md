# Azure isolated runner pilot prerequisites

> **Scope note (2 December 2026):** The CodeAssura backend and frontend have
> ready Azure DEV Container App revisions. That does not establish that a
> dedicated isolated pipeline runner, Job, ACR Task, or artifact boundary
> exists. See [current status](CURRENT_STATUS.md).

This is an infrastructure checklist, not a provisioning script. No tenant
workload is authorized until every control has been reviewed in a dedicated
non-production subscription/resource group.

## Dedicated pilot boundary

- Dedicated Azure Container Apps managed environment and manual-trigger Job;
  do not reuse an existing application Container App.
- One approved, digest-pinned, non-root runner image. Set an immutable root
  filesystem where supported and give the container a disposable workspace.
- Explicit CPU, memory, replica, retry, and execution-time limits on the Job.
- Separate ACR Task and private Blob container with retention/lifecycle rules.
- Diagnostic settings routed to an approved Log Analytics workspace. Container
  Apps Job log retrieval remains unavailable until that workspace is bound.

## Identity and least privilege

- The control-plane transport uses the organization Azure connection's managed
  identity or workload identity. Azure CLI is rejected for execution writes.
- Scope ARM rights to the exact Job and registry resources. Required actions
  include Job read/start/execution read/stop and ACR task/run read,
  `registries/scheduleRun/action`, and run cancellation/log retrieval.
- Give the artifact identity `Storage Blob Data Contributor` only on the
  private artifact container. Do not enable account keys or public access.
- Runner workload identity gets only the data-plane permissions required by
  the approved action. It gets no Orvion PostgreSQL or control-plane secrets.
- Reference secrets through Container Apps/Key Vault identity integration;
  never place secret values in the versioned runner request.

## Network and isolation

- Use VNet integration, private endpoints for ACR/Blob/Key Vault where
  practical, private DNS, and default-deny outbound firewall rules.
- Permit only approved source-control/package endpoints through controlled
  egress. Azure Container Apps Jobs alone does not prove hard multi-tenant
  isolation; the pilot must validate network and runtime boundaries.
- Separate the pilot environment from production applications and identities.

## Orvion gates

Keep `AZURE_RUNNER_EXECUTION_ENABLED=false` until review. Before a pilot, set
an exact semicolon-separated `AZURE_RUNNER_APPROVED_RESOURCE_IDS` allowlist in
the worker environment, never the frontend. Bind organization-specific Job,
ACR Task, repository, storage account, and container identifiers. Starting the
worker remains a separate approval after read-only validation and test review.

