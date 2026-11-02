import os
import re
from pathlib import Path

from app.domain.common.errors import DomainValidationError

_REFERENCE = re.compile(r"\$\{workspace_env\.([A-Z][A-Z0-9_]*)\}")
_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_PLATFORM_SECRET_NAMES = frozenset(
    {
        "POSTGRES_PASSWORD",
        "CREDENTIAL_ENCRYPTION_KEY",
        "OIDC_CLIENT_SECRET",
        "LOCAL_DOCKER_WORKER_TOKEN",
    }
)


def resolve_environment(
    entries: tuple[tuple[str, str], ...], workspace: Path
) -> dict[str, str]:
    """Resolve explicit environment references without persisting their values."""

    if not entries:
        return {}
    contract = _read_environment_file(workspace / ".env.example", values=False)
    resolved: dict[str, str] = {}
    for name, configured_value in entries:
        match = _REFERENCE.fullmatch(configured_value)
        if match is None:
            resolved[name] = configured_value
            continue
        source_name = match.group(1)
        if source_name in _PLATFORM_SECRET_NAMES:
            raise DomainValidationError(
                f"platform credential is not available to workloads: {source_name}"
            )
        if source_name not in contract:
            raise DomainValidationError(
                f"runtime environment variable is not declared by .env.example: "
                f"{source_name}"
            )
        value = os.environ.get(source_name)
        if value is None or not value:
            raise DomainValidationError(
                "required runtime environment variable is not configured: "
                f"{source_name}"
            )
        resolved[name] = value
    return resolved


def _read_environment_file(path: Path, *, values: bool) -> dict[str, str]:
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.removeprefix("export ").strip()
        if not _NAME.fullmatch(name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        result[name] = value if values else ""
    return result
