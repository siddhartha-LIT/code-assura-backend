# Repositories module

Reviewed 2 December 2026. This module stores organization-scoped Git credentials and repository connections in PostgreSQL `scm`, validates GitHub/Bitbucket access, and supplies the exact source commit for pipeline runs. PATs are encrypted using `CREDENTIAL_ENCRYPTION_KEY`; API responses do not return plaintext secrets. Keep the key stable and backed up separately.

| API path under `/api/v1` | Purpose |
| --- | --- |
| `/pipelines/{pipeline_id}/repository-credentials` | Create/list encrypted credentials |
| `/pipelines/{pipeline_id}/repositories` | Create/list validated connections |
| `/repositories/{repository_id}` | Read a connected repository |
| `/repositories/{repository_id}/branches` | List provider branches |

`app/api/v1/repositories.py` requires an authorized pipeline and an active organization principal. The main service is `app/services/repository_service.py`; provider adapters are under `app/services/integrations/`. A run resolves and records an exact SHA before checkout, and the worker verifies that checkout. Frontend forms must never store PATs in local storage or send them in pipeline YAML.

For payloads and error schemas, use the matching backend's OpenAPI document and `app/schemas/repository.py`. See [frontend API integration](FRONTEND_API_INTEGRATION.md) and [current status](CURRENT_STATUS.md); deployed Azure DEV image-to-source mapping was not verified in the review.
