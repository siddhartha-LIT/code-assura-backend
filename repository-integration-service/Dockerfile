FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /service
COPY pyproject.toml requirements.txt ./
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
RUN pip install --no-cache-dir .
EXPOSE 8090
CMD ["sh", "-c", "alembic upgrade head && uvicorn repository_integration_service.main:app --host 0.0.0.0 --port 8090"]
