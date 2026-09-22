from collections.abc import Iterable, Mapping

from app.domain.common.errors import DomainValidationError


def require_text(value: str, field_name: str) -> None:
    if not value or not value.strip():
        raise DomainValidationError(f"{field_name} must not be blank")


def require_non_negative(value: int, field_name: str) -> None:
    if value < 0:
        raise DomainValidationError(f"{field_name} must be non-negative")


def require_unique(values: Iterable[object], field_name: str) -> None:
    items = tuple(values)
    if len(items) != len(set(items)):
        raise DomainValidationError(f"{field_name} must be unique")


def validate_dependency_graph(
    dependencies: Mapping[str, tuple[str, ...]], graph_name: str
) -> None:
    node_ids = set(dependencies)
    for node_id, required_ids in dependencies.items():
        require_unique(required_ids, f"{graph_name} dependencies for {node_id}")
        if node_id in required_ids:
            raise DomainValidationError(
                f"{graph_name} node {node_id} cannot depend on itself"
            )
        missing = set(required_ids) - node_ids
        if missing:
            missing_list = ", ".join(sorted(missing))
            raise DomainValidationError(
                f"{graph_name} node {node_id} has missing dependencies: {missing_list}"
            )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node_id: str) -> None:
        if node_id in visiting:
            raise DomainValidationError(f"{graph_name} contains a dependency cycle")
        if node_id in visited:
            return
        visiting.add(node_id)
        for dependency_id in dependencies[node_id]:
            visit(dependency_id)
        visiting.remove(node_id)
        visited.add(node_id)

    for node_id in dependencies:
        visit(node_id)

