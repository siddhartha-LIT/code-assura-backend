"""Bounded-cardinality metrics, correlation logging, and OTLP tracing."""

import hmac
import json
import logging
import re
import threading
from contextvars import ContextVar
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.propagators.composite import CompositePropagator
from opentelemetry.sdk.resources import DEPLOYMENT_ENVIRONMENT, SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from app.core.config import settings

CORRELATION_ID: ContextVar[str] = ContextVar("orvion_correlation_id", default="")
LOG_SERVICE_NAME: ContextVar[str] = ContextVar("orvion_log_service_name", default="")
HTTP_REQUESTS = Counter(
    "orvion_http_requests_total",
    "FastAPI requests by bounded route, method, and status class",
    ("route", "method", "status_class"),
)
HTTP_DURATION = Histogram(
    "orvion_http_request_duration_seconds",
    "FastAPI request duration by bounded route and method",
    ("route", "method"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
HTTP_IN_PROGRESS = Gauge(
    "orvion_http_requests_in_progress",
    "FastAPI requests currently executing",
)
WORKER_HEARTBEAT = Gauge(
    "orvion_worker_heartbeat_ready",
    "Whether the execution worker heartbeat is ready",
)
WORKER_POLLS = Counter(
    "orvion_worker_polls_total",
    "Execution worker loop outcomes",
    ("outcome",),
)

_CONFIGURE_LOCK = threading.Lock()
_TRACING_CONFIGURED = False
_REDACT = re.compile(
    r"(?i)(authorization|password|secret|token|cookie|api[_-]?key)"
    r"([\s=:]+)([^\s,;]+)"
)
_SENSITIVE_QUERY_KEYS = {
    "access_token",
    "client_secret",
    "code",
    "id_token",
    "refresh_token",
    "state",
    "token",
}


def _redact_url(value: str) -> str:
    parts = urlsplit(value)
    if not parts.query:
        return value
    query = urlencode(
        [
            (key, "[REDACTED]")
            if key.casefold() in _SENSITIVE_QUERY_KEYS
            else (key, item)
            for key, item in parse_qsl(parts.query, keep_blank_values=True)
        ]
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


class AccessLogRedactionFilter(logging.Filter):
    """Remove OAuth and credential query values before access-log formatting."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str):
                args[2] = _redact_url(args[2])
                record.args = tuple(args)
        return True


def install_access_log_redaction() -> None:
    """Protect OAuth query values even when full observability is disabled."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, AccessLogRedactionFilter) for item in logger.filters):
        logger.addFilter(AccessLogRedactionFilter())
    for handler in logger.handlers:
        if not any(
            isinstance(item, AccessLogRedactionFilter) for item in handler.filters
        ):
            handler.addFilter(AccessLogRedactionFilter())


def _metrics_token() -> str:
    if settings.metrics_bearer_token:
        return settings.metrics_bearer_token.get_secret_value().strip()
    if settings.metrics_bearer_token_file:
        try:
            return (
                Path(settings.metrics_bearer_token_file)
                .read_text(encoding="utf-8")
                .strip()
            )
        except OSError as exc:
            raise RuntimeError("Metrics bearer token file is unavailable") from exc
    return ""


def _authorized(value: str | None, token: str) -> bool:
    prefix = "Bearer "
    return bool(
        token
        and value
        and value.startswith(prefix)
        and hmac.compare_digest(value[len(prefix) :], token)
    )


class CorrelatedJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span().get_span_context()
        message = _REDACT.sub(r"\1\2[REDACTED]", record.getMessage())
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": message,
            "correlation_id": CORRELATION_ID.get() or None,
            "request_id": getattr(record, "request_id", None)
            or CORRELATION_ID.get()
            or None,
            "trace_id": f"{span.trace_id:032x}" if span.is_valid else None,
            "span_id": f"{span.span_id:016x}" if span.is_valid else None,
            "service": LOG_SERVICE_NAME.get() or settings.otel_service_name,
            "environment": settings.deployment_environment,
        }
        for field in (
            "event_name",
            "request_id",
            "actor_id",
            "resource_id",
            "outcome",
            "reason_code",
            "duration_ms",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = _REDACT.sub(
                    r"\1\2[REDACTED]", str(value)[:256]
                )
        for field in (
            "organization_id",
            "project_id",
            "component_id",
            "pipeline_id",
            "run_id",
            "step_id",
            "stream",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = str(value)[:256]
        if record.exc_info:
            payload["exception"] = _REDACT.sub(
                r"\1\2[REDACTED]", self.formatException(record.exc_info)
            )
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def configure_logging() -> None:
    if not settings.structured_logging_enabled:
        return
    root = logging.getLogger()
    formatter = CorrelatedJsonFormatter()
    redaction_filter = AccessLogRedactionFilter()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    handler.addFilter(redaction_filter)
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(logger_name)
        for existing in logger.handlers:
            existing.setFormatter(formatter)
            existing.addFilter(redaction_filter)


def configure_tracing(service_name: str) -> None:
    global _TRACING_CONFIGURED
    if not settings.otel_enabled:
        return
    if not settings.otel_exporter_otlp_endpoint:
        raise RuntimeError("OTEL_EXPORTER_OTLP_ENDPOINT is required")
    with _CONFIGURE_LOCK:
        if _TRACING_CONFIGURED:
            return
        provider = TracerProvider(
            resource=Resource.create(
                {
                    SERVICE_NAME: service_name,
                    DEPLOYMENT_ENVIRONMENT: settings.deployment_environment,
                }
            )
        )
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
            )
        )
        trace.set_tracer_provider(provider)
        propagate.set_global_textmap(
            CompositePropagator([TraceContextTextMapPropagator()])
        )
        HTTPXClientInstrumentor().instrument()
        _TRACING_CONFIGURED = True


def instrument_fastapi(app: FastAPI) -> None:
    install_access_log_redaction()
    if not settings.observability_enabled:
        return
    token = _metrics_token()
    if not token:
        raise RuntimeError(
            "Metrics bearer token is required when observability is enabled"
        )
    configure_logging()
    configure_tracing(settings.otel_service_name)

    @app.middleware("http")
    async def metrics_and_correlation(request: Request, call_next):
        supplied = request.headers.get("X-Request-ID", "").strip()
        correlation = supplied[:128] if supplied else str(uuid4())
        context_token = CORRELATION_ID.set(correlation)
        started = perf_counter()
        HTTP_IN_PROGRESS.inc()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = correlation
            principal = getattr(request.state, "authenticated_principal", None)
            project_id = getattr(request.state, "authorized_project_id", None)
            if principal is not None:
                logging.getLogger("orvion.request").info(
                    "request completed method=%s route=%s status=%s",
                    request.method,
                    getattr(request.scope.get("route"), "path", "unmatched"),
                    status_code,
                    extra={
                        "organization_id": principal.organization_id,
                        "project_id": project_id,
                        "actor_id": principal.user_id,
                        "event_name": "http.request.completed",
                        "outcome": (
                            "denied" if status_code in (401, 403) else "completed"
                        ),
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                    },
                )
            return response
        finally:
            route = request.scope.get("route")
            route_path = getattr(route, "path", "unmatched")
            route_label = route_path if len(route_path) <= 160 else "oversized"
            method = (
                request.method
                if request.method
                in {
                    "GET",
                    "POST",
                    "PUT",
                    "PATCH",
                    "DELETE",
                    "OPTIONS",
                    "HEAD",
                }
                else "OTHER"
            )
            HTTP_REQUESTS.labels(
                route=route_label,
                method=method,
                status_class=f"{status_code // 100}xx",
            ).inc()
            HTTP_DURATION.labels(route=route_label, method=method).observe(
                perf_counter() - started
            )
            HTTP_IN_PROGRESS.dec()
            CORRELATION_ID.reset(context_token)

    @app.get("/internal/metrics", include_in_schema=False)
    async def internal_metrics(request: Request):
        if not _authorized(request.headers.get("Authorization"), token):
            return PlainTextResponse("Unauthorized", status_code=401)
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    FastAPIInstrumentor.instrument_app(
        app,
        excluded_urls="health,ready,internal/metrics",
    )


class _MetricsHandler(BaseHTTPRequestHandler):
    token = ""

    def do_GET(self):
        if self.path != "/internal/metrics" or not _authorized(
            self.headers.get("Authorization"), self.token
        ):
            self.send_response(404 if self.path != "/internal/metrics" else 401)
            self.end_headers()
            return
        body = generate_latest()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPE_LATEST)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


def start_worker_metrics_server() -> ThreadingHTTPServer | None:
    if not settings.observability_enabled:
        return None
    token = _metrics_token()
    if not token:
        raise RuntimeError(
            "Metrics bearer token is required when observability is enabled"
        )
    handler = type("WorkerMetricsHandler", (_MetricsHandler,), {"token": token})
    server = ThreadingHTTPServer(
        (settings.worker_metrics_host, settings.worker_metrics_port), handler
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def configure_worker_observability() -> ThreadingHTTPServer | None:
    if not settings.observability_enabled:
        return None
    LOG_SERVICE_NAME.set("orvion-worker")
    configure_logging()
    configure_tracing("orvion-worker")
    return start_worker_metrics_server()
