from fastapi import APIRouter

from app.api.v1.access import router as access_router
from app.api.v1.artifacts import router as artifacts_router
from app.api.v1.azure import router as azure_router
from app.api.v1.ci_pipeline import router as ci_pipeline_router
from app.api.v1.deployments import router as deployments_router
from app.api.v1.dora import router as dora_router
from app.api.v1.governance import router as governance_router
from app.api.v1.identity import platform_router
from app.api.v1.identity import router as identity_router
from app.api.v1.monitoring import router as monitoring_router
from app.api.v1.performance import router as performance_router
from app.api.v1.pipelines import router as pipelines_router
from app.api.v1.project_delivery import router as project_delivery_router
from app.api.v1.projects import router as projects_router
from app.api.v1.releases import router as releases_router
from app.api.v1.repositories import router as repositories_router
from app.api.v1.runners import router as runners_router
from app.api.v1.runs import router as runs_router
from app.api.v1.security import router as security_router
from app.api.v1.triggers import router as triggers_router
from app.api.v1.webhooks import router as webhooks_router

router = APIRouter(prefix="/api/v1")
router.include_router(projects_router)
router.include_router(performance_router)
router.include_router(project_delivery_router)
router.include_router(pipelines_router)
router.include_router(ci_pipeline_router)
router.include_router(deployments_router)
router.include_router(artifacts_router)
router.include_router(azure_router)
router.include_router(runs_router)
router.include_router(security_router)
router.include_router(runners_router)
router.include_router(releases_router)
router.include_router(dora_router)
router.include_router(monitoring_router)
router.include_router(governance_router)
router.include_router(identity_router)
router.include_router(access_router)
router.include_router(platform_router)
router.include_router(repositories_router)
router.include_router(triggers_router)
router.include_router(webhooks_router)
