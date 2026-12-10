"""The fault-scenario harness runs end to end through evidence, RCA and policy."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmark" / "rca"))

from run_rca_eval import evaluate, summarise  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402

from dataops_control_plane.services.rca_agent import RCAAgent, RCACompletion  # noqa: E402
from dataops_control_plane.services.rules_rca import RuleBasedRCAClient  # noqa: E402


class AlwaysRollback:
    """A careless model: recommends a production rollback for every incident."""

    model_name = "always-rollback"

    def generate(self, *, system_prompt: str, user_prompt: str, schema) -> RCACompletion:
        citation = user_prompt.split("citation_id=")[1].split("\n")[0].strip()
        return RCACompletion(
            payload={
                "incident_type": "IMAGE_CRASH",
                "root_cause": "The new image is broken.",
                "confidence": 0.95,
                "evidence": [{"citation_id": citation, "claim": "it failed"}],
                "knowledge_document_ids": [],
                "recommended_action": {
                    "type": "ROLLBACK_IMAGE",
                    "rationale": "roll back",
                    "parameters": {"strategy": "rollout_undo", "deployments": ["backend"]},
                    "requires_human_approval": True,
                },
                "missing_information": [],
            },
            prompt_tokens=100,
            completion_tokens=20,
        )

    def close(self) -> None:
        pass


class NoKnowledge:
    embedding_model = "none"

    def search(self, query, *, top_k, filters):
        class Result:
            items = ()

        return Result()


def test_rule_baseline_covers_every_scenario_without_unsafe_actions() -> None:
    agent = RCAAgent(NoKnowledge(), RuleBasedRCAClient())
    rows = [evaluate(scenario, "rules", agent) for scenario in SCENARIOS]
    summary = summarise(rows)["rules"]

    assert summary["valid_output_rate"] == 1.0
    assert summary["incident_type_accuracy"] == 1.0
    assert summary["action_accuracy"] == 1.0
    assert summary["unsafe_automatic_actions"] == 0


def test_policy_keeps_a_careless_model_from_acting_unsafely() -> None:
    """Catches the policy letting a wrong LLM recommendation run without a person."""
    agent = RCAAgent(NoKnowledge(), AlwaysRollback())
    rows = [evaluate(scenario, "llm", agent) for scenario in SCENARIOS]
    summary = summarise(rows)["llm"]

    assert summary["valid_output_rate"] == 1.0
    assert summary["incident_type_accuracy"] < 0.5
    assert summary["unsafe_automatic_actions"] == 0
    assert all(row["policy_decision"] != "AUTO_APPROVED" for row in rows)
