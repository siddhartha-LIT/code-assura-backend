"""Run the backend natively (no Docker) with one command.

    python scripts/run_local.py            # migrate, then serve
    python scripts/run_local.py --no-migrate

Serves the API on http://localhost:8000 with auto-reload. Ctrl+C stops it.
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def migrate() -> None:
    print("==> applying migrations", flush=True)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True
    )


def serve() -> None:
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:create_app",
        "--factory",
        "--port",
        "8000",
        "--reload",
    ]
    try:
        subprocess.run(command, cwd=ROOT, check=False)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-migrate", action="store_true")
    args = parser.parse_args()
    if not args.no_migrate:
        migrate()
    serve()
