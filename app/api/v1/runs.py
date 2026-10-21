from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.auth.dependencies import (
    get_authenticated_principal,
    get_authorized_pipeline_execute,
    get_authorized_pipeline_run_read,
    get_authorized_run,
    get_authorized_run_execution,
    get_authorized_run_logs,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.pipelines.models import Pipeline
from app.domain.runs.models import PipelineRun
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
    RunLogPageResponse,
    RunLogRecordResponse,
    StageRunDetailResponse,
    StageRunSummaryResponse,
    StepRunResponse,
)
from app.services.execution.security import (
    SecretRedactor,
    classify_log_level,
    normalize_log_display,
)

router = APIRouter(tags=["pipeline-runs"])
Container = Annotated[ApplicationContainer, Depends(get_container)]
AuthorizedPipelineExecute = Annotated[
    Pipeline, Depends(get_authorized_pipeline_execute)
]
AuthorizedPipelineRunRead = Annotated[
    Pipeline, Depends(get_authorized_pipeline_run_read)
]
AuthorizedRun = Annotated[PipelineRun, Depends(get_authorized_run)]
AuthorizedRunLogs = Annotated[PipelineRun, Depends(get_authorized_run_logs)]
AuthorizedRunExecution = Annotated[PipelineRun, Depends(get_authorized_run_execution)]


@router.post(
    "/pipelines/{pipeline_id}/local-runs",
    response_model=PipelineRunDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_local_pipeline_run(
    pipeline: AuthorizedPipelineExecute,
    payload: LocalPipelineRunCreateRequest,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_authenticated_principal)],
) -> PipelineRunDetailResponse:
    run = container.local_pipeline_runs.prepare(
        pipeline.id, payload.repository_id, payload.branch
    )
    container.execution_queue.enqueue(principal.organization_id, run.id)
    return pipeline_run_detail(run)


@router.post(
    "/pipelines/{pipeline_id}/runs",
    response_model=PipelineRunDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pipeline_run(
    pipeline: AuthorizedPipelineExecute,
    payload: PipelineRunCreateRequest,
    container: Container,
) -> PipelineRunDetailResponse:
    run = container.pipeline_runs.create(
        pipeline_id=pipeline.id,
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
    pipeline: AuthorizedPipelineRunRead,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineRunSummaryResponse]:
    items, total = container.pipeline_runs.list(pipeline.id, offset, limit)
    return PageResponse(
        items=[pipeline_run_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/runs/{run_id}", response_model=PipelineRunDetailResponse)
def get_pipeline_run(run: AuthorizedRun) -> PipelineRunDetailResponse:
    return pipeline_run_detail(run)


@router.get("/runs/{run_id}/logs", response_model=RunLogPageResponse)
def get_pipeline_run_logs(
    run: AuthorizedRunLogs,
    container: Container,
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1_000)] = 250,
    stage_run_id: UUID | None = None,
    step_run_id: UUID | None = None,
) -> RunLogPageResponse:
    entries, has_more = container.pipeline_runs.logs(
        run.id,
        after_sequence,
        limit,
        step_run_id=step_run_id,
        stage_run_id=stage_run_id,
    )
    redactor = SecretRedactor()
    records = []
    for entry in entries:
        content = redactor.redact(entry.content)
        message = normalize_log_display(content)
        records.append(
            RunLogRecordResponse(
                id=entry.id,
                pipeline_run_id=entry.pipeline_run_id,
                step_run_id=entry.step_run_id,
                sequence=entry.sequence,
                run_sequence=entry.run_sequence,
                stream=entry.stream,
                level=classify_log_level(message, entry.stream),
                content=content,
                message=message,
                created_at=entry.created_at,
            )
        )
    return RunLogPageResponse(
        entries=records,
        next_sequence=(records[-1].run_sequence if records else after_sequence),
        has_more=has_more,
    )


@router.post("/runs/{run_id}/execute", response_model=PipelineRunDetailResponse)
def execute_pipeline_run(
    run: AuthorizedRunExecution,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_authenticated_principal)],
) -> PipelineRunDetailResponse:
    if container.execution_queue is None:
        from app.core.exceptions import OperationNotReadyError

        raise OperationNotReadyError("durable execution queue is not configured")
    container.execution_queue.enqueue(principal.organization_id, run.id)
    return pipeline_run_detail(run)


@router.get(
    "/runs/{run_id}/stages",
    response_model=PageResponse[StageRunSummaryResponse],
)
def list_stage_runs(
    run: AuthorizedRun,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[StageRunSummaryResponse]:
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
    run: AuthorizedRun, stage_definition_id: str
) -> StageRunDetailResponse:
    stage = next(
        (
            item
            for item in run.stages
            if item.stage_definition_id == stage_definition_id
        ),
        None,
    )
    if stage is None:
        from app.core.exceptions import EntityNotFoundError

        raise EntityNotFoundError("stage run", stage_definition_id)
    return stage_run_detail(run, stage)


@router.get(
    "/runs/{run_id}/stages/{stage_definition_id}/steps/{step_definition_id}",
    response_model=StepRunResponse,
)
def get_step_run(
    run: AuthorizedRun,
    stage_definition_id: str,
    step_definition_id: str,
) -> StepRunResponse:
    stage = next(
        (
            item
            for item in run.stages
            if item.stage_definition_id == stage_definition_id
        ),
        None,
    )
    if stage is None:
        from app.core.exceptions import EntityNotFoundError

        raise EntityNotFoundError("stage run", stage_definition_id)
    step = next(
        (item for item in stage.steps if item.step_definition_id == step_definition_id),
        None,
    )
    if step is None:
        from app.core.exceptions import EntityNotFoundError

        raise EntityNotFoundError("step run", step_definition_id)
    return step_run_detail(run, stage, step)
