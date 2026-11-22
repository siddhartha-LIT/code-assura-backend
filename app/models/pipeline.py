from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PipelineModel(Base):
    __tablename__ = "pipelines"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_pipelines_project_id_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    current_config_version_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("pipeline_config_versions.id", use_alter=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    retention_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    retention_keep_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default="90"
    )
    retention_keep_last_runs: Mapped[int] = mapped_column(
        Integer, nullable=False, default=100, server_default="100"
    )
    retention_log_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )
    retention_artifact_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=14, server_default="14"
    )


class PipelineConfigVersionModel(Base):
    __tablename__ = "pipeline_config_versions"
    __table_args__ = (
        UniqueConstraint(
            "pipeline_id", "id", name="uq_pipeline_configs_pipeline_id_id"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    definition_mode: Mapped[str] = mapped_column(String(50), nullable=False)
    canonical_definition: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ResolvedDefinitionModel(Base):
    __tablename__ = "resolved_definitions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    config_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_config_versions.id"), nullable=False
    )
    resolved_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
