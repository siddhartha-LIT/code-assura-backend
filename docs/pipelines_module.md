# Pipelines module

The CI/CD control plane: projects, pipelines, pipeline components (language,
framework, runtime version, database, migration tool), versioned pipeline
configurations, runs and step execution.

- Postgres schema: `oltp`
- Swagger UI: http://localhost:8000/docs

## Endpoints (`/api/v1`)

| Area | Router |
|---|---|
| Projects | `app/api/v1/projects.py` |
| Pipelines, config versions, resolved definitions | `app/api/v1/pipelines.py` |
| Pipeline components | `app/api/v1/ci_pipeline.py` |
| Runs, stage runs, step runs | `app/api/v1/runs.py` |

The full request/response contract is in
[FRONTEND_API_INTEGRATION.md](FRONTEND_API_INTEGRATION.md).

## Code

| Layer | Files |
|---|---|
| models | `project.py`, `pipeline.py`, `component.py`, `run.py` |
| schemas | `projects.py`, `pipelines.py`, `ci_pipeline.py`, `runs.py`, `common.py`, `mappers.py` |
| crud | `crud_project.py`, `crud_pipeline.py`, `crud_component.py`, `crud_run.py` |
| services | `project_service.py`, `pipeline_service.py`, `component_service.py`, `pipeline_config_service.py`, `pipeline_run_service.py`, `resolvers.py`, `execution/` |
| domain | `domain/projects`, `domain/pipelines`, `domain/runs` (state machine) |

## Test

```bash
python -m pytest tests/task2 tests/task3 tests/task4 tests/unit/domain
```
