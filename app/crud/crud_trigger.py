from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.pipelines.triggers import PipelineTrigger, TriggerType
from app.models.trigger import GitHubWebhookDeliveryModel, PipelineTriggerModel


def _to_domain(row: PipelineTriggerModel) -> PipelineTrigger:
    return PipelineTrigger(
        id=row.id,
        pipeline_id=UUID(row.pipeline_id),
        repository_id=row.repository_id,
        trigger_type=TriggerType(row.trigger_type),
        branch=row.branch,
        webhook_name=row.webhook_name,
        webhook_url=row.webhook_url,
        encrypted_secret_token=row.encrypted_secret_token,
        content_type=row.content_type,
        enabled=row.enabled,
        created_at=row.created_at,
    )


class SqlPipelineTriggerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, trigger: PipelineTrigger) -> None:
        self._session.add(
            PipelineTriggerModel(
                id=trigger.id,
                pipeline_id=str(trigger.pipeline_id),
                repository_id=trigger.repository_id,
                trigger_type=trigger.trigger_type,
                branch=trigger.branch,
                webhook_name=trigger.webhook_name,
                webhook_url=trigger.webhook_url,
                encrypted_secret_token=trigger.encrypted_secret_token,
                content_type=trigger.content_type,
                enabled=trigger.enabled,
                created_at=trigger.created_at,
            )
        )
        self._session.commit()

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[PipelineTrigger, ...], int]:
        where = PipelineTriggerModel.pipeline_id == str(pipeline_id)
        total = self._session.scalar(
            select(func.count())
            .select_from(PipelineTriggerModel)
            .where(where)
        )
        rows = self._session.scalars(
            select(PipelineTriggerModel)
            .where(where)
            .order_by(PipelineTriggerModel.created_at, PipelineTriggerModel.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return tuple(_to_domain(row) for row in rows), total or 0

    def claim_delivery(self, pipeline_id: UUID, delivery_key: str) -> bool:
        from sqlalchemy.exc import IntegrityError

        self._session.add(
            GitHubWebhookDeliveryModel(
                delivery_key=f"{pipeline_id}:{delivery_key}",
                pipeline_id=str(pipeline_id),
                received_at=datetime.now(UTC),
            )
        )
        try:
            self._session.commit()
        except IntegrityError:
            self._session.rollback()
            return False
        return True
