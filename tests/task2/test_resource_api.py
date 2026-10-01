from uuid import uuid4


def assert_page(body: dict, *, offset: int, limit: int, total: int) -> None:
    assert set(body) == {"items", "offset", "limit", "total"}
    assert body["offset"] == offset
    assert body["limit"] == limit
    assert body["total"] == total


def test_project_create_list_detail_and_pagination(harness) -> None:
    first = harness.client.post(
        "/api/v1/projects", json={"name": "Alpha", "description": "First"}
    )
    second = harness.client.post(
        "/api/v1/projects", json={"name": "Beta", "description": "Second"}
    )
    assert first.status_code == second.status_code == 201

    page = harness.client.get("/api/v1/projects?offset=1&limit=1")
    assert page.status_code == 200
    assert_page(page.json(), offset=1, limit=1, total=2)
    assert page.json()["items"][0]["name"] == "Beta"

    detail = harness.client.get(f"/api/v1/projects/{first.json()['id']}")
    assert detail.status_code == 200
    assert detail.json()["description"] == "First"


def test_project_validation_not_found_and_conflict(harness) -> None:
    invalid = harness.client.post("/api/v1/projects", json={"name": "   "})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"

    missing = harness.client.get(f"/api/v1/projects/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    assert (
        harness.client.post("/api/v1/projects", json={"name": "Duplicate"}).status_code
        == 201
    )
    duplicate = harness.client.post("/api/v1/projects", json={"name": "duplicate"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CONFLICT"


def test_repository_create_list_detail_conflict_and_missing(harness) -> None:
    project = harness.client.post(
        "/api/v1/projects", json={"name": "Repo owner"}
    ).json()
    path = f"/api/v1/projects/{project['id']}/repositories"
    payload = {
        "provider": "generic-scm",
        "external_id": "external-7",
        "full_name": "team/cosmos",
        "default_branch": "trunk",
        "repository_url": "https://example.invalid/team/cosmos",
    }
    created = harness.client.post(path, json=payload)
    assert created.status_code == 201
    repository_id = created.json()["id"]

    page = harness.client.get(f"{path}?offset=0&limit=1")
    assert_page(page.json(), offset=0, limit=1, total=1)
    assert page.json()["items"][0]["full_name"] == "team/cosmos"
    assert (
        harness.client.get(f"/api/v1/repositories/{repository_id}").json()[
            "default_branch"
        ]
        == "trunk"
    )

    duplicate = harness.client.post(path, json={**payload, "provider": "GENERIC-SCM"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CONFLICT"
    assert (
        harness.client.post(
            f"/api/v1/projects/{uuid4()}/repositories", json=payload
        ).status_code
        == 404
    )
    assert harness.client.get(f"/api/v1/repositories/{uuid4()}").status_code == 404


def test_pipeline_create_list_detail_and_missing_parents(harness) -> None:
    seeded = harness.seed_pipeline(suffix="resources")
    page = harness.client.get(
        f"/api/v1/repositories/{seeded.repository_id}/pipelines?offset=0&limit=1"
    )
    assert page.status_code == 200
    assert_page(page.json(), offset=0, limit=1, total=1)
    assert page.json()["items"][0]["name"] == "Pipeline resources"

    detail = harness.client.get(f"/api/v1/pipelines/{seeded.pipeline_id}")
    assert detail.status_code == 200
    assert detail.json()["repository_id"] == str(seeded.repository_id)
    assert detail.json()["current_config_version_id"] == str(seeded.config_version_id)

    missing_parent = harness.client.post(
        f"/api/v1/repositories/{uuid4()}/pipelines", json={"name": "No parent"}
    )
    assert missing_parent.status_code == 404
    assert harness.client.get(f"/api/v1/pipelines/{uuid4()}").status_code == 404


def test_pagination_validation_is_consistent(harness) -> None:
    for path in (
        "/api/v1/projects?offset=-1&limit=25",
        "/api/v1/projects?offset=0&limit=0",
        "/api/v1/projects?offset=0&limit=101",
    ):
        response = harness.client.get(path)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
