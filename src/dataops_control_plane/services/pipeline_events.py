from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlmodel import Session, select

from dataops_control_plane.api.schemas import PipelineEventCreate
from dataops_control_plane.domain.models import Incident, PipelineRun, ProcessedEvent
from dataops_control_plane.services.incident_automation import enqueue_incident_automation


class PipelineRunOwnershipConflict(ValueError):
    pass


class InvalidPipelineTransition(ValueError):
    def __init__(self, current_status: str, next_status: str) -> None:
        super().__init__(f"Invalid pipeline status transition: {current_status} -> {next_status}")


def ensure_valid_transition(current_status: str, next_status: str) -> None:
    allowed_transitions = {
        "RUNNING": {"RUNNING", "SUCCESS", "FAILED", "CANCELED"},
        "SUCCESS": {"SUCCESS"},
        "FAILED": {"FAILED"},
        "CANCELED": {"CANCELED"},
    }
    if next_status not in allowed_transitions[current_status]:
        raise InvalidPipelineTransition(current_status, next_status)


@dataclass(frozen=True)
class AutomationSchedule:
    delay_seconds: float = 0.0
    max_attempts: int = 3


def create_pipeline_run(
    session: Session,
    event: PipelineEventCreate,
    project_id: UUID | None = None,
    automation: AutomationSchedule | None = None,
) -> PipelineRun:
    run = PipelineRun(
        project_id=project_id,
        provider=event.provider,
        project_ref=event.project_ref,
        external_run_id=event.external_run_id,
        attempt=event.attempt,
        commit_sha=event.commit_sha,
        branch=event.branch,
        status=event.status.value,
        failed_stage=event.failed_stage,
        last_event_at=event.occurred_at,
    )
    session.add(run)
    session.add(
        ProcessedEvent(
            event_id=event.event_id,
            pipeline_run_id=run.id,
            received_at=datetime.now(UTC),
        )
    )
    ensure_incident_for_failed_run(session, run, event, automation)
    session.commit()
    session.refresh(run)
    return run


def ensure_incident_for_failed_run(
    session: Session,
    run: PipelineRun,
    event: PipelineEventCreate,
    automation: AutomationSchedule | None = None,
) -> None:
    if event.status.value != "FAILED":
        return

    statement = select(Incident).where(Incident.pipeline_run_id == run.id)
    if session.exec(statement).one_or_none() is not None:
        return

    now = datetime.now(UTC)
    incident = Incident(
        pipeline_run_id=run.id,
        status="OPEN",
        trigger_event_id=event.event_id,
        created_at=now,
        updated_at=now,
    )
    session.add(incident)
    schedule = automation or AutomationSchedule()
    enqueue_incident_automation(
        session,
        incident.id,
        trigger="pipeline_failed",
        delay_seconds=schedule.delay_seconds,
        max_attempts=schedule.max_attempts,
    )


def ingest_pipeline_event(
    session: Session,
    event: PipelineEventCreate,
    project_id: UUID | None = None,
    automation: AutomationSchedule | None = None,
) -> tuple[PipelineRun, bool]:
    processed_event = session.get(ProcessedEvent, event.event_id)
    if processed_event is not None:
        existing_run = cast(PipelineRun, session.get(PipelineRun, processed_event.pipeline_run_id))
        if project_id is not None and existing_run.project_id != project_id:
            raise PipelineRunOwnershipConflict("Pipeline run belongs to another project")
        return existing_run, True

    statement = select(PipelineRun).where(
        PipelineRun.provider == event.provider,
        PipelineRun.project_ref == event.project_ref,
        PipelineRun.external_run_id == event.external_run_id,
        PipelineRun.attempt == event.attempt,
    )
    run = session.exec(statement).one_or_none()
    if run is None:
        return create_pipeline_run(session, event, project_id, automation), False

    # Ownership is fixed when the run is created. An orphan run (its project was deleted,
    # or it arrived before any registration) is never re-homed by a later event: that
    # would hand its incidents and evidence to whoever registers the repository next.
    if project_id is not None and run.project_id != project_id:
        raise PipelineRunOwnershipConflict("Pipeline run belongs to another project")
    ensure_valid_transition(run.status, event.status.value)
    run.status = event.status.value
    run.failed_stage = event.failed_stage
    run.last_event_at = event.occurred_at
    session.add(run)
    session.add(
        ProcessedEvent(
            event_id=event.event_id,
            pipeline_run_id=run.id,
            received_at=datetime.now(UTC),
        )
    )
    ensure_incident_for_failed_run(session, run, event, automation)
    session.commit()
    session.refresh(run)
    return run, False
