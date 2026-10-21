# Phase 2 DEV backup and restore verification

These scripts are operator-controlled. They do not run from application startup,
Alembic, or CI/CD. Before backup, approve a maintenance window, drain pipelines,
and stop every process that can write to PostgreSQL.

## Create and verify a backup

Run from the backend repository in PowerShell:

```powershell
.\scripts\backup_dev_database.ps1 -WritersStopped
```

The script verifies the `postgres:18` container, writes a custom-format database
archive and cluster-globals SQL to
`C:\Users\LohiyaGroup\OrvionBackups\devsecops`, records source counts and the
Alembic revision, writes SHA-256 checksums, restricts Windows ACLs, and checks that
`pg_restore` can read the archive. The globals file can contain password hashes
and must receive the same protection as the database archive.

## Restore drill

Pass one reviewed archive explicitly:

```powershell
.\scripts\verify_dev_restore.ps1 -BackupPath `
  C:\Users\LohiyaGroup\OrvionBackups\devsecops\devsecops-YYYYMMDD-HHMMSS.dump
```

The script checks the checksum, creates an unexposed no-volume PostgreSQL 18
container with a random in-memory password, restores with `--no-owner`, and
compares schemas, project/pipeline/run counts, foreign-key count, and Alembic
revision with the backup manifest. It removes only its labeled temporary
container and never removes the backup.

For full disaster recovery into a brand-new trusted cluster, review and restore
the globals SQL before restoring the database archive. The verification drill
intentionally avoids changing cluster roles.

## Retention and recovery dependencies

Keep each pre-migration archive, globals file, manifest, and checksums until at
least 30 days after Phase 3 is stable and two newer restore-verified backups exist.
Deletion is a separately approved manual action; neither script deletes backups.

PostgreSQL backups do not contain repository credential encryption keys,
application `.env`/deployment configuration, container images, ClickHouse data,
or external artifact/object storage. Back up those items through their approved
secret and storage procedures and record the application commit and image digest.
PITR remains unavailable while PostgreSQL WAL archiving is disabled.

## Audit actor semantics

Audit rows bind user actors to an existing organization membership and bind
service actors to an organization-owned service principal through composite
foreign keys. `webhook` events use an organization-owned service principal;
future QAOps workers use `service`. `system` has no actor foreign key and is
reserved for trusted internal code. The authentication principal vocabulary
remains `user`/`service` deliberately: webhook and system are audit
classifications, not additional browser or bearer-token principal types.

Audit writers must derive organization and actor identifiers from the verified
principal or trusted execution context. They must never accept those identifiers
from an untrusted request body. Restrictive foreign-key deletion preserves actor
records referenced by historical audit events.
