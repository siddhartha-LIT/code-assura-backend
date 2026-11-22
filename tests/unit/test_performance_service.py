from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import OperationNotReadyError
from app.domain.governance import PolicyDecision
from app.models.performance import (
    PerformanceConfigurationModel,
    PerformanceExecutionModel,
)
from app.schemas.performance import PerformanceExecutionWrite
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


class _ReleaseSource:
    def __init__(self, organization_id, project_id, bundle, configuration):
        self.organization_id = organization_id
        self.project_id = project_id
        self.bundle = bundle
        self.configuration = configuration

    def list_bundles(self, organization_id, project_id):
        if (organization_id, project_id) != (
            self.organization_id,
            self.project_id,
        ):
            return ()
        return (self.bundle,)

    def list_configurations(self, organization_id, project_id):
        if (organization_id, project_id) != (
            self.organization_id,
            self.project_id,
        ):
            return ()
        return (self.configuration,)


def _performance_context(tmp_path, component_count=1, max_age=3600):
    engine = create_engine(f"sqlite:///{tmp_path / 'performance.db'}")

    @event.listens_for(engine, "connect")
    def _attach_oltp(dbapi_connection, _connection_record):
        oltp_path = (tmp_path / "performance-oltp.db").as_posix()
        dbapi_connection.execute("ATTACH DATABASE ? AS oltp", (oltp_path,))

    PerformanceConfigurationModel.__table__.create(engine)
    PerformanceExecutionModel.__table__.create(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    organization_id, project_id, bundle_id = uuid4(), uuid4(), uuid4()
    component_ids = tuple(uuid4() for _ in range(component_count))
    digests = {item: f"{index + 1:064x}" for index, item in enumerate(component_ids)}
    now = datetime.now(UTC)
    bundle = SimpleNamespace(
        id=bundle_id,
        created_at=now - timedelta(minutes=10),
        items=tuple(
            SimpleNamespace(component_id=item, image_digest=digests[item])
            for item in component_ids
        ),
    )
    configuration = SimpleNamespace(
        component_ids=component_ids,
        environments=(SimpleNamespace(value="pre_prod"),),
    )
    service = PerformanceService(
        sessions,
        allowed_hosts=("preprod.example.com",),
        evidence_max_age_seconds=max_age,
    )
    service.bind_release_source(
        _ReleaseSource(organization_id, project_id, bundle, configuration)
    )
    config_id = uuid4()
    with sessions() as session:
        session.add(
            PerformanceConfigurationModel(
                id=config_id,
                organization_id=organization_id,
                project_id=str(project_id),
                version=1,
                environment="PRE-PROD",
                engine="k6",
                test_type="Load",
                target_url="https://preprod.example.com/health",
                script_path=None,
                workload={},
                thresholds={},
                blocking=True,
                approval_required=False,
                created_by_user_id=uuid4(),
                created_at=now,
            )
        )
        session.commit()
    return SimpleNamespace(
        service=service,
        sessions=sessions,
        organization_id=organization_id,
        project_id=project_id,
        bundle=bundle,
        component_ids=component_ids,
        digests=digests,
        configuration_id=config_id,
    )


def _binding(context, component_id, digest=None):
    return PerformanceExecutionWrite(
        release_bundle_id=context.bundle.id,
        component_id=component_id,
        environment="PRE-PROD",
        artifact_digest=digest or context.digests[component_id],
    )


def _finish(context, execution_id, *, status="PASSED", finished_at=None):
    with context.sessions() as session:
        row = session.get(PerformanceExecutionModel, execution_id)
        row.status = status
        row.started_at = finished_at or datetime.now(UTC)
        row.finished_at = finished_at or datetime.now(UTC)
        session.commit()


def test_enqueue_validates_exact_bundle_component_environment_and_digest(tmp_path):
    context = _performance_context(tmp_path)
    component_id = context.component_ids[0]
    row = context.service.enqueue(
        context.organization_id,
        context.project_id,
        context.configuration_id,
        _binding(context, component_id),
    )
    assert row.release_bundle_id == context.bundle.id
    assert row.component_id == component_id
    assert row.environment == "pre_prod"
    assert row.artifact_digest == context.digests[component_id]
    with pytest.raises(OperationNotReadyError, match="digest"):
        context.service.enqueue(
            context.organization_id,
            context.project_id,
            context.configuration_id,
            _binding(context, component_id, "f" * 64),
        )


def test_readiness_requires_fresh_pass_for_every_bundle_component(tmp_path):
    context = _performance_context(tmp_path, component_count=2)
    executions = [
        context.service.enqueue(
            context.organization_id,
            context.project_id,
            context.configuration_id,
            _binding(context, component_id),
        )
        for component_id in context.component_ids
    ]
    for row in executions:
        _finish(context, row.id)
    decision, reason, references = context.service.readiness_for_release(
        context.organization_id,
        context.project_id,
        context.bundle.id,
        "pre_prod",
        set(context.component_ids),
    )
    assert decision is PolicyDecision.PASS
    assert reason == "GOV_READINESS_PERFORMANCE_PASSED"
    assert len(references) == 2


def test_readiness_is_tenant_isolated_and_unbound_history_is_unavailable(tmp_path):
    context = _performance_context(tmp_path)
    unbound = context.service.enqueue(
        context.organization_id, context.project_id, context.configuration_id
    )
    _finish(context, unbound.id)
    decision, _, references = context.service.readiness_for_release(
        context.organization_id,
        context.project_id,
        context.bundle.id,
        "pre_prod",
        set(context.component_ids),
    )
    assert decision is PolicyDecision.UNAVAILABLE
    assert references == ()
    decision, _, _ = context.service.readiness_for_release(
        uuid4(),
        context.project_id,
        context.bundle.id,
        "pre_prod",
        set(context.component_ids),
    )
    assert decision is PolicyDecision.UNAVAILABLE


def test_stale_exact_performance_evidence_is_unavailable(tmp_path):
    context = _performance_context(tmp_path, max_age=60)
    component_id = context.component_ids[0]
    row = context.service.enqueue(
        context.organization_id,
        context.project_id,
        context.configuration_id,
        _binding(context, component_id),
    )
    _finish(context, row.id, finished_at=datetime.now(UTC) - timedelta(minutes=5))
    decision, reason, _ = context.service.readiness_for_release(
        context.organization_id,
        context.project_id,
        context.bundle.id,
        "pre_prod",
        {component_id},
    )
    assert decision is PolicyDecision.UNAVAILABLE
    assert reason == "GOV_READINESS_PERFORMANCE_EVIDENCE_UNAVAILABLE"
