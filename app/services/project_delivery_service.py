import hashlib
import hmac
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import yaml

from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.domain.project_delivery import (
    ApprovalDecision,
    BundleItem,
    DeploymentApproval,
    DeploymentStatus,
    ProjectCDConfiguration,
    ProjectDeployment,
    ProjectReleaseBundle,
    QAEvidence,
    RegistryBinding,
)
from app.domain.releases import ReleaseArtifactKind, ReleaseStatus
from app.services.project_deployment_executor import (
    ProjectDeploymentExecutor,
    dependency_layers,
)
from app.services.release_eligibility import is_release_eligible_run

logger = logging.getLogger(__name__)


class ProjectDeliveryService:
    def __init__(
        self,
        store,
        projects,
        pipelines,
        components,
        releases,
        azure_connections,
        deployment_adapter=None,
        qaops_hmac_secret=None,
        approval_notifier=None,
        performance_gate=None,
    ):
        self._store, self._projects, self._pipelines = store, projects, pipelines
        self._components, self._releases, self._azure = (
            components,
            releases,
            azure_connections,
        )
        self._deployment_executor = ProjectDeploymentExecutor(store, deployment_adapter)
        self._deployment_adapter = deployment_adapter
        self._qaops_hmac_secret = qaops_hmac_secret
        self._approval_notifier = approval_notifier
        self._performance_gate = performance_gate
        self._governance = None
        self._scoped_access = None

    def bind_scoped_access(self, access) -> None:
        self._scoped_access = access

    def _prod_authorized(self, deployment, user_id) -> bool:
        if self._scoped_access is None:
            return True
        return self._scoped_access.prod_authorized(
            deployment.organization_id,
            user_id,
            str(deployment.project_id),
            [str(component_id) for component_id in deployment.component_ids],
        )

    def bind_governance_service(self, governance) -> None:
        """Attach the optional SHADOW governance observer after container wiring."""
        self._governance = governance

    def _observe_bundle(self, organization_id, user_id, project_id, bundle) -> None:
        if self._governance is None:
            return
        try:
            self._governance.process_release_bundle_shadow(
                organization_id, user_id, project_id, bundle
            )
        except Exception:  # governance is observational and must not alter delivery
            logger.exception(
                "SHADOW governance processing failed for release bundle %s",
                bundle.id,
            )

    def deployment_capabilities(self, organization_id, project_id):
        self._project(organization_id, project_id)
        available = self._deployment_adapter is not None
        mode = getattr(self._deployment_adapter, "execution_mode", "BLOCKED")
        return {
            "execution_available": available,
            "execution_mode": mode,
            "supported_strategies": [
                "single_revision",
                "blue_green",
                "canary",
                "ab",
            ],
            "migration_jobs_available": available,
            "rollback_available": available,
            "reason": (
                "SIMULATION: orchestration runs locally; no Azure resources are changed"
                if mode == "SIMULATION"
                else None
                if available
                else (
                    "Azure project deployment execution is disabled until an exact "
                    "target is approved"
                )
            ),
        }

    def _project(self, organization_id, project_id):
        return self._projects.get_for_organization(project_id, organization_id)

    def _component(self, project_id, pipeline_id, component_id):
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline.project_id != project_id:
            raise EntityNotFoundError("component", component_id)
        items, _ = self._components.list(pipeline_id, 0, 1000)
        item = next((i for i in items if i.id == component_id), None)
        if item is None:
            raise EntityNotFoundError("component", component_id)
        return item

    def save_registry_binding(self, organization_id, project_id, user_id, payload):
        self._project(organization_id, project_id)
        self._component(project_id, payload.pipeline_id, payload.component_id)
        registries = self._azure.registries(
            organization_id, payload.azure_connection_id, payload.subscription_id
        )
        registry = next(
            (
                i
                for i in registries
                if i.id.casefold() == payload.registry_resource_id.casefold()
            ),
            None,
        )
        if registry is None:
            raise OperationNotReadyError(
                "registry is not in the organization-authorized Azure inventory"
            )
        if (
            not registry.resource_group
            or registry.resource_group.casefold() != payload.resource_group.casefold()
        ):
            raise OperationNotReadyError(
                "registry does not belong to the selected resource group"
            )
        discovered_login = str(
            registry.properties.get("login_server")
            or registry.properties.get("loginServer")
            or ""
        ).casefold()
        if discovered_login and discovered_login != payload.login_server.casefold():
            raise OperationNotReadyError(
                "registry login server does not match Azure discovery"
            )
        return self._store.save_registry_binding(
            RegistryBinding(
                organization_id=organization_id,
                project_id=project_id,
                created_by_user_id=user_id,
                **payload.model_dump(),
            )
        )

    def list_registry_bindings(self, organization_id, project_id):
        self._project(organization_id, project_id)
        return self._store.list_registry_bindings(organization_id, project_id)

    def create_bundle(self, organization_id, project_id, user_id, payload):
        self._project(organization_id, project_id)
        items = []
        for requested in payload.items:
            release = self._releases.get(organization_id, requested.release_id)
            if (
                release.project_id != project_id
                or release.status is not ReleaseStatus.READY
            ):
                raise OperationNotReadyError(
                    "bundle releases must be eligible and belong to this project"
                )
            self._component(project_id, release.pipeline_id, requested.component_id)
            evidence = tuple(
                sorted({artifact.kind.value for artifact in release.artifacts})
            )
            required = {
                ReleaseArtifactKind.IMAGE.value,
                ReleaseArtifactKind.TEST_RESULT.value,
                ReleaseArtifactKind.SECURITY_RESULT.value,
            }
            if not required.issubset(evidence):
                raise OperationNotReadyError(
                    "component release lacks required image, test, or security evidence"
                )
            items.append(
                BundleItem(
                    component_id=requested.component_id,
                    pipeline_id=release.pipeline_id,
                    release_id=release.id,
                    source_commit=release.source_commit,
                    registry_resource_id=release.registry_resource_id,
                    image_reference=release.image_reference,
                    image_digest=release.image_digest,
                    evidence=evidence,
                )
            )
        bundle = ProjectReleaseBundle(
            organization_id=organization_id,
            project_id=project_id,
            version=self._store.next_bundle_version(organization_id, project_id),
            items=tuple(items),
            eligibility="eligible",
            created_by_user_id=user_id,
        )
        bundle = self._store.add_bundle(bundle)
        self._observe_bundle(organization_id, user_id, project_id, bundle)
        return bundle

    def list_bundles(self, organization_id, project_id):
        self._project(organization_id, project_id)
        return self._store.list_bundles(organization_id, project_id)

    def publish_configuration(self, organization_id, project_id, user_id, payload):
        self._project(organization_id, project_id)
        project_pipeline_ids = {
            p.id for p in self._pipelines.list(project_id, 0, 1000)[0]
        }
        component_ids = set()
        for pipeline_id in project_pipeline_ids:
            component_ids.update(
                i.id for i in self._components.list(pipeline_id, 0, 1000)[0]
            )
        if not set(payload.component_ids).issubset(component_ids):
            raise EntityNotFoundError("component", "configuration")
        inventories = {}
        for binding in payload.bindings:
            self._azure.get(organization_id, binding.azure_connection_id)
            key = (binding.azure_connection_id, binding.subscription_id)
            if key not in inventories:
                inventories[key] = {
                    "groups": self._azure.resource_groups(
                        organization_id,
                        binding.azure_connection_id,
                        binding.subscription_id,
                    ),
                    "environments": self._azure.container_app_environments(
                        organization_id,
                        binding.azure_connection_id,
                        binding.subscription_id,
                    ),
                    "apps": self._azure.container_apps(
                        organization_id,
                        binding.azure_connection_id,
                        binding.subscription_id,
                    ),
                    "registries": self._azure.registries(
                        organization_id,
                        binding.azure_connection_id,
                        binding.subscription_id,
                    ),
                }
            inventory = inventories[key]
            discovered_identity_ids = [
                identity_id
                for identity_id in binding.identity_resource_ids
                if identity_id.casefold() != "system-environment"
            ]
            if discovered_identity_ids and "identities" not in inventory:
                inventory["identities"] = self._azure.managed_identities(
                    organization_id,
                    binding.azure_connection_id,
                    binding.subscription_id,
                )
            if binding.migrations and "jobs" not in inventory:
                inventory["jobs"] = self._azure.container_app_jobs(
                    organization_id,
                    binding.azure_connection_id,
                    binding.subscription_id,
                )
            expected = (
                ("resource group", binding.resource_group, "groups", True),
                (
                    "managed environment",
                    binding.managed_environment_resource_id,
                    "environments",
                    False,
                ),
                (
                    "Container App",
                    binding.container_app_resource_id,
                    "apps",
                    False,
                ),
                ("registry", binding.registry_resource_id, "registries", False),
            )
            for label, selected, resource_kind, compare_name in expected:
                authorized = {
                    (item.name if compare_name else item.id).casefold()
                    for item in inventory[resource_kind]
                }
                if selected.casefold() not in authorized:
                    raise OperationNotReadyError(
                        f"selected {label} is not in authorized Azure discovery"
                    )
            selected_app = next(
                item
                for item in inventory["apps"]
                if item.id.casefold() == binding.container_app_resource_id.casefold()
            )
            selected_registry = next(
                item
                for item in inventory["registries"]
                if item.id.casefold() == binding.registry_resource_id.casefold()
            )
            selected_group = binding.resource_group.casefold()
            for label, resource in (
                ("Container App", selected_app),
                ("registry", selected_registry),
            ):
                if (
                    not resource.resource_group
                    or resource.resource_group.casefold() != selected_group
                ):
                    raise OperationNotReadyError(
                        f"selected {label} does not belong to the selected "
                        "resource group"
                    )
            app_environment = str(
                selected_app.properties.get("managed_environment_id")
                or selected_app.properties.get("managedEnvironmentId")
                or selected_app.properties.get("environmentId")
                or ""
            )
            if (
                app_environment
                and app_environment.casefold()
                != binding.managed_environment_resource_id.casefold()
            ):
                raise OperationNotReadyError(
                    "selected Container App does not belong to the managed environment"
                )
            authorized_identities = {
                item.id.casefold() for item in inventory.get("identities", ())
            }
            for identity_id in binding.identity_resource_ids:
                if identity_id.casefold() == "system-environment":
                    continue
                if identity_id.casefold() not in authorized_identities:
                    raise OperationNotReadyError(
                        "selected managed identity is not in authorized Azure discovery"
                    )
                identity = next(
                    item
                    for item in inventory["identities"]
                    if item.id.casefold() == identity_id.casefold()
                )
                if (
                    not identity.resource_group
                    or identity.resource_group.casefold() != selected_group
                ):
                    raise OperationNotReadyError(
                        "selected managed identity does not belong to the selected "
                        "resource group"
                    )
            authorized_jobs = {item.id.casefold() for item in inventory.get("jobs", ())}
            for migration in binding.migrations:
                if migration.job_resource_id.casefold() not in authorized_jobs:
                    raise OperationNotReadyError(
                        "selected migration job is not in authorized Azure discovery"
                    )
                job = next(
                    item
                    for item in inventory["jobs"]
                    if item.id.casefold() == migration.job_resource_id.casefold()
                )
                if (
                    not job.resource_group
                    or job.resource_group.casefold() != selected_group
                ):
                    raise OperationNotReadyError(
                        "selected migration job does not belong to the selected "
                        "resource group"
                    )
                job_environment = str(
                    job.properties.get("environmentId")
                    or job.properties.get("managedEnvironmentId")
                    or ""
                )
                if (
                    job_environment
                    and job_environment.casefold()
                    != binding.managed_environment_resource_id.casefold()
                ):
                    raise OperationNotReadyError(
                        "selected migration job does not belong to the managed "
                        "environment"
                    )
        item = ProjectCDConfiguration(
            organization_id=organization_id,
            project_id=project_id,
            version=self._store.next_configuration_version(organization_id, project_id),
            environments=tuple(payload.environments),
            component_ids=tuple(payload.component_ids),
            bindings=tuple(i.model_dump(mode="json") for i in payload.bindings),
            dependencies=tuple(i.model_dump(mode="json") for i in payload.dependencies),
            approval_policy=payload.approval_policy,
            created_by_user_id=user_id,
        )
        return self._store.add_configuration(item)

    def list_configurations(self, organization_id, project_id):
        self._project(organization_id, project_id)
        return self._store.list_configurations(organization_id, project_id)

    def _automatic_dev_context(
        self, organization_id, project_id, pipeline_id, component_id
    ):
        configurations = self._store.list_configurations(organization_id, project_id)
        configuration = next(
            (
                item
                for item in configurations
                if any(environment.value == "dev" for environment in item.environments)
            ),
            None,
        )
        if configuration is None or component_id not in configuration.component_ids:
            return None, None, None
        binding = next(
            (
                item
                for item in configuration.bindings
                if item["environment"] == "dev"
                and UUID(str(item["component_id"])) == component_id
            ),
            None,
        )
        target = (
            self._releases.matching_target(organization_id, pipeline_id, binding)
            if binding is not None
            else None
        )
        return configuration, binding, target

    def automatic_dev_component(self, organization_id, project_id, pipeline_id):
        self._project(organization_id, project_id)
        components, _ = self._components.list(pipeline_id, 0, 1000)
        configurations = self._store.list_configurations(organization_id, project_id)
        configuration = next(
            (
                item
                for item in configurations
                if any(environment.value == "dev" for environment in item.environments)
            ),
            None,
        )
        if configuration is None:
            return None
        selected = [
            component
            for component in components
            if component.id in configuration.component_ids
        ]
        if len(selected) > 1:
            raise OperationNotReadyError(
                "Full CI/CD component selection is ambiguous for this pipeline"
            )
        return selected[0] if selected else None

    def automatic_dev_blockers(
        self, organization_id, project_id, pipeline_id, component_id
    ):
        self._project(organization_id, project_id)
        configuration, binding, _ = self._automatic_dev_context(
            organization_id, project_id, pipeline_id, component_id
        )
        blockers = []
        if configuration is None:
            return [
                "Full CI/CD requires a saved CD configuration containing this "
                "component and DEV"
            ]
        if binding is None:
            blockers.append("DEV component destination binding is incomplete")
        if configuration.created_by_user_id is None:
            blockers.append("CD configuration has no authorized deployment owner")
        policy = configuration.approval_policy
        if policy.get("required_before_deploy", False):
            blockers.append(
                "DEV requires approval; create and approve the deployment manually"
            )
        return blockers

    async def start_automatic_dev_delivery(
        self, organization_id, project_id, run_id, observer=None
    ):
        """Create the immutable handoff and execute saved DEV after Full CI/CD."""
        from app.schemas.project_delivery import (
            BundleItemWrite,
            ProjectDeploymentWrite,
            ProjectReleaseBundleWrite,
        )

        run = self._releases.run_for_handoff(organization_id, run_id)
        if run.trigger_type != "MANUAL_CICD" or not is_release_eligible_run(run):
            raise OperationNotReadyError(
                "automatic DEV requires a successful Full CI/CD run"
            )
        if observer is not None:
            observer(
                "deployment_precheck",
                "RUNNING",
                "Validating saved DEV configuration and immutable release",
            )
        pipeline = self._pipelines.get(run.pipeline_id)
        if pipeline.project_id != project_id:
            raise EntityNotFoundError("project", project_id)
        trigger_component = self.automatic_dev_component(
            organization_id, project_id, pipeline.id
        )
        if trigger_component is None:
            raise OperationNotReadyError(
                "latest DEV configuration does not select this pipeline component"
            )
        blockers = self.automatic_dev_blockers(
            organization_id, project_id, pipeline.id, trigger_component.id
        )
        if blockers:
            raise OperationNotReadyError("; ".join(blockers))
        configuration, _, _ = self._automatic_dev_context(
            organization_id, project_id, pipeline.id, trigger_component.id
        )
        actor_id = configuration.created_by_user_id
        project_pipelines, _ = self._pipelines.list(project_id, 0, 1000)
        component_pipelines = {}
        for project_pipeline in project_pipelines:
            pipeline_components, _ = self._components.list(project_pipeline.id, 0, 1000)
            for component in pipeline_components:
                component_pipelines[component.id] = project_pipeline
        selected_releases = []
        bundle_items = []
        for component_id in configuration.component_ids:
            component_pipeline = component_pipelines.get(component_id)
            component_binding = next(
                (
                    item
                    for item in configuration.bindings
                    if item["environment"] == "dev"
                    and UUID(str(item["component_id"])) == component_id
                ),
                None,
            )
            if component_pipeline is None or component_binding is None:
                raise OperationNotReadyError(
                    f"DEV handoff is incomplete for component {component_id}"
                )
            component_target = self._releases.matching_target(
                organization_id, component_pipeline.id, component_binding
            )
            if component_target is None:
                component_target = self._releases.ensure_matching_target(
                    organization_id,
                    project_id,
                    component_pipeline.id,
                    actor_id,
                    component_binding,
                )
            if component_id == trigger_component.id:
                run_releases = self._releases.list_by_run(organization_id, run.id)
                release = next(
                    (
                        item
                        for item in run_releases
                        if item.deployment_target_id == component_target.id
                    ),
                    None,
                )
                if release is None:
                    release = self._releases.create_verified(
                        organization_id=organization_id,
                        user_id=actor_id,
                        run_id=run.id,
                        deployment_target_id=component_target.id,
                        idempotency_key=f"full-cicd:{run.id}",
                    )
            else:
                releases, _ = self._releases.list(
                    organization_id, component_pipeline.id, 0, 1000
                )
                release = next(
                    (
                        item
                        for item in releases
                        if item.status is ReleaseStatus.READY
                        and item.deployment_target_id == component_target.id
                    ),
                    None,
                )
                if release is None:
                    raise OperationNotReadyError(
                        "automatic DEV is waiting for an eligible release for "
                        f"component {component_id}"
                    )
            selected_releases.append(release)
            bundle_items.append(
                BundleItemWrite(component_id=component_id, release_id=release.id)
            )
        release_ids = {item.id for item in selected_releases}
        bundle = next(
            (
                item
                for item in self._store.list_bundles(organization_id, project_id)
                if {entry.release_id for entry in item.items} == release_ids
            ),
            None,
        )
        if bundle is None:
            bundle = self.create_bundle(
                organization_id,
                project_id,
                actor_id,
                ProjectReleaseBundleWrite(items=bundle_items),
            )
        else:
            self._observe_bundle(organization_id, actor_id, project_id, bundle)
        deployment = self.create_deployment(
            organization_id,
            project_id,
            actor_id,
            ProjectDeploymentWrite(
                bundle_id=bundle.id,
                configuration_id=configuration.id,
                environment="dev",
                component_ids=list(configuration.component_ids),
                idempotency_key=f"full-cicd:{configuration.id}:{bundle.id}:dev",
            ),
        )
        if deployment.status is DeploymentStatus.BLOCKED:
            if observer is not None:
                observer(
                    "deployment_precheck",
                    "FAILED",
                    "; ".join(deployment.blockers) or "DEV deployment is blocked",
                )
            return deployment
        return await self.execute_deployment(
            organization_id, project_id, deployment.id, observer=observer
        )

    def create_deployment(
        self,
        organization_id,
        project_id,
        user_id,
        payload,
        *,
        source_deployment_id=None,
    ):
        project = self._project(organization_id, project_id)
        bundle = self._store.get_bundle(organization_id, payload.bundle_id)
        config = self._store.get_configuration(
            organization_id, payload.configuration_id
        )
        if not bundle or bundle.project_id != project_id:
            raise EntityNotFoundError("release bundle", payload.bundle_id)
        if not config or config.project_id != project_id:
            raise EntityNotFoundError("CD configuration", payload.configuration_id)
        if payload.environment not in config.environments:
            raise OperationNotReadyError(
                "environment is not selected by this configuration"
            )
        requested = set(payload.component_ids or [i.component_id for i in bundle.items])
        bundle_items = {i.component_id: i for i in bundle.items}
        if (
            not requested
            or not requested.issubset(bundle_items)
            or not requested.issubset(config.component_ids)
        ):
            raise OperationNotReadyError(
                "deployment components must exist in both bundle and configuration"
            )
        bindings = {
            UUID(str(i["component_id"])): i
            for i in config.bindings
            if i["environment"] == payload.environment.value
            and UUID(str(i["component_id"])) in requested
        }
        blockers = []
        if set(bindings) != requested:
            blockers.append("environment-component target matrix is incomplete")
        if payload.environment.value == "prod" and self._scoped_access is not None:
            if not self._scoped_access.prod_authorized(
                organization_id,
                user_id,
                str(project_id),
                [str(component_id) for component_id in requested],
            ):
                blockers.append("explicit scoped PROD deployment grant is required")
        promotion_approved = self._promotion_is_approved(
            organization_id,
            project_id,
            bundle.id,
            config.id,
            payload.environment,
        )
        requires_approval = config.approval_policy.get(
            "required_before_deploy", False
        ) or (
            payload.environment.value != "dev"
            and config.approval_policy.get("required_before_promotion", False)
            and not promotion_approved
        )
        if requires_approval:
            blockers.append("required deployment approval has not been supplied")
        if payload.environment.value == "qa" and config.approval_policy.get(
            "required_qa_evidence", False
        ):
            blockers.append("required QAOps evidence has not been supplied")
        if payload.environment.value == "prod" and self._performance_gate is not None:
            performance_blocker = self._performance_gate.promotion_blocker(
                organization_id, project_id
            )
            if performance_blocker:
                blockers.append(performance_blocker)
        component_records = tuple(
            {
                "component_id": str(cid),
                "release_id": str(bundle_items[cid].release_id),
                "image_reference": bundle_items[cid].image_reference,
                "image_digest": bundle_items[cid].image_digest,
                "container_app_resource_id": bindings.get(cid, {}).get(
                    "container_app_resource_id"
                ),
                "status": "BLOCKED" if blockers else "PENDING",
                "revision": None,
                "health": "NOT_VERIFIED",
                **(
                    {"promotion_source_deployment_id": str(source_deployment_id)}
                    if source_deployment_id is not None
                    else {}
                ),
            }
            for cid in requested
        )
        migrations = []
        seen = set()
        for cid, binding in bindings.items():
            for migration in binding.get("migrations", []):
                key = str(migration["database_target_id"]).casefold()
                if key not in seen:
                    migrations.append(
                        {**migration, "component_id": str(cid), "status": "PENDING"}
                    )
                    seen.add(key)
        digest = hashlib.sha256(
            f"{organization_id}:{project_id}:{payload.idempotency_key}".encode()
        ).hexdigest()
        item = ProjectDeployment(
            organization_id=organization_id,
            project_id=project_id,
            bundle_id=bundle.id,
            configuration_id=config.id,
            environment=payload.environment,
            status=(DeploymentStatus.BLOCKED if blockers else DeploymentStatus.PENDING),
            component_ids=tuple(sorted(requested, key=str)),
            component_records=component_records,
            migration_records=tuple(migrations),
            blockers=tuple(dict.fromkeys(blockers)),
            idempotency_key_hash=digest,
            created_by_user_id=user_id,
        )
        saved = self._store.add_deployment(item)
        if (
            saved.id == item.id
            and "required deployment approval has not been supplied" in saved.blockers
            and self._approval_notifier is not None
        ):
            try:
                self._approval_notifier.send_approval_request(
                    saved,
                    project.name,
                    recipients=tuple(
                        str(item)
                        for item in config.approval_policy.get(
                            "notification_emails", []
                        )
                    ),
                )
            except Exception as exc:  # email failure must not change deployment state
                logger.warning("Approval email was not delivered: %s", exc)
        return saved

    def _promotion_is_approved(
        self, organization_id, project_id, bundle_id, configuration_id, environment
    ):
        matching_approvals = []
        for item in self._store.list_deployments(organization_id, project_id):
            if (
                item.bundle_id != bundle_id
                or item.configuration_id != configuration_id
                or item.environment != environment
            ):
                continue
            digest_map = self._digest_map(item)
            matching_approvals.extend(
                approval
                for approval in self._store.list_approvals(organization_id, item.id)
                if approval.digest_map == digest_map
            )
        if not matching_approvals:
            return False
        latest = max(matching_approvals, key=lambda item: item.created_at)
        return latest.decision is ApprovalDecision.APPROVED

    async def _promote_after_success(self, deployment, configuration, observer=None):
        persisted = self._store.get_deployment(
            deployment.organization_id, deployment.id
        )
        if persisted is None or persisted.status is not DeploymentStatus.SUCCEEDED:
            return None
        deployment = persisted
        bundle = self._store.get_bundle(
            deployment.organization_id, deployment.bundle_id
        )
        if bundle is None or bundle.project_id != deployment.project_id:
            raise OperationNotReadyError(
                "promotion source release bundle is unavailable"
            )
        expected_digests = {
            str(item.component_id): item.image_digest
            for item in bundle.items
            if item.component_id in deployment.component_ids
        }
        if (
            set(expected_digests) != {str(item) for item in deployment.component_ids}
            or self._digest_map(deployment) != expected_digests
        ):
            raise OperationNotReadyError(
                "promotion source does not match the immutable release bundle"
            )
        if configuration.id != deployment.configuration_id:
            raise OperationNotReadyError(
                "promotion source configuration does not match"
            )
        environments = tuple(configuration.environments)
        try:
            position = environments.index(deployment.environment)
        except ValueError:
            return None
        if position + 1 >= len(environments):
            return None
        next_environment = environments[position + 1]
        existing = next(
            (
                item
                for item in self._store.list_deployments(
                    deployment.organization_id, deployment.project_id
                )
                if item.bundle_id == deployment.bundle_id
                and item.configuration_id == deployment.configuration_id
                and item.environment == next_environment
                and item.component_ids == deployment.component_ids
            ),
            None,
        )
        if existing is None:
            from app.schemas.project_delivery import ProjectDeploymentWrite

            existing = self.create_deployment(
                deployment.organization_id,
                deployment.project_id,
                deployment.created_by_user_id,
                ProjectDeploymentWrite(
                    bundle_id=deployment.bundle_id,
                    configuration_id=deployment.configuration_id,
                    environment=next_environment,
                    component_ids=list(deployment.component_ids),
                    idempotency_key=(
                        f"promotion:{deployment.bundle_id}:"
                        f"{deployment.configuration_id}:{next_environment.value}"
                    ),
                ),
                source_deployment_id=deployment.id,
            )
        if existing.status is DeploymentStatus.SUCCEEDED:
            return await self._promote_after_success(
                existing, configuration, observer=observer
            )
        if (
            existing.status
            in {
                DeploymentStatus.PENDING,
                DeploymentStatus.FAILED,
                DeploymentStatus.PARTIALLY_DEPLOYED,
            }
            and not existing.blockers
        ):
            return await self.execute_deployment(
                deployment.organization_id,
                deployment.project_id,
                existing.id,
                observer=observer,
            )
        return existing

    def list_deployments(self, organization_id, project_id):
        self._project(organization_id, project_id)
        return self._store.list_deployments(organization_id, project_id)

    def deployment_plan(self, organization_id, project_id, deployment_id):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        configuration = self._store.get_configuration(
            organization_id, deployment.configuration_id
        )
        if configuration is None:
            raise EntityNotFoundError("CD configuration", deployment.configuration_id)
        layers = dependency_layers(
            set(deployment.component_ids), configuration.dependencies
        )
        records = {
            str(item["component_id"]): item for item in deployment.component_records
        }
        bindings = {
            str(item["component_id"]): item
            for item in configuration.bindings
            if item["environment"] == deployment.environment.value
            and UUID(str(item["component_id"])) in deployment.component_ids
        }
        components = []
        for selected_component_id in deployment.component_ids:
            component_id = str(selected_component_id)
            record = records[component_id]
            binding = bindings.get(component_id, {})
            components.append(
                {
                    "componentId": component_id,
                    "releaseId": record["release_id"],
                    "image": self._digest_image_reference(record),
                    "containerAppResourceId": binding.get("container_app_resource_id"),
                    "managedEnvironmentResourceId": binding.get(
                        "managed_environment_resource_id"
                    ),
                    "strategy": binding.get("strategy"),
                    "runtime": binding.get("runtime"),
                    "migrationJobResourceIds": [
                        item["job_resource_id"]
                        for item in binding.get("migrations", [])
                    ],
                }
            )
        plan = {
            "apiVersion": "orvion.ai/v1",
            "kind": "ProjectDeploymentPlan",
            "metadata": {
                "deploymentId": str(deployment.id),
                "projectId": str(deployment.project_id),
                "configurationId": str(deployment.configuration_id),
            },
            "spec": {
                "environment": deployment.environment.value,
                "layers": [
                    [str(component_id) for component_id in layer] for layer in layers
                ],
                "components": components,
            },
        }
        return {
            "deployment_id": deployment.id,
            "environment": deployment.environment,
            "component_ids": deployment.component_ids,
            "dependency_layers": layers,
            "blockers": deployment.blockers,
            "yaml": yaml.safe_dump(plan, sort_keys=False),
        }

    @staticmethod
    def _digest_image_reference(record):
        repository = str(record["image_reference"]).split("@", 1)[0]
        digest = str(record["image_digest"]).removeprefix("sha256:")
        return f"{repository}@sha256:{digest}"

    async def execute_deployment(
        self,
        organization_id,
        project_id,
        deployment_id,
        observer=None,
        *,
        actor_user_id=None,
    ):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        if deployment.environment.value == "prod" and not self._prod_authorized(
            deployment, actor_user_id or deployment.created_by_user_id
        ):
            raise OperationNotReadyError(
                "explicit scoped PROD deployment grant is required"
            )
        if deployment.environment.value == "prod" and (
            "explicit scoped PROD deployment grant is required" in deployment.blockers
        ):
            blockers = tuple(
                item
                for item in deployment.blockers
                if item != "explicit scoped PROD deployment grant is required"
            )
            deployment = replace(
                deployment,
                blockers=blockers,
                status=DeploymentStatus.BLOCKED
                if blockers
                else DeploymentStatus.PENDING,
                updated_at=datetime.now(UTC),
            )
            self._store.update_deployment(deployment)
        configuration = self._store.get_configuration(
            organization_id, deployment.configuration_id
        )
        if configuration is None:
            raise EntityNotFoundError("CD configuration", deployment.configuration_id)
        result = await self._deployment_executor.execute(
            deployment, configuration, observer=observer
        )
        if result.status is DeploymentStatus.SUCCEEDED:
            await self._promote_after_success(result, configuration, observer=observer)
        return result

    async def approve_and_promote(
        self, organization_id, project_id, deployment_id, user_id, payload
    ):
        approval = self.record_approval(
            organization_id, project_id, deployment_id, user_id, payload
        )
        if approval.decision is ApprovalDecision.APPROVED:
            deployment = self._store.get_deployment(organization_id, deployment_id)
            if deployment is not None and (
                not deployment.blockers
                or (
                    deployment.environment.value == "prod"
                    and deployment.blockers
                    == ("explicit scoped PROD deployment grant is required",)
                )
            ):
                await self.execute_deployment(
                    organization_id,
                    project_id,
                    deployment_id,
                    actor_user_id=user_id,
                )
        return approval

    def cancel_deployment(self, organization_id, project_id, deployment_id):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        return self._deployment_executor.cancel(deployment)

    async def rollback_component(
        self,
        organization_id,
        project_id,
        deployment_id,
        component_id,
        *,
        actor_user_id=None,
    ):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        if deployment.environment.value == "prod" and not self._prod_authorized(
            deployment, actor_user_id or deployment.created_by_user_id
        ):
            raise OperationNotReadyError(
                "explicit scoped PROD deployment grant is required"
            )
        configuration = self._store.get_configuration(
            organization_id, deployment.configuration_id
        )
        if configuration is None:
            raise EntityNotFoundError("CD configuration", deployment.configuration_id)
        return await self._deployment_executor.rollback_component(
            deployment, configuration, component_id
        )

    async def decide_deployment_strategy(
        self,
        organization_id,
        project_id,
        deployment_id,
        component_id,
        action,
        *,
        actor_user_id=None,
    ):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        if deployment.environment.value == "prod" and not self._prod_authorized(
            deployment, actor_user_id or deployment.created_by_user_id
        ):
            raise OperationNotReadyError(
                "explicit scoped PROD deployment grant is required"
            )
        configuration = self._store.get_configuration(
            organization_id, deployment.configuration_id
        )
        if configuration is None:
            raise EntityNotFoundError("CD configuration", deployment.configuration_id)
        result = await self._deployment_executor.decide_strategy(
            deployment, configuration, component_id, action
        )
        if result.status is DeploymentStatus.SUCCEEDED:
            await self._promote_after_success(result, configuration)
        return result

    @staticmethod
    def _digest_map(deployment):
        return {
            str(item["component_id"]): str(item["image_digest"])
            for item in deployment.component_records
        }

    def record_approval(
        self, organization_id, project_id, deployment_id, user_id, payload
    ):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        expected_gate = {
            "dev": "pre_deploy",
            "qa": "qa",
            "uat": "uat",
            "pre_prod": "pre_production",
            "prod": "production",
        }[deployment.environment.value]
        if payload.gate != expected_gate:
            raise OperationNotReadyError(
                f"{deployment.environment.value} requires the "
                f"{expected_gate} approval gate"
            )
        digest_map = self._digest_map(deployment)
        prior = self._store.list_approvals(organization_id, deployment_id)
        if prior:
            latest = max(prior, key=lambda item: item.created_at)
            if (
                latest.gate == payload.gate
                and latest.decision is payload.decision
                and latest.digest_map == digest_map
            ):
                return latest
        approval = self._store.add_approval(
            DeploymentApproval(
                organization_id=organization_id,
                project_id=project_id,
                deployment_id=deployment_id,
                environment=deployment.environment,
                gate=payload.gate,
                decision=payload.decision,
                digest_map=digest_map,
                decided_by_user_id=user_id,
                reason=payload.reason,
            )
        )
        blockers = [
            item
            for item in deployment.blockers
            if item != "required deployment approval has not been supplied"
            and not item.startswith("deployment approval rejected")
        ]
        if payload.decision is ApprovalDecision.REJECTED:
            blockers.append(f"deployment approval rejected at {payload.gate} gate")
        updated = replace(
            deployment,
            status=(DeploymentStatus.BLOCKED if blockers else DeploymentStatus.PENDING),
            blockers=tuple(blockers),
            updated_at=datetime.now(UTC),
        )
        self._store.update_deployment(updated)
        return approval

    def list_approvals(self, organization_id, project_id, deployment_id):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        return self._store.list_approvals(organization_id, deployment_id)

    def record_qa_evidence(
        self, organization_id, project_id, deployment_id, user_id, payload
    ):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        if deployment.environment.value != "qa":
            raise OperationNotReadyError(
                "QAOps evidence can only be attached to a QA deployment"
            )
        if not self._qaops_hmac_secret:
            raise OperationNotReadyError(
                "QAOps authenticated handoff is not configured"
            )
        digest_map = {str(key): value for key, value in payload.digest_map.items()}
        if digest_map != self._digest_map(deployment):
            raise OperationNotReadyError(
                "QAOps evidence digest map does not match the deployment"
            )
        signed = json.dumps(
            {
                "provider": payload.provider,
                "external_run_id": payload.external_run_id,
                "outcome": payload.outcome,
                "digest_map": digest_map,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        expected = hmac.new(
            self._qaops_hmac_secret.encode(), signed, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, payload.signature):
            raise PermissionError("invalid QAOps evidence signature")
        evidence = self._store.add_qa_evidence(
            QAEvidence(
                organization_id=organization_id,
                project_id=project_id,
                deployment_id=deployment_id,
                provider=payload.provider,
                external_run_id=payload.external_run_id,
                outcome=payload.outcome,
                digest_map=digest_map,
                signature_digest=hashlib.sha256(payload.signature.encode()).hexdigest(),
                received_by_user_id=user_id,
            )
        )
        blockers = [
            item
            for item in deployment.blockers
            if item != "required QAOps evidence has not been supplied"
            and not item.startswith("QAOps evidence failed")
        ]
        if payload.outcome != "PASSED":
            blockers.append("QAOps evidence failed required verification")
        updated = replace(
            deployment,
            status=(DeploymentStatus.BLOCKED if blockers else DeploymentStatus.PENDING),
            blockers=tuple(blockers),
            updated_at=datetime.now(UTC),
        )
        self._store.update_deployment(updated)
        return evidence

    def list_qa_evidence(self, organization_id, project_id, deployment_id):
        self._project(organization_id, project_id)
        deployment = self._store.get_deployment(organization_id, deployment_id)
        if deployment is None or deployment.project_id != project_id:
            raise EntityNotFoundError("project deployment", deployment_id)
        return self._store.list_qa_evidence(organization_id, deployment_id)
