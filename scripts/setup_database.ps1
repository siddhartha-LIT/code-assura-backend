<#
.SYNOPSIS
Sets up the databases and the backend for local development.

.DESCRIPTION
Starts PostgreSQL and ClickHouse in Docker, installs the dependencies,
applies the Alembic migrations and creates the ClickHouse schema.
#>

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "Starting PostgreSQL and ClickHouse via Docker Compose..." -ForegroundColor Cyan
docker compose up -d oltp-db olap-db

Write-Host "Waiting for PostgreSQL to be ready..." -ForegroundColor Cyan
$ready = $false
for ($attempt = 1; $attempt -le 30; $attempt++) {
    docker exec devsecops-oltp sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | Out-Null
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
    Write-Host "Waiting... ($attempt/30)"
    Start-Sleep -Seconds 2
}
if (-not $ready) {
    Write-Host "PostgreSQL failed to become ready in time." -ForegroundColor Red
    exit 1
}

Write-Host "Installing dependencies..." -ForegroundColor Cyan
pip install -r requirements.txt

Write-Host "Applying database migrations..." -ForegroundColor Cyan
alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "migrations failed" }

Write-Host "Applying OLAP schema to ClickHouse..." -ForegroundColor Cyan
python scripts/setup_olap.py

Write-Host "Setup complete. Start the backend with:" -ForegroundColor Green
Write-Host "  python scripts/run_local.py --no-migrate   # http://localhost:8000"
