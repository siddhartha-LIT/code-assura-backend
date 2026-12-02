"""PostgreSQL-backed, bounded authentication request throttling."""

import hashlib
import ipaddress
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Network, IPv6Network

from fastapi import Request
from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.identity import AuthThrottleBucketModel


def trusted_client_address(request: Request, trusted_proxy_cidrs: str) -> str:
    """Trust forwarded addresses only when the direct peer is configured as trusted."""
    peer = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(peer)
        trusted: tuple[IPv4Network | IPv6Network, ...] = tuple(
            ipaddress.ip_network(item.strip(), strict=False)
            for item in trusted_proxy_cidrs.split(",")
            if item.strip()
        )
    except ValueError:
        return peer or "unknown"
    if not any(address in network for network in trusted):
        return address.compressed
    forwarded = request.headers.get("X-Forwarded-For", "")
    if not forwarded or len(forwarded) > 1024:
        return address.compressed
    try:
        chain = [ipaddress.ip_address(item.strip()) for item in forwarded.split(",")]
    except ValueError:
        return address.compressed
    for candidate in reversed(chain):
        if not any(candidate in network for network in trusted):
            return candidate.compressed
    return chain[0].compressed


class SqlAuthThrottler:
    """Atomic fixed-window buckets shared by all API replicas."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        window: timedelta,
        login_limit: int,
        callback_limit: int,
        trusted_proxy_cidrs: str = "",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if window.total_seconds() <= 0 or login_limit <= 0 or callback_limit <= 0:
            raise ValueError("Authentication throttle limits must be positive")
        self._session_factory = session_factory
        self._window = window
        self._limits = {"login": login_limit, "callback": callback_limit}
        self._trusted_proxy_cidrs = trusted_proxy_cidrs
        self._now = now
        # Fail at startup for invalid trusted-proxy configuration.
        for item in trusted_proxy_cidrs.split(","):
            if item.strip():
                ipaddress.ip_network(item.strip(), strict=False)

    def check(self, scope: str, request: Request) -> int | None:
        """Return Retry-After seconds when denied, otherwise None."""
        limit = self._limits[scope]
        now = self._now()
        address = trusted_client_address(request, self._trusted_proxy_cidrs)
        key = hashlib.sha256(f"{scope}:{address}".encode()).hexdigest()
        with self._session_factory() as session:
            # An indexed cleanup bounds storage without a separate scheduler.
            session.execute(
                delete(AuthThrottleBucketModel).where(
                    AuthThrottleBucketModel.window_expires_at <= now,
                    AuthThrottleBucketModel.bucket_key != key,
                )
            )
            insert = (
                sqlite_insert(AuthThrottleBucketModel)
                if session.get_bind().dialect.name == "sqlite"
                else postgres_insert(AuthThrottleBucketModel)
            )
            expired = AuthThrottleBucketModel.window_expires_at <= now
            statement = insert.values(
                bucket_key=key,
                request_count=1,
                window_started_at=now,
                window_expires_at=now + self._window,
            ).on_conflict_do_update(
                index_elements=[AuthThrottleBucketModel.bucket_key],
                set_={
                    "request_count": case(
                        (expired, 1),
                        else_=AuthThrottleBucketModel.request_count + 1,
                    ),
                    "window_started_at": case(
                        (expired, now),
                        else_=AuthThrottleBucketModel.window_started_at,
                    ),
                    "window_expires_at": case(
                        (expired, now + self._window),
                        else_=AuthThrottleBucketModel.window_expires_at,
                    ),
                },
            ).returning(
                AuthThrottleBucketModel.request_count,
                AuthThrottleBucketModel.window_expires_at,
            )
            count, expires_at = session.execute(statement).one()
            session.commit()
        if count <= limit:
            return None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return max(1, math.ceil((expires_at - now).total_seconds()))
