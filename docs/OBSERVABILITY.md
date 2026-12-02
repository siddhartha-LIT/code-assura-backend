# Orvion observability deployment

> **Deployment scope (2 December 2026):** CodeAssura DEV backend/frontend
> Container Apps are deployed. This document describes the local observability
> overlay and a proposed private Azure OSS stack; the Azure stack was not
> verified in the [current status review](CURRENT_STATUS.md).

## Local Docker

The observability overlay adds self-hosted Prometheus, Grafana OSS, an
OpenTelemetry Collector, Tempo, Loki OSS, and Grafana Alloy. It uses real
application metrics, traces, and container logs; no fixture data is loaded.

Create a git-ignored file containing one strong metrics token, set
`METRICS_TOKEN_HOST_FILE` to its absolute path, set `GRAFANA_ADMIN_PASSWORD`, then:

```powershell
docker compose -f docker-compose.yml -f docker-compose.observability.yml --profile observability up -d --build
```

Prometheus, Grafana, and Loki bind to the local loopback interface. Metrics
endpoints require the bearer token and are omitted from OpenAPI. Loki itself has
no public authentication layer; only Grafana, Alloy, the collector, and the
authenticated Orvion log API may reach it in production. Local retention defaults
to seven days for metrics/logs and 24 hours for traces. Named volumes preserve all
three stores across container restarts. Back up those volumes before destructive
Docker maintenance.

Alloy reads only Docker containers explicitly labeled `orvion.logs=enabled`.
FastAPI is labeled by the overlay. Containerized workers must use the same label,
plus bounded `orvion.service` and `orvion.environment` labels. CI/CD command output
is centralized only after the existing secret redactor has persisted it; raw
ephemeral workload-container logs are deliberately not scraped.

## Azure Container Apps

Run the OSS stack on private Azure infrastructure using IaC. Recommended production
paths are:

- ACA applications and workers export OTLP logs/traces over a private endpoint to
  redundant OpenTelemetry Collectors. The collector sends traces to Tempo and logs
  to Loki's native `/otlp` endpoint. No public Loki endpoint is permitted.
- Prometheus scrapes authenticated internal application/worker endpoints. Grafana
  accesses Prometheus, Loki, and Tempo over the private network only.
- Replace local filesystem storage with durable Azure Blob-backed Loki/Tempo object
  storage, deploy Loki in an HA mode, enable encryption, backups, restore tests,
  retention, capacity alerts, and single-writer compactor ownership through IaC.
- ACA platform/system logs do not originate inside the application container.
  Capturing those requires ACA diagnostic settings and currently incurs Azure
  Monitor/Log Analytics ingestion and retention charges. Keep that existing adapter
  optional; application logs continue through private OTLP to the OSS stack.

Managed Prometheus, Managed Grafana, and other new paid monitoring services are not
required or configured. Azure Blob, compute, networking, backup, and optional ACA
platform-log ingestion still have normal Azure costs. This repository performs no
Azure provisioning, IAM mutation, or diagnostic-setting write.

