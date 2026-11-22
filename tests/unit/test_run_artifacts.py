from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.dependencies import get_authorized_run_artifacts
from app.core.container import ApplicationContainer
from app.crud.memory import InMemoryPipelineRunRepository
from app.domain.runs.status import ExecutionStatus
from app.main import create_app
from app.services.artifact_service import RunArtifactService


def _client(tmp_path, run):
    runs = InMemoryPipelineRunRepository()
    runs.add(run)
    service = RunArtifactService(runs, tmp_path)
    container = ApplicationContainer(run_artifacts=service)
    app = create_app(container)
    app.dependency_overrides[get_authorized_run_artifacts] = lambda: run
    return TestClient(app), service


def test_pip_audit_report_is_viewable_and_downloadable(tmp_path, run_factory) -> None:
    run = run_factory((("security", (), ("pip_audit",)),))
    report = tmp_path / str(run.id) / ".sdlc" / "pip-audit.json"
    report.parent.mkdir(parents=True)
    content = '{"dependencies":[{"name":"demo"}]}'
    report.write_text(content, encoding="utf-8")
    client, _ = _client(tmp_path, run)

    listed = client.get(f"/api/v1/runs/{run.id}/artifacts")
    assert listed.status_code == 200
    artifact = listed.json()["items"][0]
    assert artifact["step_definition_id"] == "pip_audit"
    assert artifact["relative_path"] == ".sdlc/pip-audit.json"

    viewed = client.get(f"/api/v1/runs/{run.id}/artifacts/{artifact['id']}/content")
    assert viewed.status_code == 200
    assert viewed.text == content

    downloaded = client.get(
        f"/api/v1/runs/{run.id}/artifacts/{artifact['id']}/download"
    )
    assert downloaded.status_code == 200
    assert downloaded.content == content.encode()
    assert "attachment" in downloaded.headers["content-disposition"]


def test_failed_gitleaks_report_is_still_discovered(tmp_path, run_factory) -> None:
    run = run_factory(
        (("security", (), ("gitleaks",)),),
        step_statuses={("security", "gitleaks"): ExecutionStatus.FAILED},
    )
    report = tmp_path / str(run.id) / ".sdlc" / "gitleaks.json"
    report.parent.mkdir(parents=True)
    report.write_text("[]", encoding="utf-8")
    client, _ = _client(tmp_path, run)

    listed = client.get(f"/api/v1/runs/{run.id}/artifacts").json()
    assert [item["name"] for item in listed["items"]] == ["gitleaks.json"]


def test_artifact_paths_cannot_traverse_workspace(tmp_path, run_factory) -> None:
    run = run_factory((("security", (), ("pip_audit",)),))
    client, service = _client(tmp_path, run)
    outside = tmp_path / "secret.json"
    outside.write_text("secret", encoding="utf-8")

    assert service._safe_report_path(run.id, "../secret.json") is None
    response = client.get(f"/api/v1/runs/{run.id}/artifacts/{uuid4()}/content")
    assert response.status_code == 404


def test_cyclonedx_and_supply_chain_reports_use_existing_artifact_service(
    tmp_path, run_factory
) -> None:
    run = run_factory(
        (
            ("trivy_image_vulnerability_scan", (), ("trivy_built_image",)),
            ("bind_sbom_evidence", (), ("bind_sbom",)),
        )
    )
    report_root = tmp_path / str(run.id) / ".sdlc"
    report_root.mkdir(parents=True)
    (report_root / "trivy-image-sbom.cdx.json").write_text(
        '{"bomFormat":"CycloneDX"}', encoding="utf-8"
    )
    (report_root / "sbom-binding.json").write_text(
        '{"status":"AVAILABLE"}', encoding="utf-8"
    )
    runs = InMemoryPipelineRunRepository()
    runs.add(run)

    artifacts = RunArtifactService(runs, tmp_path).list(run.id)

    assert {item.name for item in artifacts} == {
        "trivy-image-sbom.cdx.json",
        "sbom-binding.json",
    }


def test_react_coverage_summary_uses_existing_artifact_service(
    tmp_path, run_factory
) -> None:
    run = run_factory((("unit_tests_coverage", (), ("npm_test_coverage",)),))
    report = tmp_path / str(run.id) / "coverage" / "coverage-summary.json"
    report.parent.mkdir(parents=True)
    report.write_text('{"total":{"lines":{"pct":84.25}}}', encoding="utf-8")
    runs = InMemoryPipelineRunRepository()
    runs.add(run)

    artifacts = RunArtifactService(runs, tmp_path).list(run.id)

    assert len(artifacts) == 1
    assert artifacts[0].name == "coverage-summary.json"
    assert artifacts[0].step_definition_id == "npm_test_coverage"
