from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from repository_integration_service.database import Base


class GitProvider(StrEnum):
    GITHUB = "github"
    BITBUCKET = "bitbucket"


provider_enum = Enum(
    GitProvider,
    name="git_provider",
    values_callable=lambda enum_type: [member.value for member in enum_type],
)


class RepositoryCredential(Base):
    __tablename__ = "repository_credentials"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    scope_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True
    )
    provider: Mapped[GitProvider] = mapped_column(provider_enum, nullable=False)
    username_value: Mapped[str] = mapped_column(Text, nullable=False)
    username_is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False)
    encrypted_pat_token: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ConnectedRepository(Base):
    __tablename__ = "connected_repositories"
    __table_args__ = (
        UniqueConstraint(
            "scope_id",
            "provider",
            "external_id",
            name="uq_connected_repo_scope_provider_external",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    scope_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True
    )
    credential_id: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("repository_credentials.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[GitProvider] = mapped_column(provider_enum, nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(500), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    repository_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
