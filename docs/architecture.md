# Backend architecture

Reviewed against source on 2 December 2026. See [current source and Azure DEV status](CURRENT_STATUS.md) for the limits of deployment verification.

The backend is one FastAPI application under `app/`. PostgreSQL is the system of record, with one Alembic migration history across four owned schemas. ClickHouse is an optional analytics integration.

| Schema | Main data |
| --- | --- |
| `oltp` | Projects, pipelines, configurations, runs, delivery, security, governance, and logs |
| `scm` | Encrypted Git credentials and repository connections |
| `identity` | Organizations, users, memberships, OIDC sessions, invitations, and access grants |
| `integrations` | Organization-owned external and Azure connections |

`alembic/env.py` owns these schemas and stores the migration version in `oltp`. Check `python -m alembic.config heads` for the current head; a revision copied from an older audit may be wrong.

## Request and execution paths

```text
FastAPI route -> auth and tenant dependencies -> service/domain rules -> CRUD adapter -> PostgreSQL

Manual run or webhook -> resolved source/configuration -> durable execution job
  -> configured worker provider -> isolated step/action execution
  -> persisted status, logs, evidence, artifacts, and delivery outcome
```

The route inventory is `app/api/v1/router.py`. `app/core/container.py` wires implementations. `app/auth/dependencies.py` enforces session, tenant, and permission checks. The default example settings leave authentication and the runner provider disabled; runtime capabilities depend on explicit configuration and database migrations.

Pipeline definitions are backend-owned (`app/templates/python-pipeline.yaml` and `react-pipeline.yaml`). New runs capture immutable definitions and source commits. Existing runs retain their resolved configuration.

## Code layout

| Path | Purpose |
| --- | --- |
| `app/api/` and `app/auth/routes.py` | HTTP contracts and browser auth |
| `app/core/` | Settings, application assembly, and observability |
| `app/domain/` | Framework-independent rules |
| `app/services/` | Use cases, execution, delivery, and external adapters |
| `app/crud/` and `app/models/` | Persistence implementations and ORM models |
| `app/templates/` | Platform-owned pipeline definitions |
| `alembic/versions/` | Schema migrations |
| `scripts/` | Local and operator tools |
| `tests/` | Unit, integration, and contract checks |

For domain-specific details, see the [pipeline implementation](LOCAL_PIPELINE_IMPLEMENTATION.md),
[frontend API integration](FRONTEND_API_INTEGRATION.md), and
[IAM implementation](ENTERPRISE_IAM_ARCHITECTURE_PLAN.md). Use live OpenAPI
from the matching backend image and the session/CSRF contract for clients.
