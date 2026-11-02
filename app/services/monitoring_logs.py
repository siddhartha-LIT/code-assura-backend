"""Tenant-safe bounded queries over the private Loki API."""

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx

from app.schemas.monitoring import (
    MonitoringAvailability,
    MonitoringLogEntry,
    MonitoringLogPage,
    MonitoringWindow,
)

MAX_LOG_WINDOW = timedelta(days=7)
SAFE_TEXT = re.compile(r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]{0,256}$")
SECRET = re.compile(
    r"(?i)(authorization|password|secret|token|cookie|api[_-]?key)"
    r"([\s=:]+)([^\s,;]+)"
)


def log_window(
    start: datetime | None, end: datetime | None
) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    resolved_end = (end or now).astimezone(UTC)
    resolved_start = (start or resolved_end - timedelta(hours=1)).astimezone(UTC)
    if start is not None and start.tzinfo is None:
        raise ValueError("log start must include a timezone")
    if end is not None and end.tzinfo is None:
        raise ValueError("log end must include a timezone")
    if resolved_start >= resolved_end:
        raise ValueError("log start must be before end")
    if resolved_end - resolved_start > MAX_LOG_WINDOW:
        raise ValueError("log time range cannot exceed 7 days")
    if resolved_end > now + timedelta(minutes=5):
        raise ValueError("log end cannot be in the future")
    return resolved_start, resolved_end


def _quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _selector(labels: dict[str, str]) -> str:
    return "{" + ",".join(
        f"{name}={_quoted(value)}" for name, value in sorted(labels.items())
    ) + "}"


def _optional_filters(
    selector: str, text: str | None, severity: str | None
) -> str:
    query = selector
    if severity:
        query += f" | json | severity={_quoted(severity.upper())}"
    if text:
        query += f" |= {_quoted(text)}"
    return query


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


class LokiLogQueryService:
    def __init__(self, client: httpx.Client, base_url: str | None) -> None:
        self._client = client
        self._base_url = (base_url or "").rstrip("/")

    async def search(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        projects,
        pipelines,
        start: datetime,
        end: datetime,
        limit: int,
        cursor: int | None = None,
        environment: str | None = None,
        component_id: UUID | None = None,
        text: str | None = None,
        severity: str | None = None,
    ) -> MonitoringLogPage:
        projects.get_for_organization(project_id, organization_id)
        if text and not SAFE_TEXT.fullmatch(text):
            raise ValueError("log text filter contains unsupported characters")
        if not self._base_url:
            return self._page(
                [], start, end, limit, None, "UNAVAILABLE", "Loki is not configured"
            )
        project_pipelines, _ = pipelines.list(project_id, 0, 1000)
        queries = [
            _optional_filters(
                _selector(
                    {
                        "organization_id": str(organization_id),
                        "project_id": str(project_id),
                        **({"environment": environment} if environment else {}),
                        **(
                            {"component_id": str(component_id)}
                            if component_id
                            else {}
                        ),
                    }
                ),
                text,
                severity,
            )
        ]
        pipeline_ids = [str(item.id) for item in project_pipelines]
        if pipeline_ids:
            regex = "(" + "|".join(re.escape(item) for item in pipeline_ids) + ")"
            selector = "{" + f"pipeline_id=~{_quoted(regex)}"
            if environment:
                selector += f",environment={_quoted(environment)}"
            if component_id:
                selector += f",component_id={_quoted(str(component_id))}"
            selector += "}"
            queries.append(_optional_filters(selector, text, severity))
        resolved_end_ns = min(
            int(end.timestamp() * 1_000_000_000),
            cursor if cursor is not None else 2**63 - 1,
        )
        try:
            responses = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        self._query,
                        query,
                        int(start.timestamp() * 1_000_000_000),
                        resolved_end_ns,
                        limit + 1,
                    )
                    for query in queries
                )
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return self._page(
                [],
                start,
                end,
                limit,
                None,
                "UNAVAILABLE",
                "Private Loki query failed safely",
            )
        entries = self._entries(responses)
        entries.sort(key=lambda item: item[0], reverse=True)
        deduplicated: list[tuple[int, MonitoringLogEntry]] = []
        seen: set[tuple[int, str, str | None]] = set()
        for timestamp_ns, item in entries:
            key = (
                timestamp_ns,
                item.message,
                str(item.run_id) if item.run_id else None,
            )
            if key not in seen:
                seen.add(key)
                deduplicated.append((timestamp_ns, item))
        has_more = len(deduplicated) > limit
        selected = deduplicated[:limit]
        next_cursor = selected[-1][0] - 1 if has_more and selected else None
        return self._page(
            [item for _, item in selected],
            start,
            end,
            limit,
            next_cursor,
            "AVAILABLE",
            None,
        )

    def _query(self, query: str, start: int, end: int, limit: int) -> dict:
        response = self._client.get(
            f"{self._base_url}/loki/api/v1/query_range",
            params={
                "query": query,
                "start": str(start),
                "end": str(end),
                "limit": str(limit),
                "direction": "backward",
            },
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            raise ValueError("Loki query was not successful")
        return payload

    @staticmethod
    def _entries(payloads: list[dict]) -> list[tuple[int, MonitoringLogEntry]]:
        entries: list[tuple[int, MonitoringLogEntry]] = []
        for payload in payloads:
            for stream in payload.get("data", {}).get("result", []):
                labels = stream.get("stream", {})
                for timestamp, message in stream.get("values", []):
                    timestamp_ns = int(timestamp)
                    parsed = {}
                    try:
                        candidate = json.loads(message)
                        parsed = candidate if isinstance(candidate, dict) else {}
                    except json.JSONDecodeError:
                        pass
                    content = str(parsed.get("message", message))[:65_536]
                    entries.append(
                        (
                            timestamp_ns,
                            MonitoringLogEntry(
                                timestamp=datetime.fromtimestamp(
                                    timestamp_ns / 1_000_000_000, UTC
                                ),
                                message=SECRET.sub(r"\1\2[REDACTED]", content),
                                service=labels.get("service_name")
                                or parsed.get("service"),
                                environment=labels.get("environment")
                                or parsed.get("environment"),
                                component_id=_uuid(
                                    labels.get("component_id")
                                    or parsed.get("component_id")
                                ),
                                pipeline_id=_uuid(
                                    labels.get("pipeline_id")
                                    or parsed.get("pipeline_id")
                                ),
                                run_id=_uuid(
                                    labels.get("run_id") or parsed.get("run_id")
                                ),
                                step_id=labels.get("step_id")
                                or parsed.get("step_id"),
                                stream=labels.get("stream") or parsed.get("stream"),
                                severity=labels.get("severity")
                                or parsed.get("severity"),
                                correlation_id=parsed.get("correlation_id"),
                                trace_id=parsed.get("trace_id"),
                                span_id=parsed.get("span_id"),
                            ),
                        )
                    )
        return entries

    @staticmethod
    def _page(items, start, end, limit, cursor, state, reason):
        return MonitoringLogPage(
            items=items,
            limit=limit,
            next_cursor=cursor,
            window=MonitoringWindow(start=start, end=end),
            availability=MonitoringAvailability(
                state=state,
                reason=reason,
                source="self_hosted_loki" if state == "AVAILABLE" else None,
                observed_at=datetime.now(UTC) if state == "AVAILABLE" else None,
            ),
        )
