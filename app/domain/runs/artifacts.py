from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RunArtifact:
    id: UUID
    run_id: UUID
    stage_definition_id: str
    step_definition_id: str
    name: str
    relative_path: str
    content_type: str
    size_bytes: int
    created_at: datetime
