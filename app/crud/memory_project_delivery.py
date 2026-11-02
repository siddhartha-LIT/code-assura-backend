from threading import RLock
from uuid import UUID

from app.domain.project_delivery import (
    ProjectCDConfiguration,
    ProjectDeployment,
    ProjectReleaseBundle,
    RegistryBinding,
)


class InMemoryProjectDeliveryStore:
    def __init__(self) -> None:
        self.bindings: dict[tuple[UUID, UUID], RegistryBinding] = {}
        self.bundles: dict[UUID, ProjectReleaseBundle] = {}
        self.configurations: dict[UUID, ProjectCDConfiguration] = {}
        self.deployments: dict[UUID, ProjectDeployment] = {}
        self.approvals = {}
        self.qa_evidence = {}
        self._lock = RLock()

    def save_registry_binding(self, item):
        with self._lock:
            self.bindings[(item.organization_id, item.component_id)] = item
        return item

    def list_registry_bindings(self, organization_id, project_id):
        return tuple(
            item
            for (org, _), item in self.bindings.items()
            if org == organization_id and item.project_id == project_id
        )

    def next_bundle_version(self, organization_id, project_id):
        return 1 + max(
            (
                item.version
                for item in self.bundles.values()
                if item.organization_id == organization_id
                and item.project_id == project_id
            ),
            default=0,
        )

    def add_bundle(self, item):
        self.bundles[item.id] = item
        return item

    def get_bundle(self, organization_id, item_id):
        item = self.bundles.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def list_bundles(self, organization_id, project_id):
        return tuple(
            sorted(
                (
                    i
                    for i in self.bundles.values()
                    if i.organization_id == organization_id
                    and i.project_id == project_id
                ),
                key=lambda i: i.version,
                reverse=True,
            )
        )

    def next_configuration_version(self, organization_id, project_id):
        return 1 + max(
            (
                item.version
                for item in self.configurations.values()
                if item.organization_id == organization_id
                and item.project_id == project_id
            ),
            default=0,
        )

    def add_configuration(self, item):
        self.configurations[item.id] = item
        return item

    def get_configuration(self, organization_id, item_id):
        item = self.configurations.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def list_configurations(self, organization_id, project_id):
        return tuple(
            sorted(
                (
                    i
                    for i in self.configurations.values()
                    if i.organization_id == organization_id
                    and i.project_id == project_id
                ),
                key=lambda i: i.version,
                reverse=True,
            )
        )

    def add_deployment(self, item):
        existing = next(
            (
                i
                for i in self.deployments.values()
                if i.organization_id == item.organization_id
                and i.idempotency_key_hash == item.idempotency_key_hash
            ),
            None,
        )
        if existing:
            return existing
        self.deployments[item.id] = item
        return item

    def get_deployment(self, organization_id, item_id):
        item = self.deployments.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def update_deployment(self, item):
        with self._lock:
            current = self.deployments.get(item.id)
            if current is None or current.organization_id != item.organization_id:
                return None
            self.deployments[item.id] = item
        return item

    def claim_deployment(self, item):
        with self._lock:
            current = self.deployments.get(item.id)
            if (
                current is None
                or current.organization_id != item.organization_id
                or current.status.value
                not in {"PENDING", "FAILED", "PARTIALLY_DEPLOYED"}
            ):
                return None
            self.deployments[item.id] = item
            return item

    def list_deployments(self, organization_id, project_id):
        return tuple(
            sorted(
                (
                    i
                    for i in self.deployments.values()
                    if i.organization_id == organization_id
                    and i.project_id == project_id
                ),
                key=lambda i: i.created_at,
                reverse=True,
            )
        )

    def add_approval(self, item):
        self.approvals[item.id] = item
        return item

    def list_approvals(self, organization_id, deployment_id):
        return tuple(
            item
            for item in self.approvals.values()
            if item.organization_id == organization_id
            and item.deployment_id == deployment_id
        )

    def add_qa_evidence(self, item):
        existing = next(
            (
                evidence
                for evidence in self.qa_evidence.values()
                if evidence.organization_id == item.organization_id
                and evidence.provider == item.provider
                and evidence.external_run_id == item.external_run_id
            ),
            None,
        )
        if existing:
            return existing
        self.qa_evidence[item.id] = item
        return item

    def list_qa_evidence(self, organization_id, deployment_id):
        return tuple(
            item
            for item in self.qa_evidence.values()
            if item.organization_id == organization_id
            and item.deployment_id == deployment_id
        )
