# DevSecOps Platform — Backend

**CI/CD platform backend**: FastAPI with PostgreSQL, Alembic migrations,
ClickHouse analytics and encrypted Git integration (GitHub / Bitbucket).

Docs: [architecture](docs/architecture.md) ·
[frontend API guide](docs/FRONTEND_API_INTEGRATION.md) ·
[pipelines module](docs/pipelines_module.md) ·
[repositories module](docs/repositories_module.md)

---

## Tech Stack

| Technology | Purpose |
|---|---|
| **FastAPI** | Web framework (REST API) |
| **PostgreSQL** | Primary database (schemas `oltp`, `scm`) |
| **SQLAlchemy 2.0** | ORM (models & queries) |
| **Alembic** | Database migrations |
| **ClickHouse** | Analytics (OLAP) |
| **Pydantic v2** | Request/response validation, settings |
| **cryptography (Fernet)** | Git PAT encryption |
| **httpx** | GitHub / Bitbucket API calls |

---

## Project Structure

```
DevSecOps-Backend/
├── alembic/                    # Migration environment
│   ├── env.py                  # Reads the DB URL from app settings
│   ├── script.py.mako          # Migration script template
│   └── versions/               # Migration scripts
├── app/
│   ├── main.py                 # FastAPI app factory (create_app)
│   ├── api/
│   │   ├── health.py           # GET /health
│   │   ├── router.py
│   │   └── v1/                 # projects, pipelines, ci_pipeline, runs, repositories
│   ├── core/
│   │   ├── config.py           # Settings (from .env via pydantic-settings)
│   │   ├── security.py         # PAT encryption
│   │   ├── dependencies.py     # get_container / Container dependency
│   │   ├── exceptions.py       # Application errors + HTTP handlers
│   │   └── container.py        # Wires services to DB or in-memory stores
│   ├── db/                     # Base / ScmBase, engine, SessionLocal
│   ├── models/                 # SQLAlchemy ORM models
│   ├── schemas/                # Pydantic request/response schemas
│   ├── crud/                   # Database access layer (+ in-memory stores)
│   ├── services/               # Business logic layer
│   └── domain/                 # Framework-free entities and rules
├── tests/                      # Test suite
├── scripts/                    # Local setup and run helpers
├── docs/                       # Architecture, module and frontend docs
├── .env.example                # Template for .env
├── .env                        # Environment variables (not committed)
├── alembic.ini                 # Alembic configuration
├── Dockerfile                  # Backend image
├── docker-compose.yml          # Databases + migrations + backend
├── pyproject.toml              # pytest + ruff settings
└── requirements.txt            # Python dependencies
```

---

## Setup

```bash
cp .env.example .env               # then set CREDENTIAL_ENCRYPTION_KEY
pip install -r requirements.txt
```

Generate the encryption key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Database

```bash
docker compose up -d oltp-db olap-db   # or: scripts/setup_database.sh / .ps1
alembic upgrade head
python scripts/setup_olap.py
```

New migration:

```bash
alembic revision --autogenerate -m "describe change"
```

## Run

```bash
python scripts/run_local.py        # migrates, then serves http://localhost:8000
```

Swagger UI: http://localhost:8000/docs. Set `USE_DATABASE=false` to run with
in-memory stores (nothing persists).

### Docker

```bash
docker compose up --build          # databases, migrations, backend on :8000
```

## Tests and lint

```bash
python -m pytest
ruff check . && ruff format --check .
```
