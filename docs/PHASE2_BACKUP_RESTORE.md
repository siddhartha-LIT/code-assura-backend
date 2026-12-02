# DEV database backup and restore drill

Reviewed against `scripts/backup_dev_database.ps1` and `scripts/verify_dev_restore.ps1` on 2 December 2026. These scripts are for an explicitly selected development PostgreSQL container; they do not run from application startup or Azure deployment. Do not use them against Azure DEV or customer data without an approved environment-specific recovery plan.

## Backup

Stop/drain all writers and record a maintenance window. Choose a destination **outside the Git repository**; the script's built-in path is specific to the original workstation, so pass your own:

```powershell
.\scripts\backup_dev_database.ps1 -WritersStopped -Destination 'D:\approved-backups\codeassura-dev'
```

The script checks the PostgreSQL container, creates a custom-format archive and cluster globals, records counts/Alembic revision, writes checksums and a manifest, restricts Windows ACLs, and checks `pg_restore` readability. The globals file can contain password hashes. Keep all outputs encrypted and access-restricted; never commit them.

## Restore verification

Select one archive and run a disposable restore drill:

```powershell
.\scripts\verify_dev_restore.ps1 -BackupPath 'D:\approved-backups\codeassura-dev\<archive>.dump'
```

The script validates its checksum/manifest, restores into an unexposed disposable PostgreSQL 18 container, compares schema and row counts, and removes its labeled temporary container. Confirm the script's container name is not used by another process before the drill. For full recovery, restore roles/globals separately under a reviewed plan; this verification drill does not mutate the original database.

PostgreSQL archives exclude encryption keys, application secrets/configuration, images, ClickHouse, external object storage and Azure resource definitions. Back those up through their separate controls and record the matching source commit/image digest. Confirm the actual target database revision before promoting a new backend image. See [current status](CURRENT_STATUS.md).
