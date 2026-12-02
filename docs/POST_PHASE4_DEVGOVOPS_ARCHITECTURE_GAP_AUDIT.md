# Governance architecture verification status

Current review: 2 December 2026. This replaces the post-Phase-4 point-in-time score with a source-and-environment verification map. The former 64-requirement score is retained in Git history; it is not a current certification or percentage.

## Architecture in source

The governance module contains a versioned policy lifecycle, assignment and evaluation paths, framework/control catalogs, risk/change/exception records, release readiness snapshots, operational evidence, traceability, KPI queries and a ledger verification API. `app/api/v1/governance.py`, `app/services/governance_service.py`, `app/models/governance.py`, and `app/governance/` are the implementation entry points. The release-bundle hook in `app/services/project_delivery_service.py` uses SHADOW processing.

## Verified versus unknown

| Claim | Current evidence |
| --- | --- |
| Backend governance code exists | Source routes, service, models and tests inspected |
| CodeAssura DEV API/frontend are deployed | Azure Container Apps revisions were active and healthy on 2 December 2026, scaled to zero at inspection |
| Latest feature branch is the deployed image | Not verified; image digest was not mapped to a Git commit |
| Migrations and governance data are present in the live DB | Not verified |
| Frontend governance workflow and policy enforcement operate end to end | Not verified |
| Production readiness or compliance coverage | Not assessed by this source review |

For a current requirement-by-requirement score, rerun the 64-item assessment against the matching deployed commit, database, frontend, and runtime evidence. See [governance implementation and verification](DEVGOVOPS_GAP_ANALYSIS.md) for the developer checks.
