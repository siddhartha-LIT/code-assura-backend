from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth.flow import LoginResult
from app.auth.routes import create_auth_router
from app.auth.throttle import SqlAuthThrottler, trusted_client_address
from app.db.base import Base
from app.models.identity import AuthThrottleBucketModel


def _request(peer: str, forwarded: str = "") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


def test_forwarded_ip_is_used_only_from_trusted_proxy():
    request = _request("198.51.100.2", "203.0.113.4")
    assert trusted_client_address(request, "127.0.0.1/32") == "198.51.100.2"
    trusted = _request("127.0.0.1", "203.0.113.4, 127.0.0.1")
    assert trusted_client_address(trusted, "127.0.0.1/32") == "203.0.113.4"


def test_shared_throttle_is_atomic_and_expires(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'throttle.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
        execution_options={"schema_translate_map": {"identity": None}},
    )
    Base.metadata.create_all(engine, tables=[AuthThrottleBucketModel.__table__])
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    current = [datetime(2026, 11, 25, tzinfo=UTC)]
    first = SqlAuthThrottler(
        factory, window=timedelta(minutes=1), login_limit=10,
        callback_limit=2, now=lambda: current[0],
    )
    second = SqlAuthThrottler(
        factory, window=timedelta(minutes=1), login_limit=10,
        callback_limit=2, now=lambda: current[0],
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda index: (first if index % 2 else second).check(
                    "login", _request("198.51.100.2")
                ),
                range(20),
            )
        )
    assert results.count(None) == 10
    assert all(value == 60 for value in results if value is not None)
    assert first.check("callback", _request("198.51.100.2")) is None
    current[0] += timedelta(seconds=61)
    assert second.check("login", _request("198.51.100.2")) is None


def test_rate_limit_endpoint_has_safe_429_and_retry_after(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'http.db'}",
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"identity": None}},
    )
    Base.metadata.create_all(engine, tables=[AuthThrottleBucketModel.__table__])
    throttle = SqlAuthThrottler(
        sessionmaker(bind=engine), window=timedelta(minutes=1),
        login_limit=1, callback_limit=1,
    )
    class LoginFlow:
        async def begin_login(self):
            return LoginResult("https://identity.example/authorize", "test-state")

    app = FastAPI()
    app.include_router(create_auth_router(LoginFlow(), throttler=throttle))

    with TestClient(app) as client:
        assert client.get("/auth/login", follow_redirects=False).status_code == 302
        limited = client.get("/auth/login", follow_redirects=False)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
