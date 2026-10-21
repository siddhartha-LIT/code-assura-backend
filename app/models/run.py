from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.repository import RepositoryModel


class PipelineRunModel(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        UniqueConstraint(
            "pipeline_id", "id", name="uq_pipeline_runs_pipeline_id_id"
        ),
        UniqueConstraint(
            "pipeline_id",
            "id",
            "config_version_id",
            "repository_id",
            "source_commit",
            "status",
            name="uq_pipeline_runs_release_evidence",
        ),
        ForeignKeyConstraint(
            ["pipeline_id", "config_version_id"],
            ["pipeline_config_versions.pipeline_id", "pipeline_config_versions.id"],
            name="fk_pipeline_runs_pipeline_config",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pipeline_id", "repository_id"],
            [
                "scm.repositories.pipeline_id_text",
                "scm.repositories.id",
            ],
            name="fk_pipeline_runs_pipeline_repository",
            ondelete="RESTRICT",
            use_alter=True,
        ).ddl_if(dialect="postgresql"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False
    )
    config_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_config_versions.id"), nullable=False
    )
    source_commit: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    repository_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            RepositoryModel.id,
            name="fk_pipeline_runs_repository_id",
            use_alter=True,
        ),
        nullable=True,
    )
    trigger_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    triggered_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    commit_author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    commit_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pull_request_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    runtime_outputs: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    log_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    log_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class StageRunModel(Base):
    __tablename__ = "stage_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_runs.id"), nullable=False
    )
    stage_definition_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class StepRunModel(Base):
    __tablename__ = "step_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    stage_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stage_runs.id"), nullable=False
    )
    step_definition_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stdout: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stderr: Mapped[str] = mapped_column(Text, nullable=False, default="")
    log_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    log_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class StepLogEntryModel(Base):
    __tablename__ = "step_log_entries"
    __table_args__ = (
        CheckConstraint(
            "stream IN ('stdout', 'stderr')", name="ck_step_log_entries_stream"
        ),
        CheckConstraint(
            "sequence > 0 AND run_sequence > 0",
            name="ck_step_log_entries_positive_sequences",
        ),
        CheckConstraint(
            "length(content) <= 65536",
            name="ck_step_log_entries_content_length",
        ),
        Index(
            "ix_step_log_entries_step_sequence",
            "step_run_id",
            "sequence",
            unique=True,
        ),
        Index(
            "ix_step_log_entries_run_sequence",
            "pipeline_run_id",
            "run_sequence",
            unique=True,
        ),
        Index(
            "ix_step_log_entries_run_step_cursor",
            "pipeline_run_id",
            "step_run_id",
            "run_sequence",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False
    )
    step_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("step_runs.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    run_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    stream: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
