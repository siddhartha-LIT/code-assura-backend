import json
import re
from pathlib import Path

from app.services.execution.results import CommandExecutionResult

_MYPY_DIAGNOSTIC = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<column>\d+))?: "
    r"(?P<severity>error|warning|note): (?P<message>.*?)"
    r"(?:  \[(?P<code>[^\]]+)\])?$"
)


def write_diagnostic_report(
    step_definition_id: str,
    result: CommandExecutionResult,
    workspace: Path,
) -> None:
    if step_definition_id == "npm_audit":
        try:
            parsed = json.loads(result.stdout)
        except json.JSONDecodeError:
            return
        report = workspace / ".sdlc" / "npm-audit.json"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
        return
    if step_definition_id != "mypy":
        return
    diagnostics = []
    for line in (result.stdout + "\n" + result.stderr).splitlines():
        match = _MYPY_DIAGNOSTIC.match(line)
        if match is None or match.group("severity") != "error":
            continue
        diagnostics.append(
            {
                "file": match.group("file"),
                "line": int(match.group("line")),
                "column": (
                    int(match.group("column")) if match.group("column") else None
                ),
                "code": match.group("code"),
                "message": match.group("message"),
            }
        )
    if not diagnostics:
        return
    report = workspace / ".sdlc" / "mypy.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
