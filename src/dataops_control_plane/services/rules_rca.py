"""Offline analysis: an RCA "model" made of deterministic rules (`DATAOPS_LLM_PROVIDER=rules`).

It reads the same evidence blocks an LLM receives and returns the same structured output,
so the agent's citation check, the policy engine and recovery all run unchanged. Use it to
run the platform without a GPU or API key, as the rule baseline of the evaluation
(docs/07 section 7.4), or as a fallback while the LLM is unavailable.
"""

import re
import time
from collections.abc import Mapping

from dataops_control_plane.services.rca_agent import RCACompletion

_EVIDENCE = re.compile(
    r"\[UNTRUSTED_EVIDENCE\]\ncitation_id=(?P<id>[^\n]+)\ntype=(?P<type>[^\n]+)\n"
    r"source_uri=[^\n]*\ncontent=(?P<content>.*?)\n\[/UNTRUSTED_EVIDENCE\]",
    re.DOTALL,
)
_CHECK_ID = re.compile(r'"id":\s*"([a-z][a-z0-9._-]*)"')
_SUCCESS = re.compile(r'"success":\s*(true|false)')

TIMEOUT = ("timed out", "timeout", "connection reset", "temporarily unavailable", "503")
EXHAUSTION = ("oomkilled", "exit code 137", "memoryerror", "out of memory")
CRASH = ("smoke test failed", "crashloopbackoff", "importerror", "modulenotfounderror", "502")
CHECK_TYPES = {"schema": "SCHEMA_DRIFT", "completeness": "MISSING_VALUES"}


def _failed_checks(content: str) -> list[str]:
    failed = []
    for match in _CHECK_ID.finditer(content):
        success = _SUCCESS.search(content, match.end())
        if success is not None and success.group(1) == "false":
            failed.append(match.group(1))
    return failed


class RuleBasedRCAClient:
    model_name = "rules-v1"
    identity = "rules-v1"

    def generate(
        self, *, system_prompt: str, user_prompt: str, schema: Mapping[str, object]
    ) -> RCACompletion:
        started = time.perf_counter()
        provider = (re.search(r"\nprovider=([^\n]+)", user_prompt) or [None, ""])[1]
        evidence = [match.groupdict() for match in _EVIDENCE.finditer(user_prompt)]
        logs = [item for item in evidence if item["type"] == "LOG_EXCERPT"]
        reports = [item for item in evidence if item["type"] == "DATA_QUALITY_REPORT"]
        anomalies = [item for item in evidence if item["type"] == "ANOMALY_SCORE"]
        log_text = "\n".join(item["content"] for item in logs).lower()

        def matched(words: tuple[str, ...]) -> bool:
            return any(word in log_text for word in words)

        failed = [check for item in reports for check in _failed_checks(item["content"])]
        anomaly = next((a for a in anomalies if "anomalous=true" in a["content"].lower()), None)
        incident_type, action, parameters, cited, cause = "UNKNOWN", "ESCALATE", {}, [], ""
        if matched(TIMEOUT):
            incident_type, action, cited = "SOURCE_TIMEOUT", "RETRY", logs
            cause = "The source did not answer in time; the failure is transient."
        elif matched(EXHAUSTION):
            incident_type, action, cited = "RESOURCE_EXHAUSTION", "ESCALATE", logs
            cause = "The job exceeded its memory or resource limit."
        elif matched(CRASH):
            incident_type, cited = "IMAGE_CRASH", logs
            cause = "The release fails after deploy (crash or failed smoke test)."
            if provider == "jenkins":
                deployments = [
                    name
                    for name, words in (
                        ("backend", ("/api/", "backend")),
                        ("frontend", ("get / ",)),
                    )
                    if any(word in log_text for word in words)
                ] or ["backend", "frontend"]
                action = "ROLLBACK_IMAGE"
                parameters = {"strategy": "rollout_undo", "deployments": deployments}
        elif failed:
            incident_type = CHECK_TYPES.get(failed[0].split(".")[0], "DATA_QUALITY_VALIDITY")
            action, cited = "QUARANTINE", reports
            parameters = {"scope": "batch" if provider == "jenkins" else "invalid_rows"}
            cause = f"Data tests failed: {', '.join(failed[:5])}."
        elif anomaly is not None:
            top = re.search(r"\n- ([a-z0-9_.-]+):", anomaly["content"])
            feature = top.group(1) if top else "profile"
            incident_type = "VOLUME_ANOMALY" if feature == "row_count" else "DATA_QUALITY_VALIDITY"
            action, cited = "QUARANTINE", [anomaly]
            parameters = {"scope": "batch" if provider == "jenkins" else "invalid_rows"}
            cause = f"The batch passed the rules but its profile is anomalous ({feature})."
        cited = cited or evidence[:1]
        payload = {
            "incident_type": incident_type,
            "root_cause": cause or "No rule matched the evidence; a person should investigate.",
            "confidence": 0.85 if incident_type != "UNKNOWN" else 0.3,
            "evidence": [
                {"citation_id": item["id"].strip(), "claim": f"{item['type']} supports the cause"}
                for item in cited[:3]
            ],
            "knowledge_document_ids": [],
            "recommended_action": {
                "type": action,
                "rationale": f"Rule-based analysis ({self.model_name})",
                "parameters": parameters,
                "requires_human_approval": action not in {"ESCALATE", "NO_ACTION"},
            },
            "missing_information": []
            if incident_type != "UNKNOWN"
            else ["No known failure signature in the evidence"],
        }
        return RCACompletion(
            payload=payload, duration_ms=round((time.perf_counter() - started) * 1000)
        )

    def close(self) -> None:
        pass


class NoEmbeddingProvider:
    """`DATAOPS_EMBEDDING_PROVIDER=none`: knowledge retrieval is off; RCA uses evidence only."""

    model_name = "none"
    dimensions = 1
    identity = "none"

    def embed(self, texts, *, input_type: str = "document") -> list[list[float]]:
        from dataops_control_plane.services.retrieval import EmbeddingUnavailable

        raise EmbeddingUnavailable("Embeddings are disabled (DATAOPS_EMBEDDING_PROVIDER=none)")

    def close(self) -> None:
        pass
