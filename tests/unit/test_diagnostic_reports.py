import json
from datetime import UTC, datetime

from app.services.execution.diagnostic_reports import write_diagnostic_report
from app.services.execution.results import CommandExecutionResult


def test_mypy_report_contains_individual_diagnostics(tmp_path) -> None:
    now = datetime.now(UTC)
    result = CommandExecutionResult(
        stdout=(
            "app/main.py:12:7: error: Invalid assignment  [assignment]\n"
            "app/api.py:20: error: Missing return statement  [return]\n"
            "Found 2 errors in 2 files\n"
        ),
        stderr="",
        exit_code=1,
        started_at=now,
        finished_at=now,
    )

    write_diagnostic_report("mypy", result, tmp_path)

    report = json.loads((tmp_path / ".sdlc" / "mypy.json").read_text())
    assert report == [
        {
            "file": "app/main.py",
            "line": 12,
            "column": 7,
            "code": "assignment",
            "message": "Invalid assignment",
        },
        {
            "file": "app/api.py",
            "line": 20,
            "column": None,
            "code": "return",
            "message": "Missing return statement",
        },
    ]
