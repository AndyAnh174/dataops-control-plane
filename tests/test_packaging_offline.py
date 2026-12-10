"""What another team needs to adopt the platform: the CI client, offline mode, webhook recovery,
and one anomaly model per project."""

import csv
import hashlib
import hmac
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID

import httpx
import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from dataops_control_plane.agent import dataops_cli
from dataops_control_plane.api.schemas import DataQualityReportCreate
from dataops_control_plane.config import Settings
from dataops_control_plane.domain.models import Incident
from dataops_control_plane.main import build_recovery_executor, create_app
from dataops_control_plane.services.ai_providers import create_rca_client
from dataops_control_plane.services.anomaly_detection import AnomalyDetector
from dataops_control_plane.services.anomaly_models import AnomalyModelRegistry
from dataops_control_plane.services.recovery_execution import RecoveryRequest, executor_for_run
from dataops_control_plane.services.rules_rca import RuleBasedRCAClient

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "examples" / "banthuoc-catalog.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(ROOT / "benchmark" / "anomaly"))
from simulate import inject, normal_rows  # noqa: E402


def _write_csv(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_cli_profile_writes_a_valid_report_and_fails_on_broken_rules(tmp_path, monkeypatch):
    """Catches a CI client whose report the platform would reject, or that lets bad data pass."""
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "data.json"
    config.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    rng = np.random.default_rng(1)
    good = _write_csv(tmp_path / "good.csv", normal_rows(rng))
    drifted = _write_csv(tmp_path / "drift.csv", inject(rng, normal_rows(rng), "schema_drift"))

    ok = dataops_cli.main(["profile", str(good), "--config", str(config), "--out", "good.json"])
    bad = dataops_cli.main(["profile", str(drifted), "--config", str(config), "--out", "bad.json"])

    report = DataQualityReportCreate.model_validate_json((tmp_path / "good.json").read_bytes())
    assert ok == 0 and bad == 1
    assert report.profile["zero_rate.price"] == 0.0
    assert set(report.profile) | {"row_count"} >= {"duplicate_rate.sku", "entropy.category"}


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"JOB_NAME": "catalog", "BUILD_NUMBER": "7", "GIT_COMMIT": "a" * 40}, "catalog#7"),
        ({"CI_PROJECT_PATH": "g/p", "CI_PIPELINE_ID": "99", "CI_COMMIT_SHA": "b" * 40}, "g/p#99"),
        ({"GITHUB_WORKFLOW": "ci", "GITHUB_RUN_ID": "5", "GITHUB_SHA": "c" * 40}, "ci#5"),
    ],
)
def test_cli_reads_the_run_identity_of_each_ci(monkeypatch, env, expected) -> None:
    for name in ("BUILD_NUMBER", "CI_PIPELINE_ID", "GITHUB_RUN_ID", "DATAOPS_RUN_ID"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    run_id, commit, _ = dataops_cli._run_identity()

    assert run_id == expected
    assert len(commit) == 40


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live_platform(tmp_path):
    """The real app on a real port, so the CLI is tested over HTTP like in CI."""
    rng = np.random.default_rng(3)
    sys.path.insert(0, str(ROOT / "benchmark" / "anomaly"))
    from catalog_profile import FEATURE_NAMES, profile_catalog_rows

    detector = AnomalyDetector.train(
        [profile_catalog_rows(normal_rows(rng)) for _ in range(60)],
        calibration_rows=[profile_catalog_rows(normal_rows(rng)) for _ in range(40)],
        feature_names=FEATURE_NAMES,
        n_estimators=50,
    )
    engine = create_engine(
        f"sqlite:///{tmp_path / 'platform.db'}", connect_args={"check_same_thread": False}
    )
    app = create_app(engine=engine, evidence_sources=[], anomaly_detector=detector)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=url) as web:  # the owner registers the project, as in the UI
        bootstrap = web.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "owner@example.com",
                "password": "a long owner password",
                "workspace_name": "A",
            },
        )
        owner = bootstrap.json()
        # The session cookie is Secure; httpx keeps it off plain http, so send it explicitly.
        web.headers["Cookie"] = bootstrap.headers["set-cookie"].split(";")[0]
        project = web.post(
            f"/api/v1/workspaces/{owner['workspaces'][0]['id']}/projects",
            json={"name": "Catalog", "provider": "jenkins", "project_ref": "acme/catalog"},
        ).json()
        token = web.post(
            f"/api/v1/projects/{project['id']}/tokens",
            json={
                "name": "ci",
                "scopes": ["runs:write", "logs:write", "reports:write", "verification:write"],
                "expires_in_days": 1,
            },
        ).json()["token"]
    yield url, token, engine
    server.should_exit = True
    thread.join(timeout=5)


def test_cli_reports_a_build_and_gates_an_anomalous_batch(live_platform, tmp_path, monkeypatch):
    """Catches the end-to-end CI path: event, data tests, anomaly gate, failure -> incident."""
    url, token, engine = live_platform
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATAOPS_URL", url)
    monkeypatch.setenv("DATAOPS_TOKEN", token)
    monkeypatch.setenv("DATAOPS_PROVIDER", "jenkins")
    monkeypatch.setenv("DATAOPS_PROJECT_REF", "acme/catalog")
    monkeypatch.setenv("DATAOPS_RUN_ID", "catalog#12")
    config = tmp_path / "data.json"
    config.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    rng = np.random.default_rng(9)
    batch = _write_csv(tmp_path / "b.csv", inject(rng, normal_rows(rng), "price_unit_error"))

    started = dataops_cli.main(["event", "RUNNING"])
    rules = dataops_cli.main(["profile", str(batch), "--config", str(config), "--out", "dq.json"])
    gate = dataops_cli.main(["report", "dq.json", "--gate"])
    failed = dataops_cli.main(["event", "FAILED", "--stage", "data-tests"])

    assert (started, rules, gate, failed) == (0, 0, 3, 0)
    with Session(engine) as session:
        incident = session.exec(select(Incident)).one()
        assert incident.trigger_event_id.startswith("anomaly:")


def test_cli_never_fails_a_build_when_the_platform_is_down(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATAOPS_URL", f"http://127.0.0.1:{_free_port()}")
    monkeypatch.setenv("DATAOPS_TOKEN", "x")

    assert dataops_cli.main(["event", "RUNNING"]) == 0


def test_platform_serves_the_cli_it_was_built_with() -> None:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with TestClient(create_app(engine=engine)) as client:
        response = client.get("/agent/dataops-cli.py")

    source = (ROOT / "src/dataops_control_plane/agent/dataops_cli.py").read_bytes()
    assert response.status_code == 200
    assert response.content == source


def test_offline_mode_needs_no_llm_or_embedding_endpoint(monkeypatch) -> None:
    """Catches the settings refusing to start a platform that has no AI service."""
    monkeypatch.setenv("DATAOPS_LLM_PROVIDER", "rules")
    monkeypatch.setenv("DATAOPS_EMBEDDING_PROVIDER", "none")

    settings = Settings()

    assert isinstance(create_rca_client(settings), RuleBasedRCAClient)


def test_webhook_recovery_is_signed_and_used_for_providers_without_an_executor(monkeypatch):
    received: list[dict[str, object]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append({"headers": dict(self.headers), "body": body})
            self.send_response(202)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    secret = "a-long-shared-webhook-secret"
    monkeypatch.setenv("DATAOPS_RECOVERY_WEBHOOK_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("DATAOPS_RECOVERY_WEBHOOK_SECRET", secret)
    try:
        executor = executor_for_run(build_recovery_executor(Settings()), "gitlab")
        dispatch = executor.execute(
            RecoveryRequest(
                incident_id=UUID(int=1),
                attempt_id=UUID(int=2),
                project_ref="acme/catalog",
                branch="main",
                action_type="QUARANTINE",
                parameters={"scope": "batch"},
                idempotency_key="d" * 64,
                external_run_id="catalog#12",
            )
        )
    finally:
        server.shutdown()

    headers, body = received[0]["headers"], received[0]["body"]
    expected = hmac.new(
        secret.encode(), headers["X-DataOps-Timestamp"].encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    assert executor.provider == "webhook"
    assert headers["X-DataOps-Signature"] == f"sha256={expected}"
    assert json.loads(body)["source_run"] == "catalog#12"
    assert dispatch.external_reference == f"webhook:{UUID(int=2)}"


def test_each_project_gets_its_own_anomaly_model(tmp_path) -> None:
    rng = np.random.default_rng(4)

    def model(scale: float) -> AnomalyDetector:
        rows = [{"row_count": float(rng.normal(scale, scale / 20))} for _ in range(40)]
        return AnomalyDetector.train(rows, n_estimators=20)

    model(600).save(tmp_path / "jenkins__acme__catalog")
    model(50).save(tmp_path / "default")

    registry = AnomalyModelRegistry.load(tmp_path)

    catalog = registry.for_project("jenkins", "ACME/catalog")
    other = registry.for_project("github", "acme/blog")
    assert catalog is not None and other is not None and catalog is not other
    assert not catalog.score({"row_count": 600.0}).is_anomaly
    assert other.score({"row_count": 600.0}).is_anomaly


def test_a_blank_instance_token_does_not_open_the_agent_api(monkeypatch) -> None:
    """Catches DATAOPS_AGENT_TOKEN="" letting a request without any token through."""
    monkeypatch.setenv("DATAOPS_AGENT_TOKEN", "")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with TestClient(create_app(engine=engine), base_url="https://testserver") as client:
        owner = client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "o@example.com",
                "password": "a long owner password",
                "workspace_name": "A",
            },
        ).json()
        workspace = owner["workspaces"][0]["id"]
        project = client.post(
            f"/api/v1/workspaces/{workspace}/projects",
            json={"name": "P", "provider": "github", "project_ref": "acme/app"},
        ).json()
        client.post(
            f"/api/v1/projects/{project['id']}/tokens",
            json={"name": "ci", "scopes": ["runs:write"], "expires_in_days": 1},
        )
        client.cookies.clear()
        response = client.post(
            "/api/v1/events/pipeline",
            json={
                "event_id": "github:1:FAILED",
                "event_type": "pipeline.status",
                "occurred_at": "2026-12-10T00:00:00Z",
                "provider": "github",
                "project_ref": "acme/app",
                "external_run_id": "1",
                "attempt": 1,
                "commit_sha": "a" * 40,
                "branch": "main",
                "status": "FAILED",
            },
        )

    assert response.status_code == 401
    assert Settings().agent_token is None


def test_a_project_model_is_trained_from_the_reports_the_platform_stored(tmp_path) -> None:
    from datetime import UTC, datetime, timedelta

    from dataops_control_plane import anomaly_cli
    from dataops_control_plane.domain.migrations import upgrade_schema
    from dataops_control_plane.domain.models import PipelineReport, PipelineRun

    url = f"sqlite:///{(tmp_path / 'platform.db').as_posix()}"
    engine = create_engine(url)
    upgrade_schema(engine)
    rng = np.random.default_rng(9)
    start = datetime(2026, 12, 1, tzinfo=UTC)

    def stored_run(
        number: int, *, rows: float, status="SUCCESS", ref="acme/catalog", incident=False
    ):
        with Session(engine) as session:
            run = PipelineRun(
                provider="jenkins",
                project_ref=ref,
                external_run_id=f"catalog#{number}",
                commit_sha="a" * 40,
                branch="main",
                status=status,
                last_event_at=start + timedelta(hours=number),
            )
            session.add(run)
            session.flush()
            payload = {
                "dataset": {"row_count": rows},
                "profile": {"row_count": rows, "null_rate.sku": 0.0},
            }
            session.add(
                PipelineReport(
                    pipeline_run_id=run.id,
                    report_type="data-quality",
                    source_uri=f"run://{number}",
                    checksum=f"{number:064d}",
                    payload=payload,
                    received_at=start + timedelta(hours=number),
                )
            )
            if incident:
                session.add(
                    Incident(
                        pipeline_run_id=run.id,
                        trigger_event_id=f"jenkins:catalog#{number}:FAILED",
                        created_at=start,
                        updated_at=start,
                    )
                )
            session.commit()

    for number in range(35):
        stored_run(number, rows=float(rng.normal(600, 20)))
    stored_run(100, rows=5.0, status="FAILED")
    stored_run(101, rows=6.0, incident=True)
    stored_run(102, rows=7.0, ref="acme/blog")
    out = tmp_path / "models"

    common = ["--database-url", url, "--provider", "jenkins", "--out", str(out)]
    assert anomaly_cli.main(["train", "--project-ref", "ACME/Catalog", *common]) == 0
    assert anomaly_cli.main(["train", "--project-ref", "acme/blog", *common]) == 1

    model = AnomalyModelRegistry.load(out).for_project("jenkins", "acme/catalog")
    assert model is not None
    assert model.card.n_training_samples == 35  # the failed and the incident runs are left out
    assert not model.score({"row_count": 600.0, "null_rate.sku": 0.0}).is_anomaly
    assert model.score({"row_count": 5.0, "null_rate.sku": 0.0}).is_anomaly
