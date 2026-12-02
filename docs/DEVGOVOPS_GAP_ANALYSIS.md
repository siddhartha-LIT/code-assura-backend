# Orvion AI DevGovOps and Release Governance Gap Analysis

> **Status (2 December 2026): Historical audit.** The scores and gaps below
> describe the 2 November 2026 baseline. They are not a current implementation
> or compliance assessment.

**Audit type:** read-only source audit  
**Architecture baseline:** `E:\pending\LIT_SDLC_DevSecOps_DevGovOps_Architecture_6870.docx` (26 pages)  
**Backend:** `D:\SDLC-devsecops-backend\DevSecOps-Backend`  
**Frontend:** `E:\SDLC-changes\DevSecOps-Frontend`  
**Audit date:** 2 November 2026

## 1. Scope and assessment method

This assessment compares the complete LIT architecture with the checked-out frontend and backend source, database models, API routes, services, pipeline templates, and tests. An API, model, or screen is not counted as implemented unless a corresponding enforcement or persisted evidence path exists.

Status definitions:

- **IMPLEMENTED:** persisted or externally verified behavior is enforced in the execution path and has focused tests.
- **PARTIAL:** useful production code exists, but scope, enforcement, evidence, or lifecycle coverage is incomplete.
- **MISSING:** no material implementation was found.
- **UNVERIFIED:** code exists, but the required runtime/external behavior cannot be established from source and tests.

Excluded from implementation planning by instruction:

- Approvals & Promotions UI changes are **ON HOLD**.
- QAOps evidence integration changes are **ON HOLD**.
- AI-agent and MLOps capabilities in document pages 10 and 19–26 are treated as future extensions, not current release blockers, except where the document requires the common governance control plane.

No tests were executed and no runtime or Azure validation was performed for this audit.

## 2. Overall coverage

Across 39 audited control groups:

| Status | Count |
|---|---:|
| IMPLEMENTED | 4 |
| PARTIAL | 20 |
| MISSING | 14 |
| UNVERIFIED | 1 |

Weighted coverage (`IMPLEMENTED=1`, `PARTIAL=0.5`) is **36%**. This is not a certification score. Orvion has a substantial delivery-control foundation, but it does not yet provide the shared DevGovOps control plane required by the LIT architecture.

The strongest reusable capabilities are:

- immutable pipeline definitions, execution records, logs, scanner evidence, and digest-pinned releases;
- real CI security/quality checks for Python and React;
- tenant-scoped RBAC and project-resource authorization;
- multi-component release bundles and sequential environment promotion;
- deployment, migration, health, rollback, performance, DORA, and customer-monitoring evidence;
- persisted security finding remediation and exception workflows.

The central deficiency is that these controls are independently implemented. There is no single scoped policy model, inheritance resolver, common decision contract, risk engine, change record, release-readiness aggregate, separation-of-duties evaluator, or immutable cross-domain evidence ledger.

## 3. Existing reusable implementation inventory

| Capability | Primary implementation | Focused tests reviewed | Reality |
|---|---|---|---|
| CI definitions and gates | `app/templates/python-pipeline.yaml`, `app/templates/react-pipeline.yaml`, `app/services/execution/engine.py` | `tests/task3/test_execution_engine.py`, template tests | Enforced by step/stage failure policy. |
| Security threshold evaluation | `app/services/execution/security_policy.py` | `tests/unit/test_security_policy.py` | Enforced, but thresholds are code-defined rather than inherited policy. |
| Findings, policy snapshots, gate outcomes | `app/models/security.py`, `app/crud/crud_security.py`, `app/services/security_service.py`, `app/api/v1/security.py` | `tests/unit/test_security_findings.py` | Persisted and tenant-filtered; policy authoring/assignment is absent. |
| Identity and RBAC | `app/models/identity.py`, `app/auth/permissions.py`, `app/auth/dependencies.py` | `tests/unit/test_identity_tenancy_models.py`, `tests/unit/test_project_repository_tenancy.py` | Organization role permissions and resource tenancy are enforced. |
| Verified releases | `app/models/release.py`, `app/services/release_service.py`, `app/services/release_eligibility.py` | `tests/unit/test_secure_execution_releases.py` | Source/run/digest constraints and idempotency are enforced. |
| Project release and promotion | `app/models/project_delivery.py`, `app/services/project_delivery_service.py`, `app/services/project_deployment_executor.py`, `app/api/v1/project_delivery.py` | `tests/unit/test_project_delivery.py`, `tests/unit/test_project_deployment_executor.py` | Multi-component immutable promotion is enforced. |
| Performance gate | `app/models/performance.py`, `app/services/performance_service.py`, `app/api/v1/performance.py` | `tests/unit/test_performance_service.py` | Threshold evaluation and promotion blocker exist. |
| Azure readiness/deployment | `app/services/azure_runner_binding_service.py`, `app/services/azure_container_apps_deployment.py` | `tests/unit/test_azure_runner_binding_readiness.py`, `tests/unit/test_azure_container_apps_deployment.py` | Real target/readiness checks exist; they are not governance policies. |
| Monitoring and SRE evidence | `app/services/monitoring_service.py`, `app/services/monitoring_telemetry.py`, `app/api/v1/monitoring.py`, `app/services/dora_metrics_service.py` | `tests/unit/test_monitoring_api.py`, `test_monitoring_logs.py`, `test_monitoring_telemetry.py`, `test_dora_metrics.py` | Real scoped telemetry and delivery metrics exist; release enforcement is missing. |
| Frontend governance views | `src/pages/DevOps/Security/SecurityCommandCenter.tsx`, `Deployments/ProjectDeployments.tsx`, `DoraMetrics/DoraMetrics.tsx`, `Monitoring/Monitoring.tsx` | No focused frontend governance tests found | Mostly connected to real APIs; policy view is read-only and risk/IaC/settings routes are placeholders. |

## 4. Nine governance domains

The nine domains are defined on document page 6, reinforced on pages 16–17 and 20–24.

| LIT page/section | Governance domain and requirement | Status | Existing enforcement and evidence | Exact gap / reusable path | Priority / dependency |
|---|---|---|---|---|---|
| p6 §5; p20 Strategy & Governance | **Business / Product:** business case, value hypothesis, scope, benefit owner, KPI alignment | MISSING | Projects and pipelines provide delivery grouping only. | No objective, initiative, benefit owner, product KPI, decision, or lifecycle model/API/UI. Reuse organization/project tenancy and audit identity. | P2; requires product-system integration contract. |
| p6 §5; pp15–17 | **Enterprise Architecture:** reference patterns, ADRs, approved technology/API standards, architecture decisions | MISSING | Workload/profile and runtime validation checks technical compatibility only. | No ADR/design reference, technology catalog policy, architecture assessment, waiver, or architecture gate. Reuse pipeline configuration snapshots and future shared evaluator. | P0 gate foundation; architecture ownership/taxonomy required. |
| p6 §5; pp15–17 | **Engineering:** coding standards, branching, quality, reuse, technical debt | PARTIAL | Ruff, mypy, ESLint, TypeScript and tests are enforced; exact commit and trigger are persisted. | No shared engineering policy, protected-branch/review evidence, technical-debt model, reusable standard packs, or organization/project inheritance. | P1; shared policy engine and SCM review metadata. |
| p6 §5; pp5,15–17 | **Security & Compliance:** vulnerability, secret, audit and regulatory controls | PARTIAL | SAST, SCA vulnerability, secrets, repository/container scans, findings, gate outcomes, evidence coverage and remediation are real. | DAST, API security, SBOM, signing/provenance attestation, malware, SIEM policy, regulatory obligation mapping and control-specific enforcement are absent. Compliance UI reports evidence coverage only. | P0/P1; scanner adapters and policy engine. |
| p6 §5; pp5,16–17 | **Data & Privacy:** classification, lineage, retention, residency, consent and data/model controls | MISSING | Tenant IDs and some operational retention settings are present. | No data inventory/classification, privacy impact, lineage, residency, consent, retention-policy decision, sensitive-data scan, or release gate. | P1; data/privacy taxonomy and owners required. |
| p6 §5; pp5,15–17 | **OSS & Licensing:** approved libraries, license compatibility, freshness and provenance | PARTIAL | `pip-audit`, `npm audit` and Trivy detect vulnerable dependencies. | These do not enforce licenses. No allow/deny policy, transitive license inventory, notices, provenance or risk acceptance tied to release readiness. | P0 automated gate; choose SBOM/license scanner. |
| p6 §5; pp13,17,21 | **Change & Release:** SoD, risk, approval, change record, evidence and rollback readiness | PARTIAL | Digest-pinned releases/bundles, approvals, sequential promotion, history, retry, cancel and rollback exist. | No formal change record, change class/risk score, SoD, approval expiry/delegation, rollback test evidence, consolidated readiness decision, or complete evidence pack. | P0; shared decisions/evidence first. UI remains on hold. |
| p6 §5; pp14–17,20,24 | **Cloud / Infrastructure / FinOps:** IaC, landing zone, resilience, capacity and budget controls | PARTIAL | Authorized Azure connections, ACA/ACR bindings, managed identity/RBAC readiness and runtime sizing are validated. | No IaC artifact/plan or policy scan, drift, environment budget, cost threshold, capacity policy, cost allocation, or cost-per-release evidence. Frontend IaC route is `ComingSoon`. | P1; IaC source and cost-provider contracts required. |
| p6 §5; pp14,16,21,24 | **Operations / SRE:** SLO/SLA, observability, incidents, DR, backup and operational acceptance | PARTIAL | Health, metrics, logs, traces infrastructure, monitoring APIs/UI, DORA and deployment evidence exist. | No SLO model/burn-rate gate, alert readiness, incident/change correlation, DR/backup evidence, operational acceptance checklist, SIEM or production feedback-to-backlog. | P1; incident/SLO sources and governance engine. |

## 5. Recommended automated quality gates

The authoritative list is document page 7 §6 and its expanded version on page 17.

| Gate / recommended rule | Status | Actual enforcement | Missing requirement / reusable implementation | Priority |
|---|---|---|---|---|
| Build: 100% successful | IMPLEMENTED | Failed required build/package steps block progression through the execution engine. | Preserve existing failure-policy behavior. | Preserve |
| Unit tests: 80–90% critical-code coverage | PARTIAL | Python uses configurable `--cov-fail-under`; React runs coverage. | React has no platform threshold contract; no critical-code scope, inherited threshold or formal exception. | P1 |
| Critical vulnerabilities: zero | IMPLEMENTED | Semgrep/Trivy high/critical rules convert reports into failed steps. | Move thresholds behind shared versioned policy without weakening defaults. | P0 convergence |
| High vulnerabilities: zero or formally accepted | PARTIAL | High findings block; findings can later receive expiring exceptions. | Exception is not evaluated as a signed, scoped waiver against the blocked run/release; expiry is not automatically re-evaluated. | P0 |
| Secrets detected: zero | IMPLEMENTED | Gitleaks executes with redacted reports and findings fail the gate. | Add governance policy identity/evidence retention; never persist secret values. | Preserve/P0 convergence |
| Code quality: no blocker/critical issues | IMPLEMENTED | Ruff/mypy/ESLint/TypeScript failures block required steps. | No normalized severity/debt/quality-profile policy; Sonar is not integrated as a governed provider. | P1 |
| OSS license: approved licenses only | MISSING | Dependency vulnerability scans are not license scans. | Add SBOM/license inventory, allow/deny rules, exception linkage and evidence. | P0 |
| Critical API regression: 100% pass | MISSING | Generic unit/integration commands may run, but no API contract/regression gate exists. | Add versioned API contract/test evidence adapter and critical-operation policy. | P1 |
| Performance: within SLA/SLO | PARTIAL | Persisted k6 thresholds and a production-promotion blocker exist. | No inherited SLO policy, environment baseline comparison, capacity evidence, or exception decision. | P1 |
| IaC compliance: 100% mandatory controls | MISSING | Azure target readiness validates live bindings, not IaC plans. | Add IaC discovery, Checkov/OPA-equivalent adapter, plan identity and policy decision. | P0 |
| Architecture: approved/conformant | MISSING | No architecture artifact or evaluator. | Add ADR/reference/technology standards and architecture decision gate. | P0 |
| UAT: business acceptance recorded | PARTIAL | UAT deployment approvals can be persisted and digest-bound. | Approval is not typed as business acceptance and lacks business owner, acceptance scope, expiry and SoD. | P0; approval UI remains on hold. |
| Rollback readiness: validated/executable | PARTIAL | Contextual ACA rollback exists and retains prior revision/digest evidence. | Release is not blocked until rollback prerequisites/test evidence and DB compatibility are verified. | P0 |
| Observability: logs, metrics, traces, alerts ready | PARTIAL | Real monitoring/log APIs and telemetry sources exist. | No readiness policy verifies all required signals, alert routes, SLOs and freshness before promotion. | P1 |
| Release evidence: complete digital pack | PARTIAL | Release creation requires successful run, immutable image and test/security evidence; bundles preserve digests. | Missing SBOM, signature/attestation, change record, risk, architecture, privacy/license, SoD, UAT and rollback/operations evidence completeness decision. | P0 |

## 6. Policy-as-code, scope, versions and inheritance

Document references: p2 Design Principles, p4 control plane, p6 policy decision pattern, pp15–17 and p24.

| Requirement | Status | Evidence | Gap / dependency |
|---|---|---|---|
| One policy decision contract: input → policy → decision → action → evidence | PARTIAL | Security policy, pipeline failure policy, CD blockers and performance blockers separately implement this pattern. | No common `PolicyEvaluation`/`Decision` contract, reason codes or adapter registry. |
| Versioned policy definitions | PARTIAL | `SecurityPolicyVersionModel` and immutable pipeline/CD configuration versions exist. | Security versions are created during scanner ingestion and have no authoring/publishing API; other domains use unrelated schemas/dictionaries. |
| Organization/project/environment/component scope | PARTIAL | Tenant, project, environment and component IDs flow through delivery/monitoring services. | Policies cannot be assigned at these scopes through one model. |
| Deterministic inheritance and override precedence | MISSING | No inherited-policy resolver exists. | Define `organization → project → environment → component`, deny weakening mandatory parent rules, and persist resolved policy hash. |
| Dynamic/custom environments | PARTIAL | Monitoring accepts dynamic names; CD has DEV/QA/UAT/PRE-PROD/PROD domain contracts. | Governance rules are not environment profiles and custom-environment policy inheritance is absent. |
| Policy lifecycle and semantic diff | MISSING | Configuration versions exist, but policy lifecycle does not. | Draft/review/publish/retire, effective dates, owner, rationale, diff and rollback are required. |
| Enforcement points | PARTIAL | CI step completion and CD deployment creation/promotion enforce local rules. | Release creation/readiness and production promotion do not call a shared evaluator over all domains. |

## 7. Risk, exceptions, approvals and release governance

Document references: p2 risk-based governance, p3 release, p6 change/release, p7 gates, pp17 and 21.

| Requirement | Status | Enforcement versus UI | Gap / reusable component | Priority |
|---|---|---|---|---|
| Risk classification by product/change | MISSING | Risk Register route is `ComingSoon`. | No inherent/residual risk, change type, criticality, scoring rule or control uplift. Reuse project/component/environment identity and findings. | P0 |
| Finding remediation workflow | IMPLEMENTED | Assign/acknowledge/resolve/reopen/exception calls real security APIs and persists audit events. | Keep as a domain adapter to common risk/exception contracts. | Preserve |
| Formal exception/waiver | PARTIAL | Security findings store reason and expiry. | Missing policy/rule version, scope, compensating control, approver, attachments, revocation and automatic expiry enforcement. | P0 |
| Approval identity and immutable subject | PARTIAL | Deployment approval captures actor, gate and exact component digest map. | No approver policy, expiry, quorum, delegation, SoD or cryptographic decision record. | P0 |
| Segregation of duties | MISSING | `approval:decide` is role-based, but creator/executor/approver separation is not checked. | Add relationship constraints and fail closed on actor conflicts. | P0 |
| Change record | MISSING | Deployment/release records are not a change record. | Add change ID/type/reason/window/risk/affected services/evidence/approvals/rollback/incident links and state machine. | P0 |
| Consolidated release readiness | PARTIAL | Release eligibility, bundle completeness and promotion blockers exist separately. | Add one immutable readiness evaluation listing every required policy decision/evidence item and exact blockers. | P0 |
| Idempotent immutable promotion | IMPLEMENTED | Same multi-component bundle/digests are checked before next selected environment; duplicates are prevented. | Preserve and consume governance readiness rather than duplicate checks. | Preserve |
| Rollback safeguard | PARTIAL | Rollback is permission-aware and target/revision based. | Add approved rollback plan/test, DB forward/backward compatibility and post-rollback validation evidence. | P0/P1 |

## 8. Evidence, audit and traceability

Document references: p2 Evidence by Design, p4 control plane, p8 §7, pp17–18 and p24.

| Requirement | Status | Existing chain | Exact gap | Priority |
|---|---|---|---|---|
| Repository/branch/commit/PR → run | IMPLEMENTED | Pipeline runs persist repository, source commit/branch, trigger and optional PR metadata. | Preserve. | Preserve |
| Run → stages/steps/logs/scanner results | IMPLEMENTED | Resolved definitions, stage/step records, bounded persisted logs and normalized security occurrences exist. | Preserve retention/redaction behavior. | Preserve |
| Run → immutable artifact/release/bundle | IMPLEMENTED | Release DB constraints bind successful run, config, source and SHA256; project bundles retain component evidence. | Add SBOM/signature/provenance attestations. | P0 |
| Requirement/business owner → ADR → commit | MISSING | No requirement, objective, owner, ADR or design entity/reference. | Add provider-neutral external references first; avoid rebuilding backlog tools. | P1 |
| Test case/defect linkage | MISSING | JUnit/coverage artifacts may exist in workspace, but no normalized test case or defect traceability graph. | Persist normalized test execution summary and external defect references. | P1 |
| Security scan/SBOM linkage | PARTIAL | Scanner/run/image-digest provenance is queryable. | SBOM and signature are absent; evidence is not assembled under one release-readiness record. | P0 |
| Approval/exception/risk acceptance linkage | PARTIAL | Deployment approvals and security exceptions persist separately. | Link decisions to policy version, change/release subject and evidence hash. | P0 |
| Deployment/environment/timestamp | IMPLEMENTED | Project deployments contain environment, components, revisions, migration/health/log evidence and timestamps. | Preserve. | Preserve |
| Production SLO/KPI/incident/feedback | PARTIAL | DORA and current telemetry are scoped to deployments/components. | No SLO, incident, customer feedback, RCA or improvement/backlog linkage. | P1 |
| Immutable audit ledger | PARTIAL | Identity audit events cover selected Azure/release actions; security has a separate finding audit log. | No complete append-only governance decision ledger, integrity chaining/WORM export, retention/legal hold or general audit API. | P0 |
| Evidence confidentiality and retention | PARTIAL | Secret redaction and bounded APIs exist; scanner retention defaults exist. | Domain-classified retention, archive, legal hold, deletion proof and immutable storage are not unified. | P1 |

## 9. RBAC and frontend integration

| Requirement | Status | Actual behavior | Gap |
|---|---|---|---|
| Organization tenant isolation | IMPLEMENTED | Auth principal carries organization; repositories/services load resources through organization-scoped paths. Negative tenancy tests exist. | Preserve fail-closed patterns. |
| Project authorization | PARTIAL | Project resources are checked against the principal organization and permissions. | Membership role is organization-level; no project-specific membership/role/deny policy. |
| Environment/component authorization | PARTIAL | Access is indirectly constrained by authorized project and saved bindings. | No explicit scoped grants for sensitive environments/components or custom governance roles. |
| Governance roles | PARTIAL | Owner/developer/viewer/security engineer/auditor/approver roles exist. | No policy owner, risk owner, architect, privacy, FinOps, change manager; no quorum/SoD relationships. |
| Security UI/API | PARTIAL | Findings, analytics, remediation, evidence and audit pages consume real authorized APIs. | Policies page represents observed gate outcomes; it is not policy authoring/assignment. Frontend lacks focused tests. |
| Release/deployment UI/API | PARTIAL | Deployment workspace exposes real bundles, deployments, approvals, logs, evidence and actions. | No change/risk/readiness workspace. Approvals & Promotions UI is on hold. |
| Risk/IaC/admin UI | MISSING | Routes render `ComingSoon` or unavailable navigation. | Build only after authorized backend contracts exist. |
| Monitoring/DORA UI/API | PARTIAL | Real scoped monitoring, logs and DORA APIs are used. | Metrics/traces/SLO/incidents and governance linkage remain incomplete. |
| Audit UI/API | PARTIAL | Security audit history is visible. | No cross-domain privileged-action/change/policy audit explorer. |

## 10. FinOps, infrastructure and operational readiness

Document references: p6 domains, p7 gates, p9 KPIs, pp14–17, 20–24.

| Requirement | Status | Existing reuse | Missing requirement |
|---|---|---|---|
| IaC policy and approved infrastructure | MISSING | Azure resource discovery/readiness and ACA binding validation. | No IaC plan identity, policy results, drift, approved module/pattern or mandatory-control gate. |
| IAM/landing-zone readiness | PARTIAL | Managed identity, ACR pull and required Azure action checks exist. | No reusable landing-zone/environment policy or continuous drift decision. |
| Capacity/resilience | PARTIAL | CPU/memory/replicas runtime configuration and live metrics exist. | No capacity baseline, HA/resilience test, chaos evidence or promotion gate. |
| Budget/cost thresholds | MISSING | No cost provider or cost evidence found. | Budget, forecast, anomaly, cost allocation, cost/release and exception workflow are required. |
| SLO/SLA and alerts | MISSING | Health and telemetry sources exist. | No SLI/SLO model, objective evaluation, alert route verification or burn-rate decision. |
| Incident/RCA/feedback | MISSING | Deployment failures and logs are retained. | No incident, RCA, problem, feedback or backlog integration and no deployment/incident correlation. |
| DR/backup acceptance | UNVERIFIED | Architecture documents mention requirements; no executable evidence contract was found. | Persist backup/restore/DR test evidence, RPO/RTO and acceptance gate from authorized providers. |

## 11. Critical gaps

### P0 — release-governance blockers

1. **No shared governance engine.** Security thresholds, pipeline failure behavior, CD blockers and performance gates cannot be composed into one inherited, versioned decision.
2. **No formal change record or change-risk classification.** A release cannot produce the document-required change package or risk-proportionate controls.
3. **No SoD.** A user with approval permission is not prevented from approving their own release/deployment.
4. **Exceptions are not policy waivers.** Security finding exceptions do not bind the exact rule/version/release and do not automatically influence or expire gate decisions.
5. **Evidence completeness is insufficient.** SBOM, artifact signature/attestation, OSS license, architecture, privacy, IaC, UAT business acceptance, rollback test and operational readiness evidence are absent.
6. **No immutable cross-domain decision ledger.** Existing audit tables cover only selected domains.

### P1 — enterprise completeness gaps

- requirement/ADR/test/defect/incident traceability;
- project/environment/component-specific authorization and governance roles;
- SLO/alert/incident/DR acceptance and feedback loop;
- FinOps/cost controls and infrastructure drift;
- normalized API regression, accessibility, resilience and DAST evidence;
- frontend governance workspace and automated frontend tests.

## 12. Minimal implementation order

The target is one shared engine with domain adapters, not replacement of working CI/CD/security/deployment services.

### Batch 1 — Governance contracts and inherited policy resolver (P0)

- Add provider-neutral policy definition/version/assignment contracts.
- Scope assignments dynamically to organization, project, environment and component.
- Resolve deterministic inheritance and persist the resolved policy version/hash.
- Define one evaluation result: `PASS`, `FAIL`, `EXCEPTION_REQUIRED`, `UNAVAILABLE`, with reason codes and evidence references.
- Adapt—not rewrite—`security_policy.py`, pipeline failure policy, performance blockers and CD blockers.

**Acceptance:** identical input and policy version always produce the same persisted decision; cross-tenant reads/writes fail; parent mandatory rules cannot be silently weakened.

### Batch 2 — Immutable governance ledger, risk, exception and change record (P0)

- Add append-only decision/evidence events with actor, subject, scope, correlation, policy hash and timestamps.
- Add release/change risk classification and formal exception lifecycle.
- Add change record and SoD/quorum/expiry checks.
- Reuse release, bundle, approval, deployment and security-finding identities.

**Acceptance:** every release decision is explainable from immutable inputs; self-approval is rejected; expired/revoked exceptions fail closed.

### Batch 3 — Consolidated release-readiness evaluator (P0)

- Evaluate build/test/security, immutable digest, license/SBOM/signature, architecture, privacy, IaC, performance, UAT, rollback and operational readiness requirements.
- Produce one readiness snapshot and evidence-completeness manifest.
- Make release creation/target promotion consume the snapshot without duplicating existing executor logic.

**Acceptance:** missing/unavailable required evidence blocks; non-required evidence is reported accurately; no successful result is fabricated.

### Batch 4 — Missing automated gate adapters (P0/P1)

- Add SBOM/license and signing/provenance first.
- Add IaC policy, architecture/technology standards, API regression and DAST adapters.
- Add React coverage threshold and formal performance/SLO policy mapping.

**Acceptance:** each adapter supplies bounded normalized evidence to the common engine and preserves native report references.

### Batch 5 — Traceability and operational governance (P1)

- Add external-reference contracts for objective/requirement/ADR/test/defect/change/incident instead of duplicating source systems.
- Add SLO, alert readiness, incident/RCA, DR/backup and FinOps evidence adapters.
- Correlate production signals back to release, commit, project, environment and component.

**Acceptance:** the p8 business-to-incident chain is queryable with explicit missing-link states.

### Batch 6 — Frontend governance workspace (P1, after APIs)

- Add policy inventory/versions/assignments, readiness, risk/change and decision-ledger views using existing design/RBAC patterns.
- Preserve existing Security, Deployments, Monitoring and DORA screens.
- Keep Approvals & Promotions UI and QAOps evidence integration on hold.

**Acceptance:** the browser never performs cross-project aggregation or policy decisions; all states come from authorized paginated APIs with loading/empty/error/unavailable treatment.

## 13. Preserve list

Do not replace or duplicate:

- pipeline templates, execution engine, step failure semantics or persisted logs;
- scanner normalization, finding fingerprints, remediation workflow or redaction;
- release constraints, immutable SHA256 images, release bundles or promotion idempotency;
- deployment/migration/health/rollback executors and evidence;
- tenant authorization dependencies and existing role permissions;
- monitoring, DORA, performance and Azure adapters;
- existing DEV and selected-environment delivery behavior.

The governance engine should orchestrate and record decisions over these capabilities through adapters. It should not become another CI/CD executor, scanner, deployment service or telemetry store.
