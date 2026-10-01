from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.common.identifiers import EntityId
from app.domain.repositories.models import GitProvider

from .base import Base

git_provider_enum = Enum(
    GitProvider,
    native_enum=False,
    length=20,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)


class RepositoryModel(Base):
    __tablename__ = "repositories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False
    )
    provider: Mapped[GitProvider] = mapped_column(git_provider_enum, nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(100), nullable=False)
    repository_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    credential_id: Mapped[EntityId | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repository_credentials.id"), nullable=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class RepositoryCredentialModel(Base):
    __tablename__ = "repository_credentials"

    id: Mapped[EntityId] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False, index=True
    )
    provider: Mapped[GitProvider] = mapped_column(git_provider_enum, nullable=False)
    credential_name: Mapped[str] = mapped_column(String(255), nullable=False)
    username_value: Mapped[str] = mapped_column(Text, nullable=False)
    username_is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False)
    encrypted_pat_token: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
