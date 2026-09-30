#!/bin/bash
set -e

echo -e "\033[0;36mStarting OLTP and OLAP database servers via Docker Compose...\033[0m"
docker-compose up -d

echo -e "\033[0;36mWaiting for OLTP database (PostgreSQL) to be ready...\033[0m"
MAX_RETRIES=30
RETRY_COUNT=0
IS_READY=false

while [ "$IS_READY" = false ] && [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if docker exec devsecops-oltp pg_isready -U admin -d devsecops_oltp > /dev/null 2>&1; then
        IS_READY=true
    else
        sleep 2
        RETRY_COUNT=$((RETRY_COUNT+1))
        echo "Waiting... ($RETRY_COUNT/$MAX_RETRIES)"
    fi
done

if [ "$IS_READY" = false ]; then
    echo -e "\033[0;31mPostgreSQL failed to become ready in time.\033[0m"
    exit 1
fi

echo -e "\033[0;32mDatabase containers are up and healthy!\033[0m"

echo -e "\033[0;36mInstalling Python dependencies (including psycopg2 for PostgreSQL)...\033[0m"
pip install -r requirements.txt

echo -e "\033[0;36mApplying OLTP schema migrations via Alembic...\033[0m"
export DATABASE_URL="postgresql://admin:password@localhost:5432/devsecops_oltp"
alembic upgrade head

echo -e "\033[0;36mApplying OLAP schema to ClickHouse...\033[0m"
python setup_olap.py

echo -e "\033[0;32m========================================================\033[0m"
echo -e "\033[0;32mSetup Complete!\033[0m"
echo "OLTP Database (PostgreSQL) running on localhost:5432"
echo "OLAP Database (ClickHouse) running on localhost:8123 (HTTP) / 9000 (Native)"
echo ""
echo "To run the application with the OLTP database, set the environment variables:"
echo 'export DATABASE_URL="postgresql://admin:password@localhost:5432/devsecops_oltp"'
echo 'export USE_DATABASE="true"'
echo "uvicorn app.main:app --reload"
echo -e "\033[0;32m========================================================\033[0m"
