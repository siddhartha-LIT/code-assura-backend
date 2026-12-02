# Current state and team setup

Reviewed 2 December 2026. The backend branch for this handoff is `feature/pipeline-concurrency-safety` in `https://github.com/siddhartha-LIT/code-assura-backend.git`. Confirm the branch head before following these steps. The frontend source revision paired with the live Azure image was not verified in this review.

## What the backend owns

FastAPI exposes projects, repository connections, pipeline configuration and runs, releases and project delivery, Azure integrations, identity/scoped access, governance, monitoring and security APIs. PostgreSQL schemas `oltp`, `scm`, `identity`, and `integrations` are managed through one Alembic history. Backend-owned Python and React templates define executable pipeline stages. New manual and webhook runs enqueue durable jobs for an explicitly configured worker provider.

## Reproduce the backend locally

1. Check out `feature/pipeline-concurrency-safety`; create an untracked `.env` from `.env.example` and provide required local secrets through an approved channel.
2. Use the Python project environment, install `requirements.txt`, and start PostgreSQL and ClickHouse with `docker compose up -d oltp-db olap-db`.
3. Inspect `python -m alembic.config heads`, then run a reviewed local `python -m alembic.config upgrade head` against the intended development database. The source head was `b8f3c6d1a724` when reviewed.
4. Start the API with `python scripts/run_local.py --no-migrate` after the
   explicit migration step. Verify `/health` and `/ready`; the latter checks
   database compatibility.
5. To execute pipelines, configure `EXECUTION_RUNNER_PROVIDER` and start a matching worker. The example default is `DISABLED`. Follow [local developer runbook](DEVELOPER_LOCAL_RUNBOOK.md) for token, tenant and Docker requirements.
6. Configure approved OIDC credentials and `AUTH_ENABLED` for authenticated browser testing. The example default is disabled; protected APIs do not become an anonymous bypass.
7. Use the backend-owned templates and `POST /api/v1/pipelines/{pipeline_id}/local-runs` for a new executable run. Existing runs keep their immutable resolved definitions.

## Azure DEV

Azure CLI showed CodeAssura backend/frontend Container Apps and a migration Job in `rg-lohiya-dev-codeassurasec`. The app revisions were active and healthy, scaled to zero at inspection. The CodeAssura resource group had no pipeline runner Job in the queried subscription. This does not establish which Git commit is deployed, whether auth or workers are enabled, or whether the database has the latest migration. See [current status](CURRENT_STATUS.md) for revision names and image digests.

## Developer handoff checks

- Share the exact backend and frontend commit IDs together with any image digests.
- Compare the API route inventory and live OpenAPI before implementing a client; [frontend API guide](FRONTEND_API_INTEGRATION.md) lists the current authentication and core paths.
- Keep `.env`, PATs, OIDC secrets, worker tokens, and database backups out of Git.
- Use isolated databases for migration and persistence tests. Do not run them against Azure DEV or customer data.
- Treat source capabilities, enabled configuration, and verified runtime behavior as separate facts.
