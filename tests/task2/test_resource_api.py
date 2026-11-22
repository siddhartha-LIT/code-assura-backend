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


def test_pipeline_create_list_detail_and_missing_parents(harness) -> None:
    seeded = harness.seed_pipeline(suffix="resources")
    page = harness.client.get(
        f"/api/v1/projects/{seeded.project_id}/pipelines?offset=0&limit=1"
    )
    assert page.status_code == 200
    assert_page(page.json(), offset=0, limit=1, total=1)
    assert page.json()["items"][0]["name"] == "Pipeline resources"

    detail = harness.client.get(f"/api/v1/pipelines/{seeded.pipeline_id}")
    assert detail.status_code == 200
    assert detail.json()["project_id"] == str(seeded.project_id)
    assert detail.json()["current_config_version_id"] == str(seeded.config_version_id)

    missing_parent = harness.client.post(
        f"/api/v1/projects/{uuid4()}/pipelines", json={"name": "No parent"}
    )
    assert missing_parent.status_code == 404
    assert harness.client.get(f"/api/v1/pipelines/{uuid4()}").status_code == 404


def test_pipeline_delete_hides_pipeline_and_preserves_project(harness) -> None:
    seeded = harness.seed_pipeline(suffix="delete")

    deleted = harness.client.delete(f"/api/v1/pipelines/{seeded.pipeline_id}")
    assert deleted.status_code == 204
    pipeline_response = harness.client.get(
        f"/api/v1/pipelines/{seeded.pipeline_id}"
    )
    assert pipeline_response.status_code == 404

    page = harness.client.get(
        f"/api/v1/projects/{seeded.project_id}/pipelines?offset=0&limit=25"
    )
    assert page.status_code == 200
    assert page.json()["total"] == 0
    project_response = harness.client.get(f"/api/v1/projects/{seeded.project_id}")
    assert project_response.status_code == 200


def test_pipeline_retention_policy_is_validated_and_persisted(harness) -> None:
    seeded = harness.seed_pipeline(suffix="retention")
    path = f"/api/v1/pipelines/{seeded.pipeline_id}/retention-policy"

    updated = harness.client.put(
        path,
        json={
            "enabled": True,
            "keep_days": 60,
            "keep_last_runs": 25,
            "log_retention_days": 30,
            "artifact_retention_days": 14,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["retention_policy"] == {
        "enabled": True,
        "keep_days": 60,
        "keep_last_runs": 25,
        "log_retention_days": 30,
        "artifact_retention_days": 14,
        "preserve_release_evidence": True,
    }
    detail = harness.client.get(f"/api/v1/pipelines/{seeded.pipeline_id}")
    assert detail.json()["retention_policy"] == updated.json()["retention_policy"]

    invalid = harness.client.put(
        path,
        json={
            "enabled": True,
            "keep_days": 10,
            "keep_last_runs": 25,
            "log_retention_days": 30,
            "artifact_retention_days": 5,
        },
    )
    assert invalid.status_code == 422


def test_pagination_validation_is_consistent(harness) -> None:
    for path in (
        "/api/v1/projects?offset=-1&limit=25",
        "/api/v1/projects?offset=0&limit=0",
        "/api/v1/projects?offset=0&limit=101",
    ):
        response = harness.client.get(path)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
