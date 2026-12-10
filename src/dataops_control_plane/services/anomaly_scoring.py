"""Score each data-quality report and open an incident for a silent data failure."""

import hashlib
import json
from datetime import UTC, datetime

from sqlmodel import Session, select

from dataops_control_plane.domain.models import (
    Incident,
    PipelineReport,
    PipelineRun,
    ProcessedEvent,
)
from dataops_control_plane.services.anomaly_detection import AnomalyDetector, features_from_report
from dataops_control_plane.services.incident_automation import enqueue_incident_automation

ANOMALY_REPORT_TYPE = "anomaly-score"


def score_data_quality_report(
    session: Session,
    run: PipelineRun,
    report: PipelineReport,
    detector: AnomalyDetector,
    *,
    automation_delay_seconds: float = 0.0,
    automation_max_attempts: int = 3,
) -> PipelineReport | None:
    """Store the anomaly score of a report; an anomalous batch becomes an incident.

    A batch can pass every rule and still be wrong. When the model isolates it, the run is
    treated like a failed test: an incident is opened (if the run has none) and the
    automation loop analyses it, which typically quarantines the batch.
    """
    features = features_from_report(report.payload)
    if not features:
        return None
    result = detector.score(features)
    payload = result.to_payload() | {"data_quality_report_id": str(report.id)}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    existing = session.exec(
        select(PipelineReport).where(
            PipelineReport.pipeline_run_id == run.id,
            PipelineReport.report_type == ANOMALY_REPORT_TYPE,
            PipelineReport.checksum == checksum,
        )
    ).one_or_none()
    if existing is not None:
        return existing
    now = datetime.now(UTC)
    stored = PipelineReport(
        pipeline_run_id=run.id,
        report_type=ANOMALY_REPORT_TYPE,
        source_uri=f"dataops://runs/{run.id}/reports/anomaly-score",
        checksum=checksum,
        payload=payload,
        received_at=now,
    )
    session.add(stored)
    if result.is_anomaly:
        _ensure_anomaly_incident(
            session,
            run,
            stored,
            delay_seconds=automation_delay_seconds,
            max_attempts=automation_max_attempts,
        )
    session.commit()
    session.refresh(stored)
    return stored


def _ensure_anomaly_incident(
    session: Session,
    run: PipelineRun,
    report: PipelineReport,
    *,
    delay_seconds: float,
    max_attempts: int,
) -> None:
    if session.exec(select(Incident).where(Incident.pipeline_run_id == run.id)).first():
        return  # The failure incident already exists; the score is added as evidence.
    now = datetime.now(UTC)
    trigger = ProcessedEvent(
        event_id=f"anomaly:{report.id}",
        pipeline_run_id=run.id,
        received_at=now,
    )
    session.add(trigger)
    # The models declare no relationship, so one flush may insert the incident before the
    # event it references; PostgreSQL then rejects the foreign key.
    session.flush()
    incident = Incident(
        pipeline_run_id=run.id,
        status="OPEN",
        trigger_event_id=trigger.event_id,
        created_at=now,
        updated_at=now,
    )
    session.add(incident)
    enqueue_incident_automation(
        session,
        incident.id,
        trigger="data_anomaly",
        delay_seconds=delay_seconds,
        max_attempts=max_attempts,
    )
