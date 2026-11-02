import asyncio
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from sqlalchemy import func, select

from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.models.performance import (
    PerformanceConfigurationModel,
    PerformanceExecutionModel,
)

_SECRET = re.compile(r"(?i)(authorization|api[-_]?key|token|password)([=:]\s*)(\S+)")


class PerformanceService:
    """Durable performance-test configuration, queue and isolated k6 executor."""

    def __init__(
        self,
        session_factory,
        *,
        allowed_hosts: tuple[str, ...],
        log_limit: int = 262_144,
    ) -> None:
        self._sessions = session_factory
        self._allowed_hosts = {item.casefold() for item in allowed_hosts}
        self._log_limit = log_limit

    def create_configuration(self, organization_id, project_id, user_id, payload):
        with self._sessions() as session:
            version = (
                session.scalar(
                    select(func.max(PerformanceConfigurationModel.version)).where(
                        PerformanceConfigurationModel.organization_id
                        == organization_id,
                        PerformanceConfigurationModel.project_id == str(project_id),
                    )
                )
                or 0
            ) + 1
            row = PerformanceConfigurationModel(
                id=uuid4(),
                organization_id=organization_id,
                project_id=str(project_id),
                version=version,
                environment=payload.environment,
                engine=payload.engine,
                test_type=payload.test_type,
                target_url=str(payload.target_url),
                script_path=payload.script_path,
                workload={
                    "virtual_users": payload.virtual_users,
                    "request_rate": payload.request_rate,
                    "ramp_up_seconds": payload.ramp_up_seconds,
                    "duration_seconds": payload.duration_seconds,
                },
                thresholds={
                    "p95_ms": payload.p95_ms,
                    "p99_ms": payload.p99_ms,
                    "max_error_rate": payload.max_error_rate,
                    "min_throughput": payload.min_throughput,
                },
                blocking=payload.blocking,
                approval_required=payload.approval_required,
                created_by_user_id=user_id,
                created_at=datetime.now(UTC),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return row

    def list_configurations(self, organization_id, project_id, offset, limit):
        with self._sessions() as session:
            where = (
                PerformanceConfigurationModel.organization_id == organization_id,
                PerformanceConfigurationModel.project_id == str(project_id),
            )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(PerformanceConfigurationModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(PerformanceConfigurationModel)
                .where(*where)
                .order_by(PerformanceConfigurationModel.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return list(rows), total

    def enqueue(self, organization_id, project_id, configuration_id):
        with self._sessions() as session:
            config = session.scalar(
                select(PerformanceConfigurationModel).where(
                    PerformanceConfigurationModel.id == configuration_id,
                    PerformanceConfigurationModel.organization_id == organization_id,
                    PerformanceConfigurationModel.project_id == str(project_id),
                )
            )
            if config is None:
                raise EntityNotFoundError("performance configuration", configuration_id)
            self._validate_target(config.target_url)
            snapshot = {
                "environment": config.environment,
                "engine": config.engine,
                "test_type": config.test_type,
                "target_url": config.target_url,
                "script_path": config.script_path,
                "workload": config.workload,
                "thresholds": config.thresholds,
                "blocking": config.blocking,
                "approval_required": config.approval_required,
            }
            row = PerformanceExecutionModel(
                id=uuid4(),
                organization_id=organization_id,
                project_id=str(project_id),
                configuration_id=config.id,
                configuration_snapshot=snapshot,
                status="AWAITING_APPROVAL" if config.approval_required else "QUEUED",
                metrics={},
                threshold_results=[],
                stdout="",
                stderr="",
                created_at=datetime.now(UTC),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return row

    def approve(self, organization_id, project_id, execution_id, user_id):
        with self._sessions() as session:
            row = self._execution(session, organization_id, project_id, execution_id)
            if row.status != "AWAITING_APPROVAL":
                raise OperationNotReadyError(
                    "performance execution is not awaiting approval"
                )
            row.status = "QUEUED"
            row.approved_by_user_id = user_id
            row.approved_at = datetime.now(UTC)
            session.commit()
            session.refresh(row)
            return row

    def list_executions(self, organization_id, project_id, offset, limit):
        with self._sessions() as session:
            where = (
                PerformanceExecutionModel.organization_id == organization_id,
                PerformanceExecutionModel.project_id == str(project_id),
            )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(PerformanceExecutionModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(PerformanceExecutionModel)
                .where(*where)
                .order_by(PerformanceExecutionModel.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return list(rows), total

    def promotion_blocker(self, organization_id, project_id) -> str | None:
        """Return a fail-closed reason only when the project configured this gate."""
        with self._sessions() as session:
            config = session.scalar(
                select(PerformanceConfigurationModel)
                .where(
                    PerformanceConfigurationModel.organization_id == organization_id,
                    PerformanceConfigurationModel.project_id == str(project_id),
                    PerformanceConfigurationModel.blocking.is_(True),
                )
                .order_by(PerformanceConfigurationModel.created_at.desc())
                .limit(1)
            )
            if config is None:
                return None
            execution = session.scalar(
                select(PerformanceExecutionModel)
                .where(
                    PerformanceExecutionModel.organization_id == organization_id,
                    PerformanceExecutionModel.project_id == str(project_id),
                    PerformanceExecutionModel.configuration_id == config.id,
                )
                .order_by(PerformanceExecutionModel.created_at.desc())
                .limit(1)
            )
            if execution is None:
                return "blocking performance gate has not been executed"
            if execution.status != "PASSED":
                return f"blocking performance gate is {execution.status.lower()}"
            return None

    def get_execution(self, organization_id, project_id, execution_id):
        with self._sessions() as session:
            return self._execution(session, organization_id, project_id, execution_id)

    def claim(self, worker_id: str):
        with self._sessions() as session:
            row = session.scalar(
                select(PerformanceExecutionModel)
                .where(PerformanceExecutionModel.status == "QUEUED")
                .order_by(PerformanceExecutionModel.created_at)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if row is None:
                return None
            row.status = "RUNNING"
            row.lease_owner = worker_id
            row.started_at = datetime.now(UTC)
            session.commit()
            session.refresh(row)
            return row

    async def run_once(self, worker_id: str) -> bool:
        row = self.claim(worker_id)
        if row is None:
            return False
        try:
            metrics, stdout, stderr = await self._run_k6(row.configuration_snapshot)
            results = self._evaluate(metrics, row.configuration_snapshot["thresholds"])
            self._complete(
                row.id,
                "PASSED" if all(item["passed"] for item in results) else "FAILED",
                metrics,
                results,
                stdout,
                stderr,
                None,
            )
        except Exception as exc:
            self._complete(row.id, "FAILED", {}, [], "", "", str(exc))
        return True

    async def _run_k6(self, config: dict):
        self._validate_target(config["target_url"])
        workload = config["workload"]
        options = {
            "scenarios": {
                "load": {
                    "executor": "ramping-arrival-rate",
                    "startRate": 1,
                    "timeUnit": "1s",
                    "preAllocatedVUs": int(workload["virtual_users"]),
                    "maxVUs": int(workload["virtual_users"]),
                    "stages": [
                        {
                            "target": int(workload["request_rate"]),
                            "duration": f"{int(workload['ramp_up_seconds'])}s",
                        },
                        {
                            "target": int(workload["request_rate"]),
                            "duration": f"{int(workload['duration_seconds'])}s",
                        },
                    ],
                }
            },
            "summaryTrendStats": [
                "avg",
                "min",
                "med",
                "max",
                "p(90)",
                "p(95)",
                "p(99)",
            ],
        }
        script = (
            "import http from 'k6/http';\nimport { check } from 'k6';\n"
            f"export const options={json.dumps(options)};\n"
            f"const target={json.dumps(config['target_url'])};\n"
            "export default function(){const r=http.get(target);"
            "check(r,{'status below 500':x=>x.status<500});}\n"
        )
        with tempfile.TemporaryDirectory(prefix="orvion-k6-") as directory:
            root = Path(directory)
            (root / "test.js").write_text(script, encoding="utf-8")
            command = [
                "docker",
                "run",
                "--rm",
                "--cpus",
                "1",
                "--memory",
                "512m",
                "--pids-limit",
                "128",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "-v",
                f"{root}:/work:rw",
                "grafana/k6:0.54.0",
                "run",
                "--summary-export=/work/summary.json",
                "/work/test.js",
            ]
            process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            timeout = int(workload["duration_seconds"]) + 120
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=timeout
                )
            except TimeoutError as exc:
                process.kill()
                await process.wait()
                raise OperationNotReadyError(
                    "k6 execution exceeded its bounded timeout"
                ) from exc
            out = self._redact(stdout.decode(errors="replace"))
            err = self._redact(stderr.decode(errors="replace"))
            summary = root / "summary.json"
            if not summary.exists():
                detail = f"exit {process.returncode}: {err[-2000:]}"
                raise OperationNotReadyError(f"k6 did not produce a summary ({detail})")
            data = json.loads(summary.read_text(encoding="utf-8"))
            raw = data.get("metrics", {})

            def value(metric, key, default=0):
                return raw.get(metric, {}).get("values", {}).get(key, default)

            metrics = {
                "p95_ms": value("http_req_duration", "p(95)"),
                "p99_ms": value("http_req_duration", "p(99)"),
                "error_rate": value("http_req_failed", "rate"),
                "throughput": value("http_reqs", "rate"),
                "requests": value("http_reqs", "count"),
                "virtual_users": int(workload["virtual_users"]),
            }
            return metrics, out, err

    @staticmethod
    def _evaluate(metrics, thresholds):
        checks = (
            ("p95_ms", metrics["p95_ms"] <= thresholds["p95_ms"], thresholds["p95_ms"]),
            ("p99_ms", metrics["p99_ms"] <= thresholds["p99_ms"], thresholds["p99_ms"]),
            (
                "error_rate",
                metrics["error_rate"] <= thresholds["max_error_rate"],
                thresholds["max_error_rate"],
            ),
            (
                "throughput",
                metrics["throughput"] >= thresholds["min_throughput"],
                thresholds["min_throughput"],
            ),
        )
        return [
            {
                "metric": name,
                "actual": metrics[name],
                "threshold": limit,
                "passed": passed,
            }
            for name, passed, limit in checks
        ]

    def _validate_target(self, target_url: str) -> None:
        parsed = urlparse(target_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise OperationNotReadyError("performance target must use HTTPS")
        if (
            not self._allowed_hosts
            or parsed.hostname.casefold() not in self._allowed_hosts
        ):
            raise OperationNotReadyError(
                "performance target host is not in PERFORMANCE_ALLOWED_HOSTS"
            )

    def _complete(self, execution_id, status, metrics, results, stdout, stderr, reason):
        with self._sessions() as session:
            row = session.get(PerformanceExecutionModel, execution_id)
            row.status = status
            row.metrics = metrics
            row.threshold_results = results
            row.stdout = stdout[-self._log_limit :]
            row.stderr = stderr[-self._log_limit :]
            row.failure_reason = reason
            row.finished_at = datetime.now(UTC)
            session.commit()

    def _execution(self, session, organization_id, project_id, execution_id):
        row = session.scalar(
            select(PerformanceExecutionModel).where(
                PerformanceExecutionModel.id == execution_id,
                PerformanceExecutionModel.organization_id == organization_id,
                PerformanceExecutionModel.project_id == str(project_id),
            )
        )
        if row is None:
            raise EntityNotFoundError("performance execution", execution_id)
        return row

    def _redact(self, value: str) -> str:
        return _SECRET.sub(
            lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", value
        )[: self._log_limit]
