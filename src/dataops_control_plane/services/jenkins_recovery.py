"""Recovery through a parameterised Jenkins job (`dataops-recovery`).

The platform never runs kubectl or touches the provider's data itself: it triggers the
recovery job with bounded parameters, and the job reports the verification result back to
`/api/v1/incidents/{id}/recovery-attempts/{attempt}/verification`.
"""

import json
from urllib.parse import quote, urlsplit

import httpx

from dataops_control_plane.config import Settings
from dataops_control_plane.services.recovery_execution import (
    RecoveryDispatch,
    RecoveryExecutorError,
    RecoveryRequest,
)

MAX_PARAMETERS_JSON_CHARS = 4_000


class JenkinsRecoveryExecutor:
    provider = "jenkins"
    capabilities = frozenset({"RETRY", "QUARANTINE", "ROLLBACK_IMAGE"})

    def __init__(self, client: httpx.Client, *, job: str) -> None:
        self._client = client
        self._job = job

    @classmethod
    def from_settings(cls, settings: Settings) -> "JenkinsRecoveryExecutor":
        parsed = urlsplit(settings.jenkins_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("DATAOPS_JENKINS_URL must be an HTTP(S) URL")
        if settings.jenkins_api_token is None or not settings.jenkins_user:
            raise ValueError("DATAOPS_JENKINS_USER and DATAOPS_JENKINS_API_TOKEN are required")
        return cls(
            httpx.Client(
                base_url=settings.jenkins_url.rstrip("/"),
                # An API token authenticates the request, so Jenkins does not ask for a
                # CSRF crumb. Use a dedicated user that may only build the recovery job.
                auth=(settings.jenkins_user, settings.jenkins_api_token.get_secret_value()),
                timeout=settings.jenkins_timeout_seconds,
                follow_redirects=False,
            ),
            job=settings.jenkins_recovery_job,
        )

    def execute(self, request: RecoveryRequest) -> RecoveryDispatch:
        parameters_json = json.dumps(request.parameters, sort_keys=True, separators=(",", ":"))
        if len(parameters_json) > MAX_PARAMETERS_JSON_CHARS:
            raise RecoveryExecutorError("Recovery parameters exceed the Jenkins parameter limit")
        external_reference = f"jenkins:{self._job}:{request.attempt_id}"
        form = {
            "RECOVERY_ACTION": request.action_type,
            "INCIDENT_ID": str(request.incident_id),
            "ATTEMPT_ID": str(request.attempt_id),
            "IDEMPOTENCY_KEY": request.idempotency_key,
            "EXTERNAL_REFERENCE": external_reference,
            "PROJECT_REF": request.project_ref,
            "BRANCH": request.branch,
            "SOURCE_RUN": request.external_run_id,
            "FAILED_STAGE": request.failed_stage,
            "PARAMETERS_JSON": parameters_json,
        }
        path = "/" + "/".join(f"job/{quote(part, safe='')}" for part in self._job.split("/"))
        try:
            response = self._client.post(f"{path}/buildWithParameters", data=form)
        except httpx.HTTPError as exc:
            raise RecoveryExecutorError(
                "Jenkins recovery trigger failed (connection error)"
            ) from exc
        if response.status_code not in {200, 201}:
            raise RecoveryExecutorError(
                f"Jenkins recovery trigger failed (HTTP {response.status_code})"
            )
        return RecoveryDispatch(
            external_reference=external_reference,
            details={
                "job": self._job,
                "queue_item": response.headers.get("location", ""),
                "http_status": response.status_code,
            },
        )

    def close(self) -> None:
        self._client.close()
