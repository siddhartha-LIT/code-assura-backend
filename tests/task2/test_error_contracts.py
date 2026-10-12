from fastapi.testclient import TestClient

from app.domain.common.errors import (
    DomainValidationError,
    IllegalStateTransition,
)
from app.main import create_app


def assert_safe_error(response, status: int, code: str) -> None:
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    serialized = response.text.casefold()
    assert "traceback" not in serialized
    assert "site-packages" not in serialized


def test_domain_and_transition_errors_map_to_stable_http_contracts(harness) -> None:
    app = create_app(harness.container)

    @app.get("/_tests/domain-error")
    def domain_error() -> None:
        raise DomainValidationError("pipeline topology is invalid")

    @app.get("/_tests/transition-error")
    def transition_error() -> None:
        raise IllegalStateTransition("illegal execution transition")

    with TestClient(app) as client:
        assert_safe_error(
            client.get("/_tests/domain-error"), 422, "DOMAIN_VALIDATION_ERROR"
        )
        assert_safe_error(
            client.get("/_tests/transition-error"), 409, "ILLEGAL_STATE_TRANSITION"
        )


def test_validation_error_has_structured_details_and_no_internal_input(harness) -> None:
    response = harness.client.post(
        "/api/v1/projects",
        json={"name": "", "unexpected_secret": "must-not-be-echoed"},
    )
    assert_safe_error(response, 422, "VALIDATION_ERROR")
    error = response.json()["error"]
    assert error["message"] == "Request validation failed"
    assert error["details"]
    assert "must-not-be-echoed" not in response.text


def test_not_found_conflict_and_unsupported_envelopes_are_consistent(harness) -> None:
    assert_safe_error(harness.client.get("/api/v1/not-a-real-route"), 404, "NOT_FOUND")

    missing = harness.client.get(
        "/api/v1/projects/00000000-0000-0000-0000-000000000001"
    )
    assert_safe_error(missing, 404, "NOT_FOUND")

    harness.client.post("/api/v1/projects", json={"name": "Conflict project"})
    conflict = harness.client.post(
        "/api/v1/projects", json={"name": "conflict project"}
    )
    assert_safe_error(conflict, 409, "CONFLICT")

    seeded = harness.seed_pipeline(suffix="unsupported-envelope")
    unsupported = harness.client.post(
        f"/api/v1/pipelines/{seeded.pipeline_id}/config-versions",
        json={
            "definition_mode": "ADVANCED_DEVOPS_YAML",
            "configuration": {"document": "not parsed"},
        },
    )
    assert_safe_error(unsupported, 422, "UNSUPPORTED_OPERATION")
