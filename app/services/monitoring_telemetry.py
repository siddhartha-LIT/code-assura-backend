"""Bounded, read-only live telemetry providers for local and Azure ACA targets."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.schemas.monitoring import (
    MonitoringAvailability,
    MonitoringMetricSample,
    MonitoringResourceObservation,
)

_ACA_API = "2025-07-01"
_METRIC_NAMES = (
    "Requests",
    "UsageNanoCores",
    "WorkingSetBytes",
    "Replicas",
)


@dataclass(frozen=True, slots=True)
class LiveTelemetry:
    current_health: str = "UNKNOWN"
    availability: MonitoringAvailability = field(
        default_factory=lambda: MonitoringAvailability(
            state="UNAVAILABLE", reason="No live telemetry provider is configured"
        )
    )
    active_revision: str | None = None
    metrics: dict[str, MonitoringMetricSample] = field(default_factory=dict)
    related_jobs: tuple[MonitoringResourceObservation, ...] = ()


class LiveTelemetryProvider(Protocol):
    async def observe(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        environment: str,
        component_id: UUID,
        binding: dict[str, object],
        start: datetime,
        end: datetime,
    ) -> LiveTelemetry: ...


def _availability(
    state: str,
    reason: str | None,
    source: str,
    observed_at: datetime,
    freshness_seconds: int,
) -> MonitoringAvailability:
    return MonitoringAvailability(
        state=state,
        reason=reason,
        source=source,
        observed_at=observed_at,
        fresh_until=observed_at + timedelta(seconds=freshness_seconds),
    )


class LocalHealthTelemetryProvider:
    """Probe only exact, operator-configured scopes and allowlisted hosts."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        sources_json: str,
        allowed_hosts: tuple[str, ...],
        allow_http: bool,
        timeout_seconds: float,
        freshness_seconds: int,
    ) -> None:
        self._client = client
        self._allowed_hosts = {item.casefold() for item in allowed_hosts if item}
        self._allow_http = allow_http
        self._timeout = timeout_seconds
        self._freshness = freshness_seconds
        self._configuration_error: str | None = None
        try:
            parsed = json.loads(sources_json or "{}")
            if not isinstance(parsed, dict) or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in parsed.items()
            ):
                raise ValueError
            self._sources = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            self._sources = {}
            self._configuration_error = (
                "Local monitoring source configuration is invalid"
            )

    @staticmethod
    def scope_key(organization_id, project_id, environment, component_id) -> str:
        return f"{organization_id}:{project_id}:{environment}:{component_id}"

    def has_source(self, **scope) -> bool:
        return self.scope_key(**scope) in self._sources

    def _validated_url(self, url: str) -> str:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").casefold()
        if (
            parsed.scheme not in {"http", "https"}
            or not host
            or parsed.username
            or parsed.password
            or parsed.fragment
            or host not in self._allowed_hosts
            or (parsed.scheme == "http" and not self._allow_http)
        ):
            raise ValueError("Local health source is not authorized")
        return url

    async def observe(self, **scope) -> LiveTelemetry:
        observed_at = datetime.now(UTC)
        if self._configuration_error:
            return LiveTelemetry(
                availability=_availability(
                    "UNAVAILABLE",
                    self._configuration_error,
                    "local_health_probe",
                    observed_at,
                    self._freshness,
                )
            )
        url = self._sources.get(self.scope_key(**scope))
        if not url:
            return LiveTelemetry()
        try:
            authorized_url = self._validated_url(url)
        except ValueError as exc:
            return LiveTelemetry(
                availability=_availability(
                    "UNAVAILABLE",
                    str(exc),
                    "local_health_probe",
                    observed_at,
                    self._freshness,
                )
            )
        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    self._client.get,
                    authorized_url,
                    timeout=self._timeout,
                    follow_redirects=False,
                    headers={"Accept": "application/json"},
                ),
                timeout=self._timeout + 0.5,
            )
        except (TimeoutError, httpx.HTTPError):
            return LiveTelemetry(
                current_health="UNKNOWN",
                availability=_availability(
                    "UNAVAILABLE",
                    "Authorized local health source did not respond",
                    "local_health_probe",
                    observed_at,
                    self._freshness,
                ),
            )
        healthy = 200 <= response.status_code < 300
        return LiveTelemetry(
            current_health="HEALTHY" if healthy else "UNHEALTHY",
            availability=_availability(
                "PARTIAL",
                "Container metrics are unavailable from the local health source",
                "local_health_probe",
                observed_at,
                self._freshness,
            ),
        )


class AzureContainerAppsTelemetryProvider:
    def __init__(
        self,
        connections,
        transport,
        *,
        client: httpx.Client | None = None,
        probe_timeout_seconds: float = 3,
        freshness_seconds: int,
    ) -> None:
        self._connections = connections
        self._transport = transport
        self._client = client
        self._probe_timeout = probe_timeout_seconds
        self._freshness = freshness_seconds

    @staticmethod
    def _require_resource(binding, resource_id, expected_type):
        parts = [item for item in str(resource_id).strip().split("/") if item]
        lowered = [item.casefold() for item in parts]
        try:
            subscription = parts[lowered.index("subscriptions") + 1]
            group = parts[lowered.index("resourcegroups") + 1]
            provider = lowered.index("providers")
            resource_type = "/".join(parts[provider + 1 : provider + 3]).casefold()
        except (ValueError, IndexError) as exc:
            raise ValueError(
                "Configured Azure telemetry resource ID is invalid"
            ) from exc
        if (
            subscription.casefold()
            != str(binding.get("subscription_id", "")).casefold()
            or group.casefold()
            != str(binding.get("resource_group", "")).casefold()
            or resource_type != expected_type.casefold()
        ):
            raise ValueError(
                "Azure telemetry resource is outside its authorized binding"
            )

    @staticmethod
    def _properties(resource):
        value = resource.get("properties") if isinstance(resource, dict) else None
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _health_target(properties, binding) -> str | None:
        runtime = binding.get("runtime")
        runtime = runtime if isinstance(runtime, dict) else {}
        health_path = str(runtime.get("health_path") or "").strip()
        configuration = properties.get("configuration")
        configuration = configuration if isinstance(configuration, dict) else {}
        ingress = configuration.get("ingress")
        ingress = ingress if isinstance(ingress, dict) else {}
        fqdn = str(ingress.get("fqdn") or "").strip().casefold()
        if not health_path or not fqdn:
            return None
        path = urlsplit(health_path)
        host = urlsplit(f"https://{fqdn}")
        if (
            not health_path.startswith("/")
            or health_path.startswith("//")
            or len(health_path) > 512
            or path.scheme
            or path.netloc
            or path.query
            or path.fragment
            or host.hostname != fqdn
            or host.port is not None
            or host.path
        ):
            raise ValueError("Configured ACA health target is invalid")
        return f"https://{fqdn}{health_path}"

    async def _probe_health(self, properties, binding):
        if self._client is None:
            return None, None, False
        try:
            target = self._health_target(properties, binding)
        except ValueError as exc:
            return "DEGRADED", str(exc), True
        if target is None:
            return None, None, False
        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    self._client.get,
                    target,
                    timeout=self._probe_timeout,
                    follow_redirects=False,
                    headers={"Accept": "application/json"},
                ),
                timeout=self._probe_timeout + 0.5,
            )
        except (TimeoutError, httpx.HTTPError):
            return "DEGRADED", "Configured ACA health endpoint did not respond", True
        if 200 <= response.status_code < 300:
            return "HEALTHY", None, True
        return (
            "UNHEALTHY",
            f"Configured ACA health endpoint returned HTTP {response.status_code}",
            True,
        )

    @staticmethod
    def _metric_samples(payload, observed_at):
        samples: dict[str, MonitoringMetricSample] = {}
        for metric in payload.get("value", []) if isinstance(payload, dict) else []:
            if not isinstance(metric, dict):
                continue
            name_value = metric.get("name")
            name = (
                str(name_value.get("value") or "")
                if isinstance(name_value, dict)
                else str(name_value or "")
            )
            unit = str(metric.get("unit") or "Count")
            points: list[dict[str, Any]] = []
            for series in metric.get("timeseries", []):
                if isinstance(series, dict):
                    points.extend(
                        item
                        for item in series.get("data", [])
                        if isinstance(item, dict)
                    )
            point = next(
                (
                    item
                    for item in reversed(points)
                    if any(
                        item.get(key) is not None
                        for key in ("average", "total", "maximum")
                    )
                ),
                None,
            )
            if not name or not point:
                continue
            value = next(
                point[key]
                for key in ("average", "total", "maximum")
                if point.get(key) is not None
            )
            sample_time = observed_at
            raw_time = point.get("timeStamp") or point.get("timestamp")
            if raw_time:
                try:
                    parsed_time = datetime.fromisoformat(
                        str(raw_time).replace("Z", "+00:00")
                    )
                    if parsed_time.tzinfo:
                        sample_time = parsed_time.astimezone(UTC)
                except ValueError:
                    pass
            samples[name] = MonitoringMetricSample(
                value=float(value),
                unit=unit,
                observed_at=sample_time,
                source="azure_monitor_metrics",
            )
        return samples

    async def observe(self, **scope) -> LiveTelemetry:
        observed_at = datetime.now(UTC)
        binding = scope["binding"]
        resource_id = str(binding.get("container_app_resource_id", ""))
        try:
            self._require_resource(binding, resource_id, "microsoft.app/containerapps")
            connection = await asyncio.to_thread(
                self._connections.authorize_resource_operation,
                scope["organization_id"],
                UUID(str(binding["azure_connection_id"])),
                str(binding["subscription_id"]),
            )
            app, revisions = await asyncio.gather(
                asyncio.to_thread(
                    self._transport.get_resource,
                    connection,
                    resource_id,
                    _ACA_API,
                ),
                asyncio.to_thread(
                    self._transport.list_resources,
                    connection,
                    f"{resource_id}/revisions",
                    _ACA_API,
                ),
            )
        except Exception as exc:
            return LiveTelemetry(
                availability=_availability(
                    "UNAVAILABLE",
                    str(getattr(exc, "safe_message", str(exc)))[:500],
                    "azure_resource_manager",
                    observed_at,
                    self._freshness,
                )
            )
        properties = self._properties(app)
        revision_name = str(properties.get("latestReadyRevisionName") or "")
        revision = next(
            (item for item in revisions if str(item.get("name")) == revision_name),
            None,
        )
        revision_properties = self._properties(revision or {})
        health = str(revision_properties.get("healthState") or "").casefold()
        provisioning = str(properties.get("provisioningState") or "").casefold()
        if health == "healthy" and provisioning in {"succeeded", "provisioned"}:
            current_health = "HEALTHY"
        elif health in {"unhealthy", "failed"} or provisioning in {
            "failed",
            "degraded",
        }:
            current_health = "UNHEALTHY"
        elif health or provisioning:
            current_health = "DEGRADED"
        else:
            current_health = "UNKNOWN"
        probe_health, health_reason, health_probed = await self._probe_health(
            properties, binding
        )
        if probe_health is not None:
            current_health = probe_health
        metrics: dict[str, MonitoringMetricSample] = {}
        metric_reason = None
        query_metrics = getattr(self._transport, "query_metrics", None)
        if callable(query_metrics):
            start = scope["start"].astimezone(UTC).isoformat().replace("+00:00", "Z")
            end = scope["end"].astimezone(UTC).isoformat().replace("+00:00", "Z")
            timespan = f"{start}/{end}"
            try:
                payload = await asyncio.to_thread(
                    query_metrics,
                    connection,
                    resource_id,
                    _METRIC_NAMES,
                    timespan,
                )
                metrics = self._metric_samples(payload, observed_at)
            except Exception as exc:
                metric_reason = str(getattr(exc, "safe_message", str(exc)))[:500]
        else:
            metric_reason = "Azure transport has no metrics integration"
        jobs = await self._jobs(connection, binding, observed_at)
        state = "AVAILABLE" if current_health != "UNKNOWN" and metrics else "PARTIAL"
        reason = health_reason or metric_reason or (
            None if metrics else "Azure returned no container metric samples"
        )
        return LiveTelemetry(
            current_health=current_health,
            availability=_availability(
                state,
                reason,
                (
                    "azure_container_apps_https_health"
                    if health_probed
                    else "azure_container_apps"
                ),
                observed_at,
                self._freshness,
            ),
            active_revision=revision_name or None,
            metrics=metrics,
            related_jobs=jobs,
        )

    async def _jobs(self, connection, binding, observed_at):
        job_ids = {
            str(migration.get("job_resource_id"))
            for migration in binding.get("migrations", [])
            if isinstance(migration, dict) and migration.get("job_resource_id")
        }
        observations = []
        for job_id in sorted(job_ids):
            try:
                self._require_resource(binding, job_id, "microsoft.app/jobs")
                resource = await asyncio.to_thread(
                    self._transport.get_resource,
                    connection,
                    job_id,
                    _ACA_API,
                )
                state = str(
                    self._properties(resource).get("provisioningState") or "UNKNOWN"
                )
                availability = _availability(
                    "AVAILABLE",
                    None,
                    "azure_resource_manager",
                    observed_at,
                    self._freshness,
                )
            except Exception as exc:
                state = "UNKNOWN"
                availability = _availability(
                    "UNAVAILABLE",
                    str(getattr(exc, "safe_message", str(exc)))[:500],
                    "azure_resource_manager",
                    observed_at,
                    self._freshness,
                )
            observations.append(
                MonitoringResourceObservation(
                    resource_id=job_id,
                    resource_type="container_app_job",
                    state=state,
                    availability=availability,
                )
            )
        return tuple(observations)


class CompositeLiveTelemetryProvider:
    def __init__(self, local, azure) -> None:
        self._local = local
        self._azure = azure

    async def observe(self, **scope) -> LiveTelemetry:
        local_scope = {
            key: scope[key]
            for key in ("organization_id", "project_id", "environment", "component_id")
        }
        if self._local.has_source(**local_scope):
            return await self._local.observe(**local_scope)
        return await self._azure.observe(**scope)

