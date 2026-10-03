# Backend Architecture

One FastAPI application (`app/`), one PostgreSQL database with two schemas,
one Alembic migration history, and ClickHouse for analytics.

| Module | What it does | Postgres schema |
|---|---|---|
| Pipelines | Projects, pipelines, components, config versions, runs | `oltp` |
| Repositories | Encrypted Git PATs, repository connections (GitHub/Bitbucket) | `scm` |

Module docs: [pipelines](pipelines_module.md) ·
[repositories](repositories_module.md) ·
[frontend API guide](FRONTEND_API_INTEGRATION.md)

## Repository layout

```
DevSecOps-Backend/
├── alembic/                 one migration history for both schemas
│   ├── env.py               reads the DB URL from app settings
│   └── versions/
├── app/
│   ├── main.py              create_app() factory
│   ├── api/                 health + v1 routers (FastAPI only)
│   ├── core/                config, security, dependencies, exceptions,
│   │                        container (wires services to stores)
│   ├── db/                  SQLAlchemy Base / ScmBase + session
│   ├── models/              ORM tables, one file per entity
│   ├── schemas/             Pydantic request/response models + mappers
│   ├── crud/                database access (crud_*.py) + in-memory stores
│   ├── services/            business logic, ports, execution engine,
│   │                        integrations (GitHub/Bitbucket)
│   └── domain/              framework-free entities and rules
├── tests/                   contract, task, unit and repository tests
├── scripts/                 run_local.py, setup_database.{sh,ps1}, setup_olap.py
├── docs/
├── .env.example  .gitignore  .dockerignore
├── alembic.ini  Dockerfile  docker-compose.yml
├── pyproject.toml  requirements.txt
└── README.md
```

Requests flow through the layers in one direction:

```
api/v1 router → services (business logic) → crud (DB access) → models (ORM)
     ↑ schemas validate in/out          core: config, DI container, errors
```

`domain/` holds the rules services and crud share (run state machine,
pipeline definitions, credential/repository entities) with no framework
imports, so they are tested without FastAPI or a database.

## Design notes

**Two schemas, one history.** Pipeline data lives in `oltp`, Git data in
`scm`. `alembic/env.py` manages both and never touches other schemas
(`include_name` filter). The version table is `oltp.alembic_version`.

**Secrets.** PATs are encrypted with `CREDENTIAL_ENCRYPTION_KEY` before they
reach the database and are never returned by the API. Secrets come only from
`.env` / the environment; `.gitignore` blocks `.env`, keys and certificates.

**No import-time side effects.** Importing `app` opens no DB connection; the
app is built by `create_app()` (`uvicorn app.main:create_app --factory`), the
schema by migrations. Tests use the in-memory stores in `crud/memory.py` and
need no database.

**Container builds.** Dependencies install in their own Docker layer, so code
edits rebuild in seconds. The image runs as a non-root user with a health
check. Migrations run once as a one-shot job, not on every replica start.

## Adding a module

1. `app/models/<entity>.py` (and export it from `app/models/__init__.py`),
   then `alembic revision --autogenerate -m "..."`.
2. `app/schemas/<entity>.py`, `app/crud/crud_<entity>.py`,
   `app/services/<entity>_service.py`.
3. Wire the service in `app/core/container.py`; add the router in
   `app/api/v1/` and include it in `app/api/v1/router.py`.
4. Tests in `tests/`, a doc in `docs/<entity>_module.md`, new settings in
   `app/core/config.py` and `.env.example`.
