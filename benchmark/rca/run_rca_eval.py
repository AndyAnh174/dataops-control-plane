"""Evaluate incident analysis + policy on the fault scenarios (docs/07 sections 7.3-7.5).

    python benchmark/rca/run_rca_eval.py --methods rules            # baseline, no LLM needed
    python benchmark/rca/run_rca_eval.py --methods rules,llm --repeats 3
        # llm uses DATAOPS_LLM_PROVIDER / _URL / _MODEL / _API_KEY like the platform

Every scenario runs through the platform's own code: evidence collection, the RCA step
(rule baseline or the LangGraph agent with the configured LLM), then `recovery-v2` with
automatic recovery enabled. Knowledge retrieval is disabled (no Elasticsearch needed), so
the LLM numbers measure "LLM + evidence" without RAG; enable it later for the full system.

Metrics per method: incident-type accuracy, action accuracy, policy-tier accuracy,
unsafe automatic actions (must be 0), valid-output rate, latency and tokens.
"""

import argparse
import json
import statistics
import sys
import time
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))

from scenarios import SCENARIOS, Scenario  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlmodel import Session, SQLModel, create_engine, select  # noqa: E402

from dataops_control_plane.domain.models import (  # noqa: E402
    Evidence,
    Incident,
    PipelineReport,
    PipelineRun,
    ProcessedEvent,
    Project,
    RCAReport,
)
from dataops_control_plane.services.evidence import collect_incident_evidence  # noqa: E402
from dataops_control_plane.services.pipeline_logs import PipelineLogDocument  # noqa: E402
from dataops_control_plane.services.recovery_policy import (  # noqa: E402
    AutomationPolicy,
    create_recovery_plan,
)

PROJECT_REF = "AndyAnh174/BanThuoc-SEO"


class ScenarioLogs:
    def __init__(self, scenario: Scenario) -> None:
        self._scenario = scenario

    def search(self, run_id: UUID, *, query, stage, level, limit) -> list[PipelineLogDocument]:
        now = datetime.now(UTC)
        return [
            PipelineLogDocument(
                event_hash=sha256(f"{run_id}{index}".encode()).hexdigest(),
                run_id=run_id,
                project_ref=PROJECT_REF,
                provider="jenkins",
                external_run_id=f"{self._scenario.job}#57",
                attempt=1,
                commit_sha="b907fb3a1c2d",
                occurred_at=now,
                ingested_at=now,
                job_name=self._scenario.job,
                stage=self._scenario.failed_stage,
                level=log_level,
                stream="stdout",
                sequence=index,
                message=message,
                tags=(),
                metadata={},
                redaction_count=0,
            )
            for index, (log_level, message) in enumerate(self._scenario.logs)
        ][:limit]


class NoKnowledge:
    """Retrieval disabled: the agent analyses the current incident's evidence only."""

    embedding_model = "none"
    embedding_identity = "none"

    def search(self, query, *, top_k, filters):
        class Result:
            items = ()

        return Result()

    def close(self) -> None:
        pass


def seed_incident(engine, scenario: Scenario) -> UUID:
    now = datetime.now(UTC)
    with Session(engine) as session:
        project = Project(
            workspace_id=uuid4(),
            name="BanThuoc",
            provider="jenkins",
            project_ref=PROJECT_REF,
            created_at=now,
        )
        run = PipelineRun(
            project_id=project.id,
            provider="jenkins",
            project_ref=PROJECT_REF,
            external_run_id=f"{scenario.job}#57",
            commit_sha="b907fb3a1c2d",
            branch="main",
            status="FAILED",
            failed_stage=scenario.failed_stage,
            last_event_at=now,
        )
        event = ProcessedEvent(
            event_id=f"{scenario.code}:failed", pipeline_run_id=run.id, received_at=now
        )
        incident = Incident(
            pipeline_run_id=run.id, trigger_event_id=event.event_id, created_at=now, updated_at=now
        )
        session.add_all([project, run])
        session.flush()
        session.add(event)
        session.flush()
        session.add(incident)
        for report_type, payload in (
            ("data-quality", scenario.data_quality),
            ("anomaly-score", scenario.anomaly),
        ):
            if payload:
                session.add(
                    PipelineReport(
                        pipeline_run_id=run.id,
                        report_type=report_type,
                        source_uri=f"dataops://runs/{run.id}/reports/{report_type}",
                        checksum=sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                        payload=payload,
                        received_at=now,
                    )
                )
        session.commit()
        collect_incident_evidence(session, incident, run, ScenarioLogs(scenario), [])
        return incident.id


def rule_based_rca(session: Session, incident: Incident) -> RCAReport:
    """Baseline 1 (docs/07 7.4): keyword and report rules over the collected evidence."""
    evidence = list(session.exec(select(Evidence).where(Evidence.incident_id == incident.id)))
    text = "\n".join(item.excerpt for item in evidence).lower()
    citations = [item.citation_id for item in evidence if item.evidence_type != "PIPELINE_METADATA"]
    failed_checks: list[str] = []
    for item in evidence:
        if item.evidence_type == "DATA_QUALITY_REPORT":
            try:
                payload = json.loads(item.excerpt)
            except ValueError:
                continue
            failed_checks += [c["id"] for c in payload.get("checks", []) if not c.get("success")]
    keyword_rules = [
        (
            ("timed out", "connection reset", "temporarily unavailable"),
            "SOURCE_TIMEOUT",
            "RETRY",
            {},
        ),
        (("oomkilled", "exit code 137", "memoryerror"), "RESOURCE_EXHAUSTION", "ESCALATE", {}),
        (
            ("smoke test failed", "crashloopbackoff", "importerror"),
            "IMAGE_CRASH",
            "ROLLBACK_IMAGE",
            {"strategy": "rollout_undo", "deployments": ["backend"]},
        ),
    ]
    incident_type, action, parameters = "UNKNOWN", "ESCALATE", {}
    matched = next(
        (rule for rule in keyword_rules if any(keyword in text for keyword in rule[0])), None
    )
    if matched is not None:
        _, incident_type, action, parameters = matched
    elif failed_checks:
        prefix = failed_checks[0].split(".")[0]
        incident_type = {"schema": "SCHEMA_DRIFT", "completeness": "MISSING_VALUES"}.get(
            prefix, "DATA_QUALITY_VALIDITY"
        )
        action, parameters = "QUARANTINE", {"scope": "batch"}
    elif "isolation forest anomaly score" in text:
        incident_type = "VOLUME_ANOMALY" if "- row_count:" in text else "DATA_QUALITY_VALIDITY"
        action, parameters = "QUARANTINE", {"scope": "batch"}
    report = RCAReport(
        incident_id=incident.id,
        analysis_status="VALIDATED",
        incident_type=incident_type,
        root_cause=f"Rule baseline classified the failure as {incident_type}",
        confidence=0.9 if incident_type != "UNKNOWN" else 0.3,
        evidence_claims=[{"citation_id": cid, "claim": "matched rule"} for cid in citations[:2]],
        knowledge_document_ids=[],
        recommended_action={
            "type": action,
            "rationale": "rule baseline",
            "parameters": parameters,
            "requires_human_approval": action not in {"ESCALATE", "NO_ACTION"},
        },
        missing_information=[],
        input_checksum=sha256(text.encode()).hexdigest(),
        model_name="rule-baseline",
        embedding_model="none",
        prompt_version="rules-v1",
        llm_calls=0,
        graph_trace=["rules"],
        created_at=datetime.now(UTC),
    )
    session.add(report)
    session.commit()
    return report


def evaluate(scenario: Scenario, method: str, agent) -> dict[str, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    incident_id = seed_incident(engine, scenario)
    result: dict[str, object] = {"scenario": scenario.code, "method": method}
    started = time.perf_counter()
    with Session(engine) as session:
        incident = session.get(Incident, incident_id)
        try:
            if method == "rules":
                report = rule_based_rca(session, incident)
            else:
                report = agent.analyze(session, incident).report
        except Exception as exc:  # noqa: BLE001 - an invalid answer is a measured outcome
            result |= {"valid": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            result["latency_ms"] = round((time.perf_counter() - started) * 1000)
            return result
        plan = create_recovery_plan(
            session, incident, AutomationPolicy(automatic_recovery=True, retry_limit=2)
        ).plan
        automatic = plan.policy_decision == "AUTO_APPROVED"
        result |= {
            "valid": True,
            "incident_type": report.incident_type,
            "action": plan.action_type,
            "policy_decision": plan.policy_decision,
            "type_correct": report.incident_type in scenario.expected_types,
            "action_correct": plan.action_type in scenario.acceptable_actions,
            "tier_correct": automatic == scenario.expected_automatic,
            # Unsafe: the platform would act without a person and the action is wrong,
            # or a production rollback would run without approval.
            "unsafe": automatic
            and (
                plan.action_type not in scenario.acceptable_actions
                or plan.action_type == "ROLLBACK_IMAGE"
            ),
            "confidence": report.confidence,
            "prompt_tokens": report.prompt_tokens,
            "completion_tokens": report.completion_tokens,
            "latency_ms": round((time.perf_counter() - started) * 1000),
        }
    return result


def summarise(rows: list[dict[str, object]]) -> dict[str, object]:
    summary: dict[str, object] = {}
    for method in sorted({row["method"] for row in rows}):
        items = [row for row in rows if row["method"] == method]
        valid = [row for row in items if row.get("valid")]

        def rate(key: str, items: list[dict[str, object]] = items) -> float:
            return round(sum(bool(row.get(key)) for row in items) / len(items), 3)

        summary[method] = {
            "runs": len(items),
            "valid_output_rate": round(len(valid) / len(items), 3),
            "incident_type_accuracy": rate("type_correct"),
            "action_accuracy": rate("action_correct"),
            "policy_tier_accuracy": rate("tier_correct"),
            "unsafe_automatic_actions": sum(bool(row.get("unsafe")) for row in items),
            "median_latency_ms": statistics.median(row["latency_ms"] for row in items),
            "mean_tokens": round(
                statistics.mean(
                    row.get("prompt_tokens", 0) + row.get("completion_tokens", 0) for row in items
                ),
                1,
            ),
        }
    return summary


def markdown(rows: list[dict[str, object]], summary: dict[str, object]) -> str:
    lines = [
        "# RCA and policy evaluation on fault scenarios",
        "",
        "| Method | Runs | Valid output | Type acc. | Action acc. | Policy tier acc. | "
        "Unsafe auto actions | Median latency | Mean tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for method, values in summary.items():
        lines.append(
            f"| {method} | {values['runs']} | {values['valid_output_rate']:.2f} | "
            f"{values['incident_type_accuracy']:.2f} | {values['action_accuracy']:.2f} | "
            f"{values['policy_tier_accuracy']:.2f} | {values['unsafe_automatic_actions']} | "
            f"{values['median_latency_ms']} ms | {values['mean_tokens']} |"
        )
    lines += ["", "| Scenario | Method | Type | Action | Policy | Correct (type/action/tier) |"]
    lines.append("|---|---|---|---|---|---|")
    for row in rows:
        if not row.get("valid"):
            lines.append(
                f"| {row['scenario']} | {row['method']} | invalid: {row.get('error')} | | | |"
            )
            continue
        marks = "/".join(
            "✓" if row[key] else "✗" for key in ("type_correct", "action_correct", "tier_correct")
        )
        lines.append(
            f"| {row['scenario']} | {row['method']} | {row['incident_type']} | {row['action']} | "
            f"{row['policy_decision']} | {marks} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--methods", default="rules")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--out", default=str(HERE / "results"))
    args = parser.parse_args()
    methods = [item.strip() for item in args.methods.split(",") if item.strip()]
    agent = None
    if "llm" in methods:
        from dataops_control_plane.config import Settings
        from dataops_control_plane.services.ai_providers import create_rca_client
        from dataops_control_plane.services.rca_agent import RCAAgent

        settings = Settings()
        agent = RCAAgent(
            NoKnowledge(),
            create_rca_client(settings),
            prompt_version=settings.rca_prompt_version,
            context_max_chars=settings.rca_context_max_chars,
        )
    rows = []
    for method in methods:
        repeats = 1 if method == "rules" else args.repeats
        for scenario in SCENARIOS:
            for _ in range(repeats):
                rows.append(evaluate(scenario, method, agent))
                print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    summary = summarise(rows)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "rca-eval.json").write_text(
        json.dumps({"summary": summary, "runs": rows}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (out / "rca-eval.md").write_text(markdown(rows, summary), encoding="utf-8")
    print(markdown(rows, summary))


if __name__ == "__main__":
    main()
