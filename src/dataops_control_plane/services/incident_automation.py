"""Incident automation: the closed loop from a failed test to a verified recovery.

failed run -> incident -> evidence -> knowledge index -> Agentic RCA -> policy
           -> automatic recovery (tier 1/2) or human approval (tier 3)
           -> provider re-runs the tests -> verification callback closes the incident

Work is queued as `AutomationJob` rows. A worker thread claims jobs with a lease, so a
restart resumes unfinished work and parallel replicas do not process the same incident.
"""

import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Engine, or_, update
from sqlmodel import Session, select

from dataops_control_plane.domain.models import AutomationJob, Incident, PipelineRun
from dataops_control_plane.services.evidence import EvidenceSource, collect_incident_evidence
from dataops_control_plane.services.pipeline_logs import PipelineLogStore
from dataops_control_plane.services.rca_agent import (
    InsufficientEvidence,
    LLMResponseInvalid,
    LLMUnavailable,
    RCAAgent,
    RCAValidationError,
)
from dataops_control_plane.services.recovery_audit import record_recovery_event
from dataops_control_plane.services.recovery_execution import (
    RecoveryExecutionUnavailable,
    RecoveryExecutor,
    execute_recovery_plan,
)
from dataops_control_plane.services.recovery_policy import (
    AutomationPolicy,
    RecoveryPlanUnavailable,
    create_recovery_plan,
)
from dataops_control_plane.services.retrieval import (
    EmbeddingUnavailable,
    HybridRetriever,
    KnowledgeStoreUnavailable,
)

logger = logging.getLogger(__name__)

ACTOR = "dataops-automation"
ACTIVE_STATUSES = ("QUEUED", "RUNNING")
LEASE = timedelta(minutes=10)
BASE_BACKOFF_SECONDS = 30


class RetryableAutomationError(RuntimeError):
    pass


@dataclass(frozen=True)
class AutomationContext:
    log_store: PipelineLogStore
    evidence_sources: Sequence[EvidenceSource]
    retriever: HybridRetriever
    rca_agent: RCAAgent
    recovery_executor: RecoveryExecutor
    policy: AutomationPolicy


def _now() -> datetime:
    return datetime.now(UTC)


def enqueue_incident_automation(
    session: Session,
    incident_id: UUID,
    *,
    trigger: str,
    delay_seconds: float = 0.0,
    max_attempts: int = 3,
) -> AutomationJob:
    """Queue one automation pass for an incident. The caller commits the session."""
    active = session.exec(
        select(AutomationJob).where(
            AutomationJob.incident_id == incident_id,
            AutomationJob.status.in_(ACTIVE_STATUSES),
        )
    ).first()
    if active is not None:
        return active
    now = _now()
    job = AutomationJob(
        incident_id=incident_id,
        trigger=trigger,
        max_attempts=max_attempts,
        available_at=now + timedelta(seconds=delay_seconds),
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    return job


def latest_automation_job(session: Session, incident_id: UUID) -> AutomationJob | None:
    return session.exec(
        select(AutomationJob)
        .where(AutomationJob.incident_id == incident_id)
        .order_by(AutomationJob.created_at.desc())
    ).first()


def claim_next_job(session: Session, *, now: datetime | None = None) -> AutomationJob | None:
    now = now or _now()
    candidates = session.exec(
        select(AutomationJob)
        .where(
            or_(
                (AutomationJob.status == "QUEUED") & (AutomationJob.available_at <= now),
                (AutomationJob.status == "RUNNING") & (AutomationJob.lease_expires_at < now),
            )
        )
        .order_by(AutomationJob.available_at)
        .limit(5)
    ).all()
    for candidate in candidates:
        job = _try_claim(session, candidate, now)
        if job is not None:
            return job
    return None


def claim_job(session: Session, job_id: UUID) -> AutomationJob | None:
    """Claim one specific queued job, e.g. when an operator asks to run it now."""
    job = session.get(AutomationJob, job_id)
    if job is None or job.status != "QUEUED":
        return None
    return _try_claim(session, job, _now())


def _try_claim(session: Session, candidate: AutomationJob, now: datetime) -> AutomationJob | None:
    claimed = session.execute(
        update(AutomationJob)
        .where(
            AutomationJob.id == candidate.id,
            AutomationJob.status == candidate.status,
            AutomationJob.attempts == candidate.attempts,
        )
        .values(
            status="RUNNING",
            attempts=candidate.attempts + 1,
            lease_expires_at=now + LEASE,
            updated_at=now,
        )
    )
    session.commit()
    if claimed.rowcount == 1:
        job = session.get(AutomationJob, candidate.id)
        if job is not None:
            session.refresh(job)
        return job
    return None


def process_job(session: Session, job: AutomationJob, context: AutomationContext) -> None:
    """Advance one incident as far as policy allows. Never raises for expected failures."""
    incident = session.get(Incident, job.incident_id)
    run = session.get(PipelineRun, incident.pipeline_run_id) if incident is not None else None
    if incident is None or run is None:
        _finish(session, job, "FAILED", error="Incident or pipeline run no longer exists")
        return
    if incident.status in {"RESOLVED", "RECOVERING"}:
        _finish(session, job, "SUCCEEDED")
        return

    try:
        _advance(session, job, incident, run, context)
    except RetryableAutomationError as exc:
        session.rollback()
        _retry_or_fail(session, job, incident, str(exc))
    except Exception as exc:  # noqa: BLE001 - a job failure must not stop the worker
        session.rollback()
        logger.exception("Incident automation failed for incident %s", job.incident_id)
        incident = session.get(Incident, job.incident_id)
        if incident is not None:
            _set_incident_status(session, incident, "ANALYSIS_FAILED")
        _audit(session, job, "AUTOMATION_FAILED", {"error": type(exc).__name__})
        _finish(session, job, "FAILED", error=f"{type(exc).__name__}: {exc}"[:2000])


def _advance(
    session: Session,
    job: AutomationJob,
    incident: Incident,
    run: PipelineRun,
    context: AutomationContext,
) -> None:
    _stage(session, job, "EVIDENCE")
    collected = collect_incident_evidence(
        session, incident, run, context.log_store, context.evidence_sources
    )
    _audit(
        session,
        job,
        "AUTOMATION_EVIDENCE_COLLECTED",
        {
            "evidence_count": collected.evidence_count,
            "warnings": [warning.code for warning in collected.warnings],
        },
    )

    _stage(session, job, "INDEX")
    try:
        context.retriever.index_incident(session, incident)
    except (EmbeddingUnavailable, KnowledgeStoreUnavailable) as exc:
        # The incident summary only enriches future retrieval; RCA can still proceed.
        _audit(session, job, "AUTOMATION_INDEX_SKIPPED", {"reason": type(exc).__name__})

    _stage(session, job, "ANALYZE")
    try:
        analysis = context.rca_agent.analyze(session, incident)
    except InsufficientEvidence as exc:
        session.rollback()
        _set_incident_status(session, incident, "ACTION_REQUIRED")
        _audit(
            session,
            job,
            "AUTOMATION_NEEDS_HUMAN",
            {"reason": "insufficient_evidence", "missing": list(exc.missing_information)},
        )
        _finish(session, job, "NEEDS_HUMAN", error=str(exc))
        return
    except (LLMUnavailable, EmbeddingUnavailable, KnowledgeStoreUnavailable) as exc:
        raise RetryableAutomationError(f"{type(exc).__name__}: {exc}") from exc
    except (LLMResponseInvalid, RCAValidationError) as exc:
        session.rollback()
        _set_incident_status(session, incident, "ANALYSIS_FAILED")
        _audit(session, job, "AUTOMATION_ANALYSIS_FAILED", {"error": type(exc).__name__})
        _finish(session, job, "FAILED", error=f"{type(exc).__name__}: {exc}"[:2000])
        return
    _audit(
        session,
        job,
        "AUTOMATION_RCA_COMPLETED",
        {
            "incident_type": analysis.report.incident_type,
            "confidence": analysis.report.confidence,
            "recommended_action": analysis.report.recommended_action.get("type"),
        },
    )

    _stage(session, job, "POLICY")
    try:
        plan = create_recovery_plan(session, incident, context.policy).plan
    except RecoveryPlanUnavailable as exc:
        _set_incident_status(session, incident, "ACTION_REQUIRED")
        _finish(session, job, "NEEDS_HUMAN", error=str(exc))
        return
    if plan.policy_decision != "AUTO_APPROVED":
        _set_incident_status(session, incident, "ACTION_REQUIRED")
        _audit(
            session,
            job,
            "AUTOMATION_NEEDS_HUMAN",
            {"reason": "policy", "policy_decision": plan.policy_decision},
        )
        _finish(session, job, "NEEDS_HUMAN")
        return

    _stage(session, job, "EXECUTE")
    try:
        execute_recovery_plan(session, incident, plan, context.recovery_executor)
    except RecoveryExecutionUnavailable as exc:
        session.rollback()
        _set_incident_status(session, incident, "ACTION_REQUIRED")
        _audit(session, job, "AUTOMATION_NEEDS_HUMAN", {"reason": "execution", "error": str(exc)})
        _finish(session, job, "NEEDS_HUMAN", error=str(exc))
        return
    _finish(session, job, "SUCCEEDED")


def _retry_or_fail(session: Session, job: AutomationJob, incident: Incident, error: str) -> None:
    job = session.get(AutomationJob, job.id) or job
    if job.attempts >= job.max_attempts:
        _set_incident_status(session, incident, "ANALYSIS_FAILED")
        _audit(session, job, "AUTOMATION_FAILED", {"error": error[:500]})
        _finish(session, job, "FAILED", error=error)
        return
    delay = BASE_BACKOFF_SECONDS * (2 ** max(job.attempts - 1, 0))
    now = _now()
    job.status = "QUEUED"
    job.available_at = now + timedelta(seconds=delay)
    job.lease_expires_at = None
    job.last_error = error[:2000]
    job.updated_at = now
    session.add(job)
    _audit(session, job, "AUTOMATION_RETRY_SCHEDULED", {"delay_seconds": delay})
    session.commit()


def _stage(session: Session, job: AutomationJob, stage: str) -> None:
    job.stage = stage
    job.updated_at = _now()
    session.add(job)
    session.commit()


def _finish(session: Session, job: AutomationJob, status: str, *, error: str | None = None) -> None:
    job = session.get(AutomationJob, job.id) or job
    job.status = status
    job.stage = "DONE"
    job.lease_expires_at = None
    job.last_error = error
    job.updated_at = _now()
    session.add(job)
    session.commit()


def _set_incident_status(session: Session, incident: Incident, status: str) -> None:
    incident = session.get(Incident, incident.id) or incident
    incident.status = status
    incident.updated_at = _now()
    session.add(incident)
    session.commit()


def _audit(session: Session, job: AutomationJob, event_type: str, details: dict) -> None:
    record_recovery_event(
        session,
        incident_id=job.incident_id,
        event_type=event_type,
        actor=ACTOR,
        details={"job_id": str(job.id), **details},
    )
    session.commit()


def run_pending_jobs(engine: Engine, context: AutomationContext, *, limit: int = 20) -> int:
    """Process queued jobs that are due. Returns how many were processed."""
    processed = 0
    while processed < limit:
        with Session(engine) as session:
            job = claim_next_job(session)
            if job is None:
                return processed
            process_job(session, job, context)
        processed += 1
    return processed


class AutomationWorker:
    """Background thread that keeps the automation queue moving."""

    def __init__(self, engine: Engine, context: AutomationContext, *, poll_seconds: float) -> None:
        self._engine = engine
        self._context = context
        self._poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="dataops-automation", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                run_pending_jobs(self._engine, self._context)
            except Exception:  # noqa: BLE001 - keep polling after a database outage
                logger.exception("Automation worker poll failed")
            self._stop.wait(self._poll_seconds)
