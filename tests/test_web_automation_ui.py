"""Web UI for the automation loop: run analysis, incident list metrics, role-aware actions."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import create_engine

from dataops_control_plane.main import create_app
from tests.test_incident_automation import NoLogs, RecordingExecutor, ScriptedRCAAgent

PASSWORD = "correct horse battery staple"
REPO = "banthuoc/catalog-import"


class Retriever:
    embedding_model = "test"

    def index_incident(self, session, incident) -> None:
        return None

    def close(self) -> None:
        pass


class Agent(ScriptedRCAAgent):
    def close(self) -> None:
        pass


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATAOPS_AUTOMATIC_RECOVERY_ENABLED", "true")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with TestClient(
        create_app(
            engine=engine,
            log_store=NoLogs(),
            evidence_sources=[],
            hybrid_retriever=Retriever(),
            rca_agent=Agent("MISSING_VALUES", "QUARANTINE"),
            recovery_executor=RecordingExecutor(),
        ),
        base_url="https://testserver",
    ) as test_client:
        yield test_client


def _incident(client: TestClient) -> str:
    auth = client.post(
        "/api/v1/auth/bootstrap",
        json={"email": "owner@example.com", "password": PASSWORD, "workspace_name": "Lab"},
    ).json()
    workspace_id = auth["workspaces"][0]["id"]
    client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        json={"name": "Catalog import", "provider": "github", "project_ref": REPO},
    )
    client.post(
        "/api/v1/events/pipeline",
        json={
            "event_id": "evt-1",
            "event_type": "pipeline.completed",
            "occurred_at": "2026-12-10T08:00:00Z",
            "provider": "github",
            "project_ref": REPO,
            "external_run_id": "1",
            "commit_sha": "abc1234def",
            "branch": "main",
            "status": "FAILED",
            "failed_stage": "data-quality",
        },
    )
    return client.get("/api/v1/incidents").json()["items"][0]["id"]


def test_operator_runs_the_analysis_from_the_incident_page(client: TestClient) -> None:
    """Catches the dead-end incident page that had no way to start evidence and RCA."""
    incident_id = _incident(client)
    before = client.get(f"/app/incidents/{incident_id}")
    assert "data-run-automation" in before.text

    run = client.post(f"/api/v1/incidents/{incident_id}/automation")
    after = client.get(f"/app/incidents/{incident_id}")
    listing = client.get("/app/incidents")

    assert run.status_code == 202
    assert run.json()["status"] == "SUCCEEDED"
    assert "Scripted root cause" in after.text
    assert "AUTO_APPROVED" in after.text or "Auto Approved" in after.text
    assert "PIPELINE_METADATA" in after.text.replace(" ", "_")
    assert "data-run-automation" not in after.text  # incident is now recovering
    assert "<h1>Incidents</h1>" in listing.text
    assert "QUARANTINE" in listing.text
    assert "Automatic" in listing.text


def test_viewer_sees_the_incident_but_no_operator_actions(client: TestClient) -> None:
    """Catches buttons that a VIEWER can click but the API would reject."""
    incident_id = _incident(client)
    workspace_id = client.get("/api/v1/me").json()["workspaces"][0]["id"]
    client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        json={"email": "viewer@example.com", "initial_password": PASSWORD, "role": "VIEWER"},
    )
    client.cookies.clear()
    client.post("/api/v1/auth/login", json={"email": "viewer@example.com", "password": PASSWORD})

    page = client.get(f"/app/incidents/{incident_id}")
    run = client.post(f"/api/v1/incidents/{incident_id}/automation")

    assert page.status_code == 200
    assert "data-run-automation" not in page.text
    assert "data-incident-action" not in page.text
    assert run.status_code == 404
