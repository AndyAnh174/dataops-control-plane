import json

import httpx
import pytest
from pydantic import ValidationError
from sqlmodel import Session

from dataops_control_plane.config import Settings
from dataops_control_plane.domain.models import Incident
from dataops_control_plane.services.ai_providers import (
    create_decision_client,
    create_rca_client,
)
from dataops_control_plane.services.decision_triage import (
    INCIDENT_TYPE_CHOICES,
    DecisionTriage,
    DecisionUnavailable,
)
from dataops_control_plane.services.rca_agent import RCAAgent
from tests.test_rca_agent import (
    INCIDENT_ID,
    FakeLLMClient,
    FakeRetriever,
    _engine,
    _seed_incident,
)

LABELS = [str(label) for label in INCIDENT_TYPE_CHOICES]


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def _answer(choice: str = "DATA_QUALITY_VALIDITY", top: float = 0.86) -> dict:
    rest = (1 - top) / (len(LABELS) - 1)
    return {
        "answers": [
            {
                "name": "incident_type",
                "type": "choice",
                "choice": choice,
                "probabilities": [
                    {"value": label, "probability": top if label == choice else rest}
                    for label in LABELS
                ],
            }
        ],
        "usage": {"input_tokens": 120, "output_tokens": 4},
    }


def _client(handler) -> object:
    return create_decision_client(
        settings(
            llm_provider="openai",
            llm_model="gpt-6-luna",
            llm_api_key="llm-test-secret",
            decision_provider="openai",
        ),
        transport=httpx.MockTransport(handler),
    )


def test_decision_model_defaults_to_gpt_6_luna_and_reuses_the_openai_key() -> None:
    configured = settings(
        llm_provider="openai",
        llm_model="gpt-6-luna",
        llm_api_key="llm-test-secret",
        decision_provider="openai",
    )
    assert configured.decision_url == "https://api.openai.com/v1"
    assert configured.decision_model == "gpt-6-luna"
    assert configured.decision_api_key.get_secret_value() == "llm-test-secret"
    assert settings(llm_provider="rules").decision_provider == "none"


def test_decision_model_without_any_openai_key_is_rejected() -> None:
    with pytest.raises(ValidationError, match="DATAOPS_DECISION_API_KEY"):
        settings(llm_provider="rules", decision_provider="openai")


def test_decision_client_asks_one_choice_question_over_every_incident_type() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_answer())

    client = _client(handler)
    try:
        triage = client.classify("failed_stage=data-quality\n[DATA_QUALITY_REPORT]\n...")
    finally:
        client.close()

    assert requests[0].url == "https://api.openai.com/v1/decisions"
    assert requests[0].headers["authorization"] == "Bearer llm-test-secret"
    body = json.loads(requests[0].content)
    assert body["model"] == "gpt-6-luna"
    question = body["questions"][0]
    assert question["type"] == "choice"
    assert [choice["value"] for choice in question["choices"]] == LABELS
    assert triage.label == "DATA_QUALITY_VALIDITY"
    assert triage.probabilities["DATA_QUALITY_VALIDITY"] == pytest.approx(0.86)
    assert triage.top(1) == (("DATA_QUALITY_VALIDITY", pytest.approx(0.86)),)
    assert (triage.prompt_tokens, triage.completion_tokens) == (120, 4)
    assert triage.model_name == "openai/gpt-6-luna"


@pytest.mark.parametrize(
    "reply",
    [
        {"answers": []},
        _answer(top=0.5) | {"answers": [_answer()["answers"][0] | {"probabilities": []}]},
        {
            "answers": [
                _answer()["answers"][0]
                | {"probabilities": [{"value": label, "probability": 0.5} for label in LABELS]}
            ]
        },
        {"answers": [_answer()["answers"][0] | {"choice": "DELETE_PRODUCTION"}]},
    ],
)
def test_invalid_decision_answers_are_unavailable_not_guessed(reply) -> None:
    client = _client(lambda request: httpx.Response(200, json=reply))
    with pytest.raises(DecisionUnavailable):
        client.classify("state")


def test_decision_http_error_is_unavailable() -> None:
    client = _client(lambda request: httpx.Response(500, json={"error": "boom"}))
    with pytest.raises(DecisionUnavailable):
        client.classify("state")


@pytest.mark.parametrize(("provider", "sent"), [("openai", True), ("anthropic", False)])
def test_reasoning_effort_is_sent_only_to_openai_style_chat_apis(provider, sent) -> None:
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(500)

    llm = create_rca_client(
        settings(
            llm_provider=provider,
            llm_model="gpt-6-luna",
            llm_api_key="llm-test-secret",
            llm_reasoning_effort="none",
        ),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(Exception):  # noqa: B017 - only the request body matters here
        llm.generate(system_prompt="s", user_prompt="u", schema={"type": "object"})
    assert ("reasoning_effort" in bodies[0]) is sent
    if sent:
        assert bodies[0]["reasoning_effort"] == "none"
        assert "none" in llm.identity


class FakeDecisionClient:
    model_name = "openai/gpt-6-luna"
    identity = "decision-test"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.states: list[str] = []
        self.closed = False

    def classify(self, state: str) -> DecisionTriage:
        self.states.append(state)
        if self.fail:
            raise DecisionUnavailable("down")
        probabilities = {label: 0.02 for label in LABELS}
        probabilities["DATA_QUALITY_VALIDITY"] = 0.86
        return DecisionTriage(
            label="DATA_QUALITY_VALIDITY",
            probabilities=probabilities,
            model_name=self.model_name,
            duration_ms=40,
            prompt_tokens=100,
            completion_tokens=3,
            ranked=tuple(sorted(probabilities.items(), key=lambda item: -item[1])),
        )

    def close(self) -> None:
        self.closed = True


def test_triage_hint_reaches_the_llm_and_is_recorded_but_never_cited() -> None:
    engine = _engine()
    _seed_incident(engine)
    llm = FakeLLMClient()
    decision = FakeDecisionClient()
    agent = RCAAgent(FakeRetriever(), llm, decision_client=decision)

    with Session(engine) as session:
        result = agent.analyze(session, session.get(Incident, INCIDENT_ID))

    assert "failed_stage=" in decision.states[0]
    assert "[DATA_QUALITY_REPORT]" in decision.states[0]
    prompt = llm.calls[0]["user_prompt"]
    assert "DECISION_MODEL_TRIAGE" in prompt
    assert "most_likely=DATA_QUALITY_VALIDITY" in prompt
    assert "never cite it" in prompt
    assert result.graph_trace == (
        "load_context",
        "evidence_gate",
        "retrieve",
        "triage:DATA_QUALITY_VALIDITY:0.86",
        "generate",
        "validate",
    )
    assert result.triage is not None and result.triage.label == "DATA_QUALITY_VALIDITY"
    assert result.report.llm_calls == 2
    agent.close()
    assert decision.closed


def test_unavailable_decision_model_does_not_block_the_rca() -> None:
    engine = _engine()
    _seed_incident(engine)
    llm = FakeLLMClient()
    agent = RCAAgent(FakeRetriever(), llm, decision_client=FakeDecisionClient(fail=True))

    with Session(engine) as session:
        result = agent.analyze(session, session.get(Incident, INCIDENT_ID))

    assert "triage_unavailable" in result.graph_trace
    assert "DECISION_MODEL_TRIAGE" not in llm.calls[0]["user_prompt"]
    assert result.triage is None
    assert result.report.llm_calls == 1


def test_adding_a_decision_model_invalidates_a_cached_rca() -> None:
    engine = _engine()
    _seed_incident(engine)
    llm = FakeLLMClient()
    with Session(engine) as session:
        incident = session.get(Incident, INCIDENT_ID)
        plain = RCAAgent(FakeRetriever(), llm).analyze(session, incident)
        with_decision = RCAAgent(
            FakeRetriever(), llm, decision_client=FakeDecisionClient()
        ).analyze(session, incident)
        assert with_decision.duplicate is False
        assert with_decision.report.id != plain.report.id


def test_rca_v3_prompt_limits_missing_information_to_what_the_action_needs() -> None:
    from dataops_control_plane.services.rca_agent import _system_prompt

    assert "only facts that are absent" in _system_prompt("rca-v3")
    assert "only facts that are absent" not in _system_prompt("rca-v2")
