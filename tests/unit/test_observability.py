import json
import logging

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.observability import (
    CORRELATION_ID,
    AccessLogRedactionFilter,
    CorrelatedJsonFormatter,
    install_access_log_redaction,
    start_worker_metrics_server,
)
from app.main import create_app


def enable_metrics(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    monkeypatch.setattr(settings, "observability_enabled", True)
    monkeypatch.setattr(settings, "metrics_bearer_token", SecretStr("test-token"))
    monkeypatch.setattr(settings, "metrics_bearer_token_file", None)
    monkeypatch.setattr(settings, "otel_enabled", False)
    monkeypatch.setattr(settings, "structured_logging_enabled", False)


def test_fastapi_metrics_are_internal_authenticated_and_bounded(monkeypatch):
    enable_metrics(monkeypatch)
    app = create_app(ApplicationContainer())
    with TestClient(app) as client:
        response = client.get("/health", headers={"X-Request-ID": "request-123"})
        assert response.status_code == 200
        assert response.headers["X-Request-ID"] == "request-123"
        assert client.get("/internal/metrics").status_code == 401
        metrics = client.get(
            "/internal/metrics",
            headers={"Authorization": "Bearer test-token"},
        )
        assert metrics.status_code == 200
        assert "orvion_http_requests_total" in metrics.text
        assert 'route="/health"' in metrics.text
        assert "organization_id" not in metrics.text
        assert "project_id" not in metrics.text


def test_structured_logging_redacts_secrets_and_adds_correlation(monkeypatch):
    monkeypatch.setattr(settings, "otel_service_name", "orvion-api")
    monkeypatch.setattr(settings, "deployment_environment", "test")
    token = CORRELATION_ID.set("correlation-1")
    try:
        record = logging.LogRecord(
            "orvion.test",
            logging.INFO,
            __file__,
            1,
            "Authorization=top-secret password: unsafe",
            (),
            None,
        )
        payload = json.loads(CorrelatedJsonFormatter().format(record))
    finally:
        CORRELATION_ID.reset(token)
    assert payload["correlation_id"] == "correlation-1"
    assert payload["request_id"] == "correlation-1"
    assert "top-secret" not in payload["message"]
    assert "unsafe" not in payload["message"]
    assert payload["service"] == "orvion-api"


def test_structured_identity_fields_are_bounded_and_redacted():
    record = logging.LogRecord(
        "codeassura.identity", logging.INFO, __file__, 1,
        "authentication event", (), None,
    )
    record.event_name = "auth.callback"
    record.reason_code = "OIDC_STATE_INVALID"
    record.outcome = "denied"
    record.resource_id = "token=unsafe"
    payload = json.loads(CorrelatedJsonFormatter().format(record))
    assert payload["event_name"] == "auth.callback"
    assert payload["reason_code"] == "OIDC_STATE_INVALID"
    assert payload["outcome"] == "denied"
    assert "unsafe" not in payload["resource_id"]


def test_access_log_filter_redacts_oauth_query_values():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1",
            "GET",
            "/auth/callback?code=secret-code&state=secret-state&safe=value",
            "1.1",
            303,
        ),
        None,
    )
    assert AccessLogRedactionFilter().filter(record)
    message = record.getMessage()
    assert "secret-code" not in message
    assert "secret-state" not in message
    assert "safe=value" in message


def test_access_log_redaction_is_installed_without_observability(monkeypatch):
    logger = logging.getLogger("uvicorn.access")
    original_filters = list(logger.filters)
    logger.filters.clear()
    try:
        install_access_log_redaction()
        install_access_log_redaction()
        assert (
            sum(isinstance(item, AccessLogRedactionFilter) for item in logger.filters)
            == 1
        )
    finally:
        logger.filters[:] = original_filters


def test_worker_metrics_server_requires_bearer_token(monkeypatch):
    enable_metrics(monkeypatch)
    monkeypatch.setattr(settings, "worker_metrics_host", "127.0.0.1")
    monkeypatch.setattr(settings, "worker_metrics_port", 0)
    server = start_worker_metrics_server()
    assert server is not None
    host, port = server.server_address
    try:
        assert httpx.get(f"http://{host}:{port}/internal/metrics").status_code == 401
        response = httpx.get(
            f"http://{host}:{port}/internal/metrics",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert "orvion_worker_heartbeat_ready" in response.text
    finally:
        server.shutdown()
        server.server_close()
