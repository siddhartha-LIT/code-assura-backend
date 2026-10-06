from uuid import uuid4

from app.core.exceptions import GitProviderUnavailableError


def connect_repository(harness, pipeline_id, credential_id, provider="github"):
    provider_host = "bitbucket.org" if provider == "bitbucket" else "github.com"
    response = harness.client.post(
        f"/api/v1/pipelines/{pipeline_id}/repositories",
        json={
            "provider": provider,
            "credential_id": credential_id,
            "repository_url": f"https://{provider_host}/lohiya/api",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_trigger_options_match_supported_trigger_types(harness) -> None:
    response = harness.client.get("/api/v1/ci-pipeline/triggers/options")

    assert response.status_code == 200
    assert response.json() == {
        "trigger_types": ["push", "pull_request", "webhook", "manual", "schedule"],
        "content_types": [
            "application/json",
            "application/x-www-form-urlencoded",
        ],
    }

    github_options = harness.client.get(
        "/api/v1/ci-pipeline/triggers/options?provider=github"
    )
    assert github_options.json()["content_types"] == [
        "application/json",
        "application/x-www-form-urlencoded",
    ]

    bitbucket_options = harness.client.get(
        "/api/v1/ci-pipeline/triggers/options?provider=bitbucket"
    )
    assert bitbucket_options.json()["content_types"] == ["application/json"]


def test_list_branches_uses_the_validated_repository_credentials(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])

    response = harness.client.get(
        f"/api/v1/repositories/{repository['id']}/branches"
    )

    assert response.status_code == 200
    assert response.json() == ["main", "release/1.0"]
    assert harness.provider.branch_calls[-1][1:] == (
        "octocat",
        "test-pat-do-not-return",
    )


def test_branch_lookup_reports_missing_repository_and_provider_outage(harness) -> None:
    missing = harness.client.get(f"/api/v1/repositories/{uuid4()}/branches")
    assert missing.status_code == 404

    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])
    harness.provider.error = GitProviderUnavailableError("GitHub is down")

    outage = harness.client.get(
        f"/api/v1/repositories/{repository['id']}/branches"
    )
    assert outage.status_code == 503
    assert outage.json()["error"]["code"] == "GIT_PROVIDER_UNAVAILABLE"


def test_branch_lookup_explains_missing_provider_permissions(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])
    harness.provider.error = ValueError(
        "GitHub denied branch access. Grant Contents: Read"
    )

    response = harness.client.get(
        f"/api/v1/repositories/{repository['id']}/branches"
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "DOMAIN_VALIDATION_ERROR"
    assert "Contents: Read" in response.json()["error"]["message"]


def test_trigger_configurations_are_listed_without_returning_secret(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])
    secret = "local-webhook-secret"

    created = harness.client.post(
        "/api/v1/ci-pipeline/triggers/create",
        json={
            "pipeline_id": str(pipeline_id),
            "repository_id": repository["id"],
            "trigger_type": "webhook",
            "branch": "main",
            "webhook_name": "github-webhook",
            "webhook_url": "https://ci.example.com/api/webhooks/pipeline/123",
            "secret_token": secret,
            "content_type": "application/json",
            "enabled": True,
        },
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["trigger_type"] == "webhook"
    assert body["branch"] == "main"
    assert body["secret_configured"] is True
    assert body["validation"] == {
        "repository_access_validated": True,
        "branch_exists": True,
        "webhook_url_format_validated": True,
    }
    assert "secret_token" not in body
    assert secret not in created.text
    stored = harness.triggers.list_by_pipeline(pipeline_id, 0, 10)[0][0]
    assert harness.cipher.decrypt(stored.encrypted_secret_token) == secret

    listed = harness.client.get(f"/api/v1/ci-pipeline/triggers/{pipeline_id}")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [body["id"]]
    assert "secret_token" not in listed.json()[0]


def test_trigger_rejects_nonexistent_branch_without_saving(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])

    response = harness.client.post(
        "/api/v1/ci-pipeline/triggers/create",
        json={
            "pipeline_id": str(pipeline_id),
            "repository_id": repository["id"],
            "trigger_type": "push",
            "branch": "missing-branch",
        },
    )

    assert response.status_code == 422
    assert "does not exist" in response.json()["error"]["message"]
    assert str(harness.provider.branch_calls[-1][0].id) == repository["id"]
    assert harness.triggers.list_by_pipeline(pipeline_id, 0, 10) == ((), 0)


def test_trigger_rejects_invalid_webhook_url_without_saving(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])

    response = harness.client.post(
        "/api/v1/ci-pipeline/triggers/create",
        json={
            "pipeline_id": str(pipeline_id),
            "repository_id": repository["id"],
            "trigger_type": "webhook",
            "branch": "main",
            "webhook_name": "github-webhook",
            "webhook_url": "http://ci.example.com/hook",
        },
    )

    assert response.status_code == 422
    assert "HTTPS URL" in response.json()["error"]["message"]
    assert harness.triggers.list_by_pipeline(pipeline_id, 0, 10) == ((), 0)


def test_bitbucket_webhook_rejects_github_form_content_type(harness) -> None:
    pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id, provider="bitbucket")
    repository = connect_repository(
        harness, pipeline_id, credential["id"], provider="bitbucket"
    )

    response = harness.client.post(
        "/api/v1/ci-pipeline/triggers/create",
        json={
            "pipeline_id": str(pipeline_id),
            "repository_id": repository["id"],
            "trigger_type": "webhook",
            "branch": "main",
            "webhook_name": "bitbucket-webhook",
            "webhook_url": "https://ci.example.com/hook",
            "content_type": "application/x-www-form-urlencoded",
        },
    )

    assert response.status_code == 422
    assert "only supported for GitHub" in response.json()["error"]["message"]
    assert harness.triggers.list_by_pipeline(pipeline_id, 0, 10) == ((), 0)


def test_trigger_must_reference_repository_in_its_pipeline(harness) -> None:
    pipeline_id = harness.new_pipeline()
    other_pipeline_id = harness.new_pipeline()
    credential = harness.create_credential(pipeline_id)
    repository = connect_repository(harness, pipeline_id, credential["id"])

    response = harness.client.post(
        "/api/v1/ci-pipeline/triggers/create",
        json={
            "pipeline_id": str(other_pipeline_id),
            "repository_id": repository["id"],
            "trigger_type": "push",
            "branch": "main",
        },
    )

    assert response.status_code == 404