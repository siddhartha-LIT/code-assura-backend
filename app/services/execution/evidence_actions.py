"""Reusable, platform-owned software-supply-chain evidence actions."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.domain.pipelines.definitions import ContainerCommand
from app.services.execution.actions import _command
from app.services.execution.results import CommandExecutionResult


def _result(started_at, message, *, exit_code=0, skipped=False):
    return CommandExecutionResult(
        message if exit_code == 0 else "",
        message if exit_code != 0 else "",
        exit_code,
        started_at,
        datetime.now(UTC),
        skipped=skipped,
    )


def _write(workspace: Path, name: str, payload: dict[str, Any]) -> Path:
    target = workspace / ".sdlc" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return target


def _csv(value: object) -> set[str]:
    return {
        item.strip().casefold() for item in str(value or "").split(",") if item.strip()
    }


class SupplyChainEvidenceAction:
    """Produces bounded evidence without inventing unavailable trust results."""

    def __init__(self, executor, *, cosign_enabled: bool = False) -> None:
        self._executor = executor
        self._cosign_enabled = cosign_enabled

    async def execute(self, action, run, workspace: Path, on_output=None):
        started = datetime.now(UTC)
        inputs = action.input_values()
        operation = str(inputs.get("operation", ""))
        handlers = {
            "architecture": self._architecture,
            "iac": self._iac,
            "sbom": self._sbom,
            "licenses": self._licenses,
            "provenance": self._provenance,
            "sign": self._sign,
        }
        handler = handlers.get(operation)
        if handler is None:
            return _result(
                started, f"unsupported evidence operation: {operation}\n", exit_code=1
            )
        return await handler(inputs, run, workspace, started, on_output)

    async def _architecture(self, inputs, run, workspace, started, _on_output):
        technology = ":".join(
            str(inputs.get(key, "")).strip()
            for key in ("language", "framework", "runtime_version")
        )
        approved = _csv(inputs.get("approved_technologies"))
        status = (
            "UNAVAILABLE"
            if not approved
            else ("PASS" if technology.casefold() in approved else "REVIEW")
        )
        payload = self._base(run, status)
        payload.update(
            {
                "technology": technology,
                "approved_technologies": sorted(approved),
                "reason": "policy_not_configured" if not approved else "evaluated",
            }
        )
        _write(workspace, "architecture-compliance.json", payload)
        return _result(
            started,
            f"Architecture evidence: {status}\n",
            exit_code=0 if status == "PASS" or status == "UNAVAILABLE" else 1,
            skipped=status == "UNAVAILABLE",
        )

    async def _iac(self, inputs, run, workspace, started, on_output):
        enabled = inputs.get("enabled") is True
        report = "trivy-iac.json"
        files = self._iac_files(workspace)
        if not enabled or not files:
            payload = self._base(
                run, "UNAVAILABLE" if not enabled else "NOT_APPLICABLE"
            )
            payload.update(
                {
                    "reason": "disabled" if not enabled else "no_supported_iac",
                    "files": files,
                }
            )
            _write(workspace, report, payload)
            return _result(started, f"IaC scan: {payload['status']}\n", skipped=True)
        command = ContainerCommand(
            image="aquasec/trivy:0.58.2",
            argv=(
                "config",
                "--exit-code",
                "0",
                "--severity",
                "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
                "--format",
                "json",
                "--output",
                "/workspace/.sdlc/trivy-iac.json",
                "/workspace",
            ),
            timeout_seconds=900,
        )
        execute_for_run = getattr(self._executor, "execute_for_run", None)
        if execute_for_run is not None:
            result = await execute_for_run(
                command, run, workspace, on_output, "trivy-iac"
            )
        else:
            result = await self._executor.execute(
                command, workspace, on_output, "trivy-iac"
            )
        if result.succeeded and self._iac_has_high_or_critical(
            workspace / ".sdlc" / report
        ):
            return replace(result, exit_code=1)
        return result

    async def _sbom(self, _inputs, run, workspace, started, _on_output):
        source = workspace / ".sdlc" / "trivy-image-sbom.cdx.json"
        digest = run.output_values().get("image_digest", "")
        if not source.is_file() or not re.fullmatch(r".+@sha256:[0-9a-f]{64}", digest):
            payload = self._base(run, "UNAVAILABLE")
            payload["reason"] = "sbom_or_immutable_digest_missing"
            _write(workspace, "sbom-binding.json", payload)
            return _result(started, "SBOM binding unavailable\n", exit_code=1)
        content = source.read_bytes()
        payload = self._base(run, "AVAILABLE")
        payload.update(
            {
                "image_digest": digest,
                "sbom_sha256": hashlib.sha256(content).hexdigest(),
                "format": "CycloneDX",
                "artifact": ".sdlc/trivy-image-sbom.cdx.json",
            }
        )
        _write(workspace, "sbom-binding.json", payload)
        return _result(started, "CycloneDX SBOM bound to immutable image digest\n")

    async def _licenses(self, inputs, run, workspace, started, _on_output):
        source = workspace / ".sdlc" / "trivy-image-sbom.cdx.json"
        if not source.is_file():
            payload = self._base(run, "UNAVAILABLE")
            payload.update({"reason": "sbom_missing", "dependencies": []})
            _write(workspace, "license-compliance.json", payload)
            return _result(
                started, "License evidence unavailable: SBOM missing\n", exit_code=1
            )
        try:
            sbom = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            payload = self._base(run, "UNAVAILABLE")
            payload.update({"reason": "sbom_invalid", "dependencies": []})
            _write(workspace, "license-compliance.json", payload)
            return _result(
                started, "License evidence unavailable: invalid SBOM\n", exit_code=1
            )
        allow = _csv(inputs.get("allow"))
        deny = _csv(inputs.get("deny"))
        review = _csv(inputs.get("review"))
        dependencies = []
        denied = unknown = review_required = 0
        for component in sbom.get("components", []):
            if not isinstance(component, dict):
                continue
            licenses = self._licenses_for(component)
            normalized = {item.casefold() for item in licenses}
            if not licenses:
                decision = "UNKNOWN"
                unknown += 1
            elif normalized & deny:
                decision = "DENY"
                denied += 1
            elif normalized & review or (allow and not normalized <= allow):
                decision = "REVIEW"
                review_required += 1
            else:
                decision = "ALLOW"
            dependencies.append(
                {
                    "name": str(component.get("name", "unknown"))[:512],
                    "version": str(component.get("version", ""))[:255],
                    "purl": str(component.get("purl", ""))[:2048],
                    "licenses": sorted(licenses),
                    "decision": decision,
                }
            )
        status = (
            "FAIL" if denied else "REVIEW" if unknown or review_required else "PASS"
        )
        payload = self._base(run, status)
        payload.update(
            {
                "image_digest": run.output_values().get("image_digest", ""),
                "rules": {
                    "allow": sorted(allow),
                    "deny": sorted(deny),
                    "review": sorted(review),
                },
                "summary": {
                    "denied": denied,
                    "unknown": unknown,
                    "review": review_required,
                },
                "dependencies": dependencies,
            }
        )
        _write(workspace, "license-compliance.json", payload)
        return _result(
            started,
            f"License compliance: {status}\n",
            exit_code=0 if status == "PASS" else 1,
        )

    async def _provenance(self, _inputs, run, workspace, started, _on_output):
        digest = run.output_values().get("image_digest", "")
        match = re.search(r"@sha256:([0-9a-f]{64})$", digest)
        if match is None or not run.source_commit:
            payload = self._base(run, "UNAVAILABLE")
            payload["reason"] = "immutable_subject_or_source_missing"
            _write(workspace, "provenance.json", payload)
            return _result(started, "Provenance unavailable\n", exit_code=1)
        payload = {
            "_type": "https://in-toto.io/Statement/v1",
            "subject": [
                {"name": digest.rsplit("@", 1)[0], "digest": {"sha256": match.group(1)}}
            ],
            "predicateType": "https://slsa.dev/provenance/v1",
            "predicate": {
                "buildDefinition": {
                    "buildType": "https://orvion.ai/build/platform-pipeline/v1",
                    "externalParameters": {"sourceCommit": run.source_commit},
                },
                "runDetails": {
                    "builder": {"id": "https://orvion.ai/runner"},
                    "metadata": {"invocationId": str(run.id)},
                },
            },
            "orvion": self._base(run, "AVAILABLE"),
        }
        _write(workspace, "provenance.json", payload)
        return _result(started, "Unsigned provenance statement generated\n")

    async def _sign(self, inputs, run, workspace, started, on_output):
        digest = run.output_values().get("image_digest", "")
        enabled = self._cosign_enabled and inputs.get("enabled") is True
        issuer = str(inputs.get("certificate_oidc_issuer", "")).strip()
        identity = str(inputs.get("certificate_identity", "")).strip()
        executable = shutil.which("cosign")
        if not enabled or not issuer or not identity or not executable:
            payload = self._base(run, "UNAVAILABLE")
            payload["reason"] = (
                "cosign_trust_not_configured"
                if not enabled or not issuer or not identity
                else "cosign_unavailable"
            )
            _write(workspace, "signing.json", payload)
            return _result(started, "Cosign signing unavailable\n", skipped=True)
        signed = await _command(
            (executable, "sign", "--yes", digest),
            on_output=on_output,
            timeout_seconds=300,
            cwd=workspace,
        )
        if not signed.succeeded:
            _write(
                workspace,
                "signing.json",
                {**self._base(run, "FAILED"), "reason": "sign_failed"},
            )
            return signed
        verified = await _command(
            (
                executable,
                "verify",
                "--certificate-oidc-issuer",
                issuer,
                "--certificate-identity",
                identity,
                digest,
            ),
            on_output=on_output,
            timeout_seconds=300,
            cwd=workspace,
        )
        status = "VERIFIED" if verified.succeeded else "FAILED"
        _write(
            workspace,
            "signing.json",
            {
                **self._base(run, status),
                "image_digest": digest,
                "issuer": issuer,
                "identity": identity,
            },
        )
        return verified

    @staticmethod
    def _base(run, status: str) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": str(run.id),
            "pipeline_id": str(run.pipeline_id),
            "component_id": SupplyChainEvidenceAction._component_id(run),
            "commit": run.source_commit,
            "observed_at": datetime.now(UTC).isoformat(),
        }

    @staticmethod
    def _component_id(run) -> str | None:
        for stage in run.resolved_definition.stages:
            for step in stage.steps:
                operation = step.operation
                if getattr(operation, "reference", "") == "container.build@1":
                    value = operation.input_values().get("component_id")
                    return str(value) if value else None
        return None

    @staticmethod
    def _licenses_for(component: dict[str, Any]) -> set[str]:
        result = set()
        for item in component.get("licenses") or []:
            if not isinstance(item, dict):
                continue
            value = (
                item.get("license") if isinstance(item.get("license"), dict) else item
            )
            text = (
                value.get("id") or value.get("name")
                if isinstance(value, dict)
                else None
            )
            if text:
                result.add(str(text)[:255])
        return result

    @staticmethod
    def _iac_files(workspace: Path) -> list[str]:
        result = []
        for path in workspace.rglob("*"):
            if not path.is_file() or any(
                part in {".git", ".sdlc", "node_modules", ".venv", "venv"}
                for part in path.parts
            ):
                continue
            name = path.name.casefold()
            if path.suffix.casefold() in {".tf", ".bicep"} or name in {
                "azuredeploy.json",
                "template.json",
            }:
                result.append(path.relative_to(workspace).as_posix())
            if len(result) >= 1000:
                break
        return sorted(result)

    @staticmethod
    def _iac_has_high_or_critical(report_path: Path) -> bool:
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return False
        for result in report.get("Results") or []:
            if not isinstance(result, dict):
                continue
            for finding in result.get("Misconfigurations") or []:
                severity = (
                    str(finding.get("Severity", "")).upper()
                    if isinstance(finding, dict)
                    else ""
                )
                if severity in {"HIGH", "CRITICAL"}:
                    return True
        return False
