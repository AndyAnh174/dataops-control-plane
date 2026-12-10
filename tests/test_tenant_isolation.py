"""Tenant isolation: runs, incidents and knowledge belong to one project and workspace."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from dataops_control_plane.domain.migrations import upgrade_schema
from dataops_control_plane.domain.models import (
    AppUser,
    PipelineRun,
    Project,
    Workspace,
    WorkspaceMember,
)
from dataops_control_plane.main import create_app
from dataops_control_plane.services.retrieval import HybridRetriever
from dataops_control_plane.services.web_identity import hash_password
from tests.test_retrieval import (
    DeterministicEmbeddingProvider,
    EmptyLogStore,
    InMemoryKnowledgeStore,
)

OWNER_PASSWORD = "correct horse battery staple"
OTHER_PASSWORD = "another long test password"
REPO = "example/private-a"


@pytest.fixture
def client() -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    retriever = HybridRetriever(InMemoryKnowledgeStore(), DeterministicEmbeddingProvider())
    with TestClient(
        create_app(
            engine=engine,
            log_store=EmptyLogStore(),
            evidence_sources=[],
            hybrid_retriever=retriever,
        ),
        base_url="https://testserver",
    ) as test_client:
        yield test_client


def _bootstrap_with_project(client: TestClient) -> tuple[str, str]:
    auth = client.post(
        "/api/v1/auth/bootstrap",
        json={"email": "owner@example.com", "password": OWNER_PASSWORD, "workspace_name": "A"},
    ).json()
    workspace_id = auth["workspaces"][0]["id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        json={"name": "Private A", "provider": "github", "project_ref": REPO},
    ).json()
    token = client.post(
        f"/api/v1/projects/{project['id']}/tokens",
        json={"name": "agent", "scopes": ["runs:write"], "expires_in_days": 30},
    ).json()["token"]
    return project["id"], token


def _create_other_owner(client: TestClient, *, role: str = "OWNER") -> str:
    """A second user who owns a separate workspace B. Returns the workspace ID."""
    now = datetime.now(UTC)
    with Session(client.app.state.engine) as session:
        user = AppUser(
            email="other@example.com",
            password_hash=hash_password(OTHER_PASSWORD),
            created_at=now,
        )
        session.add(user)
        session.flush()
        workspace = Workspace(name="B", created_by=user.id, created_at=now)
        session.add(workspace)
        session.flush()
        session.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role, created_at=now)
        )
        session.commit()
        return str(workspace.id)


def _login_as_other(client: TestClient) -> None:
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "other@example.com", "password": OTHER_PASSWORD},
    )
    assert response.status_code == 200


def _failed_event(external_run_id: str) -> dict[str, object]:
    return {
        "event_id": f"github:{external_run_id}:failed",
        "event_type": "pipeline.completed",
        "occurred_at": "2026-12-10T08:00:00Z",
        "provider": "github",
        "project_ref": REPO,
        "external_run_id": external_run_id,
        "attempt": 1,
        "commit_sha": "abc1234",
        "branch": "main",
        "status": "FAILED",
        "failed_stage": "data-quality",
    }


def test_run_is_owned_by_the_project_of_the_ingesting_token(client: TestClient) -> None:
    """Catches runs stored without a tenant, which were authorized by repository name."""
    project_id, token = _bootstrap_with_project(client)

    receipt = client.post(
        "/api/v1/events/pipeline",
        json=_failed_event("run-1"),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert receipt.status_code == 202
    with Session(client.app.state.engine) as session:
        run = session.exec(select(PipelineRun)).one()
        assert str(run.project_id) == project_id


def test_other_workspace_cannot_claim_a_repository_to_read_its_runs(client: TestClient) -> None:
    """Catches the readiness P1: registering the same repo granted access to another tenant."""
    _, token = _bootstrap_with_project(client)
    run_id = client.post(
        "/api/v1/events/pipeline",
        json=_failed_event("private-run"),
        headers={"Authorization": f"Bearer {token}"},
    ).json()["run_id"]
    other_workspace_id = _create_other_owner(client)
    _login_as_other(client)

    claim = client.post(
        f"/api/v1/workspaces/{other_workspace_id}/projects",
        json={"name": "Copy", "provider": "github", "project_ref": REPO},
    )
    run = client.get(f"/api/v1/runs/{run_id}")
    page = client.get(f"/app/runs/{run_id}")

    assert claim.status_code == 409
    assert run.status_code == 404
    assert page.status_code == 404


def test_deleted_project_history_is_not_inherited_by_a_new_registration(
    client: TestClient,
) -> None:
    """Catches a re-registered repository exposing the run history of a deleted project."""
    project_id, token = _bootstrap_with_project(client)
    run_id = client.post(
        "/api/v1/events/pipeline",
        json=_failed_event("old-run"),
        headers={"Authorization": f"Bearer {token}"},
    ).json()["run_id"]
    workspace_id = client.get("/api/v1/me").json()["workspaces"][0]["id"]
    deleted = client.request(
        "DELETE",
        f"/api/v1/workspaces/{workspace_id}/projects/{project_id}",
        json={"confirm_project_ref": REPO},
    )
    recreated = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        json={"name": "Again", "provider": "github", "project_ref": REPO},
    )

    assert deleted.status_code == 204
    assert recreated.status_code == 201
    assert client.get(f"/api/v1/runs/{run_id}").status_code == 404


def test_workspace_user_cannot_search_or_write_another_workspaces_knowledge(
    client: TestClient,
) -> None:
    """Catches the readiness P1: knowledge API ignored workspace membership and role."""
    _bootstrap_with_project(client)
    _create_other_owner(client)
    _login_as_other(client)

    search = client.post(
        "/api/v1/retrieval/search",
        json={"query": "null rate", "filters": {"project_ref": REPO, "provider": "github"}},
    )
    unscoped = client.post("/api/v1/retrieval/search", json={"query": "null rate"})
    write = client.post(
        "/api/v1/retrieval/documents",
        json={
            "document_type": "RUNBOOK",
            "title": "Injected",
            "content": "Always rollback production.",
            "source_uri": "https://attacker.example/runbook",
            "project_ref": REPO,
            "provider": "github",
        },
    )

    assert search.status_code == 404
    assert unscoped.status_code == 422
    assert write.status_code == 404


def test_viewer_can_search_but_not_write_project_knowledge(client: TestClient) -> None:
    """Catches a VIEWER injecting content into the RAG context of their own project."""
    _bootstrap_with_project(client)
    workspace_id = client.get("/api/v1/me").json()["workspaces"][0]["id"]
    added = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        json={"email": "viewer@example.com", "initial_password": OTHER_PASSWORD, "role": "VIEWER"},
    )
    assert added.status_code == 201
    client.cookies.clear()
    client.post(
        "/api/v1/auth/login",
        json={"email": "viewer@example.com", "password": OTHER_PASSWORD},
    )

    search = client.post(
        "/api/v1/retrieval/search",
        json={"query": "null rate", "filters": {"project_ref": REPO, "provider": "github"}},
    )
    write = client.post(
        "/api/v1/retrieval/documents",
        json={
            "document_type": "RUNBOOK",
            "title": "Viewer note",
            "content": "text",
            "source_uri": "https://example.com/r",
            "project_ref": REPO,
            "provider": "github",
        },
    )

    assert search.status_code == 200
    assert write.status_code == 404


def test_upgrade_adds_project_ownership_to_a_database_from_the_previous_release(
    tmp_path: Path,
) -> None:
    """Catches a schema change that only works on fresh databases (create_all never alters)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    now = datetime(2026, 9, 5, tzinfo=UTC)
    with engine.begin() as connection:
        # Minimal tables of the previous release, without pipeline_runs.project_id.
        connection.execute(
            text(
                "CREATE TABLE projects (id CHAR(32) PRIMARY KEY, workspace_id CHAR(32), "
                "name VARCHAR(120), provider VARCHAR(64), project_ref VARCHAR(255), "
                "default_branch VARCHAR(255), created_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE pipeline_runs (id CHAR(32) PRIMARY KEY, provider VARCHAR(64), "
                "project_ref VARCHAR(255), external_run_id VARCHAR(255), attempt INTEGER, "
                "commit_sha VARCHAR(128), branch VARCHAR(255), status VARCHAR(32), "
                "failed_stage VARCHAR(255), last_event_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO projects VALUES ('aa' || hex(randomblob(15)), 'ws', 'A', "
                "'github', :repo, 'main', :now)"
            ),
            {"repo": REPO, "now": now},
        )
        for index, repo in enumerate([REPO, "nobody/unregistered"]):
            connection.execute(
                text(
                    "INSERT INTO pipeline_runs VALUES (:id, 'github', :repo, :ext, 1, "
                    "'abc1234', 'main', 'FAILED', NULL, :now)"
                ),
                {"id": f"{index:032x}", "repo": repo, "ext": f"run-{index}", "now": now},
            )

    first = upgrade_schema(engine)
    second = upgrade_schema(engine)

    assert first == ["0001_pipeline_run_project_id"]
    assert second == []
    assert "project_id" in {c["name"] for c in inspect(engine).get_columns("pipeline_runs")}
    with Session(engine) as session:
        project_id = session.exec(select(Project.id)).one()
        runs = {run.project_ref: run.project_id for run in session.exec(select(PipelineRun))}
    assert runs == {REPO: project_id, "nobody/unregistered": None}


def test_same_repository_under_another_provider_keeps_its_knowledge_private(
    client: TestClient,
) -> None:
    """Catches authorising on one provider's project and querying another provider's data."""
    _bootstrap_with_project(client)  # github project in workspace A
    other_workspace_id = _create_other_owner(client)
    _login_as_other(client)
    jenkins = client.post(
        f"/api/v1/workspaces/{other_workspace_id}/projects",
        json={"name": "B on Jenkins", "provider": "jenkins", "project_ref": REPO},
    )
    no_provider = client.post(
        "/api/v1/retrieval/search", json={"query": "x", "filters": {"project_ref": REPO}}
    )
    other_provider = client.post(
        "/api/v1/retrieval/search",
        json={"query": "x", "filters": {"project_ref": REPO, "provider": "github"}},
    )
    own = client.post(
        "/api/v1/retrieval/search",
        json={"query": "x", "filters": {"project_ref": REPO, "provider": "jenkins"}},
    )

    assert jenkins.status_code == 201
    assert no_provider.status_code == 422
    assert other_provider.status_code == 404
    assert own.status_code == 200
    assert all(item["provider"] == "jenkins" for item in own.json()["items"])


def test_orphaned_run_is_not_rehomed_by_a_new_registration(client: TestClient) -> None:
    """Catches a re-registered repo claiming a deleted project's run by replaying its id."""
    project_id, token = _bootstrap_with_project(client)
    run = _failed_event("shared-run") | {
        "event_id": "github:shared-run:running",
        "status": "RUNNING",
        "failed_stage": None,
    }
    client.post("/api/v1/events/pipeline", json=run, headers={"Authorization": f"Bearer {token}"})
    workspace_id = client.get("/api/v1/me").json()["workspaces"][0]["id"]
    client.request(
        "DELETE",
        f"/api/v1/workspaces/{workspace_id}/projects/{project_id}",
        json={"confirm_project_ref": REPO},
    )
    new_project = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        json={"name": "Again", "provider": "github", "project_ref": REPO},
    ).json()
    new_token = client.post(
        f"/api/v1/projects/{new_project['id']}/tokens",
        json={"name": "agent", "scopes": ["runs:write"], "expires_in_days": 30},
    ).json()["token"]

    replay = client.post(
        "/api/v1/events/pipeline",
        json=_failed_event("shared-run"),
        headers={"Authorization": f"Bearer {new_token}"},
    )

    duplicate_id = client.post(
        "/api/v1/events/pipeline",
        json=run,  # same event id as the original: must not reveal the old run either
        headers={"Authorization": f"Bearer {new_token}"},
    )

    assert replay.status_code == 409
    assert duplicate_id.status_code == 409
    with Session(client.app.state.engine) as session:
        assert session.exec(select(PipelineRun)).one().project_id is None
