# Observability setup and deployment scope

Reviewed 2 December 2026. The repository contains application metrics/tracing support and a local observability overlay. The CodeAssura Azure DEV API/frontend Container Apps are deployed, but this review did not verify a Prometheus/Grafana/Loki/Tempo stack or live telemetry ingestion in Azure.

## Local overlay

`docker-compose.observability.yml` defines Prometheus, Grafana OSS, an OpenTelemetry Collector, Tempo, Loki OSS, and Grafana Alloy. Configure a git-ignored metrics token file and Grafana administrator password, then start the overlay from a developer environment:

```powershell
docker compose -f docker-compose.yml -f docker-compose.observability.yml --profile observability up -d --build
```

Prometheus, Grafana and Loki bind to loopback in the local overlay. Metrics endpoints require a bearer token and are omitted from OpenAPI. Container logs are collected only from explicitly labeled services. Pipeline command output follows the application's redaction and persistence path; raw ephemeral workload logs are not a substitute for the cursor log API. Keep local volumes and credentials out of Git.

## Azure DEV verification

The read-only Azure inspection confirmed CodeAssura backend/frontend app revisions, not an observability stack. Before calling Azure telemetry operational, verify the deployed image/configuration, private exporter or scrape paths, authenticated metrics, trace/log destinations, diagnostic settings, retention, alerts, and a real request trace. The backend was scaled to zero at inspection, so no live request or telemetry probe was performed. See [current status](CURRENT_STATUS.md).

A private production OSS stack, Blob-backed retention, and optional ACA platform diagnostic ingestion are deployment designs, not capabilities proven by this review. Application logs, pipeline logs, identity audit and governance ledger serve different purposes and must keep their own access and retention controls.
