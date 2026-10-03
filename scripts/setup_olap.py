import os
import sys
import time

import clickhouse_connect
from clickhouse_connect.driver.exceptions import OperationalError

# Make the repository root importable so `app` resolves.
sys.path.insert(0, os.path.realpath(os.path.join(os.path.dirname(__file__), "..")))
from app.core.config import settings  # noqa: E402


class ClickHouseConnectionError(RuntimeError):
    """Raised when ClickHouse remains unavailable after connection retries."""


def setup_clickhouse_schema():
    print(
        "Connecting to ClickHouse at "
        f"{settings.clickhouse_host}:{settings.clickhouse_port}..."
    )
    # Wait for ClickHouse to be fully ready
    for _ in range(30):
        try:
            client = clickhouse_connect.get_client(
                host=settings.clickhouse_host,
                port=settings.clickhouse_port,
                username=settings.clickhouse_user,
                password=settings.clickhouse_password,
            )
            break
        except OperationalError:
            time.sleep(2)
    else:
        raise ClickHouseConnectionError("Failed to connect to ClickHouse")

    print("Creating OLAP databases and tables...")

    # Create the database if it doesn't exist
    client.command(f"CREATE DATABASE IF NOT EXISTS {settings.clickhouse_db}")

    # Switch to the database
    client.command(f"USE {settings.clickhouse_db}")

    # Table for Pipeline Runs Analytics
    client.command("""
        CREATE TABLE IF NOT EXISTS pipeline_runs_analytics (
            run_id String,
            pipeline_id String,
            project_id String,
            status String,
            trigger_type String,
            triggered_by String,
            started_at DateTime,
            finished_at DateTime,
            duration_seconds UInt32,
            source_commit String,
            source_branch String
        ) ENGINE = MergeTree()
        ORDER BY (started_at, project_id, pipeline_id)
    """)

    # Table for Step Runs Analytics
    client.command("""
        CREATE TABLE IF NOT EXISTS step_runs_analytics (
            step_run_id String,
            stage_run_id String,
            run_id String,
            pipeline_id String,
            project_id String,
            step_name String,
            status String,
            started_at DateTime,
            finished_at DateTime,
            duration_seconds UInt32,
            exit_code Int32
        ) ENGINE = MergeTree()
        ORDER BY (started_at, project_id, pipeline_id)
    """)

    print("OLAP schema setup complete!")


if __name__ == "__main__":
    setup_clickhouse_schema()
