import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import (
    SessionRecord,
    digest_csrf_token,
    digest_session_token,
)
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.crud.memory import InMemoryPipelineRepository, InMemoryProjectRepository
from app.main import create_app
from app.services import PipelineService, ProjectService
from app.services.monitoring_logs import LokiLogQueryService, log_window


class SessionStore:
    def __init__(self, record):
        self.record = record

    async def get_by_token_digest(self, token_digest):
        return self.record if token_digest == self.record.token_digest else None


def authenticate(app, organization_id):
    token, csrf = f"session-{uuid4()}", f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    principal = AuthenticatedPrincipal(
        subject=str(uuid4()),
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({Role.DEVELOPER.value}),
    )
    app.state.auth_sessions = SessionStore(
        SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    return {"Cookie": f"{app.state.auth_cookie_name}={token}"}


def application(captured):
    organization_id = uuid4()
    project_repository = InMemoryProjectRepository()
    projects = ProjectService(project_repository)
    project = projects.create_for_organization(organization_id, "Logs")
    pipelines = PipelineService(InMemoryPipelineRepository(), project_repository)
    pipeline = pipelines.create(project.id, "API")
    now_ns = int(datetime.now(UTC).timestamp() * 1_000_000_000)

    def handler(request):
        captured.append(dict(request.url.params))
        line = json.dumps(
            {
                "message": "token=must-not-leak request complete",
                "trace_id": "a" * 32,
                "span_id": "b" * 16,
                "service": "orvion-worker",
            }
        )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [
                        {
                            "stream": {
                                "pipeline_id": str(pipeline.id),
                                "severity": "INFO",
                            },
                            "values": [[str(now_ns), line]],
                        }
                    ],
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    app = create_app(
        ApplicationContainer(
            projects=projects,
            pipelines=pipelines,
            monitoring_logs=LokiLogQueryService(client, "http://loki.test"),
            resources=(client,),
        )
    )
    return app, organization_id, project, pipeline


def test_log_api_is_authenticated_tenant_scoped_and_redacted(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    captured = []
    app, organization_id, project, pipeline = application(captured)
    path = f"/api/v1/monitoring/logs?project_id={project.id}&text=request"
    with TestClient(app) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=authenticate(app, uuid4())).status_code == 404
        response = client.get(path, headers=authenticate(app, organization_id))
    assert response.status_code == 200
    body = response.json()
    assert body["availability"]["state"] == "AVAILABLE"
    assert len(body["items"]) == 1
    assert "must-not-leak" not in body["items"][0]["message"]
    assert body["items"][0]["pipeline_id"] == str(pipeline.id)
    assert body["items"][0]["trace_id"] == "a" * 32
    queries = [item["query"] for item in captured]
    assert any(str(organization_id) in item for item in queries)
    assert any(str(project.id) in item for item in queries)
    assert any(str(pipeline.id) in item.replace("\\", "") for item in queries)


def test_log_window_and_filters_are_bounded(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    captured = []
    app, organization_id, project, _pipeline = application(captured)
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="7 days"):
        log_window(now - timedelta(days=8), now)
    with TestClient(app) as client:
        headers = authenticate(app, organization_id)
        invalid = client.get(
            f"/api/v1/monitoring/logs?project_id={project.id}&limit=101",
            headers=headers,
        )
        unsafe = client.get(
            f"/api/v1/monitoring/logs?project_id={project.id}&text=%00",
            headers=headers,
        )
    assert invalid.status_code == 422
    assert unsafe.status_code == 422
