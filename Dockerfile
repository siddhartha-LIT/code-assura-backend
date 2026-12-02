# Backend image. Build from the repository root:
#   docker build -t devsecops-backend .

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Local runner dependencies. The Docker daemon remains on the host and is
# reached through the Compose-mounted socket.
RUN apt-get update \
    && apt-get install -y --no-install-recommends docker.io git ca-certificates curl \
    && curl -fsSL -o /tmp/packages-microsoft-prod.deb https://packages.microsoft.com/config/debian/12/packages-microsoft-prod.deb \
    && dpkg -i /tmp/packages-microsoft-prod.deb \
    && rm /tmp/packages-microsoft-prod.deb \
    && apt-get update \
    && apt-get install -y --no-install-recommends azure-cli \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first: this layer is reused until requirements.txt changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY alembic alembic
COPY app app
COPY scripts/run_execution_worker.py scripts/run_execution_worker.py

RUN useradd --system --uid 10001 --create-home --home-dir /home/service service \
    && mkdir -p /home/service /app/.pipeline-workspaces \
    && chown -R service:service /home/service /app/.pipeline-workspaces
ENV HOME=/home/service
USER service

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready')"

# Migrations run as a separate one-shot job (`alembic upgrade head`, see
# docker-compose.yml), never on every replica start.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
