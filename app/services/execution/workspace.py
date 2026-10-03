from pathlib import Path

from app.domain.common.identifiers import EntityId


# Creates one backend-controlled directory per run; command working
# directories are subsequently constrained beneath this root.
class LocalRunWorkspace:
    def __init__(self, root: Path) -> None:
        self._root = root

    def prepare(self, run_id: EntityId) -> Path:
        workspace = self._root.resolve() / str(run_id)
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace
