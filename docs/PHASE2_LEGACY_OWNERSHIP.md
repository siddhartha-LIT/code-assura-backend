# Phase 2 legacy ownership review

No legacy project is assigned automatically. Migration `2d7f9a4c6b81` only adds
the nullable ownership key and identity tables.

1. Apply the reviewed migration in a controlled environment.
2. Run `python scripts/inventory_legacy_project_ownership.py` with read-only DB
   credentials and retain its project/pipeline/run counts as the review input.
3. Have an authorized administrator map every project ID to a verified
   organization. Quarantine ambiguous projects; never infer ownership from names,
   repositories, emails, or the frontend account selector.
4. Backfill only reviewed project mappings in a separate Phase 3 migration or
   controlled administrative job. Descendant ownership remains inherited through
   project -> pipeline -> run -> logs/artifacts, including future QAOps access.
5. Validate zero unowned projects, tenant-safe join counts, worker identities, and
   cross-tenant denial tests before making `projects.organization_id` non-null or
   enabling authorization enforcement.
