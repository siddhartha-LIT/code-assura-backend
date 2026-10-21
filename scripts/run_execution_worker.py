"""Run the durable execution worker outside the FastAPI control plane."""

import argparse
import asyncio
import logging
import os
import signal
import socket

from app.core.config import settings
from app.core.container import build_production_container
from app.services.execution_queue_service import ExecutionWorker, ExistingEngineRunner


async def _run(once: bool, poll_seconds: float) -> None:
    legacy_enabled = (
        settings.execution_runner_mode == "legacy_host"
        and settings.allow_unsafe_legacy_host_execution
    )
    if not legacy_enabled:
        raise SystemExit(
            "worker start blocked: no isolated runner adapter is configured; "
            "legacy host execution remains disabled"
        )
    container = build_production_container()
    worker_id = (
        os.environ.get("ORVION_WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
    )
    runner = ExistingEngineRunner(
        container.pipeline_execution,
        container.pipeline_runs,
        container.pipelines,
        container.projects,
        enabled=legacy_enabled,
    )
    worker = ExecutionWorker(container.execution_queue, runner, worker_id)
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_shutdown() -> None:
        shutdown.set()

    for signal_name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_name, request_shutdown)
        except (NotImplementedError, RuntimeError):
            signal.signal(
                signal_name,
                lambda *_args: loop.call_soon_threadsafe(request_shutdown),
            )
    try:
        while not shutdown.is_set():
            worked = await worker.run_once(
                shutdown, settings.execution_shutdown_grace_seconds
            )
            if once:
                return
            if not worked:
                try:
                    await asyncio.wait_for(shutdown.wait(), timeout=poll_seconds)
                except TimeoutError:
                    pass
    finally:
        container.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Orvion durable execution worker")
    parser.add_argument("--once", action="store_true", help="Process at most one job")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    args = parser.parse_args()
    asyncio.run(_run(args.once, max(0.2, args.poll_seconds)))


if __name__ == "__main__":
    main()
