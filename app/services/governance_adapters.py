"""Read-only adapters from native controls to bounded governance evidence."""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class GovernanceEvidence:
    values: dict[str, str | int | float | bool | None]
    references: tuple[str, ...]


def _value(source: Any, key: str, default=None):
    return (
        source.get(key, default)
        if isinstance(source, Mapping)
        else getattr(source, key, default)
    )


def _safe_reference(value: Any) -> str | None:
    if not value:
        return None
    text = str(value)
    reference_pattern = (
        r"[a-z][a-z0-9_-]{1,63}:"
        r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,959}"
    )
    if re.fullmatch(reference_pattern, text):
        return text
    return f"evidence:{hashlib.sha256(text.encode()).hexdigest()}"


class SecurityEvidenceAdapter:
    def collect(self, result: Any) -> GovernanceEvidence:
        return GovernanceEvidence(
            values={
                "security.status": _value(result, "status"),
                "security.critical_findings": _value(result, "critical_findings"),
                "security.high_findings": _value(result, "high_findings"),
            },
            references=tuple(
                filter(None, (_safe_reference(_value(result, "report_uri")),))
            ),
        )


class PipelineEvidenceAdapter:
    def collect(self, run: Any) -> GovernanceEvidence:
        run_id = _value(run, "id")
        return GovernanceEvidence(
            values={
                "pipeline.status": _value(run, "status"),
                "pipeline.trigger": _value(run, "trigger_type"),
            },
            references=(f"pipeline-run:{run_id}",) if run_id else (),
        )


class PerformanceEvidenceAdapter:
    def collect(self, execution: Any) -> GovernanceEvidence:
        execution_id = _value(execution, "id")
        return GovernanceEvidence(
            values={
                "performance.status": _value(execution, "status"),
                "performance.promotion_blocked": bool(
                    _value(execution, "promotion_blocked", False)
                ),
            },
            references=(f"performance-execution:{execution_id}",)
            if execution_id
            else (),
        )


class CDEvidenceAdapter:
    def collect(self, deployment: Any) -> GovernanceEvidence:
        deployment_id = _value(deployment, "id")
        return GovernanceEvidence(
            values={
                "cd.status": _value(deployment, "status"),
                "cd.environment": _value(deployment, "environment"),
                "cd.immutable_digest": _value(deployment, "image_digest"),
            },
            references=(f"deployment:{deployment_id}",) if deployment_id else (),
        )
