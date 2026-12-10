"""Provider-neutral recovery: a signed webhook to the team's CI.

For a CI without a dedicated executor (GitLab, Drone, a custom runner...) the platform POSTs
the approved action as JSON to `DATAOPS_RECOVERY_WEBHOOK_URL`. The receiver checks the
signature, runs the action and reports the re-test with `dataops-cli verify`.

Signature: `X-DataOps-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>` with
`X-DataOps-Timestamp: <unix seconds>`; receivers should reject timestamps older than 5 minutes.
"""

import hashlib
import hmac
import json
import time
from urllib.parse import urlsplit

import httpx

from dataops_control_plane.config import Settings
from dataops_control_plane.services.recovery_execution import (
    RecoveryDispatch,
    RecoveryExecutorError,
    RecoveryRequest,
)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + digest.hexdigest()


class WebhookRecoveryExecutor:
    provider = "webhook"
    capabilities = frozenset({"RETRY", "QUARANTINE", "ROLLBACK_IMAGE"})

    def __init__(self, client: httpx.Client, *, url: str, secret: str) -> None:
        self._client = client
        self._url = url
        self._secret = secret

    @classmethod
    def from_settings(cls, settings: Settings) -> "WebhookRecoveryExecutor":
        parsed = urlsplit(settings.recovery_webhook_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("DATAOPS_RECOVERY_WEBHOOK_URL must be an HTTP(S) URL")
        secret = settings.recovery_webhook_secret
        if secret is None or len(secret.get_secret_value()) < 16:
            raise ValueError("DATAOPS_RECOVERY_WEBHOOK_SECRET must have at least 16 characters")
        return cls(
            httpx.Client(timeout=settings.recovery_webhook_timeout_seconds, follow_redirects=False),
            url=settings.recovery_webhook_url,
            secret=secret.get_secret_value(),
        )

    def execute(self, request: RecoveryRequest) -> RecoveryDispatch:
        external_reference = f"webhook:{request.attempt_id}"
        body = json.dumps(
            {
                "recovery_action": request.action_type,
                "incident_id": str(request.incident_id),
                "attempt_id": str(request.attempt_id),
                "idempotency_key": request.idempotency_key,
                "external_reference": external_reference,
                "project_ref": request.project_ref,
                "branch": request.branch,
                "source_run": request.external_run_id,
                "failed_stage": request.failed_stage,
                "parameters": request.parameters,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        timestamp = str(int(time.time()))
        try:
            response = self._client.post(
                self._url,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-DataOps-Timestamp": timestamp,
                    "X-DataOps-Signature": sign(self._secret, timestamp, body),
                },
            )
        except httpx.HTTPError as exc:
            raise RecoveryExecutorError("Recovery webhook failed (connection error)") from exc
        if not 200 <= response.status_code < 300:
            raise RecoveryExecutorError(f"Recovery webhook failed (HTTP {response.status_code})")
        return RecoveryDispatch(
            external_reference=external_reference,
            details={"webhook": self._url, "http_status": response.status_code},
        )

    def close(self) -> None:
        self._client.close()
