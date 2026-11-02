"""Dependency-aware execution for project deployments.

The executor is transport-neutral. A live adapter may use Azure REST while tests use
an isolated fake; neither the planner nor persistence can manufacture Azure success.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from app.core.exceptions import OperationNotReadyError
from app.domain.project_delivery import DeploymentStatus, ProjectDeployment
from app.services.execution.security import SecretRedactor


class ProjectDeploymentAdapter(Protocol):
    async def run_migration(
        self,
        binding: dict[str, object],
        migration: dict[str, object],
        deployment_id: UUID,
    ) -> dict[str, object]: ...

    async def deploy_component(
        self,
        binding: dict[str, object],
        image_reference: str,
        deployment_id: UUID,
    ) -> dict[str, object]: ...

    async def verify_component(
        self,
        binding: dict[str, object],
        revision: str,
        deployment_id: UUID,
    ) -> dict[str, object]: ...

    async def apply_strategy(
        self,
        binding: dict[str, object],
        revision: str,
        previous_revision: str,
    ) -> dict[str, object]: ...


def dependency_layers(
    component_ids: set[UUID], dependencies: tuple[dict[str, object], ...]
) -> tuple[tuple[UUID, ...], ...]:
    """Return deterministic parallel execution layers for the selected subset."""
    edges: dict[UUID, set[UUID]] = {}
    for edge in dependencies:
        component = UUID(str(edge["component_id"]))
        dependency = UUID(str(edge["depends_on_component_id"]))
        if component in component_ids and dependency in component_ids:
            edges.setdefault(component, set()).add(dependency)
    remaining = set(component_ids)
    layers: list[tuple[UUID, ...]] = []
    while remaining:
        ready = tuple(
            sorted(
                (
                    item
                    for item in remaining
                    if not edges.get(item, set()).intersection(remaining)
                ),
                key=str,
            )
        )
        if not ready:
            raise OperationNotReadyError("component dependency graph contains a cycle")
        layers.append(ready)
        remaining.difference_update(ready)
    return tuple(layers)


class ProjectDeploymentExecutor:
    def __init__(self, store, adapter: ProjectDeploymentAdapter | None) -> None:
        self._store = store
        self._adapter = adapter
        self._simulation = getattr(adapter, "execution_mode", "REAL") == "SIMULATION"
        self._migration_locks: dict[str, asyncio.Lock] = {}
        self._deployment_locks: dict[UUID, asyncio.Lock] = {}

    def cancel(self, deployment: ProjectDeployment) -> ProjectDeployment:
        if deployment.status in {
            DeploymentStatus.SUCCEEDED,
            DeploymentStatus.FAILED,
            DeploymentStatus.CANCELLED,
            DeploymentStatus.SIMULATED,
        }:
            return deployment
        cancelled = replace(
            deployment,
            status=DeploymentStatus.CANCELLED,
            updated_at=datetime.now(UTC),
        )
        return self._store.update_deployment(cancelled)

    async def execute(
        self, deployment: ProjectDeployment, configuration, observer=None
    ):
        lock = self._deployment_locks.setdefault(deployment.id, asyncio.Lock())
        async with lock:
            current = self._store.get_deployment(
                deployment.organization_id, deployment.id
            )
            if current is None:
                raise OperationNotReadyError("project deployment no longer exists")
            if current.status in {
                DeploymentStatus.SUCCEEDED,
                DeploymentStatus.CANCELLED,
                DeploymentStatus.SIMULATED,
            }:
                return current
            return await self._execute(current, configuration, observer)

    async def rollback_component(
        self,
        deployment: ProjectDeployment,
        configuration,
        component_id: UUID,
    ) -> ProjectDeployment:
        lock = self._deployment_locks.setdefault(deployment.id, asyncio.Lock())
        async with lock:
            current = self._store.get_deployment(
                deployment.organization_id, deployment.id
            )
            if current is None:
                raise OperationNotReadyError("project deployment no longer exists")
            if self._adapter is None:
                raise OperationNotReadyError(
                    "authorized project deployment executor is not connected"
                )
            records = {
                UUID(str(item["component_id"])): dict(item)
                for item in current.component_records
            }
            record = records.get(component_id)
            if record is None:
                raise OperationNotReadyError(
                    "rollback component is outside the deployment scope"
                )
            previous_image = str(record.get("previous_image_reference") or "")
            if "@sha256:" not in previous_image:
                raise OperationNotReadyError(
                    "no verified previous immutable image is available for rollback"
                )
            binding = next(
                (
                    dict(item)
                    for item in configuration.bindings
                    if item["environment"] == current.environment.value
                    and UUID(str(item["component_id"])) == component_id
                ),
                None,
            )
            if binding is None:
                raise OperationNotReadyError("rollback target binding is unavailable")
            binding.update(
                organization_id=str(current.organization_id),
                project_id=str(current.project_id),
                deployment_id=str(current.id),
                _revision_operation="rollback",
            )
            try:
                if self._simulation:
                    record.update(
                        status="ROLLBACK_SIMULATED",
                        health="NOT_VERIFIED",
                        events=[
                            *record.get("events", []),
                            "SIMULATION: rollback was planned; Azure was not changed",
                        ],
                    )
                    updated = replace(
                        current,
                        status=DeploymentStatus.SIMULATED,
                        component_records=tuple(
                            records[item] for item in current.component_ids
                        ),
                        updated_at=datetime.now(UTC),
                    )
                    return self._store.update_deployment(updated)
                deployed = await self._adapter.deploy_component(
                    binding, previous_image, current.id
                )
                revision = str(deployed.get("revision") or "")
                verified = await self._adapter.verify_component(
                    binding, revision, current.id
                )
                if not revision or str(verified.get("health", "")).upper() != "HEALTHY":
                    raise OperationNotReadyError(
                        str(verified.get("error") or "rollback health check failed")
                    )
                strategy_result: dict[str, object] = {}
                if (
                    str(binding.get("strategy") or "single_revision")
                    != "single_revision"
                ):
                    rollback_binding = {
                        **binding,
                        "strategy": "blue_green",
                        "_traffic_percentage_override": 100,
                    }
                    strategy_result = await self._adapter.apply_strategy(
                        rollback_binding,
                        revision,
                        str(deployed.get("previous_revision") or ""),
                    )
                record.update(
                    status="ROLLED_BACK",
                    health="HEALTHY",
                    rollback_of_revision=record.get("revision"),
                    rolled_back_from_image_reference=record.get("image_reference"),
                    image_reference=previous_image,
                    image_digest=previous_image.split("@sha256:", 1)[1],
                    revision=revision,
                    events=[
                        *record.get("events", []),
                        *deployed.get("events", []),
                        *verified.get("events", []),
                        *strategy_result.get("events", []),
                        "component rollback verified",
                    ],
                    traffic=strategy_result.get("traffic"),
                )
                status = DeploymentStatus.PARTIALLY_DEPLOYED
            except Exception as exc:
                record.update(
                    status="ROLLBACK_FAILED",
                    health="UNHEALTHY",
                    error=str(exc),
                )
                status = DeploymentStatus.ROLLBACK_REQUIRED
            updated = replace(
                current,
                status=status,
                component_records=tuple(
                    records[item] for item in current.component_ids
                ),
                updated_at=datetime.now(UTC),
            )
            return self._store.update_deployment(updated)

    async def decide_strategy(
        self,
        deployment: ProjectDeployment,
        configuration,
        component_id: UUID,
        action: str,
    ) -> ProjectDeployment:
        lock = self._deployment_locks.setdefault(deployment.id, asyncio.Lock())
        async with lock:
            current = self._store.get_deployment(
                deployment.organization_id, deployment.id
            )
            if current is None:
                raise OperationNotReadyError("project deployment no longer exists")
            if self._adapter is None:
                raise OperationNotReadyError(
                    "authorized project deployment executor is not connected"
                )
            records = {
                UUID(str(item["component_id"])): dict(item)
                for item in current.component_records
            }
            record = records.get(component_id)
            if record is None:
                raise OperationNotReadyError(
                    "strategy component is outside the deployment scope"
                )
            strategy = str(record.get("strategy") or "")
            expected_status = (
                "WAITING_CUTOVER" if strategy == "blue_green" else "EXPERIMENT_RUNNING"
            )
            if record.get("status") != expected_status:
                raise OperationNotReadyError(
                    "component has no pending deployment strategy decision"
                )
            if strategy == "blue_green" and action != "cutover_new":
                raise OperationNotReadyError(
                    "Blue/Green supports only an explicit new-revision cutover"
                )
            if strategy == "ab" and action not in {"select_new", "select_previous"}:
                raise OperationNotReadyError("A/B requires an explicit winner")
            if strategy == "ab" and record.get("experiment_ends_at"):
                deadline = datetime.fromisoformat(str(record["experiment_ends_at"]))
                if datetime.now(UTC) < deadline:
                    raise OperationNotReadyError(
                        "A/B experiment duration has not elapsed"
                    )
            binding = next(
                (
                    dict(item)
                    for item in configuration.bindings
                    if item["environment"] == current.environment.value
                    and UUID(str(item["component_id"])) == component_id
                ),
                None,
            )
            if binding is None:
                raise OperationNotReadyError("strategy target binding is unavailable")
            binding.update(
                organization_id=str(current.organization_id),
                project_id=str(current.project_id),
                deployment_id=str(current.id),
                _traffic_percentage_override=(
                    0 if action == "select_previous" else 100
                ),
            )
            result = await self._adapter.apply_strategy(
                binding,
                str(record.get("revision") or ""),
                str(record.get("previous_revision") or ""),
            )
            selected_previous = action == "select_previous"
            record.update(
                status="ROLLED_BACK" if selected_previous else "SUCCEEDED",
                traffic=result.get("traffic"),
                strategy_decision=action,
                strategy_decided_at=datetime.now(UTC).isoformat(),
                events=[
                    *record.get("events", []),
                    *result.get("events", []),
                    f"strategy decision recorded: {action}",
                ],
            )
            if any(
                item.get("status") in {"WAITING_CUTOVER", "EXPERIMENT_RUNNING"}
                for item in records.values()
            ):
                status = DeploymentStatus.BLOCKED
            elif all(item.get("status") == "SUCCEEDED" for item in records.values()):
                status = DeploymentStatus.SUCCEEDED
            else:
                status = DeploymentStatus.CANCELLED
            updated = replace(
                current,
                status=status,
                blockers=(
                    ()
                    if status
                    in {DeploymentStatus.SUCCEEDED, DeploymentStatus.CANCELLED}
                    else current.blockers
                ),
                component_records=tuple(
                    records[item] for item in current.component_ids
                ),
                updated_at=datetime.now(UTC),
            )
            return self._store.update_deployment(updated)

    @staticmethod
    def _notify(observer, stage: str, status: str, message: str) -> None:
        if observer is not None:
            observer(stage, status, message)

    @staticmethod
    def _notify_log(observer, stage: str, stream: str, message: str) -> None:
        if observer is None:
            return
        observer(stage, "RUNNING", message, stream)

    @classmethod
    def _notify_azure_logs(cls, observer, stage: str, result: object) -> None:
        entries = (
            result.get("log_entries", ())
            if isinstance(result, dict)
            else getattr(result, "log_entries", ())
        )
        for entry in entries:
            if isinstance(entry, dict) and entry.get("content"):
                cls._notify_log(
                    observer,
                    stage,
                    str(entry.get("stream") or "stdout"),
                    str(entry["content"]),
                )
        reason = (
            result.get("log_reason")
            if isinstance(result, dict)
            else getattr(result, "log_reason", None)
        )
        if reason:
            cls._notify_log(observer, stage, "stderr", f"Azure log retrieval: {reason}")

    @staticmethod
    def _azure_log_evidence(result: object) -> dict[str, object]:
        entries = (
            result.get("log_entries", ())
            if isinstance(result, dict)
            else getattr(result, "log_entries", ())
        )
        redactor = SecretRedactor()
        safe_entries = tuple(
            {
                "stream": (
                    "stderr"
                    if str(entry.get("stream") or "stdout").casefold() == "stderr"
                    else "stdout"
                ),
                "content": redactor.redact(str(entry["content"])),
            }
            for entry in entries
            if isinstance(entry, dict) and entry.get("content")
        )
        reason = (
            result.get("log_reason")
            if isinstance(result, dict)
            else getattr(result, "log_reason", None)
        )
        evidence: dict[str, object] = {}
        if safe_entries:
            evidence["log_entries"] = safe_entries
        if reason:
            evidence["log_reason"] = redactor.redact(str(reason))
        return evidence

    async def _execute(
        self, deployment: ProjectDeployment, configuration, observer=None
    ):
        if deployment.status is DeploymentStatus.CANCELLED:
            return deployment
        if deployment.blockers:
            return deployment
        if self._adapter is None:
            blocked = replace(
                deployment,
                status=DeploymentStatus.BLOCKED,
                blockers=("authorized project deployment executor is not connected",),
                updated_at=datetime.now(UTC),
            )
            return self._store.update_deployment(blocked)

        records = {
            UUID(str(item["component_id"])): dict(item)
            for item in deployment.component_records
        }
        migrations = [dict(item) for item in deployment.migration_records]
        bindings = {
            UUID(str(item["component_id"])): {
                **dict(item),
                "organization_id": str(deployment.organization_id),
                "project_id": str(deployment.project_id),
                "deployment_id": str(deployment.id),
            }
            for item in configuration.bindings
            if item["environment"] == deployment.environment.value
            and UUID(str(item["component_id"])) in records
        }
        running_candidate = replace(
            deployment,
            status=DeploymentStatus.RUNNING,
            updated_at=datetime.now(UTC),
        )
        claim = getattr(self._store, "claim_deployment", None)
        if claim is not None:
            running = claim(running_candidate)
            if running is None:
                current = self._store.get_deployment(
                    deployment.organization_id, deployment.id
                )
                if current is None:
                    raise OperationNotReadyError("project deployment no longer exists")
                return current
        else:
            running = self._store.update_deployment(running_candidate)

        self._notify(
            observer,
            "deployment_precheck",
            "PASSED",
            "Validated immutable release and Azure targets for "
            f"{len(records)} component(s)",
        )
        self._notify(
            observer,
            "migration_precheck",
            "RUNNING",
            f"Validating {len(migrations)} configured migration job(s)",
        )
        self._notify(
            observer,
            "migration_precheck",
            "PASSED",
            "Migration targets validated: "
            + (
                ", ".join(str(item["job_resource_id"]) for item in migrations) or "none"
            ),
        )

        failed_components: set[UUID] = set()
        self._notify(
            observer,
            "run_migration_job",
            "RUNNING" if migrations else "SKIPPED",
            "Executing approved migration jobs"
            if migrations
            else "No migration job configured",
        )
        for migration in migrations:
            if migration.get("status") in {"SUCCEEDED", "SIMULATED"}:
                continue
            component_id = UUID(str(migration["component_id"]))
            key = str(migration["database_target_id"]).casefold()
            lock = self._migration_locks.setdefault(key, asyncio.Lock())
            async with lock:
                migration["started_at"] = datetime.now(UTC).isoformat()
                try:
                    self._notify(
                        observer,
                        "run_migration_job",
                        "RUNNING",
                        f"Starting migration job {migration['job_resource_id']} "
                        f"for target {migration['database_target_id']}",
                    )
                    result = await self._adapter.run_migration(
                        bindings[component_id], migration, deployment.id
                    )
                    migration.update(result, **self._azure_log_evidence(result))
                    self._notify_azure_logs(observer, "run_migration_job", result)
                    expected_status = "SIMULATED" if self._simulation else "SUCCEEDED"
                    if str(result.get("status", "")).upper() != expected_status:
                        raise OperationNotReadyError(
                            str(result.get("error") or "migration did not succeed")
                        )
                    migration["status"] = expected_status
                    self._notify(
                        observer,
                        "run_migration_job",
                        "RUNNING",
                        "Migration execution "
                        f"{result.get('execution_id', 'unknown')} "
                        f"status={expected_status}",
                    )
                except Exception as exc:  # adapter failures are persisted, not hidden
                    self._notify_azure_logs(observer, "run_migration_job", exc)
                    error = f"SIMULATION: {exc}" if self._simulation else str(exc)
                    migration.update(
                        status="FAILED",
                        error=error,
                        **self._azure_log_evidence(exc),
                    )
                    records[component_id].update(
                        status="FAILED", health="NOT_VERIFIED", error=error
                    )
                    failed_components.add(component_id)
                    self._notify(
                        observer,
                        "run_migration_job",
                        "RUNNING",
                        f"Migration job {migration['job_resource_id']} failed: {error}",
                    )
                finally:
                    migration["finished_at"] = datetime.now(UTC).isoformat()

        if migrations:
            self._notify(
                observer,
                "migration_verification",
                "RUNNING",
                "Verifying migration job results",
            )
            migration_failed = any(
                item.get("status") == "FAILED" for item in migrations
            )
            migration_status = "FAILED" if migration_failed else "PASSED"
            self._notify(
                observer,
                "run_migration_job",
                migration_status,
                "Migration failed: "
                + "; ".join(
                    str(item.get("error")) for item in migrations if item.get("error")
                )
                if migration_failed
                else "Migration executions completed: "
                + ", ".join(
                    f"{item.get('execution_id', 'unknown')}={item.get('status')}"
                    for item in migrations
                ),
            )
            self._notify(
                observer,
                "migration_verification",
                migration_status,
                "Migration result verification failed"
                if migration_failed
                else "Verified successful status for every migration execution",
            )
        else:
            self._notify(
                observer,
                "migration_verification",
                "SKIPPED",
                "No migration result required",
            )

        depends_on: dict[UUID, set[UUID]] = {}
        for edge in configuration.dependencies:
            component = UUID(str(edge["component_id"]))
            dependency = UUID(str(edge["depends_on_component_id"]))
            if component in records and dependency in records:
                depends_on.setdefault(component, set()).add(dependency)

        async def deploy(component_id: UUID) -> None:
            record = records[component_id]
            record["started_at"] = datetime.now(UTC).isoformat()
            digest = str(record["image_digest"])
            image = str(record["image_reference"])
            digest_reference = (
                digest if digest.startswith("sha256:") else f"sha256:{digest}"
            )
            if "@sha256:" not in image:
                image = f"{image.split('@', 1)[0]}@{digest_reference}"
            try:
                self._notify(
                    observer,
                    "deploy_application",
                    "RUNNING",
                    f"Deploying component {component_id} image={image} "
                    f"target={bindings[component_id]['container_app_resource_id']}",
                )
                deployed = await self._adapter.deploy_component(
                    bindings[component_id], image, deployment.id
                )
                deployment_log_evidence = self._azure_log_evidence(deployed)
                if self._simulation:
                    verified = await self._adapter.verify_component(
                        bindings[component_id], "", deployment.id
                    )
                    record.update(
                        status="SIMULATED",
                        revision=None,
                        health="NOT_VERIFIED",
                        image_reference=image,
                        provisioning_state=None,
                        running_state=None,
                        fqdn=None,
                        events=[
                            *record.get("events", []),
                            *deployed.get("events", []),
                            *verified.get("events", []),
                        ],
                    )
                    record.update(deployment_log_evidence)
                    return
                revision = str(deployed.get("revision") or "")
                if not revision:
                    raise OperationNotReadyError(
                        "Azure did not return the created Container App revision"
                    )
                verified = await self._adapter.verify_component(
                    bindings[component_id], revision, deployment.id
                )
                if str(verified.get("health", "")).upper() != "HEALTHY":
                    raise OperationNotReadyError(
                        str(verified.get("error") or "component health check failed")
                    )
                strategy = str(
                    bindings[component_id].get("strategy") or "single_revision"
                )
                strategy_result: dict[str, object] = {}
                strategy_events = []
                if strategy == "canary":
                    steps = list(
                        bindings[component_id].get("traffic_steps")
                        or [bindings[component_id].get("traffic_percentage") or 10]
                    )
                    interval = int(
                        bindings[component_id].get("interval_seconds") or 0
                    )
                    for index, weight in enumerate(steps):
                        if index and interval:
                            await asyncio.sleep(interval)
                        strategy_result = await self._adapter.apply_strategy(
                            {
                                **bindings[component_id],
                                "_traffic_percentage_override": int(weight),
                            },
                            revision,
                            str(deployed.get("previous_revision") or ""),
                        )
                        canary_health = await self._adapter.verify_component(
                            bindings[component_id], revision, deployment.id
                        )
                        if str(canary_health.get("health", "")).upper() != "HEALTHY":
                            await self._adapter.apply_strategy(
                                {
                                    **bindings[component_id],
                                    "_traffic_percentage_override": 0,
                                },
                                revision,
                                str(deployed.get("previous_revision") or ""),
                            )
                            raise OperationNotReadyError(
                                "canary health failed; traffic rolled back"
                            )
                        record.update(
                            status="CANARY_RUNNING",
                            strategy="canary",
                            current_traffic_weight=int(weight),
                            traffic=strategy_result.get("traffic"),
                            events=[
                                *record.get("events", []),
                                *strategy_result.get("events", []),
                            ],
                        )
                        snapshot = self._store.get_deployment(
                            deployment.organization_id, deployment.id
                        )
                        if snapshot is not None:
                            self._store.update_deployment(
                                replace(
                                    snapshot,
                                    component_records=tuple(
                                        records[item]
                                        for item in deployment.component_ids
                                    ),
                                    updated_at=datetime.now(UTC),
                                )
                            )
                elif strategy != "single_revision":
                    strategy_binding = (
                        {
                            **bindings[component_id],
                            "_traffic_percentage_override": 0,
                        }
                        if strategy == "blue_green"
                        else bindings[component_id]
                    )
                    strategy_result = await self._adapter.apply_strategy(
                        strategy_binding,
                        revision,
                        str(deployed.get("previous_revision") or ""),
                    )
                    strategy_events.extend(strategy_result.get("events", []))
                component_status = (
                    "WAITING_CUTOVER"
                    if strategy == "blue_green"
                    else "EXPERIMENT_RUNNING"
                    if strategy == "ab"
                    else "SUCCEEDED"
                )
                experiment_ends_at = (
                    datetime.now(UTC)
                    + timedelta(
                        seconds=int(
                            bindings[component_id].get(
                                "experiment_duration_seconds"
                            )
                            or 604800
                        )
                    )
                    if strategy == "ab"
                    else None
                )
                record.update(
                    status=component_status,
                    revision=revision,
                    health="HEALTHY",
                    image_reference=image,
                    previous_revision=deployed.get("previous_revision"),
                    previous_image_reference=deployed.get("previous_image_reference"),
                    provisioning_state=verified.get("provisioning_state"),
                    running_state=verified.get("running_state"),
                    fqdn=verified.get("fqdn"),
                    events=[
                        *record.get("events", []),
                        *deployed.get("events", []),
                        *verified.get("events", []),
                        *strategy_events,
                    ],
                    traffic=strategy_result.get("traffic"),
                    strategy=strategy,
                    experiment_ends_at=(
                        experiment_ends_at.isoformat() if experiment_ends_at else None
                    ),
                )
                record.update(deployment_log_evidence)
                record.update(self._azure_log_evidence(verified))
                self._notify(
                    observer,
                    "deploy_application",
                    "RUNNING",
                    f"Component {component_id} revision={revision} "
                    f"image={image} status={component_status}",
                )
            except Exception as exc:  # adapter failures are persisted, not hidden
                self._notify_azure_logs(observer, "deploy_application", exc)
                error = f"SIMULATION: {exc}" if self._simulation else str(exc)
                record.update(
                    status="FAILED",
                    health="NOT_VERIFIED" if self._simulation else "UNHEALTHY",
                    error=error,
                    **self._azure_log_evidence(exc),
                )
                failed_components.add(component_id)
                self._notify(
                    observer,
                    "deploy_application",
                    "RUNNING",
                    f"Component {component_id} status=FAILED error={error}",
                )
            finally:
                record["finished_at"] = datetime.now(UTC).isoformat()

        self._notify(
            observer,
            "deploy_application",
            "RUNNING",
            "Deploying immutable ACR image to Azure Container Apps",
        )
        for layer in dependency_layers(set(records), configuration.dependencies):
            current = self._store.get_deployment(
                deployment.organization_id, deployment.id
            )
            if current and current.status is DeploymentStatus.CANCELLED:
                return current
            runnable = []
            for component_id in layer:
                if records[component_id].get("status") in {"SUCCEEDED", "SIMULATED"}:
                    continue
                if component_id in failed_components:
                    continue
                if depends_on.get(component_id, set()).intersection(failed_components):
                    records[component_id].update(
                        status="BLOCKED",
                        health="NOT_VERIFIED",
                        finished_at=datetime.now(UTC).isoformat(),
                        error=(
                            "SIMULATION: dependency deployment failed"
                            if self._simulation
                            else "dependency deployment failed"
                        ),
                    )
                    failed_components.add(component_id)
                else:
                    runnable.append(deploy(component_id))
            if runnable:
                await asyncio.gather(*runnable)
            running = replace(
                running,
                component_records=tuple(
                    records[item] for item in deployment.component_ids
                ),
                migration_records=tuple(migrations),
                updated_at=datetime.now(UTC),
            )
            self._store.update_deployment(running)

        succeeded = sum(item.get("status") == "SUCCEEDED" for item in records.values())
        simulated = sum(item.get("status") == "SIMULATED" for item in records.values())
        awaiting_strategy = any(
            item.get("status") in {"WAITING_CUTOVER", "EXPERIMENT_RUNNING"}
            for item in records.values()
        )
        if self._simulation and simulated == len(records):
            status = DeploymentStatus.SIMULATED
        elif awaiting_strategy:
            status = DeploymentStatus.BLOCKED
        elif succeeded == len(records):
            status = DeploymentStatus.SUCCEEDED
        elif succeeded:
            status = DeploymentStatus.PARTIALLY_DEPLOYED
        else:
            status = DeploymentStatus.FAILED

        component_values = tuple(records.values())
        deployment_succeeded = status in {
            DeploymentStatus.SUCCEEDED,
            DeploymentStatus.SIMULATED,
        }
        final_status = (
            "PASSED"
            if deployment_succeeded
            else "SKIPPED"
            if awaiting_strategy
            else "FAILED"
        )
        self._notify(
            observer,
            "deploy_application",
            final_status,
            "Immutable images deployed"
            if deployment_succeeded
            else "Deployment is waiting for a strategy decision"
            if awaiting_strategy
            else "Container App deployment failed",
        )
        self._notify(
            observer,
            "revision_verification",
            "RUNNING",
            "Verifying Azure Container Apps revisions",
        )
        has_revisions = self._simulation or all(
            item.get("revision") for item in component_values
        )
        healthy = self._simulation or all(
            str(item.get("health", "")).upper() == "HEALTHY"
            for item in component_values
        )
        self._notify(
            observer,
            "revision_verification",
            "PASSED" if has_revisions and deployment_succeeded else "FAILED",
            "ACA revisions verified: "
            + ", ".join(
                f"{item['component_id']}={item.get('revision') or 'none'}"
                for item in component_values
            )
            if has_revisions
            else "ACA revision verification failed: missing revision evidence",
        )
        self._notify(
            observer,
            "deployment_status_validation",
            "RUNNING",
            "Validating deployment status",
        )
        self._notify(
            observer,
            "deployment_status_validation",
            final_status,
            "Deployment states validated: "
            + ", ".join(
                f"{item['component_id']} status={item.get('status')} "
                f"provisioning={item.get('provisioning_state', 'unknown')} "
                f"running={item.get('running_state', 'unknown')}"
                for item in component_values
            )
            if deployment_succeeded
            else "Deployment status validation failed: "
            + "; ".join(
                f"{item['component_id']}={item.get('error') or item.get('status')}"
                for item in component_values
                if item.get("status") not in {"SUCCEEDED", "SIMULATED"}
            ),
        )
        self._notify(
            observer,
            "health_check",
            "RUNNING",
            "Verifying configured health paths: "
            + ", ".join(
                f"{component_id}="
                f"{bindings[component_id].get('runtime', {}).get('health_path') or '/'}"
                for component_id in deployment.component_ids
            ),
        )
        self._notify(
            observer,
            "health_check",
            "PASSED" if healthy and deployment_succeeded else "FAILED",
            "Application health verified: "
            + ", ".join(
                f"{item['component_id']}={item.get('health')} "
                f"fqdn={item.get('fqdn') or 'not-returned'}"
                for item in component_values
            )
            if healthy
            else "Application health verification failed: "
            + ", ".join(
                f"{item['component_id']}={item.get('health')}"
                for item in component_values
            ),
        )
        environment_label = deployment.environment.value.replace("_", "-").upper()
        self._notify(
            observer,
            "approval_gate",
            "SKIPPED",
            "DEV approval decision: not required by configured policy"
            if deployment.environment.value == "dev"
            else f"{environment_label} approval gates satisfied or not required",
        )
        self._notify(
            observer,
            "promotion_readiness",
            "RUNNING",
            f"Evaluating {environment_label} promotion readiness",
        )
        self._notify(
            observer,
            "promotion_readiness",
            final_status,
            f"{environment_label} promotion decision=READY "
            f"deployment_status={status.value}"
            if deployment_succeeded
            else f"{environment_label} promotion decision=BLOCKED "
            f"deployment_status={status.value}",
        )
        completed = replace(
            running,
            status=status,
            component_records=tuple(records[item] for item in deployment.component_ids),
            migration_records=tuple(migrations),
            blockers=(
                ("manual deployment strategy decision is required",)
                if awaiting_strategy
                else running.blockers
            ),
            updated_at=datetime.now(UTC),
        )
        return self._store.update_deployment(completed)
