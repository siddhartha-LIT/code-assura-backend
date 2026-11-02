"""Run the durable execution worker outside the FastAPI control plane."""

import argparse
import asyncio
import logging
import os
import signal
import socket
from dataclasses import dataclass

import httpx

from app.core.config import settings
from app.core.container import ApplicationContainer, build_production_container
from app.core.observability import (
    WORKER_HEARTBEAT,
    WORKER_POLLS,
    configure_worker_observability,
)
from app.domain.runner_readiness import (
    LOCAL_DOCKER_BASE_CAPABILITIES,
    LOCAL_DOCKER_CAPABILITIES,
)
from app.domain.runs.status import ExecutionStatus
from app.services.execution_queue_service import ExecutionWorker, ExistingEngineRunner
from app.services.release_eligibility import is_release_eligible_run


async def _docker_blockers(
    container: ApplicationContainer,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    base_blockers: list[str] = []
    try:
        process = await asyncio.create_subprocess_exec(
            "docker",
            "version",
            "--format",
            "{{.Server.Version}}",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            exit_code = await asyncio.wait_for(process.wait(), timeout=10)
        except TimeoutError:
            process.kill()
            await process.wait()
            base_blockers.append("Docker daemon readiness check timed out")
            exit_code = 0
        if exit_code != 0:
            base_blockers.append("Docker daemon is unavailable")
    except OSError:
        base_blockers.append("Docker CLI is unavailable")
    publish_blockers: list[str] = []
    if not settings.azure_allow_local_cli_auth:
        publish_blockers.append("Local Azure CLI authentication is disabled")
    # Registry ownership is resolved per run. A worker must never advertise a
    # process-global ACR as an organization/component binding.
    return tuple(base_blockers), tuple(publish_blockers)


async def _heartbeat(
    client: httpx.AsyncClient,
    worker_id: str,
    token: str,
    container: ApplicationContainer,
) -> bool:
    base_blockers, publish_blockers = await _docker_blockers(container)
    capabilities = ()
    if not base_blockers:
        capabilities = (
            LOCAL_DOCKER_BASE_CAPABILITIES
            if publish_blockers
            else LOCAL_DOCKER_CAPABILITIES
        )
    response = await client.post(
        "/api/v1/runners/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "worker_id": worker_id,
            "capabilities": capabilities,
            "blockers": base_blockers,
        },
    )
    response.raise_for_status()
    return not base_blockers


@dataclass
class _HeartbeatState:
    healthy: bool = False


async def _maintain_heartbeat(
    client: httpx.AsyncClient,
    worker_id: str,
    token: str,
    container: ApplicationContainer,
    shutdown: asyncio.Event,
    started: asyncio.Event,
    state: _HeartbeatState,
) -> None:
    """Keep readiness current while a long execution owns the worker loop."""

    interval = max(1.0, float(settings.local_docker_heartbeat_seconds))
    while not shutdown.is_set():
        try:
            state.healthy = await _heartbeat(client, worker_id, token, container)
            WORKER_HEARTBEAT.set(1 if state.healthy else 0)
        except (httpx.HTTPError, OSError) as exc:
            state.healthy = False
            WORKER_HEARTBEAT.set(0)
            logging.error("worker heartbeat failed: %s", type(exc).__name__)
        finally:
            started.set()
        try:
            await asyncio.wait_for(shutdown.wait(), timeout=interval)
        except TimeoutError:
            pass


async def _run(once: bool, poll_seconds: float) -> None:
    if settings.execution_runner_provider != "LOCAL_DOCKER":
        raise SystemExit(
            "worker start blocked: EXECUTION_RUNNER_PROVIDER must explicitly "
            "be LOCAL_DOCKER"
        )
    if not settings.local_docker_worker_token:
        raise SystemExit("worker start blocked: LOCAL_DOCKER_WORKER_TOKEN is required")
    container = build_production_container(safe_local_worker=True)
    worker_id = (
        os.environ.get("ORVION_WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
    )

    async def post_execution(request) -> None:
        run = container.pipeline_runs.get(request.run_id)
        if run.trigger_type != "MANUAL_CICD" or not is_release_eligible_run(run):
            return
        run = container.pipeline_runs.mark_release_eligible_passed(run.id)

        def record(
            stage: str, status: str, message: str, log_stream: str | None = None
        ) -> None:
            container.pipeline_runs.record_delivery_stage(
                run.id, stage, ExecutionStatus(status), message, log_stream
            )

        try:
            await container.project_delivery.start_automatic_dev_delivery(
                request.organization_id,
                request.project_id,
                run.id,
                observer=record,
            )
        except Exception as exc:
            container.pipeline_runs.fail_pending_delivery(
                run.id, f"DEV deployment failed: {exc}"
            )
            raise

    runner = ExistingEngineRunner(
        container.pipeline_execution,
        container.pipeline_runs,
        container.pipelines,
        container.projects,
        enabled=True,
        post_execution=post_execution,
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
    token = settings.local_docker_worker_token.get_secret_value()
    try:
        async with httpx.AsyncClient(
            base_url=settings.local_docker_worker_api_url, timeout=10
        ) as client:
            heartbeat_state = _HeartbeatState()
            heartbeat_started = asyncio.Event()
            heartbeat_task = asyncio.create_task(
                _maintain_heartbeat(
                    client,
                    worker_id,
                    token,
                    container,
                    shutdown,
                    heartbeat_started,
                    heartbeat_state,
                )
            )
            try:
                await heartbeat_started.wait()
                while not shutdown.is_set():
                    worked = (
                        await worker.run_once(
                            shutdown, settings.execution_shutdown_grace_seconds
                        )
                        if heartbeat_state.healthy
                        else False
                    )
                    if heartbeat_state.healthy and container.performance is not None:
                        worked = (
                            await container.performance.run_once(worker_id) or worked
                        )
                    if once:
                        return
                    WORKER_POLLS.labels(outcome="worked" if worked else "idle").inc()
                    if not worked:
                        try:
                            await asyncio.wait_for(
                                shutdown.wait(), timeout=poll_seconds
                            )
                        except TimeoutError:
                            pass
            finally:
                shutdown.set()
                await heartbeat_task
    finally:
        container.close()


def main() -> None:
    metrics_server = configure_worker_observability()
    if not settings.observability_enabled:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Orvion durable execution worker")
    parser.add_argument("--once", action="store_true", help="Process at most one job")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    args = parser.parse_args()
    try:
        asyncio.run(_run(args.once, max(0.2, args.poll_seconds)))
    finally:
        if metrics_server is not None:
            metrics_server.shutdown()
            metrics_server.server_close()


if __name__ == "__main__":
    main()
