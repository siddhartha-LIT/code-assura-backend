from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RunArtifactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    stage_definition_id: str
    step_definition_id: str
    name: str
    relative_path: str
    content_type: str
    size_bytes: int
    created_at: datetime
