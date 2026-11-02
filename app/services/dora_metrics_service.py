from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from statistics import median
from uuid import UUID

from app.core.exceptions import EntityNotFoundError


class DoraMetricsService:
    """Calculate DORA signals only from tenant-authorized delivery evidence."""

    _FAILURES = {"FAILED", "PARTIALLY_DEPLOYED", "ROLLBACK_REQUIRED"}

    def __init__(self, projects, delivery, releases, runs, pipelines=None) -> None:
        self._projects = projects
        self._delivery = delivery
        self._releases = releases
        self._runs = runs
        self._pipelines = pipelines

    def metrics(
        self,
        organization_id: UUID,
        project_id: UUID,
        environment: str = "dev",
        days: int = 30,
    ) -> dict:
        project = self._projects.get_for_organization(project_id, organization_id)
        now = datetime.now(UTC)
        start = now - timedelta(days=days)
        all_deployments = self._delivery.list_deployments(organization_id, project_id)
        simulated = sum(item.status.value == "SIMULATED" for item in all_deployments)
        deployments = sorted(
            (
                item
                for item in all_deployments
                if item.environment.value == environment
                and item.created_at >= start
                and item.status.value != "SIMULATED"
            ),
            key=lambda item: item.created_at,
        )
        successes = [item for item in deployments if item.status.value == "SUCCEEDED"]
        failures = [item for item in deployments if item.status.value in self._FAILURES]
        terminal = successes + failures

        bundles = {
            item.id: item
            for item in self._delivery.list_bundles(organization_id, project_id)
        }
        lead_times: list[float] = []
        lead_time_points: list[tuple[date, float]] = []
        recent = []
        for deployment in successes:
            bundle = bundles.get(deployment.bundle_id)
            digests: list[str] = []
            commit_times: list[datetime] = []
            if bundle:
                digests = sorted({item.image_digest for item in bundle.items})
                for item in bundle.items:
                    try:
                        release = self._releases.get(organization_id, item.release_id)
                        run = self._runs.get(release.run_id)
                    except EntityNotFoundError:
                        continue
                    if run.commit_timestamp:
                        commit_times.append(run.commit_timestamp)
            if commit_times:
                lead_time = (
                    max(
                        0.0,
                        (deployment.updated_at - min(commit_times)).total_seconds(),
                    ) / 3600
                )
                lead_times.append(lead_time)
                lead_time_points.append((deployment.updated_at.date(), lead_time))
            recent.append(
                {
                    "id": str(deployment.id),
                    "status": deployment.status.value,
                    "environment": deployment.environment.value,
                    "started_at": deployment.created_at,
                    "finished_at": deployment.updated_at,
                    "component_count": len(deployment.component_ids),
                    "image_digests": digests,
                }
            )

        recovery_times: list[float] = []
        for failure in failures:
            recovered = next(
                (
                    item
                    for item in successes
                    if item.created_at > failure.updated_at
                ),
                None,
            )
            if recovered:
                recovery_times.append(
                    (recovered.updated_at - failure.updated_at).total_seconds() / 3600
                )

        daily: dict[date, dict[str, int]] = defaultdict(
            lambda: {"successful": 0, "failed": 0}
        )
        daily_lead: dict[date, list[float]] = defaultdict(list)
        daily_build: dict[date, list[float]] = defaultdict(list)
        if self._pipelines is not None:
            project_pipelines, _ = self._pipelines.list(project_id, 0, 1000)
            for pipeline in project_pipelines:
                pipeline_runs, _ = self._runs.list(pipeline.id, 0, 1000)
                for run in pipeline_runs:
                    if (
                        run.started_at is not None
                        and run.finished_at is not None
                        and run.finished_at >= start
                    ):
                        daily_build[run.finished_at.date()].append(
                            max(0.0, (run.finished_at - run.started_at).total_seconds())
                        )
        for day, value in lead_time_points:
            daily_lead[day].append(value)
        for item in deployments:
            key = item.updated_at.date()
            if item.status.value == "SUCCEEDED":
                daily[key]["successful"] += 1
            elif item.status.value in self._FAILURES:
                daily[key]["failed"] += 1
        trend = []
        for offset in range(days - 1, -1, -1):
            day = (now - timedelta(days=offset)).date()
            values = daily_lead[day]
            build_values = daily_build[day]
            trend.append(
                {
                    "date": day.isoformat(),
                    **daily[day],
                    "lead_time_hours": (
                        round(sum(values) / len(values), 2) if values else None
                    ),
                    "average_build_duration_seconds": (
                        round(sum(build_values) / len(build_values), 2)
                        if build_values
                        else None
                    ),
                }
            )

        failure_rate = 100 * len(failures) / len(terminal) if terminal else None
        frequency = len(successes) * 7 / days
        return {
            "generated_at": now,
            "project": {"id": str(project.id), "name": project.name},
            "environment": environment,
            "window_days": days,
            "metrics": {
                "deployment_frequency": self._metric(
                    frequency,
                    "deployments/week",
                    len(successes),
                    self._frequency_rating(frequency, len(successes)),
                ),
                "lead_time_for_changes": self._metric(
                    median(lead_times) if lead_times else None,
                    "hours",
                    len(lead_times),
                    self._lower_is_better_rating(
                        median(lead_times) if lead_times else None,
                        (24, 168, 720),
                    ),
                ),
                "change_failure_rate": self._metric(
                    failure_rate,
                    "percent",
                    len(terminal),
                    self._lower_is_better_rating(failure_rate, (15, 30, 45)),
                ),
                "mean_time_to_restore": self._metric(
                    median(recovery_times) if recovery_times else None,
                    "hours",
                    len(recovery_times),
                    self._lower_is_better_rating(
                        median(recovery_times) if recovery_times else None,
                        (1, 24, 168),
                    ),
                ),
            },
            "trend": trend,
            "recent_deployments": list(reversed(recent[-10:])),
            "evidence": {
                "actual_deployments": len(deployments),
                "simulated_deployments_excluded": simulated,
                "lead_time_samples": len(lead_times),
                "recovery_samples": len(recovery_times),
                "build_duration_samples": sum(map(len, daily_build.values())),
                "lead_time_method": "commit timestamp to successful deployment",
                "recovery_method": (
                    "failed deployment to next successful deployment; incident MTTR "
                    "requires an incident integration"
                ),
            },
        }

    @staticmethod
    def _metric(value: float | None, unit: str, samples: int, rating: str) -> dict:
        return {
            "value": round(value, 2) if value is not None else None,
            "unit": unit,
            "sample_size": samples,
            "available": value is not None,
            "rating": rating,
        }

    @staticmethod
    def _frequency_rating(value: float, samples: int) -> str:
        if not samples:
            return "NO_DATA"
        if value >= 7:
            return "ELITE"
        if value >= 1:
            return "HIGH"
        if value >= 0.25:
            return "MEDIUM"
        return "LOW"

    @staticmethod
    def _lower_is_better_rating(
        value: float | None, thresholds: tuple[float, float, float]
    ) -> str:
        if value is None:
            return "NO_DATA"
        if value <= thresholds[0]:
            return "ELITE"
        if value <= thresholds[1]:
            return "HIGH"
        if value <= thresholds[2]:
            return "MEDIUM"
        return "LOW"
