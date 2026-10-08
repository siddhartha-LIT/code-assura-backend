from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response

from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.artifacts import RunArtifactResponse
from app.schemas.common import PageResponse

router = APIRouter(tags=["run-artifacts"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.get(
    "/runs/{run_id}/artifacts",
    response_model=PageResponse[RunArtifactResponse],
)
def list_run_artifacts(
    run_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[RunArtifactResponse]:
    artifacts = container.run_artifacts.list(run_id)
    return PageResponse(
        items=list(artifacts[offset : offset + limit]),
        offset=offset,
        limit=limit,
        total=len(artifacts),
    )


@router.get("/runs/{run_id}/artifacts/{artifact_id}/content")
def read_run_artifact(
    run_id: UUID, artifact_id: UUID, container: Container
) -> Response:
    artifact, content = container.run_artifacts.read_text(run_id, artifact_id)
    return Response(content=content, media_type=artifact.content_type)


@router.get("/runs/{run_id}/artifacts/{artifact_id}/download")
def download_run_artifact(
    run_id: UUID, artifact_id: UUID, container: Container
) -> FileResponse:
    artifact, path = container.run_artifacts.get(run_id, artifact_id)
    return FileResponse(
        path,
        media_type=artifact.content_type,
        filename=artifact.name,
    )
