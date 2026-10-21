[CmdletBinding()]
param(
    [string]$Container = "devsecops-oltp",
    [string]$Database = "devsecops",
    [string]$DatabaseUser = "admin",
    [string]$Destination = "C:\Users\LohiyaGroup\OrvionBackups\devsecops",
    [switch]$WritersStopped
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

if (-not $WritersStopped) {
    throw "Drain and stop database writers, then rerun with -WritersStopped."
}

$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$destinationPath = [IO.Path]::GetFullPath($Destination)
$repoPrefix = $repoRoot.TrimEnd('\') + '\'
if ($destinationPath.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Backup destination must be outside the Git repository."
}

New-Item -ItemType Directory -Force -Path $destinationPath | Out-Null
$currentAccount = [Security.Principal.WindowsIdentity]::GetCurrent().Name
Invoke-Native "icacls.exe" @(
    $destinationPath,
    "/inheritance:r",
    "/grant:r",
    "${currentAccount}:(OI)(CI)F",
    "*S-1-5-18:(OI)(CI)F",
    "*S-1-5-32-544:(OI)(CI)F"
)

$image = Invoke-Native "docker" @(
    "inspect", "--format", "{{.Config.Image}}", $Container
) -Capture
if (($image | Select-Object -First 1).Trim() -ne "postgres:18") {
    throw "Expected $Container to use postgres:18."
}

$actualDatabase = Invoke-Native "docker" @(
    "exec", $Container, "psql", "-X", "-At", "-U", $DatabaseUser,
    "-d", $Database, "-c", "SELECT current_database();"
) -Capture
if (($actualDatabase | Select-Object -Last 1).Trim() -ne $Database) {
    throw "Connected database did not match the requested database."
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$baseName = "$Database-$stamp"
$dumpName = "$baseName.dump"
$globalsName = "$baseName-globals.sql"
$manifestName = "$baseName.manifest.json"
$remoteDump = "/tmp/orvion-$dumpName"
$remoteGlobals = "/tmp/orvion-$globalsName"
$dumpPath = Join-Path $destinationPath $dumpName
$globalsPath = Join-Path $destinationPath $globalsName
$manifestPath = Join-Path $destinationPath $manifestName
$partialDumpPath = "$dumpPath.partial"
$partialGlobalsPath = "$globalsPath.partial"

$manifestSql = @"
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
    $manifestJson = Invoke-Native "docker" @(
        "exec", $Container, "psql", "-X", "-At", "-U", $DatabaseUser,
        "-d", $Database, "-c", $manifestSql
    ) -Capture
    $manifest = ($manifestJson | Select-Object -Last 1) | ConvertFrom-Json

    Invoke-Native "docker" @(
        "exec", $Container, "pg_dump", "-U", $DatabaseUser, "-d", $Database,
        "--format=custom", "--no-owner", "--no-privileges", "--file=$remoteDump"
    )
    Invoke-Native "docker" @(
        "exec", $Container, "pg_dumpall", "-U", $DatabaseUser,
        "--globals-only", "--file=$remoteGlobals"
    )
    Invoke-Native "docker" @("cp", "${Container}:$remoteDump", $partialDumpPath)
    Invoke-Native "docker" @(
        "cp", "${Container}:$remoteGlobals", $partialGlobalsPath
    )

    if ((Get-Item -LiteralPath $partialGlobalsPath).Length -eq 0) {
        throw "Globals backup was empty."
    }
    Invoke-Native "docker" @(
        "run", "--rm", "--network", "none",
        "--mount", "type=bind,source=$destinationPath,target=/backup,readonly",
        "postgres:18", "pg_restore", "--list", "/backup/$dumpName.partial"
    ) | Out-Null

    Move-Item -LiteralPath $partialDumpPath -Destination $dumpPath
    Move-Item -LiteralPath $partialGlobalsPath -Destination $globalsPath

    $dumpHash = (Get-FileHash -LiteralPath $dumpPath -Algorithm SHA256).Hash
    $globalsHash = (Get-FileHash -LiteralPath $globalsPath -Algorithm SHA256).Hash
    "$dumpHash  $dumpName" | Set-Content -LiteralPath "$dumpPath.sha256" -Encoding ascii
    "$globalsHash  $globalsName" |
        Set-Content -LiteralPath "$globalsPath.sha256" -Encoding ascii
    $manifest | ConvertTo-Json -Depth 4 |
        Set-Content -LiteralPath $manifestPath -Encoding utf8

    foreach ($path in @(
        $dumpPath,
        $globalsPath,
        $manifestPath,
        "$dumpPath.sha256",
        "$globalsPath.sha256"
    )) {
        Invoke-Native "icacls.exe" @(
            $path,
            "/inheritance:r",
            "/grant:r",
            "${currentAccount}:F",
            "*S-1-5-18:F",
            "*S-1-5-32-544:F"
        )
    }

    Write-Output "Backup verified: $dumpPath"
    Write-Output "Manifest: $manifestPath"
    Write-Output "Globals backup contains sensitive role metadata; keep it protected."
}
catch {
    Remove-Item -LiteralPath $partialDumpPath, $partialGlobalsPath `
        -Force -ErrorAction SilentlyContinue
    throw
}
finally {
    & docker exec $Container rm -f -- $remoteDump $remoteGlobals *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Could not remove one or more named temporary container files."
    }
}
