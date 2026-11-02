import pytest

from app.core.exceptions import OperationNotReadyError
from app.services.performance_service import PerformanceService


def test_threshold_evaluation_reports_each_real_metric() -> None:
    results = PerformanceService._evaluate(
        {"p95_ms": 420, "p99_ms": 850, "error_rate": 0.02, "throughput": 91},
        {"p95_ms": 500, "p99_ms": 900, "max_error_rate": 0.01, "min_throughput": 80},
    )
    assert [item["metric"] for item in results] == [
        "p95_ms",
        "p99_ms",
        "error_rate",
        "throughput",
    ]
    assert [item["passed"] for item in results] == [True, True, False, True]


def test_target_validation_is_https_and_allowlist_fail_closed() -> None:
    service = PerformanceService(None, allowed_hosts=("uat.example.com",))
    service._validate_target("https://uat.example.com/health")
    with pytest.raises(OperationNotReadyError):
        service._validate_target("http://uat.example.com/health")
    with pytest.raises(OperationNotReadyError):
        service._validate_target("https://untrusted.example.com/health")
