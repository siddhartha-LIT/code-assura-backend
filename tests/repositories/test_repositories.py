from uuid import uuid4

from app.core.exceptions import GitProviderUnavailableError


def connect(harness, pipeline_id, credential_id, url, provider="github"):
    return harness.client.post(
        f"/api/v1/pipelines/{pipeline_id}/repositories",
        json={
            "provider": provider,
            "credential_id": credential_id,
            "repository_url": url,
        },
    )


def test_repository_is_validated_with_decrypted_credential(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)

    response = connect(
        harness, pipeline_id, credential["id"], "https://github.com/lohiya/api"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["full_name"] == "lohiya/api"
    assert body["default_branch"] == "main"
    assert body["credential_id"] == credential["id"]
    # The provider received the real (decrypted) secrets.
    assert harness.provider.calls[-1][2:] == ("octocat", "test-pat-do-not-return")

    detail = harness.client.get(f"/api/v1/repositories/{body['id']}")
    assert detail.status_code == 200
    assert detail.json() == body


def test_duplicate_repository_connection_conflicts(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    url = "https://github.com/lohiya/api"
    assert connect(harness, pipeline_id, credential["id"], url).status_code == 201

    duplicate = connect(harness, pipeline_id, credential["id"], url)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CONFLICT"


def test_credential_must_belong_to_pipeline_and_match_provider(harness) -> None:
    owner = harness.new_pipeline()
    other = harness.new_pipeline()
    credential = harness.create_credential(owner)
    url = "https://github.com/lohiya/api"

    foreign = connect(harness, other, credential["id"], url)
    assert foreign.status_code == 404

    mismatch = connect(
        harness, owner, credential["id"], "https://bitbucket.org/a/b", "bitbucket"
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "DOMAIN_VALIDATION_ERROR"
    assert harness.provider.calls == []


def test_provider_rejection_and_outage_are_mapped(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    url = "https://github.com/lohiya/api"

    harness.provider.error = ValueError("Credentials are invalid")
    rejected = connect(harness, pipeline_id, credential["id"], url)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["message"] == "Credentials are invalid"

    harness.provider.error = GitProviderUnavailableError("GitHub is down")
    outage = connect(harness, pipeline_id, credential["id"], url)
    assert outage.status_code == 503
    assert outage.json()["error"]["code"] == "GIT_PROVIDER_UNAVAILABLE"


def test_repository_listing_pagination_and_missing(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    for name in ("one", "two", "three"):
        connect(harness, pipeline_id, credential["id"], f"https://github.com/o/{name}")

    page = harness.client.get(
        f"/api/v1/pipelines/{pipeline_id}/repositories?offset=1&limit=1"
    )
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert [item["full_name"] for item in page.json()["items"]] == ["o/two"]

    assert harness.client.get(f"/api/v1/repositories/{uuid4()}").status_code == 404
    assert (
        harness.client.get(f"/api/v1/pipelines/{uuid4()}/repositories").status_code
        == 404
    )


def test_health(harness) -> None:
    assert harness.client.get("/health").json() == {
        "status": "ok",
        "service": "devsecops-backend",
    }
