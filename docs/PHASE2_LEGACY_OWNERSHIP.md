# Legacy project ownership review

Reviewed against the current identity model and `scripts/inventory_legacy_project_ownership.py` on 2 December 2026. Migration `2d7f9a4c6b81` introduced a nullable project organization key; newer IAM migrations exist. This repository does **not** establish the current ownership counts of Azure DEV or another database.

1. Identify the target database and image revision; take a recoverable backup and use read-only credentials for inventory.
2. Run `python scripts/inventory_legacy_project_ownership.py` and retain the project/pipeline/run counts and ambiguous cases.
3. Have an authorized administrator map each legacy project ID to a verified organization. Do not infer ownership from names, repositories, email or frontend selection.
4. Backfill only approved mappings through a reviewed migration or administrative job. Validate tenant-safe joins through project → pipeline → run → logs/artifacts and cross-tenant denial.
5. Check for unowned projects and access before enabling or broadening authentication. An unowned legacy project must not silently become visible to another tenant.

The prior 18 October 2026 inventory is not a current database fact. See [auth rollout readiness](PHASE5_AUTH_ROLLOUT_READINESS.md) and [current status](CURRENT_STATUS.md).
