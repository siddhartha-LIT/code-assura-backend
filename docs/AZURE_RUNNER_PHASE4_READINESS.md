# Azure runner Phase 4 readiness

> **Historical assessment (21 October 2026).** This record concerns the
> isolated Azure *pipeline runner*, not the CodeAssura backend/frontend
> Container Apps. Those DEV apps are deployed as of the
> [2 December 2026 status review](CURRENT_STATUS.md). Their presence does not
> verify an isolated runner or that this assessment's resource inventory is
> still current.

Assessment date: 2026-10-21 (Asia/Calcutta)

This is a read-only readiness record. It does not approve, provision, update,
start, or execute any Azure resource. Resource existence is not evidence of
tenant isolation.

## Discovery status

One enabled subscription was visible through the existing local Azure CLI
session:

- `subscription-LohiyaAI-Azure`
  (`870f8134-85c4-4dd8-b598-9882b99bf6e8`)
- tenant `2df75ecd-a077-4e7c-bd89-34f5c0350b23`

The application database/runtime was not accessible from this workspace, and
the backend `.env` contains no Azure identity settings. Therefore, the CLI
inventory is **READ-ONLY VERIFIED for discovery only**; association with an
Orvion organization or validated application Azure connection is **NOT
VERIFIED**. The CLI identity is not an approved runner execution identity.

Observed resources relevant to the prerequisite comparison:

- 15 resource groups; none is an explicitly named Orvion runner boundary.
- Four Container Apps managed environments: `cae-lohiya-uat`,
  `cae-lohiya-bi-dev`, `cae-pace-uat`, and `cae-lohiya-dev`. All route logs to
  Log Analytics, but none exposes VNet integration in the read-only ARM
  response.
- Five manual Container Apps Jobs. Every Job is an application migration or
  seed Job, not a runner. They use 0.5 CPU and 1 GiB, have 600-1800 second
  timeouts, and are not approved for Orvion execution.
- Seven ACR registries. All have public network access enabled; three have the
  registry admin user enabled. No ACR Tasks were found in any registry.
- Five StorageV2 accounts. Existing containers report no public container
  access, but the accounts use public/default-allow networking; shared-key
  access is enabled or not explicitly disabled. `stlohiyaml` still reports
  TLS 1.0 minimum. No container is approved as an Orvion artifact boundary.
- Two user-assigned identities, `id-depot-dispatch-dev` and `id-pace-uat`.
  Their observed assignments are for existing application resources and do
  not form the required Orvion control-plane/workload separation.
- Subscription RBAC was readable. No complete Orvion runner role set exists
  because no Orvion runner identity or resources exist.
- No private endpoint was present in the subscription resource inventory. The
  only visible VNet is associated with an unrelated ML VM environment.
- Log Analytics routing exists for current Container Apps environments, but
  runner-specific diagnostics, query permission, retention, and artifact
  lifecycle are **NOT VERIFIED**.

Conclusion: no discovered resource is approved or suitable for direct reuse.

## Recommended isolated non-production pilot

Create a dedicated resource group, preferably
`rg-orvion-runner-nonprod-centralindia`, after infrastructure approval. Keep
all pilot runtime resources and identities in that group. Reuse should be
considered only if an owner explicitly designates an already isolated resource
and it passes the same network, identity, RBAC, and retention checks; none of
the discovered resources currently qualifies.

Minimum pilot footprint:

- One VNet-integrated Container Apps managed environment with controlled
  outbound access, private DNS, and Log Analytics integration.
- One manual-trigger Container Apps Job with one container, parallelism 1,
  completion count 1, retry limit 0, and maximum replicas 1.
- Initial Job limit: 1 vCPU, 2 GiB memory, and 900 seconds. Cap the Orvion
  contract at 4 vCPU, 8 GiB, and 3600 seconds pending load evidence.
- A digest-pinned runner image, non-root numeric UID, no privilege escalation,
  minimal capabilities, and disposable workspace. Read-only root filesystem
  should be enforced where the platform supports it.
- One approved ACR Task and repository. A dedicated Premium ACR is preferred
  when private endpoint/network controls are required.
- One GPv2 artifact account with public network access and shared-key access
  disabled, OAuth default enabled, TLS 1.2+, private endpoint, and one private
  `runner-artifacts` container.
- Separate control-plane, Job workload, and ACR Task identities. Do not expose
  PostgreSQL, control-plane secrets, or broad subscription roles to the Job.
- Log retention of at least 30 days for the pilot and artifact lifecycle of
  7-30 days, subject to security/legal approval. Record Job execution metadata
  and configuration audit events for at least 90 days.

## Minimum RBAC proposal

Use a custom control-plane role on the exact Job and registry/task scopes with
only these actions:

- `Microsoft.App/jobs/read`
- `Microsoft.App/jobs/start/action`
- `Microsoft.App/jobs/executions/read`
- `Microsoft.App/jobs/executions/stop/action`
- `Microsoft.ContainerRegistry/registries/tasks/read`
- `Microsoft.ContainerRegistry/registries/scheduleRun/action`
- `Microsoft.ContainerRegistry/registries/runs/read`
- `Microsoft.ContainerRegistry/registries/runs/cancel/action`

Grant the Job workload identity `AcrPull` on the approved registry and Storage
Blob Data Contributor only on the approved artifact container. Grant only
needed Key Vault secret reads at the narrowest practical scope. Give the ACR
Task identity repository-scoped push/pull rights (or the narrowest supported
equivalent). If Orvion retrieves logs, grant Log Analytics Reader only on the
pilot workspace. No runtime identity receives Owner, Contributor, User Access
Administrator, storage account keys, or subscription-wide data access.

## Backend readiness contract

The Phase 4 backend adds one organization-owned binding that links the
validated non-CLI connection to the subscription, dedicated resource group,
managed environment, Job, registry, ACR Task, Blob container, control-plane
identity, and workload identity. The seven executable/data targets must equal
the stored allowlist exactly. Resource IDs are structurally parsed and must
match the bound subscription/resource group and parent resources.

Readiness uses ARM `GET` requests only. It reports `CONFIGURED`,
`READ_ONLY_VERIFIED`, `NOT_VERIFIED`, or `BLOCKED` per check and overall. It
checks resource existence, identity attachment, Job image/limits, registry and
task state, Blob privacy, private network posture, RBAC actions, artifact data
actions, Log Analytics routing, and the disabled execution gate. Non-root image
behavior and retention remain `NOT_VERIFIED` until separate evidence is
approved. No write probe is used to claim artifact access.

The additive migration `c5a91e7d4f20_azure_runner_bindings.py` is prepared but
must not be applied without a separate database change approval.
