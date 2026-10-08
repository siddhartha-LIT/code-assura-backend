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
        "language_versions_by_language": {
            "python": ["3.14", "3.13", "3.12", "3.11"],
            "react": ["24", "22", "20"],
            "java": ["25", "21", "17"],
        },
        "default_language_versions": {"python": "3.13", "react": "24", "java": "21"},
        "default_dockerfile_directory": ".",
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
    assert response.json()["language_version"] == "3.13"
    assert response.json()["dockerfile_directory"] == "."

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


def component_payload(pipeline_id: str, **overrides) -> dict[str, str]:
    return {
        "pipeline_id": pipeline_id,
        "component": "backend",
        "language": "python",
        "framework": "FastAPI",
        "artifact_type": "oci_container",
        "database": "PostgreSQL",
        "migration_tool": "Alembic",
        **overrides,
    }


def test_ci_component_stores_explicit_language_version(harness) -> None:
    pipeline_id = create_ci_pipeline(harness.client, "explicit-version")
    response = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json=component_payload(pipeline_id, language_version="3.12"),
    )
    assert response.status_code == 201
    assert response.json()["language_version"] == "3.12"

    listed = harness.client.get(f"/api/v1/ci-pipeline/component/{pipeline_id}")
    assert [item["language_version"] for item in listed.json()] == ["3.12"]


def test_ci_component_defaults_language_version_per_language(harness) -> None:
    pipeline_id = create_ci_pipeline(harness.client, "default-version")
    java = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json=component_payload(
            pipeline_id,
            language="java",
            framework="Spring Boot",
            migration_tool="Flyway",
        ),
    )
    react = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json=component_payload(
            pipeline_id,
            component="frontend",
            language="react",
            framework="Vite",
            migration_tool="Prisma",
        ),
    )
    assert java.json()["language_version"] == "21"
    assert react.json()["language_version"] == "24"


def test_ci_component_rejects_unsupported_language_version(harness) -> None:
    pipeline_id = create_ci_pipeline(harness.client, "bad-version")
    # 21 is a supported Java version but not a Python one.
    for version in ("2.7", "21"):
        response = harness.client.post(
            "/api/v1/ci-pipeline/component/create",
            json=component_payload(pipeline_id, language_version=version),
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "DOMAIN_VALIDATION_ERROR"

    malformed = harness.client.post(
        "/api/v1/ci-pipeline/component/create",
        json=component_payload(pipeline_id, language_version="3.12; rm -rf /"),
    )
    assert malformed.status_code == 422
    listed = harness.client.get(f"/api/v1/ci-pipeline/component/{pipeline_id}")
    assert listed.json() == []


def test_ci_component_validates_and_persists_dockerfile_directory(harness) -> None:
    pipeline_id = create_ci_pipeline(harness.client, "dockerfile-directory")
    for directory in (".", "backend", "services/orders"):
        response = harness.client.post(
            "/api/v1/ci-pipeline/component/create",
            json=component_payload(pipeline_id, dockerfile_directory=directory),
        )
        assert response.status_code == 201, response.text
        assert response.json()["dockerfile_directory"] == directory

    for directory in ("../backend", "/opt/app", "C:\\backend"):
        response = harness.client.post(
            "/api/v1/ci-pipeline/component/create",
            json=component_payload(pipeline_id, dockerfile_directory=directory),
        )
        assert response.status_code == 422
