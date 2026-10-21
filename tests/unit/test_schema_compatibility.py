from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from app.db import schema


def _engine_with_revisions(*revisions: str) -> Mock:
    table_result = Mock()
    table_result.scalar_one_or_none.return_value = "oltp.alembic_version"
    revision_result = Mock()
    revision_result.scalars.return_value = revisions
    connection = Mock()
    connection.execute.side_effect = [table_result, revision_result]
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    return engine


def test_expected_schema_revision_is_the_alembic_head() -> None:
    assert schema.expected_schema_revisions() == ("c5a91e7d4f20",)


def test_schema_compatibility_accepts_only_the_expected_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schema, "expected_schema_revisions", lambda: ("head",))

    assert schema.schema_compatibility(_engine_with_revisions("head")).compatible
    assert not schema.schema_compatibility(
        _engine_with_revisions("previous")
    ).compatible


def test_schema_guard_fails_closed_on_an_outdated_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schema, "expected_schema_revisions", lambda: ("head",))

    with pytest.raises(RuntimeError, match="current=previous; expected=head"):
        schema.require_compatible_schema(_engine_with_revisions("previous"))
