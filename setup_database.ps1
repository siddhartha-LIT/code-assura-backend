<#
.SYNOPSIS
Sets up the OLTP (PostgreSQL) and OLAP (ClickHouse) databases for the DevSecOps Backend project.

.DESCRIPTION
This script starts the database containers using docker-compose, waits for them to be healthy,
installs the necessary Python dependencies for PostgreSQL, and runs Alembic migrations
to create the OLTP schema.
#>

$ErrorActionPreference = "Stop"

Write-Host "Starting OLTP and OLAP database servers via Docker Compose..." -ForegroundColor Cyan
docker-compose up -d

Write-Host "Waiting for OLTP database (PostgreSQL) to be ready..." -ForegroundColor Cyan
$maxRetries = 30
$retryCount = 0
$isReady = $false

while (-not $isReady -and $retryCount -lt $maxRetries) {
    # Check if pg_isready succeeds inside the container
    $result = docker exec devsecops-oltp pg_isready -U admin -d devsecops_oltp 2>&1
    if ($LASTEXITCODE -eq 0) {
        $isReady = $true
    } else {
        Start-Sleep -Seconds 2
        $retryCount++
        Write-Host "Waiting... ($retryCount/$maxRetries)"
    }
}

if (-not $isReady) {
    Write-Error "PostgreSQL failed to become ready in time."
    exit 1
}

Write-Host "Database containers are up and healthy!" -ForegroundColor Green

Write-Host "Installing Python dependencies (including psycopg2 for PostgreSQL)..." -ForegroundColor Cyan
pip install -r requirements.txt

if (-not (Test-Path -Path ".env")) {
    Write-Host "Creating .env file from .env.example..." -ForegroundColor Cyan
    Copy-Item -Path ".env.example" -Destination ".env"
}

Write-Host "Applying OLTP schema migrations via Alembic..." -ForegroundColor Cyan
alembic upgrade head

Write-Host "Applying OLAP schema to ClickHouse..." -ForegroundColor Cyan
python setup_olap.py

Write-Host "========================================================" -ForegroundColor Green
Write-Host "Setup Complete!" -ForegroundColor Green
Write-Host "OLTP Database (PostgreSQL) running on localhost:5432"
Write-Host "OLAP Database (ClickHouse) running on localhost:8123 (HTTP) / 9000 (Native)"
Write-Host ""
Write-Host "The application will automatically use the credentials from your .env file."
Write-Host "To start the application, run:"
Write-Host "uvicorn app.main:app --reload"
Write-Host "========================================================" -ForegroundColor Green
