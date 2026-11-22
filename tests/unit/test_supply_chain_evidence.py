import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

from app.domain.pipelines.definitions import BuiltInActionReference
from app.services.execution.evidence_actions import SupplyChainEvidenceAction


class _Executor:
    async def execute(self, *_args, **_kwargs):
        raise AssertionError("executor must not run for this test")


def _run(digest: str = ""):
    build = SimpleNamespace(
        operation=BuiltInActionReference(
            "container.build",
            "1",
            inputs=(("component_id", "component-1"),),
        )
    )
    return SimpleNamespace(
        id=uuid4(),
        pipeline_id=uuid4(),
        source_commit="a" * 40,
        resolved_definition=SimpleNamespace(
            stages=(SimpleNamespace(steps=(build,)),)
        ),
        output_values=lambda: {"image_digest": digest},
    )


def _action(operation: str, **inputs):
    return BuiltInActionReference(
        "supply-chain.evidence",
        "1",
        inputs=tuple(sorted({"operation": operation, **inputs}.items())),
    )


def test_existing_sbom_is_bound_to_exact_run_component_and_digest(tmp_path):
    digest = f"registry.example/app@sha256:{'b' * 64}"
    source = tmp_path / ".sdlc" / "trivy-image-sbom.cdx.json"
    source.parent.mkdir()
    source.write_text('{"bomFormat":"CycloneDX","components":[]}', encoding="utf-8")
    run = _run(digest)

    result = asyncio.run(
        SupplyChainEvidenceAction(_Executor()).execute(
            _action("sbom"), run, tmp_path
        )
    )

    assert result.succeeded
    binding = json.loads((tmp_path / ".sdlc" / "sbom-binding.json").read_text())
    assert binding["run_id"] == str(run.id)
    assert binding["component_id"] == "component-1"
    assert binding["image_digest"] == digest
    assert len(binding["sbom_sha256"]) == 64


def test_license_rules_deny_and_keep_unknown_separate(tmp_path):
    source = tmp_path / ".sdlc" / "trivy-image-sbom.cdx.json"
    source.parent.mkdir()
    source.write_text(
        json.dumps(
            {
                "components": [
                    {"name": "blocked", "licenses": [{"license": {"id": "GPL-3.0"}}]},
                    {"name": "unknown"},
                ]
            }
        ),
        encoding="utf-8",
    )

    result = asyncio.run(
        SupplyChainEvidenceAction(_Executor()).execute(
            _action("licenses", deny="GPL-3.0", allow="", review=""),
            _run(),
            tmp_path,
        )
    )

    assert not result.succeeded
    report = json.loads((tmp_path / ".sdlc" / "license-compliance.json").read_text())
    assert report["status"] == "FAIL"
    assert report["summary"] == {"denied": 1, "review": 0, "unknown": 1}


def test_unknown_license_requires_review_instead_of_passing(tmp_path):
    source = tmp_path / ".sdlc" / "trivy-image-sbom.cdx.json"
    source.parent.mkdir()
    source.write_text('{"components":[{"name":"unknown"}]}', encoding="utf-8")

    result = asyncio.run(
        SupplyChainEvidenceAction(_Executor()).execute(
            _action("licenses", deny="", allow="", review=""),
            _run(),
            tmp_path,
        )
    )

    assert not result.succeeded
    report = json.loads((tmp_path / ".sdlc" / "license-compliance.json").read_text())
    assert report["status"] == "REVIEW"


def test_unconfigured_cosign_and_iac_report_unavailable_without_execution(tmp_path):
    action = SupplyChainEvidenceAction(_Executor())
    signing = asyncio.run(
        action.execute(_action("sign", enabled=False), _run(), tmp_path)
    )
    iac = asyncio.run(
        action.execute(_action("iac", enabled=False), _run(), tmp_path)
    )

    assert signing.skipped and iac.skipped
    assert json.loads((tmp_path / ".sdlc" / "signing.json").read_text())[
        "status"
    ] == "UNAVAILABLE"
    assert json.loads((tmp_path / ".sdlc" / "trivy-iac.json").read_text())[
        "status"
    ] == "UNAVAILABLE"
