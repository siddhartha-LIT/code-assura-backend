"""add component dockerfile directory

Revision ID: 31fa8c29b6e1
Revises: 9c4e2f1a6b73
Create Date: 2026-10-08
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "31fa8c29b6e1"
down_revision: str | Sequence[str] | None = "9c4e2f1a6b73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "oltp"
_TABLE = "pipeline_components"
_COLUMN = "dockerfile_directory"


def _existing_column() -> dict | None:
    inspector = sa.inspect(op.get_bind())
    return next(
        (
            column
            for column in inspector.get_columns(_TABLE, schema=_SCHEMA)
            if column["name"] == _COLUMN
        ),
        None,
    )


def upgrade() -> None:
    existing = _existing_column()
    if existing is None:
        op.add_column(
            _TABLE,
            sa.Column(
                _COLUMN,
                sa.String(length=512),
                nullable=False,
                server_default=sa.text("'.'"),
            ),
            schema=_SCHEMA,
        )
        return

    # Repair a partially applied/drifted schema before enforcing NOT NULL.
    op.execute(
        sa.text(
            f"UPDATE {_SCHEMA}.{_TABLE} SET {_COLUMN} = :default "
            f"WHERE {_COLUMN} IS NULL"
        ).bindparams(default=".")
    )
    op.alter_column(
        _TABLE,
        _COLUMN,
        existing_type=existing["type"],
        type_=sa.String(length=512),
        nullable=False,
        server_default=sa.text("'.'"),
        schema=_SCHEMA,
    )


def downgrade() -> None:
    if _existing_column() is not None:
        op.drop_column(_TABLE, _COLUMN, schema=_SCHEMA)
