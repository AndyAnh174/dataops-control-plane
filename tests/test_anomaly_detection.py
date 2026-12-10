"""Data-quality anomaly model: training, explanation, safe loading and incident creation."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from dataops_control_plane.domain.models import (
    AutomationJob,
    Evidence,
    Incident,
    PipelineReport,
    PipelineRun,
)
from dataops_control_plane.main import create_app
from dataops_control_plane.services.anomaly_detection import (
    CARD_FILE,
    MODEL_FILE,
    AnomalyDetector,
    AnomalyModelUnavailable,
    features_from_report,
)
from dataops_control_plane.services.evidence import collect_incident_evidence


def _normal(rng: np.random.Generator) -> dict[str, float]:
    return {
        "row_count": float(rng.normal(600, 40)),
        "null_rate.price": float(abs(rng.normal(0.004, 0.002))),
        "duplicate_rate.sku": 0.0,
        "log_price.mean": float(rng.normal(5.1, 0.03)),
    }


@pytest.fixture(scope="module")
def detector() -> AnomalyDetector:
    rng = np.random.default_rng(7)
    return AnomalyDetector.train(
        [_normal(rng) for _ in range(300)],
        calibration_rows=[_normal(rng) for _ in range(200)],
        fpr_budget=0.02,
        version="test-model",
    )


def test_detector_flags_a_batch_that_passes_rules_and_explains_why(detector) -> None:
    """Catches a detector that cannot see a truncated catalogue or cannot explain it."""
    rng = np.random.default_rng(11)
    truncated = _normal(rng) | {"row_count": 330.0}  # still above a 100-row rule
    duplicated = _normal(rng) | {"duplicate_rate.sku": 0.03}  # below a 5 % rule

    volume = detector.score(truncated)
    duplicates = detector.score(duplicated)
    normal = detector.score(_normal(rng))

    assert volume.is_anomaly and volume.contributions[0].feature == "row_count"
    assert duplicates.is_anomaly and "robust_z" in duplicates.triggered_by
    assert duplicates.contributions[0].feature == "duplicate_rate.sku"
    assert not normal.is_anomaly


def test_false_positive_rate_on_unseen_normal_batches_respects_the_budget(detector) -> None:
    """Catches a threshold that would page operators for ordinary day-to-day variation."""
    rng = np.random.default_rng(99)
    flags = detector.predict([_normal(rng) for _ in range(1000)])["hybrid"]

    assert flags.mean() <= 0.05


def test_saved_model_loads_and_a_swapped_model_file_is_rejected(detector, tmp_path: Path) -> None:
    """Catches loading a pickle that does not match its model card."""
    detector.save(tmp_path / "model")
    loaded = AnomalyDetector.load(tmp_path / "model")
    assert loaded.card.version == "test-model"
    assert loaded.score({"row_count": 330.0}).is_anomaly

    (tmp_path / "model" / MODEL_FILE).write_bytes(b"not the trained model")
    with pytest.raises(AnomalyModelUnavailable):
        AnomalyDetector.load(tmp_path / "model")
    assert (tmp_path / "model" / CARD_FILE).exists()


def test_features_come_from_profile_and_row_count() -> None:
    payload = {"dataset": {"row_count": 12, "columns": ["a"]}, "profile": {"null_rate.a": 0.5}}

    assert features_from_report(payload) == {"row_count": 12.0, "null_rate.a": 0.5}


class NoLogs:
    def append(self, documents):
        raise NotImplementedError

    def search(self, run_id, *, query, stage, level, limit):
        return []


@pytest.fixture
def client(detector) -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    # Enforce foreign keys like PostgreSQL does: an incident whose trigger event is written
    # after it passes on default SQLite and fails in production.
    event.listen(
        engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON")
    )
    with TestClient(
        create_app(
            engine=engine, log_store=NoLogs(), evidence_sources=[], anomaly_detector=detector
        ),
        base_url="https://testserver",
    ) as test_client:
        yield test_client


def _successful_run(client: TestClient, run_number: str) -> str:
    return client.post(
        "/api/v1/events/pipeline",
        json={
            "event_id": f"evt-{run_number}",
            "event_type": "pipeline.completed",
            "occurred_at": "2026-12-10T08:00:00Z",
            "provider": "jenkins",
            "project_ref": "banthuoc/catalog-import",
            "external_run_id": run_number,
            "commit_sha": "abc1234def",
            "branch": "main",
            "status": "SUCCESS",
        },
    ).json()["run_id"]


def _report(row_count: int, duplicate_rate: float) -> dict[str, object]:
    return {
        "schema_version": "1.1",
        "contract": {"name": "banthuoc-catalog", "version": "1"},
        "scenario": "none",
        "success": True,
        "summary": {"checks": 1, "passed": 1, "failed": 0},
        "checks": [
            {
                "id": "volume.min_rows",
                "dimension": "volume",
                "success": True,
                "expectation": "expect_table_row_count_to_be_at_least",
                "expected": 100,
                "observed": row_count,
            }
        ],
        "dataset": {"row_count": row_count, "columns": ["sku", "price"]},
        "generated_at": datetime.now(UTC).isoformat(),
        "profile": {
            "null_rate.price": 0.004,
            "duplicate_rate.sku": duplicate_rate,
            "log_price.mean": 5.1,
        },
    }


def test_silent_bad_batch_on_a_green_run_opens_an_incident(client: TestClient) -> None:
    """Catches the core gap: every test passed, the batch is wrong, nobody is told."""
    run_id = _successful_run(client, "501")

    response = client.post(
        f"/api/v1/runs/{run_id}/reports/data-quality", json=_report(600, duplicate_rate=0.03)
    )

    assert response.status_code == 202
    assert response.json()["anomaly"]["is_anomaly"] is True  # the pipeline can gate on it
    with Session(client.app.state.engine) as session:
        incident = session.exec(select(Incident)).one()
        job = session.exec(select(AutomationJob)).one()
        score = session.exec(
            select(PipelineReport).where(PipelineReport.report_type == "anomaly-score")
        ).one()
        evidence = collect_incident_evidence(
            session, incident, session.get(PipelineRun, incident.pipeline_run_id), NoLogs()
        )
        evidence_types = {
            item.evidence_type
            for item in session.exec(select(Evidence).where(Evidence.incident_id == incident.id))
        }
        assert evidence.evidence_count >= 3
        assert "ANOMALY_SCORE" in evidence_types
        assert str(incident.pipeline_run_id) == run_id
        assert job.trigger == "data_anomaly"
        assert score.payload["is_anomaly"] is True
        assert score.payload["contributions"][0]["feature"] == "duplicate_rate.sku"


def test_normal_batch_is_scored_without_an_incident(client: TestClient) -> None:
    run_id = _successful_run(client, "502")

    client.post(
        f"/api/v1/runs/{run_id}/reports/data-quality", json=_report(600, duplicate_rate=0.0)
    )

    with Session(client.app.state.engine) as session:
        assert session.exec(select(Incident)).all() == []
        score = session.exec(
            select(PipelineReport).where(PipelineReport.report_type == "anomaly-score")
        ).one()
    assert score.payload["is_anomaly"] is False
