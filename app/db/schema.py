"""Runtime checks for the Alembic schema required by this application image."""

from dataclasses import dataclass
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine


@dataclass(frozen=True, slots=True)
class SchemaCompatibility:
    current: tuple[str, ...]
    expected: tuple[str, ...]

    @property
    def compatible(self) -> bool:
        return self.current == self.expected


def expected_schema_revisions() -> tuple[str, ...]:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return tuple(sorted(ScriptDirectory.from_config(config).get_heads()))


def schema_compatibility(engine: Engine) -> SchemaCompatibility:
    expected = expected_schema_revisions()
    with engine.connect() as connection:
        table = connection.execute(
            text("SELECT to_regclass('oltp.alembic_version')")
        ).scalar_one_or_none()
        if table is None:
            current: tuple[str, ...] = ()
        else:
            current = tuple(
                sorted(
                    connection.execute(
                        text("SELECT version_num FROM oltp.alembic_version")
                    ).scalars()
                )
            )
    return SchemaCompatibility(current=current, expected=expected)


def require_compatible_schema(engine: Engine) -> SchemaCompatibility:
    compatibility = schema_compatibility(engine)
    if not compatibility.compatible:
        current = ",".join(compatibility.current) or "unversioned"
        expected = ",".join(compatibility.expected) or "no migration head"
        raise RuntimeError(
            "database schema is incompatible with this application image: "
            f"current={current}; expected={expected}"
        )
    return compatibility
