from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import SCM_SCHEMA
from app.db.base import ScmBase
from app.domain.repositories.models import GitProvider

git_provider_enum = Enum(
    GitProvider,
    name="git_provider",
    native_enum=False,
    length=20,
    create_constraint=True,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)


class RepositoryCredentialModel(ScmBase):
    __tablename__ = "repository_credentials"
    __table_args__ = (
        Index(
            "ix_repository_credentials_pipeline_created", "pipeline_id", "created_at"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    pipeline_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    provider: Mapped[GitProvider] = mapped_column(git_provider_enum, nullable=False)
    credential_name: Mapped[str] = mapped_column(String(255), nullable=False)
    username_value: Mapped[str] = mapped_column(Text, nullable=False)
    username_is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False)
    encrypted_pat_token: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class RepositoryModel(ScmBase):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint(
            "pipeline_id",
            "provider",
            "external_id",
            name="uq_repositories_pipeline_provider_external",
        ),
        Index("ix_repositories_pipeline_created", "pipeline_id", "created_at"),
        UniqueConstraint(
            "pipeline_id_text", "id", name="uq_repositories_pipeline_text_id"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    pipeline_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    # Compatibility key for the legacy UUID SCM identifier versus the OLTP
    # varchar UUID identifier. PostgreSQL computes it; callers never supply it.
    pipeline_id_text: Mapped[str] = mapped_column(
        String(36),
        Computed("CAST(pipeline_id AS VARCHAR(36))", persisted=True),
        nullable=False,
    )
    provider: Mapped[GitProvider] = mapped_column(git_provider_enum, nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    repository_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    credential_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(f"{SCM_SCHEMA}.repository_credentials.id"), nullable=False
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
