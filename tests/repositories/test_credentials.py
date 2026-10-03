from uuid import UUID, uuid4


def test_credential_is_created_listed_and_never_exposes_secrets(harness) -> None:
    pipeline_id = harness.new_pipeline()
    created = harness.create_credential(pipeline_id)

    generated_id = UUID(created["id"])
    assert created["credential_name"] == "github-ci-readonly"
    assert created["pipeline_id"] == str(pipeline_id)
    assert "pat_token" not in created
    assert "username" not in created

    listed = harness.client.get(
        f"/api/v1/pipelines/{pipeline_id}/repository-credentials"
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == str(generated_id)
    assert "pat_token" not in listed.json()["items"][0]


def test_secrets_are_encrypted_at_rest(harness) -> None:
    pipeline_id = harness.new_pipeline()
    created = harness.create_credential(pipeline_id)

    stored = harness.credentials.get(UUID(created["id"]))
    assert stored.encrypted_pat_token != "test-pat-do-not-return"
    assert stored.username_value != "octocat"

    plain = harness.create_credential(
        pipeline_id, credential_name="plain-user", username_is_secret=False
    )
    assert harness.credentials.get(UUID(plain["id"])).username_value == "octocat"


def test_credential_endpoints_require_existing_pipeline(harness) -> None:
    missing = uuid4()
    created = harness.client.post(
        f"/api/v1/pipelines/{missing}/repository-credentials",
        json={
            "credential_name": "x",
            "provider": "github",
            "username": "u",
            "pat_token": "p",
        },
    )
    assert created.status_code == 404
    assert created.json()["error"]["code"] == "NOT_FOUND"
    listed = harness.client.get(f"/api/v1/pipelines/{missing}/repository-credentials")
    assert listed.status_code == 404


def test_credential_request_validation(harness) -> None:
    pipeline_id = harness.new_pipeline()
    response = harness.client.post(
        f"/api/v1/pipelines/{pipeline_id}/repository-credentials",
        json={"credential_name": " ", "provider": "gitlab", "username": "u"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
