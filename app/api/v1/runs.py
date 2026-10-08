from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status

from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.common import PageResponse
from app.schemas.mappers import (
    pipeline_run_detail,
    pipeline_run_summary,
    stage_run_detail,
    stage_run_summary,
    step_run_detail,
)
from app.schemas.runs import (
    LocalPipelineRunCreateRequest,
    PipelineRunCreateRequest,
    PipelineRunDetailResponse,
    PipelineRunSummaryResponse,
    StageRunDetailResponse,
    StageRunSummaryResponse,
    StepRunResponse,
)

router = APIRouter(tags=["pipeline-runs"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.post(
    "/pipelines/{pipeline_id}/local-runs",
    response_model=PipelineRunDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_local_pipeline_run(
    pipeline_id: UUID,
    payload: LocalPipelineRunCreateRequest,
    background_tasks: BackgroundTasks,
    container: Container,
) -> PipelineRunDetailResponse:
    run = container.local_pipeline_runs.prepare(
        pipeline_id, payload.repository_id, payload.branch
    )
    background_tasks.add_task(container.pipeline_execution.execute, run.id)
    return pipeline_run_detail(run)


@router.post(
    "/pipelines/{pipeline_id}/runs",
    response_model=PipelineRunDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pipeline_run(
    pipeline_id: UUID,
    payload: PipelineRunCreateRequest,
    container: Container,
) -> PipelineRunDetailResponse:
    run = container.pipeline_runs.create(
        pipeline_id=pipeline_id,
        config_version_id=payload.config_version_id,
        source_commit=payload.source_commit,
        source_branch=payload.source_branch,
        repository_id=payload.repository_id,
        trigger_type=payload.trigger_type,
        triggered_by=payload.triggered_by,
    )
    return pipeline_run_detail(run)


@router.get(
    "/pipelines/{pipeline_id}/runs",
    response_model=PageResponse[PipelineRunSummaryResponse],
)
def list_pipeline_runs(
    pipeline_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineRunSummaryResponse]:
    items, total = container.pipeline_runs.list(pipeline_id, offset, limit)
    return PageResponse(
        items=[pipeline_run_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/runs/{run_id}", response_model=PipelineRunDetailResponse)
def get_pipeline_run(run_id: UUID, container: Container) -> PipelineRunDetailResponse:
    return pipeline_run_detail(container.pipeline_runs.get(run_id))


@router.post("/runs/{run_id}/execute", response_model=PipelineRunDetailResponse)
async def execute_pipeline_run(
    run_id: UUID, container: Container
) -> PipelineRunDetailResponse:
    # Task 3 owns command execution; config publication only prepares the
    # immutable definition consumed here.
    if container.pipeline_execution is None:
        from app.core.exceptions import OperationNotReadyError

        raise OperationNotReadyError("pipeline execution service is not configured")
    return pipeline_run_detail(await container.pipeline_execution.execute(run_id))


@router.get(
    "/runs/{run_id}/stages",
    response_model=PageResponse[StageRunSummaryResponse],
)
def list_stage_runs(
    run_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[StageRunSummaryResponse]:
    run = container.pipeline_runs.get(run_id)
    stages = sorted(
        run.stages,
        key=lambda item: run.resolved_definition.stage(item.stage_definition_id).order,
    )
    return PageResponse(
        items=[
            stage_run_summary(run, item) for item in stages[offset : offset + limit]
        ],
        offset=offset,
        limit=limit,
        total=len(stages),
    )


@router.get(
    "/runs/{run_id}/stages/{stage_definition_id}",
    response_model=StageRunDetailResponse,
)
def get_stage_run(
    run_id: UUID, stage_definition_id: str, container: Container
) -> StageRunDetailResponse:
    run = container.pipeline_runs.get(run_id)
    stage = container.pipeline_runs.stage(run_id, stage_definition_id)
    return stage_run_detail(run, stage)


@router.get(
    "/runs/{run_id}/stages/{stage_definition_id}/steps/{step_definition_id}",
    response_model=StepRunResponse,
)
def get_step_run(
    run_id: UUID,
    stage_definition_id: str,
    step_definition_id: str,
    container: Container,
) -> StepRunResponse:
    run = container.pipeline_runs.get(run_id)
    stage = container.pipeline_runs.stage(run_id, stage_definition_id)
    step = container.pipeline_runs.step(run_id, stage_definition_id, step_definition_id)
    return step_run_detail(run, stage, step)
