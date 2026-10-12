"""repair missing pipeline run columns

Revision ID: 9c4e2f1a6b73
Revises: 7d61c8a9452e
Create Date: 2026-10-07
"""

from collections.abc import Callable, Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9c4e2f1a6b73"
down_revision: str | Sequence[str] | None = "7d61c8a9452e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "oltp"
_TABLE = "pipeline_runs"


def _expected_columns() -> tuple[tuple[str, Callable[[], sa.Column]], ...]:
    return (
        (
            "commit_author",
            lambda: sa.Column(
                "commit_author",
                sa.String(length=255),
                nullable=True,
            ),
        ),
        (
            "commit_message",
            lambda: sa.Column(
                "commit_message",
                sa.Text(),
                nullable=True,
            ),
        ),
        (
            "commit_timestamp",
            lambda: sa.Column(
                "commit_timestamp",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        ),
        (
            "pull_request_number",
            lambda: sa.Column(
                "pull_request_number",
                sa.Integer(),
                nullable=True,
            ),
        ),
        (
            "runtime_outputs",
            lambda: sa.Column(
                "runtime_outputs",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'::json"),
            ),
        ),
        (
            "started_at",
            lambda: sa.Column(
                "started_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        ),
        (
            "finished_at",
            lambda: sa.Column(
                "finished_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        ),
    )


def _existing_columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {
        column["name"]
        for column in inspector.get_columns(_TABLE, schema=_SCHEMA)
    }


def upgrade() -> None:
    existing = _existing_columns()

    for name, column_factory in _expected_columns():
        if name not in existing:
            op.add_column(
                _TABLE,
                column_factory(),
                schema=_SCHEMA,
            )
            existing.add(name)


def downgrade() -> None:
    existing = _existing_columns()

    for name, _column_factory in reversed(_expected_columns()):
        if name in existing:
            op.drop_column(
                _TABLE,
                name,
                schema=_SCHEMA,
            )
            existing.remove(name)
