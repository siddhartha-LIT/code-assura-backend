import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import config
from app.core.container import ApplicationContainer, build_development_container
from app.db import schema
from app.main import create_app


def test_health_endpoint() -> None:
    with TestClient(create_app(build_development_container())) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "service": "devsecops-backend"}

        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json() == {
            "status": "ready",
            "service": "devsecops-backend",
            "database_schema": "not-required",
        }


def test_database_backed_app_fails_startup_on_schema_mismatch_and_closes_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Resource:
        closed = False

        def close(self) -> None:
            self.closed = True

    resource = Resource()
    container = ApplicationContainer(resources=(resource,))
    monkeypatch.setattr(config.settings, "use_database", True)
    monkeypatch.setattr(main, "build_production_container", lambda: container)

    def reject_schema(_engine) -> None:
        raise RuntimeError("incompatible test schema")

    monkeypatch.setattr(schema, "require_compatible_schema", reject_schema)

    with pytest.raises(RuntimeError, match="incompatible test schema"):
        with TestClient(main.create_app()):
            pass

    assert resource.closed
