# Repository Integration Service

Standalone API for storing Git credentials and connecting repositories from GitHub or Bitbucket. The service has its own PostgreSQL schema/database and does not depend on the SDLC backend's pipeline tables. Callers use `scope_id` to partition their own projects or pipelines.

## Security

All API routes except `GET /health` require `Authorization: Bearer <SERVICE_API_KEY>`. PATs are always encrypted with Fernet before persistence. Usernames are encrypted when `username_is_secret` is true. Credential and repository responses never include the username or PAT. Keep `CREDENTIAL_ENCRYPTION_KEY` stable and back it up in a secret manager; changing or losing it makes stored credentials undecryptable. Do not commit `.env` or pass these keys in source code.

Generate keys locally:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Use the first output for `SERVICE_API_KEY` and the second for `CREDENTIAL_ENCRYPTION_KEY`. Copy `.env.example` to `.env`, set those values and `POSTGRES_PASSWORD`, then start the service:

```powershell
pip install -e ".[test]"
uvicorn repository_integration_service.main:app --app-dir src --reload --port 8090
```

For the bundled PostgreSQL deployment, run `docker compose up --build`. The container applies Alembic migrations before starting the API. Swagger is at `http://localhost:8090/docs`.

## Integration Flow

1. Create a credential. Save its returned `id`; the response does not contain secret material.
2. Link a repository using that credential reference and the provider repository URL. The service validates the provider, URL, token, and access before saving provider-derived repository metadata.
3. List credentials or connected repositories using the caller's `scope_id`.

Fetch the provider dropdown values with `GET /api/v1/options` using the same Bearer authorization header. It returns `{"providers": ["github", "bitbucket"]}`.

Create a credential:

```http
POST /api/v1/credentials
Authorization: Bearer <SERVICE_API_KEY>
Content-Type: application/json
```

```json
{
  "id": "github-ci-readonly",
  "scope_id": "d57018e4-5588-4a16-96c1-4c6a67042350",
  "provider": "github",
  "username": "octocat",
  "pat_token": "<PAT>",
  "username_is_secret": true,
  "description": "CI read access"
}
```

The caller supplies the credential `id` as a non-empty string up to 255 characters (for example, `github-ci-readonly`), and the service returns that same ID as the reference key. IDs must be unique. The response contains `id`, `scope_id`, provider, `username_is_secret`, description, and `created_at` only. Use this value as `credential_id` when linking the repository.

Connect the repository:

```http
POST /api/v1/repositories
Authorization: Bearer <SERVICE_API_KEY>
Content-Type: application/json
```

```json
{
  "scope_id": "d57018e4-5588-4a16-96c1-4c6a67042350",
  "provider": "github",
  "credential_id": "<credential id returned above>",
  "repository_url": "https://github.com/octocat/Hello-World"
}
```

Bitbucket uses `"provider": "bitbucket"`, a Bitbucket HTTPS repository URL, the account username, and a Bitbucket app password/API token accepted by its API. The service only calls the fixed official provider API hosts, disables redirects, and rejects non-HTTPS or non-provider URLs.

`POST /api/v1/scopes/{scope_id}/credentials` and `GET /api/v1/scopes/{scope_id}/repositories` return metadata paginated with `offset` and `limit`. Invalid credentials/repository access return `422`; unavailable providers return `503`; missing/out-of-scope credential references return `404`; duplicate repository links return `409`.

## Configuration

- `REPOSITORY_DATABASE_URL`: PostgreSQL URL for deployment. A local SQLite file is the development default.
- `SERVICE_API_KEY`: required service-to-service bearer token.
- `CREDENTIAL_ENCRYPTION_KEY`: required persistent Fernet key for creating credentials.
- `PROVIDER_TIMEOUT_SECONDS`: provider HTTP timeout, default 10 seconds.

For a multi-platform deployment, put this API behind TLS and a trusted gateway. The application-level bearer key is a shared service key, not per-tenant authorization; use the gateway to authenticate each consumer, authorize its allowed `scope_id` values, and apply rate limits.