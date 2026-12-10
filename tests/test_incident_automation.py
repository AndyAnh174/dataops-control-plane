"""Closed-loop automation: failed run -> evidence -> RCA -> tiered policy -> recovery."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from dataops_control_plane.api.schemas import PipelineEventCreate
from dataops_control_plane.domain.models import (
    AutomationJob,
    Incident,
    PipelineRun,
    RCAReport,
    RecoveryAttempt,
    RecoveryAuditEvent,
    RecoveryPlan,
)
from dataops_control_plane.services.incident_automation import (
    AutomationContext,
    run_pending_jobs,
)
from dataops_control_plane.services.pipeline_events import ingest_pipeline_event
from dataops_control_plane.services.rca_agent import LLMResponseInvalid, LLMUnavailable
from dataops_control_plane.services.recovery_policy import AutomationPolicy

COMMIT = "abc1234def5678"


class NoLogs:
    def search(self, run_id: UUID, *, query, stage, level, limit) -> list:
        return []


class NoopRetriever:
    def index_incident(self, session: Session, incident: Incident) -> None:
        return None


class ScriptedRCAAgent:
    """Stores the RCA report a real agent would produce for the incident."""

    def __init__(self, incident_type: str, action: str, *, confidence: float = 0.9) -> None:
        self.incident_type = incident_type
        self.action = action
        self.confidence = confidence
        self.failures: list[Exception] = []
        self.calls = 0

    def analyze(self, session: Session, incident: Incident):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        parameters = {"scope": "invalid_rows"} if self.action == "QUARANTINE" else {}
        report = RCAReport(
            incident_id=incident.id,
            analysis_status="VALIDATED",
            incident_type=self.incident_type,
            root_cause="Scripted root cause",
            confidence=self.confidence,
            evidence_claims=[{"citation_id": "EVD-1", "claim": "scripted"}],
            knowledge_document_ids=[],
            recommended_action={
                "type": self.action,
                "rationale": "scripted",
                "parameters": parameters,
                "requires_human_approval": True,
            },
            missing_information=[],
            input_checksum=f"{self.calls:064x}",
            model_name="scripted",
            embedding_model="scripted",
            prompt_version="rca-v1",
            graph_trace=["scripted"],
            created_at=datetime.now(UTC),
        )
        incident.status = "ACTION_REQUIRED"
        session.add(report)
        session.add(incident)
        session.commit()

        class Result:
            pass

        result = Result()
        result.report = report
        return result


class RecordingExecutor:
    provider = "github"
    capabilities = frozenset({"RETRY", "QUARANTINE", "ROLLBACK_IMAGE"})

    def __init__(self) -> None:
        self.requests: list[object] = []

    def execute(self, request):
        self.requests.append(request)

        class Dispatch:
            external_reference = f"github:workflow_dispatch:{request.attempt_id}"
            details = {"workflow": "dataops-recovery.yml"}

        return Dispatch()

    def close(self) -> None:
        pass


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _context(agent, executor, *, automatic: bool = True, retry_limit: int = 2):
    return AutomationContext(
        log_store=NoLogs(),
        evidence_sources=[],
        retriever=NoopRetriever(),
        rca_agent=agent,
        recovery_executor=executor,
        policy=AutomationPolicy(automatic_recovery=automatic, retry_limit=retry_limit),
    )


def _fail_run(engine, external_run_id: str = "101") -> UUID:
    event = PipelineEventCreate(
        event_id=f"evt-{external_run_id}",
        event_type="pipeline.completed",
        occurred_at=datetime.now(UTC),
        provider="github",
        project_ref="demo/catalog",
        external_run_id=external_run_id,
        commit_sha=COMMIT,
        branch="main",
        status="FAILED",
        failed_stage="data-quality",
    )
    with Session(engine) as session:
        run, _ = ingest_pipeline_event(session, event)
        return session.exec(select(Incident.id).where(Incident.pipeline_run_id == run.id)).one()


def _state(engine, incident_id: UUID):
    with Session(engine) as session:
        incident = session.get(Incident, incident_id)
        job = session.exec(
            select(AutomationJob).where(AutomationJob.incident_id == incident_id)
        ).one()
        plan = session.exec(
            select(RecoveryPlan).where(RecoveryPlan.incident_id == incident_id)
        ).first()
        attempts = session.exec(
            select(RecoveryAttempt).where(RecoveryAttempt.incident_id == incident_id)
        ).all()
        events = [
            event.event_type
            for event in session.exec(
                select(RecoveryAuditEvent)
                .where(RecoveryAuditEvent.incident_id == incident_id)
                .order_by(RecoveryAuditEvent.created_at)
            )
        ]
        return incident, job, plan, list(attempts), events


def test_failed_run_queues_automation_that_recovers_a_transient_failure(engine) -> None:
    """Catches the gap where a failed run created an incident and then nothing happened."""
    incident_id = _fail_run(engine)
    executor = RecordingExecutor()

    processed = run_pending_jobs(
        engine, _context(ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY"), executor)
    )

    incident, job, plan, attempts, events = _state(engine, incident_id)
    assert processed == 1
    assert job.status == "SUCCEEDED"
    assert plan.policy_decision == "AUTO_APPROVED"
    assert plan.approval_status == "NOT_REQUIRED"
    assert [attempt.status for attempt in attempts] == ["DISPATCHED"]
    assert incident.status == "RECOVERING"
    assert len(executor.requests) == 1
    assert "AUTOMATION_RCA_COMPLETED" in events
    assert "EXECUTION_DISPATCHED" in events


def test_bad_data_is_quarantined_automatically(engine) -> None:
    """Catches data-quality failures waiting for a person when quarantine is the remedy."""
    incident_id = _fail_run(engine)

    run_pending_jobs(
        engine, _context(ScriptedRCAAgent("MISSING_VALUES", "QUARANTINE"), RecordingExecutor())
    )

    _, job, plan, attempts, _ = _state(engine, incident_id)
    assert job.status == "SUCCEEDED"
    assert plan.action_type == "QUARANTINE"
    assert plan.policy_decision == "AUTO_APPROVED"
    assert len(attempts) == 1


def test_rollback_always_waits_for_human_approval(engine) -> None:
    """Catches a high-risk production rollback running without a person."""
    incident_id = _fail_run(engine)
    executor = RecordingExecutor()

    run_pending_jobs(engine, _context(ScriptedRCAAgent("IMAGE_CRASH", "ROLLBACK_IMAGE"), executor))

    incident, job, plan, attempts, events = _state(engine, incident_id)
    assert job.status == "NEEDS_HUMAN"
    assert plan.approval_status == "PENDING" or plan.policy_decision == "DENIED"
    assert attempts == []
    assert executor.requests == []
    assert incident.status == "ACTION_REQUIRED"
    assert "AUTOMATION_NEEDS_HUMAN" in events


def test_disabled_automatic_recovery_requires_approval_for_every_action(engine) -> None:
    """Catches the automatic tier ignoring the operator's opt-out switch."""
    incident_id = _fail_run(engine)
    executor = RecordingExecutor()

    run_pending_jobs(
        engine,
        _context(ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY"), executor, automatic=False),
    )

    _, job, plan, attempts, _ = _state(engine, incident_id)
    assert job.status == "NEEDS_HUMAN"
    assert plan.policy_decision == "REQUIRE_APPROVAL"
    assert attempts == []


def test_automatic_retries_are_bounded_per_commit(engine) -> None:
    """Catches an endless retry loop when every re-run of the same commit fails again."""
    executor = RecordingExecutor()
    agent = ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY")
    decisions = []
    for run_number in ("201", "202", "203"):
        incident_id = _fail_run(engine, run_number)
        run_pending_jobs(engine, _context(agent, executor, retry_limit=2))
        decisions.append(_state(engine, incident_id)[2].policy_decision)

    assert decisions == ["AUTO_APPROVED", "AUTO_APPROVED", "REQUIRE_APPROVAL"]
    assert len(executor.requests) == 2


def test_unavailable_model_is_retried_with_backoff_then_marked_failed(engine) -> None:
    """Catches an LLM outage leaving the incident stuck in ANALYZING forever."""
    incident_id = _fail_run(engine)
    agent = ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY")
    agent.failures = [LLMUnavailable("down"), LLMUnavailable("down"), LLMUnavailable("down")]
    context = _context(agent, RecordingExecutor())

    run_pending_jobs(engine, context)
    _, job, _, _, _ = _state(engine, incident_id)
    assert job.status == "QUEUED"
    assert job.attempts == 1
    for _ in range(2):
        with Session(engine) as session:
            queued = session.get(AutomationJob, job.id)
            queued.available_at = datetime.now(UTC) - timedelta(seconds=1)
            session.add(queued)
            session.commit()
        run_pending_jobs(engine, context)

    incident, job, plan, _, events = _state(engine, incident_id)
    assert job.status == "FAILED"
    assert job.attempts == 3
    assert incident.status == "ANALYSIS_FAILED"
    assert plan is None
    assert events.count("AUTOMATION_RETRY_SCHEDULED") == 2


def test_rejected_model_output_is_a_terminal_analysis_failure(engine) -> None:
    """Catches the readiness P1: a 422 RCA left the incident looking like it was analyzing."""
    incident_id = _fail_run(engine)
    agent = ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY")
    agent.failures = [LLMResponseInvalid("not JSON")]

    run_pending_jobs(engine, _context(agent, RecordingExecutor()))

    incident, job, _, _, events = _state(engine, incident_id)
    assert job.status == "FAILED"
    assert "LLMResponseInvalid" in job.last_error
    assert incident.status == "ANALYSIS_FAILED"
    assert "AUTOMATION_ANALYSIS_FAILED" in events


def test_job_abandoned_by_a_crashed_worker_is_resumed(engine) -> None:
    """Catches work lost on restart: an expired lease must be claimable again."""
    incident_id = _fail_run(engine)
    with Session(engine) as session:
        job = session.exec(select(AutomationJob)).one()
        job.status = "RUNNING"
        job.attempts = 1
        job.lease_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.add(job)
        session.commit()

    processed = run_pending_jobs(
        engine, _context(ScriptedRCAAgent("SOURCE_TIMEOUT", "RETRY"), RecordingExecutor())
    )

    _, job, _, _, _ = _state(engine, incident_id)
    assert processed == 1
    assert job.status == "SUCCEEDED"
    assert job.attempts == 2


def test_run_without_failure_does_not_queue_automation(engine) -> None:
    with Session(engine) as session:
        ingest_pipeline_event(
            session,
            PipelineEventCreate(
                event_id="evt-ok",
                event_type="pipeline.completed",
                occurred_at=datetime.now(UTC),
                provider="github",
                project_ref="demo/catalog",
                external_run_id="ok",
                commit_sha=COMMIT,
                branch="main",
                status="SUCCESS",
            ),
        )
        assert session.exec(select(AutomationJob)).all() == []
        assert session.exec(select(PipelineRun)).one().status == "SUCCESS"
