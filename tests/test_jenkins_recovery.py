"""Jenkins provider: bounded recovery trigger, rollout-undo policy, onboarding."""

import base64
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from uuid import UUID

import pytest

from dataops_control_plane.api.schemas import RCARecommendedAction
from dataops_control_plane.config import Settings
from dataops_control_plane.domain.models import RCAReport
from dataops_control_plane.main import build_recovery_executor
from dataops_control_plane.services.recovery_execution import (
    RecoveryExecutorError,
    RecoveryRequest,
    executor_for_run,
)
from dataops_control_plane.services.recovery_policy import _evaluate


@contextmanager
def jenkins(status: int = 201) -> Iterator[tuple[str, list[dict[str, object]]]]:
    requests: list[dict[str, object]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            requests.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "form": {key: values[0] for key, values in parse_qs(body).items()},
                }
            )
            self.send_response(status)
            self.send_header("Location", "http://jenkins/queue/item/77/")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(**overrides) -> RecoveryRequest:
    values = {
        "incident_id": UUID("22000000-0000-0000-0000-000000000001"),
        "attempt_id": UUID("44000000-0000-0000-0000-000000000001"),
        "project_ref": "AndyAnh174/BanThuoc-SEO",
        "branch": "main",
        "action_type": "QUARANTINE",
        "parameters": {"scope": "batch"},
        "idempotency_key": "c" * 64,
        "external_run_id": "812",
        "failed_stage": "catalog-data-tests",
    }
    return RecoveryRequest(**(values | overrides))


def test_jenkins_recovery_triggers_the_bounded_job_with_traceable_parameters(monkeypatch) -> None:
    """Catches a recovery trigger the Jenkins job could not tie back to its attempt."""
    with jenkins() as (url, requests):
        monkeypatch.setenv("DATAOPS_JENKINS_URL", url)
        monkeypatch.setenv("DATAOPS_JENKINS_USER", "dataops-recovery")
        monkeypatch.setenv("DATAOPS_JENKINS_API_TOKEN", "jenkins-api-token")
        registry = build_recovery_executor(Settings())
        executor = executor_for_run(registry, "jenkins")
        dispatch = executor.execute(_request())
        registry.close()

    expected_auth = base64.b64encode(b"dataops-recovery:jenkins-api-token").decode()
    assert executor.provider == "jenkins"
    assert executor_for_run(registry, "github").provider == "disabled"
    assert dispatch.external_reference == (
        "jenkins:dataops-recovery:44000000-0000-0000-0000-000000000001"
    )
    assert requests[0]["path"] == "/job/dataops-recovery/buildWithParameters"
    assert requests[0]["authorization"] == f"Basic {expected_auth}"
    assert requests[0]["form"] == {
        "RECOVERY_ACTION": "QUARANTINE",
        "INCIDENT_ID": "22000000-0000-0000-0000-000000000001",
        "ATTEMPT_ID": "44000000-0000-0000-0000-000000000001",
        "IDEMPOTENCY_KEY": "c" * 64,
        "EXTERNAL_REFERENCE": "jenkins:dataops-recovery:44000000-0000-0000-0000-000000000001",
        "PROJECT_REF": "AndyAnh174/BanThuoc-SEO",
        "BRANCH": "main",
        "SOURCE_RUN": "812",
        "FAILED_STAGE": "catalog-data-tests",
        "PARAMETERS_JSON": '{"scope":"batch"}',
    }


def test_rejected_jenkins_trigger_is_a_dispatch_error(monkeypatch) -> None:
    with jenkins(status=403) as (url, _):
        monkeypatch.setenv("DATAOPS_JENKINS_URL", url)
        monkeypatch.setenv("DATAOPS_JENKINS_USER", "dataops-recovery")
        monkeypatch.setenv("DATAOPS_JENKINS_API_TOKEN", "jenkins-api-token")
        executor = executor_for_run(build_recovery_executor(Settings()), "jenkins")
        with pytest.raises(RecoveryExecutorError, match="HTTP 403"):
            executor.execute(_request())


def _report(parameters: dict[str, object]) -> tuple[RCAReport, RCARecommendedAction]:
    action = {
        "type": "ROLLBACK_IMAGE",
        "rationale": "new image fails smoke test",
        "parameters": parameters,
        "requires_human_approval": True,
    }
    report = RCAReport(
        incident_id=UUID(int=1),
        analysis_status="VALIDATED",
        incident_type="IMAGE_CRASH",
        root_cause="crash",
        confidence=0.95,
        evidence_claims=[],
        knowledge_document_ids=[],
        recommended_action=action,
        missing_information=[],
        input_checksum="a" * 64,
        model_name="m",
        embedding_model="e",
        prompt_version="p",
        graph_trace=[],
        created_at=datetime.now(UTC),
    )
    return report, RCARecommendedAction.model_validate(action)


@pytest.mark.parametrize(
    ("parameters", "decision"),
    [
        ({"strategy": "rollout_undo", "deployments": ["backend"]}, "REQUIRE_APPROVAL"),
        ({"strategy": "rollout_undo", "deployments": ["postgres"]}, "DENIED"),
        ({"strategy": "rollout_undo", "deployments": []}, "DENIED"),
        ({"strategy": "delete_namespace"}, "DENIED"),
    ],
)
def test_kubernetes_rollback_is_limited_to_known_deployments(parameters, decision) -> None:
    """Catches an LLM-proposed rollback that targets the database or anything unbounded."""
    assert _evaluate(*_report(parameters))[0] == decision
