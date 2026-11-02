"""No-write project deployment adapter used when live Azure execution is disabled."""

from uuid import UUID


class SimulatedProjectDeploymentAdapter:
    """Exercise orchestration without calling Azure or claiming live success."""

    execution_mode = "SIMULATION"

    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    async def run_migration(self, binding, migration, deployment_id: UUID):
        del migration, deployment_id
        self.events.append(("migration", str(binding["component_id"])))
        return {
            "status": "SIMULATED",
            "execution_id": None,
            "schema_revision_verified": False,
            "events": ["SIMULATION: migration job was not started"],
        }

    async def deploy_component(self, binding, image_reference, deployment_id: UUID):
        del image_reference, deployment_id
        self.events.append(("deploy", str(binding["component_id"])))
        return {
            "status": "SIMULATED",
            "revision": None,
            "previous_revision": None,
            "previous_image_reference": None,
            "events": ["SIMULATION: Container App update was not sent to Azure"],
        }

    async def verify_component(self, binding, revision, deployment_id: UUID):
        del revision, deployment_id
        self.events.append(("verify", str(binding["component_id"])))
        return {
            "status": "SIMULATED",
            "health": "NOT_VERIFIED",
            "events": ["SIMULATION: Azure revision and health were not verified"],
        }
