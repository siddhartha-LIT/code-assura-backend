from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base

class PipelineModel(Base):
    __tablename__ = "pipelines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[str] = mapped_column(String(36), ForeignKey("repositories.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    current_config_version_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("pipeline_config_versions.id", use_alter=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

class PipelineConfigVersionModel(Base):
    __tablename__ = "pipeline_config_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(String(36), ForeignKey("pipelines.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    definition_mode: Mapped[str] = mapped_column(String(50), nullable=False)
    canonical_definition: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

class ResolvedDefinitionModel(Base):
    __tablename__ = "resolved_definitions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    config_version_id: Mapped[str] = mapped_column(String(36), ForeignKey("pipeline_config_versions.id"), nullable=False)
    resolved_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
