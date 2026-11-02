"""Import retained, genuine scanner JSON reports into durable security storage."""

from app.core.config import settings
from app.crud.crud_run import SqlPipelineRunRepository
from app.crud.crud_security import SqlSecurityFindingStore
from app.db.session import SessionFactory
from app.services.security_service import SecurityIngestionService


def main() -> None:
    runs = SqlPipelineRunRepository(
        SessionFactory,
        settings.pipeline_run_log_max_bytes,
        settings.pipeline_step_log_max_bytes,
        settings.pipeline_log_detail_max_entries,
    )
    service = SecurityIngestionService(
        SqlSecurityFindingStore(SessionFactory), settings.security_scan_retention_days
    )
    result = service.backfill_workspaces(runs, settings.pipeline_workspace_root)
    print(
        "security report backfill: "
        f"imported={result['imported']} skipped={result['skipped']} "
        f"invalid={result['invalid']}"
    )


if __name__ == "__main__":
    main()
