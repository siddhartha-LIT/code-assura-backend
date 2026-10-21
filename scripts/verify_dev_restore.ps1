[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$BackupPath,
    [string]$Container = "orvion-phase2-restore-check"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-Native {
    param(
        [Parameter(Mandatory)][string]$Command,
        [Parameter(Mandatory)][string[]]$Arguments,
        [switch]$Capture
    )

    if ($Capture) {
        $output = & $Command @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "$Command failed with exit code $LASTEXITCODE"
        }
        return $output
    }

    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Command failed with exit code $LASTEXITCODE"
    }
}

$resolvedBackup = (Resolve-Path -LiteralPath $BackupPath).Path
$backupDirectory = Split-Path -Parent $resolvedBackup
$dumpName = Split-Path -Leaf $resolvedBackup
$baseName = [IO.Path]::GetFileNameWithoutExtension($dumpName)
$manifestPath = Join-Path $backupDirectory "$baseName.manifest.json"
$checksumPath = "$resolvedBackup.sha256"
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Backup manifest not found: $manifestPath"
}
if (-not (Test-Path -LiteralPath $checksumPath -PathType Leaf)) {
    throw "Backup checksum not found: $checksumPath"
}

$expectedHash = ((Get-Content -LiteralPath $checksumPath -Raw).Trim() -split '\s+')[0]
$actualHash = (Get-FileHash -LiteralPath $resolvedBackup -Algorithm SHA256).Hash
if ($expectedHash -ne $actualHash) {
    throw "Backup checksum verification failed."
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json

$existing = & docker ps -a --filter "name=^/$Container$" --format "{{.Names}}"
if ($LASTEXITCODE -ne 0) {
    throw "Could not inspect Docker containers."
}
if ($existing) {
    throw "Refusing to reuse existing container: $Container"
}

$randomBytes = New-Object byte[] 32
$random = [Security.Cryptography.RandomNumberGenerator]::Create()
$random.GetBytes($randomBytes)
$random.Dispose()
$restorePassword = [Convert]::ToBase64String($randomBytes)
$started = $false

$verificationSql = @"
SELECT json_build_object(
  'database', current_database(),
  'projects', (SELECT count(*) FROM oltp.projects),
  'pipelines', (SELECT count(*) FROM oltp.pipelines),
  'runs', (SELECT count(*) FROM oltp.pipeline_runs),
  'organizations', (SELECT count(*) FROM identity.organizations),
  'users', (SELECT count(*) FROM identity.users),
  'memberships', (SELECT count(*) FROM identity.organization_memberships),
  'alembic_revision', (SELECT version_num FROM oltp.alembic_version),
  'oltp_schema', EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'oltp'),
  'scm_schema', EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'scm'),
  'identity_schema', EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'identity'),
  'foreign_keys', (
    SELECT count(*) FROM pg_constraint c
    JOIN pg_namespace n ON n.oid = c.connamespace
    WHERE c.contype = 'f' AND n.nspname IN ('oltp', 'scm', 'identity')
  ),
  'pipeline_project_fk', EXISTS (
    SELECT 1 FROM pg_constraint c
    JOIN pg_class child ON child.oid = c.conrelid
    JOIN pg_class parent ON parent.oid = c.confrelid
    WHERE c.contype = 'f' AND child.relname = 'pipelines'
      AND parent.relname = 'projects'
  ),
  'run_pipeline_fk', EXISTS (
    SELECT 1 FROM pg_constraint c
    JOIN pg_class child ON child.oid = c.conrelid
    JOIN pg_class parent ON parent.oid = c.confrelid
    WHERE c.contype = 'f' AND child.relname = 'pipeline_runs'
      AND parent.relname = 'pipelines'
  )
)::text;
"@

try {
    Invoke-Native "docker" @(
        "run", "-d", "--rm", "--name", $Container,
        "--label", "orvion.purpose=phase2-restore-verification",
        "--env", "POSTGRES_USER=restore_test",
        "--env", "POSTGRES_PASSWORD=$restorePassword",
        "--env", "POSTGRES_DB=devsecops_restore",
        "--mount", "type=bind,source=$backupDirectory,target=/backup,readonly",
        "postgres:18"
    ) | Out-Null
    $started = $true

    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        & docker exec $Container pg_isready -U restore_test -d devsecops_restore *> $null
        if ($LASTEXITCODE -eq 0) {
            $ready = $true
            break
        }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {
        throw "Disposable PostgreSQL did not become ready."
    }

    Invoke-Native "docker" @(
        "exec", $Container, "pg_restore", "--list", "/backup/$dumpName"
    ) | Out-Null
    Invoke-Native "docker" @(
        "exec", $Container, "pg_restore", "--exit-on-error", "--no-owner",
        "--no-privileges", "-U", "restore_test", "-d", "devsecops_restore",
        "/backup/$dumpName"
    )

    $actualJson = Invoke-Native "docker" @(
        "exec", $Container, "psql", "-X", "-At", "-U", "restore_test",
        "-d", "devsecops_restore", "-c", $verificationSql
    ) -Capture
    $actual = ($actualJson | Select-Object -Last 1) | ConvertFrom-Json
    foreach ($field in @(
        "projects", "pipelines", "runs", "organizations", "users",
        "memberships", "alembic_revision", "oltp_schema", "scm_schema",
        "identity_schema", "foreign_keys", "pipeline_project_fk", "run_pipeline_fk"
    )) {
        if ($actual.$field -ne $manifest.$field) {
            throw "Restore verification mismatch for $field."
        }
    }

    Write-Output "Restore verified against manifest: $manifestPath"
}
finally {
    $restorePassword = $null
    if ($started) {
        $inspect = & docker inspect $Container | ConvertFrom-Json
        $purpose = $inspect[0].Config.Labels.'orvion.purpose'
        if ($LASTEXITCODE -eq 0 -and $purpose -eq "phase2-restore-verification") {
            & docker stop $Container *> $null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Could not stop the verified temporary restore container."
            }
        }
        else {
            Write-Warning "Temporary container label did not match; it was not removed."
        }
    }
}
