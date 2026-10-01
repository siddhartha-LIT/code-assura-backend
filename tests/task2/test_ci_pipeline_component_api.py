def create_ci_pipeline(client, suffix: str) -> str:
    project = client.post(
        "/api/v1/projects", json={"name": f"CI project {suffix}"}
    ).json()
    pipeline = client.post(
        f"/api/v1/projects/{project['id']}/pipelines",
        json={"name": "CI pipeline"},
    ).json()
    return pipeline["id"]


def test_ci_component_options_and_create(harness) -> None:
    options = harness.client.get("/api/v1/ci-pipeline/component/options")
    assert options.status_code == 200
    assert options.json() == {
        "components": ["backend", "frontend"],
        "languages": ["python", "react", "java"],
        "languages_by_component": {
            "backend": ["python", "java"],
            "frontend": ["react"],
        },
        "artifact_types": ["oci_container"],
        "frameworks_by_component": {
            "backend": {
                "python": ["FastAPI", "Django", "Flask"],
                "java": ["Spring Boot", "Quarkus"],
            },
            "frontend": {"react": ["Next.js", "Vite"]},
        },
        "databases": ["PostgreSQL", "MySQL", "MongoDB"],
        "migration_tools_by_language": {
            "python": ["Alembic"],
            "react": ["Prisma", "Drizzle"],
            "java": ["Flyway", "Liquibase"],
        },
    }

    pipeline_id = create_ci_pipeline(harness.client, "valid")
    response = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json={
            "pipeline_id": pipeline_id,
            "component": "backend",
            "language": "python",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "database": "PostgreSQL",
            "migration_tool": "Alembic",
        },
    )
    assert response.status_code == 201
    assert response.json()["pipeline_id"] == pipeline_id
    assert response.json()["component"] == "backend"
    assert response.json()["language"] == "python"
    assert response.json()["framework"] == "FastAPI"
    assert response.json()["artifact_type"] == "oci_container"
    assert response.json()["database"] == "PostgreSQL"
    assert response.json()["migration_tool"] == "Alembic"

    listed = harness.client.get(f"/api/v1/ci-pipeline/component/{pipeline_id}")
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_ci_component_rejects_mismatched_language_and_missing_pipeline(harness) -> None:
    pipeline_id = create_ci_pipeline(harness.client, "invalid")
    payload = {
        "pipeline_id": pipeline_id,
        "component": "frontend",
        "language": "java",
        "framework": "Spring Boot",
        "artifact_type": "oci_container",
        "database": "PostgreSQL",
        "migration_tool": "Flyway",
    }
    mismatch = harness.client.post("/api/v1/ci-pipeline/component/create", json=payload)
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "DOMAIN_VALIDATION_ERROR"

    missing_pipeline = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json={
            **payload,
            "pipeline_id": "00000000-0000-0000-0000-000000000000",
            "language": "react",
            "framework": "Vite",
            "migration_tool": "Prisma",
        },
    )
    assert missing_pipeline.status_code == 404
