"""Monitoring views over genuine, persisted deployment evidence.

This service deliberately does not infer current health from historical deployment
success. A future runtime telemetry adapter can replace the explicit UNKNOWN state.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.schemas.monitoring import (
    MonitoringAvailability,
    MonitoringHealthEvidence,
    MonitoringOverview,
    MonitoringServiceHealth,
    MonitoringServicePage,
    MonitoringWindow,
)

MAX_WINDOW = timedelta(days=31)


def monitoring_window(
    start: datetime | None, end: datetime | None
) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    resolved_end = end or now
    resolved_start = start or (resolved_end - timedelta(hours=1))
    if resolved_start.tzinfo is None or resolved_end.tzinfo is None:
        raise ValueError("monitoring time range must include a timezone")
    resolved_start = resolved_start.astimezone(UTC)
    resolved_end = resolved_end.astimezone(UTC)
    if resolved_start >= resolved_end:
        raise ValueError("monitoring start must be before end")
    if resolved_end - resolved_start > MAX_WINDOW:
        raise ValueError("monitoring time range cannot exceed 31 days")
    if resolved_end > now + timedelta(minutes=5):
        raise ValueError("monitoring end cannot be in the future")
    return resolved_start, resolved_end


def _record_time(record: dict[str, object]) -> datetime | None:
    value = record.get("finished_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


class MonitoringQueryService:
    def __init__(
        self,
        projects,
        project_delivery,
        telemetry=None,
        max_live_targets: int = 100,
    ) -> None:
        self._projects = projects
        self._delivery = project_delivery
        self._telemetry = telemetry
        self._max_live_targets = max_live_targets

    def _scope(self, organization_id, project_id, environment, component_id):
        project = self._projects.get_for_organization(project_id, organization_id)
        configurations = self._delivery.list_configurations(
            organization_id, project_id
        )
        latest = configurations[0] if configurations else None
        bindings = list(latest.bindings) if latest else []
        if environment:
            bindings = [
                item
                for item in bindings
                if str(item.get("environment", "")).casefold()
                == environment.casefold()
            ]
        if component_id:
            bindings = [
                item
                for item in bindings
                if str(item.get("component_id")) == str(component_id)
            ]
        return project, bindings

    def overview(
        self,
        organization_id: UUID,
        project_id: UUID,
        start: datetime,
        end: datetime,
        environment: str | None = None,
        component_id: UUID | None = None,
    ) -> MonitoringOverview:
        project, bindings = self._scope(
            organization_id, project_id, environment, component_id
        )
        deployments = self._deployments(
            organization_id, project_id, start, end, environment, component_id
        )
        observations = sum(
            1
            for deployment in deployments
            for record in deployment.component_records
            if _record_time(record) is not None
            and str(record.get("health", "")).upper()
            in {"HEALTHY", "UNHEALTHY", "NOT_VERIFIED"}
        )
        availability = self._availability(bindings, observations)
        return MonitoringOverview(
            organization_id=organization_id,
            project_id=project_id,
            project_name=project.name,
            window=MonitoringWindow(start=start, end=end),
            availability=availability,
            environments=sorted(
                {str(item.get("environment")) for item in bindings}
            ),
            component_ids=sorted(
                {UUID(str(item["component_id"])) for item in bindings}, key=str
            ),
            configured_services=len(bindings),
            deployments_observed=len(deployments),
            health_observations=observations,
        )

    def services(
        self,
        organization_id: UUID,
        project_id: UUID,
        start: datetime,
        end: datetime,
        environment: str | None,
        component_id: UUID | None,
        offset: int,
        limit: int,
    ) -> MonitoringServicePage:
        _project, bindings = self._scope(
            organization_id, project_id, environment, component_id
        )
        deployments = self._deployments(
            organization_id, project_id, start, end, environment, component_id
        )
        items = [
            self._service_item(
                organization_id, project_id, binding, deployments, start, end
            )
            for binding in bindings
        ]
        items.sort(key=lambda item: (item.environment, str(item.component_id)))
        observed = sum(item.last_health_observation is not None for item in items)
        return MonitoringServicePage(
            items=items[offset : offset + limit],
            offset=offset,
            limit=limit,
            total=len(items),
            window=MonitoringWindow(start=start, end=end),
            availability=self._availability(bindings, observed),
        )

    async def live_services(
        self,
        organization_id: UUID,
        project_id: UUID,
        start: datetime,
        end: datetime,
        environment: str | None,
        component_id: UUID | None,
        offset: int,
        limit: int,
    ) -> MonitoringServicePage:
        page = self.services(
            organization_id,
            project_id,
            start,
            end,
            environment,
            component_id,
            offset,
            min(limit, self._max_live_targets),
        )
        if self._telemetry is None or not page.items:
            return page
        _project, bindings = self._scope(
            organization_id, project_id, environment, component_id
        )
        binding_by_key = {
            (str(item.get("environment")), str(item.get("component_id"))): item
            for item in bindings
        }
        semaphore = asyncio.Semaphore(8)

        async def hydrate(item):
            binding = binding_by_key[(item.environment, str(item.component_id))]
            try:
                async with semaphore:
                    live = await self._telemetry.observe(
                        organization_id=organization_id,
                        project_id=project_id,
                        environment=item.environment,
                        component_id=item.component_id,
                        binding=binding,
                        start=start,
                        end=end,
                    )
            except Exception:
                return item.model_copy(
                    update={
                        "telemetry": MonitoringAvailability(
                            state="UNAVAILABLE",
                            reason="Live telemetry provider failed safely",
                        )
                    }
                )
            reason = live.availability.reason
            return item.model_copy(
                update={
                    "current_health": live.current_health,
                    "current_health_reason": (
                        reason
                        or "Current health was observed from the configured live "
                        "provider"
                    ),
                    "telemetry": live.availability,
                    "active_revision": live.active_revision,
                    "metrics": live.metrics,
                    "related_jobs": list(live.related_jobs),
                }
            )

        items = await asyncio.gather(*(hydrate(item) for item in page.items))
        available = sum(
            item.telemetry.state in {"AVAILABLE", "PARTIAL"} for item in items
        )
        fresh_until_values = [
            item.telemetry.fresh_until
            for item in items
            if item.telemetry.fresh_until is not None
        ]
        observed_values = [
            item.telemetry.observed_at
            for item in items
            if item.telemetry.observed_at is not None
        ]
        availability = MonitoringAvailability(
            state=(
                "AVAILABLE"
                if available == len(items)
                and all(item.telemetry.state == "AVAILABLE" for item in items)
                else "PARTIAL"
                if available
                else "UNAVAILABLE"
            ),
            reason=(
                None
                if available == len(items)
                else (
                    f"Live telemetry available for {available} of "
                    f"{len(items)} services"
                )
            ),
            source="configured_live_telemetry_providers",
            observed_at=max(observed_values) if observed_values else datetime.now(UTC),
            fresh_until=min(fresh_until_values) if fresh_until_values else None,
        )
        return page.model_copy(update={"items": items, "availability": availability})

    async def live_overview(
        self,
        organization_id: UUID,
        project_id: UUID,
        start: datetime,
        end: datetime,
        environment: str | None = None,
        component_id: UUID | None = None,
    ) -> MonitoringOverview:
        overview = self.overview(
            organization_id,
            project_id,
            start,
            end,
            environment,
            component_id,
        )
        page = await self.live_services(
            organization_id,
            project_id,
            start,
            end,
            environment,
            component_id,
            0,
            self._max_live_targets,
        )
        complete = page.total <= self._max_live_targets
        healthy = (
            sum(item.current_health == "HEALTHY" for item in page.items)
            if complete and self._telemetry is not None
            else None
        )
        availability = page.availability
        if not complete:
            availability = availability.model_copy(
                update={
                    "state": "PARTIAL",
                    "reason": (
                        "Monitoring scope exceeds the configured live target "
                        "query limit"
                    ),
                }
            )
        return overview.model_copy(
            update={
                "availability": availability,
                "current_healthy_services": healthy,
            }
        )

    def _deployments(
        self, organization_id, project_id, start, end, environment, component_id
    ):
        return tuple(
            item
            for item in self._delivery.list_deployments(
                organization_id, project_id
            )
            if start <= item.updated_at <= end
            and (
                not environment
                or item.environment.value.casefold() == environment.casefold()
            )
            and (not component_id or component_id in item.component_ids)
        )

    @staticmethod
    def _availability(bindings, observations: int) -> MonitoringAvailability:
        if not bindings:
            return MonitoringAvailability(
                state="UNAVAILABLE",
                reason="No service bindings match the requested monitoring scope",
            )
        if observations:
            return MonitoringAvailability(
                state="PARTIAL",
                reason=(
                    "Persisted deployment health evidence is available; continuous "
                    "runtime telemetry is not configured"
                ),
                source="orvion_project_deployments",
            )
        return MonitoringAvailability(
            state="UNAVAILABLE",
            reason="No health telemetry was observed in the requested time range",
            source="orvion_project_deployments",
        )

    @staticmethod
    def _service_item(
        organization_id, project_id, binding, deployments, start, end
    ) -> MonitoringServiceHealth:
        environment = str(binding.get("environment"))
        component_id = UUID(str(binding["component_id"]))
        matching = [
            deployment
            for deployment in deployments
            if deployment.environment.value == environment
            and component_id in deployment.component_ids
        ]
        latest = max(matching, key=lambda item: item.updated_at) if matching else None
        record = None
        if latest:
            record = next(
                (
                    item
                    for item in latest.component_records
                    if str(item.get("component_id")) == str(component_id)
                ),
                None,
            )
        observed_at = _record_time(record) if record else None
        health = str(record.get("health", "NOT_VERIFIED")).upper() if record else ""
        evidence = None
        if observed_at and health in {"HEALTHY", "UNHEALTHY", "NOT_VERIFIED"}:
            evidence = MonitoringHealthEvidence(
                outcome=health,
                source="azure_container_apps_revision_verification",
                observed_at=observed_at,
                deployment_id=latest.id,
                revision=(
                    str(record.get("revision")) if record.get("revision") else None
                ),
            )
        telemetry = MonitoringAvailability(
            state="PARTIAL" if evidence else "UNAVAILABLE",
            reason=(
                "Historical deployment health evidence only; current runtime health "
                "requires a live telemetry provider"
                if evidence
                else "No health telemetry was observed in the requested time range"
            ),
            source="orvion_project_deployments",
            observed_at=observed_at,
        )
        return MonitoringServiceHealth(
            organization_id=organization_id,
            project_id=project_id,
            environment=environment,
            component_id=component_id,
            container_app_resource_id=str(binding.get("container_app_resource_id", "")),
            managed_environment_resource_id=str(
                binding.get("managed_environment_resource_id", "")
            ),
            telemetry=telemetry,
            last_deployment_id=latest.id if latest else None,
            last_deployment_status=latest.status.value if latest else None,
            last_deployment_observed_at=latest.updated_at if latest else None,
            last_health_observation=evidence,
        )

