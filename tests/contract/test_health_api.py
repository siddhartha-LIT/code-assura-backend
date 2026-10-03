from fastapi.testclient import TestClient

from app.core.container import build_development_container
from app.main import create_app


def test_health_endpoint() -> None:
    response = TestClient(create_app(build_development_container())).get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "devsecops-backend"}
