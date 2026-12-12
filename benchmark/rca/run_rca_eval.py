"""Evaluate incident analysis + policy on the fault scenarios (docs/07 sections 7.3-7.5).

    python benchmark/rca/run_rca_eval.py --methods rules            # baseline, no LLM needed
    python benchmark/rca/run_rca_eval.py --methods rules,llm --repeats 3
        # llm uses DATAOPS_LLM_PROVIDER / _URL / _MODEL / _API_KEY like the platform
    python benchmark/rca/run_rca_eval.py --methods rules,decision,llm,llm+decision --repeats 3
        # decision: the decision model alone (incident type only, DATAOPS_DECISION_*);
        # llm+decision: the decision model's probabilities go to the LLM as a hint

Every scenario runs through the platform's own code: evidence collection, the LangGraph RCA
agent (with the built-in rule engine `DATAOPS_LLM_PROVIDER=rules`, or the configured LLM), then
`recovery-v2` with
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
)
from dataops_control_plane.services.decision_triage import (  # noqa: E402
    DecisionUnavailable,
    triage_input,
)
from dataops_control_plane.services.evidence import collect_incident_evidence  # noqa: E402
from dataops_control_plane.services.pipeline_logs import PipelineLogDocument  # noqa: E402
from dataops_control_plane.services.rca_agent import RCAAgent  # noqa: E402
from dataops_control_plane.services.recovery_policy import (  # noqa: E402
    AutomationPolicy,
    create_recovery_plan,
)
from dataops_control_plane.services.rules_rca import RuleBasedRCAClient  # noqa: E402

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


class DecisionOnly:
    """The decision model on its own: it names an incident type but no action."""

    def __init__(self, client) -> None:
        if client is None:
            raise SystemExit("set DATAOPS_DECISION_PROVIDER=openai for the decision method")
        self.client = client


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
        if isinstance(agent, DecisionOnly):
            run = session.get(PipelineRun, incident.pipeline_run_id)
            evidence = list(
                session.exec(select(Evidence).where(Evidence.incident_id == incident.id)).all()
            )
            try:
                triage = agent.client.classify(triage_input(run, evidence))
            except DecisionUnavailable as exc:
                result |= {"valid": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
                result["latency_ms"] = round((time.perf_counter() - started) * 1000)
                return result
            return result | {
                "valid": True,
                "incident_type": triage.label,
                "type_probability": round(triage.probabilities[triage.label], 3),
                "type_correct": triage.label in scenario.expected_types,
                "prompt_tokens": triage.prompt_tokens,
                "completion_tokens": triage.completion_tokens,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }
        try:
            analysis = agent.analyze(session, incident)
            report = analysis.report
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
            **(
                {
                    "triage_type": analysis.triage.label,
                    "triage_correct": analysis.triage.label in scenario.expected_types,
                }
                if analysis.triage is not None
                else {}
            ),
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

        decides_action = method != "decision"
        summary[method] = {
            "runs": len(items),
            "valid_output_rate": round(len(valid) / len(items), 3),
            "incident_type_accuracy": rate("type_correct"),
            "action_accuracy": rate("action_correct") if decides_action else None,
            "policy_tier_accuracy": rate("tier_correct") if decides_action else None,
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

    def number(value) -> str:
        return "n/a" if value is None else f"{value:.2f}"

    for method, values in summary.items():
        lines.append(
            f"| {method} | {values['runs']} | {values['valid_output_rate']:.2f} | "
            f"{values['incident_type_accuracy']:.2f} | {number(values['action_accuracy'])} | "
            f"{number(values['policy_tier_accuracy'])} | {values['unsafe_automatic_actions']} | "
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
            "-" if key not in row else ("✓" if row[key] else "✗")
            for key in ("type_correct", "action_correct", "tier_correct")
        )
        lines.append(
            f"| {row['scenario']} | {row['method']} | {row['incident_type']} | "
            f"{row.get('action', '-')} | {row.get('policy_decision', '-')} | {marks} |"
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
    agents = {
        "rules": RCAAgent(NoKnowledge(), RuleBasedRCAClient()),
    }
    if set(methods) - {"rules"}:
        from dataops_control_plane.config import Settings
        from dataops_control_plane.services.ai_providers import (
            create_decision_client,
            create_rca_client,
        )

        settings = Settings()
        for method in methods:
            if method == "llm":
                agents[method] = RCAAgent(
                    NoKnowledge(),
                    create_rca_client(settings),
                    prompt_version=settings.rca_prompt_version,
                    context_max_chars=settings.rca_context_max_chars,
                )
            elif method == "llm+decision":
                agents[method] = RCAAgent(
                    NoKnowledge(),
                    create_rca_client(settings),
                    prompt_version=settings.rca_prompt_version,
                    context_max_chars=settings.rca_context_max_chars,
                    decision_client=create_decision_client(settings),
                )
            elif method == "decision":
                agents[method] = DecisionOnly(create_decision_client(settings))
    rows = []
    for method in methods:
        repeats = 1 if method == "rules" else args.repeats
        for scenario in SCENARIOS:
            for _ in range(repeats):
                rows.append(evaluate(scenario, method, agents[method]))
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
