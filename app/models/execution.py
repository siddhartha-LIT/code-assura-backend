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
from app.models.identity import OrganizationModel


class ExecutionJobModel(Base):
    __tablename__ = "execution_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','leased','retry_wait','cancel_requested',"
            "'cancelled','succeeded','failed')",
            name="ck_execution_jobs_status",
        ),
        CheckConstraint(
            "attempt >= 0 AND max_attempts > 0 AND attempt <= max_attempts",
            name="ck_execution_jobs_attempts",
        ),
        Index("ix_execution_jobs_claim", "status", "available_at", "created_at"),
        Index("ix_execution_jobs_organization_status", "organization_id", "status"),
        UniqueConstraint(
            "organization_id",
            "id",
            "run_id",
            name="uq_execution_jobs_tenant_job_run",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_execution_jobs_tenant_project",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "pipeline_id"],
            ["pipelines.project_id", "pipelines.id"],
            name="fk_execution_jobs_project_pipeline",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pipeline_id", "run_id"],
            ["pipeline_runs.pipeline_id", "pipeline_runs.id"],
            name="fk_execution_jobs_pipeline_run",
            ondelete="CASCADE",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    pipeline_id: Mapped[str] = mapped_column(String(36), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ExecutionEventModel(Base):
    __tablename__ = "execution_events"
    __table_args__ = (
        Index("ix_execution_events_job_time", "job_id", "occurred_at"),
        Index(
            "ix_execution_events_organization_time", "organization_id", "occurred_at"
        ),
        ForeignKeyConstraint(
            ["organization_id", "job_id", "run_id"],
            [
                "execution_jobs.organization_id",
                "execution_jobs.id",
                "execution_jobs.run_id",
            ],
            name="fk_execution_events_tenant_job_run",
            ondelete="CASCADE",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    job_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    sanitized_payload: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class RunnerRegistrationModel(Base):
    __tablename__ = "runner_registrations"
    __table_args__ = (
        CheckConstraint(
            "provider IN ('LOCAL_DOCKER','AZURE')",
            name="ck_runner_registrations_provider",
        ),
        UniqueConstraint(
            "organization_id", "provider", name="uq_runner_registrations_org_provider"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    worker_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    capabilities: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    blockers: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
