from uuid import UUID


def test_repository_credential_uses_caller_supplied_readable_id(harness) -> None:
    project = harness.client.post(
        "/api/v1/projects", json={"name": "Credential ID project"}
    ).json()
    pipeline = harness.client.post(
        f"/api/v1/projects/{project['id']}/pipelines",
        json={"name": "CI pipeline"},
    ).json()
    credential_name = "github-ci-readonly"
    payload = {
        "credential_name": credential_name,
        "provider": "github",
        "username": "octocat",
        "pat_token": "test-pat-do-not-return",
        "username_is_secret": True,
        "description": "CI read-only credential",
    }

    created = harness.client.post(
        f"/api/v1/pipelines/{pipeline['id']}/repository-credentials",
        json=payload,
    )
    assert created.status_code == 201
    generated_id = UUID(created.json()["id"])
    assert created.json()["credential_name"] == credential_name
    assert created.json()["pipeline_id"] == pipeline["id"]
    assert "pat_token" not in created.json()
    assert "username" not in created.json()

    listed = harness.client.get(
        f"/api/v1/pipelines/{pipeline['id']}/repository-credentials"
    )
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == str(generated_id)
    assert listed.json()["items"][0]["credential_name"] == credential_name

    second_credential = harness.client.post(
        f"/api/v1/pipelines/{pipeline['id']}/repository-credentials",
        json=payload,
    )
    assert second_credential.status_code == 201
    assert second_credential.json()["credential_name"] == credential_name
    assert second_credential.json()["id"] != str(generated_id)
