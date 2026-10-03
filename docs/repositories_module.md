# Repositories module (Git integration)

PAT credentials (encrypted with Fernet) and repository connections validated
against GitHub / Bitbucket. Credentials and repositories belong to a pipeline.

- Postgres schema: `scm`
- Needs `CREDENTIAL_ENCRYPTION_KEY` in `.env`. Keep it stable and backed up:
  losing it makes stored credentials undecryptable.

## Endpoints (`/api/v1`)

| Method | Path |
|---|---|
| POST / GET | `/pipelines/{pipeline_id}/repository-credentials` |
| POST / GET | `/pipelines/{pipeline_id}/repositories` |
| GET | `/repositories/{repository_id}` |

Responses never include the PAT or a secret username. Errors use the shared
`{"error": {"code", "message"}}` envelope. A missing encryption key or an
unreachable Git provider returns `503`.

## Code

| Layer | Files |
|---|---|
| api | `app/api/v1/repositories.py` |
| models | `app/models/repository.py` |
| schemas | `app/schemas/repository.py` |
| crud | `app/crud/crud_repository.py` |
| services | `app/services/repository_service.py`, `app/services/integrations/git_providers.py` |
| core | `app/core/security.py` (PAT encryption) |
| domain | `app/domain/repositories/models.py` |

## Test

```bash
python -m pytest tests/repositories tests/unit/test_git_providers.py
```
