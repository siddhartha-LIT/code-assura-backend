import shutil
from pathlib import Path

from app.domain.common.identifiers import EntityId


# Creates one backend-controlled directory per run; command working
# directories are subsequently constrained beneath this root.
class LocalRunWorkspace:
    def __init__(self, root: Path) -> None:
        self._root = root

    def prepare(self, run_id: EntityId) -> Path:
        workspace = self._workspace(run_id)
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    def clone(self, source_run_id: EntityId, target_run_id: EntityId) -> bool:
        source = self._workspace(source_run_id)
        if not source.is_dir():
            return False
        target = self._workspace(target_run_id)
        shutil.copytree(source, target, dirs_exist_ok=True)
        return True

    def cleanup(self, run_id: EntityId) -> None:
        workspace = self._workspace(run_id)
        if workspace.exists():
            shutil.rmtree(workspace)

    def _workspace(self, run_id: EntityId) -> Path:
        root = self._root.resolve()
        workspace = (root / str(run_id)).resolve()
        if workspace.parent != root:
            raise ValueError("run workspace must be an exact child of workspace root")
        return workspace
