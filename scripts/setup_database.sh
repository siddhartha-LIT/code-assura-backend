#!/bin/bash
# Start the databases in Docker, install dependencies and apply migrations.
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo -e "\033[0;36mStarting PostgreSQL and ClickHouse via Docker Compose...\033[0m"
docker compose up -d oltp-db olap-db

echo -e "\033[0;36mWaiting for PostgreSQL to be ready...\033[0m"
for attempt in $(seq 1 30); do
    if docker exec devsecops-oltp sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > /dev/null 2>&1; then
        break
    fi
    if [ "$attempt" -eq 30 ]; then
        echo -e "\033[0;31mPostgreSQL failed to become ready in time.\033[0m"
        exit 1
    fi
    echo "Waiting... ($attempt/30)"
    sleep 2
done

echo -e "\033[0;36mInstalling dependencies...\033[0m"
pip install -r requirements.txt

echo -e "\033[0;36mApplying database migrations...\033[0m"
alembic upgrade head

echo -e "\033[0;36mApplying OLAP schema to ClickHouse...\033[0m"
python scripts/setup_olap.py

echo -e "\033[0;32mSetup complete. Start the backend with:\033[0m"
echo "  python scripts/run_local.py --no-migrate   # http://localhost:8000"
