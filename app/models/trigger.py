from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.pipelines.triggers import TriggerType
from app.models.repository import RepositoryModel

trigger_type_enum = Enum(
    TriggerType,
    name="pipeline_trigger_type",
    native_enum=False,
    length=30,
    create_constraint=True,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)


class PipelineTriggerModel(Base):
    __tablename__ = "pipeline_triggers"
    __table_args__ = (
        Index("ix_pipeline_triggers_pipeline_created", "pipeline_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(RepositoryModel.id, use_alter=True),
        nullable=False,
    )
    trigger_type: Mapped[TriggerType] = mapped_column(trigger_type_enum, nullable=False)
    branch: Mapped[str] = mapped_column(String(255), nullable=False)
    webhook_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    webhook_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    encrypted_secret_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_type: Mapped[str] = mapped_column(
        String(255), nullable=False, default="application/json"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GitHubWebhookDeliveryModel(Base):
    __tablename__ = "github_webhook_deliveries"

    delivery_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
