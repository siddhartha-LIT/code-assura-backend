import re
from pathlib import PurePosixPath

from app.domain.common.errors import DomainValidationError

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def validate_dockerfile_directory(value: str) -> str:
    """Return a canonical repository-relative Dockerfile directory."""
    if not isinstance(value, str) or not value.strip():
        raise DomainValidationError("dockerfile_directory must be a non-empty path")
    value = value.strip()
    if "\\" in value or _WINDOWS_DRIVE.match(value):
        raise DomainValidationError(
            "dockerfile_directory must be a repository-relative POSIX path"
        )
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise DomainValidationError(
            "dockerfile_directory must remain inside the repository workspace"
        )
    normalized = path.as_posix().rstrip("/") or "."
    if normalized == ".":
        return normalized
    if any(part in {"", "."} for part in path.parts):
        raise DomainValidationError(
            "dockerfile_directory must be a normalized repository-relative path"
        )
    return normalized
